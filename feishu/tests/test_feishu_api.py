"""feishu_api 的单元测试：用假的 Session 代替真实飞书接口。"""

import base64
import hashlib
import hmac
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import feishu_api as fs


def test_plan_fields_without_write():
    fields = [{"field_name": "A", "type": 1}, {"field_name": "B", "type": 2}]
    spec = {"A": 5, "B": 1, "C": (3, {"options": []})}
    assert fs.plan_fields(fields, spec) == {"missing": ["C"], "mismatched": ["A", "B"]}
    assert fs.plan_fields(fields, spec, compatible={"A": {1}})["mismatched"] == ["B"]
    assert fs.plan_fields([], {}) == {"missing": [], "mismatched": []}


def test_compare_fields():
    wanted = {"A": "你好", "B": [{"file_token": "one"}], "C": 0, "D": None}
    actual = {"A": [{"type": "text", "text": "你好"}],
              "B": [{"file_token": "one", "size": 100}], "C": False, "extra": 1}
    assert fs.compare_fields(wanted, actual, text_fields=("A",), attachment_fields=("B",)) == ["C", "D"]
    actual["B"][0]["file_token"] = "two"
    assert fs.compare_fields({"B": wanted["B"]}, actual, attachment_fields=("B",)) == ["B"]
    with pytest.raises(ValueError):
        fs.compare_fields({"B": [{}]}, actual, attachment_fields=("B",))
    assert fs.compare_fields({}, {}) == []


class FakeResponse:
    def __init__(self, payload, status=200, content=b""):
        self.payload = payload
        self.status_code = status
        self.content = content
        self.text = str(payload)

    def json(self):
        if self.payload is None:
            raise ValueError("not json")
        return self.payload

    def iter_content(self, size):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def ok(data=None, **extra):
    return FakeResponse({"code": 0, "msg": "ok", "data": data or {}, **extra})


class Calls(list):
    def __init__(self):
        super().__init__()
        self.handler = lambda method, path, kw: ok()
        self.token_calls = 0


@pytest.fixture
def calls(monkeypatch):
    records = Calls()

    def fake_request(self, method, url, **kw):
        path = url.removeprefix(fs.BASE_URL)
        records.append((method, path, kw))
        return records.handler(method, path, kw)

    def fake_post(self, url, json=None, timeout=None):
        if url.endswith("/tenant_access_token/internal"):
            records.token_calls += 1
            return FakeResponse({"code": 0, "tenant_access_token": f"t{records.token_calls}", "expire": 7200})
        return fake_request(self, "POST", url, json=json)

    def fake_get(self, url, **kw):
        return fake_request(self, "GET", url, **kw)

    monkeypatch.setattr(requests.Session, "request", fake_request)
    monkeypatch.setattr(requests.Session, "post", fake_post)
    monkeypatch.setattr(requests.Session, "get", fake_get)
    monkeypatch.setattr(fs.time, "sleep", lambda _: None)
    fs.configure("app", "secret")
    return records


def test_token_cached_and_refreshed_on_expiry_code(calls):
    responses = iter([FakeResponse({"code": 99991663, "msg": "expired"}), ok({"x": 1})])
    calls.handler = lambda m, p, kw: next(responses)
    assert fs.request("GET", "/a") == {"x": 1}
    assert calls.token_calls == 2
    assert calls[-1][2]["headers"]["Authorization"] == "Bearer t2"
    calls.handler = lambda m, p, kw: ok()
    fs.request("GET", "/b")
    assert calls.token_calls == 2


def test_missing_config_raises(monkeypatch):
    fs.configure("", "")
    with pytest.raises(fs.FeishuError, match="configure"):
        fs.get_tenant_token()


@pytest.mark.parametrize("code", [1254291, 1770036])
def test_temporary_error_retries_then_succeeds(calls, code):
    responses = iter([FakeResponse({"code": code, "msg": "conflict"}), ok({"done": True})])
    calls.handler = lambda m, p, kw: next(responses)
    assert fs.request("POST", "/w") == {"done": True}


def test_temporary_error_gives_up_after_retries(calls):
    calls.handler = lambda m, p, kw: FakeResponse({"code": 99991400, "msg": "limit"})
    with pytest.raises(fs.FeishuError) as info:
        fs.request("POST", "/w")
    assert info.value.temporary
    assert len(calls) == 1 + len(fs.RETRY_WAITS)


def test_permanent_error_has_chinese_message(calls):
    calls.handler = lambda m, p, kw: FakeResponse({"code": 91403, "msg": "forbidden"}, status=403)
    with pytest.raises(fs.FeishuError, match="文档应用") as info:
        fs.list_tables("app")
    assert not info.value.temporary
    assert len(calls) == 1


