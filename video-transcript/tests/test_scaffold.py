"""项目脚手架的最小回归测试。"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
CLI_PATH = SKILL_ROOT / "scripts" / "extract_transcript.py"


class ScaffoldTestCase(unittest.TestCase):
    """验证 Skill 必需文件和命令行入口。"""

    def test_required_skill_files_exist(self) -> None:
        """Skill 入口与 UI 元数据必须存在。"""

        self.assertTrue((SKILL_ROOT / "SKILL.md").is_file())
        self.assertTrue((SKILL_ROOT / "agents" / "openai.yaml").is_file())
        self.assertTrue(CLI_PATH.is_file())

    def test_cli_help_contains_chinese_description(self) -> None:
        """命令行帮助应以 UTF-8 正常输出中文。"""

        result = subprocess.run(
            [sys.executable, str(CLI_PATH), "--help"],
            check=True,
            capture_output=True,
            encoding="utf-8",
        )

        self.assertIn("提取抖音、视频号或小红书视频逐字稿", result.stdout)


if __name__ == "__main__":
    unittest.main()
