"""比特浏览器 Local API。依赖 requests。

踩坑：
- 列表、详情接口经比特云端，响应 1～30 秒；msg 含“timeout of 30000ms exceeded”是一时忙，可重试。
- 打开窗口超时给 60 秒，且不幂等不能自动重试；超时也可能已打开，调用方在 finally 里关闭。
- open_window 返回接口的整个 data，CDP 地址在 data["ws"]：Playwright 用 p.chromium.connect_over_cdp(data["ws"])。
- 关闭是异步的，关后马上重开报“正在关闭”，close_window 默认等进程退出；等 wait_timeout（默认 5 秒）仍在运行会抛
  BitBrowserError。在 finally 里关闭时这个异常会盖掉 try 里的原异常，要用 try/except 包住只记日志，
  或传 wait=False。
- 业务失败（success=false）的接口原因存在 BitBrowserError.api_msg，plain_failure 会整理后给使用者看。
- 不可恢复、调用前要先问用户的：delete_window、delete_windows、delete_group、update_windows_proxy(…, "noproxy")
  清空代理、update_window（未传字段被重置）。
- 多窗口并发打开会 429 或超时，调用之间错开 1～1.5 秒。
- 本地 API 不能走系统代理（Clash 等），trust_env 已关闭。
- 窗口列表慢，只在设置页勾选时调用，运行中按窗口 ID 操作。
- 无头打开的窗口用完必须 close_window。
- update_window 会重置未传的字段，只改个别字段用 update_windows_partial。
"""

from __future__ import annotations

import re
import time
from typing import Any

import requests

DEFAULT_URL = "http://127.0.0.1:54345"
DEFAULT_TIMEOUT = 30
OPEN_TIMEOUT = 60
PAGE_SIZE = 100
MAX_PAGES = 1000

_base_url = DEFAULT_URL


PLAIN_MSG_MAX = 80


class BitBrowserError(RuntimeError):

    def __init__(self, message: str, api_msg: str = ""):
        super().__init__(message)
        # 接口返回 success=false 时的原因原文；网络、HTTP、格式错误时为空
        self.api_msg = api_msg


def plain_failure(exc: BitBrowserError, fallback: str = "连接不上，请确认比特浏览器已登录、地址填写正确") -> str:
    cause = exc.__cause__
    # ConnectTimeout 也是 ConnectionError，先判断
    if isinstance(cause, requests.Timeout):
        return "比特浏览器没有响应，请稍后再试"
    if isinstance(cause, requests.ConnectionError):
        return "连接不上，请确认比特浏览器已打开、地址填写正确"
    if isinstance(cause, requests.HTTPError) and getattr(cause.response, "status_code", None) == 429:
        return "比特浏览器正忙，请稍后再试"
    api_msg = " ".join(getattr(exc, "api_msg", "").split())
    if api_msg:
        # 业务失败（窗口不存在、未登录等）：接口原因比“连接不上”更有用
        if "timeout" in api_msg.lower():
            return "比特浏览器正忙，请稍后再试"
        if len(api_msg) > PLAIN_MSG_MAX:
            api_msg = api_msg[:PLAIN_MSG_MAX] + "…"
        return f"比特浏览器提示：{api_msg}"
    return fallback


def set_base_url(url: str) -> None:
    global _base_url
    _base_url = (url or DEFAULT_URL).strip().rstrip("/")


def get_base_url() -> str:
    return _base_url


def _post(path: str, body: dict[str, Any] | None = None, timeout: float = DEFAULT_TIMEOUT) -> Any:
    try:
        with requests.Session() as http:
            http.trust_env = False
            response = http.post(_base_url + path, json=body or {}, timeout=timeout)
            response.raise_for_status()
            result = response.json()
    # ConnectTimeout 也是 ConnectionError，先判断
    except requests.Timeout as exc:
        raise BitBrowserError(f"比特浏览器响应超时（{timeout:g} 秒）：{path}，客户端可能正忙，稍后重试") from exc
    except requests.ConnectionError as exc:
        raise BitBrowserError(f"连接比特浏览器失败：{path}，请确认客户端已启动并检查 API 地址") from exc
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "未知"
        if status == 429:
            raise BitBrowserError(f"比特浏览器请求过于频繁（429）：{path}，稍后重试") from exc
        raise BitBrowserError(f"比特浏览器返回 HTTP {status}：{path}") from exc
    except ValueError as exc:
        raise BitBrowserError(f"比特浏览器返回内容不是 JSON：{path}，请检查 API 地址") from exc
    except requests.RequestException as exc:
        raise BitBrowserError(f"比特浏览器请求失败：{path}（{type(exc).__name__}）") from exc

    if not isinstance(result, dict):
        raise BitBrowserError(f"比特浏览器返回格式异常：{path}")
    if result.get("success") is not True:
        msg = str(result.get("msg") or result.get("message") or "")
        raise BitBrowserError(f"比特浏览器返回失败：{path}：{msg or '未提供原因'}", api_msg=msg)
    return result.get("data")


