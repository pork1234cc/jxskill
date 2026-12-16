import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from process_runner import run


def command(code):
    return [sys.executable, "-X", "utf8", "-u", "-c", code]


def test_io_and_workdir(tmp_path):
    lines = []
    result = run(
        [
            *command(
                "import sys,os;print(input(),os.environ['LABEL'],sys.argv[1]);print(os.getcwd(),file=sys.stderr)"
            ),
            "带 空格&符号",
        ],
        cwd=tmp_path,
        input_text="中文\n",
        env={"LABEL": "测试"},
        timeout=5,
        on_line=lambda *args: lines.append(args),
    )
    assert result.ok and result.stdout == "中文 测试 带 空格&符号\n"
    assert Path(result.stderr.strip()) == tmp_path
    assert ("stdout", result.stdout.strip()) in lines
    assert ("stderr", result.stderr.strip()) in lines


def test_no_inherit(monkeypatch):
    monkeypatch.setenv("ONLY_PARENT", "不应传入")
    result = run(
        command("import os;print(os.getenv('ONLY_PARENT'))"),
        inherit_env=False,
        env={
            key: os.environ[key] for key in ("SystemRoot", "PATH") if key in os.environ
        },
        timeout=5,
    )
    assert result.stdout.strip() == "None"


def test_nonzero():
    result = run(
        command("import sys;print('出错',file=sys.stderr);sys.exit(7)"), timeout=5
    )
    assert not result.ok and result.returncode == 7
    assert result.stderr.strip() == "出错"


def test_cancel_before_spawn():
    result = run(["missing-command"], cancelled=lambda: True)
    assert result.reason == "cancelled" and result.returncode is None


def test_early_exit():
    result = run(command("pass"), input_text="x" * 300000, timeout=5)
    assert result.ok


def test_limit():
    result = run(
        command(
            "import sys;print('a'*200000);print('b'*200000,file=sys.stderr);print(len(input()))"
        ),
        input_text="x" * 200000,
        timeout=5,
        max_chars=10,
    )
    assert result.truncated and result.stdout.endswith("200000\n")
    assert result.stderr == "b" * 9 + "\n" and len(result.stdout) == 10


def test_no_buffer():
    r = run(command("print('参数')"), max_chars=0, timeout=5)
    assert r.truncated and not r.stdout


def test_timeout_without_output():
    start = time.monotonic()
    result = run(command("import time;time.sleep(10)"), timeout=0.25)
    assert result.reason == "timeout" and time.monotonic() - start < 4


def test_stream_cancel():
    event = threading.Event()
    result = run(
        command("import time;print('开始');time.sleep(10)"),
        timeout=5,
        cancelled=event.is_set,
        on_line=lambda *_: event.set(),
    )
    assert result.stdout.strip() == "开始" and result.reason == "cancelled"


@pytest.mark.skipif(os.name != "nt", reason="通过 Windows 进程表验证后代退出")
@pytest.mark.parametrize("mode", ["cancel", "timeout", "exit", "callback"])
def test_tree(mode):
    import psutil

    ids = []

    def line(_, value):
        ids.append(int(value))
        if mode == "callback":
            raise RuntimeError("回调异常")

    args = command(
        "import subprocess,sys,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(12)']);print(p.pid);"
        + ("time.sleep(12)" if mode != "exit" else "")
    )

    def execute():
        return run(
            args,
            timeout=1.5 if mode == "timeout" else 5,
            on_line=line,
            cancelled=lambda: mode == "cancel" and bool(ids),
        )

    if mode == "callback":
        with pytest.raises(RuntimeError, match="回调异常"):
            execute()
    else:
        result = execute()
        assert (
            result.reason
            == {"cancel": "cancelled", "timeout": "timeout", "exit": "exited"}[mode]
        )
    assert ids
    deadline = time.monotonic() + 2
    while psutil.pid_exists(ids[0]) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not psutil.pid_exists(ids[0])


def test_parallel_isolation():
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(run, command("import time;time.sleep(8)"), timeout=0.25)
        b = pool.submit(
            run, command("import time;time.sleep(.6);print('完成')"), timeout=5
        )
        assert a.result().reason == "timeout"
        assert b.result().stdout.strip() == "完成"


@pytest.mark.parametrize("args", [[], [""], "echo test"])
def test_validation(args):
    with pytest.raises(ValueError):
        run(args)
