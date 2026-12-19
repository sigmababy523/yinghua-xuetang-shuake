# -*- coding: utf-8 -*-
"""路径解析 + 配置读写 + 密码加密（Windows DPAPI）+ 单实例互斥。"""
from __future__ import annotations
import base64, ctypes, ctypes.wintypes as wt, json, os, shutil, sys, threading
from typing import Any

IS_WIN = os.name == "nt"


def _app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


BASE_DIR = _app_dir()
UI_DIR = os.path.join(getattr(sys, "_MEIPASS", None) or _app_dir(), "ui")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
LOG_DIR, REPORT_DIR = os.path.join(BASE_DIR, "logs"), os.path.join(BASE_DIR, "reports")
LOG_PATH = os.path.join(LOG_DIR, "app.log")
PROFILE_DIR = os.path.join(BASE_DIR, ".profile")
APP_NAME, APP_VERSION = "学习通和英华刷课工具", "2.6.0"
DEFAULT_GLOBAL: dict[str, Any] = {"target": 0.92, "poll": 1.0, "report": 20.0, "concurrency": 8, "autostart": False,
                                 "cx_fallback": True, "cx_fallback_rate": 8.0}


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _dpapi(fn: str, data: bytes) -> bytes | None:
    if not IS_WIN:
        return None
    try:
        blobin, _keep = _blob(data)
        blobout = _BLOB()
        descr = APP_NAME if fn == "CryptProtectData" else None
        if not getattr(ctypes.windll.crypt32, fn)(ctypes.byref(blobin), descr, None, None, None, 0,
                                                  ctypes.byref(blobout)):
            return None
        try:
            return ctypes.string_at(blobout.pbData, blobout.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blobout.pbData)
    except Exception:
        return None


def encrypt_text(text: str) -> str:
    raw = _dpapi("CryptProtectData", text.encode("utf-8")) if text else None
    return base64.b64encode(raw).decode("ascii") if raw else ""


def decrypt_text(token: str) -> str:
    if not token:
        return ""
    try:
        raw = _dpapi("CryptUnprotectData", base64.b64decode(token))
    except Exception:
        return ""
    return raw.decode("utf-8", "replace") if raw else ""


