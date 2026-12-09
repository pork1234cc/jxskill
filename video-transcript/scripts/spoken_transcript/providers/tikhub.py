"""抖音、视频号和小红书的 TikHub 媒体解析实现。"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from ..errors import (
    ProviderAuthError,
    ProviderBalanceError,
    ProviderError,
    ProviderTransientError,
    UnsupportedContentError,
)
from ..models import MediaDescriptor, Platform
from .base import JsonRequester

DOUYIN_SHARE_PATH = "/api/v1/douyin/app/v3/fetch_one_video_by_share_url"
WECHAT_DETAIL_PATH = "/api/v1/wechat_channels/v2/fetch_video_detail"
XIAOHONGSHU_VIDEO_PATH = "/api/v1/xiaohongshu/app_v2/get_video_note_detail"
WECHAT_DECRYPT_SCHEME = "isaac64-xor-first-128k"


@dataclass(frozen=True, slots=True)
class TikHubConfig:
    """TikHub 请求配置。"""

    api_key: str
    base_url: str = "https://api.tikhub.dev"
    timeout_seconds: float = 60.0
    max_attempts: int = 3

    @classmethod
    def from_env(cls) -> TikHubConfig:
        """从进程环境读取 TikHub 配置。"""

        return cls(
            api_key=os.environ.get("TIKHUB_API_KEY", "").strip(),
            base_url=os.environ.get("TIKHUB_BASE_URL", "https://api.tikhub.dev").strip(),
            timeout_seconds=float(os.environ.get("TIKHUB_TIMEOUT_SECONDS", "60")),
            max_attempts=int(os.environ.get("TIKHUB_MAX_RETRIES", "3")),
        )

    def validate(self) -> None:
        """校验鉴权、地址和请求次数。"""

        if not self.api_key:
            raise ProviderAuthError("缺少 TIKHUB_API_KEY")
        if not self.base_url.lower().startswith("https://"):
            raise ProviderError("TIKHUB_BASE_URL 必须使用 HTTPS")
        if not 1 <= self.max_attempts <= 3:
            raise ProviderError("TIKHUB_MAX_RETRIES 必须在 1 到 3 之间")


class TikHubProvider:
    """通过 TikHub 解析三个平台的视频媒体。"""

    def __init__(
        self,
        config: TikHubConfig,
        *,
        requester: JsonRequester | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.requester = requester or _urllib_json_request
        self.sleeper = sleeper

    def resolve(self, platform: Platform, source_url: str) -> MediaDescriptor:
        """解析平台分享链接并返回统一媒体描述。"""

        self.config.validate()
        if platform is Platform.DOUYIN:
            response = self._get(DOUYIN_SHARE_PATH, {"share_url": source_url})
            return _normalize_douyin(response, source_url)
        if platform is Platform.WECHAT_CHANNELS:
            response = self._post(WECHAT_DETAIL_PATH, {"share_url": source_url, "raw": False})
            return _normalize_wechat(response, source_url)
        if platform is Platform.XIAOHONGSHU:
            response = self._get(XIAOHONGSHU_VIDEO_PATH, {"share_text": source_url})
            return _normalize_xiaohongshu(response, source_url)
        raise ProviderError(f"TikHub 暂不支持平台: {platform}")

    def _get(self, path: str, query: Mapping[str, Any]) -> dict[str, Any]:
        """发送带查询参数的 GET 请求。"""

        url = f"{self.config.base_url.rstrip('/')}{path}?{urlencode(query)}"
        return self._request("GET", url, None)

    def _post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """发送 JSON POST 请求。"""

        url = f"{self.config.base_url.rstrip('/')}{path}"
        return self._request("POST", url, payload)

    def _request(
        self,
        method: str,
        url: str,
        payload: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """执行有限重试并校验 TikHub 业务响应。"""

        headers = _request_headers(self.config.api_key)
        for attempt in range(1, self.config.max_attempts + 1):
            try:
                response = self.requester(
                    method=method,
                    url=url,
                    headers=headers,
                    payload=payload,
                    timeout=self.config.timeout_seconds,
                )
                _raise_for_business_error(response)
                return response
            except ProviderTransientError:
                if attempt >= self.config.max_attempts:
                    raise
                self.sleeper(float(2 ** (attempt - 1)))
        raise ProviderTransientError("TikHub 请求超过最大尝试次数")


def _request_headers(api_key: str) -> dict[str, str]:
    """构造不包含 URL 查询密钥的请求头。"""

    return {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "extract-social-video-transcript/0.1",
    }


def _urllib_json_request(
    *,
    method: str,
    url: str,
    headers: Mapping[str, str],
    payload: Mapping[str, Any] | None,
    timeout: float,
) -> dict[str, Any]:
    """使用标准库发送请求并将网络错误转换为领域异常。"""

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise _http_error(error.code, detail) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise ProviderTransientError(f"TikHub 网络错误: {error}") from error
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise ProviderError("TikHub 返回的内容不是有效 JSON") from error
    if not isinstance(data, dict):
        raise ProviderError("TikHub 返回的 JSON 不是对象")
    return data


def _http_error(status_code: int, detail: str) -> ProviderError:
    """根据 HTTP 状态构造不会泄露请求头的领域异常。"""

    message = f"TikHub HTTP {status_code}: {detail[:500]}"
    if status_code in {401, 403}:
        return ProviderAuthError(message)
    if status_code == 402:
        return ProviderBalanceError(message)
    if status_code == 429 or status_code >= 500:
        return ProviderTransientError(message)
    return ProviderError(message)


def _raise_for_business_error(response: Mapping[str, Any]) -> None:
    """检查 TikHub 统一业务状态码。"""

    try:
        code = int(response.get("code", 0))
    except (TypeError, ValueError):
        code = 0
    if code == 200:
        return
    message = str(
        response.get("message_zh")
        or response.get("message")
        or response.get("error")
        or "TikHub 请求失败"
    )
    if code in {401, 403}:
        raise ProviderAuthError(message)
    if code == 402 or "余额" in message or "balance" in message.lower():
        raise ProviderBalanceError(message)
    if code == 429 or code >= 500:
        raise ProviderTransientError(message)
    raise ProviderError(message)


def _mapping(value: Any) -> dict[str, Any]:
    """只接受字典对象，其余值返回空字典。"""

    return value if isinstance(value, dict) else {}


def _walk_mappings(value: Any) -> Iterable[dict[str, Any]]:
    """按原始顺序深度遍历嵌套映射。"""

    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_mappings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_mappings(child)


def _first_value(mappings: Iterable[Mapping[str, Any]], keys: tuple[str, ...]) -> Any:
    """从多个映射中按键优先级获取首个非空值。"""

    cached = list(mappings)
    for key in keys:
        for mapping in cached:
            value = mapping.get(key)
            if value not in {None, ""}:
                return value
    return None


def _first_mapping(value: Any, required_keys: tuple[str, ...]) -> dict[str, Any]:
    """找到包含任一指定键的首个嵌套映射。"""

    for mapping in _walk_mappings(value):
        if any(key in mapping for key in required_keys):
            return mapping
    return {}


def _extract_url(value: Any) -> str:
    """从常见播放地址结构中获取首个 HTTP URL。"""

    if isinstance(value, str):
        return value.strip() if value.lower().startswith(("http://", "https://")) else ""
    if isinstance(value, list):
        return next((url for item in value if (url := _extract_url(item))), "")
    if not isinstance(value, dict):
        return ""
    keys = (
        "master_url",
        "masterUrl",
        "video_url",
        "videoUrl",
        "play_url",
        "playUrl",
        "url_list",
        "urlList",
        "url",
    )
    return next((url for key in keys if (url := _extract_url(value.get(key)))), "")


def _https_url(value: str) -> str:
    """将媒体 HTTP 地址规范化为 HTTPS。"""

    return value.replace("http://", "https://", 1) if value.startswith("http://") else value


def _duration_seconds(value: Any) -> float | None:
    """将常见毫秒时长转换为秒。"""

    try:
        duration = float(value)
    except (TypeError, ValueError):
        return None
    if duration < 0:
        return None
    return duration / 1000 if duration > 10_000 else duration


def _safe_field_paths(
    value: Any,
    prefix: str = "data",
    depth: int = 0,
) -> list[str]:
    """只收集有限深度的字段路径，绝不包含字段值。"""

    if depth >= 5:
        return []
    paths: list[str] = []
    if isinstance(value, dict):
        for key, child in list(value.items())[:20]:
            safe_key = "".join(
                char for char in str(key) if char.isalnum() or char in {"_", "-"}
            )[:40]
            child_path = f"{prefix}.{safe_key or 'field'}"
            paths.append(child_path)
            paths.extend(_safe_field_paths(child, child_path, depth + 1))
    elif isinstance(value, list):
        list_path = f"{prefix}[]"
        paths.append(list_path)
        if value:
            paths.extend(_safe_field_paths(value[0], list_path, depth + 1))
    return paths[:40]


def _wechat_response_diagnostic(response: Mapping[str, Any]) -> str:
    """生成不含媒体地址、Token 或密钥值的视频号响应摘要。"""

    request_id = " ".join(str(response.get("request_id") or "missing").split())[:100]
    paths = _safe_field_paths(response.get("data"))
    return f"request_id={request_id}; fields={','.join(paths) or 'data'}"


def _normalize_douyin(response: dict[str, Any], source_url: str) -> MediaDescriptor:
    """将抖音 App V3 响应转换为统一媒体描述。"""

    data = _mapping(response.get("data"))
    detail = _first_mapping(data, ("aweme_id", "video"))
    video = _mapping(detail.get("video"))
    video_url = _extract_url(video.get("play_addr_h264")) or _extract_url(video.get("play_addr"))
    video_url = video_url or _extract_url(video.get("download_addr"))
    if not video_url:
        raise ProviderError("抖音详情未返回可下载的视频地址")
    author = _mapping(detail.get("author"))
    return MediaDescriptor(
        provider="tikhub",
        platform=Platform.DOUYIN,
        source_url=source_url,
        platform_id=str(detail.get("aweme_id") or detail.get("group_id") or ""),
        download_url=_https_url(video_url),
        title=str(detail.get("desc") or detail.get("item_title") or "").strip(),
        author=str(author.get("nickname") or author.get("unique_id") or "").strip(),
        duration_seconds=_duration_seconds(detail.get("duration") or video.get("duration")),
        download_headers={"Referer": "https://www.douyin.com/"},
        request_id=str(response.get("request_id") or ""),
        raw_response=response,
    )


def _normalize_wechat(response: dict[str, Any], source_url: str) -> MediaDescriptor:
    """将视频号 V2 响应转换为统一加密媒体描述。"""

    root = _mapping(response.get("data"))
    data = _first_mapping(root, ("media", "objectDesc", "object_desc")) or root
    media = _mapping(data.get("media"))
    full_url = str(media.get("full_url") or media.get("fullUrl") or "").strip()
    base_url = str(media.get("url") or "").strip()
    url_token = str(media.get("url_token") or media.get("urlToken") or "").strip()
    download_url = full_url or _join_url_token(base_url, url_token)
    decrypt_key = str(media.get("decode_key") or media.get("decodeKey") or "").strip()
    if not download_url or not decrypt_key:
        diagnostic = _wechat_response_diagnostic(response)
        raise ProviderError(
            f"视频号详情未返回成对的媒体地址和 decode_key（{diagnostic}）"
        )
    return MediaDescriptor(
        provider="tikhub",
        platform=Platform.WECHAT_CHANNELS,
        source_url=source_url,
        platform_id=str(data.get("id") or data.get("object_id") or data.get("objectId") or ""),
        download_url=_https_url(download_url),
        title=str(data.get("title") or data.get("description") or data.get("desc") or "").strip(),
        author=str(data.get("nickname") or data.get("username") or "").strip(),
        duration_seconds=_duration_seconds(media.get("duration")),
        download_headers={"Referer": "https://channels.weixin.qq.com/"},
        is_encrypted=True,
        decrypt_scheme=WECHAT_DECRYPT_SCHEME,
        url_token=url_token or None,
        decrypt_key=decrypt_key,
        request_id=str(response.get("request_id") or ""),
        raw_response=response,
    )


def _join_url_token(url: str, token: str) -> str:
    """拼接同一响应中的视频号媒体地址和 Token。"""

    if not url or not token or token in url:
        return url
    return f"{url}{token}"


def _video_containers(note: Mapping[str, Any]) -> list[Any]:
    """收集字段名包含 video 的嵌套媒体容器。"""

    containers: list[Any] = []
    for mapping in _walk_mappings(note):
        for key, value in mapping.items():
            if "video" in key.lower() and isinstance(value, (dict, list)):
                containers.append(value)
    return containers


def _preferred_xiaohongshu_stream(note: Mapping[str, Any]) -> dict[str, Any]:
    """按兼容性和默认标记选择小红书 App V2 视频流。"""

    video_info = _mapping(note.get("video_info_v2") or note.get("videoInfoV2"))
    media = _mapping(video_info.get("media"))
    streams = _mapping(media.get("stream"))
    for codec in ("h264", "h265"):
        value = streams.get(codec)
        if not isinstance(value, list):
            continue
        candidates = [item for item in value if isinstance(item, dict) and _extract_url(item)]
        default_stream = next((item for item in candidates if item.get("default_stream")), None)
        if default_stream is not None:
            return default_stream
        if candidates:
            return candidates[0]
    return {}


def _normalize_xiaohongshu(response: dict[str, Any], source_url: str) -> MediaDescriptor:
    """将小红书 App V2 视频笔记响应转换为统一媒体描述。"""

    root = _mapping(response.get("data"))
    note = _first_mapping(root, ("note_id", "noteId", "video_info_v2", "videoInfoV2"))
    note = note or _first_mapping(root, ("video", "video_info", "videoInfo")) or root
    stream = _preferred_xiaohongshu_stream(note)
    video_url = _extract_url(stream)
    video_url = video_url or next(
        (url for item in _video_containers(note) if (url := _extract_url(item))),
        "",
    )
    if not video_url:
        raise UnsupportedContentError("当前仅支持小红书视频笔记")
    author = _mapping(note.get("user") or note.get("author"))
    video_info = _mapping(note.get("video_info_v2") or note.get("videoInfoV2"))
    media_video = _mapping(_mapping(video_info.get("media")).get("video"))
    video = stream or _first_mapping(
        _video_containers(note),
        ("duration", "master_url", "video_url"),
    )
    duration = video.get("duration")
    if duration is None or duration == "":
        duration = video.get("video_duration")
    if duration is None or duration == "":
        duration = media_video.get("duration")
    return MediaDescriptor(
        provider="tikhub",
        platform=Platform.XIAOHONGSHU,
        source_url=source_url,
        platform_id=str(note.get("note_id") or note.get("noteId") or note.get("id") or ""),
        download_url=_https_url(video_url),
        title=str(note.get("title") or note.get("desc") or note.get("content") or "").strip(),
        author=str(author.get("nickname") or author.get("name") or "").strip(),
        duration_seconds=_duration_seconds(duration),
        download_headers={"Referer": "https://www.xiaohongshu.com/"},
        request_id=str(response.get("request_id") or ""),
        raw_response=response,
    )
