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
APP_NAME, APP_VERSION = "英华学堂刷课工具", "2.0.0"
DEFAULT_GLOBAL: dict[str, Any] = {"target": 0.92, "poll": 1.0, "report": 20.0, "concurrency": 8, "autostart": False}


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
                accounts.append({"pw_broken": bool(a.get("password_enc")) and not pwd,
                                 "name": str(a.get("name") or "").strip(),
                                 "base_url": (a.get("base_url") or "").rstrip("/"),
                                 "school_id": int(a.get("school_id") or 0),
                                 "username": str(a.get("username") or "").strip(),
                                 "password": pwd, "enabled": bool(a.get("enabled", True))})
            self.accounts = accounts

    def save(self) -> None:
        with self._lock:
            accounts = []
            for a in self.accounts:
                pwd = a.get("password") or ""
                item = {"name": a.get("name", ""), "base_url": a.get("base_url", ""),
                        "school_id": int(a.get("school_id") or 0), "username": a.get("username", ""),
                        "enabled": bool(a.get("enabled", True))}
                enc = encrypt_text(pwd)
                if enc:
                    item["password_enc"] = enc
                elif pwd:
                    item.update(password_enc="", password_b64=base64.b64encode(pwd.encode()).decode())
                else:
                    item["password_enc"] = ""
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

    def public_accounts(self) -> list[dict[str, Any]]:
        """密码回明文：界面要用它填输入框（圆点 + 眼睛切换）。"""
        with self._lock:
            return [{**{k: a.get(k, "") for k in ("name", "base_url", "username", "password")},
                     "school_id": int(a.get("school_id") or 0), "has_password": bool(a.get("password")),
                     "broken": bool(a.get("pw_broken")), "enabled": bool(a.get("enabled", True))}
                    for a in self.accounts]

    def set_enabled(self, username: str, enabled: bool) -> list[dict[str, Any]]:
        with self._lock:
            for a in self.accounts:
                if a.get("username") == username:
                    a["enabled"] = bool(enabled)
            self.save()
            return self.public_accounts()

    def set_accounts(self, accounts: list[dict[str, Any]]) -> None:
        """UI 保存账号：password 为空表示保留原密码。"""
        with self._lock:
            old = {a.get("username"): a for a in self.accounts}
            new = []
            for a in accounts:
                u = str(a.get("username") or "").strip()
                if not u:
                    continue
                prev = old.get(u) or {}
                new.append({"name": str(a.get("name") or "").strip(),
                            "base_url": str(a.get("base_url") or "").rstrip("/"),
                            "school_id": int(a.get("school_id") if a.get("school_id") is not None
                                             else prev.get("school_id") or 0),
                            "username": u, "password": a.get("password") or prev.get("password", ""),
                            "enabled": bool(a.get("enabled") if a.get("enabled") is not None
                                            else prev.get("enabled", True))})
            self.accounts = new
            self.save()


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
