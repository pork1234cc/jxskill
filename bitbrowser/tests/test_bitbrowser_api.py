"""bitbrowser_api 的单元测试：用假的 Session.post 代替真实比特客户端。"""

import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import bitbrowser_api as bit


def test_filter_windows_local():
    rows = [{"seq": 0, "name": None}, {"seq": "002", "name": "A"},
            {"seq": 3, "name": "002"}, {"name": "Test 007"}]
    assert bit.filter_windows(rows, "002，test 0") == [rows[0], rows[1], rows[3]]
    assert bit.filter_windows(rows, "007") == [rows[3]]
    assert bit.filter_windows(rows, "2,A") == [rows[1]]
    assert bit.filter_windows(rows, "") == rows
    assert bit.filter_windows([], "a") == []
    with pytest.raises(ValueError):
        bit.filter_windows(rows, " ,， ")


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class Calls(list):
    """请求记录；handler 按路径返回 FakeResponse 或抛异常。"""

    def __init__(self):
        super().__init__()
        self.state = {"handler": lambda path, body: FakeResponse({"success": True, "data": None})}


@pytest.fixture
def calls(monkeypatch):
    records = Calls()

    def fake_post(self, url, json=None, timeout=None):
        assert self.trust_env is False
        path = url.removeprefix(bit.get_base_url())
        records.append((path, json, timeout))
        return records.state["handler"](path, json)

    monkeypatch.setattr(requests.Session, "post", fake_post)
    monkeypatch.setattr(bit.time, "sleep", lambda _: None)
    bit.set_base_url(bit.DEFAULT_URL)
    return records


def ok(data):
    return FakeResponse({"success": True, "data": data})


def test_list_windows_paginates_until_short_page(calls):
    pages = {0: [{"id": f"w{i}"} for i in range(100)], 1: [{"id": "last"}]}
    calls.state["handler"] = lambda path, body: ok({"list": pages[body["page"]]})
    result = bit.list_windows(group_id="g1")
    assert len(result) == 101
    assert [body["page"] for _, body, _ in calls] == [0, 1]
    assert calls[0][1] == {"page": 0, "pageSize": 100, "groupId": "g1"}


def test_list_windows_empty(calls):
    calls.state["handler"] = lambda path, body: ok({"list": []})
    assert bit.list_windows() == []


def test_list_rejects_duplicate_ids(calls):
    calls.state["handler"] = lambda path, body: ok({"list": [{"id": "a"}] * 100})
    with pytest.raises(bit.BitBrowserError, match="重复"):
        bit.list_groups()


def test_open_headless_sends_args_and_returns_ws(calls):
    calls.state["handler"] = lambda path, body: ok({"ws": "ws://127.0.0.1:1/devtools", "http": "127.0.0.1:1"})
    data = bit.open_window("w1", headless=True)
    path, body, timeout = calls[0]
    assert path == "/browser/open"
    assert body == {"id": "w1", "queue": True, "ignoreDefaultUrls": True, "args": ["--headless"]}
    assert timeout == bit.OPEN_TIMEOUT
    assert data["ws"].startswith("ws://")


def test_open_without_ws_raises(calls):
    calls.state["handler"] = lambda path, body: ok({})
    with pytest.raises(bit.BitBrowserError, match="CDP"):
        bit.open_window("w1")


def test_close_waits_until_process_exits(calls):
    running = iter([{"w1": 123}, {}])
    calls.state["handler"] = lambda path, body: ok(next(running) if path == "/browser/pids" else None)
    bit.close_window("w1")
    assert [path for path, _, _ in calls] == ["/browser/close", "/browser/pids", "/browser/pids"]


def test_close_timeout_raises(calls, monkeypatch):
    calls.state["handler"] = lambda path, body: ok({"w1": 123} if path == "/browser/pids" else None)
    clock = iter([0, 0, 10])
    monkeypatch.setattr(bit.time, "monotonic", lambda: next(clock))
    with pytest.raises(bit.BitBrowserError, match="仍在运行"):
        bit.close_window("w1", wait_timeout=5)


