"""本地采集任务表 `采集任务.md` 的读写，以及笔记结构化记录的合并保存。"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import collector as core
from records import NOTE_SCHEMA, LocalRecordStore

TASK_FILE_NAME = "采集任务.md"
TASK_FILE_MARKER = "<!-- xiaohongshu-collector-tasks:v1 -->"
TASK_FIELDS = (
    "任务ID",
    "搜索关键词",
    "排序依据",
    "笔记类型",
    "发布时间",
    "采集数量",
    "最低点赞数",
    "最低收藏数",
    "最低评论数",
    "采集状态",
)
TASK_STATUSES = ("未采集", "采集中", "成功", "部分成功", "失败")
SORT_LABELS = {
    "general": "综合",
    "latest": "最新",
    "likes": "最多点赞",
    "comments": "最多评论",
    "collects": "最多收藏",
}
NOTE_TYPE_LABELS = {"all": "不限", "video": "视频", "image": "图文"}
SORT_VALUES = {label: value for value, label in SORT_LABELS.items()}
NOTE_TYPE_VALUES = {label: value for value, label in NOTE_TYPE_LABELS.items()}


@dataclass(frozen=True)
class PendingTaskPlan:
    """一条未采集任务及其按关键词拆分后的配置。"""

    task_id: str
    configs: tuple[core.CollectorConfig, ...]


@dataclass(frozen=True)
class TaskNoteRecord:
    """带命中关键词的一篇任务级笔记。"""

    keyword: str
    record: core.LocalNoteRecord


@dataclass(frozen=True)
class NoteSaveResult:
    """一次任务写入笔记记录的新增与更新数量。"""

    created: int
    updated: int


def make_task_id(now: datetime | None = None) -> str:
    """生成便于检索且不易碰撞的采集任务 ID。"""
    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return f"xhs-{timestamp:%Y%m%d%H%M%S}-{uuid4().hex[:8]}"


def task_fields(
    config: core.CollectorConfig,
    task_id: str,
    status: str = "采集中",
    *,
    keyword: str | None = None,
) -> dict[str, str]:
    """把即时采集配置转换为任务表一行；多关键词时用 keyword 传入以 # 连接的原始关键词。"""
    return {
        "任务ID": task_id,
        "搜索关键词": keyword or config.keyword,
        "排序依据": SORT_LABELS[config.sort],
        "笔记类型": NOTE_TYPE_LABELS[config.note_type],
        "发布时间": config.time_filter,
        "采集数量": str(config.collect_count),
        "最低点赞数": str(config.min_likes or 0),
        "最低收藏数": str(config.min_collects or 0),
        "最低评论数": str(config.min_comments or 0),
        "采集状态": status,
    }


def split_keywords(value: Any) -> tuple[str, ...]:
    """按半角井号拆分关键词，清理空值并保持首次出现顺序。"""
    keywords: list[str] = []
    for part in str(value or "").split("#"):
        keyword = part.strip()
        if keyword and keyword not in keywords:
            keywords.append(keyword)
    return tuple(keywords)


def _task_integer(fields: dict[str, Any], field_name: str, *, positive: bool) -> int:
    """读取数字列并拒绝小数、布尔值和越界值。"""
    value = fields.get(field_name)
    if value in (None, "") and not positive:
        return 0
    if isinstance(value, bool):
        raise ValueError(f"{field_name} 必须是整数")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} 必须是整数") from exc
    if not number.is_integer() or (positive and number <= 0) or (not positive and number < 0):
        boundary = "大于 0" if positive else "非负"
        raise ValueError(f"{field_name} 必须是{boundary}整数")
    return int(number)


