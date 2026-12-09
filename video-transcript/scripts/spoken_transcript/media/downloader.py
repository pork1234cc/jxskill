"""受大小、超时和重定向限制保护的媒体下载模块。"""

from __future__ import annotations

import ipaddress
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..errors import MediaDownloadError
from ..models import MediaDescriptor

DEFAULT_MAX_BYTES = 500 * 1024 * 1024
DEFAULT_CHUNK_SIZE = 64 * 1024


@dataclass(frozen=True, slots=True)
class DownloadPolicy:
    """媒体下载限制。"""

    max_bytes: int = DEFAULT_MAX_BYTES
    timeout_seconds: float = 180.0
    chunk_size: int = DEFAULT_CHUNK_SIZE

    def __post_init__(self) -> None:
        """拒绝无法形成有效限制的配置。"""

        if self.max_bytes <= 0:
            raise ValueError("max_bytes 必须大于 0")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须大于 0")
        if self.chunk_size <= 0:
            raise ValueError("chunk_size 必须大于 0")


def validate_public_https_url(
    url: str,
    *,
    resolver: Callable[..., list[tuple[Any, ...]]] = socket.getaddrinfo,
) -> None:
    """验证下载地址使用 HTTPS 且所有解析地址均为公网地址。

    Raises:
        MediaDownloadError: URL 非 HTTPS、包含凭据、无法解析或指向非公网地址。
    """

    parsed = urlsplit(url)
    hostname = parsed.hostname or ""
    if parsed.scheme.lower() != "https":
        raise MediaDownloadError("媒体下载地址必须使用 HTTPS")
    if not hostname:
        raise MediaDownloadError("媒体下载地址缺少有效域名")
    if parsed.username or parsed.password:
        raise MediaDownloadError("媒体下载地址不得包含用户凭据")
    try:
        addresses = resolver(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError as error:
        raise MediaDownloadError(f"媒体域名解析失败: {hostname}") from error
    if not addresses:
        raise MediaDownloadError(f"媒体域名未解析到地址: {hostname}")
    for address in addresses:
        ip_text = str(address[4][0]).split("%", 1)[0]
        if not ipaddress.ip_address(ip_text).is_global:
            raise MediaDownloadError(f"媒体域名解析到非公网地址: {hostname}")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """在建立重定向连接前校验新地址。"""

    def __init__(self, validator: Callable[[str], None]) -> None:
        super().__init__()
        self.validator = validator

    def redirect_request(
        self,
        request: urllib.request.Request,
        file_pointer: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> urllib.request.Request | None:
        """验证重定向目标后交回标准库处理。"""

        self.validator(new_url)
        return super().redirect_request(request, file_pointer, code, message, headers, new_url)


def _default_opener(validator: Callable[[str], None]) -> urllib.request.OpenerDirector:
    """创建带安全重定向处理器的 opener。"""

    return urllib.request.build_opener(_SafeRedirectHandler(validator))


def _content_length(headers: Any) -> int | None:
    """读取合法的 Content-Length。"""

    value = headers.get("Content-Length") if headers is not None else None
    try:
        length = int(value)
    except (TypeError, ValueError):
        return None
    return length if length >= 0 else None


def _write_stream(response: Any, partial_path: Path, policy: DownloadPolicy) -> int:
    """流式写入响应并在超过限制时立即停止。"""

    total = 0
    with partial_path.open("wb") as output:
        while chunk := response.read(policy.chunk_size):
            total += len(chunk)
            if total > policy.max_bytes:
                raise MediaDownloadError("媒体大小超过限制")
            output.write(chunk)
    if total <= 0:
        raise MediaDownloadError("媒体下载结果为空")
    return total


def _replace_with_retry(partial_path: Path, output_path: Path) -> None:
    """兼容 Windows 短暂文件占用并原子替换目标文件。"""

    last_error: OSError | None = None
    for _attempt in range(3):
        try:
            partial_path.replace(output_path)
            return
        except OSError as error:
            last_error = error
            time.sleep(0.1)
    raise MediaDownloadError(f"无法完成媒体文件写入: {output_path}") from last_error


def _cleanup_partial(partial_path: Path) -> None:
    """尽力清理当前任务创建的临时下载文件。"""

    try:
        partial_path.unlink(missing_ok=True)
    except OSError:
        return


def download_media(
    descriptor: MediaDescriptor,
    output_path: Path,
    *,
    policy: DownloadPolicy | None = None,
    opener: Any | None = None,
    validator: Callable[[str], None] = validate_public_https_url,
) -> Path:
    """安全下载媒体并原子生成目标文件。

    Raises:
        MediaDownloadError: 地址、状态码、大小或网络请求不符合要求。
    """

    active_policy = policy or DownloadPolicy()
    validator(descriptor.download_url)
    active_opener = opener or _default_opener(validator)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial_path = output_path.with_name(f"{output_path.name}.part")
    request = urllib.request.Request(descriptor.download_url, headers=_download_headers(descriptor))
    try:
        with active_opener.open(request, timeout=active_policy.timeout_seconds) as response:
            _validate_response(response, active_policy, validator)
            _write_stream(response, partial_path, active_policy)
        _replace_with_retry(partial_path, output_path)
    except MediaDownloadError:
        _cleanup_partial(partial_path)
        raise
    except urllib.error.HTTPError as error:
        _cleanup_partial(partial_path)
        raise MediaDownloadError(f"媒体下载 HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        _cleanup_partial(partial_path)
        raise MediaDownloadError(f"媒体下载失败: {error}") from error
    return output_path


def _download_headers(descriptor: MediaDescriptor) -> dict[str, str]:
    """构造媒体下载请求头。"""

    headers = {"User-Agent": "Mozilla/5.0 extract-social-video-transcript/0.1"}
    headers.update(descriptor.download_headers)
    return headers


def _validate_response(
    response: Any,
    policy: DownloadPolicy,
    validator: Callable[[str], None],
) -> None:
    """校验最终地址、状态码和声明大小。"""

    validator(str(response.geturl()))
    status = int(getattr(response, "status", 200))
    if status not in {200, 206}:
        raise MediaDownloadError(f"媒体下载 HTTP {status}")
    declared_length = _content_length(getattr(response, "headers", None))
    if declared_length is not None and declared_length > policy.max_bytes:
        raise MediaDownloadError("媒体大小超过限制")
