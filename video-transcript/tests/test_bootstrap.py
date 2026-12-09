"""本地环境初始化脚本测试。"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

from pytest import CaptureFixture, MonkeyPatch


def load_bootstrap_module() -> ModuleType:
    """从根目录脚本加载初始化模块。"""

    script = Path(__file__).resolve().parents[1] / "scripts" / "bootstrap.py"
    spec = importlib.util.spec_from_file_location("project_bootstrap", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bootstrap = load_bootstrap_module()


def make_project(tmp_path: Path) -> object:
    """创建最小项目目录并返回 ProjectPaths。"""

    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / ".env.example").write_text("TIKHUB_API_KEY=\n", encoding="utf-8")
    tool = tmp_path / "tools" / "wechat-decrypt"
    tool.mkdir(parents=True)
    return bootstrap.ProjectPaths(tmp_path)


def test_create_env_file_uses_utf8_and_never_overwrites(tmp_path: Path) -> None:
    """初始化应创建 UTF-8 配置，但不得覆盖用户已有密钥。"""

    paths = make_project(tmp_path)

    assert bootstrap.create_env_file(paths) is True
    assert paths.env_file.read_text(encoding="utf-8") == "TIKHUB_API_KEY=\n"

    paths.env_file.write_text("TIKHUB_API_KEY=secret\n", encoding="utf-8")
    assert bootstrap.create_env_file(paths) is False
    assert paths.env_file.read_text(encoding="utf-8") == "TIKHUB_API_KEY=secret\n"


def test_missing_api_configuration_accepts_workspace_or_base_url() -> None:
    """Qwen 应允许 Workspace ID 或完整基础地址二选一。"""

    complete = {
        "TIKHUB_API_KEY": "token",
        "DASHSCOPE_API_KEY": "token",
        "DASHSCOPE_ASR_BASE_URL": "https://asr.example/v1",
    }

    assert bootstrap.missing_api_configuration(complete) == []
    assert bootstrap.missing_api_configuration({}) == [
        "TIKHUB_API_KEY",
        "DASHSCOPE_API_KEY",
        "DASHSCOPE_ASR_WORKSPACE_ID 或 DASHSCOPE_ASR_BASE_URL",
    ]


def test_read_node_major_parses_standard_version(monkeypatch: MonkeyPatch) -> None:
    """Node.js 标准版本字符串应解析为主版本号。"""

    monkeypatch.setattr(
        bootstrap.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["node", "--version"], returncode=0, stdout="v20.18.1\n"
        ),
    )

    assert bootstrap.read_node_major("node") == 20


def test_bootstrap_runs_expected_local_install_steps(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    """初始化只执行虚拟环境和本地依赖安装，不调用业务 API。"""

    paths = make_project(tmp_path)
    commands: list[tuple[list[str], Path | None]] = []
    monkeypatch.setattr(bootstrap, "verify_prerequisites", lambda: ("npm", "npx"))
    monkeypatch.setattr(
        bootstrap,
        "run_command",
        lambda command, *, cwd=None: commands.append((command, cwd)),
    )

    bootstrap.bootstrap(paths)

    assert commands == [
        ([sys.executable, "-m", "venv", str(paths.venv)], None),
        (["npm", "ci"], paths.wechat_tool),
        (["npx", "playwright", "install", "chromium"], paths.wechat_tool),
    ]
    assert paths.env_file.is_file()


def test_check_environment_reports_chinese_success(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    capsys: CaptureFixture[str],
) -> None:
    """完整本地产物和 API 配置应通过无网络检查。"""

    paths = make_project(tmp_path)
    paths.venv_python.parent.mkdir(parents=True)
    paths.venv_python.write_text("", encoding="utf-8")
    (paths.wechat_tool / "node_modules" / "playwright").mkdir(parents=True)
    paths.env_file.write_text(
        "TIKHUB_API_KEY=tikhub\n"
        "DASHSCOPE_API_KEY=qwen\n"
        "DASHSCOPE_ASR_WORKSPACE_ID=workspace\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(bootstrap, "verify_prerequisites", lambda: ("npm", "npx"))

    bootstrap.check_environment(paths)

    assert "环境检查通过" in capsys.readouterr().out
