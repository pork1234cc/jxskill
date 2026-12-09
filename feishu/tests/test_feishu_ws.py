"""feishu_ws 的单元测试：用假的 lark.ws.Client 模拟连接、断线与拒绝。"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

lark = pytest.importorskip("lark_oapi")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import feishu_ws  # noqa: E402
from lark_oapi.ws.exception import ClientException  # noqa: E402


def message_event(text="你好", msg_type="text"):
    return {"event": {
        "sender": {"sender_id": {"open_id": "ou_1"}},
        "message": {"message_id": "om_1", "chat_id": "oc_1", "message_type": msg_type,
                    "content": json.dumps({"text": text}, ensure_ascii=False)},
    }}


def test_event_helpers():
    event = message_event()
    assert feishu_ws.message_text(event) == "你好"
    assert feishu_ws.sender_open_id(event) == "ou_1"
    assert feishu_ws.chat_id(event) == "oc_1"
    assert feishu_ws.message_id(event) == "om_1"
    assert feishu_ws.message_text(message_event(msg_type="image")) == ""
    assert feishu_ws.message_text({}) == ""


def test_reconnects_after_heartbeat_cancelled_and_stops_on_client_exception(monkeypatch):
    """断线时内部任务以取消结束，应重连而不是退出；凭证被拒绝时结束运行。"""
    behaviors = iter(["cancelled", "reject"])
    instances = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            assert kwargs["auto_reconnect"] is False
            self.behavior = next(behaviors)
            self.disconnected = False
            instances.append(self)

        async def _connect(self):
            if self.behavior == "reject":
                raise ClientException(1000040351, "app secret invalid")

            async def receive_loop():
                raise asyncio.CancelledError
            asyncio.create_task(receive_loop())

        async def _ping_loop(self):
            await asyncio.sleep(3600)

        async def _disconnect(self):
            self.disconnected = True

    monkeypatch.setattr(lark.ws, "Client", FakeClient)
    monkeypatch.setattr(feishu_ws, "MAX_RECONNECT_WAIT", 0)
    states = []
    listener = feishu_ws.FeishuListener("app", "secret", on_message=lambda e: None,
                                        on_state=lambda online, error: states.append((online, error)),
                                        direct=False)
    asyncio.run(asyncio.wait_for(listener.run(), 5))

    assert len(instances) == 2 and all(client.disconnected for client in instances)
    assert states[0] == (True, "")
    assert states[1][0] is False and "中断" in states[1][1]
    assert states[2][0] is False and "拒绝" in states[2][1]
    assert states[-1] == (False, "")
    assert not listener.online.is_set()


def test_stop_ends_connected_loop(monkeypatch):
    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def _connect(self):
            pass

        async def _ping_loop(self):
            await asyncio.sleep(3600)

        async def _disconnect(self):
            pass

    monkeypatch.setattr(lark.ws, "Client", FakeClient)
    listener = feishu_ws.FeishuListener("app", "secret", direct=False)

    async def scenario():
        task = asyncio.create_task(listener.run())
        await asyncio.sleep(0.2)
        assert listener.online.is_set()
        listener._stop.set()
        await asyncio.wait_for(task, 5)

    asyncio.run(scenario())
    assert not listener.online.is_set()


def test_direct_connection_disables_proxy_and_sdk_log(monkeypatch):
    import lark_oapi.core.http.transport as transport
    import lark_oapi.ws.client as ws_module
    from lark_oapi.core.log import logger

    monkeypatch.setattr(ws_module, "requests", ws_module.requests)
    monkeypatch.setattr(transport, "requests", transport.requests)
    monkeypatch.setattr(logger, "disabled", False)
    close = feishu_ws._use_direct_connection()
    try:
        assert logger.disabled is True
        assert ws_module.requests.post.__closure__  # 已替换为直连会话
        assert transport.requests.request.__self__.trust_env is False
    finally:
        close()
