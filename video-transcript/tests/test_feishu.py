"""飞书多维表格写入单元测试。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest
from spoken_transcript.errors import FeishuWriteError
from spoken_transcript.feishu import REQUIRED_FIELDS, FeishuBitableClient, FeishuBitableConfig
from spoken_transcript.models import MediaDescriptor, Platform, TranscriptionResult
from spoken_transcript.workflow import TranscriptJobResult


class FakeRequester:
    """记录飞书请求并依次返回预设响应。"""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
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
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "payload": payload,
                "timeout": timeout,
            }
        )
        return self.responses.pop(0)


def make_config() -> FeishuBitableConfig:
    """构造不依赖环境变量的测试配置。"""

    return FeishuBitableConfig(
        app_id="cli_test",
        app_secret="app-secret",
        app_token="base-token",
        table_id="table-id",
    )


def make_result() -> TranscriptJobResult:
    """构造包含所有飞书字段的逐字稿结果。"""

    media = MediaDescriptor(
        provider="fake",
        platform=Platform.DOUYIN,
        source_url="https://v.douyin.com/test/",
        platform_id="item-1",
        download_url="https://cdn.example/video.mp4",
        title="测试标题",
        author="测试作者",
        duration_seconds=12.5,
    )
    transcription = TranscriptionResult(
        provider="fake-asr",
        model="test-model",
        language="zh",
        text="测试口播文案",
    )
    return TranscriptJobResult(media, transcription, "测试口播文案")


def test_config_from_env_reports_all_missing_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """缺少配置时应一次报告全部变量名。"""

    for name in (
        "FEISHU_APP_ID",
        "FEISHU_APP_SECRET",
        "FEISHU_BITABLE_APP_TOKEN",
        "FEISHU_BITABLE_TABLE_ID",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(FeishuWriteError) as error_info:
        FeishuBitableConfig.from_env()

    message = str(error_info.value)
    assert "FEISHU_APP_ID" in message
    assert "FEISHU_APP_SECRET" in message
    assert "FEISHU_BITABLE_APP_TOKEN" in message
    assert "FEISHU_BITABLE_TABLE_ID" in message


def test_write_transcript_creates_missing_fields_then_record() -> None:
    """空表应自动补齐字段，并按字段写入不含语言的逐字稿记录。"""

    responses = [
        {"code": 0, "tenant_access_token": "tenant-secret"},
        {"code": 0, "data": {"items": [], "has_more": False}},
        *({"code": 0, "data": {"field": {}}} for _ in REQUIRED_FIELDS),
        {"code": 0, "data": {"record": {"record_id": "rec-1"}}},
    ]
    requester = FakeRequester(responses)
    collected_at = datetime(2026, 8, 18, 12, 0, tzinfo=UTC)

    record_id = FeishuBitableClient(make_config(), requester=requester).write_transcript(
        make_result(),
        collected_at=collected_at,
    )

    assert record_id == "rec-1"
    assert "语言" not in {name for name, _ in REQUIRED_FIELDS}
    field_calls = [call for call in requester.calls if "/fields?client_token=" in call["url"]]
    assert [call["payload"] for call in field_calls] == [
        {"field_name": name, "type": field_type} for name, field_type in REQUIRED_FIELDS
    ]
    record_call = requester.calls[-1]
    assert record_call["method"] == "POST"
    assert "/records?client_token=" in record_call["url"]
    assert record_call["payload"] == {
        "fields": {
            "口播文案": "测试口播文案",
            "平台": "douyin",
            "作品ID": "item-1",
            "标题": "测试标题",
            "作者": "测试作者",
            "原链接": "https://v.douyin.com/test/",
            "时长（秒）": 12.5,
            "采集时间": 1787054400000,
        }
    }
    assert record_call["headers"]["Authorization"] == "Bearer tenant-secret"


def test_write_transcript_reuses_existing_fields() -> None:
    """字段已经存在且类型一致时不得重复创建。"""

    requester = FakeRequester(
        [
            {"code": 0, "tenant_access_token": "tenant-secret"},
            {
                "code": 0,
                "data": {
                    "items": [
                        {"field_name": name, "type": field_type}
                        for name, field_type in REQUIRED_FIELDS
                    ],
                    "has_more": False,
                },
            },
            {"code": 0, "data": {"record": {"record_id": "rec-existing"}}},
        ]
    )

    record_id = FeishuBitableClient(make_config(), requester=requester).write_transcript(
        make_result(),
        collected_at=datetime.now(UTC),
    )

    assert record_id == "rec-existing"
    assert len(requester.calls) == 3


def test_write_transcript_rejects_incompatible_existing_field() -> None:
    """同名字段类型冲突时应停止，避免修改已有表结构。"""

    requester = FakeRequester(
        [
            {"code": 0, "tenant_access_token": "tenant-secret"},
            {
                "code": 0,
                "data": {
                    "items": [{"field_name": "口播文案", "type": 2}],
                    "has_more": False,
                },
            },
        ]
    )

    with pytest.raises(FeishuWriteError, match="口播文案.*类型不兼容"):
        FeishuBitableClient(make_config(), requester=requester).write_transcript(
            make_result(),
            collected_at=datetime.now(UTC),
        )

    assert len(requester.calls) == 2


def test_api_error_does_not_expose_credentials() -> None:
    """飞书业务错误不得拼接 App Secret 或访问凭证。"""

    requester = FakeRequester(
        [
            {
                "code": 10003,
                "msg": "app-secret base-token table-id 不可用",
            }
        ]
    )

    with pytest.raises(FeishuWriteError) as error_info:
        FeishuBitableClient(make_config(), requester=requester).write_transcript(
            make_result(),
            collected_at=datetime.now(UTC),
        )

    message = str(error_info.value)
    assert "10003" in message
    assert "app-secret" not in message
    assert "base-token" not in message
    assert "table-id" not in message
    assert "[已隐藏]" in message


def test_api_error_redacts_tenant_access_token() -> None:
    """字段接口异常即使回显访问凭证也必须脱敏。"""

    requester = FakeRequester(
        [
            {"code": 0, "tenant_access_token": "tenant-secret"},
            {"code": 99999, "msg": "tenant-secret 已失效"},
        ]
    )

    with pytest.raises(FeishuWriteError) as error_info:
        FeishuBitableClient(make_config(), requester=requester).write_transcript(
            make_result(),
            collected_at=datetime.now(UTC),
        )

    message = str(error_info.value)
    assert "tenant-secret" not in message
    assert "[已隐藏]" in message