def _list_all(path: str, filters: dict[str, Any]) -> list[dict[str, Any]]:
    items_all: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in range(MAX_PAGES):
        data = _post(path, {"page": page, "pageSize": PAGE_SIZE, **filters}) or {}
        items = data.get("list") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BitBrowserError(f"比特浏览器列表格式异常：{path}")
        for item in items:
            item_id = item.get("id") if isinstance(item, dict) else None
            if not item_id or item_id in seen:
                raise BitBrowserError(f"比特浏览器列表 ID 缺失或分页重复：{path}，请重试")
            seen.add(item_id)
            items_all.append(item)
        if len(items) < PAGE_SIZE:
            return items_all
    raise BitBrowserError(f"比特浏览器列表超过分页上限：{path}")


def ping(timeout: float = 10) -> None:
    _post("/group/list", {"page": 0, "pageSize": 1}, timeout=timeout)


def list_windows(group_id: str = "", name: str = "", seq: int | None = None,
                 remark: str = "") -> list[dict[str, Any]]:
    filters: dict[str, Any] = {}
    if group_id:
        filters["groupId"] = group_id
    if name:
        filters["name"] = name
    if seq is not None:
        filters["seq"] = seq
    if remark:
        filters["remark"] = remark
    return _list_all("/browser/list", filters)


