"""三平台逐字稿工作流测试。"""

from __future__ import annotations

from pathlib import Path

import pytest
from spoken_transcript.errors import AudioExtractError, MissingTimestampsError
from spoken_transcript.models import MediaDescriptor, Platform, TranscriptionResult
from spoken_transcript.workflow import run_transcript_job


class FakeProvider:
    """返回预设媒体描述并记录解析参数。"""

    def __init__(self, descriptor: MediaDescriptor) -> None:
        self.descriptor = descriptor
        self.calls: list[tuple[Platform, str]] = []

    def resolve(self, platform: Platform, source_url: str) -> MediaDescriptor:
        self.calls.append((platform, source_url))
        return self.descriptor


def descriptor(*, encrypted: bool = False) -> MediaDescriptor:
    """创建普通或视频号加密媒体描述。"""

    return MediaDescriptor(
        provider="fake",
        platform=Platform.WECHAT_CHANNELS if encrypted else Platform.DOUYIN,
        source_url=(
            "https://weixin.qq.com/sph/test" if encrypted else "https://v.douyin.com/test/"
        ),
        platform_id="test-id",
        download_url="https://cdn.example/video.mp4",
        title="测试标题",
        is_encrypted=encrypted,
        decrypt_scheme="isaac64-xor-first-128k" if encrypted else None,
        decrypt_key="1234567890" if encrypted else None,
    )


def transcription(text: str = "测试逐字稿") -> TranscriptionResult:
    """创建不含伪造时间戳的转写结果。"""

    return TranscriptionResult(
        provider="fake-asr",
        model="test-model",
        language="zh",
        text=text,
    )


