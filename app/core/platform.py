# -*- coding: utf-8 -*-
"""协议层：登录 / 课程 / 章节 / 节点 / 学时提交。每线程独立 opener，共享 Cookie。"""
from __future__ import annotations
import json, random, threading, urllib.error, urllib.parse, urllib.request
from http.cookiejar import CookieJar
from typing import Any

UA_POOL = (
    "Mozilla/5.0 (Linux; Android 8.0.0; RNE-L03) AppleWebKit/537.36 Chrome/69.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 5.1; A37f) AppleWebKit/537.36 Chrome/43.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 7.0; ASUS_X008DC) AppleWebKit/537.36 Chrome/70.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 9; SM-G960F) AppleWebKit/537.36 Chrome/74.0 Mobile Safari/537.36",
)
LOCK_CODE = 9


class PlatformError(Exception): ...
class Locked(PlatformError): ...
class AuthFailed(PlatformError): ...
class Transport(PlatformError): ...


def rc(resp: dict[str, Any]) -> int:
    for key in ("_code", "code"):
        if key in resp:
            try:
                return int(resp[key])
            except (TypeError, ValueError):
                return 1
    return 0


def msg_of(resp: dict[str, Any]) -> str:
    return str(resp.get("msg") or resp.get("message") or "").strip() or "unknown"


def password_variants(pwd: str) -> list[str]:
    """全角 ！与半角 ! 互换——后台只认其中一种。"""
    out = [pwd]
    for a, b in (("！", "!"), ("!", "！")):
        if a in pwd and pwd.replace(a, b) not in out:
            out.append(pwd.replace(a, b))
    return out


class Platform:
    def __init__(self, base_url: str, timeout: float = 25.0, stop_event: threading.Event | None = None) -> None:
        self.base, self.timeout = base_url.rstrip("/"), timeout
        self._stop = stop_event or threading.Event()
        self.jar, self._local, self.ua, self.token = CookieJar(), threading.local(), random.choice(UA_POOL), ""
        self.host = urllib.parse.urlparse(self.base).netloc or self.base

    def _opener(self) -> urllib.request.OpenerDirector:
        op = getattr(self._local, "op", None)
        if op is None:
            op = self._local.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        return op

    def post(self, path: str, data: dict[str, Any], retries: int = 3) -> dict[str, Any]:
        body = urllib.parse.urlencode({k: str(v) for k, v in data.items()}).encode()
        last: Exception | None = None
        for i in range(retries):
            if self._stop.is_set():
                raise Transport("已停止")
            req = urllib.request.Request(self.base + path, data=body, method="POST")
            for k, v in {"User-Agent": self.ua, "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                         "Accept": "application/json, text/plain, */*", "Accept-Language": "zh-CN,zh;q=0.9",
                         "Origin": self.base, "Referer": self.base + "/"}.items():
                req.add_header(k, v)
            try:
                with self._opener().open(req, timeout=self.timeout) as resp:
                    text = resp.read().decode("utf-8", "replace").strip()
                if not text:
                    raise Transport("空响应")
                try:
                    return json.loads(text)
                except json.JSONDecodeError as e:
                    raise Transport(f"非 JSON 响应: {text[:120]}") from e
            except (urllib.error.URLError, TimeoutError, OSError, Transport) as e:
                last = e
                if self._stop.wait(1.2 * (i + 1)):
                    raise Transport("已停止")
        raise Transport(str(last) if last else "请求失败")

    def authed(self, path: str, data: dict[str, Any], retries: int = 3) -> dict[str, Any]:
        return self.post(path, {**data, "token": self.token}, retries=retries)

    def login(self, user: str, pwd: str, school_id: int = 0) -> str:
        form = {"platform": "Android", "username": user, "password": pwd, "pushId": "140fe1da9e67b9c14a7",
                "school_id": school_id, "imgSign": "533560501d19cc30271a850810b09e3e", "imgCode": "cryd"}
        last_msg = ""
        for candidate in password_variants(pwd):
            form["password"] = candidate
            try:
                resp = self.post("/api/login.json", form, retries=2)
            except Transport as e:
                last_msg = str(e)
                continue
            if rc(resp) == 0:
                token = (((resp.get("result") or {}).get("data") or {}).get("token") or "")
                if token:
                    self.token = token
                    return token
                last_msg = "登录返回缺少 token"
                continue
            last_msg = msg_of(resp)
            if "密码" not in last_msg and "账号" not in last_msg:
                raise AuthFailed(last_msg)
        raise AuthFailed(last_msg or "登录失败")

    def _list(self, path: str, data: dict[str, Any], what: str) -> list[dict[str, Any]]:
        resp = self.authed(path, data)
        if rc(resp) != 0:
            raise PlatformError(f"拉{what}失败: {msg_of(resp)}")
        return (resp.get("result") or {}).get("list") or []

    def courses(self) -> list[dict[str, Any]]:
        return self._list("/api/course.json", {}, "课程")

    def chapters(self, course_id: int) -> list[dict[str, Any]]:
        return self._list("/api/course/chapter.json", {"courseId": course_id}, "章节")

    def videos(self, course_id: int) -> list[dict[str, Any]]:
        return [{**node, "_chapter": str(ch.get("name") or "")}
                for ch in self.chapters(course_id) for node in ch.get("nodeList") or [] if node.get("tabVideo")]

    def node_info(self, node_id: int) -> dict[str, Any]:
        resp = self.authed("/api/node/video.json", {"nodeId": node_id})
        code = rc(resp)
        if code == LOCK_CODE:
            raise Locked(msg_of(resp) or "尚未解锁")
        if code != 0:
            raise PlatformError(msg_of(resp))
        return (resp.get("result") or {}).get("data") or {}

    def submit(self, node_id: int, study_id: int, study_time: int) -> tuple[int, str, int]:
        resp = self.authed("/api/node/study.json",
                           {"nodeId": node_id, "studyId": int(study_id), "studyTime": int(study_time)})
        sid = int(((resp.get("result") or {}).get("data") or {}).get("studyId") or study_id or 0)
        return rc(resp), msg_of(resp), sid


def progress_of(data: dict[str, Any]) -> tuple[float, str, int]:
    total = data.get("study_total") or {}
    try:
        p = float(total.get("progress") or 0)
    except (TypeError, ValueError):
        p = 0.0
    if p > 1.0001:
        p /= 100.0
    try:
        dur = int(float(data.get("videoDuration") or 0))
    except (TypeError, ValueError):
        dur = 0
    return p, str(total.get("state") or ""), dur
