"""可选的断点记录。调用方保证同一批次只有一个执行者，业务数据自行落盘。"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path


class Checkpoints:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS task_steps (
                batch TEXT NOT NULL, item TEXT NOT NULL, state TEXT NOT NULL,
                PRIMARY KEY(batch,item))""")

    def states(self, batch: str) -> dict[str, str]:
        """上次退出时仍为 started 的步骤结果不明，应先核对再决定是否继续。"""
        with closing(sqlite3.connect(self.path)) as db:
            return dict(
                db.execute("SELECT item,state FROM task_steps WHERE batch=?", (batch,))
            )

    def begin(self, batch: str, item: str) -> bool:
        """原子登记。已完成或结果未知时均返回 False，不隐式重放。"""
        if not batch.strip() or not item.strip():
            raise ValueError("批次和步骤标识不能为空")
        with closing(sqlite3.connect(self.path)) as db, db:
            return (
                db.execute(
                    """INSERT INTO task_steps VALUES(?,?,'started')
                ON CONFLICT(batch,item) DO UPDATE SET state='started' WHERE state='retryable'""",
                    (batch, item),
                ).rowcount
                == 1
            )

    def resolve(self, batch: str, item: str, *, completed: bool) -> None:
        """已确认完成则标记完成，已核实未生效才允许重新申请。"""
        if not isinstance(completed, bool):
            raise TypeError("必须明确指定是否完成")
        with closing(sqlite3.connect(self.path)) as db, db:
            state = "done" if completed else "retryable"
            if not db.execute(
                "UPDATE task_steps SET state=? WHERE batch=? AND item=? AND state='started'",
                (state, batch, item),
            ).rowcount:
                raise ValueError("步骤未开始或已经处理")
