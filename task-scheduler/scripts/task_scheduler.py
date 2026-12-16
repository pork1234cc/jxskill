"""单进程线程调度，资源键、任务和存储方式由接入方决定。"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

_TERMINAL = {"succeeded", "failed", "cancelled"}


@dataclass(frozen=True)
class Snapshot:
    name: str
    resource: str | None
    state: str = "queued"
    attempt: int = 0
    completed_runs: int = 0
    done: int = 0
    total: int = 0
    failed: int = 0
    message: str = ""
    error: str = ""

    @property
    def finished(self) -> bool:
        return self.state in _TERMINAL


class Cancelled(BaseException):
    """避免被任务里的普通异常处理吞掉。"""


class Context:
    def __init__(self, job: Job):
        self._job = job

    @property
    def cancelled(self) -> bool:
        return self._job._stop.is_set()

    @property
    def attempt(self) -> int:
        return self._job.snapshot().attempt

    def checkpoint(self) -> None:
        job = self._job
        with job._cv:
            while job._info.state == "paused":
                job._cv.wait()
            if self.cancelled:
                raise Cancelled

    def sleep(self, seconds: float) -> None:
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("等待时长必须是非负有限数")
        self.checkpoint()
        self._job._stop.wait(seconds)
        self.checkpoint()

    def progress(
        self, done: int, total: int, *, failed: int = 0, message: str = ""
    ) -> None:
        if not 0 <= failed <= done <= total:
            raise ValueError("进度必须满足 0 ≤ 失败数 ≤ 已处理数 ≤ 总数")
        with self._job._cv:
            self._job._update(done=done, total=total, failed=failed, message=message)


class Job:
    """一个提交对应一个句柄。所有状态在调度器同一把条件锁内更新。"""

    def __init__(
        self, cv, name, resource, run, delay, interval, retries, retry_on, retry_delay
    ):
        self._cv = cv
        self._info = Snapshot(name, resource)
        self._run = run
        self._due = time.monotonic() + delay
        self._interval = interval
        self._retries = retries
        self._retry_on = retry_on
        self._retry_delay = retry_delay
        self._stop = threading.Event()
        self._active = False
        self._closing = False
        self._value = None
        self._exception = None

    def snapshot(self) -> Snapshot:
        with self._cv:
            return self._info

    def _update(self, **changes):
        self._info = replace(self._info, **changes)
        self._cv.notify_all()

    def pause(self) -> bool:
        with self._cv:
            if self._closing or self._info.state not in {"queued", "running"}:
                return False
            self._update(state="paused")
            return True

    def resume(self) -> bool:
        with self._cv:
            if self._info.state != "paused":
                return False
            self._update(state="running" if self._active else "queued")
            return True

    def cancel(self) -> bool:
        with self._cv:
            if self._info.finished or self._stop.is_set():
                return False
            self._stop.set()
            self._update(state="cancelling" if self._active else "cancelled")
            return True

    def wait(self, timeout: float | None = None) -> Snapshot:
        with self._cv:
            if not self._cv.wait_for(lambda: self._info.finished, timeout):
                raise TimeoutError("等待任务结束超时，任务状态未改变")
            return self._info

    def result(self, timeout: float | None = None) -> Any:
        info = self.wait(timeout)
        if info.state == "cancelled":
            raise Cancelled
        if self._exception is not None:
            raise self._exception
        return self._value


class Scheduler:
    def __init__(self, max_workers: int = 4):
        if not isinstance(max_workers, int) or max_workers < 1:
            raise ValueError("并发数必须是正整数")
        self._cv = threading.Condition()
        self._pending: list[Job] = []
        self._running: set[Job] = set()
        self._closed = False
        self._workers = [
            threading.Thread(target=self._worker, daemon=True, name=f"task-worker-{i}")
            for i in range(max_workers)
        ]
        for worker in self._workers:
            worker.start()

    def submit(
        self,
        run: Callable[[Context], Any],
        *,
        name: str = "",
        resource: str | None = None,
        delay: float = 0,
        interval: float | None = None,
        retries: int = 0,
        retry_on: tuple[type[Exception], ...] = (),
        retry_delay: float = 0,
    ) -> Job:
        """延迟和间隔按秒计。仅显式指定的异常可以重试。"""
        if not callable(run):
            raise TypeError("任务必须是可调用对象")
        if resource is not None and (
            not isinstance(resource, str) or not resource.strip()
        ):
            raise ValueError("资源键应为非空字符串或 None")
        if any(not math.isfinite(v) or v < 0 for v in (delay, retry_delay)):
            raise ValueError("延迟必须是非负有限数")
        if interval is not None and (not math.isfinite(interval) or interval <= 0):
            raise ValueError("周期必须是正有限数")
        if not isinstance(retries, int) or retries < 0 or (retries and not retry_on):
            raise ValueError("重试次数应为非负整数，重试须指定 retry_on")
        if not isinstance(retry_on, tuple) or not all(
            isinstance(t, type) and issubclass(t, Exception) for t in retry_on
        ):
            raise TypeError("retry_on 应为普通异常类型元组")
        with self._cv:
            if self._closed:
                raise RuntimeError("调度器已关闭")
            job = Job(
                self._cv,
                name,
                resource,
                run,
                delay,
                interval,
                retries,
                retry_on,
                retry_delay,
            )
            self._pending.append(job)
            self._cv.notify_all()
            return job

    def _take(self) -> Job | None:
        with self._cv:
            while True:
                self._pending = [j for j in self._pending if not j._info.finished]
                if self._closed and not self._pending:
                    return None
                busy = {j._info.resource for j in self._running}
                now = time.monotonic()
                wait = None
                for i, job in enumerate(self._pending):
                    info = job._info
                    if info.state == "paused" or (
                        info.resource is not None and info.resource in busy
                    ):
                        continue
                    if job._due > now:
                        remaining = job._due - now
                        wait = remaining if wait is None else min(wait, remaining)
                        continue
                    self._pending.pop(i)
                    self._running.add(job)
                    job._active = True
                    job._update(
                        state="running",
                        attempt=info.attempt + 1,
                        done=0,
                        total=0,
                        failed=0,
                        message="",
                        error="",
                    )
                    return job
                self._cv.wait(
                    None if wait is None else min(wait, threading.TIMEOUT_MAX)
                )

    def _worker(self):
        while (job := self._take()) is not None:
            ctx = Context(job)
            error = None
            value = None
            try:
                ctx.checkpoint()
                value = job._run(ctx)
            except Cancelled:
                job.cancel()
            except BaseException as exc:  # noqa: BLE001  任务边界保留原异常，交给 result 重抛
                error = exc
                try:
                    message = str(error) or type(error).__name__
                except Exception:  # noqa: BLE001  不可信的异常格式化不能中断清理
                    message = type(error).__name__
            with self._cv:
                self._running.remove(job)
                job._active = False
                info = job._info
                if job._stop.is_set():
                    job._update(state="cancelled")
                    continue
                if error is not None:
                    if info.attempt > job._retries or not isinstance(
                        error, job._retry_on
                    ):
                        job._exception = error
                        job._update(state="failed", error=message)
                        continue
                    job._due = time.monotonic() + job._retry_delay
                    job._update(error=message)
                else:
                    job._value = value
                    job._update(completed_runs=info.completed_runs + 1)
                    if job._interval is None or self._closed:
                        job._update(state="succeeded")
                        continue
                    job._due = time.monotonic() + job._interval
                    job._update(attempt=0)
                job._update(state="paused" if info.state == "paused" else "queued")
                self._pending.append(job)

    def shutdown(self, *, cancel: bool = True, timeout: float | None = None) -> bool:
        """停止接单，默认协作取消；返回是否全部退出。可在超时后再次等待。"""
        if threading.current_thread() in self._workers:
            raise RuntimeError("请由调度器外部线程执行 shutdown")
        with self._cv:
            self._closed = True
            for job in [*self._pending, *self._running]:
                job._closing = True
                if cancel or job._interval is not None:
                    job.cancel()
                else:
                    job.resume()
            self._cv.notify_all()
        end = None if timeout is None else time.monotonic() + timeout
        for worker in self._workers:
            worker.join(None if end is None else max(0, end - time.monotonic()))
        return all(not w.is_alive() for w in self._workers)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.shutdown(cancel=exc_type is not None)
