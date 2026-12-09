import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
SCRIPT_PATH = SCRIPTS_DIR / "local_tasks.py"
SPEC = importlib.util.spec_from_file_location("xiaohongshu_local_tasks", SCRIPT_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

NOTE_ID = "697c0eee000000000a03c301"
HEADER = "| " + " | ".join(MODULE.TASK_FIELDS) + " |"
SEPARATOR = "|" + "|".join("---" for _ in MODULE.TASK_FIELDS) + "|"


def config():
    return MODULE.core.CollectorConfig(
        keyword="AI编程",
        collect_count=5,
        note_type="image",
        time_filter="一周内",
        min_likes=100,
        min_collects=None,
        min_comments=20,
        sort="likes",
    )


def record(note_id=NOTE_ID, likes=300):
    note = MODULE.core.NormalizedNote(
        note_id=note_id,
        note_type="image",
        publish_time=datetime(2026, 9, 1, tzinfo=timezone.utc),
        likes=likes,
        collects=80,
        comments=30,
        shares=10,
        title="AI 编程实践",
        body="正文",
        topics=("AI", "编程"),
        author_nickname="作者",
        user_id="user-1",
        source_url=f"https://www.xiaohongshu.com/explore/{note_id}",
        raw={},
    )
    return MODULE.core.LocalNoteRecord(note, (), {})


def task_row(**overrides):
    fields = {
        "任务ID": "",
        "搜索关键词": "AI工具# AI编程 ##AI工具",
        "排序依据": "最多点赞",
        "笔记类型": "图文",
        "发布时间": "一周内",
        "采集数量": "40",
        "最低点赞数": "100",
        "最低收藏数": "",
        "最低评论数": "20",
        "采集状态": "未采集",
    }
    fields.update(overrides)
    return fields


class TaskPlanTests(unittest.TestCase):
    def test_task_fields_use_table_labels(self):
        fields = MODULE.task_fields(config(), "xhs-task-1")

        self.assertEqual(tuple(fields), MODULE.TASK_FIELDS)
        self.assertEqual(fields["排序依据"], "最多点赞")
        self.assertEqual(fields["笔记类型"], "图文")
        self.assertEqual(fields["最低收藏数"], "0")
        self.assertEqual(fields["采集状态"], "采集中")

    def test_pending_task_splits_hash_keywords_and_applies_count_per_keyword(self):
        plan = MODULE.pending_task_plan(task_row(任务ID="xhs-task-1"))

        self.assertEqual(plan.task_id, "xhs-task-1")
        self.assertEqual([item.keyword for item in plan.configs], ["AI工具", "AI编程"])
        self.assertEqual([item.collect_count for item in plan.configs], [40, 40])
        self.assertTrue(all(item.min_collects == 0 for item in plan.configs))
        self.assertTrue(all(item.time_filter == "一周内" for item in plan.configs))

    def test_pending_task_generates_missing_task_id_and_defaults_blank_options(self):
        row = task_row(排序依据="", 笔记类型="")
        with patch.object(MODULE, "make_task_id", return_value="xhs-generated"):
            plan = MODULE.pending_task_plan(row)

        self.assertEqual(plan.task_id, "xhs-generated")
        self.assertEqual(plan.configs[0].sort, "general")
        self.assertEqual(plan.configs[0].note_type, "all")

    def test_pending_task_rejects_invalid_values(self):
        for overrides, message in (
            ({"搜索关键词": " # "}, "搜索关键词不能为空"),
            ({"排序依据": "随便"}, "排序依据只支持"),
            ({"采集数量": "0"}, "采集数量 必须是大于 0"),
            ({"最低点赞数": "1.5"}, "最低点赞数 必须是非负"),
            ({"采集状态": "成功"}, "未采集"),
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaisesRegex(ValueError, message):
                    MODULE.pending_task_plan(task_row(**overrides))


class TaskFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "采集任务.md"
        self.tasks = MODULE.TaskFile(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_ensure_creates_empty_table_once(self):
        self.assertTrue(self.tasks.ensure())
        self.assertFalse(self.tasks.ensure())

        text = self.path.read_text(encoding="utf-8")
        self.assertIn(MODULE.TASK_FILE_MARKER, text)
        self.assertIn(HEADER, text)
        self.assertEqual(self.tasks.rows(), [])

    def test_pending_claim_and_status_update_keep_other_content(self):
        self.path.write_text(
            "\n".join(
                [
                    "# 我的任务",
                    "",
                    HEADER,
                    SEPARATOR,
                    "| xhs-done | 旧词 | 综合 | 不限 | 不限 | 10 | 0 | 0 | 0 | 成功 |",
                    "|  | AI\\|工具 | 综合 | 不限 | 不限 | 5 |  |  |  | 未采集 |",
                    "",
                    "备注：保留这行",
                ]
            ),
            encoding="utf-8",
        )

        pending = self.tasks.pending()
        self.assertEqual([index for index, _ in pending], [1])
        index, fields = pending[0]
        self.assertEqual(fields["搜索关键词"], "AI|工具")

        self.tasks.claim(index, fields, "xhs-new")
        self.tasks.set_status("xhs-new", "部分成功")

        rows = self.tasks.rows()
        self.assertEqual(rows[1]["任务ID"], "xhs-new")
        self.assertEqual(rows[1]["采集状态"], "部分成功")
        self.assertEqual(rows[0]["采集状态"], "成功")
        text = self.path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# 我的任务\n"))
        self.assertIn("AI\\|工具", text)
        self.assertIn("备注：保留这行", text)

    def test_claim_rejects_row_changed_during_run(self):
        self.tasks.ensure()
        self.tasks.append(task_row(搜索关键词="原词"))
        index, fields = self.tasks.pending()[0]
        changed = dict(fields, 搜索关键词="别的词")

        with self.assertRaisesRegex(ValueError, "被修改"):
            self.tasks.claim(index, changed, "xhs-1")

    def test_append_and_status_require_known_values(self):
        self.tasks.ensure()
        with self.assertRaisesRegex(ValueError, "未定义的列"):
            self.tasks.append({"备注": "x"})
        self.tasks.append(MODULE.task_fields(config(), "xhs-1"))
        with self.assertRaisesRegex(ValueError, "采集状态只支持"):
            self.tasks.set_status("xhs-1", "完成")
        with self.assertRaisesRegex(ValueError, "找不到唯一的任务ID"):
            self.tasks.set_status("xhs-missing", "成功")

    def test_changed_header_is_reported(self):
        self.path.write_text("| 任务ID | 关键词 |\n|---|---|\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "缺少表头"):
            self.tasks.rows()


class NoteRecordTests(unittest.TestCase):
    def test_note_fields_use_record_schema(self):
        fields = MODULE.note_fields(record(), "AI编程", "xhs-task-1")

        self.assertEqual(set(fields), {field.name for field in MODULE.NOTE_SCHEMA.fields})
        self.assertEqual(fields["话题"], "AI, 编程")

    def test_save_merges_task_keywords_then_keeps_first_task_on_later_runs(self):
        with tempfile.TemporaryDirectory() as temp_value:
            root = Path(temp_value)
            first = MODULE.save_note_records(
                root,
                "xhs-task-1",
                [
                    MODULE.TaskNoteRecord("AI工具", record()),
                    MODULE.TaskNoteRecord("AI编程", record()),
                ],
            )
            second = MODULE.save_note_records(
                root,
                "xhs-task-2",
                [MODULE.TaskNoteRecord("效率工具", record(likes=999))],
            )
            lines = (root / "_records" / "xiaohongshu.note.jsonl").read_text(
                encoding="utf-8"
            ).splitlines()

        self.assertEqual((first.created, first.updated), (1, 0))
        self.assertEqual((second.created, second.updated), (0, 1))
        latest = json.loads(lines[-1])["fields"]
        self.assertEqual(latest["来源关键词"], "AI工具, AI编程, 效率工具")
        self.assertEqual(latest["首次任务ID"], "xhs-task-1")
        self.assertEqual(latest["点赞"], 999)

    def test_save_without_notes_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temp_value:
            result = MODULE.save_note_records(Path(temp_value), "xhs-task-1", [])
            self.assertFalse((Path(temp_value) / "_records").exists())

        self.assertEqual((result.created, result.updated), (0, 0))


if __name__ == "__main__":
    unittest.main()
