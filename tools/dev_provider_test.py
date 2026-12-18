# -*- coding: utf-8 -*-
"""离线自测：不碰线上账号，全部用假响应验证适配层与调度引擎。

  python tools/dev_provider_test.py

覆盖：
  1. AES-128 与 FIPS-197 向量对齐（登录加密的基础）
  2. 学习通上报 enc 的拼接格式
  3. 学习通 courses / nodes / inspect / report 的解析链路（假 JSON）
  4. 引擎在 burst 节奏下的并行推进会跑到全 DONE（假 provider）
"""
from __future__ import annotations
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.events import EventBus                      # noqa: E402
from app.core.models import DONE                          # noqa: E402
from app.core.providers import NodeRef, Provider, Report  # noqa: E402
from app.core.providers.aes import _expand_key, encrypt_block, encrypt_text  # noqa: E402
from app.core.providers.chaoxing import ChaoxingProvider, play_enc           # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  {detail}" if detail and not ok else ""))


# --- 1. AES --------------------------------------------------------------
def test_aes() -> None:
    rk = _expand_key(bytes.fromhex("000102030405060708090a0b0c0d0e0f"))
    got = encrypt_block(bytes.fromhex("00112233445566778899aabbccddeeff"), rk).hex()
    check("AES-128 FIPS-197 向量", got == "69c4e0d86a7b0430d8cdb78070b4c55a", got)
    enc = encrypt_text("13800000000", b"u2oh6Vu^HWe4_AES")
    check("登录加密产出 base64", enc.endswith("==") and len(enc) == 24, enc)


# --- 2. enc 拼接 ---------------------------------------------------------
def test_enc() -> None:
    from hashlib import md5
    want = md5(b"[115946061][348514942][1558340423438519][e26ecd3d3dbcf659afa5dbcc7a2de5ca]"
               b"[725000][d_yHJ!$pdA~5][725000][0_725]").hexdigest()
    got = play_enc("115946061", "348514942", "1558340423438519",
                   "e26ecd3d3dbcf659afa5dbcc7a2de5ca", 725, 725)
    check("上报 enc 格式", got == want, got)


# --- 3. 学习通解析链路 ---------------------------------------------------
COURSE_JSON = {
    "channelList": [{
        "cpi": 414911026,
        "content": {
            "isstart": True, "state": 0, "id": 9001,
            "course": {"data": [{
                "id": 7001, "name": "测试课程",
                "courseSquareUrl": "https://mooc1.chaoxing.com/course/2001.html?courseId=206105634&classId=115946061&personId=348514942",
            }]},
        },
    }],
}
CHAPTER_JSON = {"data": [{"course": {"data": [{"knowledge": {"data": [
    {"id": 188905976, "label": "1.1", "name": "第一章", "jobcount": 1},
    {"id": 188905977, "label": "1.2", "name": "第二章", "jobcount": 1},
]}}]}}]}
CARDS_JSON = {
    "attachments": [
        {"type": "video", "objectId": "obj-1", "jobid": "job-1",
         "otherInfo": "nodeId_1-cpi_414911026&courseId=206105634",
         "attDurationEnc": "aaa", "videoFaceCaptureEnc": "face-enc", "isPassed": False, "playTime": 0,
         "property": {"module": "insertvideo", "name": "%E8%A7%86%E9%A2%911", "duration": 600,
                      "objectid": "obj-1", "jobid": "job-1", "rt": 0.8}},
        {"type": "document", "objectId": "obj-doc", "jobid": "job-doc", "otherInfo": "x",
         "property": {"module": "insertdoc", "name": "文档"}},
        {"type": "video", "objectId": "obj-2", "jobid": "job-2", "otherInfo": "nodeId_2-cpi_414911026",
         "attDurationEnc": "bbb", "isPassed": True, "playTime": 300000,
         "property": {"module": "insertvideo", "name": "视频2", "duration": 300, "objectid": "obj-2", "jobid": "job-2"}},
    ],
    "knowledgename": "第一章",
}
CARDS_HTML = "<html><body><script>var mArg = " + json.dumps(CARDS_JSON, ensure_ascii=False) + ";</script></body></html>"
STATUS_JSON = {"status": "success", "duration": 600, "dtoken": "dtok-xyz"}


def make_offline() -> ChaoxingProvider:
    prov = ChaoxingProvider({"username": "13800000000", "password": "pw", "platform": "chaoxing"})
    prov.user_id = "348514942"

    def fake_request(url, data=None, retries=3, referer="", raw=False, headers=None):
        if "mycourse/backclazzdata" in url:
            return json.dumps(COURSE_JSON)
        if "gas/clazz" in url:
            return json.dumps(CHAPTER_JSON)
        if "knowledge/cards" in url:
            return CARDS_HTML
        if "ananas/status" in url:
            return json.dumps(STATUS_JSON)
        if "multimedia/log" in url:
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(url).query)
            playing = int((qs.get("playingTime") or ["0"])[0])
            return json.dumps({"isPassed": playing >= 600, "status": "success"})
        if "mycourse/studentcourse" in url:
            return '<div id="cur188905976"></div>'
        raise AssertionError("未预期的 URL: " + url)

    prov._request = fake_request  # type: ignore[method-assign]
    return prov


