"""三平台逐字稿提取工作流。"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .errors import MissingTimestampsError
from .input_parser import parse_input
from .media.audio_extractor import extract_audio
from .media.downloader import download_media
from .media.wechat_decryptor import decrypt_wechat_media
from .models import MediaDescriptor, TranscriptionResult
from .providers.base import MediaProvider
from .providers.tikhub import TikHubConfig, TikHubProvider
from .transcription.formatter import format_transcript
from .transcription.qwen import transcribe_audio

Downloader = Callable[[MediaDescriptor, Path], Path]
Decryptor = Callable[[MediaDescriptor, Path, Path], Path]
AudioExtractor = Callable[[Path, Path], Path]
Transcriber = Callable[[Path], TranscriptionResult]
Formatter = Callable[..., str]


@dataclass(frozen=True, slots=True)
class TranscriptJobResult:
    """完成任务后可安全交给 CLI 的结果。"""

    media: MediaDescriptor
    transcription: TranscriptionResult
    rendered_text: str


def run_transcript_job(
    input_text: str,
    *,
    output_format: str = "text",
    provider: MediaProvider | None = None,
    downloader: Downloader = download_media,
    decryptor: Decryptor = decrypt_wechat_media,
    audio_extractor: AudioExtractor = extract_audio,
    transcriber: Transcriber = transcribe_audio,
    formatter: Formatter = format_transcript,
) -> TranscriptJobResult:
    """执行解析、下载、按需解密、音频提取和 ASR 的单任务流水线。"""

    normalized_format = output_format.strip().lower()
    if normalized_format not in {"text", "markdown", "md", "timestamps", "srt"}:
        raise ValueError(f"不支持的逐字稿格式: {output_format}")
    platform, source_url = parse_input(input_text)
    active_provider = provider or TikHubProvider(TikHubConfig.from_env())
    media = active_provider.resolve(platform, source_url)

    with tempfile.TemporaryDirectory(prefix="spoken-transcript-") as directory:
        task_dir = Path(directory)
        downloaded_path = downloader(media, task_dir / "downloaded.mp4")
        processable_path = downloaded_path
        if media.is_encrypted:
            processable_path = decryptor(
                media,
                downloaded_path,
                task_dir / "decrypted.mp4",
            )
        audio_path = audio_extractor(processable_path, task_dir / "audio.wav")
        transcription = transcriber(audio_path)
        if normalized_format in {"timestamps", "srt"} and not transcription.segments:
            # TikHub 和 ASR 已计费完成，携带纯文本结果抛出，交给调用方先保存
            plain = TranscriptJobResult(media, transcription, transcription.text.strip())
            raise MissingTimestampsError(
                f"ASR 响应没有真实时间戳，无法生成 {normalized_format}；"
                "纯文本逐字稿已保留，重跑会再次计费",
                plain,
            )
        if normalized_format in {"markdown", "md"}:
            rendered_text = formatter(
                transcription,
                normalized_format,
                media=media,
            )
        else:
            rendered_text = formatter(transcription, normalized_format)

    return TranscriptJobResult(
        media=media,
        transcription=transcription,
        rendered_text=rendered_text,
    )
