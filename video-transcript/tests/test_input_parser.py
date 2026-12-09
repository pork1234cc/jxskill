"""三平台分享文案解析测试。"""

from __future__ import annotations

import pytest
from spoken_transcript.errors import InvalidInputError
from spoken_transcript.input_parser import detect_platform, extract_first_url, parse_input
from spoken_transcript.models import Platform


@pytest.mark.parametrize(
    ("raw", "expected_platform", "expected_url"),
    [
        (
            "7.89 复制打开抖音 https://v.douyin.com/abc-123/ 看看作品！",
            Platform.DOUYIN,
            "https://v.douyin.com/abc-123/",
        ),
        (
            "视频号分享：https://weixin.qq.com/sph/example，欢迎观看",
            Platform.WECHAT_CHANNELS,
            "https://weixin.qq.com/sph/example",
        ),
        (
            "小红书视频 http://xhslink.com/o/AbCdEf。复制后打开App",
            Platform.XIAOHONGSHU,
            "http://xhslink.com/o/AbCdEf",
        ),
    ],
)
def test_parse_input_supports_three_platforms(
    raw: str,
    expected_platform: Platform,
    expected_url: str,
) -> None:
    """分享文案应提取首个链接并识别正确平台。"""

    platform, url = parse_input(raw)

    assert platform is expected_platform
    assert url == expected_url


def test_extract_first_url_strips_ascii_trailing_punctuation() -> None:
    """链接后的英文标点不得进入请求参数。"""

    assert extract_first_url("链接 https://www.douyin.com/video/123).") == (
        "https://www.douyin.com/video/123"
    )


def test_detect_platform_rejects_lookalike_domain() -> None:
    """包含平台名称的恶意相似域名不能通过校验。"""

    with pytest.raises(InvalidInputError, match="暂不支持"):
        detect_platform("https://douyin.com.evil.example/video/123")


@pytest.mark.parametrize("raw", ["", "只有文字没有链接", "ftp://v.douyin.com/file"])
def test_parse_input_rejects_missing_http_url(raw: str) -> None:
    """空输入和不含 HTTP 链接的输入应明确失败。"""

    with pytest.raises(InvalidInputError, match="链接"):
        parse_input(raw)