class Config:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.global_cfg: dict[str, Any] = dict(DEFAULT_GLOBAL)
        self.accounts: list[dict[str, Any]] = []
        self.load()

    def load(self) -> None:
        with self._lock:
            data: dict[str, Any] = {}
            for path in (CONFIG_PATH, CONFIG_PATH + ".bak"):
                try:
                    with open(path, encoding="utf-8-sig") as f:
                        data = json.load(f) or {}
                    break
                except Exception:
                    continue
            g = {**DEFAULT_GLOBAL, **(data.get("global") or {})}
            self.global_cfg = {k: g[k] for k in DEFAULT_GLOBAL}
            accounts: list[dict[str, Any]] = []
            for a in data.get("accounts") or data.get("users") or []:
                if not isinstance(a, dict):
                    continue
                pwd = a.get("password") or decrypt_text(a.get("password_enc") or "")
                if not pwd and a.get("password_b64"):
                    try:
                        pwd = base64.b64decode(a["password_b64"]).decode("utf-8", "replace")
                    except Exception:
                        pwd = ""
                session = a.get("session") or decrypt_text(a.get("session_enc") or "")
                if not session and a.get("session_b64"):
                    try:
                        session = base64.b64decode(a["session_b64"]).decode("utf-8", "replace")
                    except Exception:
                        session = ""
                accounts.append({"pw_broken": bool(a.get("password_enc")) and not pwd,
                                 "session_broken": bool(a.get("session_enc")) and not session,
                                 "name": str(a.get("name") or "").strip(),
                                 "platform": str(a.get("platform") or "yinghua").strip().lower(),
                                 "base_url": (a.get("base_url") or "").rstrip("/"),
                                 "school_id": int(a.get("school_id") or 0),
                                 "username": str(a.get("username") or "").strip(),
                                 "uid": str(a.get("uid") or "").strip(),
                                 "password": pwd, "session": session,
                                 "enabled": bool(a.get("enabled", True))})
            self.accounts = accounts

    def save(self) -> None:
        with self._lock:
            accounts = []
            for a in self.accounts:
                pwd = a.get("password") or ""
                item = {"name": a.get("name", ""), "platform": a.get("platform", "yinghua"),
                        "base_url": a.get("base_url", ""),
                        "school_id": int(a.get("school_id") or 0), "username": a.get("username", ""),
                        "enabled": bool(a.get("enabled", True))}
                if a.get("uid"):
                    item["uid"] = str(a.get("uid"))
                enc = encrypt_text(pwd)
                if enc:
                    item["password_enc"] = enc
                elif pwd:
                    item.update(password_enc="", password_b64=base64.b64encode(pwd.encode()).decode())
                else:
                    item["password_enc"] = ""
                session = a.get("session") or ""
                if session:
                    senc = encrypt_text(session)
                    if senc:
                        item["session_enc"] = senc
                    else:
                        item.update(session_enc="", session_b64=base64.b64encode(session.encode()).decode())
                else:
                    item["session_enc"] = ""
                accounts.append(item)
            os.makedirs(BASE_DIR, exist_ok=True)
            if os.path.exists(CONFIG_PATH):
                try:
                    shutil.copy2(CONFIG_PATH, CONFIG_PATH + ".bak")
                except OSError:
                    pass
            tmp = CONFIG_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"global": self.global_cfg, "accounts": accounts}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_PATH)

    def _num(self, key: str, default, cast, lo, hi):
        try:
            return min(max(cast(self.global_cfg.get(key, default)), lo), hi)
        except (TypeError, ValueError):
            return default

    @property
    def target(self) -> float: return self._num("target", 0.92, float, 0.80, 0.999)
    @property
    def poll(self) -> float: return self._num("poll", 1.0, float, 0.5, 10.0)
    @property
    def report(self) -> float: return self._num("report", 20.0, float, 5.0, 120.0)
    @property
    def concurrency(self) -> int: return self._num("concurrency", 8, int, 1, 99)
    @property
    def cx_fallback(self) -> bool:
        value = self.global_cfg.get("cx_fallback", True)
        return value if isinstance(value, bool) else str(value).strip().lower() not in ("0", "false", "off", "no", "")
    @property
    def cx_fallback_rate(self) -> float: return self._num("cx_fallback_rate", 8.0, float, 1.0, 8.0)

    def public_accounts(self) -> list[dict[str, Any]]:
        """密码回明文：界面要用它填输入框（圆点 + 眼睛切换）。"""
        with self._lock:
            return [{**{k: a.get(k, "") for k in ("name", "base_url", "username", "password")},
                     "platform": a.get("platform", "yinghua"),
                     "school_id": int(a.get("school_id") or 0), "uid": a.get("uid", ""),
                     "has_password": bool(a.get("password")),
                     "has_session": bool(a.get("session")),
                     "session_broken": bool(a.get("session_broken")),
                     "broken": bool(a.get("pw_broken")), "enabled": bool(a.get("enabled", True))}
                    for a in self.accounts]

    def set_enabled(self, username: str, enabled: bool, platform: str = "") -> list[dict[str, Any]]:
        with self._lock:
            for a in self.accounts:
                if a.get("username") != username:
                    continue
                if platform and (a.get("platform") or "yinghua") != platform:
                    continue
                a["enabled"] = bool(enabled)
            self.save()
            return self.public_accounts()

    def _public_one(self, platform: str, username: str) -> dict[str, Any]:
        for pub in self.public_accounts():
            if (pub.get("platform") or "yinghua") == platform and pub.get("username") == username:
                return pub
        return {"platform": platform, "username": username}

    def add_account(self, raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            platform = str(raw.get("platform") or "yinghua").strip().lower()
            username = str(raw.get("username") or "").strip()
            uid = str(raw.get("uid") or "").strip()
            if not username:
                raise ValueError("请填写学号 / 手机号")
            for a in self.accounts:
                if (a.get("platform") or "yinghua") != platform:
                    continue
                if a.get("username") == username or (platform == "chaoxing" and uid and a.get("uid") == uid):
                    raise ValueError("这个账号已经在列表里了")
            self.accounts.append({
                "name": str(raw.get("name") or "").strip(),
                "platform": platform,
                "base_url": str(raw.get("base_url") or "").rstrip("/"),
                "school_id": int(raw.get("school_id") or 0),
                "username": username,
                "password": str(raw.get("password") or ""),
                "uid": uid if platform == "chaoxing" else "",
                "session": str(raw.get("session") or "") if platform == "chaoxing" else "",
                "enabled": bool(raw.get("enabled", True)),
                "pw_broken": False, "session_broken": False,
            })
            self.save()
            return self._public_one(platform, username)

    def update_account(self, original: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            op = str(original.get("platform") or "yinghua").strip().lower()
            ou = str(original.get("username") or "").strip()
            hit_i = -1
            for i, a in enumerate(self.accounts):
                if (a.get("platform") or "yinghua") == op and a.get("username") == ou:
                    hit_i = i
                    break
            if hit_i < 0:
                raise ValueError("要编辑的账号不存在")
            prev = self.accounts[hit_i]
            platform = str(raw.get("platform") or prev.get("platform") or "yinghua").strip().lower()
            username = str(raw.get("username") or prev.get("username") or "").strip()
            if not username:
                raise ValueError("请填写学号 / 手机号")
            for i, a in enumerate(self.accounts):
                if i == hit_i:
                    continue
                if (a.get("platform") or "yinghua") == platform and a.get("username") == username:
                    raise ValueError("这个账号已经在列表里了")
            pwd = str(raw.get("password") or "")
            if not pwd:
                pwd = str(prev.get("password") or "")
            session = str(prev.get("session") or "")
            if "session" in raw:
                session = str(raw.get("session") or "")
            if platform != "chaoxing":
                session = ""; uid = ""
            else:
                uid = str(raw.get("uid") if raw.get("uid") is not None else prev.get("uid") or "")
            self.accounts[hit_i] = {
                "name": str(raw.get("name") if raw.get("name") is not None else prev.get("name") or "").strip(),
                "platform": platform,
                "base_url": str(raw.get("base_url") if raw.get("base_url") is not None else prev.get("base_url") or "").rstrip("/"),
                "school_id": int(raw.get("school_id") if raw.get("school_id") is not None else prev.get("school_id") or 0),
                "username": username,
                "password": pwd,
                "uid": uid,
                "session": session,
                "enabled": bool(raw.get("enabled") if raw.get("enabled") is not None else prev.get("enabled", True)),
                "pw_broken": bool(prev.get("pw_broken")), "session_broken": bool(prev.get("session_broken")),
            }
            self.save()
            return self._public_one(platform, username)

    def delete_account(self, platform: str, username: str) -> list[dict[str, Any]]:
        with self._lock:
            platform = str(platform or "").strip().lower()
            self.accounts = [a for a in self.accounts
                             if not ((a.get("platform") or "yinghua") == platform and a.get("username") == username)]
            self.save()
            return self.public_accounts()

    def set_accounts(self, accounts: list[dict[str, Any]]) -> None:
        """UI 保存账号：password 为空表示保留原密码。"""
        with self._lock:
            old = {(a.get("platform") or "yinghua", a.get("username")): a for a in self.accounts}
            by_user = {a.get("username"): a for a in self.accounts}
            new = []
            for a in accounts:
                u = str(a.get("username") or "").strip()
                if not u:
                    continue
                platform = str(a.get("platform") or "yinghua").strip().lower()
                prev = old.get((platform, u)) or by_user.get(u) or {}
                session = str(a.get("session") or prev.get("session") or "")
                if platform != "chaoxing":
                    session = ""
                new.append({"name": str(a.get("name") or "").strip(),
                            "platform": platform,
                            "base_url": str(a.get("base_url") or "").rstrip("/"),
                            "school_id": int(a.get("school_id") if a.get("school_id") is not None
                                             else prev.get("school_id") or 0),
                            "username": u, "password": a.get("password") or prev.get("password", ""),
                            "uid": str(a.get("uid") or prev.get("uid") or ""),
                            "session": session,
                            "enabled": bool(a.get("enabled") if a.get("enabled") is not None
                                            else prev.get("enabled", True))})
            self.accounts = new
            self.save()

    def upsert_qr_account(self, info: dict[str, Any]) -> dict[str, Any]:
        """扫码成功：按 username/uid 找已有学习通账号，没有就新增；不动其它账号。"""
        with self._lock:
            username = str(info.get("username") or "").strip()
            uid = str(info.get("uid") or "").strip()
            session = str(info.get("session") or "")
            display = str(info.get("display_name") or info.get("nickname") or "").strip()
            if not username:
                raise ValueError("扫码结果缺少账号标识")
            hit = None
            for a in self.accounts:
                if (a.get("platform") or "yinghua") != "chaoxing":
                    continue
                if a.get("username") == username or (uid and a.get("uid") == uid):
                    hit = a
                    break
            if hit is not None:
                hit["session"] = session
                hit["session_broken"] = False
                hit["uid"] = uid
                hit["password"] = ""       # 扫码账号不再保留旧密码
                hit["pw_broken"] = False
                if not hit.get("name") and display:
                    hit["name"] = display
                hit["enabled"] = True
            else:
                self.accounts.append({
                    "name": display, "platform": "chaoxing", "base_url": "",
                    "school_id": 0, "username": username, "password": "",
                    "uid": uid, "session": session, "enabled": True,
                    "pw_broken": False, "session_broken": False,
                })
            self.save()
            for pub in self.public_accounts():
                if pub.get("platform") == "chaoxing" and pub.get("username") == username:
                    return pub
            return {"username": username, "platform": "chaoxing", "has_session": True}


_MUTEX_HANDLE = None


def single_instance(name: str = "Global\\YingHuaShuake_SingleInstance") -> bool:
    """已有一个实例在跑就返回 False。"""
    global _MUTEX_HANDLE
    if not IS_WIN:
        return True
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        handle = k32.CreateMutexW(None, False, name)
        if not handle:
            return True
        if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(ctypes.c_void_p(handle))
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def ensure_dirs() -> None:
    for d in (LOG_DIR, REPORT_DIR):
        os.makedirs(d, exist_ok=True)
