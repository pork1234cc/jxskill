"""初始化三平台口播逐字稿 Skill 的本地运行环境。"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass


MIN_NODE_MAJOR = 20
REQUIRED_API_KEYS = ("TIKHUB_API_KEY", "DASHSCOPE_API_KEY")


class BootstrapError(RuntimeError):
    """表示本地环境不满足初始化要求。"""


@dataclass(frozen=True, slots=True)
class ProjectPaths:
    """保存初始化流程使用的项目路径。"""

    root: Path

    @property
    def venv(self) -> Path:
        """返回虚拟环境目录。"""

        return self.root / ".venv"

    @property
    def venv_python(self) -> Path:
        """返回当前平台的虚拟环境 Python。"""

        if os.name == "nt":
            return self.venv / "Scripts" / "python.exe"
        return self.venv / "bin" / "python"

    @property
    def env_example(self) -> Path:
        """返回环境变量模板。"""

        return self.root / "assets" / ".env.example"

    @property
    def env_file(self) -> Path:
        """返回本地环境变量文件。"""

        return self.root / ".env"

    @property
    def wechat_tool(self) -> Path:
        """返回视频号解密工具目录。"""

        return self.root / "tools" / "wechat-decrypt"


def require_python_312() -> None:
    """要求使用 Python 3.12 执行初始化。"""

    if sys.version_info[:2] != (3, 12):
        raise BootstrapError(
            f"需要 Python 3.12，当前为 {sys.version_info.major}.{sys.version_info.minor}"
        )


def require_executable(name: str) -> str:
    """解析必需命令的绝对路径。"""

    executable = shutil.which(name)
    if executable is None:
        raise BootstrapError(f"未找到 {name}，请先安装并加入 PATH")
    return executable


def read_node_major(node_path: str) -> int:
    """读取 Node.js 主版本号。"""

    completed = subprocess.run(
        [node_path, "--version"],
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    match = re.fullmatch(r"v?(\d+)(?:\.\d+){1,2}", completed.stdout.strip())
    if match is None:
        raise BootstrapError("无法识别 Node.js 版本")
    return int(match.group(1))


def read_env(path: Path) -> dict[str, str]:
    """读取简单的 KEY=VALUE 环境变量文件。"""

    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        normalized = line.strip()
        if not normalized or normalized.startswith("#") or "=" not in normalized:
            continue
        key, value = normalized.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def missing_api_configuration(values: dict[str, str]) -> list[str]:
    """返回尚未填写的必需 API 配置项。"""

    missing = [key for key in REQUIRED_API_KEYS if not values.get(key, "").strip()]
    if not values.get("DASHSCOPE_ASR_WORKSPACE_ID", "").strip() and not values.get(
        "DASHSCOPE_ASR_BASE_URL", ""
    ).strip():
        missing.append("DASHSCOPE_ASR_WORKSPACE_ID 或 DASHSCOPE_ASR_BASE_URL")
    return missing


def create_env_file(paths: ProjectPaths) -> bool:
    """从模板创建 `.env`，已存在时绝不覆盖。"""

    if paths.env_file.exists():
        return False
    content = paths.env_example.read_text(encoding="utf-8")
    paths.env_file.write_text(content, encoding="utf-8")
    return True


def read_dev_requirements(paths: ProjectPaths) -> list[str]:
    """从 pyproject.toml 读取开发依赖，避免重复维护版本。"""

    data = tomllib.loads((paths.root / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = data.get("project", {}).get("optional-dependencies", {}).get("dev", [])
    if not isinstance(dependencies, list) or not all(
        isinstance(item, str) for item in dependencies
    ):
        raise BootstrapError("pyproject.toml 中的开发依赖格式无效")
    return dependencies


def run_command(command: list[str], *, cwd: Path | None = None) -> None:
    """运行初始化命令并在失败时保留原始退出码。"""

    subprocess.run(command, cwd=cwd, check=True, encoding="utf-8")


def verify_prerequisites() -> tuple[str, str]:
    """检查系统级依赖并返回 npm、npx 路径。"""

    require_python_312()
    node = require_executable("node")
    node_major = read_node_major(node)
    if node_major < MIN_NODE_MAJOR:
        raise BootstrapError(f"需要 Node.js 20 或更高版本，当前主版本为 {node_major}")
    npm = require_executable("npm")
    npx = require_executable("npx")
    require_executable("ffmpeg")
    require_executable("ffprobe")
    return npm, npx


def bootstrap(paths: ProjectPaths, *, install_dev: bool = False) -> None:
    """创建虚拟环境、安装视频号依赖并准备 `.env`。"""

    npm, npx = verify_prerequisites()
    if not paths.venv_python.is_file():
        print("[1/4] 创建 Python 3.12 虚拟环境……")
        run_command([sys.executable, "-m", "venv", str(paths.venv)])
    else:
        print("[1/4] Python 虚拟环境已存在，跳过创建。")

    if install_dev:
        print("[2/4] 安装测试和代码检查依赖……")
        requirements = read_dev_requirements(paths)
        if requirements:
            run_command([str(paths.venv_python), "-m", "pip", "install", *requirements])
    else:
        print("[2/4] 运行时仅使用 Python 标准库，无需安装 Python 包。")

    print("[3/4] 安装视频号解密依赖和 Playwright Chromium……")
    run_command([npm, "ci"], cwd=paths.wechat_tool)
    run_command([npx, "playwright", "install", "chromium"], cwd=paths.wechat_tool)

    created = create_env_file(paths)
    if created:
        print("[4/4] 已从 .env.example 创建 .env。")
    else:
        print("[4/4] .env 已存在，未覆盖。")
    print("初始化完成。请填写 .env 中的 API 配置，然后运行 --check。")


def check_environment(paths: ProjectPaths) -> None:
    """检查初始化产物和 API 配置，不进行网络调用。"""

    verify_prerequisites()
    problems: list[str] = []
    if not paths.venv_python.is_file():
        problems.append("缺少 .venv，请先运行初始化")
    if not (paths.wechat_tool / "node_modules" / "playwright").is_dir():
        problems.append("缺少视频号 Node 依赖，请先运行初始化")
    missing = missing_api_configuration(read_env(paths.env_file))
    if missing:
        problems.append("未配置：" + "、".join(missing))
    if problems:
        raise BootstrapError("；".join(problems))
    print("环境检查通过，可以使用 Codex、Claude Code 或 CLI 提取逐字稿。")


def build_parser() -> argparse.ArgumentParser:
    """创建命令行参数解析器。"""

    parser = argparse.ArgumentParser(description="初始化口播逐字稿 Skill 本地环境")
    parser.add_argument("--check", action="store_true", help="只检查环境和 API 配置")
    parser.add_argument("--dev", action="store_true", help="同时安装 pytest 和 ruff")
    return parser


def main(argv: list[str] | None = None) -> int:
    """执行初始化或环境检查并返回进程退出码。"""

    args = build_parser().parse_args(argv)
    paths = ProjectPaths(Path(__file__).resolve().parents[1])
    try:
        if args.check:
            check_environment(paths)
        else:
            bootstrap(paths, install_dev=args.dev)
    except (BootstrapError, OSError, subprocess.CalledProcessError) as error:
        print(f"初始化失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
