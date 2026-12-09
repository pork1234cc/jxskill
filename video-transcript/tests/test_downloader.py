"""安全媒体下载器测试。"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest
from spoken_transcript.errors import MediaDownloadError
from spoken_transcript.media.downloader import (
    DownloadPolicy,
    download_media,
    validate_public_https_url,
)
from spoken_transcript.models import MediaDescriptor, Platform


class FakeResponse:
    """支持上下文管理和分块读取的假 HTTP 响应。"""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        status: int = 200,
        content_length: int | None = None,
        final_url: str = "https://cdn.example/video.mp4",
    ) -> None:
        self.chunks = list(chunks)
        self.status = status
        self.headers = {} if content_length is None else {"Content-Length": str(content_length)}
        self.final_url = final_url

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def read(self, _size: int) -> bytes:
        """按预设顺序返回数据块。"""

        return self.chunks.pop(0) if self.chunks else b""

    def geturl(self) -> str:
        """返回最终响应地址。"""

        return self.final_url


class FakeOpener:
    """记录请求并返回假响应。"""

    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.request = None
        self.timeout = None

    def open(self, request: Any, timeout: float) -> FakeResponse:
        """模拟 urllib opener。"""

        self.request = request
        self.timeout = timeout
        return self.response


def descriptor(url: str = "https://cdn.example/video.mp4") -> MediaDescriptor:
    """构造普通媒体描述。"""

    return MediaDescriptor(
        provider="tikhub",
        platform=Platform.DOUYIN,
        source_url="https://v.douyin.com/example/",
        platform_id="1",
        download_url=url,
        download_headers={"Referer": "https://www.douyin.com/"},
    )


def allow_test_host(_url: str) -> None:
    """测试中跳过真实 DNS 解析。"""


@pytest.mark.parametrize("status", [200, 206])
def test_download_media_streams_to_atomic_output(tmp_path: Path, status: int) -> None:
    """成功下载应接受 200/206 并原子生成目标文件。"""

    response = FakeResponse([b"abc", b"def"], status=status, content_length=6)
    opener = FakeOpener(response)
    output = tmp_path / "video.mp4"

    result = download_media(
        descriptor(),
        output,
        policy=DownloadPolicy(max_bytes=10, chunk_size=3),
        opener=opener,
        validator=allow_test_host,
    )

    assert result == output
    assert output.read_bytes() == b"abcdef"
    assert opener.request.get_header("Referer") == "https://www.douyin.com/"
    assert not output.with_name("video.mp4.part").exists()


def test_content_length_over_limit_fails_before_read(tmp_path: Path) -> None:
    """已知文件大小超过限制时不得开始写入。"""

    opener = FakeOpener(FakeResponse([b"data"], content_length=100))
    output = tmp_path / "video.mp4"

    with pytest.raises(MediaDownloadError, match="超过限制"):
        download_media(
            descriptor(),
            output,
            policy=DownloadPolicy(max_bytes=10),
            opener=opener,
            validator=allow_test_host,
        )

    assert not output.exists()


def test_streamed_body_over_limit_removes_partial_file(tmp_path: Path) -> None:
    """无 Content-Length 的超大响应应中止并清理临时文件。"""

    opener = FakeOpener(FakeResponse([b"123456", b"789012"]))
    output = tmp_path / "video.mp4"

    with pytest.raises(MediaDownloadError, match="超过限制"):
        download_media(
            descriptor(),
            output,
            policy=DownloadPolicy(max_bytes=10, chunk_size=6),
            opener=opener,
            validator=allow_test_host,
        )

    assert not output.exists()
    assert not output.with_name("video.mp4.part").exists()


def test_validate_public_https_url_rejects_http() -> None:
    """下载地址必须使用 HTTPS。"""

    with pytest.raises(MediaDownloadError, match="HTTPS"):
        validate_public_https_url("http://cdn.example/video.mp4")


def test_validate_public_https_url_rejects_loopback_ip() -> None:
    """解析到回环地址的域名必须被阻断。"""

    def loopback_resolver(*_args: Any, **_kwargs: Any) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

    with pytest.raises(MediaDownloadError, match="非公网地址"):
        validate_public_https_url("https://cdn.example/video.mp4", resolver=loopback_resolver)
