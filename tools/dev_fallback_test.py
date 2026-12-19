# -*- coding: utf-8 -*-
"""学习通第二方案离线自测：不登录真实账号、不访问学习通。

  python tools/dev_fallback_test.py

覆盖：ff_1 跳过第一方案直接走第二方案；协议上报被拒/未返回 isPassed 后自动切换；
第二方案失败则明确标失败；关闭开关时保持原有行为；英华账号绝不进入第二方案。
"""
from __future__ import annotations
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.core.engine as eng  # noqa: E402
from app.core.events import EventBus  # noqa: E402
from app.core.models import FAILED, DONE  # noqa: E402
from app.core.providers import NodeRef, Progress, Provider, Report  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  {detail}" if detail and not ok else ""))


class FakeCx(Provider):
    key, label, pace_mode = "fakecx", "假学习通", "burst"
    needs_base_url = False
    batch_delay = 0.05
    playback_fallback = True

    # 每个场景在创建前改写这些类变量
    nodes_raw: list[dict] = []
    report_mode = "reject_code"      # reject_code | never_pass | pass
    fallback_ok = True
    inspect_error = ""

    def __init__(self, account, timeout=5.0, stop_event=None):
        super().__init__(account, timeout, stop_event)
        self.calls = []
        self.fallback_calls = 0

    def login(self): pass
    @property
    def logged_in(self): return True
    def courses(self):
        return [{"id": 1, "name": "假课", "progress": 0.0, "state": "", "progress_text": ""}]
    def nodes(self, course_id):
        return [NodeRef(id=i + 1, name=f"节{i + 1}", chapter="章", dur=120,
                        raw=dict(raw, course_id="c", clazz_id="k", cpi="p", knowledge_id=10 + i,
                                 object_id=f"o{i}", seq=i))
                for i, raw in enumerate(self.nodes_raw)]
    def inspect(self, node):
        if self.inspect_error:
            from app.core.providers.base import Locked
            raise Locked(self.inspect_error)
        return Progress(p=0.0, done=False, dur=node.dur)
    def open(self, node, base):
        self.calls.append(("open", node.id)); return 0
    def report(self, node, sid, want):
        self.calls.append(("report", node.id, want))
        if self.report_mode == "reject_code":
            return Report(code=1, msg="HTTP 403 上报被拒", sid=sid)
        if self.report_mode == "never_pass":
            return Report(code=0, msg="平台未判定完成", sid=sid, done=False)
        return Report(code=0, msg="isPassed", sid=sid, done=True)
    def fallback_play(self, node, on_progress=None):
        self.fallback_calls += 1
        if on_progress:
            on_progress({"time": 60, "duration": 120, "progress": 0.5, "rate": 8.0})
            on_progress({"time": 120, "duration": 120, "progress": 1.0, "rate": 8.0})
        if self.fallback_ok:
            return {"ok": True, "confirmed": True, "reason": "真实播放完成（8×），服务端已确认任务点通过"}
        return {"ok": False, "confirmed": False, "reason": "视频已真实播放到结尾（8×），但服务端未确认通过"}


class Cfg:
    accounts = [{"username": "u", "password": "p", "platform": "chaoxing", "base_url": "", "school_id": 0}]
    target, report, poll, concurrency = 0.95, 0.05, 0.05, 4
    cx_fallback, cx_fallback_rate = True, 8.0
    global_cfg: dict = {}
    def save(self): pass


def run_case(**patch):
    real = eng.make_provider
    holder = {}

    def factory(account, timeout=25.0, stop_event=None):
        prov = FakeCx(account, timeout, stop_event)
        holder["prov"] = prov
        return prov

    for k in ("nodes_raw", "report_mode", "fallback_ok", "inspect_error", "batch_delay"):
        setattr(FakeCx, k, patch.get(k, {"nodes_raw": [{}], "report_mode": "reject_code",
                                         "fallback_ok": True, "inspect_error": "", "batch_delay": 0.05}[k]))
    eng.make_provider = factory
    cfg = Cfg()
    cfg.cx_fallback = patch.get("enabled", True)
    cfg.accounts = [{"username": "u", "password": "p", "platform": patch.get("platform", "chaoxing"),
                     "base_url": "", "school_id": 0}]
    bus = EventBus()
    e = eng.Engine(cfg, bus)
    try:
        e.start()
        deadline = time.time() + 6
        while time.time() < deadline:
            nodes = [n for _, _, n in e.items]
            if nodes and all(n.state in (DONE, FAILED) for n in nodes):
                break
            time.sleep(0.05)
        time.sleep(0.15)
        snap = e.snapshot()
        return holder.get("prov"), nodes if "nodes" in locals() else [], snap, bus
    finally:
        try: e.stop(True)
        except Exception: pass
        eng.make_provider = real


