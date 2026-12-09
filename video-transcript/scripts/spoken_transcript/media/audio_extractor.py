"""通过 FFmpeg 提取 ASR 所需音频并探测媒体。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..errors import AudioExtractError

ProcessRunner = Callable[..., subprocess.CompletedProcess[str]]
ToolResolver = Callable[[str], str]


def resolve_tool(
    name: str,
    *,
    environ: Mapping[str, str] | None = None,
    finder: Callable[[str], str | None] = shutil.which,
) -> str:
    """优先从环境变量解析工具路径，其次查找系统 PATH。"""

    active_environ = os.environ if environ is None else environ
    env_name = f"{name.upper()}_PATH"
    configured = active_environ.get(env_name, "").strip()
    if configured:
        if Path(configured).is_file():
            return configured
        if Path(configured).name == configured:
            configured_command = finder(configured)
            if configured_command:
                return configured_command
        raise AudioExtractError(f"{env_name} 指向的可执行文件不存在: {configured}")
    found = finder(name)
    if found:
        return found
    raise AudioExtractError(f"找不到 {name}，请加入 PATH 或设置 {env_name}")


def _run_process(args: list[str], runner: ProcessRunner) -> subprocess.CompletedProcess[str]:
    """以固定 UTF-8 编码运行媒体工具并规范化错误。"""

    try:
        result = runner(
            args,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except (FileNotFoundError, OSError) as error:
        raise AudioExtractError(f"无法启动媒体工具: {args[0]}") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "未知错误").strip()
        raise AudioExtractError(f"媒体工具执行失败: {detail}")
    return result


def _partial_audio_path(audio_path: Path) -> Path:
    """生成保留音频扩展名的临时路径，便于 FFmpeg 判断封装格式。"""

    return audio_path.with_name(f"{audio_path.stem}.part{audio_path.suffix}")


def _cleanup_file(path: Path) -> None:
    """尽力清理当前任务创建的单个临时文件。"""

    try:
        path.unlink(missing_ok=True)
    except OSError:
        return


def extract_audio(
    video_path: Path,
    audio_path: Path,
    *,
    sample_rate: int = 16000,
    runner: ProcessRunner = subprocess.run,
    tool_resolver: ToolResolver = resolve_tool,
) -> Path:
    """将媒体提取为指定采样率的单声道音频，并原子生成目标文件。"""

    if not video_path.is_file():
        raise AudioExtractError(f"输入媒体不存在: {video_path}")
    if sample_rate <= 0:
        raise AudioExtractError("音频采样率必须大于 0")
    audio_path.parent.mkdir(parents=True, exist_ok=True)
    partial_path = _partial_audio_path(audio_path)
    _cleanup_file(partial_path)
    ffmpeg = tool_resolver("ffmpeg")
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        str(partial_path),
    ]
    try:
        _run_process(command, runner)
        if not partial_path.is_file() or partial_path.stat().st_size <= 0:
            raise AudioExtractError("音频提取结果为空")
        partial_path.replace(audio_path)
    except AudioExtractError:
        _cleanup_file(partial_path)
        raise
    except OSError as error:
        _cleanup_file(partial_path)
        raise AudioExtractError(f"无法写入音频文件: {audio_path}") from error
    return audio_path


def probe_media(
    media_path: Path,
    *,
    runner: ProcessRunner = subprocess.run,
    tool_resolver: ToolResolver = resolve_tool,
) -> dict[str, Any]:
    """运行 ffprobe 并返回至少包含一个媒体流的元数据。"""

    if not media_path.is_file():
        raise AudioExtractError(f"输入媒体不存在: {media_path}")
    ffprobe = tool_resolver("ffprobe")
    result = _run_process(
        [
            ffprobe,
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(media_path),
        ],
        runner,
    )
    try:
        metadata = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError) as error:
        raise AudioExtractError("无法解析 ffprobe 输出") from error
    if not isinstance(metadata, dict) or not isinstance(metadata.get("streams"), list):
        raise AudioExtractError("ffprobe 输出缺少媒体流")
    if not metadata["streams"]:
        raise AudioExtractError("ffprobe 未检测到媒体流")
    return metadata
