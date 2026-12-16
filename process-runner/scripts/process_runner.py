"""执行有明确结束点的非交互命令，独立管理每次调用的进程树。"""

from __future__ import annotations

import codecs
import math
import os
import queue
import signal
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Result:
    returncode: int | None
    stdout: str
    stderr: str
    elapsed: float
    reason: str
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.reason == "exited" and self.returncode == 0


def _windows_job(process):
    """先绑定作业再放行主线程，短命的启动器也不能留下仍持有管道的子进程。"""
    import psutil
    import win32api
    import win32con
    import win32job

    job = win32job.CreateJobObject(None, "")
    try:
        kind = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(job, kind)
        limits["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        win32job.SetInformationJobObject(job, kind, limits)
        handle = win32api.OpenProcess(
            win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, process.pid
        )
        try:
            win32job.AssignProcessToJobObject(job, handle)
        finally:
            handle.Close()
        psutil.Process(process.pid).resume()
        return job
    except BaseException:
        job.Close()
        raise


def _cleanup(process, job):
    if os.name == "nt":
        if job is not None:
            job.Close()
        elif process.poll() is None:
            # 加入作业失败时，刚创建的主进程还处于挂起状态。
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=5)


def run(
    args: Sequence[str | Path],
    *,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    inherit_env: bool = True,
    input_text: str | None = None,
    encoding: str = "utf-8",
    timeout: float | None = None,
    cancelled: Callable[[], bool] | None = None,
    on_line: Callable[[str, str], None] | None = None,
    max_chars: int = 1_000_000,
) -> Result:
    """同步执行。回调在调用线程中收到流名及不带换行符的文本。"""
    if isinstance(args, (str, bytes)) or not args or not args[0]:
        raise ValueError("请传入程序及参数组成的非空列表")
    if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("超时必须为正有限数")
    if not isinstance(max_chars, int) or max_chars < 0:
        raise ValueError("输出保留长度必须是非负整数")
    codecs.lookup(encoding)
    command = [os.fspath(v) for v in args]
    if os.name == "nt" and Path(command[0]).suffix.lower() in {".bat", ".cmd"}:
        raise ValueError("请直接指定可执行程序，脚本应通过其解释器启动")
    if cancelled and cancelled():
        return Result(None, "", "", 0.0, "cancelled")
    environment = dict(os.environ) if inherit_env else {}
    environment.update(env or {})
    start = time.monotonic()
    events = queue.Queue(maxsize=256)
    stop = threading.Event()
    output = {"stdout": deque(), "stderr": deque()}
    sizes = {"stdout": 0, "stderr": 0}
    truncated = False
    threads = []
    closed = False
    job = None
    reason = "exited"

    def emit(event):
        while not stop.is_set():
            try:
                events.put(event, timeout=0.05)
                return
            except queue.Full:
                continue

    def read(stream, name):
        try:
            with stream:
                for line in stream:
                    emit((name, line))
        except (OSError, UnicodeError) as exc:
            emit((name, exc))
        finally:
            emit((name, None))

    def write(stream):
        try:
            with stream:
                stream.write(input_text)
        except BrokenPipeError:
            pass
        except (OSError, UnicodeError) as exc:
            emit(("stdin", exc))
        finally:
            emit(("stdin", None))

    def launch(fn, *params):
        thread = threading.Thread(target=fn, args=params, daemon=True)
        thread.start()
        threads.append(thread)

    # Windows 的 CREATE_SUSPENDED 让子进程等到加入专属作业才执行。
    flags = (subprocess.CREATE_NO_WINDOW | 0x00000004) if os.name == "nt" else 0
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        shell=False,
        creationflags=flags,
        start_new_session=os.name != "nt",
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding=encoding,
        errors="replace",
    )
    try:
        if os.name == "nt":
            job = _windows_job(process)
        launch(read, process.stdout, "stdout")
        launch(read, process.stderr, "stderr")
        if process.stdin:
            launch(write, process.stdin)
        remaining = len(threads)
        while remaining or process.poll() is None:
            if cancelled and cancelled():
                reason = "cancelled"
                break
            if timeout is not None and time.monotonic() - start >= timeout:
                reason = "timeout"
                break
            if not closed and process.poll() is not None:
                # 根进程结束后，可能仍有后代持有输出句柄。
                _cleanup(process, job)
                closed = True
            try:
                name, line = events.get(timeout=0.025)
            except queue.Empty:
                continue
            if line is None:
                remaining -= 1
                continue
            if isinstance(line, BaseException):
                raise line
            if on_line:
                on_line(name, line.rstrip("\r\n"))
            tail = output[name]
            tail.append(line)
            sizes[name] += len(line)
            while sizes[name] > max_chars:
                truncated = True
                head = tail.popleft()
                extra = sizes[name] - max_chars
                if extra < len(head):
                    tail.appendleft(head[extra:])
                sizes[name] -= min(extra, len(head))
    finally:
        stop.set()
        if not closed:
            _cleanup(process, job)
        for thread in threads:
            thread.join(timeout=2)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream and not stream.closed:
                stream.close()
    return Result(
        process.returncode,
        "".join(output["stdout"]),
        "".join(output["stderr"]),
        time.monotonic() - start,
        reason,
        truncated,
    )
