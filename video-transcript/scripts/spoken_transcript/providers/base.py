"""平台媒体解析 Provider 的公共协议。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from ..models import MediaDescriptor, Platform


class JsonRequester(Protocol):
    """可注入测试替身的 JSON 请求协议。"""

    def __call__(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        """发送请求并返回 JSON 对象。"""


class MediaProvider(Protocol):
    """将平台链接解析为统一媒体描述。"""

    def resolve(self, platform: Platform, source_url: str) -> MediaDescriptor:
        """解析指定平台的单个视频。"""
