# -*- coding: utf-8 -*-
"""本地 HTTP 服务：给 WebView 提供 UI 与 JSON API。只监听 127.0.0.1，POST 只收 JSON。"""
from __future__ import annotations
import json, os, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .core.engine import Engine
from .core.events import EventBus
from .core.platform import AuthFailed, Platform, Transport
from .core.store import (APP_NAME, APP_VERSION, BASE_DIR, LOG_DIR, LOG_PATH, REPORT_DIR, UI_DIR,
                         Config, ensure_dirs)

MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8", ".svg": "image/svg+xml",
        ".png": "image/png", ".ico": "image/x-icon"}


class AppState:
    def __init__(self) -> None:
        ensure_dirs()
        self.cfg = Config()
        self.bus = EventBus(capacity=5000, log_path=LOG_PATH)
        self.engine = Engine(self.cfg, self.bus)
        self.started_at = time.time()
        self.bus.info(f"{APP_NAME} v{APP_VERSION} 就绪")


STATE: AppState | None = None
WINDOW_CTRL: "callable | None" = None   # main.py 启动窗口后注入


def state() -> AppState:
    global STATE
    if STATE is None: STATE = AppState()
    return STATE


def api_state(since: int) -> dict[str, Any]:
    st = state()
    return {"snapshot": st.engine.snapshot(), "logs": st.bus.since(since)}


def api_control(body: dict[str, Any]) -> dict[str, Any]:
    st, action = state(), str(body.get("action") or "")
    if action in ("start", "start-dry"):
        if isinstance(body.get("options"), dict): st.engine.set_options(body["options"])
        if isinstance(body.get("accounts"), list): st.cfg.set_accounts(body["accounts"])
        only = body.get("only")
        return st.engine.start(dry=action == "start-dry", only=only if isinstance(only, list) else None)
    if action in ("pause", "resume"): return getattr(st.engine, action)()
    if action in ("stop", "stop-hard"): return st.engine.stop(hard=action == "stop-hard")
    return {"ok": False, "error": f"未知动作 {action}"}


def api_toggle(body: dict[str, Any]) -> dict[str, Any]:
    username = str(body.get("username") or "")
    if not username: return {"ok": False, "error": "缺少账号"}
    return {"ok": True, "accounts": state().cfg.set_enabled(username, bool(body.get("enabled", True)))}


def api_config(body: dict[str, Any] | None = None) -> dict[str, Any]:
    st = state()
    if body:
        g = body.get("global")
        if isinstance(g, dict):
            for k in ("target", "poll", "report", "concurrency", "autostart"):
                if k in g: st.cfg.global_cfg[k] = g[k]
        if isinstance(body.get("accounts"), list): st.cfg.set_accounts(body["accounts"])
        else: st.cfg.save()
        st.engine.set_options(st.cfg.global_cfg)
    return {"app": {"name": APP_NAME, "version": APP_VERSION}, "global": st.cfg.global_cfg,
            "accounts": st.cfg.public_accounts(),
            "paths": {"base": BASE_DIR, "logs": LOG_DIR, "reports": REPORT_DIR}}


def api_test_login(body: dict[str, Any]) -> dict[str, Any]:
    st = state()
    raw = body.get("account")
    if isinstance(raw, dict) and raw.get("username"):
        target = {"base_url": str(raw.get("base_url") or "").rstrip("/"),
                  "username": str(raw.get("username") or ""), "school_id": int(raw.get("school_id") or 0),
                  "password": str(raw.get("password") or "")}
        if not target["password"]:
            target["password"] = next((a.get("password", "") for a in st.cfg.accounts
                                       if a["username"] == target["username"]), "")
    else:
        try: idx = int(body.get("index", -1))
        except (TypeError, ValueError): idx = -1
        if not 0 <= idx < len(st.cfg.accounts): return {"ok": False, "error": "账号不存在"}
        target = dict(st.cfg.accounts[idx])
    t0 = time.time()
    try:
        plat = Platform(target["base_url"], timeout=20)
        plat.login(target["username"], target["password"], target["school_id"])
        courses = plat.courses()
        return {"ok": True, "ms": int((time.time() - t0) * 1000), "courses": len(courses),
                "names": [str(c.get("name") or "") for c in courses][:6]}
    except AuthFailed as e: return {"ok": False, "error": f"登录被拒：{e}"}
    except Transport as e: return {"ok": False, "error": f"网络失败：{e}"}
    except Exception as e: return {"ok": False, "error": f"{type(e).__name__}: {e}"}  # noqa: BLE001


