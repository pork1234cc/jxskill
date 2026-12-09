"""FFmpeg 音频处理测试。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from spoken_transcript.errors import AudioExtractError
from spoken_transcript.media.audio_extractor import extract_audio, probe_media, resolve_tool


def test_extract_audio_builds_expected_command_and_writes_atomically(tmp_path: Path) -> None:
    """音频提取应固定生成 16kHz 单声道文件，并以临时文件替换结果。"""

    video_path = tmp_path / "video.mp4"
    audio_path = tmp_path / "audio.wav"
    video_path.write_bytes(b"video")
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_runner(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((args, kwargs))
        Path(args[-1]).write_bytes(b"audio")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    result = extract_audio(
        video_path,
        audio_path,
        runner=fake_runner,
        tool_resolver=lambda _name: "C:/tools/ffmpeg.exe",
    )

    assert result == audio_path
    assert audio_path.read_bytes() == b"audio"
    assert calls[0][0] == [
        "C:/tools/ffmpeg.exe",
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
        "16000",
        str(tmp_path / "audio.part.wav"),
    ]
    assert calls[0][1]["encoding"] == "utf-8"
    assert "text" not in calls[0][1]


def test_extract_audio_failure_cleans_partial_and_preserves_existing_output(tmp_path: Path) -> None:
    """FFmpeg 失败时只清理本任务临时文件，不破坏既有目标。"""

    video_path = tmp_path / "video.mp4"
    audio_path = tmp_path / "audio.wav"
    video_path.write_bytes(b"video")
    audio_path.write_bytes(b"existing")

    def failing_runner(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        Path(args[-1]).write_bytes(b"partial")
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="decode failed")

    with pytest.raises(AudioExtractError, match="decode failed"):
        extract_audio(
            video_path,
            audio_path,
            runner=failing_runner,
            tool_resolver=lambda _name: "ffmpeg",
        )

    assert audio_path.read_bytes() == b"existing"
    assert not (tmp_path / "audio.part.wav").exists()


def test_extract_audio_rejects_missing_input(tmp_path: Path) -> None:
    """输入媒体不存在时不启动 FFmpeg。"""

    with pytest.raises(AudioExtractError, match="不存在"):
        extract_audio(tmp_path / "missing.mp4", tmp_path / "audio.wav")


def test_extract_audio_rejects_empty_result(tmp_path: Path) -> None:
    """FFmpeg 返回成功但未生成音频时仍应失败。"""

    video_path = tmp_path / "video.mp4"
    video_path.write_bytes(b"video")

    def fake_runner(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    with pytest.raises(AudioExtractError, match="结果为空"):
        extract_audio(
            video_path,
            tmp_path / "audio.wav",
            runner=fake_runner,
            tool_resolver=lambda _name: "ffmpeg",
        )


def test_probe_media_returns_ffprobe_json(tmp_path: Path) -> None:
    """ffprobe 输出应解析为包含流信息的字典。"""

    media_path = tmp_path / "video.mp4"
    media_path.write_bytes(b"video")

    def fake_runner(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args,
            0,
            stdout='{"streams":[{"codec_type":"video"}],"format":{"duration":"1.2"}}',
            stderr="",
        )

    metadata = probe_media(
        media_path,
        runner=fake_runner,
        tool_resolver=lambda _name: "ffprobe",
    )

    assert metadata["streams"][0]["codec_type"] == "video"


def test_probe_media_rejects_invalid_json(tmp_path: Path) -> None:
    """无法解析的 ffprobe 输出必须归类为音频处理错误。"""

    media_path = tmp_path / "video.mp4"
    media_path.write_bytes(b"video")

    def fake_runner(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="not-json", stderr="")

    with pytest.raises(AudioExtractError, match="无法解析"):
        probe_media(
            media_path,
            runner=fake_runner,
            tool_resolver=lambda _name: "ffprobe",
        )


def test_resolve_tool_reports_invalid_configured_path(tmp_path: Path) -> None:
    """显式配置不存在时不应静默回退 PATH。"""

    with pytest.raises(AudioExtractError, match="FFMPEG_PATH"):
        resolve_tool(
            "ffmpeg",
            environ={"FFMPEG_PATH": str(tmp_path / "missing.exe")},
            finder=lambda _name: "C:/tools/ffmpeg.exe",
        )


def test_resolve_tool_accepts_configured_command_name() -> None:
    """兼容旧模板中的 FFMPEG_PATH=ffmpeg，并通过 PATH 找到实际文件。"""

    result = resolve_tool(
        "ffmpeg",
        environ={"FFMPEG_PATH": "ffmpeg"},
        finder=lambda name: "D:/ffmpeg/bin/ffmpeg.exe" if name == "ffmpeg" else None,
    )

    assert result == "D:/ffmpeg/bin/ffmpeg.exe"