def test_list_records_paginates_and_handles_null_items(calls):
    pages = iter([ok({"items": [{"record_id": "r1"}], "has_more": True, "page_token": "p2"}),
                  ok({"items": None, "has_more": False})])
    calls.handler = lambda m, p, kw: next(pages)
    rows = fs.list_records("app", "tbl", filter={"conjunction": "and", "conditions": []})
    assert rows == [{"record_id": "r1"}]
    assert calls[0][1] == "/bitable/v1/apps/app/tables/tbl/records/search"
    assert calls[0][2]["params"] == {"page_size": 500}
    assert calls[1][2]["params"] == {"page_size": 500, "page_token": "p2"}


def test_list_records_limit(calls):
    calls.handler = lambda m, p, kw: ok({"items": [{"record_id": str(i)} for i in range(5)],
                                         "has_more": True, "page_token": "n"})
    assert len(fs.list_records("app", "tbl", limit=3)) == 3
    assert len(calls) == 1


def test_batch_create_chunks_with_client_token(calls, monkeypatch):
    monkeypatch.setattr(fs, "BATCH_SIZE", 2)
    calls.handler = lambda m, p, kw: ok({"records": [{"record_id": "x"}] * len(kw["json"]["records"])})
    created = fs.batch_create_records("app", "tbl", [{"a": i} for i in range(5)])
    assert len(created) == 5
    assert len(calls) == 3
    tokens = {kw["params"]["client_token"] for _, _, kw in calls}
    assert len(tokens) == 3


def test_upsert_splits_update_and_create(calls):
    def handler(method, path, kw):
        if path.endswith("/records/search"):
            return ok({"items": [{"record_id": "r1", "fields": {"编号": [{"text": "A", "type": "text"}]}}]})
        return ok({"records": []})
    calls.handler = handler
    result = fs.upsert_records("app", "tbl", "编号", [{"编号": "A", "v": 1}, {"编号": "B"}, {"编号": "B", "v": 2},
                                                     {"编号": ""}])
    assert result == {"created": 1, "updated": 1}
    update = next(kw for _, p, kw in calls if p.endswith("batch_update"))
    assert update["json"]["records"] == [{"record_id": "r1", "fields": {"编号": "A", "v": 1}}]
    create = next(kw for _, p, kw in calls if p.endswith("batch_create"))
    assert create["json"]["records"] == [{"fields": {"编号": "B", "v": 2}}]


def test_ensure_fields_creates_missing_and_reports_mismatch(calls):
    def handler(method, path, kw):
        if method == "GET":
            return ok({"items": [{"field_name": "标题", "type": 1}, {"field_name": "日期", "type": 1}]})
        return ok({"field": {"field_name": kw["json"]["field_name"]}})
    calls.handler = handler
    result = fs.ensure_fields("app", "tbl", {"标题": 1, "日期": 5, "状态": (3, {"options": [{"name": "待处理"}]})})
    assert result == {"created": ["状态"], "mismatched": ["日期"]}
    assert calls[-1][2]["json"]["property"] == {"options": [{"name": "待处理"}]}


@pytest.mark.parametrize("value, expected", [
    (None, ""), ("  a ", "a"), (3, "3"), (True, "是"),
    ([{"type": "text", "text": "你"}, {"type": "text", "text": "好"}], "你好"),
    (["选项1", "选项2"], "选项1,选项2"),
    ([{"name": "张三", "id": "ou"}], "张三"),
    ({"link": "https://x", "text": "官网"}, "官网"),
])
def test_field_text(value, expected):
    assert fs.field_text(value) == expected


def test_upload_media_rejects_large_file(calls, monkeypatch):
    monkeypatch.setattr(fs, "UPLOAD_MAX_BYTES", 3)
    with pytest.raises(fs.FeishuError, match="MB"):
        fs.upload_media("app", "a.png", b"1234")
    assert calls == []


def test_create_bitable_table_and_add_member(calls):
    """应用自己新建表格：建表格、建数据表（第一列为索引列），再把本人加为可管理。"""
    calls.handler = lambda m, p, kw: ok({"app": {"app_token": "bas_1", "default_table_id": "tbl_0",
                                                 "url": "https://x.feishu.cn/base/bas_1"}})
    assert fs.create_bitable("订单记录")["app_token"] == "bas_1"
    assert calls[-1][:2] == ("POST", "/bitable/v1/apps") and calls[-1][2]["json"] == {"name": "订单记录"}
    fs.create_bitable("订单记录", folder_token="fld_1")
    assert calls[-1][2]["json"] == {"name": "订单记录", "folder_token": "fld_1"}
    calls.handler = lambda m, p, kw: ok({"table_id": "tbl_1"})
    assert fs.create_table("bas_1", "订单", {"订单号": 1, "状态": (3, {"options": [{"name": "待处理"}]}),
                                            "附件": 17}) == "tbl_1"
    assert calls[-1][1] == "/bitable/v1/apps/bas_1/tables"
    assert calls[-1][2]["json"] == {"table": {"name": "订单", "fields": [
        {"field_name": "订单号", "type": 1},
        {"field_name": "状态", "type": 3, "property": {"options": [{"name": "待处理"}]}},
        {"field_name": "附件", "type": 17}]}}
    calls.handler = lambda m, p, kw: ok({"member": {}})
    fs.add_member("bas_1", "ou_1")
    assert calls[-1][:2] == ("POST", "/drive/v1/permissions/bas_1/members")
    assert calls[-1][2]["params"] == {"type": "bitable"}
    assert calls[-1][2]["json"] == {"member_type": "openid", "member_id": "ou_1", "perm": "full_access"}


