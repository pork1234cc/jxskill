"""飞书扫码创建企业自建应用并开通指定权限。依赖同目录 feishu_registration.py、requests、segno，不依赖 lark-oapi。

调用方式：
- create_app / create_standard_app 会一直阻塞到用户扫码确认、取消或二维码过期（最长约 3600 秒），
  必须放后台线程，不能在界面线程或接口请求线程里直接调。
- 取消：传 cancel_event，界面上“取消”时 set()，轮询等待会立即结束并抛 RegisterError（code="abort"）。
- 运行期间会临时替换 feishu_registration 模块级的 requests（direct=True 时改为直连），结束后恢复；
  同一进程同一时刻只能运行一个，调用方要自己加锁或禁用按钮防止重复点击。
- 只支持飞书国内版：Lark 国际版账号扫码时注册流程会切到 larksuite 域名并返回 brand="lark"，
  但 feishu_api、feishu_bot、feishu_ws 的接口地址固定国内（open.feishu.cn），这样建出的应用用不了；
  brand 不是 "feishu" 时应提示用户改用飞书国内版账号。

踩坑（2026-11-26 实测）：
- 应用类型固定 PersonalAgent；不指定权限用默认机器人模板，scopes 用最小模板；权限扫码后立即生效，不用发布。
- 权限名飞书不校验，写错会被静默忽略，只能实测确认。
- 多维表格只需 bitable:app；改链接分享（permissions/public）还要 docs:permission.setting:write_only，
  转移所有者要 docs:permission.member:transfer（2026-12-04 实测）。
- name、desc、avatar 只是预填，用户可改；应用名即机器人名，建好后没有接口改名。
- 二维码有效期以 expire_in 为准（实测 3600 秒，文档写 10 分钟）。
- 默认没有 tenant:tenant:readonly，查不到 tenant_key。
- open_id 按应用区分，换应用后旧 open_id 不能用。
- 注册请求用全局 requests 会走系统代理，已替换为直连（见上“调用方式”，同一时刻只运行一个 create_app）。
- 页面图标样式（stroke-width、round 线帽）会把 qr_svg 画坏，容器内设回 stroke-width:1、butt、miter 并给定宽高。
- 扫码注册协议摘自 lark-oapi 1.9.0（feishu_registration.py），导入整个 SDK 约 100MB、耗时 20 秒（2026-12-04）。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from types import SimpleNamespace

import feishu_registration as registration
import requests
from feishu_registration import AppAccessDeniedError, AppExpiredError
from feishu_registration import RegisterAppError as SdkError

TIMEOUT = 15
BITABLE_SCOPES = ("bitable:app",)
# 云文档 + 多维表格，配合 full_template 的机器人收发消息，见 create_standard_app
# 2026-12-04 真实扫码实测：与默认机器人模板同时开通，下列每项对应的接口均调用成功
STANDARD_SCOPES = (
    "bitable:app",                          # 多维表格：建表、读写记录、附件、给多维表格加协作者
    "docs:permission.setting:write_only",   # 改链接分享
    "docs:permission.member:transfer",      # 转移所有者
    "docs:permission.member:create",        # 给文档、电子表格加协作者
    "docx:document",                        # 新版文档读写
    "sheets:spreadsheet",                   # 电子表格读写
    "drive:drive",                          # 云空间文件列表、上传下载、建文件夹
)


class RegisterError(RuntimeError):

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


def build_addons(scopes: Iterable[str] = (), events: Iterable[str] = (), callbacks: Iterable[str] = (),
                 full_template: bool = False) -> dict | None:
    addons: dict = {}
    if scopes:
        addons["scopes"] = {"tenant": list(scopes)}
    if events:
        addons["events"] = {"items": {"tenant": list(events)}}
    if callbacks:
        addons["callbacks"] = {"items": list(callbacks)}
    if not full_template:
        addons["preset"] = False
    return addons or None


def create_app(on_qr_code: Callable[[str, int], None], *, scopes: Iterable[str] = (),
               events: Iterable[str] = (), callbacks: Iterable[str] = (), full_template: bool = False,
               name: str = "", desc: str = "", avatar: str | list[str] | None = None, app_id: str = "",
               cancel_event: threading.Event | None = None, source: str = "",
               direct: bool = True) -> dict[str, str]:
    options: dict = {}
    preset = {key: value for key, value in (("name", name), ("desc", desc), ("avatar", avatar)) if value}
    if preset:
        options["app_preset"] = preset
    addons = build_addons(scopes, events, callbacks, full_template)
    if addons:
        options["addons"] = addons
    if app_id:
        options["app_id"] = app_id
    http = requests.Session()
    http.trust_env = False
    original = registration.requests
    if direct:
        registration.requests = SimpleNamespace(post=lambda *a, **kw: http.post(*a, **{"timeout": TIMEOUT, **kw}))
    try:
        result = registration.register_app(lambda info: on_qr_code(info["url"], int(info.get("expire_in") or 0)),
                                           source=source or None, cancel_event=cancel_event, **options)
    except AppAccessDeniedError as exc:
        raise RegisterError("已在飞书中取消创建", exc.code) from None
    except AppExpiredError as exc:
        raise RegisterError("二维码已过期，请重新扫码", exc.code) from None
    except SdkError as exc:
        if exc.code == "abort":
            raise RegisterError("已取消扫码创建", exc.code) from None
        raise RegisterError(f"飞书创建失败（{exc.code}），请重新扫码", exc.code) from None
    except (requests.RequestException, ValueError, KeyError) as exc:
        raise RegisterError(f"连接飞书失败（{type(exc).__name__}），请检查网络后重试") from None
    finally:
        registration.requests = original
        http.close()
    user = (result or {}).get("user_info") or {}
    app = {"app_id": (result or {}).get("client_id"), "app_secret": (result or {}).get("client_secret"),
           "open_id": user.get("open_id"), "brand": user.get("tenant_brand") or "feishu"}
    if not all(isinstance(app[key], str) and app[key] for key in ("app_id", "app_secret", "open_id")):
        raise RegisterError("飞书未返回完整的应用信息，请重新扫码")
    return app


def create_standard_app(on_qr_code: Callable[[str, int], None], *, extra_scopes: Iterable[str] = (),
                        **kwargs) -> dict[str, str]:
    """开通云文档、多维表格和机器人收发消息（默认机器人模板）的应用；其余参数同 create_app。"""
    scopes = list(dict.fromkeys((*STANDARD_SCOPES, *extra_scopes)))
    return create_app(on_qr_code, scopes=scopes, full_template=True, **kwargs)


def qr_svg(url: str) -> str:
    import segno

    return segno.make(url, error="m").svg_inline(border=2, light="#fff", omitsize=True)


def qr_png(url: str, path: str, scale: int = 8) -> None:
    import segno

    segno.make(url, error="m").save(path, kind="png", scale=scale, border=2)


def qr_png_data(url: str, size: int = 260) -> str:
    """返回边长不超过 size 像素的二维码 PNG base64 文本，供 tk.PhotoImage(data=...) 使用。"""
    import segno

    qr = segno.make(url, error="m")
    modules = qr.symbol_size(border=2)[0]
    uri = qr.png_data_uri(scale=max(2, size // modules), border=2)
    return uri.split(",", 1)[1]
