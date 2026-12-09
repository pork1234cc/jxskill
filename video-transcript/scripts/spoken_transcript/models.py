"""统一媒体描述、逐字稿和任务结果的数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Platform(StrEnum):
    """首版支持的平台标识。"""

    DOUYIN = "douyin"
    WECHAT_CHANNELS = "wechat_channels"
    XIAOHONGSHU = "xiaohongshu"


@dataclass(frozen=True, slots=True)
class MediaDescriptor:
    """供应商响应归一化后的媒体描述。"""

    provider: str
    platform: Platform
    source_url: str
    platform_id: str
    download_url: str
    content_type: str = "video"
    title: str = ""
    author: str = ""
    duration_seconds: float | None = None
    download_headers: dict[str, str] = field(default_factory=dict, repr=False)
    is_encrypted: bool = False
    decrypt_scheme: str | None = None
    url_token: str | None = field(default=None, repr=False)
    decrypt_key: str | None = field(default=None, repr=False)
    request_id: str = ""
    raw_response: dict[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        """校验统一模型中不能被下游猜测的关键约束。"""

        if not isinstance(self.platform_id, str):
            raise TypeError("platform_id 必须是字符串")
        if not self.provider.strip():
            raise ValueError("provider 不能为空")
        if not self.source_url.strip():
            raise ValueError("source_url 不能为空")
        if not self.download_url.lower().startswith("https://"):
            raise ValueError("download_url 必须使用 HTTPS")
        if self.duration_seconds is not None and self.duration_seconds < 0:
            raise ValueError("duration_seconds 不得为负数")
        if self.is_encrypted and not (self.decrypt_scheme and self.decrypt_key):
            raise ValueError("加密媒体必须同时提供解密方案和密钥")


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    """ASR 返回的真实时间戳分段。"""

    index: int
    start_seconds: float
    end_seconds: float
    text: str

    def __post_init__(self) -> None:
        """校验时间范围和文本内容。"""

        if self.index < 1:
            raise ValueError("index 必须从 1 开始")
        if self.start_seconds < 0:
            raise ValueError("start_seconds 不得为负数")
        if self.end_seconds <= self.start_seconds:
            raise ValueError("end_seconds 必须晚于 start_seconds")
        if not self.text.strip():
            raise ValueError("分段文本不能为空")


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """Qwen ASR 归一化后的逐字稿结果。"""

    provider: str
    model: str
    language: str
    text: str
    segments: tuple[TranscriptSegment, ...] = ()
    duration_seconds: float | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    raw_response: dict[str, Any] = field(default_factory=dict, repr=False)