def test_link_share_transfer_owner_and_delete_table(calls):
    # 默认只在企业内可读，不公开到互联网
    fs.set_link_share("bas_1")
    assert calls[-1][:2] == ("PATCH", "/drive/v1/permissions/bas_1/public")
    assert calls[-1][2]["params"] == {"type": "bitable"}
    assert calls[-1][2]["json"] == {"link_share_entity": "tenant_readable"}
    fs.set_link_share("bas_1", "anyone_editable")
    assert calls[-1][2]["json"] == {"link_share_entity": "anyone_editable", "external_access": True}
    fs.set_link_share("doc_1", "tenant_editable", doc_type="docx")
    assert calls[-1][2]["params"] == {"type": "docx"} and calls[-1][2]["json"] == {
        "link_share_entity": "tenant_editable"}
    fs.transfer_owner("bas_1", "ou_1")
    assert calls[-1][:2] == ("POST", "/drive/v1/permissions/bas_1/members/transfer_owner")
    assert calls[-1][2]["params"] == {"type": "bitable", "need_notification": "false", "remove_old_owner": "false",
                                      "stay_put": "false", "old_owner_perm": "full_access"}
    assert calls[-1][2]["json"] == {"member_type": "openid", "member_id": "ou_1"}
    fs.transfer_owner("bas_1", "ou_1", stay_put=True)
    assert calls[-1][2]["params"]["stay_put"] == "true"
    fs.delete_table("bas_1", "tbl_0")
    assert calls[-1][:2] == ("DELETE", "/bitable/v1/apps/bas_1/tables/tbl_0")


def test_create_bitable_requires_token(calls):
    calls.handler = lambda m, p, kw: ok({"app": {}})
    with pytest.raises(fs.FeishuError, match="app_token"):
        fs.create_bitable("x")
    calls.handler = lambda m, p, kw: ok({})
    with pytest.raises(fs.FeishuError, match="table_id"):
        fs.create_table("bas_1", "x")


def test_upload_media_returns_token(calls):
    calls.handler = lambda m, p, kw: ok({"file_token": "ft"})
    assert fs.upload_media("app", "a.png", b"12") == "ft"
    assert calls[0][2]["data"]["parent_node"] == "app"


def test_download_attachment_uses_file_token_for_foreign_url(calls):
    calls.handler = lambda m, p, kw: FakeResponse({}, content=b"img")
    assert fs.download_attachment({"url": "https://other/x", "file_token": "ft"}) == b"img"
    assert calls[0][1] == "/drive/v1/medias/ft/download"


def test_send_text_serializes_content(calls):
    calls.handler = lambda m, p, kw: ok({"message_id": "om_1"})
    assert fs.send_text("oc_1", "你好") == "om_1"
    body = calls[0][2]["json"]
    assert body["content"] == '{"text": "你好"}'
    assert calls[0][2]["params"] == {"receive_id_type": "chat_id"}


def test_webhook_send_signs(calls, monkeypatch):
    monkeypatch.setattr(fs.time, "time", lambda: 1700000000)
    calls.handler = lambda m, p, kw: FakeResponse({"code": 0, "msg": "success"})
    fs.webhook_send("https://hook", "hi", secret="s")
    body = calls[0][2]["json"]
    expected = base64.b64encode(hmac.new(b"1700000000\ns", digestmod=hashlib.sha256).digest()).decode()
    assert body["sign"] == expected and body["timestamp"] == "1700000000"
    calls.handler = lambda m, p, kw: FakeResponse({"code": 19021, "msg": "sign match fail"})
    with pytest.raises(fs.FeishuError, match="19021"):
        fs.webhook_send("https://hook", "hi", secret="s")


def test_network_error_not_retried(calls):
    def boom(method, path, kw):
        raise requests.ConnectionError()
    calls.handler = boom
    with pytest.raises(fs.FeishuError, match="连接飞书失败"):
        fs.request("POST", "/w")
    assert len(calls) == 1


def test_timeout_not_retried(calls):
    # 写操作超时可能已生效，不自动重试
    def slow(method, path, kw):
        raise requests.ReadTimeout()
    calls.handler = slow
    with pytest.raises(fs.FeishuError, match="超时") as caught:
        fs.request("POST", "/w")
    assert caught.value.temporary and len(calls) == 1
