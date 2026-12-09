"""feishu_bot 的单元测试：替换扫码创建、长连接和发消息，不连飞书。"""

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("lark_oapi")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import feishu_bot  # noqa: E402
import feishu_ws  # noqa: E402
import requests  # noqa: E402


def test_create_bot_uses_default_template(monkeypatch):
    calls = {}

    def fake_create_app(on_qr_code, **kwargs):
        calls.update(kwargs)
        return {"app_id": "cli_1"}

    monkeypatch.setattr(feishu_bot, "create_app", fake_create_app)
    assert feishu_bot.create_bot(lambda url, expire: None, name="助手")["app_id"] == "cli_1"
    assert calls["full_template"] is True and tuple(calls["scopes"]) == () and calls["name"] == "助手"
    feishu_bot.create_bot(lambda url, expire: None, extra_scopes=["bitable:app"])
    assert calls["scopes"] == ["bitable:app"]


def reply_event(open_id="ou_1", chat_type="p2p", app_id="cli_1"):
    return {"header": {"app_id": app_id, "event_type": "im.message.receive_v1", "tenant_key": "t_1"},
            "event": {"sender": {"sender_type": "user", "sender_id": {"open_id": open_id}},
                      "message": {"chat_type": chat_type, "chat_id": "oc_1", "message_type": "sticker"}}}


def test_owner_reply_only_accepts_owner_private_message():
    assert feishu_bot.owner_reply(reply_event(), "cli_1", "ou_1") == {
        "open_id": "ou_1", "chat_id": "oc_1", "tenant_key": "t_1"}
    assert feishu_bot.owner_reply(reply_event(open_id="ou_2"), "cli_1", "ou_1") is None
    assert feishu_bot.owner_reply(reply_event(chat_type="group"), "cli_1", "ou_1") is None
    assert feishu_bot.owner_reply(reply_event(app_id="cli_2"), "cli_1", "ou_1") is None


def fake_listener(online=True, error=""):
    """start 后先报告连接状态；事件由测试通过实例的 on_message 投递。"""
    instances = []

    class FakeListener:
        def __init__(self, app_id, app_secret, on_message=None, on_state=None, **kwargs):
            self.on_message, self.on_state, self.stopped = on_message, on_state, False
            instances.append(self)

        def start(self):
            threading.Thread(target=lambda: self.on_state(online, error), daemon=True).start()

        def stop(self, timeout=20):
            self.stopped = True

    return FakeListener, instances


def test_bind_owner_prompts_then_returns_owner_reply(monkeypatch):
    sent, prompted = [], threading.Event()
    monkeypatch.setattr(feishu_bot, "send_text", lambda *args: sent.append(args) or True)

    def on_prompted(ok):
        assert ok
        prompted.set()

    listener, instances = fake_listener()
    monkeypatch.setattr(feishu_ws, "FeishuListener", listener)
    waiter = {}
    thread = threading.Thread(target=lambda: waiter.update(
        result=feishu_bot.bind_owner("cli_1", "secret", "ou_1", on_prompted=on_prompted, timeout=5)))
    thread.start()
    assert prompted.wait(5)
    assert sent[0] == ("cli_1", "secret", "open_id", "ou_1", feishu_bot.PROMPT_TEXT)
    instances[0].on_message(reply_event(open_id="ou_2"))
    instances[0].on_message(reply_event())
    thread.join(5)
    assert waiter["result"] == {"open_id": "ou_1", "chat_id": "oc_1", "tenant_key": "t_1"}
    assert sent[-1] == ("cli_1", "secret", "chat_id", "oc_1", feishu_bot.DONE_TEXT)
    assert instances[0].stopped


def test_bind_owner_stop_timeout_and_rejected(monkeypatch):
    monkeypatch.setattr(feishu_bot, "send_text", lambda *args: True)
    monkeypatch.setattr(feishu_ws, "FeishuListener", fake_listener()[0])
    stop = threading.Event()
    stop.set()
    assert feishu_bot.bind_owner("cli_1", "secret", "ou_1", stop_event=stop, timeout=5) is None
    with pytest.raises(TimeoutError):
        feishu_bot.bind_owner("cli_1", "secret", "ou_1", timeout=0.6)
    monkeypatch.setattr(feishu_ws, "FeishuListener", fake_listener(online=False, error="飞书长连接被拒绝：bad")[0])
    with pytest.raises(feishu_bot.RegisterError, match="重新扫码"):
        feishu_bot.bind_owner("cli_1", "secret", "ou_1", timeout=5)


def test_send_text_reports_result_without_raising(monkeypatch):
    posts = []

    class Session:
        def __init__(self, replies):
            self.replies, self.trust_env = replies, True

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kwargs):
            posts.append((url, kwargs, self.trust_env))
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return SimpleNamespace(json=lambda: reply)

    def use(*replies):
        monkeypatch.setattr(feishu_bot.requests, "Session", lambda: Session(list(replies)))

    use({"code": 0, "tenant_access_token": "t-1"}, {"code": 0})
    assert feishu_bot.send_text("cli_1", "secret", "open_id", "ou_1", "你好") is True
    url, kwargs, trust_env = posts[-1]
    assert url.endswith("/im/v1/messages") and kwargs["params"] == {"receive_id_type": "open_id"}
    assert kwargs["headers"]["Authorization"] == "Bearer t-1" and trust_env is False
    use({"code": 10014})
    assert feishu_bot.send_text("cli_1", "secret", "open_id", "ou_1", "你好") is False
    use(requests.ConnectionError())
    assert feishu_bot.send_text("cli_1", "secret", "open_id", "ou_1", "你好") is False