def pending_task_plan(fields: dict[str, Any]) -> PendingTaskPlan:
    """把一行未采集任务转换为按关键词顺序执行的任务计划。"""
    if fields.get("采集状态") != "未采集":
        raise ValueError("只允许执行采集状态为未采集的任务")
    keywords = split_keywords(fields.get("搜索关键词"))
    if not keywords:
        raise ValueError("搜索关键词不能为空")
    sort = SORT_VALUES.get(str(fields.get("排序依据") or "综合"))
    note_type = NOTE_TYPE_VALUES.get(str(fields.get("笔记类型") or "不限"))
    if sort is None or note_type is None:
        raise ValueError(
            f"排序依据只支持：{'、'.join(SORT_VALUES)}；笔记类型只支持：{'、'.join(NOTE_TYPE_VALUES)}"
        )
    common = {
        "collect_count": _task_integer(fields, "采集数量", positive=True),
        "note_type": note_type,
        "time_filter": str(fields.get("发布时间") or "不限"),
        "min_likes": _task_integer(fields, "最低点赞数", positive=False),
        "min_collects": _task_integer(fields, "最低收藏数", positive=False),
        "min_comments": _task_integer(fields, "最低评论数", positive=False),
        "sort": sort,
    }
    configs = tuple(core.CollectorConfig(keyword=keyword, **common) for keyword in keywords)
    task_id = str(fields.get("任务ID") or "").strip() or make_task_id()
    return PendingTaskPlan(task_id, configs)


