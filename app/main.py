# -*- coding: utf-8 -*-
"""学习通和英华刷课工具 入口：本地 API + WebView2 窗口 + 托盘 + 单实例。关窗口=收进托盘。"""
from __future__ import annotations
import argparse, ctypes, os, sys, threading, time
from typing import Any

from . import server as server_mod
from .core.store import APP_NAME, APP_VERSION, LOG_DIR, PROFILE_DIR, ensure_dirs, single_instance
from .server import create_server, state

INSTANCE_KEY = f"Global\\YingHuaShuake_SingleInstance_{APP_VERSION.replace('.', '_')}"
PORT_FILE = os.path.join(os.environ.get("TEMP") or LOG_DIR, f"yinghuashuake-{APP_VERSION}.port")
GWL_STYLE, WS_THICKFRAME, WS_MINIMIZEBOX, WS_MAXIMIZEBOX = -16, 0x40000, 0x20000, 0x10000
SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9


def make_icon_image(size: int = 64):
    """运行时画图标，exe 里不必塞图片资源。"""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = size // 5
    d.rounded_rectangle([1, 1, size - 2, size - 2], radius=r, fill=(15, 23, 42, 255))
    d.rounded_rectangle([1, 1, size - 2, size - 2], radius=r, outline=(34, 197, 94, 140), width=max(1, size // 32))
    w, cx, cy = size * 0.20, size * 0.40, size * 0.50
    d.polygon([(cx - w / 2, cy - w), (cx - w / 2, cy + w), (cx + w, cy)], fill=(34, 197, 94, 255))
    d.rounded_rectangle([size * 0.22, size * 0.74, size * 0.78, size * 0.80], radius=size * 0.03, fill=(51, 65, 85, 255))
    d.rounded_rectangle([size * 0.22, size * 0.74, size * 0.60, size * 0.80], radius=size * 0.03, fill=(56, 189, 248, 255))
    return img


def write_ico(path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    make_icon_image(256).save(path, sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])


def _hwnd_of(window: Any) -> int | None:
    """从 pywebview 窗口对象里挖出 HWND；挖不到就按标题找。"""
    if os.name != "nt": return None
    native = getattr(window, "native", None)
    for obj in (native, getattr(native, "Form", None), getattr(native, "form", None), getattr(native, "Window", None)):
        handle = getattr(obj, "Handle", None)
        if handle is not None:
            try: return int(handle.ToInt64() if hasattr(handle, "ToInt64") else handle)
            except Exception: continue
    try:
        hwnd = ctypes.windll.user32.FindWindowW(None, getattr(window, "title", None) or f"{APP_NAME} · {APP_VERSION}")
        return int(hwnd) if hwnd else None
    except Exception: return None


def apply_window_style(window: Any) -> bool:
    """无边框窗口补回可缩放边框（不加 WS_CAPTION，系统标题栏不会复活）。"""
    hwnd = _hwnd_of(window)
    if not hwnd: return False
    try:
        u32 = ctypes.windll.user32
        u32.GetWindowLongW.restype = ctypes.c_long
        style = u32.GetWindowLongW(ctypes.c_void_p(hwnd), GWL_STYLE) | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
        u32.SetWindowLongW(ctypes.c_void_p(hwnd), GWL_STYLE, style)
        u32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, 0x0027)
        return True
    except Exception: return False


def focus_existing_window() -> bool:
    """第二实例启动时把已有桌面窗口拉到前面；绝不打开浏览器。"""
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        u32.FindWindowW.restype = ctypes.c_void_p
        hwnd = u32.FindWindowW(None, f"{APP_NAME} · {APP_VERSION}")
        if not hwnd:
            return False
        u32.ShowWindow(ctypes.c_void_p(hwnd), SW_RESTORE)
        u32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        return True
    except Exception:
        return False


def _is_maximized(hwnd: int) -> bool:
    try: return bool(ctypes.windll.user32.IsZoomed(ctypes.c_void_p(hwnd)))
    except Exception: return False


def window_action(window: Any, action: str) -> dict[str, Any]:
    hwnd = _hwnd_of(window)
    if not hwnd: return {"ok": False, "error": "拿不到窗口句柄"}
    u32 = ctypes.windll.user32
    if action == "minimize":
        u32.ShowWindow(ctypes.c_void_p(hwnd), SW_MINIMIZE)
        return {"ok": True}
    if action == "maximize":
        u32.ShowWindow(ctypes.c_void_p(hwnd), SW_RESTORE if _is_maximized(hwnd) else SW_MAXIMIZE)
        return {"ok": True, "maximized": _is_maximized(hwnd)}
    if action == "state": return {"ok": True, "maximized": _is_maximized(hwnd)}
    return {"ok": False, "error": f"未知动作 {action}"}


class Tray:
    def __init__(self, app: "App") -> None:
        self.app, self.icon = app, None

    def _menu(self):
        import pystray

        def safe(fn):
            def wrapper(icon, item):
                try: fn()
                except Exception: pass
            return wrapper

        M = pystray.MenuItem
        return pystray.Menu(
            M("显示窗口", safe(self.app.show_window), default=True), pystray.Menu.SEPARATOR,
            M("启动", safe(self.app.tray_start)), M("暂停/继续", safe(self.app.tray_toggle_pause)),
            M("停止", safe(self.app.tray_stop)), pystray.Menu.SEPARATOR,
            M("打开日志目录", safe(self.app.open_logs)), M("退出", safe(self.app.quit)))

    def start(self) -> bool:
        try:
            import pystray
            self.icon = pystray.Icon("yinghuashuake", make_icon_image(64), f"{APP_NAME} {APP_VERSION}", self._menu())
            threading.Thread(target=self.icon.run, name="tray", daemon=True).start()
            return True
        except Exception:
            self.icon = None
            return False

    def stop(self) -> None:
        if self.icon is not None:
            try: self.icon.stop()
            except Exception: pass
            self.icon = None


class App:
    def __init__(self, port: int) -> None:
        self.url, self.window, self.tray, self._quitting = f"http://127.0.0.1:{port}/", None, Tray(self), False

    def show_window(self) -> None:
        try: self.window.show(); self.window.restore()
        except Exception: pass

    def tray_start(self) -> None: state().engine.start(dry=False)
    def tray_toggle_pause(self) -> None:
        eng = state().engine
        if eng.mode == "paused": eng.resume()
        elif eng.mode == "running": eng.pause()
    def tray_stop(self) -> None: state().engine.stop(hard=False)
    def open_logs(self) -> None:
        try: os.startfile(LOG_DIR)  # noqa: S606
        except Exception: pass

    def quit(self) -> None:
        self._quitting = True
        try: state().engine.stop(hard=True)
        except Exception: pass
        self.tray.stop()
        if self.window is not None:
            try: self.window.destroy()
            except Exception: pass
        try: os.remove(PORT_FILE)
        except OSError: pass

    def window_action(self, action: str) -> dict[str, Any]:
        if action in ("close", "exit"):
            if action == "exit" or self.tray.icon is None or self._quitting:
                self.quit()
                return {"ok": True, "closed": True}
            self.window.hide()
            return {"ok": True, "hidden": True}
        return window_action(self.window, action)


def run(no_window: bool = False, port: int = 0) -> int:
    ensure_dirs()
    st = state()
    srv = create_server("127.0.0.1", port)
    actual = srv.server_address[1]
    try:
        with open(PORT_FILE, "w", encoding="utf-8") as f: f.write(str(actual))
    except OSError: pass
    if no_window:
        print(f"{APP_NAME} API: http://127.0.0.1:{actual}/")
        try:
            while True: time.sleep(1.0)
        except KeyboardInterrupt: pass
        finally:
            st.engine.stop(hard=True)
            srv.shutdown()
        return 0

    import webview
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = False
    app = App(actual)
    window = webview.create_window(f"{APP_NAME} · {APP_VERSION}", url=app.url, width=1360, height=880,
                                   min_size=(1080, 680), background_color="#0B1220", text_select=True,
                                   confirm_close=False, frameless=True, easy_drag=False)
    app.window = window
    server_mod.WINDOW_CTRL = app.window_action

    def on_closing() -> bool:
        if app._quitting or app.tray.icon is None:
            app._quitting = True
            st.engine.stop(hard=True)
            try: os.remove(PORT_FILE)
            except OSError: pass
            return True
        app.window.hide()
        return False

    try: window.events.closing += on_closing
    except Exception: pass

    def after_start() -> None:
        st.bus.info("界面已就绪")
        for _ in range(20):
            if _hwnd_of(window):
                apply_window_style(window)
                break
            time.sleep(0.25)
        app.tray.start()
        if st.cfg.global_cfg.get("autostart") and st.cfg.accounts:
            time.sleep(0.4)
            st.engine.start(dry=False)

    try:
        webview.start(after_start, gui="edgechromium", private_mode=False, storage_path=PROFILE_DIR, debug=False)
    finally:
        if not app._quitting:
            try: st.engine.stop(hard=True)
            except Exception: pass
        app.tray.stop()
        try: srv.shutdown()
        except Exception: pass
        try: os.remove(PORT_FILE)
        except OSError: pass
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=APP_NAME, description="网课学时加速 · 可视化桌面版")
    ap.add_argument("--no-window", action="store_true", help="只起本地 API，用浏览器调试")
    ap.add_argument("--port", type=int, default=0, help="固定端口（调试用）")
    ap.add_argument("--no-single", action="store_true", help="跳过单实例检查")
    ap.add_argument("--config", default="", help="指定 config.json 路径（调试/多环境用）")
    args = ap.parse_args(argv)
    if args.config:
        from .core import store as store_mod
        store_mod.CONFIG_PATH = os.path.abspath(args.config)
    if not args.no_single and not single_instance(INSTANCE_KEY):
        focus_existing_window()
        return 0
    return run(no_window=args.no_window, port=args.port)


if __name__ == "__main__":
    sys.exit(main())
