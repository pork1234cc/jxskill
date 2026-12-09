"""从分享文案中提取链接并识别平台。"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from .errors import InvalidInputError
from .models import Platform

_URL_PATTERN = re.compile(
    r"https?://[^\s\u3000-\u303f\uff00-\uffef\u4e00-\u9fff]+",
    flags=re.IGNORECASE,
)
_TRAILING_PUNCTUATION = "，。！？、,.!?;:；：\"'）)】》]}"


def extract_first_url(text: str) -> str:
    """提取文本中的第一个 HTTP(S) 链接。

    Args:
        text: 用户粘贴的分享文案或纯链接。

    Returns:
        去除尾随中英文标点后的链接。

    Raises:
        InvalidInputError: 输入为空或未包含 HTTP(S) 链接。
    """

    normalized = str(text or "").strip()
    match = _URL_PATTERN.search(normalized)
    if not match:
        raise InvalidInputError("未在输入中找到有效的 HTTP(S) 链接")
    return match.group().rstrip(_TRAILING_PUNCTUATION)


def _host_matches(hostname: str, allowed_domains: tuple[str, ...]) -> bool:
    """判断主机名是否为允许域名本身或其子域名。"""

    return any(hostname == domain or hostname.endswith(f".{domain}") for domain in allowed_domains)


def detect_platform(url: str) -> Platform:
    """根据规范化域名和路径识别平台。

    Raises:
        InvalidInputError: URL 缺少合法主机名或平台不受支持。
    """

    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    path = parsed.path.lower()
    if not hostname:
        raise InvalidInputError("链接缺少有效域名")
    if _host_matches(hostname, ("douyin.com", "iesdouyin.com")):
        return Platform.DOUYIN
    if hostname == "weixin.qq.com" and path.startswith("/sph/"):
        return Platform.WECHAT_CHANNELS
    if _host_matches(hostname, ("channels.weixin.qq.com", "finder.video.qq.com")):
        return Platform.WECHAT_CHANNELS
    if _host_matches(hostname, ("xiaohongshu.com", "xhslink.com", "xhslink.cn")):
        return Platform.XIAOHONGSHU
    raise InvalidInputError(f"暂不支持该链接平台: {hostname}")


def parse_input(text: str) -> tuple[Platform, str]:
    """提取分享链接并返回平台及原始链接。"""

    url = extract_first_url(text)
    return detect_platform(url), url
