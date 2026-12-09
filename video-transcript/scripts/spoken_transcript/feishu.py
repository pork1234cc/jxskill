"""将逐字稿结果写入飞书多维表格。"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from .errors import FeishuWriteError
from .workflow import TranscriptJobResult

FIELD_TEXT = 1
FIELD_NUMBER = 2
FIELD_SINGLE_SELECT = 3
FIELD_DATE = 5

REQUIRED_FIELDS: tuple[tuple[str, int], ...] = (
    ("口播文案", FIELD_TEXT),
    ("平台", FIELD_SINGLE_SELECT),
    ("作品ID", FIELD_TEXT),
    ("标题", FIELD_TEXT),
    ("作者", FIELD_TEXT),
    ("原链接", FIELD_TEXT),
    ("时长（秒）", FIELD_NUMBER),
    ("采集时间", FIELD_DATE),
)


class Requester(Protocol):
    """飞书 HTTP 请求器协议，便于使用模拟响应测试。"""

    def __call__(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class FeishuBitableConfig:
    """飞书自建应用和目标多维表格配置。"""

    app_id: str
    app_secret: str
    app_token: str
    table_id: str
    base_url: str = "https://open.feishu.cn"
    timeout_seconds: float = 30.0

    @classmethod
    def from_env(cls) -> FeishuBitableConfig:
        """从环境变量读取配置，并一次性报告缺失项。"""

        values = {
            "app_id": os.environ.get("FEISHU_APP_ID", "").strip(),
            "app_secret": os.environ.get("FEISHU_APP_SECRET", "").strip(),
            "app_token": os.environ.get("FEISHU_BITABLE_APP_TOKEN", "").strip(),
            "table_id": os.environ.get("FEISHU_BITABLE_TABLE_ID", "").strip(),
        }
        missing = [
            env_name
            for key, env_name in (
                ("app_id", "FEISHU_APP_ID"),
                ("app_secret", "FEISHU_APP_SECRET"),
                ("app_token", "FEISHU_BITABLE_APP_TOKEN"),
                ("table_id", "FEISHU_BITABLE_TABLE_ID"),
            )
            if not values[key]
        ]
        if missing:
            raise FeishuWriteError(f"缺少飞书配置: {', '.join(missing)}")
        return cls(**values)

    def __post_init__(self) -> None:
        """拒绝空配置和不安全的 API 地址。"""

        if not all((self.app_id, self.app_secret, self.app_token, self.table_id)):
            raise ValueError("飞书配置不得为空")
        if not self.base_url.startswith("https://"):
            raise ValueError("飞书 API 地址必须使用 HTTPS")
        if self.timeout_seconds <= 0:
            raise ValueError("飞书请求超时必须大于零")


def _request_json(
    *,
    method: str,
    url: str,
    headers: Mapping[str, str],
    payload: Mapping[str, Any] | None,
    timeout: float,
) -> dict[str, Any]:
    """发送 JSON 请求，不在异常中暴露请求头或请求体。"""

    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        raise FeishuWriteError(f"飞书 HTTP 请求失败: {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise FeishuWriteError("飞书网络请求失败") from error
    try:
        decoded = json.loads(body)
    except json.JSONDecodeError as error:
        raise FeishuWriteError("飞书返回了无效 JSON") from error
    if not isinstance(decoded, dict):
        raise FeishuWriteError("飞书返回结构无效")
    return decoded


class FeishuBitableClient:
    """负责鉴权、同步字段并新增逐字稿记录。"""

    def __init__(
        self,
        config: FeishuBitableConfig,
        *,
        requester: Requester = _request_json,
    ) -> None:
        self.config = config
        self.requester = requester

    def write_transcript(
        self,
        result: TranscriptJobResult,
        *,
        collected_at: datetime,
    ) -> str:
        """确保字段存在后新增一条逐字稿记录，返回记录 ID。"""

        access_token = self._get_tenant_access_token()
        existing_fields = self._list_fields(access_token)
        self._ensure_fields(access_token, existing_fields)
        return self._create_record(access_token, result, collected_at)

    def _get_tenant_access_token(self) -> str:
        response = self._call(
            "POST",
            "/open-apis/auth/v3/tenant_access_token/internal",
            payload={
                "app_id": self.config.app_id,
                "app_secret": self.config.app_secret,
            },
            access_token=None,
        )
        token = response.get("tenant_access_token")
        if not isinstance(token, str) or not token:
            raise FeishuWriteError("飞书鉴权响应缺少 tenant_access_token")
        return token

    def _list_fields(self, access_token: str) -> dict[str, int]:
        fields: dict[str, int] = {}
        page_token = ""
        while True:
            query = {"page_size": "100"}
            if page_token:
                query["page_token"] = page_token
            response = self._call(
                "GET",
                f"{self._table_path()}/fields?{urllib.parse.urlencode(query)}",
                payload=None,
                access_token=access_token,
            )
            data = response.get("data")
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise FeishuWriteError("飞书字段列表响应结构无效")
            for item in data["items"]:
                if not isinstance(item, dict):
                    continue
                name = item.get("field_name")
                field_type = item.get("type")
                if isinstance(name, str) and isinstance(field_type, int):
                    fields[name] = field_type
            if not data.get("has_more"):
                return fields
            next_token = data.get("page_token")
            if not isinstance(next_token, str) or not next_token:
                raise FeishuWriteError("飞书字段分页响应缺少 page_token")
            page_token = next_token

    def _ensure_fields(self, access_token: str, existing_fields: Mapping[str, int]) -> None:
        for field_name, field_type in REQUIRED_FIELDS:
            existing_type = existing_fields.get(field_name)
            if existing_type is not None:
                if existing_type != field_type:
                    raise FeishuWriteError(
                        f"飞书字段“{field_name}”类型不兼容："
                        f"需要 {field_type}，实际 {existing_type}"
                    )
                continue
            self._call(
                "POST",
                f"{self._table_path()}/fields?client_token={uuid.uuid4()}",
                payload={"field_name": field_name, "type": field_type},
                access_token=access_token,
            )

    def _create_record(
        self,
        access_token: str,
        result: TranscriptJobResult,
        collected_at: datetime,
    ) -> str:
        fields: dict[str, str | float | int] = {
            "口播文案": result.transcription.text,
            "平台": result.media.platform.value,
            "作品ID": result.media.platform_id,
            "标题": result.media.title,
            "作者": result.media.author,
            "原链接": result.media.source_url,
            "采集时间": int(collected_at.timestamp() * 1000),
        }
        duration = result.media.duration_seconds
        if duration is None:
            duration = result.transcription.duration_seconds
        if duration is not None:
            fields["时长（秒）"] = duration
        response = self._call(
            "POST",
            f"{self._table_path()}/records?client_token={uuid.uuid4()}",
            payload={"fields": fields},
            access_token=access_token,
        )
        data = response.get("data")
        record = data.get("record") if isinstance(data, dict) else None
        record_id = record.get("record_id") if isinstance(record, dict) else None
        if not isinstance(record_id, str) or not record_id:
            raise FeishuWriteError("飞书新增记录响应缺少 record_id")
        return record_id

    def _table_path(self) -> str:
        app_token = urllib.parse.quote(self.config.app_token, safe="")
        table_id = urllib.parse.quote(self.config.table_id, safe="")
        return f"/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}"

    def _call(
        self,
        method: str,
        path: str,
        *,
        payload: Mapping[str, Any] | None,
        access_token: str | None,
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if access_token is not None:
            headers["Authorization"] = f"Bearer {access_token}"
        response = self.requester(
            method=method,
            url=f"{self.config.base_url.rstrip('/')}{path}",
            headers=headers,
            payload=payload,
            timeout=self.config.timeout_seconds,
        )
        code = response.get("code")
        if code != 0:
            message = response.get("msg")
            safe_message = message if isinstance(message, str) else "未知错误"
            for sensitive_value in (
                self.config.app_secret,
                self.config.app_token,
                self.config.table_id,
                access_token or "",
            ):
                if sensitive_value:
                    safe_message = safe_message.replace(sensitive_value, "[已隐藏]")
            raise FeishuWriteError(f"飞书 API 请求失败（code={code}）: {safe_message}")
        return response
