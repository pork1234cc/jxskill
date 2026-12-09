"""feishu_app、feishu_registration 的单元测试：替换扫码注册请求，不连飞书。"""

import base64
import gzip
import json
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("segno")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import feishu_app
import feishu_registration as registration
import requests
from feishu_registration import AppAccessDeniedError, AppExpiredError, RegisterAppError

RESULT = {"client_id": "cli_1", "client_secret": "secret", "user_info": {"open_id": "ou_1", "tenant_brand": "feishu"}}
QR_URI = "https://open.feishu.cn/page/register?user_code=ABC"


def fake_register(calls, result=RESULT):
    """模拟 register_app，记录收到的参数。"""
    original = registration.requests

    def register_app(on_qr_code, on_status_change=None, source=None, cancel_event=None, domain=None,
                     lark_domain=None, app_preset=None, addons=None, create_only=None, app_id=None):
        calls.update(source=source, app_preset=app_preset, addons=addons, app_id=app_id,
                     patched=registration.requests is not original)
        on_qr_code({"url": "https://open.feishu.cn/page/launcher?user_code=X", "expire_in": 3600})
        return result

    return register_app


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class FakePoster:
    """按顺序返回注册接口响应，并记录请求内容。"""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, data=None, **kwargs):
        self.calls.append(parse_qs(data))
        return FakeResponse(self.responses.pop(0))


def flow_responses(*polls, interval=0):
    return ({"supported_auth_methods": ["client_secret"]},
            {"device_code": "dev", "interval": interval, "expires_in": 60, "verification_uri_complete": QR_URI},
            *polls)


def test_build_addons():
    assert feishu_app.build_addons(feishu_app.BITABLE_SCOPES) == {"scopes": {"tenant": ["bitable:app"]},
                                                                 "preset": False}
    assert feishu_app.build_addons(full_template=True) is None
    assert feishu_app.build_addons(["a"], ["e"], ["c"], full_template=True) == {
        "scopes": {"tenant": ["a"]}, "events": {"items": {"tenant": ["e"]}}, "callbacks": {"items": ["c"]}}


def test_create_app_passes_scopes_preset_and_restores_requests(monkeypatch):
    calls, original = {}, registration.requests
    monkeypatch.setattr(registration, "register_app", fake_register(calls))
    shown = []
    app = feishu_app.create_app(lambda url, expire: shown.append((url, expire)), scopes=feishu_app.BITABLE_SCOPES,
                                name="{user}的表格", source="demo")
    assert app == {"app_id": "cli_1", "app_secret": "secret", "open_id": "ou_1", "brand": "feishu"}
    assert shown == [("https://open.feishu.cn/page/launcher?user_code=X", 3600)]
    assert calls == {"source": "demo", "app_preset": {"name": "{user}的表格"}, "app_id": None, "patched": True,
                     "addons": {"scopes": {"tenant": ["bitable:app"]}, "preset": False}}
    assert registration.requests is original
    feishu_app.create_app(lambda url, expire: None, full_template=True, app_id="cli_old")
    assert calls["addons"] is None and calls["app_id"] == "cli_old" and calls["app_preset"] is None


def test_create_standard_app_uses_bot_template_with_doc_scopes(monkeypatch):
    calls = {}
    monkeypatch.setattr(registration, "register_app", fake_register(calls))
    feishu_app.create_standard_app(lambda url, expire: None, name="助手",
                                   extra_scopes=["bitable:app", "wiki:wiki"])
    scopes = calls["addons"]["scopes"]["tenant"]
    assert scopes == [*feishu_app.STANDARD_SCOPES, "wiki:wiki"]
    assert "preset" not in calls["addons"]
    assert {"bitable:app", "docs:permission.setting:write_only", "docs:permission.member:transfer",
            "docx:document", "drive:drive"} <= set(scopes)
    assert calls["app_preset"] == {"name": "助手"}