def main() -> int:
    print("[1] ff_1 防快进：第一方案不调用 report，直接第二方案真实播放并收线")
    prov, nodes, snap, bus = run_case(nodes_raw=[{"protected": True}], report_mode="pass")
    check("ff_1 节点最终 DONE", len(nodes) == 1 and nodes[0].state == DONE, str([(n.state, n.msg) for n in nodes]))
    check("走的是第二方案", nodes and nodes[0].via == "studyflow" and nodes[0].fallback == "done")
    check("第一方案协议未上报", prov is not None and not any(c[0] == "report" for c in prov.calls), str(prov and prov.calls))
    check("第二方案被调用一次", prov is not None and prov.fallback_calls == 1, str(prov and prov.fallback_calls))
    print("[2] 普通视频协议上报被拒（code=1）：先走第一方案，拦截后自动切第二方案")
    prov, nodes, snap, bus = run_case(nodes_raw=[{}], report_mode="reject_code")
    check("最终 DONE", nodes and nodes[0].state == DONE, str([(n.state, n.msg) for n in nodes]))
    check("第一方案已先尝试 report", prov is not None and any(c[0] == "report" for c in prov.calls), str(prov and prov.calls))
    check("第一方案失败后切第二方案", prov is not None and prov.fallback_calls == 1 and nodes[0].via == "studyflow")

    print("[3] 普通视频满时长上报始终 isPassed:false：重试用尽后自动切第二方案")
    prov, nodes, snap, bus = run_case(nodes_raw=[{}], report_mode="never_pass")
    check("最终 DONE", nodes and nodes[0].state == DONE, str([(n.state, n.msg) for n in nodes]))
    reports = [c for c in (prov.calls if prov else []) if c[0] == "report"]
    check("第一方案已先多次尝试", len(reports) >= 3, str(len(reports)))
    check("之后调用第二方案", prov is not None and prov.fallback_calls == 1 and nodes[0].fallback == "done")

    print("[4] 协议 inspect 被拦截拿不到 dtoken：自动切第二方案")
    prov, nodes, snap, bus = run_case(nodes_raw=[{}], report_mode="pass", inspect_error="拿不到 dtoken")
    check("最终 DONE via studyflow", nodes and nodes[0].state == DONE and nodes[0].via == "studyflow", str([(n.state, n.msg) for n in nodes]))
    check("未调用协议 report", prov is not None and not any(c[0] == "report" for c in prov.calls))

    print("[5] 第二方案已播完但服务端未确认：标失败，不伪造完成")
    prov, nodes, snap, bus = run_case(nodes_raw=[{"protected": True}], fallback_ok=False)
    check("最终 FAILED", nodes and nodes[0].state == FAILED, str([(n.state, n.msg) for n in nodes]))
    check("状态标记 fallback=failed", nodes and nodes[0].fallback == "failed" and nodes[0].via == "studyflow")
    check("失败原因说明未确认", nodes and "服务端未确认" in nodes[0].msg, str(nodes and nodes[0].msg))
    check("第二方案只调用一次", prov is not None and prov.fallback_calls == 1)

    print("[6] 关闭第二方案开关：保持原行为，ff_1 直接标失败并跳过")
    prov, nodes, snap, bus = run_case(nodes_raw=[{"protected": True}], enabled=False)
    check("ff_1 原逻辑 FAILED", nodes and nodes[0].state == FAILED and nodes[0].fallback == "", str([(n.state, n.msg) for n in nodes]))
    check("未调用第二方案", prov is not None and prov.fallback_calls == 0)

    print("[7] 英华账号：即使 provider 被误标 playback_fallback 也绝不进入第二方案")
    prov, nodes, snap, bus = run_case(nodes_raw=[{"protected": True}], enabled=True, platform="yinghua", report_mode="pass")
    # 用英华平台名仍由我们假 provider 接管；引擎必须按 platform 拒绝 fallback，恢复原 ff_1 跳过逻辑
    check("英华未调用第二方案", prov is not None and prov.fallback_calls == 0, str(prov and prov.fallback_calls))
    check("英华 protected 按原逻辑 FAILED", nodes and nodes[0].state == FAILED, str([(n.state, n.msg) for n in nodes]))
    print(f"\n{'ALL PASS' if not FAIL else 'FAILED'}  ({len(PASS)} passed, {len(FAIL)} failed)")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
