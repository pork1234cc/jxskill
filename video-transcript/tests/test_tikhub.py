"""TikHub 三平台 Provider 单元测试。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from spoken_transcript.errors import (
    ProviderAuthError,
    ProviderError,
    ProviderTransientError,
    UnsupportedContentError,
)
from spoken_transcript.models import Platform
from spoken_transcript.providers.tikhub import TikHubConfig, TikHubProvider


class FakeRequester:
    """记录请求并按顺序返回预设响应。"""

    def __init__(self, responses: list[dict[str, Any] | BaseException]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        """返回一个响应或抛出预设异常。"""

        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "payload": payload,
                "timeout": timeout,
            }
        )
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def make_provider(requester: FakeRequester, *, retries: int = 3) -> TikHubProvider:
    """构造使用假请求器的 Provider。"""

    return TikHubProvider(
        TikHubConfig(api_key="secret", max_attempts=retries),
        requester=requester,
        sleeper=lambda _seconds: None,
    )


def test_resolve_douyin_uses_app_v3_and_normalizes_media() -> None:
    """抖音应使用 App V3 分享接口并统一媒体字段。"""

    requester = FakeRequester(
        [
            {
                "code": 200,
                "request_id": "dy-request",
                "data": {
                    "aweme_detail": {
                        "aweme_id": "1234567890123456789",
                        "desc": "抖音标题",
                        "duration": 12000,
                        "author": {"nickname": "抖音作者"},
                        "video": {"play_addr": {"url_list": ["http://cdn.example/douyin.mp4"]}},
                    }
                },
            }
        ]
    )

    descriptor = make_provider(requester).resolve(Platform.DOUYIN, "https://v.douyin.com/example/")

    assert "/api/v1/douyin/app/v3/fetch_one_video_by_share_url" in requester.calls[0]["url"]
    assert "share_url=https%3A%2F%2Fv.douyin.com%2Fexample%2F" in requester.calls[0]["url"]
    assert requester.calls[0]["headers"]["Authorization"] == "Bearer secret"
    assert "secret" not in requester.calls[0]["url"]
    assert descriptor.platform_id == "1234567890123456789"
    assert descriptor.download_url == "https://cdn.example/douyin.mp4"
    assert descriptor.duration_seconds == 12


def test_resolve_wechat_keeps_url_token_and_key_from_one_response() -> None:
    """视频号应使用同一响应中的 URL Token 和解密密钥。"""

    requester = FakeRequester(
        [
            {
                "code": 200,
                "request_id": "wx-request",
                "data": {
                    "id": "14396973035218999573",
                    "title": "视频号标题",
                    "nickname": "视频号作者",
                    "media": {
                        "url": "https://finder.video.qq.com/video.mp4?x=1",
                        "url_token": "&token=abc",
                        "decode_key": "9876543210123456789",
                        "duration": 42,
                    },
                },
            }
        ]
    )

    descriptor = make_provider(requester).resolve(
        Platform.WECHAT_CHANNELS,
        "https://weixin.qq.com/sph/example",
    )

    assert requester.calls[0]["method"] == "POST"
    assert requester.calls[0]["payload"] == {
        "share_url": "https://weixin.qq.com/sph/example",
        "raw": False,
    }
    assert descriptor.download_url.endswith("&token=abc")
    assert descriptor.url_token == "&token=abc"
    assert descriptor.decrypt_key == "9876543210123456789"
    assert descriptor.decrypt_scheme == "isaac64-xor-first-128k"
    assert descriptor.is_encrypted is True


def test_wechat_missing_media_reports_safe_response_shape() -> None:
    """字段不匹配时只报告结构和请求 ID，不得泄露媒体凭据。"""

    requester = FakeRequester(
        [
            {
                "code": 200,
                "request_id": "wx-shape-request",
                "data": {
                    "objects": [
                        {
                            "objectDesc": {
                                "media": [
                                    {
                                        "url": "https://sensitive.example/video.mp4",
                                        "urlToken": "&token=sensitive-token",
                                        "decodeKey": "9876543210123456789",
                                    }
                                ]
                            }
                        }
                    ]
                },
            }
        ]
    )

    with pytest.raises(ProviderError) as error_info:
        make_provider(requester).resolve(
            Platform.WECHAT_CHANNELS,
            "https://weixin.qq.com/sph/example",
        )

    message = str(error_info.value)
    assert "wx-shape-request" in message
    assert "objects" in message
    assert "objectDesc" in message
    assert "sensitive.example" not in message
    assert "sensitive-token" not in message
    assert "9876543210123456789" not in message
    assert len(requester.calls) == 1


def test_resolve_xiaohongshu_video_note() -> None:
    """小红书视频笔记应读取播放地址且不额外探测图文接口。"""

    requester = FakeRequester(
        [
            {
                "code": 200,
                "request_id": "xhs-request",
                "data": {
                    "data": {
                        "note": {
                            "note_id": "697c0eee000000000a03c308",
                            "title": "小红书标题",
                            "user": {"nickname": "小红书作者"},
                            "video": {"master_url": "https://sns-video.example/xhs.mp4"},
                        }
                    }
                },
            }
        ]
    )

    descriptor = make_provider(requester).resolve(Platform.XIAOHONGSHU, "http://xhslink.com/o/example")

    assert len(requester.calls) == 1
    assert "/api/v1/xiaohongshu/app_v2/get_video_note_detail" in requester.calls[0]["url"]
    assert descriptor.platform_id == "697c0eee000000000a03c308"
    assert descriptor.download_url == "https://sns-video.example/xhs.mp4"


def test_resolve_xiaohongshu_app_v2_stream_response() -> None:
    """小红书 App V2 列表响应应优先读取默认 H.264 播放流。"""

    requester = FakeRequester(
        [
            {
                "code": 200,
                "request_id": "xhs-app-v2-request",
                "data": {
                    "code": 0,
                    "data": [
                        {
                            "id": "6a809282000000003302d961",
                            "title": "小红书 App V2 标题",
                            "user": {"nickname": "小红书 App V2 作者"},
                            "video_info_v2": {
                                "media": {
                                    "video": {"duration": 207000},
                                    "stream": {
                                        "h265": [
                                            {
                                                "default_stream": True,
                                                "master_url": "https://sns-video.example/h265.mp4",
                                            }
                                        ],
                                        "h264": [
                                            {
                                                "default_stream": False,
                                                "master_url": "https://sns-video.example/h264-low.mp4",
                                            },
                                            {
                                                "default_stream": True,
                                                "master_url": "https://sns-video.example/h264-default.mp4",
                                            },
                                        ],
                                    },
                                }
                            },
                        }
                    ],
                },
            }
        ]
    )

    descriptor = make_provider(requester).resolve(
        Platform.XIAOHONGSHU,
        "https://www.xiaohongshu.com/explore/6a809282000000003302d961",
    )

    assert len(requester.calls) == 1
    assert descriptor.platform_id == "6a809282000000003302d961"
    assert descriptor.download_url == "https://sns-video.example/h264-default.mp4"
    assert descriptor.title == "小红书 App V2 标题"
    assert descriptor.author == "小红书 App V2 作者"
    assert descriptor.duration_seconds == 207


def test_xiaohongshu_without_video_url_is_unsupported() -> None:
    """图文笔记不得继续调用其他付费接口。"""

    requester = FakeRequester([{"code": 200, "data": {"data": {"note": {"type": "normal"}}}}])

    with pytest.raises(UnsupportedContentError, match="视频笔记"):
        make_provider(requester).resolve(Platform.XIAOHONGSHU, "https://xhslink.com/o/example")

    assert len(requester.calls) == 1


def test_business_auth_error_is_not_retried() -> None:
    """鉴权错误应立即失败，避免重复付费请求。"""

    requester = FakeRequester([{"code": 401, "message_zh": "令牌无效"}])

    with pytest.raises(ProviderAuthError, match="令牌无效"):
        make_provider(requester).resolve(Platform.DOUYIN, "https://v.douyin.com/example/")

    assert len(requester.calls) == 1


def test_transient_error_stops_after_max_attempts() -> None:
    """临时错误总请求次数不得超过配置上限。"""

    requester = FakeRequester([ProviderTransientError("超时") for _ in range(3)])

    with pytest.raises(ProviderTransientError, match="超时"):
        make_provider(requester).resolve(Platform.DOUYIN, "https://v.douyin.com/example/")

    assert len(requester.calls) == 3