@pytest.mark.parametrize(("error", "text", "code"), [
    (AppAccessDeniedError("access_denied", ""), "取消创建", "access_denied"),
    (AppExpiredError("expired_token", ""), "已过期", "expired_token"),
    (RegisterAppError("abort", "cancelled by caller"), "已取消", "abort"),
    (RegisterAppError("server_error", ""), "server_error", "server_error"),
    (requests.ConnectionError(), "检查网络", ""),
])
def test_create_app_explains_errors(monkeypatch, error, text, code):
    original = registration.requests

    def failing(*args, **kwargs):
        raise error

    monkeypatch.setattr(registration, "register_app", failing)
    with pytest.raises(feishu_app.RegisterError) as caught:
        feishu_app.create_app(lambda url, expire: None, full_template=True)
    assert text in str(caught.value) and caught.value.code == code
    assert registration.requests is original


def test_create_app_requires_complete_result(monkeypatch):
    monkeypatch.setattr(registration, "register_app",
                        fake_register({}, {"client_id": "cli_1", "client_secret": "secret"}))
    with pytest.raises(feishu_app.RegisterError, match="未返回完整"):
        feishu_app.create_app(lambda url, expire: None)


def test_create_app_posts_directly_with_timeout(monkeypatch):
    """真实注册流程走直连 Session，且每个请求带超时。"""
    sent = []

    class Session:
        trust_env = True

        def post(self, url, **kw):
            sent.append(kw)
            return FakeResponse(responses.pop(0))

        def close(self):
            sent.append("closed")

    responses = list(flow_responses(RESULT))
    session = Session()
    monkeypatch.setattr(feishu_app.requests, "Session", lambda: session)
    app = feishu_app.create_app(lambda url, expire: None, scopes=feishu_app.BITABLE_SCOPES)
    assert app["open_id"] == "ou_1" and session.trust_env is False
    assert all(kw["timeout"] == feishu_app.TIMEOUT for kw in sent[:-1]) and sent[-1] == "closed"


def test_register_app_polls_until_success_and_encodes_scopes(monkeypatch):
    poster = FakePoster(*flow_responses({"error": "authorization_pending"}, RESULT))
    monkeypatch.setattr(registration, "requests", poster)
    qr = []
    result = registration.register_app(qr.append, addons={"scopes": {"tenant": ["bitable:app"]}, "preset": False},
                                       app_preset={"name": "助手"})
    assert result["client_id"] == "cli_1"
    assert [call["action"][0] for call in poster.calls] == ["init", "begin", "poll", "poll"]
    params = parse_qs(urlparse(qr[0]["url"]).query)
    assert params["user_code"] == ["ABC"] and params["name"] == ["助手"]
    encoded = params["addons"][0]
    addons = json.loads(gzip.decompress(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))))
    assert addons == {"preset": False, "scopes": {"tenant": ["bitable:app"]}}


def test_register_app_cancel_interrupts_poll_wait(monkeypatch):
    monkeypatch.setattr(registration, "requests", FakePoster(*flow_responses({"error": "authorization_pending"},
                                                                             interval=30)))
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(RegisterAppError) as caught:
        registration.register_app(lambda info: None, cancel_event=cancel)
    assert caught.value.code == "abort" and time.monotonic() - started < 5


@pytest.mark.parametrize(("poll", "error"), [
    ({"error": "expired_token"}, AppExpiredError),
    ({"error": "access_denied"}, AppAccessDeniedError),
    ({"error": "server_error"}, RegisterAppError),
])
def test_register_app_maps_poll_errors(monkeypatch, poll, error):
    monkeypatch.setattr(registration, "requests", FakePoster(*flow_responses(poll)))
    with pytest.raises(error):
        registration.register_app(lambda info: None)


def test_qr_images(tmp_path):
    svg = feishu_app.qr_svg("https://open.feishu.cn/page/launcher?user_code=X")
    assert svg.startswith("<svg viewBox=") and 'fill="#fff"' in svg and "width=" not in svg.split(">")[0]
    feishu_app.qr_png("https://open.feishu.cn", str(tmp_path / "qr.png"))
    assert (tmp_path / "qr.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    data = base64.b64decode(feishu_app.qr_png_data(QR_URI + "&addons=" + "x" * 120, 260))
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert int.from_bytes(data[16:20], "big") <= 260
