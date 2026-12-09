"""desktop_ui/window.py 与 make_icon.py 的单元测试：Win32 调用用假对象记录，单实例用真实命名对象在子进程验证。"""

import ctypes
import os
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

DESKTOP_UI = Path(__file__).resolve().parents[1] / "assets"
sys.path.insert(0, str(DESKTOP_UI))

import make_icon  # noqa: E402
import window  # noqa: E402


def screens(width, height):
    return [types.SimpleNamespace(width=width, height=height)]


@pytest.mark.parametrize(("given", "size"), [
    ([], (1440, 900)), (screens(1920, 1080), (1440, 900)), (screens(1366, 768), (1326, 708)),
    (screens(1024, 600), (1100, 680)),
])
def test_window_size_shrinks_to_screen_but_not_below_minimum(given, size):
    assert window.window_size(given) == size


@pytest.mark.parametrize(("theme", "dark", "result"), [
    ("system", True, "dark"), ("system", False, "light"), ("light", True, "light"), ("dark", False, "dark"),
])
def test_resolve_theme_follows_windows_only_for_system(monkeypatch, theme, dark, result):
    monkeypatch.setattr(window, "system_dark", lambda: dark)
    assert window.resolve_theme(theme) == result


class FakeDll:
    """记录调用：属性名为函数名，返回值按 results 取，默认 0。"""

    def __init__(self, calls, results=None):
        self.calls, self.results = calls, results or {}

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, args))
            result = self.results.get(name, 0)
            return result.pop(0) if isinstance(result, list) else result
        return call


@pytest.fixture
def win32(monkeypatch):
    calls = []
    fake = types.SimpleNamespace(user32=FakeDll(calls, {"GetWindowLongW": 0x100}), uxtheme=FakeDll(calls),
                                 dwmapi=FakeDll(calls, {"DwmSetWindowAttribute": [1, 0]}))
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)
    return calls


def test_hide_caption_uses_all_three_steps_then_redraws(win32):
    window.hide_caption(1234)
    names = [name for name, _ in win32]
    assert names == ["SetWindowThemeAttribute", "GetWindowLongW", "SetWindowLongW", "SendMessageW", "SetWindowPos"]
    options = win32[0][1][2]._obj
    assert options.flags == options.mask == window.WTNCA_NODRAWCAPTION | window.WTNCA_NODRAWICON
    assert win32[2][1][1:] == (window.GWL_EXSTYLE, 0x100 | window.WS_EX_DLGMODALFRAME)
    # 只清小图标：任务栏和 Alt+Tab 用的大图标保留。
    assert win32[3][1][1:] == (window.WM_SETICON, window.ICON_SMALL, 0)
    assert win32[4][1][-1] == window.SWP_REFRAME


def test_title_bar_dark_falls_back_to_old_attribute(win32):
    window.set_title_bar_dark(1234, True)
    attributes = [args[1] for name, args in win32 if name == "DwmSetWindowAttribute"]
    assert attributes == [20, 19] and win32[-1][0] == "SetWindowPos"
    assert win32[0][1][2]._obj.value == 1


class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


def test_allow_clipboard_read_only_allows_clipboard_on_ui_thread(monkeypatch):
    kinds = types.SimpleNamespace(ClipboardRead="clipboard", Camera="camera")
    states = types.SimpleNamespace(Allow="allow")
    core = types.ModuleType("Microsoft.Web.WebView2.Core")
    core.CoreWebView2PermissionKind, core.CoreWebView2PermissionState = kinds, states
    for name in ("Microsoft", "Microsoft.Web", "Microsoft.Web.WebView2"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "Microsoft.Web.WebView2.Core", core)
    monkeypatch.setitem(sys.modules, "System", types.SimpleNamespace(Action=lambda fn: ("action", fn)))
    requested = FakeEvent()
    invoked = []
    form = types.SimpleNamespace(webview=types.SimpleNamespace(CoreWebView2=types.SimpleNamespace(
        PermissionRequested=requested)), Invoke=invoked.append)

    window.allow_clipboard_read(form)
    # 订阅包进 Action 交给界面线程执行，调用前不碰 WebView2。
    assert len(invoked) == 1 and invoked[0][0] == "action" and requested.handlers == []
    invoked[0][1]()
    handler, = requested.handlers
    clipboard = types.SimpleNamespace(PermissionKind="clipboard", State="default")
    camera = types.SimpleNamespace(PermissionKind="camera", State="default")
    handler(None, clipboard)
    handler(None, camera)
    assert clipboard.State == "allow" and camera.State == "default"


