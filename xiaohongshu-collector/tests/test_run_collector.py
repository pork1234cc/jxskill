import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
SCRIPT_PATH = SCRIPTS_DIR / "run_collector.py"
SPEC = importlib.util.spec_from_file_location("xiaohongshu_run_collector", SCRIPT_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

NOTE_1 = "697c0eee000000000a03c301"
NOTE_2 = "697c0eee000000000a03c302"
NOTE_3 = "697c0eee000000000a03c303"
NOW = int(datetime.now(timezone.utc).timestamp() * 1000)


def search_card(note_id, likes=None):
    card = {"id": note_id, "type": "normal", "time": NOW}
    if likes is not None:
        card.update({"liked_count": likes, "collected_count": 0, "comments_count": 0})
    return card


def detail(note_id, likes=150):
    return {
        "code": 200,
        "data": {
            "data": {
                "note_list": [
                    {
                        "id": note_id,
                        "type": "normal",
                        "time": NOW,
                        "title": f"标题-{note_id[-1]}",
                        "desc": "正文",
                        "liked_count": likes,
                        "collected_count": 0,
                        "comments_count": 2,
                        "shared_count": 1,
                        "images_list": [],
                    }
                ]
            }
        },
    }


def comment_page(note_id, page):
    return {
        "code": 200,
        "data": {
            "data": {
                "comments": [
                    {"id": f"{note_id}-c{page}-1", "content": "评论1"},
                    {"id": f"{note_id}-c{page}-2", "content": "评论2"},
                ],
                "cursor": f"cursor-{page}",
                "index": page * 10,
                "has_more": page == 1,
            }
        },
    }


class FakeTikHubClient:
    def __init__(self):
        self.request_attempts = 0
        self.endpoints = []
        self.comment_pages = {NOTE_1: 0, NOTE_2: 0, NOTE_3: 0}

    def request(self, endpoint, params):
        self.request_attempts += 1
        self.endpoints.append(endpoint)
        if endpoint == "search_notes":
            cards = [search_card(NOTE_1, 1), search_card(NOTE_2, 150), search_card(NOTE_3, 200)]
            return {"code": 200, "data": {"items": [{"model_type": "note", "note": item} for item in cards]}}
        if endpoint == "get_image_note_detail":
            return detail(params["note_id"])
        note_id = params["note_id"]
        self.comment_pages[note_id] += 1
        return comment_page(note_id, self.comment_pages[note_id])


class RunnerTests(unittest.TestCase):
    def test_load_token_reads_project_tikhub_api_key(self):
        """采集器应读取项目统一使用的 TIKHUB_API_KEY。"""
        env_path = Path("project.env")
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(Path, "is_file", return_value=True):
                with patch.object(Path, "read_text", return_value="TIKHUB_API_KEY=file-key\n"):
                    self.assertEqual(MODULE.load_token(env_path), "file-key")

    def test_runner_filters_before_detail_and_stops_after_scanned_count(self):
        config = MODULE.core.CollectorConfig(
            keyword="AI公众号",
            collect_count=3,
            time_filter="不限",
            min_likes=100,
            min_collects=None,
            min_comments=None,
        )
        client = FakeTikHubClient()
        local = MODULE.core.LocalWriteResult(Path("fixtures/结果"), Path("detail.md"), Path("comment.md"), 0, ())
        with patch.object(MODULE.core.LocalResultWriter, "write", return_value=local):
            result = MODULE.XiaohongshuRunner(config, client).run()
        self.assertEqual(result.scanned, 3)
        self.assertEqual(result.search_filtered, 1)
        self.assertEqual(result.qualified, 2)
        self.assertEqual(len(result.records), 2)
        self.assertEqual([record.note.likes for record in result.records], [150, 200])
        self.assertEqual([record.note.comments for record in result.records], [0, 0])
        self.assertEqual([len(record.comments) for record in result.records], [0, 0])
        self.assertNotIn("get_note_comments", client.endpoints)
        self.assertEqual(result.request_attempts, 3)
        self.assertEqual(result.stop_reason, "COLLECT_COUNT_REACHED")

    def test_cli_maps_collect_count_time_filter_and_none_thresholds(self):
        args = MODULE.parse_args(
            [
                "collect",
                "AI公众号",
                "--count",
                "5",
                "--time-filter",
                "不限",
                "--min-likes",
                "none",
            ]
        )
        (config,) = MODULE.configs_from_args(args)
        self.assertEqual(config.collect_count, 5)
        self.assertEqual(config.time_filter, "不限")
        self.assertIsNone(config.min_likes)
        self.assertFalse(hasattr(config, "metric_logic"))

    def test_cli_accepts_chinese_labels_for_note_type_and_sort(self):
        """--note-type、--sort 同时接受任务表使用的中文标签和英文值。"""
        for note_type, sort, expected in (
            ("视频", "最多点赞", ("video", "likes")),
            ("图文", "最新", ("image", "latest")),
            ("不限", "综合", ("all", "general")),
            ("video", "collects", ("video", "collects")),
        ):
            with self.subTest(note_type=note_type, sort=sort):
                args = MODULE.parse_args(["collect", "词", "--note-type", note_type, "--sort", sort])
                (config,) = MODULE.configs_from_args(args)
                self.assertEqual((config.note_type, config.sort), expected)
        defaults = MODULE.configs_from_args(MODULE.parse_args(["collect", "词"]))[0]
        self.assertEqual((defaults.note_type, defaults.sort), ("all", "general"))
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            MODULE.parse_args(["collect", "词", "--sort", "随便"])

    def test_collect_args_split_hash_keywords(self):
        args = MODULE.parse_args(["collect", "AI工具# AI编程 ##AI工具", "--count", "3"])

        configs = MODULE.configs_from_args(args)

        self.assertEqual([item.keyword for item in configs], ["AI工具", "AI编程"])
        self.assertEqual([item.collect_count for item in configs], [3, 3])
        with self.assertRaisesRegex(ValueError, "搜索关键词不能为空"):
            MODULE.configs_from_args(MODULE.parse_args(["collect", " # "]))

    def test_runner_reports_detail_with_mismatched_note_id_as_error(self):
        """详情 Note ID 不合法或与搜索卡片对不上时计入异常，不进入结果。"""

        class MismatchClient(FakeTikHubClient):
            def request(self, endpoint, params):
                if endpoint == "get_image_note_detail":
                    self.request_attempts += 1
                    wrong = NOTE_3 if params["note_id"] == NOTE_2 else "invalid-id"
                    return detail(wrong)
                return super().request(endpoint, params)

        config = MODULE.core.CollectorConfig(
            keyword="词",
            collect_count=3,
            min_likes=100,
            min_collects=None,
            min_comments=None,
        )
        local = MODULE.core.LocalWriteResult(Path("fixtures/结果"), Path("detail.md"), None, 0, ())
        with patch.object(MODULE.core.LocalResultWriter, "write", return_value=local):
            result = MODULE.XiaohongshuRunner(config, MismatchClient()).run()

        self.assertEqual(result.records, ())
        self.assertEqual(len(result.errors), 2)
        self.assertTrue(all("详情 Note ID" in error for error in result.errors))

    def test_request_upper_bound_counts_one_search_request_per_twenty_cards(self):
        self.assertEqual(MODULE.maximum_request_attempts(5), 6)
        self.assertEqual(MODULE.maximum_request_attempts(40), 42)

    def test_cli_no_longer_exposes_metric_logic(self):
        args = MODULE.parse_args(["collect", "词", "--count", "5"])
        self.assertNotIn("metric_logic", vars(args))
        self.assertNotIn("comments_per_note", vars(args))

    def local_result(self, *records, errors=()):
        local = MODULE.core.LocalWriteResult(Path("fixtures/结果"), Path("detail.md"), Path("comment.md"), 0, ())
        return MODULE.RunResult(tuple(records), local, 5, len(records), 0, 0, 1, "SEARCH_EXHAUSTED", tuple(errors))

    def note_record(self, note_id=NOTE_1):
        note = MODULE.core.NormalizedNote(
            note_id=note_id,
            note_type="image",
            publish_time=None,
            likes=150,
            collects=150,
            comments=30,
            shares=1,
            title="标题",
            body="正文",
            topics=(),
            author_nickname="作者",
            user_id="user-1",
            source_url=f"https://www.xiaohongshu.com/explore/{note_id}",
            raw={},
        )
        return MODULE.core.LocalNoteRecord(note, (), {})

    def run_main(self, arguments, result=None, side_effect=None):
        with (
            patch.object(MODULE, "load_token", return_value="token"),
            patch.object(MODULE, "TikHubClient") as tikhub,
            patch.object(MODULE, "XiaohongshuRunner") as runner,
        ):
            tikhub.return_value.request_attempts = 0
            if side_effect is not None:
                runner.return_value.run.side_effect = side_effect
            else:
                runner.return_value.run.return_value = result
            code = MODULE.main(arguments)
        return code, runner

    def test_collect_without_feishu_writes_task_row_and_note_records(self):
        """未配置任何飞书变量时，即时采集写本地任务行和笔记记录。"""
        feishu_names = ("FEISHU_APP_ID", "NOTE_TOKEN", "NOTE_WORK", "NOTE_CONTENT")
        with tempfile.TemporaryDirectory() as temp_value, patch.dict(os.environ, {}, clear=False):
            for name in feishu_names:
                os.environ.pop(name, None)
            root = Path(temp_value)
            output_dir = root / "01小红书素材"
            code, _ = self.run_main(
                ["collect", "词", "--count", "5", "--output-dir", str(output_dir)],
                self.local_result(self.note_record()),
            )
            rows = MODULE.local_tasks.TaskFile(root / "采集任务.md").rows()
            records_path = root / "_records" / "xiaohongshu.note.jsonl"
            lines = records_path.read_text(encoding="utf-8").splitlines()

        self.assertEqual(code, 0)
        self.assertEqual([(row["搜索关键词"], row["采集状态"]) for row in rows], [("词", "成功")])
        record = json.loads(lines[0])
        self.assertEqual(record["key"], NOTE_1)
        self.assertEqual(record["fields"]["首次任务ID"], rows[0]["任务ID"])

    def test_collect_marks_partial_success_and_failure(self):
        with tempfile.TemporaryDirectory() as temp_value:
            output_dir = Path(temp_value) / "素材"
            partial, _ = self.run_main(
                ["collect", "词一", "--count", "5", "--output-dir", str(output_dir)],
                self.local_result(errors=("素材下载失败",)),
            )
            failed, _ = self.run_main(
                ["collect", "词二", "--count", "5", "--output-dir", str(output_dir)],
                side_effect=ValueError("TikHub 请求失败"),
            )
            rows = MODULE.local_tasks.TaskFile(Path(temp_value) / "采集任务.md").rows()

        self.assertEqual((partial, failed), (0, 1))
        self.assertEqual([row["采集状态"] for row in rows], ["部分成功", "失败"])

    def test_collect_runs_hash_keywords_in_order_with_one_task_row(self):
        """即时采集与任务表一致：按 # 拆分、顺序执行、共用去重缓存、只追加一行任务。"""
        with tempfile.TemporaryDirectory() as temp_value:
            root = Path(temp_value)
            code, runner = self.run_main(
                ["collect", "AI工具#AI编程#AI工具", "--count", "5", "--output-dir", str(root / "素材")],
                self.local_result(self.note_record()),
            )
            rows = MODULE.local_tasks.TaskFile(root / "采集任务.md").rows()

        self.assertEqual(code, 0)
        self.assertEqual([call.args[0].keyword for call in runner.call_args_list], ["AI工具", "AI编程"])
        shared = [call.args[3] for call in runner.call_args_list]
        self.assertIs(shared[0], shared[1])
        self.assertEqual([(row["搜索关键词"], row["采集状态"]) for row in rows], [("AI工具#AI编程", "成功")])

    def test_collect_without_token_stops_before_writing_task(self):
        with tempfile.TemporaryDirectory() as temp_value:
            output_dir = Path(temp_value) / "素材"
            with patch.object(MODULE, "load_token", side_effect=ValueError("未找到 TIKHUB_API_KEY")):
                code = MODULE.main(["collect", "词", "--output-dir", str(output_dir)])
            created = (Path(temp_value) / "采集任务.md").exists()

        self.assertEqual(code, 1)
        self.assertFalse(created)

    def test_shared_task_cache_avoids_duplicate_detail_requests(self):
        config = MODULE.core.CollectorConfig(
            keyword="AI工具",
            collect_count=1,
            min_likes=0,
            min_collects=None,
            min_comments=None,
        )
        local = MODULE.core.LocalWriteResult(Path("fixtures/结果"), Path("detail.md"), Path("comment.md"), 0, ())
        shared = {}

        with patch.object(MODULE.core.LocalResultWriter, "write", return_value=local):
            first = MODULE.XiaohongshuRunner(config, FakeTikHubClient(), shared_records=shared).run()
            second_config = MODULE.core.CollectorConfig(
                **{**vars(config), "keyword": "AI编程"},
            )
            second = MODULE.XiaohongshuRunner(
                second_config,
                FakeTikHubClient(),
                shared_records=shared,
            ).run()

        self.assertEqual(len(first.records), 1)
        self.assertEqual(first.request_attempts, 2)
        self.assertEqual(second.request_attempts, 1)
        self.assertEqual(second.reused_ids, (NOTE_1,))

    def write_tasks(self, root, *rows):
        tasks = MODULE.local_tasks.TaskFile(root / "采集任务.md")
        tasks.ensure()
        for row in rows:
            tasks.append(row)
        return tasks

    def task_row(self, **overrides):
        row = {
            "任务ID": "",
            "搜索关键词": "词",
            "排序依据": "综合",
            "笔记类型": "不限",
            "发布时间": "不限",
            "采集数量": "5",
            "最低点赞数": "100",
            "最低收藏数": "100",
            "最低评论数": "20",
            "采集状态": "未采集",
        }
        row.update(overrides)
        return row

    def test_tasks_command_reads_pending_tasks_in_order(self):
        with tempfile.TemporaryDirectory() as temp_value:
            root = Path(temp_value)
            tasks = self.write_tasks(
                root,
                self.task_row(任务ID="xhs-task-1", 搜索关键词="AI工具#AI编程"),
                self.task_row(搜索关键词="已完成", 采集状态="成功"),
                self.task_row(搜索关键词="效率工具", 排序依据="最新", 笔记类型="视频"),
            )
            code, runner = self.run_main(
                ["tasks", "--output-dir", str(root / "素材")],
                self.local_result(self.note_record()),
            )
            rows = tasks.rows()

        self.assertEqual(code, 0)
        self.assertEqual(
            [call.args[0].keyword for call in runner.call_args_list],
            ["AI工具", "AI编程", "效率工具"],
        )
        self.assertEqual([row["采集状态"] for row in rows], ["成功", "成功", "成功"])
        self.assertEqual(rows[0]["任务ID"], "xhs-task-1")
        self.assertTrue(rows[2]["任务ID"].startswith("xhs-"))

    def test_invalid_task_row_is_marked_failed_and_others_continue(self):
        with tempfile.TemporaryDirectory() as temp_value:
            root = Path(temp_value)
            tasks = self.write_tasks(root, self.task_row(采集数量="零"), self.task_row())
            code, runner = self.run_main(
                ["tasks", "--output-dir", str(root / "素材")],
                self.local_result(),
            )
            rows = tasks.rows()

        self.assertEqual(code, 1)
        self.assertEqual([row["采集状态"] for row in rows], ["失败", "成功"])
        self.assertEqual(runner.call_count, 1)

    def test_tasks_command_without_pending_tasks_creates_table_and_skips_token(self):
        with tempfile.TemporaryDirectory() as temp_value:
            root = Path(temp_value)
            with patch.object(
                MODULE,
                "load_token",
                side_effect=AssertionError("无待采集任务时不应读取 TikHub 密钥"),
            ):
                code = MODULE.main(["tasks", "--output-dir", str(root / "素材")])
            created = (root / "采集任务.md").is_file()

        self.assertEqual(code, 0)
        self.assertTrue(created)

    def test_tasks_command_reports_rows_left_in_collecting_state(self):
        """上次中断停在“采集中”的行不自动重跑，但要提示行号、关键词和恢复方法。"""
        with tempfile.TemporaryDirectory() as temp_value:
            root = Path(temp_value)
            tasks = self.write_tasks(
                root,
                self.task_row(任务ID="xhs-done", 搜索关键词="已完成", 采集状态="成功"),
                self.task_row(任务ID="xhs-stuck", 搜索关键词="中断词", 采集状态="采集中"),
            )
            with patch("sys.stderr", new_callable=io.StringIO) as stderr:
                code, runner = self.run_main(["tasks", "--output-dir", str(root / "素材")], self.local_result())
            rows = tasks.rows()

        self.assertEqual(code, 0)
        self.assertEqual(runner.call_count, 0)
        self.assertEqual(rows[1]["采集状态"], "采集中")
        message = stderr.getvalue()
        self.assertIn("第 2 条任务", message)
        self.assertIn("中断词", message)
        self.assertIn("未采集", message)


if __name__ == "__main__":
    unittest.main()
