# -*- coding: utf-8 -*-
"""学习通 / 超星（泛雅、尔雅）适配。

平台约束与英华完全不同：
  - 学时不受「真实经过时间」封顶，上报 playingTime 可以直接往前推，
    所以 pace_mode=burst：单节点连续推进最快，并发开大只增加风控面。
  - 完成判定看上报响应的 isPassed，不是进度百分比。
  - 任务点在「章节卡片」里，一层课程 → 二层章节 → 三层卡片，节点比英华深。

接口链路（与 yatori-go-core 对齐）：
  passport2/fanyalogin                     账号密码 AES-128-CBC 后登录
  mooc1-api/mycourse/backclazzdata         课程 + classId + cpi
  mooc1-api/gas/clazz?id=<classId>         章节列表 knowledge.data
  mooc1/mooc-ans/knowledge/cards           卡片页内嵌 JS `mArg = {...}`，attachments 是任务点
  mooc1-api/ananas/status/<objectid>       拿 dtoken / 时长
  mooc1/mooc-ans/multimedia/log/...        视频上报，回 isPassed
  mooc1-api/mooc-ans/multimedia/log        音频上报，回 isPassed
"""
from __future__ import annotations
import base64
import html as htmlmod
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import md5
from typing import Any

from .aes import encrypt_text
from .base import (AuthFailed, Locked, NodeRef, Progress, Provider, ProviderError,
                   Report, Transport)

LOGIN_KEY = b"u2oh6Vu^HWe4_AES"
PASSPORT = "https://passport2.chaoxing.com"
MOOC1 = "https://mooc1.chaoxing.com"
MOOC1_API = "https://mooc1-api.chaoxing.com"
SIGN_SALT = "d_yHJ!$pdA~5"
UA = ("Mozilla/5.0 (Linux; Android 11; MI 10 Build/RKQ1.200826.002; wv) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/79.0.3945.116 "
      "Mobile Safari/537.36")


def _make_app_ua() -> str:
    """超星 App 的 UA。gas/clazz 用普通浏览器 UA 会 403，必须带 schild 签名。"""
    vendor, version, build, android = "MI10", "6.7.5", "10941_314", "Android 11"
    imei = "0123456789abcdef0123456789abcdef"
    src = (f"(schild:ipL$TkeiEmfy1gTXb2XHrdLN0a@7c^vu) (device:{vendor}) Language/zh_CN "
           f"com.chaoxing.mobile/ChaoXingStudy_3_{version}_android_phone_{build} (@Kalimdor)_{imei}")
    sign = md5(src.encode("utf-8")).hexdigest()
    return (f"Mozilla/5.0 (Linux; {android}; {vendor} Build/QKQ1.190929.002; wv) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/79.0.3945.116 "
            f"Mobile Safari/537.36 (schild:{sign}) (device:{vendor}) Language/zh_CN "
            f"com.chaoxing.mobile/ChaoXingStudy_3_{version}_android_phone_{build} "
            f"(@Kalimdor)_{imei}")


APP_UA = _make_app_ua()
_IO_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="cx-io")
KNOWLEDGE_FIELDS = ("id,bbsid,classscore,isstart,allowdownload,chatid,name,state,isfiled,"
                    "visiblescore,hideclazz,begindate,forbidintoclazz,coursesetting.fields("
                    "id,courseid,hiddencoursecover,coursefacecheck),course.fields(id,belongschoolid,"
                    "name,infocontent,objectid,app,bulletformat,mappingcourseid,imageurl,teacherfactor,"
                    "jobcount,knowledge.fields(id,name,indexOrder,parentnodeid,status,isReview,layer,"
                    "label,jobcount,begintime,endtime,attachment.fields(id,type,objectid,extension)"
                    ".type(video)))")
KNOWN_ID_RE = re.compile(r'id="cur(\d+)"')
CHAP_LINK_RE = re.compile(r"(?:knowledgeid|chapterId)[=:]'?\"?(\d+)", re.I)
SQ_URL_RE = re.compile(r"[?&](courseId|classId|clazzid|personId|userId)=([^&]+)", re.I)


def _truthy(v: Any) -> bool:
    return v is True or v == 1 or str(v).strip().lower() in ("true", "1")