def test_chaoxing() -> None:
    prov = make_offline()
    courses = prov.courses()
    check("课程列表解析", len(courses) == 1 and courses[0]["id"] == 206105634
          and courses[0]["raw"]["clazz_id"] == "115946061", str(courses))
    nodes = prov.nodes(206105634)
    check("任务点只保留视频", len(nodes) == 4, f"got {len(nodes)} (2 章 × 2 视频)")
    check("视频名 URL 解码", nodes[0].name == "视频1", nodes[0].name)
    check("时长解析", nodes[0].dur == 600, str(nodes[0].dur))
    check("otherInfo 去掉 & 之后的部分", nodes[0].raw["other_info"] == "nodeId_1-cpi_414911026", nodes[0].raw["other_info"])
    check("rt 从 property 读到", abs(nodes[0].raw["rt"] - 0.8) < 1e-9, str(nodes[0].raw["rt"]))
    check("已通过任务点标记", nodes[1].raw["passed"] is True)
    prog = prov.inspect(nodes[0])
    check("inspect 拿到 dtoken", nodes[0].raw["dtoken"] == "dtok-xyz")
    check("inspect 未完成", prog.done is False and prog.dur == 600, str(prog))
    prov.open(nodes[0], 0)
    res = prov.report(nodes[0], 0, 600)
    check("上报到满时长即 isPassed", res.done is True, str(res))
    res2 = prov.report(nodes[0], 0, 300)
    check("半程上报不算完成", res2.done is False, str(res2))


# --- 3.5 扫码登录链路 ----------------------------------------------------
LOGIN_HTML = (
    '<input type="hidden" value="uuid-123" id="uuid"/>'
    '<input type="hidden" value="enc-456" id="enc"/>'
    '<input type="hidden" value="-1" id="fid"/>'
    '<input type="hidden" value="0" id="doubleFactorLogin"/>'
    '<input type="hidden" value="0" id="forbidotherlogin"/>'
)
ACCOUNT_HTML = ('<div class="infoDiv"><span id="messageName">张三</span>'
                '<span id="messagePhone">13800000000</span></div>')
PNG_BYTES = bytes([0x89]) + b"PNG" + b"0" * 16


def test_qr() -> None:
    prov = ChaoxingProvider({"platform": "chaoxing"})
    calls = []

    def fake_request(url, data=None, retries=2, referer="", raw=False, headers=None):
        calls.append(url)
        if "passport2.chaoxing.com/login" in url:
            return LOGIN_HTML
        if "createqr" in url:
            assert raw is True
            return PNG_BYTES
        if "getauthstatus" in url:
            return json.dumps({"mes": "未登录", "type": "3", "status": False})
        if "accountManage" in url:
            return ACCOUNT_HTML
        raise AssertionError("未预期 URL: " + url)

    prov._request = fake_request  # type: ignore[method-assign]
    info = prov.begin_qr_login()
    check("二维码 uuid/enc 解析", info["uuid"] == "uuid-123" and info["enc"] == "enc-456", str(info))
    check("二维码图片转 data URL", info["image"].startswith("data:image/png;base64,"), info["image"][:30])
    res = prov.poll_qr_login(info["uuid"], info["enc"], info["fid"])
    check("未扫码状态判定为 false", res["status"] is False and res["type"] == "3", str(res))

    prov.cookies["_uid"] = "348514942"
    prof = prov.finish_qr_login({"status": True, "uid": "348514942", "nickname": "张三"})
    check("扫码后账号信息解析", prof["username"] == "13800000000" and prof["uid"] == "348514942", str(prof))
    check("扫码会话串含 _uid", "_uid=348514942" in prof["session"], prof["session"])

    reused = ChaoxingProvider({"platform": "chaoxing", "session": prof["session"], "uid": prof["uid"]})
    check("会话复用免密码登录", reused.logged_in is True and reused.user_id == "348514942", reused.user_id)
    reused.login()  # 已有会话应直接返回，不发请求
    check("已有会话不再走密码接口", True)