def filter_windows(windows: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """在已有列表中筛选，数字优先精确匹配序号，无此序号时退回名称包含匹配。"""
    if not isinstance(query, str):
        raise TypeError("筛选条件须为字符串")
    if not query.strip():
        return list(windows)
    words = {v.casefold() for v in re.split(r"[,，\s]+", query) if v}
    if not words:
        raise ValueError("请提供窗口序号或名称")

    def number(value: Any) -> str:
        text = str(value)
        return (text.lstrip("0") or "0") if re.fullmatch(r"[0-9]+", text) else ""

    available = {number(item.get("seq")) for item in windows} - {""}
    selected = {number(word) for word in words} & available
    names = [word for word in words if number(word) not in selected]
    result = []
    for item in windows:
        name = str(item.get("name") or "").casefold()
        if number(item.get("seq")) in selected or any(word in name for word in names):
            result.append(item)
    return result


def get_window(window_id: str) -> dict[str, Any]:
    return _post("/browser/detail", {"id": window_id}) or {}


def get_window_status(window_id: str) -> Any:
    return _post("/browser/active", {"id": window_id})


def get_running(window_ids: list[str]) -> dict[str, int]:
    if not window_ids:
        return {}
    data = _post("/browser/pids", {"ids": list(window_ids)}, timeout=10) or {}
    if not isinstance(data, dict):
        raise BitBrowserError("比特浏览器进程状态返回格式异常")
    return {key: pid for key, pid in data.items() if pid}


def is_running(window_id: str) -> bool:
    return window_id in get_running([window_id])


def open_window(window_id: str, headless: bool = False, args: list[str] | None = None,
                queue: bool = True, ignore_default_urls: bool = True,
                timeout: float = OPEN_TIMEOUT) -> dict[str, Any]:
    final_args = list(args or [])
    if headless and "--headless" not in final_args:
        final_args.append("--headless")
    body: dict[str, Any] = {"id": window_id, "queue": queue, "ignoreDefaultUrls": ignore_default_urls}
    if final_args:
        body["args"] = final_args
    data = _post("/browser/open", body, timeout=timeout)
    ws = data.get("ws") if isinstance(data, dict) else None
    if not isinstance(ws, str) or not ws.startswith(("ws://", "wss://")):
        raise BitBrowserError("比特浏览器打开成功但没有返回有效的 CDP 地址（ws）")
    return data


def close_window(window_id: str, wait: bool = True, wait_timeout: float = 5) -> None:
    _post("/browser/close", {"id": window_id})
    if not wait:
        return
    deadline = time.monotonic() + wait_timeout
    while time.monotonic() < deadline:
        if not is_running(window_id):
            return
        time.sleep(0.5)
    raise BitBrowserError(f"窗口关闭后 {wait_timeout:g} 秒仍在运行，请检查比特浏览器")


# 待核实：读 cookie 用 browserId、写 cookie 用 id + cookie，两个接口的参数名不一致。
# 公开渠道没查到比特浏览器 Local API 对这两个接口参数的说明（2026-12-09），没用真实客户端验证过；
# 接入时先对一个测试窗口各调一次确认，写入不生效再按官方文档改参数名，改完同步回本 Skill。
def get_cookies(window_id: str) -> list[dict[str, Any]]:
    data = _post("/browser/cookies/get", {"browserId": window_id})
    return data if isinstance(data, list) else []


def set_cookies(window_id: str, cookies: list[dict[str, Any]] | str) -> None:
    _post("/browser/cookies/set", {"id": window_id, "cookie": cookies})


def arrange_windows(window_ids: list[str], width: int = 960, height: int = 720, col: int = 2,
                    space_x: int = 0, space_y: int = 0, start_x: int = 0, start_y: int = 0) -> None:
    if not window_ids:
        return
    _post("/windowbounds", {
        "type": "box", "startX": start_x, "startY": start_y, "width": width, "height": height,
        "col": col, "spaceX": space_x, "spaceY": space_y, "offsetX": 0, "offsetY": 0,
        "orderBy": "asc", "ids": list(window_ids),
    })


def arrange_windows_auto(seqs: list[int] | None = None) -> None:
    _post("/windowbounds/flexable", {"seqlist": list(seqs or [])})


def create_window(config: dict[str, Any]) -> dict[str, Any]:
    return _post("/browser/update", config) or {}


def update_window(window_id: str, config: dict[str, Any]) -> dict[str, Any]:
    return _post("/browser/update", {**config, "id": window_id}) or {}


def update_windows_partial(window_ids: list[str], fields: dict[str, Any]) -> None:
    _post("/browser/update/partial", {**fields, "ids": list(window_ids)})


def delete_window(window_id: str) -> None:
    _post("/browser/delete", {"id": window_id})


def delete_windows(window_ids: list[str]) -> None:
    _post("/browser/delete/ids", {"ids": list(window_ids)})


def move_windows_to_group(window_ids: list[str], group_id: str) -> None:
    _post("/browser/group/update", {"browserIds": list(window_ids), "groupId": group_id})


def update_windows_remark(window_ids: list[str], remark: str) -> None:
    _post("/browser/remark/update", {"browserIds": list(window_ids), "remark": remark})


def update_windows_proxy(window_ids: list[str], proxy_type: str, host: str = "",
                         port: int = 0, username: str = "", password: str = "",
                         proxy_method: int = 2, ip_check_service: str = "") -> None:
    # proxy_type 必传（noproxy / http / https / socks5 等）；传 noproxy 会清掉这些窗口的代理，不可恢复，先问用户
    if not window_ids:
        raise BitBrowserError("修改代理时窗口 ID 不能为空")
    _post("/browser/proxy/update", {
        "ids": list(window_ids), "proxyMethod": proxy_method, "proxyType": proxy_type,
        "host": host, "port": port, "proxyUserName": username, "proxyPassword": password,
        "ipCheckService": ip_check_service,
    })


def check_proxy(host: str, port: int, proxy_type: str = "socks5", username: str = "",
                password: str = "", ip_check_service: str = "ip123in") -> Any:
    return _post("/checkagent", {
        "host": host, "port": port, "proxyType": proxy_type, "proxyUserName": username,
        "proxyPassword": password, "ipCheckService": ip_check_service,
    })


def list_groups() -> list[dict[str, Any]]:
    return _list_all("/group/list", {})


def add_group(name: str, sort_num: int = 0) -> Any:
    return _post("/group/add", {"groupName": name, "sortNum": sort_num})


def edit_group(group_id: str, name: str, sort_num: int = 0) -> None:
    _post("/group/edit", {"id": group_id, "groupName": name, "sortNum": sort_num})


def delete_group(group_id: str) -> None:
    _post("/group/delete", {"id": group_id})
