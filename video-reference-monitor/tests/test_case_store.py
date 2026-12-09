from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from article_monitor.case_store import (
    CHINA_TIMEZONE,
    CaseRecordError,
    append_case_record,
    build_case_record_from_markdown,
)

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass

MONITOR_MARKDOWN = """# 测试标题

## 基础信息

| 字段 | 内容 |
|---|---|
| 案例 ID | douyin_123 |
| 发现时间 | 2026-08-26 12:00:00 |
| 平台 | 抖音 |
| 作者 | 测试作者 |
| 标题/描述 | 测试\\|标题 |
| 点赞 | 10 |
| 收藏 | 20 |
| 评论 | 30 |
| 转发 | 600 |
| 原始链接 | https://www.douyin.com/video/123 |
| 时长 | 00:01 |

## 清洗逐字稿

第一段。

第二段。

## 分句逐字稿

- [00:00 - 00:01] 第一段。
"""

MANUAL_MARKDOWN = """# 测试书名

## 基础信息

| 字段 | 内容 |
|---|---|
| 案例 ID | wechat_channels_456 |
| 采集时间 | 2026-08-25 09:30:00 |
| 原始链接 | https://weixin.qq.com/sph/test |
| 平台 | wechat_channels |
| 作者 | 视频号作者 |
| 书名 | 测试书名 |
| 标题/描述 | 描述 |
| 话题 | #读书 #养生 |
| 点赞 | 1,234 |
| 收藏 |  |
| 评论 | 3 |
| 转发 | 4 |
| 时长 |  |

## 清洗逐字稿

-
"""

NOW = datetime(2026, 8, 26, 13, 0, 0, tzinfo=CHINA_TIMEZONE)


class CaseRecordTests(unittest.TestCase):
    def write(self, directory: str, text: str) -> Path:
        path = Path(directory) / "案例.md"
        path.write_text(text, encoding="utf-8")
        return path

    def test_reads_monitor_markdown(self) -> None:
        """监控 Markdown 应还原转义竖线、互动数和清洗逐字稿。"""

        with tempfile.TemporaryDirectory() as temp_value:
            record = build_case_record_from_markdown(self.write(temp_value, MONITOR_MARKDOWN))

        self.assertEqual(record.case_id, "douyin_123")
        self.assertEqual(record.platform, "douyin")
        self.assertEqual(record.collected_at, "2026-08-26 12:00:00")
        self.assertEqual(record.title, "测试|标题")
        self.assertEqual(record.forward_count, 600)
        self.assertEqual(record.clean_transcript, "第一段。\n\n第二段。")

    def test_reads_book_name_and_topics_from_manual_markdown(self) -> None:
        """手动提取 Markdown 的书名和话题也要进入记录。"""

        with tempfile.TemporaryDirectory() as temp_value:
            fields = build_case_record_from_markdown(
                self.write(temp_value, MANUAL_MARKDOWN)
            ).to_fields()

        self.assertEqual(fields["案例"], "测试书名｜视频号作者｜2026-08-25 09:30:00")
        self.assertEqual(fields["采集时间"], "2026-08-25T09:30:00+08:00")
        self.assertEqual(fields["平台"], "wechat_channels")
        self.assertEqual(fields["话题"], ["#读书", "#养生"])
        self.assertEqual(fields["点赞"], 1234)
        self.assertIsNone(fields["收藏"])
        self.assertEqual(fields["清洗逐字稿"], "")

    def test_minimal_markdown_only_needs_case_id(self) -> None:
        """只有案例 ID 的旧文件也能生成记录，缺失时间写 null。"""

        with tempfile.TemporaryDirectory() as temp_value:
            path = self.write(temp_value, "| 案例 ID | douyin_9 |\n")
            fields = build_case_record_from_markdown(path).to_fields()

        self.assertEqual(fields["案例 ID"], "douyin_9")
        self.assertIsNone(fields["采集时间"])
        self.assertIsNone(fields["原始链接"])

    def test_rejects_missing_or_unknown_case_id(self) -> None:
        """缺少案例 ID 或平台前缀无效时报错。"""

        with tempfile.TemporaryDirectory() as temp_value:
            with self.assertRaisesRegex(CaseRecordError, "缺少案例 ID"):
                build_case_record_from_markdown(self.write(temp_value, "| 作者 | 甲 |\n"))
            with self.assertRaisesRegex(CaseRecordError, "平台无效"):
                build_case_record_from_markdown(self.write(temp_value, "| 案例 ID | x_1 |\n"))

    def test_append_writes_snapshot_and_schema_under_records(self) -> None:
        """追加记录写到 `_records/monitor.case.jsonl`，同时输出字段定义。"""

        with tempfile.TemporaryDirectory() as temp_value:
            root = Path(temp_value)
            path = self.write(temp_value, MONITOR_MARKDOWN)
            append_case_record(path, root, NOW)
            append_case_record(path, root, NOW)
            lines = (root / "_records" / "monitor.case.jsonl").read_text(
                encoding="utf-8"
            ).splitlines()
            schema = json.loads(
                (root / "_records" / "monitor.case.schema.json").read_text(encoding="utf-8")
            )

        self.assertEqual(len(lines), 2)
        line = json.loads(lines[0])
        self.assertEqual(line["schema"], "monitor.case")
        self.assertEqual(line["key"], "douyin_123")
        self.assertEqual(line["updated_at"], "2026-08-26T13:00:00+08:00")
        self.assertEqual(line["fields"]["转发"], 600)
        self.assertEqual(schema["key_fields"], ["案例 ID"])

    def test_append_reports_unreadable_markdown(self) -> None:
        """Markdown 不存在时报错，不写记录。"""

        with tempfile.TemporaryDirectory() as temp_value:
            root = Path(temp_value)
            with self.assertRaisesRegex(CaseRecordError, "无法读取本地案例"):
                append_case_record(root / "不存在.md", root, NOW)
            self.assertFalse((root / "_records").exists())


if __name__ == "__main__":
    unittest.main()
