"""飞书长连接：接收消息与卡片按钮事件，断线自动重连。依赖 lark-oapi、requests，Python 3.11+。

踩坑：
- 用到 SDK 内部方法 _connect、_ping_loop、_disconnect，升级 SDK 前先跑测试。
- 手动建的应用要在后台选长连接、订阅 im.message.receive_v1 和卡片回传交互并发布版本；feishu_bot 扫码建的已配好。
- 同一应用多个长连接时，事件只推给其中一个。
- SDK 自带重连会因 CancelledError 让线程退出，已关闭改为自己重连。
- SDK 日志可能带出含凭证的连接地址，已关闭。
- 回调要尽快返回，3 秒内不确认飞书会重推。
- SDK 用模块级变量保存事件循环，一个进程只运行一个 FeishuListener。
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import requests

MAX_RECONNECT_WAIT = 30
CONNECT_TIMEOUT = 30


def message_text(event: dict[str, Any]) -> str:
    message = (event.get("event") or {}).get("message") or {}
    if message.get("message_type") != "text":
        return ""
    try:
        return str(json.loads(message.get("content") or "{}").get("text") or "")
    except ValueError:
        return ""


def sender_open_id(event: dict[str, Any]) -> str:
    sender = (event.get("event") or {}).get("sender") or {}
    return ((sender.get("sender_id") or {}).get("open_id")) or ""


def chat_id(event: dict[str, Any]) -> str:
    return ((event.get("event") or {}).get("message") or {}).get("chat_id") or ""


def message_id(event: dict[str, Any]) -> str:
    return ((event.get("event") or {}).get("message") or {}).get("message_id") or ""


def _use_direct_connection() -> Callable[[], None]:
    import lark_oapi.core.http.transport as transport
    import lark_oapi.ws.client as ws_module
    from lark_oapi.core.log import logger

    endpoint_http = requests.Session()
    endpoint_http.trust_env = False
    api_http = requests.Session()
    api_http.trust_env = False
    ws_module.requests = SimpleNamespace(post=lambda *a, **kw: endpoint_http.post(*a, **{"timeout": 15, **kw}))
    transport.requests = SimpleNamespace(request=api_http.request)
    logger.disabled = True

    def close() -> None:
        endpoint_http.close()
        api_http.close()

    return close


def _raise_task_error(done: set[asyncio.Task]) -> None:
    for task in done:
        if not task.cancelled() and task.exception() is not None:
            raise task.exception()  # type: ignore[misc]


class FeishuListener:

    def __init__(self, app_id: str, app_secret: str,
                 on_message: Callable[[dict], None] | None = None,
                 on_card_action: Callable[[dict], str | None] | None = None,
                 on_state: Callable[[bool, str], None] | None = None,
                 direct: bool = True):
        self.app_id, self.app_secret = app_id.strip(), app_secret.strip()
        self.on_message, self.on_card_action, self.on_state = on_message, on_card_action, on_state
        self.direct = direct
        self.online = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=lambda: asyncio.run(self.run()), name="feishu-ws", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 20) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def _report(self, online: bool, error: str = "") -> None:
        if self.on_state:
            self.on_state(online, error)

    def _build_handler(self) -> Any:
        import lark_oapi as lark

        def handle_message(data: Any) -> None:
            if self.on_message:
                self.on_message(json.loads(lark.JSON.marshal(data)))

        def handle_card(data: Any) -> Any:
            from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse

            try:
                tip = self.on_card_action(json.loads(lark.JSON.marshal(data))) if self.on_card_action else None
            except Exception as exc:  # noqa: BLE001 -- 回调失败提示点击者，不让 SDK 吞掉
                return P2CardActionTriggerResponse({"toast": {"type": "error", "content": f"处理失败：{exc}"}})
            return P2CardActionTriggerResponse({"toast": {"type": "success", "content": tip}} if tip else {})

        builder = lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(handle_message)
        if self.on_card_action:
            builder = builder.register_p2_card_action_trigger(handle_card)
        return builder.build()

    async def run(self) -> None:
        import lark_oapi as lark
        import lark_oapi.ws.client as ws_module
        from lark_oapi.ws.exception import ClientException

        close_http = _use_direct_connection() if self.direct else (lambda: None)
        ws_module.loop = asyncio.get_running_loop()
        handler = self._build_handler()
        retries = 0
        try:
            while not self._stop.is_set():
                client = lark.ws.Client(self.app_id, self.app_secret, event_handler=handler,
                                        domain=lark.FEISHU_DOMAIN, auto_reconnect=False)
                baseline = asyncio.all_tasks()
                owned: set[asyncio.Task] = set()
                try:
                    async with asyncio.timeout(CONNECT_TIMEOUT):
                        await client._connect()
                    owned.update(asyncio.all_tasks() - baseline)
                    owned.add(asyncio.create_task(client._ping_loop()))
                    self.online.set()
                    self._report(True)
                    retries = 0
                    while not self._stop.is_set():
                        done, _ = await asyncio.wait(owned, timeout=0.5, return_when=asyncio.FIRST_COMPLETED)
                        if done:
                            _raise_task_error(done)
                            raise ConnectionError("飞书长连接已断开")
                except ClientException as exc:
                    self._report(False, f"飞书长连接被拒绝：{exc}")
                    return
                except Exception as exc:  # noqa: BLE001 -- 网络类错误一律重连
                    retries += 1
                    self._report(False, f"飞书长连接中断（{type(exc).__name__}），稍后重连")
                finally:
                    self.online.clear()
                    owned.update(asyncio.all_tasks() - baseline)
                    for task in owned:
                        task.cancel()
                    await asyncio.gather(*owned, return_exceptions=True)
                    await client._disconnect()
                wait = min(MAX_RECONNECT_WAIT, 2 ** min(retries, 5))
                for _ in range(int(wait * 2)):
                    if self._stop.is_set():
                        break
                    await asyncio.sleep(0.5)
        finally:
            close_http()
            self._report(False)
