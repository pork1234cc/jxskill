"""桌面窗口外壳（pywebview，Windows 下 WinForms + WebView2）与托盘。复制进项目保持文件名 window.py。
接入样板：同目录 app_sample.py（from window import …）。依赖 pywebview、pythonnet；托盘用 pystray、Pillow。

踩坑（Win11 实测）：
- 隐藏标题栏图标要同时用 WTNCA_NODRAWICON、WS_EX_DLGMODALFRAME 并清小图标；不能用空标题，任务栏会没名字。
- hide_caption、set_title_bar_dark 在 window.events.shown 里调用，hwnd 传 int：window.native.Handle.ToInt64()，
  直接传 Handle（.NET IntPtr）会报错。
- allow_clipboard_read 在 window.events.loaded 里调用且只调一次；WebView2 只能在界面线程操作。
- pywebview 默认无痕模式，不放行剪贴板时每次粘贴都弹询问。
- 单实例用命名互斥量，不按进程名查重（界面和后台服务常是同一个 EXE）。
- 窗口底色要与页面 --canvas 一致，否则打开时闪白。
- pywebview 默认拦截图片拖出窗口和下载，要设 webview.settings["ALLOW_DOWNLOADS"] = True。
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import threading
from pathlib import Path

CANVAS_COLORS = {"light": "#eceef1", "dark": "#0f1012"}
WINDOW_SIZE = (1440, 900)
MIN_WINDOW_SIZE = (1100, 680)

WTA_NONCLIENT = 1
WTNCA_NODRAWCAPTION = 0x1
WTNCA_NODRAWICON = 0x2
GWL_EXSTYLE = -20
WS_EX_DLGMODALFRAME = 0x1
WM_SETICON = 0x80
ICON_SMALL = 0
SWP_REFRAME = 0x1 | 0x2 | 0x4 | 0x20
# Win10 20H1 起为 20，更早为 19
DWMWA_USE_IMMERSIVE_DARK_MODE = (20, 19)
ERROR_ALREADY_EXISTS = 183
ASFW_ANY = 0xFFFFFFFF

_instance: dict = {}


def system_dark() -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except (OSError, ImportError):
        return False


def resolve_theme(theme: str) -> str:
    if theme == "system":
        return "dark" if system_dark() else "light"
    return theme


def window_size(screens, default=WINDOW_SIZE, minimum=MIN_WINDOW_SIZE):
    width, height = default
    if screens:
        width = min(width, screens[0].width - 40)
        height = min(height, screens[0].height - 60)
    return max(width, minimum[0]), max(height, minimum[1])


def hide_caption(hwnd: int, show_title: bool = False) -> None:
    """隐藏标题栏图标；show_title=False 时标题文字也不画（默认），True 时左上角保留程序名"""
    from ctypes import wintypes

    class Options(ctypes.Structure):
        _fields_ = [("flags", wintypes.DWORD), ("mask", wintypes.DWORD)]

    hidden = WTNCA_NODRAWICON | (0 if show_title else WTNCA_NODRAWCAPTION)
    options = Options(hidden, WTNCA_NODRAWCAPTION | WTNCA_NODRAWICON)
    handle, user32 = wintypes.HWND(hwnd), ctypes.windll.user32
    ctypes.windll.uxtheme.SetWindowThemeAttribute(handle, WTA_NONCLIENT, ctypes.byref(options), ctypes.sizeof(options))
    user32.SetWindowLongW(handle, GWL_EXSTYLE, user32.GetWindowLongW(handle, GWL_EXSTYLE) | WS_EX_DLGMODALFRAME)
    user32.SendMessageW(handle, WM_SETICON, ICON_SMALL, 0)
    user32.SetWindowPos(handle, None, 0, 0, 0, 0, SWP_REFRAME)


def set_title_bar_dark(hwnd: int, dark: bool) -> None:
    from ctypes import wintypes

    value, handle = ctypes.c_int(1 if dark else 0), wintypes.HWND(hwnd)
    for attribute in DWMWA_USE_IMMERSIVE_DARK_MODE:
        if ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, attribute, ctypes.byref(value),
                                                      ctypes.sizeof(value)) == 0:
            break
    ctypes.windll.user32.SetWindowPos(handle, None, 0, 0, 0, 0, SWP_REFRAME)


def allow_clipboard_read(form) -> None:
    from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState
    from System import Action

    def on_request(_sender, args):
        if args.PermissionKind == CoreWebView2PermissionKind.ClipboardRead:
            args.State = CoreWebView2PermissionState.Allow

    def subscribe():
        form.webview.CoreWebView2.PermissionRequested += on_request

    form.Invoke(Action(subscribe))


def _kernel32():
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel


def instance_name(app: str, root: Path) -> str:
    digest = hashlib.sha1(str(Path(root).resolve()).lower().encode("utf-8")).hexdigest()[:16]
    return f"Local\\{app}_ui_{digest}"


def claim_instance(name: str) -> bool:
    if os.name != "nt" or _instance:
        return True
    kernel = _kernel32()
    # 先建事件再抢锁，避免锁已建、事件未建的空档
    event = kernel.CreateEventW(None, False, False, name + "_show")
    if not event:
        raise OSError(ctypes.get_last_error(), "创建界面唤醒事件失败")
    ctypes.set_last_error(0)
    mutex = kernel.CreateMutexW(None, False, name + "_lock")
    if not mutex:
        kernel.CloseHandle(event)
        raise OSError(ctypes.get_last_error(), "创建界面实例锁失败")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        # 否则 Windows 只闪任务栏按钮
        ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)
        kernel.SetEvent(event)
        kernel.CloseHandle(mutex)
        kernel.CloseHandle(event)
        return False
    _instance.update(mutex=mutex, event=event)
    return True


def watch_show_requests(show, done: threading.Event) -> None:
    event = _instance.get("event")
    if not event:
        return
    kernel = _kernel32()
    while not done.is_set():
        if kernel.WaitForSingleObject(event, 500) == 0:
            show()


def show_message(text: str, title: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x30)
    except (AttributeError, OSError):
        print(text, flush=True)


def tray_image(ico_path: Path):
    from PIL import Image

    with Image.open(ico_path) as icon:
        icon.size = (64, 64)
        return icon.convert("RGBA")


class TrayWindow:
    """on_quit 返回字符串时不退出，显示窗口并提示该原因。"""

    def __init__(self, window, title: str, ico_path: Path, on_quit=None,
                 open_label: str = "打开界面", quit_label: str = "退出"):
        self.window, self.title, self.ico_path, self.on_quit = window, title, ico_path, on_quit
        self.open_label, self.quit_label = open_label, quit_label
        self.minimized = False
        self.exiting = threading.Event()
        self.quitting = threading.Lock()
        self.icon = None
        window.events.closing += self.on_closing
        window.events.minimized += lambda: setattr(self, "minimized", True)
        window.events.restored += lambda: setattr(self, "minimized", False)
        window.events.maximized += lambda: setattr(self, "minimized", False)

    def on_closing(self):
        if self.exiting.is_set():
            return True
        # 关闭事件在界面线程同步执行，在这里直接操作窗口会重入
        threading.Thread(target=self.window.hide, name="tray-hide", daemon=True).start()
        return False

    def show(self):
        self.window.show()
        if self.minimized:
            self.window.restore()

    def quit(self):
        if not self.quitting.acquire(blocking=False):
            return
        try:
            reason = self.on_quit() if self.on_quit else None
            if reason:
                self.show()
                show_message(reason, self.title)
                return
            self.exit()
        finally:
            self.quitting.release()

    def exit(self):
        self.exiting.set()
        self.window.destroy()

    def set_tooltip(self, text: str):
        if self.icon is not None:
            self.icon.title = text

    def start(self):
        import pystray

        def quit_in_background():
            threading.Thread(target=self.quit, name="tray-quit", daemon=True).start()

        menu = pystray.Menu(pystray.MenuItem(self.open_label, self.show, default=True),
                            pystray.MenuItem(self.quit_label, quit_in_background))
        self.icon = pystray.Icon(self.title, tray_image(self.ico_path), self.title, menu)
        self.icon.run_detached()

    def stop(self):
        if self.icon is not None:
            self.icon.stop()