def test_get_running_skips_empty_and_short_circuits(calls):
    assert bit.get_running([]) == {}
    assert calls == []
    calls.state["handler"] = lambda path, body: ok({"a": 1, "b": 0})
    assert bit.get_running(["a", "b"]) == {"a": 1}


def test_api_failure_message(calls):
    calls.state["handler"] = lambda path, body: FakeResponse({"success": False, "msg": "窗口不存在"})
    with pytest.raises(bit.BitBrowserError, match="窗口不存在"):
        bit.get_window("x")


@pytest.mark.parametrize("error, keyword", [
    (requests.ReadTimeout(), "超时"),
    (requests.ConnectTimeout(), "超时"),
    (requests.ConnectionError(), "连接比特浏览器失败"),
])
def test_network_errors_are_translated(calls, error, keyword):
    def raise_error(path, body):
        raise error
    calls.state["handler"] = raise_error
    with pytest.raises(bit.BitBrowserError, match=keyword):
        bit.ping()


def test_http_429_and_bad_json(calls):
    calls.state["handler"] = lambda path, body: FakeResponse({}, status=429)
    with pytest.raises(bit.BitBrowserError, match="429"):
        bit.ping()
    calls.state["handler"] = lambda path, body: FakeResponse(ValueError("bad"))
    with pytest.raises(bit.BitBrowserError, match="JSON"):
        bit.ping()


FALLBACK = "连接不上，请确认比特浏览器已登录、地址填写正确"


@pytest.mark.parametrize("response, message", [
    (requests.ReadTimeout(), "比特浏览器没有响应，请稍后再试"),
    (requests.ConnectTimeout(), "比特浏览器没有响应，请稍后再试"),
    (requests.ConnectionError(), "连接不上，请确认比特浏览器已打开、地址填写正确"),
    (FakeResponse({}, status=429), "比特浏览器正忙，请稍后再试"),
    (FakeResponse({}, status=500), FALLBACK),
    (FakeResponse(ValueError("bad")), FALLBACK),
    (FakeResponse({"success": False}), FALLBACK),
    # 接口业务失败：给出整理后的接口原因，不再落到“连接不上”
    (FakeResponse({"success": False, "msg": "  窗口不存在\n请刷新 "}), "比特浏览器提示：窗口不存在 请刷新"),
    (FakeResponse({"success": False, "msg": "timeout of 30000ms exceeded"}), "比特浏览器正忙，请稍后再试"),
    (FakeResponse({"success": False, "msg": "很长" * 100}), "比特浏览器提示：" + "很长" * 40 + "…"),
])
def test_plain_failure_for_users(calls, response, message):
    # 给使用者看的原因：不带接口路径和状态码，按失败类型说清怎么处理。
    def handle(path, body):
        if isinstance(response, Exception):
            raise response
        return response
    calls.state["handler"] = handle
    with pytest.raises(bit.BitBrowserError) as caught:
        bit.ping()
    assert bit.plain_failure(caught.value) == message
    assert bit.plain_failure(caught.value, "读取失败") == ("读取失败" if message == FALLBACK else message)


def test_management_payloads(calls):
    bit.move_windows_to_group(["a"], "g")
    bit.update_windows_partial(["a"], {"name": "n"})
    bit.update_windows_proxy(["a"], "socks5", "1.2.3.4", 1080)
    assert calls[0][:2] == ("/browser/group/update", {"browserIds": ["a"], "groupId": "g"})
    assert calls[1][:2] == ("/browser/update/partial", {"name": "n", "ids": ["a"]})
    assert calls[2][1]["proxyType"] == "socks5" and calls[2][1]["ids"] == ["a"]
    with pytest.raises(bit.BitBrowserError):
        bit.update_windows_proxy([], "noproxy")
    # proxy_type 必传：只传窗口 ID 不能清掉代理
    with pytest.raises(TypeError):
        bit.update_windows_proxy(["a"])
    assert len(calls) == 3
    bit.update_windows_proxy(["a"], "noproxy")
    assert calls[3][1]["proxyType"] == "noproxy"


def test_set_base_url_strips_slash(calls):
    bit.set_base_url("http://127.0.0.1:9999/")
    bit.ping()
    assert bit.get_base_url() == "http://127.0.0.1:9999"
