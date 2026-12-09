"""Qwen ASR 客户端模块。"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ..errors import TranscriptionError
from ..media.audio_extractor import resolve_tool
from ..models import TranscriptionResult, TranscriptSegment

DEFAULT_MODEL = "qwen3-asr-flash"
DEFAULT_REGION = "cn-beijing"
DEFAULT_LANGUAGE = "zh"
DEFAULT_CHUNK_SECONDS = 180.0
DEFAULT_MAX_INLINE_BYTES = 7_500_000


class JsonPoster(Protocol):
    """Qwen HTTP 传输协议，便于测试替换网络。"""

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        """发送 JSON POST 请求并返回 JSON 对象。"""


class UrllibJsonPoster:
    """基于标准库的 Qwen JSON POST 传输。"""

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        """发送请求，并将网络及响应错误归一化。"""

        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:500]
            raise TranscriptionError(f"Qwen ASR 请求失败 HTTP {error.code}: {detail}") from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise TranscriptionError(f"Qwen ASR 网络请求失败: {error}") from error
        try:
            data = json.loads(body)
        except json.JSONDecodeError as error:
            raise TranscriptionError("Qwen ASR 返回的 JSON 无法解析") from error
        if not isinstance(data, dict):
            raise TranscriptionError("Qwen ASR 返回格式无效")
        return data


@dataclass(frozen=True, slots=True)
class QwenConfig:
    """Qwen ASR 配置。"""

    api_key: str
    workspace_id: str = ""
    region: str = DEFAULT_REGION
    base_url: str = ""
    model: str = DEFAULT_MODEL
    language: str = DEFAULT_LANGUAGE
    enable_itn: bool = False
    timeout_seconds: float = 300.0
    max_inline_bytes: int = DEFAULT_MAX_INLINE_BYTES

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> QwenConfig:
        """从环境变量创建配置，不读取或打印密钥。"""

        values = os.environ if environ is None else environ
        return cls(
            api_key=values.get("DASHSCOPE_API_KEY", "").strip(),
            workspace_id=values.get("DASHSCOPE_ASR_WORKSPACE_ID", "").strip(),
            region=values.get("DASHSCOPE_ASR_REGION", DEFAULT_REGION).strip() or DEFAULT_REGION,
            base_url=values.get("DASHSCOPE_ASR_BASE_URL", "").strip(),
            model=values.get("DASHSCOPE_ASR_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
            language=values.get("DASHSCOPE_ASR_LANGUAGE", DEFAULT_LANGUAGE).strip(),
        )

    def resolved_base_url(self) -> str:
        """解析 OpenAI 兼容模式的业务空间地址。"""

        url = self.base_url.rstrip("/")
        if "{WorkspaceId}" in url:
            if not self.workspace_id:
                raise TranscriptionError("Qwen ASR 基础地址需要 Workspace ID")
            url = url.replace("{WorkspaceId}", self.workspace_id)
        if not url:
            if not self.workspace_id:
                raise TranscriptionError("缺少 DASHSCOPE_ASR_WORKSPACE_ID 或基础地址")
            url = (
                f"https://{self.workspace_id}.{self.region}.maas.aliyuncs.com"
                "/compatible-mode/v1"
            )
        if not url.lower().startswith("https://"):
            raise TranscriptionError("Qwen ASR 基础地址必须使用 HTTPS")
        return url

    def validate(self) -> None:
        """验证调用所需配置。"""

        if not self.api_key:
            raise TranscriptionError("缺少 DASHSCOPE_API_KEY")
        if self.timeout_seconds <= 0:
            raise TranscriptionError("Qwen ASR 超时时间必须大于 0")
        if self.max_inline_bytes <= 0:
            raise TranscriptionError("Qwen ASR 内联大小限制必须大于 0")
        self.resolved_base_url()


Chunker = Callable[[Path, float], AbstractContextManager[list[Path]]]


def transcribe_audio(
    audio_path: Path,
    *,
    config: QwenConfig | None = None,
    poster: JsonPoster | None = None,
    chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
    chunker: Chunker | None = None,
) -> TranscriptionResult:
    """转写本地音频，超出内联限制时按固定时长分块。"""

    if not audio_path.is_file():
        raise TranscriptionError(f"音频文件不存在: {audio_path}")
    if audio_path.stat().st_size <= 0:
        raise TranscriptionError("音频文件为空")
    if chunk_seconds <= 0:
        raise TranscriptionError("音频分块时长必须大于 0")
    active_config = config or QwenConfig.from_env()
    active_config.validate()
    active_poster = poster or UrllibJsonPoster()
    if audio_path.stat().st_size <= active_config.max_inline_bytes:
        return _transcribe_one(audio_path, active_config, active_poster)

    active_chunker = chunker or split_audio_chunks
    with active_chunker(audio_path, chunk_seconds) as chunks:
        if not chunks:
            raise TranscriptionError("FFmpeg 未生成 ASR 音频分块")
        results = [_transcribe_one(path, active_config, active_poster) for path in chunks]
    return _merge_chunk_results(results, active_config, chunk_seconds)


def _transcribe_one(
    audio_path: Path,
    config: QwenConfig,
    poster: JsonPoster,
) -> TranscriptionResult:
    """提交一个满足体积限制的音频文件。"""

    if audio_path.stat().st_size > config.max_inline_bytes:
        raise TranscriptionError("ASR 音频分块仍超过内联大小限制")
    response = poster.post_json(
        f"{config.resolved_base_url()}/chat/completions",
        headers={
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        },
        payload={
            "model": config.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {"data": _audio_data_uri(audio_path)},
                        }
                    ],
                }
            ],
            "stream": False,
            "asr_options": {
                "enable_itn": config.enable_itn,
                "language": config.language,
            },
        },
        timeout=config.timeout_seconds,
    )
    text = _extract_text(response)
    segments = _extract_segments(response)
    if not text and segments:
        text = "".join(segment.text for segment in segments).strip()
    if not text:
        raise TranscriptionError("Qwen ASR 未返回可用文本")
    return TranscriptionResult(
        provider="dashscope_qwen_asr",
        model=str(response.get("model") or config.model),
        language=_extract_language(response) or config.language,
        text=text,
        segments=segments,
        usage=response.get("usage") if isinstance(response.get("usage"), dict) else {},
        raw_response=response,
    )


def _audio_data_uri(path: Path) -> str:
    """将音频编码为官方兼容的 Data URL。"""

    known_mime = {
        ".aac": "audio/aac",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".opus": "audio/ogg",
        ".wav": "audio/wav",
    }
    mime = known_mime.get(path.suffix.lower())
    if mime is None:
        mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _nested_get(data: Any, *keys: str) -> Any:
    """从未知 JSON 结构中安全读取嵌套字段。"""

    current = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _content_text(value: Any) -> str:
    """提取 OpenAI 兼容的字符串或内容数组文本。"""

    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, list):
        return ""
    parts: list[str] = []
    for item in value:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            parts.append(str(item.get("text") or item.get("content") or ""))
    return "".join(parts).strip()


def _extract_text(data: dict[str, Any]) -> str:
    """兼容提取标准 choices 和供应商 output 文本。"""

    for choices in (data.get("choices"), _nested_get(data, "output", "choices")):
        if not isinstance(choices, list):
            continue
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message") or choice.get("delta")
            text = _content_text(message.get("content")) if isinstance(message, dict) else ""
            text = text or _content_text(choice.get("content") or choice.get("text"))
            if text:
                return text
    for value in (
        _nested_get(data, "output", "text"),
        _nested_get(data, "output", "content"),
        data.get("text"),
        data.get("content"),
    ):
        if text := _content_text(value):
            return text
    return ""


def _extract_language(data: dict[str, Any]) -> str:
    """提取 Qwen audio_info 注解中的语言。"""

    choices = data.get("choices")
    if not isinstance(choices, list):
        return ""
    for choice in choices:
        message = choice.get("message") if isinstance(choice, dict) else None
        annotations = message.get("annotations") if isinstance(message, dict) else None
        if not isinstance(annotations, list):
            continue
        for annotation in annotations:
            if isinstance(annotation, dict) and annotation.get("language"):
                return str(annotation["language"])
    return ""


def _extract_segments(data: dict[str, Any]) -> tuple[TranscriptSegment, ...]:
    """仅转换响应中真实且合法的时间戳分段。"""

    candidates = [
        _nested_get(data, "output", "sentences"),
        data.get("sentences"),
    ]
    for candidate in candidates:
        if not isinstance(candidate, list):
            continue
        segments: list[TranscriptSegment] = []
        for item in candidate:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            start = _read_segment_time(item, ("begin_time", "start_time"), ("start",))
            end = _read_segment_time(item, ("end_time",), ("end",))
            if not text or start is None or end is None or start < 0 or end <= start:
                continue
            segments.append(TranscriptSegment(len(segments) + 1, start, end, text))
        if segments:
            return tuple(segments)
    return ()


def _read_segment_time(
    item: dict[str, Any],
    millisecond_keys: tuple[str, ...],
    second_keys: tuple[str, ...],
) -> float | None:
    """按字段语义读取毫秒或秒，不猜测缺失时间。"""

    for key in millisecond_keys:
        if key in item:
            return _as_float(item[key], divisor=1000.0)
    for key in second_keys:
        if key in item:
            return _as_float(item[key], divisor=1.0)
    return None


def _as_float(value: Any, *, divisor: float) -> float | None:
    """严格转换有限数字。"""

    if isinstance(value, bool):
        return None
    try:
        result = float(value) / divisor
    except (TypeError, ValueError):
        return None
    return round(result, 3) if result == result and abs(result) != float("inf") else None


@contextmanager
def split_audio_chunks(audio_path: Path, chunk_seconds: float) -> Iterator[list[Path]]:
    """使用 FFmpeg 将长音频切为临时 WAV 分块。"""

    try:
        ffmpeg = resolve_tool("ffmpeg")
    except Exception as error:
        raise TranscriptionError(f"无法准备 ASR 音频分块: {error}") from error
    with tempfile.TemporaryDirectory(prefix="spoken-transcript-asr-") as directory:
        pattern = Path(directory) / "chunk-%04d.wav"
        command = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "segment",
            "-segment_time",
            f"{chunk_seconds:.3f}",
            "-reset_timestamps",
            "1",
            str(pattern),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except (FileNotFoundError, OSError) as error:
            raise TranscriptionError("无法启动 FFmpeg 进行 ASR 分块") from error
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "未知错误").strip()
            raise TranscriptionError(f"ASR 音频分块失败: {detail}")
        yield sorted(Path(directory).glob("chunk-*.wav"))


def _merge_chunk_results(
    results: list[TranscriptionResult],
    config: QwenConfig,
    chunk_seconds: float,
) -> TranscriptionResult:
    """合并分块文本、真实时间戳和数值用量。"""

    texts: list[str] = []
    segments: list[TranscriptSegment] = []
    usage: dict[str, int | float] = {}
    for chunk_index, result in enumerate(results):
        if result.text.strip():
            texts.append(result.text.strip())
        offset = chunk_index * chunk_seconds
        for segment in result.segments:
            segments.append(
                TranscriptSegment(
                    len(segments) + 1,
                    round(segment.start_seconds + offset, 3),
                    round(segment.end_seconds + offset, 3),
                    segment.text,
                )
            )
        for key, value in result.usage.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                usage[key] = usage.get(key, 0) + value
    if not texts:
        raise TranscriptionError("Qwen ASR 分块结果没有可用文本")
    return TranscriptionResult(
        provider="dashscope_qwen_asr",
        model=results[0].model if results else config.model,
        language=results[0].language if results else config.language,
        text="\n".join(texts),
        segments=tuple(segments),
        usage=usage,
        raw_response={
            "chunked": True,
            "chunk_seconds": chunk_seconds,
            "chunks": [result.raw_response for result in results],
        },
    )