def play_enc(clazz_id: str, user_id: str, job_id: str, object_id: str,
             playing_sec: int, duration: int) -> str:
    clip = f"0_{duration}"
    raw = (f"[{clazz_id}][{user_id}][{job_id}][{object_id}]"
           f"[{playing_sec * 1000}][{SIGN_SALT}][{duration * 1000}][{clip}]")
    return md5(raw.encode("utf-8")).hexdigest()


def _hidden_value(html: str, elem_id: str, default: str = "") -> str:
    """从登录页的 hidden input 里取 uuid/enc/fid 这类值。"""
    pats = (rf'id=["\']{re.escape(elem_id)}["\'][^>]*value=["\']([^"\']*)["\']',
            rf'value=["\']([^"\']*)["\'][^>]*id=["\']{re.escape(elem_id)}["\']')
    for pat in pats:
        m = re.search(pat, html, re.I)
        if m:
            return m.group(1)
    return default


def _elem_text(html: str, elem_id: str) -> str:
    """取账号管理页里 id=messageName / messagePhone 的文本。"""
    m = re.search(rf'id=["\']{re.escape(elem_id)}["\'][^>]*>(.*?)</(?:span|div|p|a|b|strong|em)>',
                  html, re.S | re.I)
    if not m:
        return ""
    text = re.sub(r"<[^>]+>", "", m.group(1))
    return re.sub(r"\s+", " ", text).strip()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class ChaoxingProvider(Provider):
    key = "chaoxing"
    label = "学习通 / 超星（泛雅）"
    pace_mode = "burst"
    playback_fallback = True   # 第二方案：协议被拦截时切到真实浏览器 + StudyFlow 倍速守护
    needs_base_url = False
    needs_school_id = False
    target_default = 0.95
    report_default = 1.0
    concurrency_default = 8
    batch_delay = 65.0   # 开表后等约 60 秒再一次性报满，服务端才认 isPassed
    note = "普通视频开表后约 65 秒一次收线；防快进（ff_1）视频当前协议无法加速，会跳过并提示。"

    def __init__(self, account: dict[str, Any], timeout: float = 25.0, stop_event: Any = None) -> None:
        super().__init__(account, timeout, stop_event)
        self.cookies: dict[str, str] = {}
        self.user_id = ""
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._cookie_lock = threading.RLock()
        self._cache_lock = threading.Lock()
        self._cards_cache: dict[int, list[dict[str, Any]]] = {}
        self._chapter_cache: dict[int, list[tuple[int, str]]] = {}
        self._course_cache: dict[int, dict[str, Any]] = {}
        self._fallback_lock = threading.Lock()
        self.fallback_enabled = True
        self.fallback_speed = 8.0
        self.fallback_confirm_wait = 30.0
        self._fallback_urls: dict[int, str] = {}
        # 扫码登录保存下来的会话：cookie 串直接复用，不用再走密码登录
        session = str(account.get("session") or "").strip()
        if session:
            for part in session.split(";"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    if k.strip():
                        self.cookies[k.strip()] = v.strip()
        self.user_id = self.cookies.get("_uid") or str(account.get("uid") or "")

    # --- HTTP ---------------------------------------------------------
    def _cookie_header(self) -> str:
        with self._cookie_lock:
            return "; ".join(f"{k}={v}" for k, v in self.cookies.items() if v)

    def _absorb(self, resp: Any) -> None:
        headers = getattr(resp, "headers", None)
        if headers is None:
            return
        values = headers.get_all("Set-Cookie") if hasattr(headers, "get_all") else None
        with self._cookie_lock:
            for raw in values or []:
                pair = raw.split(";", 1)[0]
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    self.cookies[k.strip()] = v.strip()

    def _http(self, url: str, data: dict[str, Any] | None = None, referer: str = "",
              raw: bool = False, headers: dict[str, str] | None = None) -> Any:
        """单次请求；自己处理 3xx，保证每一跳的 Set-Cookie 都能吃到。"""
        body = None
        if data is not None:
            body = urllib.parse.urlencode({k: str(v) for k, v in data.items()}).encode()
        for _hop in range(6):
            req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET")
            req.add_header("User-Agent", UA)
            req.add_header("Accept", "*/*")
            req.add_header("Accept-Language", "zh-CN,zh;q=0.9")
            if body is not None:
                req.add_header("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
            if referer:
                req.add_header("Referer", referer)
            cookie = self._cookie_header()
            if cookie:
                req.add_header("Cookie", cookie)
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            try:
                with self._opener.open(req, timeout=self.timeout) as resp:
                    self._absorb(resp)
                    content = resp.read()
                    if raw:
                        if not content:
                            raise Transport("空响应")
                        return content
                    text = content.decode("utf-8", "replace").strip()
                    if not text:
                        raise Transport("空响应")
                    return text
            except urllib.error.HTTPError as e:
                self._absorb(e)
                if e.code in (301, 302, 303, 307, 308):
                    loc = e.headers.get("Location")
                    if not loc:
                        raise Transport(f"HTTP {e.code} 无 Location") from e
                    url = urllib.parse.urljoin(url, loc)
                    body = None  # 重定向后统一 GET，避免把表单再 POST 一遍
                    continue
                raise Transport(f"HTTP {e.code}") from e
        raise Transport("重定向次数过多")

    def _request(self, url: str, data: dict[str, Any] | None = None, retries: int = 2,
                 referer: str = "", raw: bool = False, headers: dict[str, str] | None = None) -> Any:
        last: Exception | None = None
        for i in range(retries + 1):
            if self.stopped():
                raise Transport("已停止")
            try:
                return self._http(url, data, referer, raw=raw, headers=headers)
            except (urllib.error.URLError, TimeoutError, OSError, Transport) as e:
                last = e
                if i >= retries:
                    break
                if self._stop is not None and self._stop.wait(1.5 * (i + 1)):
                    raise Transport("已停止")
        raise Transport(str(last) if last else "请求失败")

    def _json(self, url: str, data: dict[str, Any] | None = None, referer: str = "",
              headers: dict[str, str] | None = None) -> Any:
        text = self._request(url, data, referer=referer, headers=headers)
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise Transport(f"非 JSON 响应: {text[:120]}") from e

    # --- 登录 ---------------------------------------------------------
    def login(self) -> None:
        if self.logged_in:
            return  # 已有可用会话（扫码登录保存下来的 / 密码登录留下的）
        if not self.username or not self.password:
            raise AuthFailed("没有可用的登录会话，请扫码登录或填写密码")
        form = {
            "fid": "-1",
            "uname": encrypt_text(self.username, LOGIN_KEY),
            "password": encrypt_text(self.password, LOGIN_KEY),
            "refer": "http%3A%2F%2Fi.mooc.chaoxing.com",
            "t": "true",
            "forbidotherlogin": "0",
            "validate": "",
            "doubleFactorLogin": "0",
            "independentId": "0",
            "independentNameId": "0",
        }
        text = self._request(f"{PASSPORT}/fanyalogin", form, retries=1,
                             referer=f"{PASSPORT}/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise AuthFailed("登录响应不是 JSON（多半触发了验证码/滑块/风控，稍后再试）") from e
        if not data.get("status"):
            msg = data.get("msg")
            if isinstance(msg, list):
                msg = "；".join(str(x) for x in msg)
            raise AuthFailed(str(msg or "账号或密码错误"))
        self.user_id = self.cookies.get("_uid") or ""
        m = re.search(r"[?&]_uid=(\d+)", str(data.get("url") or ""))
        if m:
            self.user_id = m.group(1)
        if not self.user_id:
            raise AuthFailed("登录成功但拿不到 _uid，平台改版或 Cookie 被拦")

    @property
    def logged_in(self) -> bool:
        return bool(self.user_id)

    # --- 扫码登录 -----------------------------------------------------
    def begin_qr_login(self) -> dict[str, Any]:
        """取一张新的学习通登录二维码；会话 Cookie 留在 self.cookies 里。"""
        self.cookies.clear()
        self.user_id = ""
        page = self._request(
            f"{PASSPORT}/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com",
            referer=f"{PASSPORT}/")
        uuid = _hidden_value(page, "uuid")
        enc = _hidden_value(page, "enc")
        fid = _hidden_value(page, "fid", "-1") or "-1"
        dfl = _hidden_value(page, "doubleFactorLogin", "0") or "0"
        forbid = _hidden_value(page, "forbidotherlogin", "0") or "0"
        if not uuid or not enc:
            raise ProviderError("学习通登录页解析失败（可能改版或被风控）")
        img = self._request(f"{PASSPORT}/createqr?uuid={uuid}&fid={fid}", raw=True)
        if not isinstance(img, (bytes, bytearray)) or not bytes(img).startswith(b"\x89PNG"):
            raise ProviderError("登录二维码图片异常")
        return {"uuid": uuid, "enc": enc, "fid": fid, "double_factor": dfl, "forbid": forbid,
                "image": "data:image/png;base64," + base64.b64encode(bytes(img)).decode("ascii")}

    def poll_qr_login(self, uuid: str, enc: str, fid: str = "-1",
                      double_factor: str = "0", forbid: str = "0") -> dict[str, Any]:
        referer = f"{PASSPORT}/login?fid={fid}&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com"
        text = self._request(f"{PASSPORT}/getauthstatus/v2",
                             {"enc": enc, "uuid": uuid, "doubleFactorLogin": double_factor,
                              "forbidotherlogin": forbid}, referer=referer)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise Transport(f"扫码状态响应异常: {text[:80]}") from e
        if not isinstance(data, dict):
            raise Transport("扫码状态响应异常")
        return {"status": _truthy(data.get("status")), "type": str(data.get("type") or ""),
                "message": str(data.get("mes") or data.get("msg") or ""),
                "nickname": str(data.get("nickname") or ""), "uid": str(data.get("uid") or "")}

    def finish_qr_login(self, poll_data: dict[str, Any]) -> dict[str, str]:
        """手机确认后：补齐会话 Cookie、拿账号信息，返回可持久化的会话。"""
        if not self.cookies.get("_uid"):
            try:
                self._request("https://i.chaoxing.com/base", referer=f"{PASSPORT}/")
            except (Transport, ProviderError):
                pass
        self.user_id = self.cookies.get("_uid") or str(poll_data.get("uid") or "")
        name = str(poll_data.get("nickname") or "")
        phone = ""
        try:
            html = self._request(f"{PASSPORT}/mooc/accountManage", referer="https://i.chaoxing.com/")
            name = _elem_text(html, "messageName") or name
            phone = _elem_text(html, "messagePhone")
        except (Transport, ProviderError):
            pass
        uid = self.user_id
        username = phone if phone and "未" not in phone else (uid or phone)
        if not username:
            raise AuthFailed("扫码登录成功但拿不到账号标识")
        session = "; ".join(f"{k}={v}" for k, v in self.cookies.items() if v)
        return {"username": username, "display_name": name, "uid": uid, "session": session,
                "nickname": str(poll_data.get("nickname") or "")}

    # --- 课程 ---------------------------------------------------------
    def courses(self) -> list[dict[str, Any]]:
        text = self._request(f"{MOOC1_API}/mycourse/backclazzdata", referer=f"{MOOC1}/")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            if "登录" in text or "passport" in text.lower() or "login" in text.lower():
                raise AuthFailed("学习通登录已失效，请重新扫码登录") from e
            raise Transport(f"非 JSON 响应: {text[:120]}") from e
        if not isinstance(data, dict):
            raise Transport("课程列表响应异常")
        if "channelList" not in data:
            msg = str(data.get("msg") or data.get("message") or data.get("error") or "")
            if "登录" in msg or not msg:
                raise AuthFailed(f"学习通登录已失效，请重新扫码登录{('：' + msg) if msg else ''}")
            raise ProviderError(f"拉课程失败：{msg}")
        out: list[dict[str, Any]] = []
        for channel in data.get("channelList") or []:
            content = channel.get("content") or {}
            if not content.get("isstart", True):
                continue
            cpi = channel.get("cpi") or content.get("cpi") or 0
            for course in (content.get("course") or {}).get("data") or []:
                sq = str(course.get("courseSquareUrl") or "")
                params = {m.group(1).lower(): m.group(2) for m in SQ_URL_RE.finditer(sq)}
                cid = params.get("courseid") or ""
                clazz = params.get("classid") or params.get("clazzid") or ""
                if not cid or not clazz:
                    continue
                if not self.user_id:
                    self.user_id = params.get("userid") or ""
                out.append({
                    "id": int(cid),
                    "clazz_id": str(clazz),
                    "cpi": str(cpi),
                    "name": str(course.get("name") or cid),
                    "progress": 0.0,
                    "state": str(content.get("state") or ""),
                    "progress_text": "",
                    "raw": {"clazz_id": str(clazz), "cpi": str(cpi), "course_id": str(cid)},
                })
        self._course_cache = {c["id"]: c for c in out}
        return out

    # --- 章节 → 卡片 → 任务点 -----------------------------------------
    def _knowledge_ids(self, course_id: int, clazz_id: str, cpi: str) -> list[tuple[int, str]]:
        if course_id in self._chapter_cache:
            return self._chapter_cache[course_id]
        items: list[tuple[int, str]] = []
        gas_ok = False
        try:
            query = urllib.parse.urlencode({"id": clazz_id, "personid": cpi,
                                            "fields": KNOWLEDGE_FIELDS, "view": "json"})
            data = self._json(f"{MOOC1_API}/gas/clazz?{query}", referer=f"{MOOC1}/",
                              headers={"User-Agent": APP_UA})
            blocks = ((data.get("data") or [{}])[0].get("course") or {}).get("data") or []
            gas_ok = True
            for k in (blocks[0].get("knowledge") or {}).get("data") or [] if blocks else []:
                kid = k.get("id")
                if not kid:
                    continue
                try:
                    jobcount = int(k.get("jobcount") or 0)
                except (TypeError, ValueError):
                    jobcount = 0
                if jobcount <= 0:
                    continue  # 没有剩余任务点的章节不用再拉卡片
                label = str(k.get("label") or "").strip()
                name = str(k.get("name") or "").strip()
                items.append((int(kid), f"{label} {name}".strip() or f"章节 {kid}"))
        except (Transport, ProviderError, IndexError, TypeError, KeyError):
            gas_ok = False
        if not gas_ok:
            # 兜底：从中台页拿 oldenc/openc，再取 studentcourse 页里的章节链接
            mid = (f"{MOOC1}/visit/stucoursemiddle?courseid={course_id}&clazzid={clazz_id}"
                   f"&cpi={cpi}&ismooc2=1")
            mid_html = self._request(mid, referer="https://mooc2-ans.chaoxing.com/visit/interaction")
            oldenc = _hidden_value(mid_html, "oldenc")
            openc = _hidden_value(mid_html, "openc")
            url = (f"{MOOC1}/mycourse/studentcourse?courseId={course_id}&clazzid={clazz_id}"
                   f"&cpi={cpi}&openc={openc}&enc={oldenc}&fromMiddle=1")
            page = self._request(url, referer=mid)
            seen: set[int] = set()
            for m in re.finditer(r"<a\b[^>]*>", page, re.I | re.S):
                tag = m.group(0)
                hm = re.search(r'href=["\']([^"\']*studentstudy[^"\']*)["\']', tag, re.I)
                if not hm:
                    continue
                href = htmlmod.unescape(hm.group(1))
                km = re.search(r"[?&]chapterId=(\d+)", href)
                if not km:
                    continue
                kid = int(km.group(1))
                if kid in seen:
                    continue
                seen.add(kid)
                lm = (re.search(r'aria-label=["\']([^"\']*)["\']', tag, re.I)
                      or re.search(r'title=["\']([^"\']*)["\']', tag, re.I))
                label = htmlmod.unescape(lm.group(1)).strip() if lm else ""
                items.append((kid, label or f"章节 {kid}"))
        with self._cache_lock:
            self._chapter_cache[course_id] = items
        return items

    def _parse_cards(self, text: str) -> dict[str, Any]:
        """cards 接口返回的是 HTML，里面嵌着 `mArg = {...};`；前面还有一个占位的 mArg = ""。"""
        for m in re.finditer(r"mArg\s*=\s*", text):
            pos = m.end()
            while pos < len(text) and text[pos].isspace():
                pos += 1
            if pos < len(text) and text[pos] == "{":
                try:
                    obj, _ = json.JSONDecoder().raw_decode(text[pos:])
                    if isinstance(obj, dict):
                        return obj
                except json.JSONDecodeError:
                    continue
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        raise Transport("章节卡片解析失败（页面结构变了）")

    def _cards(self, course_id: int, clazz_id: str, cpi: str, knowledge_id: int,
               force: bool = False) -> list[dict[str, Any]]:
        if not force:
            with self._cache_lock:
                cached = self._cards_cache.get(knowledge_id)
            if cached is not None:
                return cached
        url = (f"{MOOC1}/mooc-ans/knowledge/cards?clazzid={clazz_id}&courseid={course_id}"
               f"&knowledgeid={knowledge_id}&num=0&ut=s&cpi={cpi}&v=2025-0424-1038-3"
               f"&mooc2=1&isMicroCourse=false&editorPreview=0")
        text = self._request(url, referer=f"{MOOC1}/mooc-ans/mycourse/studentstudy")
        obj = self._parse_cards(text)
        attachments = obj.get("attachments")
        if attachments is None and isinstance(obj.get("data"), dict):
            attachments = obj["data"].get("attachments")
        attachments = attachments or []
        defaults = obj.get("defaults") or {}
        # 卡片里带了权威的 userid / cpi，顺手补齐
        if not self.user_id and defaults.get("userid"):
            self.user_id = str(defaults.get("userid"))
        with self._cache_lock:
            self._cards_cache[knowledge_id] = attachments
        return attachments

    @staticmethod
    def _build_raw(att: dict[str, Any], course_id: int, clazz_id: str, cpi: str,
                   knowledge_id: int) -> dict[str, Any] | None:
        prop = att.get("property") or {}
        module = str(prop.get("module") or "")
        atype = str(att.get("type") or "")
        if module not in ("insertvideo", "insertaudio") and atype not in ("video", "audio"):
            return None
        object_id = str(prop.get("objectid") or att.get("objectId") or prop.get("objectId") or "")
        if not object_id:
            return None
        job_id = prop.get("jobid") or prop.get("_jobid") or att.get("jobid") or att.get("_jobid") or ""
        try:
            dur = int(float(att.get("attDuration") or prop.get("duration") or att.get("duration") or 0))
        except (TypeError, ValueError):
            dur = 0
        try:
            rt = float(prop.get("rt", 0.9))
        except (TypeError, ValueError):
            rt = 0.9
        other = str(att.get("otherInfo") or "").split("&", 1)[0]
        return {
            "object_id": object_id,
            "job_id": str(job_id),
            "other_info": other,
            "att_duration_enc": str(att.get("attDurationEnc") or ""),
            "video_face_capture_enc": str(att.get("videoFaceCaptureEnc") or ""),
            "knowledge_id": knowledge_id,
            "course_id": str(course_id),
            "clazz_id": clazz_id,
            "cpi": cpi,
            "passed": _truthy(att.get("isPassed")),
            "play_ms": int(float(att.get("playTime") or 0)),
            "dtoken": "",
            "rt": rt,
            "is_audio": module == "insertaudio" or atype == "audio",
            "protected": "-ff_1-" in str(att.get("otherInfo") or ""),
            "touched": False,
        }

    def nodes(self, course_id: int) -> list[NodeRef]:
        course = self._course_meta(course_id)
        clazz_id, cpi = course["clazz_id"], course["cpi"]
        chapters = self._knowledge_ids(course_id, clazz_id, cpi)
        if not chapters:
            return []
        # 每个章节的 cards 页并发拉，共用一个 8 线程池；按章节顺序汇总节点
        results: dict[int, list[dict[str, Any]]] = {}
        errors: list[Exception] = []
        futures = {_IO_POOL.submit(self._cards, course_id, clazz_id, cpi, kid): kid
                   for kid, _ in chapters}
        for fut in as_completed(futures):
            kid = futures[fut]
            try:
                results[kid] = fut.result()
            except (Transport, ProviderError) as e:
                errors.append(e)
                results[kid] = []
        if errors and all(not v for v in results.values()):
            raise ProviderError(f"任务点拉取失败：{errors[0]}")
        out: list[NodeRef] = []
        for kid, chapter_name in chapters:
            video_seq = 0
            for att in results.get(kid, []):
                raw = self._build_raw(att, course_id, clazz_id, cpi, kid)
                if raw is None:
                    continue
                if not raw.get("is_audio"):
                    raw["seq"] = video_seq       # 该章节中第几个可见 <video>，第二方案按此选片
                    video_seq += 1
                prop = att.get("property") or {}
                name = urllib.parse.unquote(str(prop.get("name") or prop.get("title") or raw["object_id"]))
                aid = att.get("aid")
                try:
                    nid = int(aid) if aid is not None else abs(hash(raw["object_id"])) % 10 ** 9
                except (TypeError, ValueError):
                    nid = abs(hash(raw["object_id"])) % 10 ** 9
                out.append(NodeRef(id=nid, name=name[:60], chapter=chapter_name,
                                   dur=self._dur_of(att), raw=raw))
        return out

    @staticmethod
    def _dur_of(att: dict[str, Any]) -> int:
        prop = att.get("property") or {}
        try:
            return int(float(att.get("attDuration") or prop.get("duration") or att.get("duration") or 0))
        except (TypeError, ValueError):
            return 0

    def _course_meta(self, course_id: int) -> dict[str, str]:
        cached = self._course_cache.get(course_id)
        if cached is None:
            self.courses()
            cached = self._course_cache.get(course_id)
        if cached is None:
            raise ProviderError(f"课程 {course_id} 不在当前账号列表里")
        return {"clazz_id": cached["raw"]["clazz_id"], "cpi": cached["raw"]["cpi"]}

    def _refresh_attachment(self, node: NodeRef) -> None:
        raw = node.raw
        try:
            attachments = self._cards(int(raw["course_id"]), raw["clazz_id"], raw["cpi"],
                                      int(raw["knowledge_id"]), force=True)
        except (Transport, ProviderError, KeyError, ValueError):
            return
        for att in attachments:
            prop = att.get("property") or {}
            oid = str(prop.get("objectid") or att.get("objectId") or "")
            if oid == raw.get("object_id"):
                fresh = self._build_raw(att, int(raw["course_id"]), raw["clazz_id"], raw["cpi"],
                                        int(raw["knowledge_id"]))
                if fresh:
                    for k in ("passed", "play_ms", "job_id", "other_info", "att_duration_enc",
                              "video_face_capture_enc", "rt"):
                        raw[k] = fresh[k]
                    raw["touched"] = False
                return

    # --- 第二方案：真实播放兜底 --------------------------------------
    def _browser_cookies(self) -> dict[str, str]:
        with self._cookie_lock:
            return dict(self.cookies)

    def playback_url(self, node: NodeRef) -> str:
        """给第二方案浏览器打开的学习通章节地址（带 enc/openc，失败时退回无 enc）。"""
        raw = node.raw
        try:
            kid = int(raw.get("knowledge_id") or 0)
        except (TypeError, ValueError):
            kid = 0
        if kid in self._fallback_urls:
            return self._fallback_urls[kid]
        if not kid or not raw.get("course_id") or not raw.get("clazz_id") or not raw.get("cpi"):
            return ""
        oldenc = openc = ""
        try:
            mid = (f"{MOOC1}/visit/stucoursemiddle?courseid={raw['course_id']}"
                   f"&clazzid={raw['clazz_id']}&cpi={raw['cpi']}&ismooc2=1")
            mid_html = self._request(mid, referer="https://mooc2-ans.chaoxing.com/visit/interaction")
            oldenc = _hidden_value(mid_html, "oldenc")
            openc = _hidden_value(mid_html, "openc")
        except (Transport, ProviderError):
            pass
        q = {"chapterId": kid, "courseId": raw["course_id"], "clazzid": raw["clazz_id"],
             "cpi": raw["cpi"], "mooc2": "1"}
        if oldenc:
            q["enc"] = oldenc
        if openc:
            q["openc"] = openc
        # 真实播放走 App UA 无法复用桌面版页面；这里仅负责取旧enc，页面请求由 Edge 自己发。
        url = f"{MOOC1}/mycourse/studentstudy?{urllib.parse.urlencode(q)}"
        self._fallback_urls[kid] = url
        return url

    def fallback_confirmed(self, node: NodeRef) -> bool:
        """强制刷新章节卡片，以服务端返回的 isPassed 为准。"""
        raw = node.raw
        self._refresh_attachment(node)
        return bool(raw.get("passed"))

    def fallback_play(self, node: NodeRef, on_progress: Any = None) -> dict[str, Any]:
        """同步执行第二方案；由调度线程调用，同一账号的多个回退串行，避免多个播放器抢焦点。"""
        from .chaoxing_fallback import run_playback_fallback

        if self._stop is not None:
            while not self._fallback_lock.acquire(timeout=0.5):
                if self._stop.is_set():
                    return {"ok": False, "confirmed": False, "reason": "已停止"}
        else:
            self._fallback_lock.acquire()
        try:
            if self._stop is not None and self._stop.is_set():
                return {"ok": False, "confirmed": False, "reason": "已停止"}
            headless = bool(getattr(self, "fallback_headless", False))
            return run_playback_fallback(self, node, on_progress=on_progress, stop_event=self._stop,
                                         headless=headless)
        finally:
            self._fallback_lock.release()

    # --- 进度 ---------------------------------------------------------
    def _status(self, node: NodeRef) -> dict[str, Any]:
        raw = node.raw
        data = self._json(
            f"{MOOC1_API}/ananas/status/{raw['object_id']}?k=&flag=normal&_dc={int(time.time() * 1000)}",
            referer=f"{MOOC1_API}/ananas/modules/video/index_wap.html")
        if not isinstance(data, dict):
            raise Transport("状态接口返回异常")
        return data

    def inspect(self, node: NodeRef) -> Progress:
        raw = node.raw
        if raw.get("touched"):
            self._refresh_attachment(node)
        if raw.get("passed"):
            dur = node.dur or int(raw.get("play_ms", 0) // 1000)
            return Progress(p=1.0, done=True, dur=dur)
        if not raw.get("job_id"):
            raise Locked("任务点缺少 jobid（未解锁或占位卡片）")
        if not raw.get("dtoken"):
            data = self._status(node)
            raw["dtoken"] = str(data.get("dtoken") or "")
            dur = int(float(data.get("duration") or 0))
            if dur:
                node.dur = dur  # 服务端时长是 enc/clipTime 的权威口径
            if str(data.get("status") or "").lower() not in ("success", ""):
                raise Locked(f"状态异常: {data.get('status')}")
        played = int(raw.get("play_ms") or 0) / 1000.0
        p = min(played / node.dur, 1.0) if node.dur else 0.0
        return Progress(p=p, done=False, dur=node.dur)

    def open(self, node: NodeRef, base: int) -> int:
        raw = node.raw
        if not raw.get("job_id"):
            raise Locked("任务点缺少 jobid")
        if raw.get("is_audio"):
            return 0
        if not raw.get("dtoken"):
            self.inspect(node)
        if not raw.get("dtoken"):
            raise Locked("拿不到 dtoken")
        return 0

    def report(self, node: NodeRef, sid: int, want: int) -> Report:
        raw = node.raw
        dur = node.dur or want
        enc = play_enc(raw["clazz_id"], self.user_id, raw["job_id"], raw["object_id"], want, dur)
        params = {
            "objectId": raw["object_id"], "clazzId": raw["clazz_id"], "userid": self.user_id,
            "jobid": raw["job_id"], "duration": dur, "otherInfo": raw["other_info"],
            "courseId": raw["course_id"], "view": "json", "playingTime": want,
            "isdrag": 0, "enc": enc, "_t": int(time.time() * 1000),
        }
        if raw.get("is_audio"):
            params.update({"dtype": "Audio", "_dc": int(time.time() * 1000)})
            url = f"{MOOC1_API}/mooc-ans/multimedia/log?{urllib.parse.urlencode(params)}"
            referer = f"{MOOC1}/"
        else:
            params.update({"clipTime": f"0_{dur}", "rt": f"{float(raw.get('rt') or 0.9):.2f}",
                           "videoFaceCaptureEnc": raw.get("video_face_capture_enc") or "",
                           "dtype": "Video", "attDuration": dur,
                           "attDurationEnc": raw.get("att_duration_enc") or ""})
            url = (f"{MOOC1}/mooc-ans/multimedia/log/a/{raw['cpi']}/{raw['dtoken']}"
                   f"?{urllib.parse.urlencode(params)}")
            referer = f"{MOOC1}/ananas/modules/video/index.html?v=2023-1110-1610"
        text = self._request(url, referer=referer, headers={"User-Agent": APP_UA})
        raw["touched"] = True
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return Report(code=1, msg=f"响应异常: {text[:80]}", sid=sid)
        if not isinstance(data, dict):
            return Report(code=1, msg=f"响应异常: {text[:80]}", sid=sid)
        passed = _truthy(data.get("isPassed"))
        if passed:
            raw["passed"] = True
            raw["play_ms"] = dur * 1000
            return Report(code=0, msg="isPassed", sid=sid, done=True)
        status = str(data.get("status") or "").lower()
        if status == "success" or "isPassed" in data:
            raw["play_ms"] = want * 1000
            return Report(code=0, msg=str(data.get("msg") or "ok"), sid=sid, done=False)
        return Report(code=1, msg=str(data.get("msg") or data.get("errorMsg") or text[:80]), sid=sid)