def api_export() -> dict[str, Any]:
    st, snap = state(), state().engine.snapshot()
    os.makedirs(REPORT_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(REPORT_DIR, f"report-{stamp}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"app": {"name": APP_NAME, "version": APP_VERSION},
                   "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "stats": snap["stats"], "engine": snap["engine"], "accounts": snap["accounts"]},
                  f, ensure_ascii=False, indent=2)
    csv_path = os.path.join(REPORT_DIR, f"report-{stamp}.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        f.write("账号,课程,节点ID,节点,时长秒,状态,服务端进度,已报学时\n")
        for a in snap["accounts"]:
            for c in a.get("courses", []):
                for n in c.get("nodes", []):
                    f.write(f'{a["username"]},{c["name"]},{n["id"]},"{n["name"]}",'
                            f'{n["dur"]},{n["state"]},{n["sp"]:.4f},{n["credited"]}\n')
    st.bus.success(f"报告已导出 {os.path.basename(path)}")
    return {"ok": True, "path": path, "csv": csv_path}


def api_window(body: dict[str, Any]) -> dict[str, Any]:
    if WINDOW_CTRL is None: return {"ok": False, "error": "当前没有窗口（--no-window 模式）"}
    try: return WINDOW_CTRL(str(body.get("action") or ""))
    except Exception as e: return {"ok": False, "error": str(e)}  # noqa: BLE001


def _ping() -> dict[str, Any]:
    return {"ok": True, "name": APP_NAME, "version": APP_VERSION}


def _shutdown(srv) -> dict[str, Any]:
    threading.Thread(target=srv.shutdown, daemon=True).start()
    return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    server_version = f"YingHuaShuake/{APP_VERSION}"
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))),
                     ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try: self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError): pass

    def _json(self, obj: Any, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _file(self, path: str) -> None:
        try:
            with open(path, "rb") as f: body = f.read()
        except OSError:
            return self._json({"ok": False, "error": "not found"}, 404)
        self._send(200, body, MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream"))

    def _body(self) -> dict[str, Any]:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype and ctype != "application/json": return {}
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(n, 4 * 1024 * 1024)) if n > 0 else b""
            data = json.loads(raw.decode("utf-8")) if raw else {}
            return data if isinstance(data, dict) else {}
        except Exception: return {}

    def log_message(self, *args: Any) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path in ("/", "/index.html"): return self._file(os.path.join(UI_DIR, "index.html"))
            if path.startswith("/assets/"): return self._file(os.path.join(UI_DIR, os.path.basename(path)))
            if path == "/api/state":
                qs = parse_qs(parsed.query)
                return self._json(api_state(int((qs.get("since") or ["0"])[0] or 0)))
            if path == "/api/config": return self._json(api_config())
            if path == "/api/ping": return self._json(_ping())
            self._json({"ok": False, "error": "not found"}, 404)
        except Exception as e: self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)  # noqa: BLE001

    do_HEAD = do_GET

    def do_POST(self) -> None:  # noqa: N802
        path, body = urlparse(self.path).path, self._body()
        handlers = {
            "/api/control": api_control, "/api/config": api_config, "/api/test-login": api_test_login,
            "/api/window": api_window, "/api/accounts/toggle": api_toggle,
            "/api/export": lambda _b: api_export(),
            "/api/node/retry": lambda b: state().engine.retry_node(int(b.get("id") or 0)),
            "/api/course/skip": lambda b: state().engine.skip_course(int(b.get("id") or 0)),
            "/api/shutdown": lambda _b: _shutdown(self.server),
        }
        fn = handlers.get(path)
        try: self._json(fn(body) if fn else {"ok": False, "error": "not found"}, 200 if fn else 404)
        except Exception as e: self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)  # noqa: BLE001


def create_server(host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="http", daemon=True).start()
    return srv


def serve_foreground(host: str = "127.0.0.1", port: int = 7331) -> None:
    state()
    srv = create_server(host, port)
    print(f"API on http://{host}:{srv.server_address[1]}/")
    try:
        while True: time.sleep(1.0)
    except KeyboardInterrupt: srv.shutdown()


if __name__ == "__main__":
    import sys
    serve_foreground(port=int(sys.argv[1]) if len(sys.argv) > 1 else 7331)
