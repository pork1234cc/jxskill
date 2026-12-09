"""飞书扫码创建机器人，并让机器人私聊扫码人完成绑定。依赖同目录 feishu_app.py、feishu_ws.py。

踩坑（2026-11-26 实测）：
- 默认模板已带收发消息、图片、长连接接收消息和卡片回调，不用发布版本。
- tenant_key 和私聊 chat_id 只能等本人回一条消息，从事件里取。
- bind_owner 的长连接会和运行中的程序抢事件，绑定前先停掉。

create_bot 同 feishu_app.create_app：阻塞到扫码结束，放后台线程，可用 cancel_event 取消，同一时刻只运行一个。

bind_owner 也会阻塞（最长 timeout 秒，默认 600），放后台线程；除成功外的三种结果都要处理：
- 返回 dict（open_id、chat_id、tenant_key）：本人已回复，绑定成功。
- 返回 None：stop_event 被 set()，调用方主动停止，不算失败。
- 抛 TimeoutError：timeout 内本人没回复，提示用户重新绑定。
- 抛 RegisterError：长连接被飞书拒绝（应用不可用等），提示用户重新扫码创建。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

import requests
from feishu_app import RegisterError, create_app

BASE_URL = "https://open.feishu.cn/open-apis"
TIMEOUT = 15
BIND_SECONDS = 600
PROMPT_TEXT = "请回复任意内容，完成绑定"
DONE_TEXT = "绑定成功"


def create_bot(on_qr_code: Callable[[str, int], None], *, extra_scopes: Iterable[str] = (),
               name: str = "", desc: str = "", avatar: str | list[str] | None = None,
               cancel_event: threading.Event | None = None, source: str = "",
               direct: bool = True) -> dict[str, str]:
    return create_app(on_qr_code, scopes=extra_scopes, full_template=True, name=name, desc=desc, avatar=avatar,
                      cancel_event=cancel_event, source=source, direct=direct)


def send_text(app_id: str, app_secret: str, receive_id_type: str, receive_id: str, text: str) -> bool:
    try:
        with requests.Session() as http:
            http.trust_env = False
            token = http.post(f"{BASE_URL}/auth/v3/tenant_access_token/internal", timeout=TIMEOUT,
                              json={"app_id": app_id, "app_secret": app_secret}).json()
            if not isinstance(token, dict) or token.get("code") != 0:
                return False
            sent = http.post(f"{BASE_URL}/im/v1/messages", params={"receive_id_type": receive_id_type},
                             headers={"Authorization": f"Bearer {token.get('tenant_access_token')}"},
                             json={"receive_id": receive_id, "msg_type": "text",
                                   "content": json.dumps({"text": text}, ensure_ascii=False)},
                             timeout=TIMEOUT).json()
            return isinstance(sent, dict) and sent.get("code") == 0
    except (requests.RequestException, ValueError):
        return False


def owner_reply(event: dict[str, Any], app_id: str, open_id: str) -> dict[str, str] | None:
    header = event.get("header") or {}
    body = event.get("event") or {}
    sender = body.get("sender") or {}
    message = body.get("message") or {}
    if (header.get("app_id") != app_id or header.get("event_type") != "im.message.receive_v1"
            or sender.get("sender_type") != "user" or (sender.get("sender_id") or {}).get("open_id") != open_id
            or message.get("chat_type") != "p2p" or not message.get("chat_id") or not header.get("tenant_key")):
        return None
    return {"open_id": open_id, "chat_id": message["chat_id"], "tenant_key": header["tenant_key"]}


def bind_owner(app_id: str, app_secret: str, open_id: str, *, prompt: str = PROMPT_TEXT, done_text: str = DONE_TEXT,
               timeout: float = BIND_SECONDS, stop_event: threading.Event | None = None,
               on_prompted: Callable[[bool], None] | None = None) -> dict[str, str] | None:
    from feishu_ws import FeishuListener

    found, result, failure = threading.Event(), {}, []
    prompted = threading.Event()

    def on_message(event: dict) -> None:
        reply = owner_reply(event, app_id, open_id)
        if reply and not found.is_set():
            result.update(reply)
            found.set()

    def prompt_owner() -> None:
        sent = send_text(app_id, app_secret, "open_id", open_id, prompt)
        if on_prompted:
            on_prompted(sent)

    def on_state(online: bool, error: str) -> None:
        # 连上后再私聊，回复才不会早于连接
        if online and not prompted.is_set():
            prompted.set()
            threading.Thread(target=prompt_owner, name="feishu-bind-prompt", daemon=True).start()
        elif error.startswith("飞书长连接被拒绝"):
            failure.append(error)
            found.set()

    listener = FeishuListener(app_id, app_secret, on_message, on_state=on_state)
    listener.start()
    deadline = time.monotonic() + timeout
    try:
        while not found.wait(0.5):
            if stop_event is not None and stop_event.is_set():
                return None
            if time.monotonic() > deadline:
                raise TimeoutError(f"{int(timeout // 60)} 分钟内未收到本人回复")
    finally:
        listener.stop()
    if failure:
        raise RegisterError(f"{failure[0]}，请重新扫码创建")
    if done_text:
        send_text(app_id, app_secret, "chat_id", result["chat_id"], done_text)
    return result
