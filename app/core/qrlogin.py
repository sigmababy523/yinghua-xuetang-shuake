# -*- coding: utf-8 -*-
"""扫码登录会话管理（学习通）。

浏览器登录页的流程：
  GET  passport2/login              -> 拿 JSESSIONID/route + hidden uuid/enc
  GET  passport2/createqr?uuid=...  -> 二维码 PNG
  POST passport2/getauthstatus/v2   -> 轮询；status=true 时响应会种下登录 Cookie
确认后把 Cookie 串交给上层，由 store 用 DPAPI 加密写进 config.json。
"""
from __future__ import annotations
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .providers import ChaoxingProvider, ProviderError

QR_TTL = 180.0          # 二维码/会话有效期（秒）
TOKEN_TTL = 600.0       # 扫码成功后待保存会话的有效期（秒）
DONE_TTL = 120.0        # 成功结果保留时间，防止轮询丢响应


@dataclass
class _ActiveQr:
    sid: str
    provider: ChaoxingProvider
    uuid: str
    enc: str
    fid: str
    double_factor: str
    forbid: str
    created_at: float
    lock: threading.Lock = field(default_factory=threading.Lock)


class QrLoginManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active: dict[str, _ActiveQr] = {}
        self._tokens: dict[str, dict[str, Any]] = {}
        self._done: dict[str, tuple[float, dict[str, Any]]] = {}

    def _gc(self, ts: float | None = None) -> None:
        ts = ts or time.time()
        with self._lock:
            for k in [k for k, v in self._active.items() if ts - v.created_at > QR_TTL]:
                self._active.pop(k, None)
            for k in [k for k, v in self._tokens.items() if ts - v.get("created_at", 0) > TOKEN_TTL]:
                self._tokens.pop(k, None)
            for k in [k for k, v in self._done.items() if ts - v[0] > DONE_TTL]:
                self._done.pop(k, None)

    def start(self) -> dict[str, Any]:
        provider = ChaoxingProvider({"platform": "chaoxing"}, timeout=20.0)
        info = provider.begin_qr_login()
        sid = secrets.token_urlsafe(16)
        sess = _ActiveQr(sid=sid, provider=provider, uuid=info["uuid"], enc=info["enc"],
                         fid=info["fid"], double_factor=info["double_factor"],
                         forbid=info["forbid"], created_at=time.time())
        with self._lock:
            self._gc()
            self._active[sid] = sess
        return {"ok": True, "sid": sid, "image": info["image"], "expires_in": int(QR_TTL)}

    @staticmethod
    def _classify(res: dict[str, Any]) -> str:
        if res.get("status"):
            return "confirmed"
        t = str(res.get("type") or "")
        if t == "4":
            return "scanned"
        if t == "6":
            return "cancelled"
        if t == "2":
            return "expired"
        if t == "7":
            return "error"
        return "waiting"

    def poll(self, sid: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._gc(now)
            done = self._done.get(sid)
            if done and now - done[0] <= DONE_TTL:
                return dict(done[1])
            sess = self._active.get(sid)
            if sess is None:
                return {"ok": True, "state": "expired", "message": "二维码已失效，请刷新"}
            if now - sess.created_at > QR_TTL:
                self._active.pop(sid, None)
                return {"ok": True, "state": "expired", "message": "二维码已过期，请刷新"}

        with sess.lock:
            try:
                res = sess.provider.poll_qr_login(sess.uuid, sess.enc, sess.fid,
                                                  sess.double_factor, sess.forbid)
            except ProviderError as e:
                return {"ok": False, "state": "error", "message": str(e)}
            state = self._classify(res)

            if state == "confirmed":
                try:
                    info = sess.provider.finish_qr_login(res)
                except ProviderError as e:
                    return {"ok": False, "state": "error", "message": str(e)}
                token = secrets.token_urlsafe(18)
                payload = {"ok": True, "state": "success", "qr_token": token,
                           "username": info["username"], "display_name": info["display_name"],
                           "uid": info["uid"]}
                with self._lock:
                    self._active.pop(sid, None)
                    self._tokens[token] = {**info, "created_at": time.time()}
                    self._done[sid] = (time.time(), payload)
                return dict(payload)

            if state == "scanned":
                nickname = res.get("nickname") or ""
                return {"ok": True, "state": "scanned",
                        "message": f"已扫码{'（' + nickname + '）' if nickname else ''}，请在手机上点确认登录",
                        "nickname": nickname, "uid": res.get("uid", "")}

            if state in ("expired", "cancelled"):
                with self._lock:
                    self._active.pop(sid, None)
                return {"ok": True, "state": "expired" if state == "expired" else "cancelled",
                        "message": "二维码已失效，请刷新" if state == "expired" else "已在手机上取消，请重新扫码"}

            if state == "error":
                return {"ok": True, "state": "error", "message": res.get("message") or "手机端拒绝登录"}

            return {"ok": True, "state": "waiting", "message": "请用学习通 App 扫描二维码"}

    def peek(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with self._lock:
            self._gc()
            info = self._tokens.get(token)
            return dict(info) if info else None

    def consume(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with self._lock:
            self._gc()
            return self._tokens.pop(token, None)


QR_SESSIONS = QrLoginManager()