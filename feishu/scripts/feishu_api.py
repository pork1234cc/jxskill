"""飞书开放平台接口：凭证、多维表格、附件、消息、读云文档文本。依赖 requests。

只支持飞书国内版（接口地址固定 open.feishu.cn），不支持 Lark 国际版。

有副作用、调用前要先问用户的：set_link_share 设 anyone_*（公开到互联网）、transfer_owner、
add_member、delete_table、delete_record、batch_delete_records、发消息（send_*、webhook_send、update_card），
清单见 SKILL.md“需用户确认的操作”。

踩坑：
- 访问别人的多维表格要在表格“…”里把应用加为文档应用，否则 91403/1254302；手动开权限后要发布版本。
- 应用新建的表格归应用所有，本人看不到，要 add_member；bitable:app 覆盖新建、读写、附件、加协作者。
- set_link_share 要 docs:permission.setting:write_only，默认 tenant_readable；anyone_* 须同时传 external_access=true（已自动带）；
  transfer_owner 要 docs:permission.member:transfer，stay_put=false 移到新所有者“我的空间”根目录，
  old_owner_perm=full_access 应用保留可管理；放在加协作者、改分享之后（2026-12-04 实测）。
- 转移后可在云盘随意移动，协作者和分享不变；移入知识库后应用可能失去访问权限。
- 多维表格内数据表不能重名；默认空表 default_table_id 可用 delete_table 删除。
- 读记录必须翻页；表为空时 items 为 null。
- 限流与同表写冲突（1254290/1254291 等）是暂时错误，已自动退避重试；
  响应超时和网络错误不重试，直接抛 FeishuError（temporary=True），写操作超时可能已生效，由调用方决定是否重试。
- 连续在同一文件夹建文件或转出文件会报 1770036 folder locked（2026-12-04 实测），同样自动退避重试。
- 日期字段是毫秒时间戳；附件列只能写 file_token；单次上传上限 20MB。
- upload_media 图片用 parent_type=bitable_image，其他文件用 bitable_file。
- update_record 传入附件列时整列替换。
- 列名必须完全一致（含空格、大小写）。
- create_table 第一列是索引列，不能是附件。
- 字段类型：1 文本 2 数字 3 单选 4 多选 5 日期 7 复选框 11 人员 13 电话 15 超链接 17 附件 1001 创建时间 1002 修改时间。
- 卡片要对所有人更新，卡片需开启“共享卡片”（update_multi）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json as json_lib
import threading
import time
import uuid
from datetime import datetime
from typing import Any

import requests

BASE_URL = "https://open.feishu.cn/open-apis"
TIMEOUT = 30
TOKEN_REFRESH_MARGIN = 300
UPLOAD_MAX_BYTES = 20 * 1024 * 1024
BATCH_SIZE = 500
RETRY_WAITS = (1, 2, 4)

TOKEN_CODES = {99991661, 99991663, 99991664, 99991668}
TEMPORARY_CODES = {99991400, 1254290, 1254291, 1254607, 1255040, 1770036}
MESSAGES = {
    10003: "飞书应用 ID 或密钥不对",
    10014: "飞书应用密钥不对",
    91402: "飞书里找不到要访问的内容",
    91403: "没有权限访问这个多维表格，请在多维表格右上角“…”里把应用加为文档应用",
    99991672: "飞书应用没有开通所需权限，开通后要发布应用版本",
    1254040: "找不到这个多维表格，请检查 APP Token",
    1254041: "找不到这个数据表，可能已被删除",
    1254043: "找不到这一行，可能已被删除",
    1254045: "数据表里没有这个字段，请检查列名",
    1254302: "没有权限访问这个多维表格，请在多维表格右上角“…”里把应用加为文档应用",
}

_config = {"app_id": "", "app_secret": "", "proxy": False}
_token = {"value": "", "expires": 0.0}
_token_lock = threading.Lock()


class FeishuError(RuntimeError):

    def __init__(self, message: str, code: int | None = None, temporary: bool = False):
        super().__init__(message)
        self.code = code
        self.temporary = temporary


def configure(app_id: str, app_secret: str, use_system_proxy: bool = False) -> None:
    _config.update(app_id=app_id.strip(), app_secret=app_secret.strip(), proxy=use_system_proxy)
    _token.update(value="", expires=0.0)


def _session() -> requests.Session:
    http = requests.Session()
    http.trust_env = _config["proxy"]
    return http


def _error_for(code: int, msg: str, status: int) -> FeishuError:
    temporary = code in TEMPORARY_CODES or status == 429 or status >= 500
    if code in MESSAGES:
        text = MESSAGES[code]
    elif temporary:
        text = "飞书暂时繁忙，稍后重试"
    else:
        text = "飞书报错"
    return FeishuError(f"{text}（code={code}：{msg}）", code=code, temporary=temporary)


def _parse(response: requests.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("code"), int):
        status = response.status_code
        temporary = status == 429 or status >= 500
        raise FeishuError(f"飞书返回的内容无法识别（HTTP {status}）", temporary=temporary)
    if body["code"] != 0:
        raise _error_for(body["code"], str(body.get("msg") or ""), response.status_code)
    return body


def get_tenant_token(force: bool = False) -> str:
    with _token_lock:
        if not force and _token["value"] and time.monotonic() < _token["expires"] - TOKEN_REFRESH_MARGIN:
            return _token["value"]
        if not _config["app_id"] or not _config["app_secret"]:
            raise FeishuError("没有设置飞书应用 ID 和密钥，请先调用 configure")
        try:
            with _session() as http:
                response = http.post(BASE_URL + "/auth/v3/tenant_access_token/internal", timeout=TIMEOUT,
                                     json={"app_id": _config["app_id"], "app_secret": _config["app_secret"]})
        except requests.RequestException as exc:
            raise FeishuError("连接飞书失败，请检查网络", temporary=True) from exc
        body = _parse(response)
        token = body.get("tenant_access_token")
        if not isinstance(token, str) or not token:
            raise FeishuError("飞书没有返回访问凭证")
        expire = body.get("expire")
        _token.update(value=token, expires=time.monotonic() + (expire if isinstance(expire, int) else 7200))
        return token


def request(method: str, path: str, *, params: dict | None = None, json: Any = None,
            data: dict | None = None, files: dict | None = None) -> dict[str, Any]:
    refreshed = False
    attempt = 0
    while True:
        headers = {"Authorization": f"Bearer {get_tenant_token()}"}
        try:
            with _session() as http:
                response = http.request(method, BASE_URL + path, params=params, json=json, data=data,
                                        files=files, headers=headers, timeout=TIMEOUT)
        # 超时和网络错误不自动重试：写操作超时可能已生效，重试会重复写入
        except requests.Timeout as exc:
            raise FeishuError(f"飞书响应超时：{path}", temporary=True) from exc
        except requests.RequestException as exc:
            raise FeishuError(f"连接飞书失败：{path}，请检查网络", temporary=True) from exc
        try:
            return _parse(response).get("data") or {}
        except FeishuError as exc:
            if exc.code in TOKEN_CODES and not refreshed:
                refreshed = True
                _token.update(value="", expires=0.0)
                continue
            if exc.temporary and attempt < len(RETRY_WAITS):
                time.sleep(RETRY_WAITS[attempt])
                attempt += 1
                continue
            raise


def _paginate(method: str, path: str, page_size: int, limit: int | None = None,
              params: dict | None = None, json: Any = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page_token = ""
    while limit is None or len(items) < limit:
        query = {**(params or {}), "page_size": page_size}
        if page_token:
            query["page_token"] = page_token
        data = request(method, path, params=query, json=json)
        items.extend(data.get("items") or [])
        new_token = data.get("page_token") or ""
        if not data.get("has_more") or not new_token or new_token == page_token:
            break
        page_token = new_token
    return items if limit is None else items[:limit]


def _chunks(rows: list):
    for start in range(0, len(rows), BATCH_SIZE):
        yield rows[start:start + BATCH_SIZE]


def _field_list(spec: dict[str, int | tuple[int, dict]]) -> list[dict[str, Any]]:
    fields = []
    for name, value in spec.items():
        field_type, prop = value if isinstance(value, tuple) else (value, None)
        fields.append({"field_name": name, "type": field_type, **({"property": prop} if prop else {})})
    return fields


def create_bitable(name: str, folder_token: str = "") -> dict[str, Any]:
    body = {"name": name, **({"folder_token": folder_token} if folder_token else {})}
    app = request("POST", "/bitable/v1/apps", json=body).get("app") or {}
    if not app.get("app_token"):
        raise FeishuError("飞书没有返回新建多维表格的 app_token")
    return app


def create_table(app_token: str, name: str, fields: dict[str, int | tuple[int, dict]] | None = None) -> str:
    table: dict[str, Any] = {"name": name}
    if fields:
        table["fields"] = _field_list(fields)
    table_id = request("POST", _app(app_token) + "/tables", json={"table": table}).get("table_id")
    if not isinstance(table_id, str) or not table_id:
        raise FeishuError("飞书没有返回新建数据表的 table_id")
    return table_id


def _app(app_token: str) -> str:
    return f"/bitable/v1/apps/{app_token}"


def _table(app_token: str, table_id: str) -> str:
    return f"/bitable/v1/apps/{app_token}/tables/{table_id}"


def delete_table(app_token: str, table_id: str) -> None:
    request("DELETE", _table(app_token, table_id))


def list_tables(app_token: str) -> list[dict[str, Any]]:
    return _paginate("GET", _app(app_token) + "/tables", 100)


def list_fields(app_token: str, table_id: str) -> list[dict[str, Any]]:
    return _paginate("GET", _table(app_token, table_id) + "/fields", 100)


def create_field(app_token: str, table_id: str, name: str, field_type: int,
                 prop: dict | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"field_name": name, "type": field_type}
    if prop:
        body["property"] = prop
    return request("POST", _table(app_token, table_id) + "/fields", json=body).get("field") or {}


def plan_fields(fields: list[dict[str, Any]], spec: dict[str, int | tuple[int, dict]],
                *, compatible: dict[str, set[int]] | None = None) -> dict[str, list[str]]:
    """本地比较字段名和类型，不建列。兼容类型按列显式传入。"""
    existing = {f["field_name"]: f["type"] for f in fields}
    missing, mismatched = [], []
    for name, value in spec.items():
        expected = value[0] if isinstance(value, tuple) else value
        if name not in existing:
            missing.append(name)
        elif existing[name] != expected and existing[name] not in (compatible or {}).get(name, set()):
            mismatched.append(name)
    return {"missing": missing, "mismatched": mismatched}


def ensure_fields(app_token: str, table_id: str,
                  spec: dict[str, int | tuple[int, dict]], *,
                  compatible: dict[str, set[int]] | None = None) -> dict[str, list[str]]:
    plan = plan_fields(list_fields(app_token, table_id), spec, compatible=compatible)
    for name in plan["missing"]:
        value = spec[name]
        field_type, prop = value if isinstance(value, tuple) else (value, None)
        create_field(app_token, table_id, name, field_type, prop)
    return {"created": plan["missing"], "mismatched": plan["mismatched"]}


def compare_fields(expected: dict[str, Any], actual: dict[str, Any], *,
                   text_fields: tuple[str, ...] = (),
                   attachment_fields: tuple[str, ...] = ()) -> list[str]:
    """只返回期望写入但未匹配的字段名。附件按标识和顺序比较，不返回内容。"""
    if set(text_fields) & set(attachment_fields):
        raise ValueError("同一列不能同时按文本和附件比较")

    def tokens(items):
        if not isinstance(items, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("file_token"), str)
            or not item["file_token"].strip() for item in items
        ):
            raise ValueError("附件应为含 file_token 的列表")
        return [item["file_token"] for item in items]

    differences = []
    for name, wanted in expected.items():
        if name not in actual:
            differences.append(name)
            continue
        value = actual[name]
        if name in attachment_fields:
            match = tokens(wanted) == tokens(value)
        elif name in text_fields:
            match = field_text(wanted) == field_text(value)
        else:
            match = wanted == value and isinstance(wanted, bool) == isinstance(value, bool)
        if not match:
            differences.append(name)
    return differences


def list_records(app_token: str, table_id: str, filter: dict | None = None,
                 field_names: list[str] | None = None, view_id: str = "", sort: list | None = None,
                 limit: int | None = None) -> list[dict[str, Any]]:
    body: dict[str, Any] = {"automatic_fields": False}
    if filter:
        body["filter"] = filter
    if field_names:
        body["field_names"] = field_names
    if view_id:
        body["view_id"] = view_id
    if sort:
        body["sort"] = sort
    return _paginate("POST", _table(app_token, table_id) + "/records/search", 500, limit=limit, json=body)


def get_record(app_token: str, table_id: str, record_id: str) -> dict[str, Any]:
    return request("GET", _table(app_token, table_id) + f"/records/{record_id}").get("record") or {}


def create_record(app_token: str, table_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    return request("POST", _table(app_token, table_id) + "/records", json={"fields": fields},
                   params={"client_token": str(uuid.uuid4())}).get("record") or {}


def update_record(app_token: str, table_id: str, record_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    return request("PUT", _table(app_token, table_id) + f"/records/{record_id}",
                   json={"fields": fields}).get("record") or {}


def delete_record(app_token: str, table_id: str, record_id: str) -> None:
    request("DELETE", _table(app_token, table_id) + f"/records/{record_id}")


def batch_create_records(app_token: str, table_id: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    created: list[dict[str, Any]] = []
    for chunk in _chunks(rows):
        data = request("POST", _table(app_token, table_id) + "/records/batch_create",
                       params={"client_token": str(uuid.uuid4())},
                       json={"records": [{"fields": fields} for fields in chunk]})
        created.extend(data.get("records") or [])
    return created


def batch_update_records(app_token: str, table_id: str, rows: list[dict[str, Any]]) -> None:
    for chunk in _chunks(rows):
        request("POST", _table(app_token, table_id) + "/records/batch_update", json={"records": chunk})


def batch_delete_records(app_token: str, table_id: str, record_ids: list[str]) -> None:
    for chunk in _chunks(record_ids):
        request("POST", _table(app_token, table_id) + "/records/batch_delete", json={"records": chunk})


def upsert_records(app_token: str, table_id: str, key_field: str,
                   rows: list[dict[str, Any]]) -> dict[str, int]:
    existing: dict[str, str] = {}
    for record in list_records(app_token, table_id, field_names=[key_field]):
        key = field_text(record.get("fields", {}).get(key_field))
        if key:
            existing[key] = record["record_id"]
    latest = {field_text(fields.get(key_field)): fields for fields in rows}
    latest.pop("", None)
    to_create, to_update = [], []
    for key, fields in latest.items():
        if key in existing:
            to_update.append({"record_id": existing[key], "fields": fields})
        else:
            to_create.append(fields)
    if to_update:
        batch_update_records(app_token, table_id, to_update)
    if to_create:
        batch_create_records(app_token, table_id, to_create)
    return {"created": len(to_create), "updated": len(to_update)}


def field_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("text", "name", "link", "value"):
            if key in value:
                return field_text(value[key])
        return ""
    if isinstance(value, list):
        parts = [field_text(item) for item in value]
        rich = all(isinstance(item, dict) and "text" in item and "type" in item for item in value)
        return ("" if rich else ",").join(part for part in parts if part)
    return str(value)


def to_date_ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def from_date_ms(value: Any) -> datetime | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return datetime.fromtimestamp(value / 1000)


def upload_media(app_token: str, filename: str, content: bytes, parent_type: str = "bitable_image") -> str:
    if len(content) > UPLOAD_MAX_BYTES:
        raise FeishuError(f"文件超过 {UPLOAD_MAX_BYTES // 1024 // 1024}MB，不能直接上传到飞书")
    data = request("POST", "/drive/v1/medias/upload_all",
                   data={"file_name": filename, "parent_type": parent_type,
                         "parent_node": app_token, "size": str(len(content))},
                   files={"file": (filename, content)})
    token = data.get("file_token")
    if not isinstance(token, str) or not token:
        raise FeishuError("飞书没有返回上传后的 file_token")
    return token


def download_attachment(attachment: dict[str, Any], max_bytes: int = 50 * 1024 * 1024) -> bytes:
    url = attachment.get("url")
    if not isinstance(url, str) or not url.startswith("https://open.feishu.cn/"):
        file_token = attachment.get("file_token")
        if not file_token:
            raise FeishuError("附件缺少下载地址和 file_token")
        url = f"{BASE_URL}/drive/v1/medias/{file_token}/download"
    for refreshed in (False, True):
        headers = {"Authorization": f"Bearer {get_tenant_token(force=refreshed)}"}
        try:
            with _session() as http, http.get(url, headers=headers, timeout=TIMEOUT, stream=True) as response:
                if response.status_code == 200:
                    content = bytearray()
                    for chunk in response.iter_content(64 * 1024):
                        content.extend(chunk)
                        if len(content) > max_bytes:
                            raise FeishuError(f"附件超过 {max_bytes // 1024 // 1024}MB")
                    return bytes(content)
                status = response.status_code
                response_text = response.text[:200]
        except requests.RequestException as exc:
            raise FeishuError("下载飞书附件时网络出错", temporary=True) from exc
        if status == 401 and not refreshed:
            continue
        raise FeishuError(f"下载飞书附件失败（HTTP {status}）：{response_text}",
                          temporary=status == 429 or status >= 500)
    raise FeishuError("下载飞书附件失败：凭证无效")


def send_message(receive_id: str, msg_type: str, content: dict[str, Any],
                 receive_id_type: str = "chat_id") -> str:
    data = request("POST", "/im/v1/messages", params={"receive_id_type": receive_id_type},
                   json={"receive_id": receive_id, "msg_type": msg_type,
                         "content": json_lib.dumps(content, ensure_ascii=False),
                         "uuid": str(uuid.uuid4())})
    return data.get("message_id", "")


def send_text(receive_id: str, text: str, receive_id_type: str = "chat_id") -> str:
    return send_message(receive_id, "text", {"text": text}, receive_id_type)


def send_image(receive_id: str, image_key: str, receive_id_type: str = "chat_id") -> str:
    return send_message(receive_id, "image", {"image_key": image_key}, receive_id_type)


def send_card(receive_id: str, card: dict[str, Any], receive_id_type: str = "chat_id") -> str:
    return send_message(receive_id, "interactive", card, receive_id_type)


def update_card(message_id: str, card: dict[str, Any]) -> None:
    request("PATCH", f"/im/v1/messages/{message_id}",
            json={"content": json_lib.dumps(card, ensure_ascii=False)})


def upload_image(filename: str, content: bytes) -> str:
    data = request("POST", "/im/v1/images", data={"image_type": "message"},
                   files={"image": (filename, content)})
    return data.get("image_key", "")


def upload_file(filename: str, content: bytes, file_type: str = "stream") -> str:
    data = request("POST", "/im/v1/files", data={"file_type": file_type, "file_name": filename},
                   files={"file": (filename, content)})
    return data.get("file_key", "")


def webhook_send(webhook_url: str, text: str = "", card: dict[str, Any] | None = None,
                 secret: str = "") -> None:
    body: dict[str, Any] = ({"msg_type": "interactive", "card": card} if card
                            else {"msg_type": "text", "content": {"text": text}})
    if secret:
        timestamp = str(int(time.time()))
        sign_key = f"{timestamp}\n{secret}".encode()
        body["timestamp"] = timestamp
        body["sign"] = base64.b64encode(hmac.new(sign_key, digestmod=hashlib.sha256).digest()).decode()
    try:
        with _session() as http:
            response = http.post(webhook_url, json=body, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise FeishuError("连接飞书机器人失败，请检查网络", temporary=True) from exc
    try:
        result = response.json()
    except ValueError as exc:
        raise FeishuError(f"飞书机器人返回内容无法识别（HTTP {response.status_code}）") from exc
    code = result.get("code", result.get("StatusCode", 0)) if isinstance(result, dict) else -1
    if code != 0:
        raise FeishuError(f"飞书机器人发送失败（code={code}：{result.get('msg', '')}）", code=code)


def add_member(token: str, open_id: str, perm: str = "full_access", doc_type: str = "bitable") -> None:
    request("POST", f"/drive/v1/permissions/{token}/members", params={"type": doc_type},
            json={"member_type": "openid", "member_id": open_id, "perm": perm})


def set_link_share(token: str, entity: str = "tenant_readable", doc_type: str = "bitable") -> None:
    # entity：tenant_readable / tenant_editable / anyone_readable / anyone_editable / closed
    # 默认只在企业内可读；anyone_* 会公开到互联网（拿到链接的人都能看或改），必须先问用户
    body: dict[str, Any] = {"link_share_entity": entity}
    if entity.startswith("anyone_"):
        body["external_access"] = True
    request("PATCH", f"/drive/v1/permissions/{token}/public", params={"type": doc_type}, json=body)


def transfer_owner(token: str, open_id: str, doc_type: str = "bitable", stay_put: bool = False,
                   old_owner_perm: str = "full_access") -> None:
    params = {"type": doc_type, "need_notification": "false", "remove_old_owner": "false",
              "stay_put": str(stay_put).lower(), "old_owner_perm": old_owner_perm}
    request("POST", f"/drive/v1/permissions/{token}/members/transfer_owner", params=params,
            json={"member_type": "openid", "member_id": open_id})


def get_doc_text(document_id: str) -> str:
    return request("GET", f"/docx/v1/documents/{document_id}/raw_content").get("content", "")


def list_drive_files(folder_token: str = "") -> list[dict[str, Any]]:
    params = {"folder_token": folder_token} if folder_token else {}
    items: list[dict[str, Any]] = []
    page_token = ""
    while True:
        query = {**params, "page_size": 200}
        if page_token:
            query["page_token"] = page_token
        data = request("GET", "/drive/v1/files", params=query)
        items.extend(data.get("files") or [])
        page_token = data.get("next_page_token") or ""
        if not data.get("has_more") or not page_token:
            return items