def test_run_transcript_job_composes_plain_media_pipeline_and_cleans_temp() -> None:
    """普通平台应跳过解密，并在返回前清理所有临时媒体。"""

    provider = FakeProvider(descriptor())
    paths: list[Path] = []

    def fake_downloader(_descriptor: MediaDescriptor, output_path: Path) -> Path:
        paths.append(output_path)
        output_path.write_bytes(b"video")
        return output_path

    def forbidden_decryptor(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("普通平台不应调用解密器")

    def fake_audio_extractor(video_path: Path, audio_path: Path) -> Path:
        assert video_path.read_bytes() == b"video"
        paths.append(audio_path)
        audio_path.write_bytes(b"audio")
        return audio_path

    result = run_transcript_job(
        "复制文案 https://v.douyin.com/test/",
        provider=provider,
        downloader=fake_downloader,
        decryptor=forbidden_decryptor,
        audio_extractor=fake_audio_extractor,
        transcriber=lambda audio_path: transcription(audio_path.read_text(encoding="ascii")),
    )

    assert provider.calls == [(Platform.DOUYIN, "https://v.douyin.com/test/")]
    assert result.rendered_text == "audio"
    assert result.media.platform_id == "test-id"
    assert all(not path.exists() for path in paths)


def test_run_transcript_job_decrypts_wechat_before_audio_extraction() -> None:
    """视频号必须下载到加密文件，再将独立解密文件交给 FFmpeg。"""

    provider = FakeProvider(descriptor(encrypted=True))
    events: list[str] = []

    def fake_downloader(_descriptor: MediaDescriptor, output_path: Path) -> Path:
        events.append("download")
        output_path.write_bytes(b"encrypted")
        return output_path

    def fake_decryptor(
        _descriptor: MediaDescriptor,
        encrypted_path: Path,
        output_path: Path,
    ) -> Path:
        events.append("decrypt")
        assert encrypted_path.read_bytes() == b"encrypted"
        output_path.write_bytes(b"decrypted")
        return output_path

    def fake_audio_extractor(video_path: Path, audio_path: Path) -> Path:
        events.append("audio")
        assert video_path.read_bytes() == b"decrypted"
        audio_path.write_bytes(b"audio")
        return audio_path

    def fake_transcriber(audio_path: Path) -> TranscriptionResult:
        events.append("asr")
        assert audio_path.read_bytes() == b"audio"
        return transcription()

    result = run_transcript_job(
        "https://weixin.qq.com/sph/test",
        provider=provider,
        downloader=fake_downloader,
        decryptor=fake_decryptor,
        audio_extractor=fake_audio_extractor,
        transcriber=fake_transcriber,
    )

    assert events == ["download", "decrypt", "audio", "asr"]
    assert result.rendered_text == "测试逐字稿"


def test_run_transcript_job_cleans_temp_when_stage_fails() -> None:
    """任一阶段失败后都不得残留当前任务的临时目录。"""

    captured_path: Path | None = None

    def fake_downloader(_descriptor: MediaDescriptor, output_path: Path) -> Path:
        nonlocal captured_path
        captured_path = output_path
        output_path.write_bytes(b"video")
        return output_path

    def failing_audio_extractor(_video_path: Path, _audio_path: Path) -> Path:
        raise AudioExtractError("ffmpeg failed")

    with pytest.raises(AudioExtractError, match="ffmpeg failed"):
        run_transcript_job(
            "https://v.douyin.com/test/",
            provider=FakeProvider(descriptor()),
            downloader=fake_downloader,
            audio_extractor=failing_audio_extractor,
        )

    assert captured_path is not None
    assert not captured_path.parent.exists()


def test_run_transcript_job_rejects_format_before_provider_call() -> None:
    """无效输出格式不得触发可能计费的供应商请求。"""

    provider = FakeProvider(descriptor())

    with pytest.raises(ValueError, match="不支持的逐字稿格式"):
        run_transcript_job(
            "https://v.douyin.com/test/",
            output_format="docx",
            provider=provider,
        )

    assert provider.calls == []


def test_run_transcript_job_renders_markdown_with_media_metadata() -> None:
    """Markdown 工作流应把解析后的媒体元数据交给格式化器。"""

    media = descriptor()

    def fake_downloader(_descriptor: MediaDescriptor, output_path: Path) -> Path:
        output_path.write_bytes(b"video")
        return output_path

    def fake_audio_extractor(_video_path: Path, audio_path: Path) -> Path:
        audio_path.write_bytes(b"audio")
        return audio_path

    result = run_transcript_job(
        "https://v.douyin.com/test/",
        output_format="markdown",
        provider=FakeProvider(media),
        downloader=fake_downloader,
        audio_extractor=fake_audio_extractor,
        transcriber=lambda _audio_path: transcription("Markdown 逐字稿"),
    )

    assert result.rendered_text.startswith("# 测试标题\n\n## 基础信息")
    assert "| 原始链接 | https://v.douyin.com/test/ |" in result.rendered_text
    assert "| 平台 | douyin |" in result.rendered_text
    assert "## 清洗逐字稿\n\nMarkdown 逐字稿" in result.rendered_text


@pytest.mark.parametrize("output_format", ["srt", "timestamps"])
def test_run_transcript_job_keeps_plain_text_when_timestamps_missing(output_format: str) -> None:
    """ASR 未返回时间戳时抛出携带纯文本结果的错误，供 CLI 先保存已付费结果。"""

    captured_path: Path | None = None

    def fake_downloader(_descriptor: MediaDescriptor, output_path: Path) -> Path:
        nonlocal captured_path
        captured_path = output_path
        output_path.write_bytes(b"video")
        return output_path

    def fake_audio_extractor(_video_path: Path, audio_path: Path) -> Path:
        audio_path.write_bytes(b"audio")
        return audio_path

    with pytest.raises(MissingTimestampsError, match="真实时间戳") as error_info:
        run_transcript_job(
            "https://v.douyin.com/test/",
            output_format=output_format,
            provider=FakeProvider(descriptor()),
            downloader=fake_downloader,
            audio_extractor=fake_audio_extractor,
            transcriber=lambda _audio_path: transcription(" 没有时间戳 "),
        )

    result = error_info.value.result
    assert result.rendered_text == "没有时间戳"
    assert result.media.platform_id == "test-id"
    assert captured_path is not None
    assert not captured_path.parent.exists()
