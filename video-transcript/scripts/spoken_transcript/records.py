"""本地结构化记录：追加写 JSONL 快照，并输出字段定义，供以后接入其他写入方式。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .workflow import TranscriptJobResult

RECORDS_DIR_NAME = "_records"
FIELD_TYPES = frozenset({"text", "number", "single_select", "multi_select", "datetime", "url"})


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """一个记录字段的名称、中立类型和可选项。"""

    name: str
    type: str
    options: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.type not in FIELD_TYPES:
            raise ValueError(f"字段“{self.name}”类型无效：{self.type}")

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"name": self.name, "type": self.type}
        if self.options:
            data["options"] = list(self.options)
        return data


@dataclass(frozen=True, slots=True)
class RecordSchema:
    """一类记录的名称、版本、主键字段和字段列表。"""

    name: str
    version: int
    key_fields: tuple[str, ...]
    fields: tuple[FieldSpec, ...]

    def field_names(self) -> tuple[str, ...]:
        return tuple(field.name for field in self.fields)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.name,
            "version": self.version,
            "key_fields": list(self.key_fields),
            "fields": [field.to_dict() for field in self.fields],
        }


class LocalRecordStore:
    """把一类记录追加到 `<根目录>/_records/<schema>.jsonl`，同一主键以最后一行为准。"""

    def __init__(self, root: Path, schema: RecordSchema) -> None:
        self.schema = schema
        self.directory = Path(root) / RECORDS_DIR_NAME
        self.path = self.directory / f"{schema.name}.jsonl"
        self.schema_path = self.directory / f"{schema.name}.schema.json"

    def append(self, fields: Mapping[str, Any], *, updated_at: datetime) -> Path:
        """校验字段后追加一行完整快照，并刷新字段定义文件。"""

        unknown = [name for name in fields if name not in self.schema.field_names()]
        if unknown:
            raise ValueError(f"{self.schema.name} 记录包含未定义字段：{'、'.join(unknown)}")
        complete = {name: fields.get(name) for name in self.schema.field_names()}
        key_parts = [
            "" if complete[name] is None else str(complete[name]).strip()
            for name in self.schema.key_fields
        ]
        if not all(key_parts):
            key_names = "、".join(self.schema.key_fields)
            raise ValueError(f"{self.schema.name} 记录主键字段为空：{key_names}")
        line = {
            "schema": self.schema.name,
            "version": self.schema.version,
            "key": ":".join(key_parts),
            "updated_at": updated_at.isoformat(timespec="seconds"),
            "fields": complete,
        }
        self.directory.mkdir(parents=True, exist_ok=True)
        self.schema_path.write_text(
            json.dumps(self.schema.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        return self.path

    def latest(self) -> dict[str, dict[str, Any]]:
        """按首次出现顺序返回每个主键的最新字段；没有记录文件时返回空字典。"""

        if not self.path.is_file():
            return {}
        records: dict[str, dict[str, Any]] = {}
        for number, text in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not text.strip():
                continue
            try:
                line = json.loads(text)
                key = str(line["key"])
                fields = dict(line["fields"])
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"{self.path} 第 {number} 行不是有效记录：{exc}") from exc
            records[key] = fields
        return records


TRANSCRIPT_SCHEMA = RecordSchema(
    name="transcript",
    version=1,
    key_fields=("平台", "作品ID"),
    fields=(
        FieldSpec("口播文案", "text"),
        FieldSpec("平台", "single_select", ("douyin", "wechat_channels", "xiaohongshu")),
        FieldSpec("作品ID", "text"),
        FieldSpec("标题", "text"),
        FieldSpec("作者", "text"),
        FieldSpec("原链接", "url"),
        FieldSpec("时长（秒）", "number"),
        FieldSpec("采集时间", "datetime"),
    ),
)


def transcript_fields(result: TranscriptJobResult, collected_at: datetime) -> dict[str, Any]:
    """把一次提取结果转换为逐字稿记录字段；作品 ID 为空时用原链接兜底作为主键。"""

    duration = result.media.duration_seconds
    if duration is None:
        duration = result.transcription.duration_seconds
    return {
        "口播文案": result.transcription.text,
        "平台": result.media.platform.value,
        "作品ID": result.media.platform_id.strip() or result.media.source_url,
        "标题": result.media.title,
        "作者": result.media.author,
        "原链接": result.media.source_url,
        "时长（秒）": duration,
        "采集时间": collected_at.isoformat(timespec="seconds"),
    }
