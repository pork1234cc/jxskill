"""从本地案例 Markdown 生成结构化案例记录，并追加到项目 `_records/`。"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .profile_data import feed_info
from .records import CASE_SCHEMA, LocalRecordStore

CHINA_TIMEZONE = timezone(timedelta(hours=8))
SUPPORTED_PLATFORMS = ("wechat_channels", "douyin")


class CaseRecordError(RuntimeError):
    """表示本地案例无法转换为结构化记录。"""


@dataclass(frozen=True, slots=True)
class CaseRecord:
    """描述一条对标案例的结构化字段。"""

    case_id: str
    collected_at: str
    source_url: str
    platform: str
    author: str
    book_name: str
    title: str
    topics: tuple[str, ...]
    like_count: int | None
    favorite_count: int | None
    comment_count: int | None
    forward_count: int | None
    duration: str
    clean_transcript: str

    def to_fields(self) -> dict[str, Any]:
        """转换为 `monitor.case` 记录字段；按用户要求不写“类目”。"""

        return {
            "案例": self._primary_value(),
            "案例 ID": self.case_id.strip(),
            "采集时间": _iso_datetime(self.collected_at),
            "原始链接": self.source_url.strip() or None,
            "平台": self.platform.strip(),
            "作者": self.author.strip(),
            "书名": self.book_name.strip(),
            "标题/描述": self.title.strip(),
            "话题": [item.strip() for item in self.topics if item.strip()],
            "点赞": self.like_count,
            "收藏": self.favorite_count,
            "评论": self.comment_count,
            "转发": self.forward_count,
            "时长": self.duration.strip(),
            "清洗逐字稿": self.clean_transcript.strip(),
        }

    def _primary_value(self) -> str:
        """生成方便人工浏览的标题内容。"""

        title = self.book_name.strip() or self.title.strip() or self.case_id.strip()
        parts = (title, self.author.strip(), self.collected_at.strip())
        return "｜".join(part for part in parts if part)


def build_case_id(profile: dict[str, Any], source_url: str) -> str:
    """根据平台和视频对象 ID 生成稳定案例 ID。"""

    platform = str(profile.get("platform") or "video").strip().lower() or "video"
    object_id = str(feed_info(profile).get("objectId") or "").strip()
    if not object_id:
        normalized = source_url.strip().rstrip("/").lower()
        object_id = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
    return f"{platform}_{object_id}"


def build_case_record_from_markdown(path: Path | str) -> CaseRecord:
    """从手动提取或监控生成的本地 Markdown 读取案例字段。"""

    markdown_path = Path(path)
    try:
        text = markdown_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise CaseRecordError(f"无法读取本地案例：{markdown_path}") from exc
    fields = _markdown_table_fields(text)
    case_id = fields.get("案例 ID", "").strip()
    if not case_id:
        raise CaseRecordError(f"本地案例缺少案例 ID：{markdown_path}")
    platform = next(
        (name for name in SUPPORTED_PLATFORMS if case_id.startswith(f"{name}_")),
        "",
    )
    if not platform:
        raise CaseRecordError(f"本地案例 ID 平台无效：{case_id}")
    collected_at = (
        fields.get("发现时间")
        or fields.get("采集时间")
        or fields.get("数据更新时间")
        or ""
    ).strip()
    return CaseRecord(
        case_id=case_id,
        collected_at=collected_at,
        source_url=fields.get("原始链接", ""),
        platform=platform,
        author=fields.get("作者", ""),
        book_name=fields.get("书名", ""),
        title=fields.get("标题/描述", ""),
        topics=tuple(fields.get("话题", "").split()),
        like_count=_markdown_count(fields.get("点赞")),
        favorite_count=_markdown_count(fields.get("收藏")),
        comment_count=_markdown_count(fields.get("评论")),
        forward_count=_markdown_count(fields.get("转发")),
        duration=fields.get("时长", ""),
        clean_transcript=_markdown_section(text, "清洗逐字稿"),
    )


def append_case_record(
    markdown_path: Path | str,
    records_root: Path | str,
    updated_at: datetime,
) -> Path:
    """读取本地案例 Markdown，并向 `<records_root>/_records/monitor.case.jsonl` 追加快照。"""

    record = build_case_record_from_markdown(markdown_path)
    try:
        return LocalRecordStore(Path(records_root), CASE_SCHEMA).append(
            record.to_fields(),
            updated_at=updated_at,
        )
    except ValueError as exc:
        raise CaseRecordError(str(exc)) from exc


def _iso_datetime(value: str) -> str | None:
    """把东八区 `YYYY-MM-DD HH:MM:SS` 转为 ISO 8601；空值返回 None。"""

    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CHINA_TIMEZONE)
    except ValueError as exc:
        raise CaseRecordError(f"采集时间格式无效：{value}") from exc
    return parsed.isoformat(timespec="seconds")


def _markdown_table_fields(text: str) -> dict[str, str]:
    """读取案例 Markdown 的两列表格，并还原转义的竖线。"""

    fields: dict[str, str] = {}
    for line in text.splitlines():
        protected = line.replace("\\|", "\0")
        parts = protected.split("|")
        if len(parts) != 4 or parts[0].strip() or parts[-1].strip():
            continue
        label = parts[1].replace("\0", "|").strip()
        value = parts[2].replace("\0", "|").strip()
        if label and label not in {"字段", "---"}:
            fields[label] = "" if value == "-" else value
    return fields


def _markdown_section(text: str, heading: str) -> str:
    """读取指定二级标题下、下一个二级标题前的正文。"""

    pattern = re.compile(
        rf"^##\s+{re.escape(heading)}\s*$\n(.*?)(?=^##\s+|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(text.replace("\r\n", "\n"))
    value = match.group(1).strip() if match else ""
    return "" if value == "-" else value


def _markdown_count(value: str | None) -> int | None:
    """把 Markdown 中可选的互动数转换为整数。"""

    try:
        return int(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