class TaskFile:
    """按表格顺序读写 `采集任务.md`；保留表格前后的其他内容。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def ensure(self) -> bool:
        """文件不存在时创建只有表头的空表，返回是否新建。"""
        if self.path.exists():
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            TASK_FILE_MARKER,
            "# 小红书采集任务",
            "",
            "新增一行并把采集状态填为“未采集”，然后说“开始笔记采集”。关键词可用 # 分隔多个。",
            "",
        ]
        self._write(lines, [], [])
        return True

    def rows(self) -> list[dict[str, str]]:
        """返回全部任务行。"""
        return self._read()[1]

    def pending(self) -> list[tuple[int, dict[str, str]]]:
        """按文件顺序返回采集状态为“未采集”的行号（从 0 起）和字段。"""
        return self._with_status("未采集")

    def collecting(self) -> list[tuple[int, dict[str, str]]]:
        """返回仍为“采集中”的行；不在运行中时通常是上次被中断留下的。"""
        return self._with_status("采集中")

    def _with_status(self, status: str) -> list[tuple[int, dict[str, str]]]:
        return [(index, row) for index, row in enumerate(self.rows()) if row["采集状态"] == status]

    def append(self, fields: dict[str, str]) -> None:
        """在表格末尾追加一行任务。"""
        prefix, rows, suffix = self._read()
        rows.append(self._complete(fields))
        self._write(prefix, rows, suffix)

    def claim(self, index: int, expected: dict[str, str], task_id: str) -> None:
        """领取第 index 行：确认仍是同一条未采集任务后写入任务ID并改为采集中。"""
        prefix, rows, suffix = self._read()
        if index >= len(rows) or rows[index]["搜索关键词"] != expected.get("搜索关键词") or rows[index][
            "采集状态"
        ] != "未采集":
            raise ValueError("采集任务表在执行期间被修改，请检查后重新运行")
        rows[index]["任务ID"] = task_id
        rows[index]["采集状态"] = "采集中"
        self._write(prefix, rows, suffix)

    def set_status(self, task_id: str, status: str) -> None:
        """按任务ID更新采集状态。"""
        if status not in TASK_STATUSES:
            raise ValueError(f"采集状态只支持：{'、'.join(TASK_STATUSES)}")
        prefix, rows, suffix = self._read()
        matches = [row for row in rows if row["任务ID"] == task_id]
        if len(matches) != 1:
            raise ValueError(f"采集任务表中找不到唯一的任务ID：{task_id}")
        matches[0]["采集状态"] = status
        self._write(prefix, rows, suffix)

    def _read(self) -> tuple[list[str], list[dict[str, str]], list[str]]:
        """拆分为表格前内容、任务行和表格后内容；表头被改动时报错。"""
        if not self.path.exists():
            return [], [], []
        lines = self.path.read_text(encoding="utf-8-sig").splitlines()
        header_index = next(
            (index for index, line in enumerate(lines) if _split_row(line) == list(TASK_FIELDS)),
            None,
        )
        if header_index is None:
            raise ValueError(f"{self.path} 缺少表头：| {' | '.join(TASK_FIELDS)} |")
        separator = _split_row(lines[header_index + 1]) if header_index + 1 < len(lines) else None
        if separator is None or len(separator) != len(TASK_FIELDS) or not all(
            set(cell) <= {"-", ":"} and cell for cell in separator
        ):
            raise ValueError(f"{self.path} 表头下一行必须是分隔线")
        rows: list[dict[str, str]] = []
        end = header_index + 2
        while end < len(lines):
            values = _split_row(lines[end])
            if values is None:
                break
            if len(values) != len(TASK_FIELDS):
                raise ValueError(f"{self.path} 第 {end + 1} 行列数应为 {len(TASK_FIELDS)}")
            rows.append(dict(zip(TASK_FIELDS, values)))
            end += 1
        return lines[:header_index], rows, lines[end:]

    def _write(self, prefix: list[str], rows: list[dict[str, str]], suffix: list[str]) -> None:
        table = [
            "| " + " | ".join(TASK_FIELDS) + " |",
            "|" + "|".join("---" for _ in TASK_FIELDS) + "|",
            *("| " + " | ".join(_escape_cell(row[name]) for name in TASK_FIELDS) + " |" for row in rows),
        ]
        text = "\n".join([*prefix, *table, *suffix]).rstrip("\n") + "\n"
        partial = self.path.with_name(f"{self.path.name}.part")
        partial.write_text(text, encoding="utf-8", newline="\n")
        partial.replace(self.path)

    @staticmethod
    def _complete(fields: dict[str, str]) -> dict[str, str]:
        unknown = set(fields) - set(TASK_FIELDS)
        if unknown:
            raise ValueError(f"任务包含未定义的列：{'、'.join(sorted(unknown))}")
        return {name: str(fields.get(name, "")) for name in TASK_FIELDS}


def _escape_cell(value: str) -> str:
    """转义表格单元格中的竖线和换行。"""
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").strip()


def _split_row(line: str) -> list[str] | None:
    """把 `| a | b |` 拆成单元格；不是表格行时返回 None。"""
    text = line.strip()
    if len(text) < 2 or not text.startswith("|") or not text.endswith("|"):
        return None
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for character in text[1:-1]:
        if escaped:
            current.append(character)
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == "|":
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(character)
    cells.append("".join(current).strip())
    return cells


def merge_keywords(existing: Any, incoming: Any) -> str:
    """合并来源关键词，保持首次出现顺序。"""
    keywords: list[str] = []
    for value in (existing, incoming):
        for keyword in str(value or "").split(","):
            cleaned = keyword.strip()
            if cleaned and cleaned not in keywords:
                keywords.append(cleaned)
    return ", ".join(keywords)


def note_fields(record: core.LocalNoteRecord, keyword: str, task_id: str) -> dict[str, object]:
    """把一篇合格笔记转换为笔记记录字段。"""
    note = record.note
    return {
        "Note ID": note.note_id,
        "作者昵称": note.author_nickname,
        "用户ID": note.user_id,
        "标题": note.title,
        "正文": note.body,
        "话题": ", ".join(note.topics),
        "点赞": note.likes or 0,
        "收藏": note.collects or 0,
        "评论": note.comments or 0,
        "转发": note.shares or 0,
        "原文链接": note.source_url,
        "来源关键词": keyword,
        "首次任务ID": task_id,
    }


def save_note_records(
    data_root: Path,
    task_id: str,
    items: Iterable[TaskNoteRecord],
    *,
    now: datetime | None = None,
) -> NoteSaveResult:
    """按 Note ID 合并本任务的多关键词来源，再与已有记录合并后追加快照。

    已有笔记保留首次任务ID，来源关键词按首次出现顺序合并。
    """
    merged: dict[str, tuple[core.LocalNoteRecord, list[str]]] = {}
    for item in items:
        note_id = item.record.note.note_id
        record, keywords = merged.setdefault(note_id, (item.record, []))
        if item.keyword and item.keyword not in keywords:
            keywords.append(item.keyword)
    if not merged:
        return NoteSaveResult(0, 0)
    store = LocalRecordStore(Path(data_root), NOTE_SCHEMA)
    existing = store.latest()
    updated_at = (now or datetime.now(timezone.utc)).astimezone()
    created = updated = 0
    for note_id, (record, keywords) in merged.items():
        fields = note_fields(record, ", ".join(keywords), task_id)
        previous = existing.get(note_id)
        if previous is None:
            created += 1
        else:
            updated += 1
            fields["来源关键词"] = merge_keywords(previous.get("来源关键词"), fields["来源关键词"])
            fields["首次任务ID"] = previous.get("首次任务ID") or task_id
        store.append(fields, updated_at=updated_at)
    return NoteSaveResult(created, updated)
