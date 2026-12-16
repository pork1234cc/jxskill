---
name: task-scheduler
description: 在 Python 桌面或本地服务里接入单进程批量任务队列、资源互斥、定时、进度、暂停、停止、失败重试和可选的中断记录。用于开发任务执行功能，不创建系统计划任务。
---

# 批量任务调度

复制 [task_scheduler.py](scripts/task_scheduler.py) 到项目。Python 3.10+ 标准库。需要断点时可同时复制 [checkpoints.py](scripts/checkpoints.py)。不要让宿主依赖本 Skill 目录。

## 任务接口

每次提交一个接收 `Context` 的函数，业务参数由闭包或 `functools.partial` 传入。批量任务保留一组 Job，按需要逐个暂停、取消或汇总进度。资源键由宿主提供，可代表文件、设备、窗口或独占工具。

```python
from task_scheduler import Scheduler


def work(ctx, values):
    total = 0
    for i, value in enumerate(values, 1):
        ctx.checkpoint()
        total += value
        ctx.progress(i, len(values))
    return total


with Scheduler(max_workers=2) as pool:
    jobs = [
        pool.submit(lambda ctx, row=row: work(ctx, row), resource=key)
        for key, row in [("a", [1, 2]), ("a", [3]), ("b", [4])]
    ]
    results = [job.result(timeout=5) for job in jobs]
```

- 同一调度器内相同资源键互斥，按提交顺序挑选可运行项。暂停排队或未到期的任务可跳过。空闲资源可并行。无独占资源时省略 resource。不同进程或不同调度器之间不共享锁。
- `job.snapshot()` 返回不可变状态。queued → running → succeeded / failed。运行中 pause() 只提出暂停请求，在下个 checkpoint() 阻塞并保留资源与线程，resume() 继续。cancel() 取消排队项或让运行项进入 cancelling，协作退出后为 cancelled。等待用 `ctx.sleep(seconds)`，阻塞调用需自身支持超时或轮询 `ctx.cancelled`。
- `ctx.progress(done, total, failed=0, message="")` 上报绝对值，失败数计入已处理数。业务函数正常返回即本次执行成功，整项失败请抛异常。`job.wait(timeout)` 等终态，`result(timeout)` 获取结果，失败重抛原异常，取消抛 `Cancelled`（继承 BaseException）。等待超时不会替你取消任务。
- `submit(..., delay=5, interval=60)` 先等 5 秒，每次成功结束后再等 60 秒，不补跑。周期任务通过 snapshot() 查看 completed_runs，取消或最终失败后结束。仅当允许重试才配置 `retries=2, retry_on=(TimeoutError,), retry_delay=1`，含义为最多额外执行两次。对有外部副作用的操作先核对结果。
- GUI 使用长生命周期实例并轮询快照，别在界面线程等结果。由外部线程调用 `shutdown(timeout=5)` 取消任务并等待，返回 False 时仍有任务没有退出。正常退出 with 会等待一次性任务完成，并取消周期任务。线程适合 I/O，避免在工作线程等待同池子任务。

## 可选断点

用 `store = Checkpoints(path)` 指定宿主可写目录中的 SQLite 文件。用稳定批次和步骤 ID，处理前 `store.begin(batch, item)` 返回 True 才执行，业务结果持久化后 `store.resolve(batch, item, completed=True)`。重启后由宿主重建输入，`states(batch)` 中 done 跳过，started 表示正在处理或结果未知，核实后才能标记完成或用 `completed=False` 放回 retryable。禁止自动重复执行结果未知的步骤。断点不会保存函数、业务参数或恢复定时器。

在项目环境用 `python -m pytest -q tests` 跑 [调度与断点测试](tests/test_scheduler.py)。
