"""窗口外壳样板：python app_sample.py [--theme system|light|dark]，加载同目录 preview.html。"""

from __future__ import annotations

import argparse
import contextlib
import tempfile
import threading
from pathlib import Path

import make_icon
from window import (
    CANVAS_COLORS,
    MIN_WINDOW_SIZE,
    TrayWindow,
    allow_clipboard_read,
    claim_instance,
    hide_caption,
    instance_name,
    resolve_theme,
    set_title_bar_dark,
    watch_show_requests,
    window_size,
)

HERE = Path(__file__).resolve().parent
TITLE = "界面样板"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--theme", choices=["system", "light", "dark"], default="system")
    theme = resolve_theme(parser.parse_args().theme)
    if not claim_instance(instance_name("desktop_ui_sample", HERE)):
        return 0

    import webview

    # 样板为了自带图标，运行时生成到临时目录；接入项目时换成用 make_icon.py 预先生成、放在项目资源目录的固定 app.ico
    icon = Path(tempfile.gettempdir()) / "desktop_ui_sample.ico"
    make_icon.draw().save(icon, sizes=make_icon.ICO_SIZES)
    try:
        screens = list(webview.screens or [])
    except Exception:  # noqa: BLE001
        screens = []
    width, height = window_size(screens)
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window(TITLE, str(HERE / "preview.html"), width=width, height=height,
                                   min_size=MIN_WINDOW_SIZE, background_color=CANVAS_COLORS[theme])

    def on_shown():
        # Handle 是 .NET IntPtr，hide_caption / set_title_bar_dark 要 int
        hwnd = window.native.Handle.ToInt64()
        with contextlib.suppress(Exception):
            hide_caption(hwnd)
        with contextlib.suppress(Exception):
            set_title_bar_dark(hwnd, theme == "dark")

    def on_loaded():
        with contextlib.suppress(Exception):
            window.events.loaded -= on_loaded
            allow_clipboard_read(window.native)

    window.events.shown += on_shown
    window.events.loaded += on_loaded
    tray = TrayWindow(window, TITLE, icon)
    tray.start()
    done = threading.Event()
    threading.Thread(target=watch_show_requests, args=(tray.show, done), name="show-requests", daemon=True).start()
    try:
        webview.start(icon=str(icon))
    finally:
        done.set()
        tray.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
