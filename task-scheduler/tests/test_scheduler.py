import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from checkpoints import Checkpoints
from task_scheduler import Cancelled, Scheduler


@pytest.fixture
def queue():
    q = Scheduler(2)
    yield q
    assert q.shutdown(timeout=3)


def test_exclusive_and_concurrent(queue):
    gate = threading.Event()
    started = threading.Event()

    def block(ctx):
        started.set()
        assert gate.wait(2)

    first = queue.submit(block, resource="one")
    assert started.wait(2)
    second = queue.submit(lambda c: 2, resource="one")
    third = queue.submit(lambda c: 3, resource="two")
    assert third.result(2) == 3
    assert second.snapshot().state == "queued"
    gate.set()
    assert first.wait(2).state == "succeeded"
    assert second.result(2) == 2


def test_pause_running_and_cancel(queue):
    ready = threading.Event()

    def run(ctx):
        ctx.progress(1, 3, failed=1, message="测试")
        ready.set()
        while True:
            ctx.sleep(30)

    job = queue.submit(run, resource="file")
    assert ready.wait(2) and job.pause()
    assert job.snapshot().failed == 1
    assert job.cancel()
    with pytest.raises(Cancelled):
        job.result(1)
    assert not job.cancel() and not job.resume()
    assert queue.submit(lambda c: 42, resource="file").result(1) == 42


def test_pause_checkpoint(queue):
    ready = threading.Event()
    gate = threading.Event()

    def run(ctx):
        ready.set()
        assert gate.wait(2)
        ctx.checkpoint()
        return "继续"

    job = queue.submit(run)
    assert ready.wait(1)
    job.pause()
    gate.set()
    with pytest.raises(TimeoutError):
        job.wait(0.04)
    job.resume()
    assert job.result(2) == "继续"


def test_limit_and_queued(queue):
    gate = threading.Event()
    jobs = [queue.submit(lambda c: gate.wait(2)) for _ in range(2)]
    job = queue.submit(lambda c: 1)
    assert job.pause()
    cancelled = queue.submit(lambda c: 2)
    assert cancelled.snapshot().state == "queued"
    assert cancelled.cancel()
    gate.set()
    assert all(j.result(2) for j in jobs)
    assert job.snapshot().state == "paused"
    job.resume()
    assert job.result(2) == 1


def test_retry(queue):
    def work(c):
        if c.attempt == 1:
            raise OSError("临时错误")
        return c.attempt

    assert (
        queue.submit(work, retries=1, retry_on=(OSError,), retry_delay=0.01).result(2)
        == 2
    )
    job = queue.submit(work, retries=1, retry_on=(ValueError,))
    with pytest.raises(OSError):
        job.result(2)
    assert job.snapshot().attempt == 1


def test_interval_and_delay(queue):
    event = threading.Event()
    times = []

    def work(ctx):
        times.append(time.monotonic())
        if len(times) >= 2:
            event.set()

    start = time.monotonic()
    job = queue.submit(work, delay=0.03, interval=0.04)
    assert event.wait(2)
    job.cancel()
    assert job.wait(1).state == "cancelled"
    assert times[0] - start >= 0.025 and times[1] - times[0] >= 0.035


def test_shutdown_prevents_new_pause(queue):
    gate = threading.Event()
    job = queue.submit(lambda c: gate.wait(2))
    try:
        assert not queue.shutdown(cancel=False, timeout=0)
        assert not job.pause()
    finally:
        gate.set()


def test_drain():
    with Scheduler(1) as pool:
        job = pool.submit(lambda ctx: 42, delay=0.02)
        job.pause()
        periodic = pool.submit(lambda ctx: 42, interval=5)
    assert job.result() == 42 and periodic.wait().state == "cancelled"
    with pytest.raises(RuntimeError):
        pool.submit(lambda c: 0)


def test_uncooperative_timeout(queue):
    gate = threading.Event()
    ready = threading.Event()

    def run(ctx):
        ready.set()
        gate.wait(2)

    job = queue.submit(run)
    assert ready.wait(1)
    assert not queue.shutdown(timeout=0.01)
    gate.set()
    assert queue.shutdown(timeout=2)
    assert job.wait().state == "cancelled"


@pytest.mark.parametrize(
    "args",
    [
        {"delay": -1},
        {"resource": ""},
        {"interval": 0},
        {"retries": 1},
        {"retry_on": (BaseException,)},
    ],
)
def test_invalid(queue, args):
    with pytest.raises((ValueError, TypeError)):
        queue.submit(lambda c: 0, **args)


def test_worker_survives_error(queue):
    job = queue.submit(lambda c: c.progress(2, 1))
    with pytest.raises(ValueError):
        job.result(2)
    assert job.snapshot().state == "failed"
    assert queue.submit(lambda c: "继续").result(2) == "继续"


def test_recovery(tmp_path):
    path = tmp_path / "步骤.db"
    store = Checkpoints(path)
    assert store.begin("a", "1")
    store.resolve("a", "1", completed=True)
    assert store.begin("a", "2")
    store = Checkpoints(path)
    assert store.states("a") == {"1": "done", "2": "started"}
    assert not store.begin("a", "1") and not store.begin("a", "2")
    store.resolve("a", "2", completed=False)
    assert store.begin("a", "2")
    assert store.begin("b", "1")
    with pytest.raises(ValueError):
        store.resolve("a", "1", completed=False)