def test_instance_name_differs_by_directory(tmp_path):
    first, second = window.instance_name("app", tmp_path / "a"), window.instance_name("app", tmp_path / "b")
    assert first.startswith("Local\\app_ui_") and first != second
    assert window.instance_name("app", tmp_path / "a") == first


@pytest.mark.skipif(os.name != "nt", reason="命名互斥量只在 Windows 上")
def test_second_instance_wakes_first(tmp_path, monkeypatch):
    monkeypatch.setattr(window, "_instance", {})
    name = window.instance_name("desktop_ui_test", tmp_path)
    assert window.claim_instance(name) is True
    shown, done = [], threading.Event()

    def show():
        shown.append(True)
        done.set()

    watcher = threading.Thread(target=window.watch_show_requests, args=(show, done), daemon=True)
    watcher.start()
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import window; "
            "print(window.claim_instance(sys.argv[2]))")
    result = subprocess.run([sys.executable, "-c", code, str(DESKTOP_UI), name], capture_output=True,
                            encoding="utf-8", timeout=30)
    watcher.join(5)
    assert result.stdout.strip() == "False" and shown == [True]


def test_icon_and_logo_come_from_same_shapes(tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(sys, "argv", ["make_icon.py", str(tmp_path)])
    assert make_icon.main() == 0
    with Image.open(tmp_path / "app.ico") as icon:
        assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= icon.info["sizes"]
    logo = (tmp_path / "logo.svg").read_text(encoding="utf-8")
    assert logo.startswith('<svg class="logo" viewBox="0 0 1024 1024"') and "style" not in logo
    assert logo.count("<circle") == 3 and logo.count("<rect") == 2


class WindowEvent(list):
    def __iadd__(self, handler):
        self.append(handler)
        return self

    def fire(self):
        return [handler() for handler in self]


class FakeWindow:
    def __init__(self):
        self.events = types.SimpleNamespace(closing=WindowEvent(), minimized=WindowEvent(), restored=WindowEvent(),
                                            maximized=WindowEvent())
        self.calls = []
        self.hidden = threading.Event()

    def hide(self):
        self.calls.append("hide")
        self.hidden.set()

    def show(self):
        self.calls.append("show")

    def restore(self):
        self.calls.append("restore")

    def destroy(self):
        self.calls.append("destroy")


def test_tray_window_hides_on_close_until_exit(tmp_path):
    fake = FakeWindow()
    tray = window.TrayWindow(fake, "样板", tmp_path / "app.ico")
    assert fake.events.closing.fire() == [False]
    assert fake.hidden.wait(5) and "destroy" not in fake.calls
    fake.events.minimized.fire()
    tray.show()
    assert fake.calls[-2:] == ["show", "restore"]
    fake.events.restored.fire()
    tray.show()
    assert fake.calls[-1] == "show"
    tray.quit()
    assert fake.calls[-1] == "destroy" and fake.events.closing.fire() == [True]


def test_tray_window_quit_refused_shows_reason(tmp_path, monkeypatch):
    messages = []
    monkeypatch.setattr(window, "show_message", lambda text, title: messages.append((text, title)))
    fake = FakeWindow()
    tray = window.TrayWindow(fake, "样板", tmp_path / "app.ico", on_quit=lambda: "服务未能停止")
    tray.quit()
    assert "destroy" not in fake.calls and fake.calls[-1] == "show"
    assert messages == [("服务未能停止", "样板")] and not tray.exiting.is_set()


def test_tray_icon_menu_and_image(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["make_icon.py", str(tmp_path)])
    make_icon.main()
    assert window.tray_image(tmp_path / "app.ico").size == (64, 64)
    created = {}

    class Icon:
        def __init__(self, name, image, title, menu):
            created.update(name=name, title=title, menu=menu, size=image.size)
            self.title = title

        def run_detached(self):
            created["running"] = True

        def stop(self):
            created["stopped"] = True

    fake_pystray = types.SimpleNamespace(Icon=Icon, Menu=lambda *items: items,
                                         MenuItem=lambda text, action, default=False: (text, action, default))
    monkeypatch.setitem(sys.modules, "pystray", fake_pystray)
    fake = FakeWindow()
    tray = window.TrayWindow(fake, "样板", tmp_path / "app.ico")
    tray.start()
    assert created["running"] and created["size"] == (64, 64)
    assert [(text, default) for text, _, default in created["menu"]] == [("打开界面", True), ("退出", False)]
    tray.set_tooltip("正在停止…")
    assert tray.icon.title == "正在停止…"
    tray.stop()
    assert created["stopped"]


def test_app_sample_imports():
    import app_sample

    assert app_sample.TITLE and (DESKTOP_UI / "preview.html").exists()
