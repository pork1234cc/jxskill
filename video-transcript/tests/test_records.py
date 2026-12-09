"""本地结构化记录测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from spoken_transcript.models import MediaDescriptor, Platform, TranscriptionResult
from spoken_transcript.records import (
    TRANSCRIPT_SCHEMA,
    FieldSpec,
    LocalRecordStore,
    RecordSchema,
    transcript_fields,
)
from spoken_transcript.workflow import TranscriptJobResult

CHINA = timezone(timedelta(hours=8))
SCHEMA = RecordSchema(
    name="demo.item",
    version=1,
    key_fields=("平台", "作品ID"),
    fields=(
        FieldSpec("平台", "single_select", ("douyin", "xiaohongshu")),
        FieldSpec("作品ID", "text"),
        FieldSpec("点赞", "number"),
    ),
)


def test_append_writes_snapshot_line_and_schema(tmp_path: Path) -> None:
    """追加记录时应写一行完整快照，并输出字段定义。"""

    store = LocalRecordStore(tmp_path, SCHEMA)
    path = store.append(
        {"平台": "douyin", "作品ID": "123", "点赞": 5},
        updated_at=datetime(2026, 12, 9, 10, 0, tzinfo=CHINA),
    )

    assert path == tmp_path / "_records" / "demo.item.jsonl"
    line = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert line == {
        "schema": "demo.item",
        "version": 1,
        "key": "douyin:123",
        "updated_at": "2026-12-09T10:00:00+08:00",
        "fields": {"平台": "douyin", "作品ID": "123", "点赞": 5},
    }
    schema_path = tmp_path / "_records" / "demo.item.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    assert schema["key_fields"] == ["平台", "作品ID"]
    assert schema["fields"][0] == {
        "name": "平台",
        "type": "single_select",
        "options": ["douyin", "xiaohongshu"],
    }
    assert schema["fields"][1] == {"name": "作品ID", "type": "text"}


def test_append_fills_missing_fields_with_null(tmp_path: Path) -> None:
    """未提供的字段写成 null，保证每行字段齐全。"""

    path = LocalRecordStore(tmp_path, SCHEMA).append(
        {"平台": "douyin", "作品ID": "1"},
        updated_at=datetime(2026, 12, 9, tzinfo=CHINA),
    )

    line = json.loads(path.read_text(encoding="utf-8"))
    assert line["fields"]["点赞"] is None


def test_append_rejects_unknown_field_and_empty_key(tmp_path: Path) -> None:
    """未定义字段或主键为空时拒绝写入。"""

    store = LocalRecordStore(tmp_path, SCHEMA)
    now = datetime(2026, 12, 9, tzinfo=CHINA)
    with pytest.raises(ValueError, match="未定义字段"):
        store.append({"平台": "douyin", "作品ID": "1", "收藏": 1}, updated_at=now)
    with pytest.raises(ValueError, match="主键字段为空"):
        store.append({"平台": "douyin", "作品ID": " "}, updated_at=now)
    assert not (tmp_path / "_records" / "demo.item.jsonl").exists()


def test_latest_keeps_last_snapshot_per_key(tmp_path: Path) -> None:
    """同一主键以最后一行为准。"""

    store = LocalRecordStore(tmp_path, SCHEMA)
    now = datetime(2026, 12, 9, tzinfo=CHINA)
    store.append({"平台": "douyin", "作品ID": "1", "点赞": 1}, updated_at=now)
    store.append({"平台": "douyin", "作品ID": "2", "点赞": 2}, updated_at=now)
    store.append({"平台": "douyin", "作品ID": "1", "点赞": 9}, updated_at=now)

    latest = store.latest()
    assert list(latest) == ["douyin:1", "douyin:2"]
    assert latest["douyin:1"]["点赞"] == 9


def test_latest_returns_empty_without_file_and_reports_bad_line(tmp_path: Path) -> None:
    """没有记录文件时返回空；损坏行报告行号，不静默跳过。"""

    store = LocalRecordStore(tmp_path, SCHEMA)
    assert store.latest() == {}
    store.path.parent.mkdir(parents=True)
    store.path.write_text('{"key": "a", "fields": {}}\nnot-json\n', encoding="utf-8")
    with pytest.raises(ValueError, match="第 2 行"):
        store.latest()


def test_transcript_fields_use_media_duration_then_asr_duration() -> None:
    """逐字稿记录字段沿用原表字段名，时长优先取媒体时长。"""

    media = MediaDescriptor(
        provider="fake",
        platform=Platform.XIAOHONGSHU,
        source_url="https://xhslink.com/o/a",
        platform_id="note-1",
        download_url="https://cdn.example/v.mp4",
        title="标题",
        author="作者",
    )
    transcription = TranscriptionResult(
        provider="fake-asr",
        model="m",
        language="zh",
        text="口播",
        duration_seconds=12.5,
    )
    collected_at = datetime(2026, 12, 9, 8, 30, tzinfo=CHINA)

    fields = transcript_fields(TranscriptJobResult(media, transcription, "口播"), collected_at)

    assert fields == {
        "口播文案": "口播",
        "平台": "xiaohongshu",
        "作品ID": "note-1",
        "标题": "标题",
        "作者": "作者",
        "原链接": "https://xhslink.com/o/a",
        "时长（秒）": 12.5,
        "采集时间": "2026-12-09T08:30:00+08:00",
    }
    assert {field.name for field in TRANSCRIPT_SCHEMA.fields} == set(fields)