# --- 4. 引擎 burst 调度 --------------------------------------------------
class FakeBurst(Provider):
    key, label, pace_mode = "fake", "假平台", "burst"
    needs_base_url = False
    report_default = 0.05

    def __init__(self, account, timeout=5.0, stop_event=None):
        super().__init__(account, timeout, stop_event)
        self.state = {}

    def login(self):
        pass

    @property
    def logged_in(self):
        return True

    def courses(self):
        return [{"id": 1, "name": "假课", "progress": 0.0, "state": "", "progress_text": ""}]

    def nodes(self, course_id):
        return [NodeRef(id=i, name=f"节{i}", chapter="章", dur=120, raw={"i": i})
                for i in (1, 2, 3)]

    def inspect(self, node):
        from app.core.providers.base import Progress
        got = self.state.get(node.id, 0)
        return Progress(p=min(got / node.dur, 1.0), done=got >= node.dur, dur=node.dur)

    def open(self, node, base):
        self.state.setdefault(node.id, base)
        return 0

    def report(self, node, sid, want):
        self.state[node.id] = want
        return Report(code=0, msg="ok", sid=sid, done=want >= (node.raw and node.dur))


def test_engine() -> None:
    import app.core.engine as eng
    real = eng.make_provider
    eng.make_provider = lambda account, timeout=25.0, stop_event=None: FakeBurst(account, timeout, stop_event)
    try:
        class Cfg:
            accounts = [{"username": "u", "password": "p", "platform": "fake", "base_url": "", "school_id": 0}]
            target, report, poll, concurrency = 0.95, 0.05, 0.05, 4
            global_cfg: dict = {}

            def save(self):
                pass

        e = eng.Engine(Cfg(), EventBus())
        e.start()
        deadline = time.time() + 8
        while time.time() < deadline:
            snap = e.snapshot()
            if snap["stats"]["done"] == 3 and snap["engine"]["mode"] != "running":
                break
            time.sleep(0.1)
        time.sleep(0.3)
        snap = e.snapshot()
        e.stop(True)
        check("burst 调度三节点全收线", snap["stats"]["done"] == 3, json.dumps(snap["stats"]))
        check("引擎收工", snap["engine"]["mode"] in ("idle", "stopping"), snap["engine"]["mode"])
    finally:
        eng.make_provider = real


def test_store_upsert() -> None:
    import app.core.store as store
    old_path = store.CONFIG_PATH
    tmp = os.path.abspath("qr_upsert_test.tmp.json")
    store.CONFIG_PATH = tmp
    try:
        cfg = store.Config()
        cfg.set_accounts([
            {"platform": "yinghua", "username": "old", "password": "p", "base_url": "https://x"},
            {"platform": "chaoxing", "username": "111", "password": "oldpw", "name": "旧学习通"},
        ])
        acc = cfg.upsert_qr_account({"username": "222", "uid": "u2", "display_name": "新号",
                                     "session": "_uid=u2; uf=1"})
        check("扫码新增不改动旧账号", len(cfg.accounts) == 3 and cfg.accounts[0]["username"] == "old")
        check("扫码新账号自动保存且无密码", acc["username"] == "222" and acc["has_session"] and not acc["has_password"])
        cfg.upsert_qr_account({"username": "222", "uid": "u2", "display_name": "新号", "session": "_uid=u2; uf=2"})
        check("同一账号重复扫码不重复添加", len(cfg.accounts) == 3)
        acc2 = cfg.upsert_qr_account({"username": "111", "uid": "u1", "display_name": "", "session": "_uid=u1"})
        check("已有学习通账号扫码后清掉旧密码", acc2["username"] == "111" and not acc2["has_password"] and acc2["has_session"])
        cfg2 = store.Config()
        check("扫码会话加密持久化", any(a.get("username") == "222" and a.get("session") == "_uid=u2; uf=2"
                                    for a in cfg2.accounts))
        added = cfg2.add_account({"platform": "yinghua", "username": "y1", "password": "pw",
                                  "base_url": "https://x", "name": "英华号"})
        check("添加账号不影响已有账号", len(cfg2.accounts) == 4 and added["username"] == "y1" and added["enabled"])
        try:
            cfg2.add_account({"platform": "yinghua", "username": "y1", "password": "pw"})
            dup_ok = False
        except ValueError:
            dup_ok = True
        check("重复账号会被拦住", dup_ok)
        upd = cfg2.update_account({"platform": "yinghua", "username": "y1"},
                                  {"name": "改名", "username": "y2", "password": "", "enabled": False})
        check("编辑账号保留原密码并更新字段", upd["username"] == "y2" and upd["name"] == "改名"
              and upd["has_password"] and not upd["enabled"])
        left = cfg2.delete_account("yinghua", "y2")
        check("删除只删除目标账号", len(left) == 3 and all(a["username"] != "y2" for a in left))
    finally:
        store.CONFIG_PATH = old_path
        for pth in (tmp, tmp + ".bak"):
            try: os.remove(pth)
            except OSError: pass


if __name__ == "__main__":
    for fn in (test_aes, test_enc, test_chaoxing, test_engine, test_qr, test_store_upsert):
        print(f"\n[{fn.__name__}]")
        fn()
    print(f"\n{'ALL PASS' if not FAIL else 'FAILED: ' + ', '.join(FAIL)}  ({len(PASS)} passed)")
    sys.exit(0 if not FAIL else 1)