"""统一数据模型和错误分类测试。"""

from __future__ import annotations

import pytest
from spoken_transcript.errors import (
    InvalidInputError,
    ProviderTransientError,
    is_retryable_error,
)
from spoken_transcript.models import MediaDescriptor, Platform, TranscriptSegment


def test_plain_media_descriptor_accepts_douyin_video() -> None:
    """普通抖音视频应建立统一媒体描述。"""

    descriptor = MediaDescriptor(
        provider="tikhub",
        platform=Platform.DOUYIN,
        source_url="https://v.douyin.com/example/",
        platform_id="1234567890123456789",
        download_url="https://example.com/video.mp4",
        title="示例标题",
        author="示例作者",
    )

    assert descriptor.platform_id == "1234567890123456789"
    assert descriptor.is_encrypted is False
    assert descriptor.decrypt_key is None


def test_wechat_encrypted_media_requires_matching_decrypt_fields() -> None:
    """视频号加密媒体必须同时提供解密方案和密钥。"""

    with pytest.raises(ValueError, match="解密方案和密钥"):
        MediaDescriptor(
            provider="tikhub",
            platform=Platform.WECHAT_CHANNELS,
            source_url="https://weixin.qq.com/sph/example",
            platform_id="14396973035218999573",
            download_url="https://example.com/encrypted.mp4",
            is_encrypted=True,
        )


def test_platform_id_must_remain_string() -> None:
    """平台大整数 ID 不得先转换成可能丢失精度的数值。"""

    with pytest.raises(TypeError, match="platform_id 必须是字符串"):
        MediaDescriptor(
            provider="tikhub",
            platform=Platform.XIAOHONGSHU,
            source_url="https://www.xiaohongshu.com/explore/example",
            platform_id=123,  # type: ignore[arg-type]
            download_url="https://example.com/video.mp4",
        )


def test_negative_duration_is_rejected() -> None:
    """媒体时长不得为负数。"""

    with pytest.raises(ValueError, match="duration_seconds"):
        MediaDescriptor(
            provider="tikhub",
            platform=Platform.DOUYIN,
            source_url="https://v.douyin.com/example/",
            platform_id="1",
            download_url="https://example.com/video.mp4",
            duration_seconds=-1,
        )


def test_transcript_segment_rejects_reversed_time_range() -> None:
    """逐字稿分段结束时间必须晚于开始时间。"""

    with pytest.raises(ValueError, match="end_seconds"):
        TranscriptSegment(index=1, start_seconds=2.0, end_seconds=1.0, text="错误分段")


def test_only_transient_provider_error_is_retryable() -> None:
    """永久输入错误不得触发供应商重试。"""

    assert is_retryable_error(ProviderTransientError("临时故障")) is True
    assert is_retryable_error(InvalidInputError("链接错误")) is False
