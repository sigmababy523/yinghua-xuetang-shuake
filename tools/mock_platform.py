# -*- coding: utf-8 -*-
"""本地假平台：按真实接口语义复刻，用来验证调度而不碰线上账号。

复刻的三条真实约束（来自线上实测）：
  1. 单节学时上限 = 该节学习记录创建以来的真实经过时间（studyTime 报大无效）。
  2. progress >= 0.92 时 study_total.state 置为 "2"。
  3. 未解锁节点 /api/node/video.json 与 study.json 都回 _code=9。

用法：
  python tools/mock_platform.py --port 17800 --courses 2 --nodes 12 --duration 90 --sequential
然后在 config.json 里把 base_url 指向 http://127.0.0.1:17800。
"""
from __future__ import annotations

import argparse
import json
import random
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE: dict = {"courses": [], "records": {}, "lock": threading.Lock(), "hits": 0}


def build(courses: int, nodes: int, duration: int, sequential: bool) -> None:
    out = []
    nid = 1000
    for ci in range(courses):
        ch_nodes = []
        for ni in range(nodes):
            nid += 1
            ch_nodes.append(
                {
                    "id": nid,
                    "name": f"第{ci+1}课 节点{ni+1}",
                    "tabVideo": True,
                    "tabExam": False,
                    "nodeLock": sequential and ni > 0,
                    "videoDuration": duration + (ni % 5) * 10,
                    "duration": duration,
                    "videoState": 0,
                }
            )
        out.append(
            {
                "id": 9000 + ci,
                "name": f"测试课程 {ci+1}",
                "progress": 0,
                "progress1": "已学习 0%",
                "state": 1,
                "chapters": [{"name": f"第{ci+1}课 第一章", "nodeList": ch_nodes}],
            }
        )
    STATE["courses"] = out
    STATE["node_dur"] = {n["id"]: n["videoDuration"] for c in out for ch in c["chapters"] for n in ch["nodeList"]}
    STATE["seq"] = sequential


def record(nid: int) -> dict:
    with STATE["lock"]:
        rec = STATE["records"].get(nid)
        if rec is None:
            rec = {"sid": random.randint(100000, 999999), "created": time.time(), "base": 0}
            STATE["records"][nid] = rec
        return rec


def progress(nid: int) -> float:
    rec = STATE["records"].get(nid)
    dur = STATE["node_dur"].get(nid, 1) or 1
    if not rec:
        return 0.0
    learned = min(dur, rec["base"] + (time.time() - rec["created"]))
    return round(learned / dur, 4)


def unlocked(nid: int) -> bool:
    if not STATE.get("seq"):
        return True
    for c in STATE["courses"]:
        for ch in c["chapters"]:
            ids = [n["id"] for n in ch["nodeList"]]
            if nid in ids:
                i = ids.index(nid)
                if i == 0:
                    return True
                return progress(ids[i - 1]) >= 0.92
    return True


def node_of(nid: int) -> dict | None:
    for c in STATE["courses"]:
        for ch in c["chapters"]:
            for n in ch["nodeList"]:
                if n["id"] == nid:
                    return n
    return None


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/stats":
            with STATE["lock"]:
                self._json({"hits": STATE.get("hits", 0), "records": len(STATE["records"])})
            return
        self._json({"ok": 1})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(n).decode()) if n else {}
        f = {k: (v[0] if v else "") for k, v in form.items()}
        with STATE["lock"]:
            STATE["hits"] = STATE.get("hits", 0) + 1

        if path == "/api/login.json":
            if f.get("username") != "demo" or f.get("password") not in ("demo", "demo！"):
                self._json({"_code": 1, "msg": "账号或密码错误"})
                return
            self._json({"_code": 0, "result": {"data": {"token": "mock-token"}}})
            return

        if path == "/api/course.json":
            self._json(
                {
                    "_code": 0,
                    "result": {
                        "list": [
                            {k: v for k, v in c.items() if k != "chapters"} for c in STATE["courses"]
                        ]
                    },
                }
            )
            return

        if path == "/api/course/chapter.json":
            cid = int(f.get("courseId") or 0)
            for c in STATE["courses"]:
                if c["id"] == cid:
                    # 每章节点进度实时回填
                    chs = []
                    for ch in c["chapters"]:
                        nodes = [{**n, "videoState": 2 if progress(n["id"]) >= 0.92 else 0}
                                 for n in ch["nodeList"]]
                        chs.append({**ch, "nodeList": nodes})
                    self._json({"_code": 0, "result": {"list": chs}})
                    return
            self._json({"_code": 1, "msg": "no course"})
            return

        if path == "/api/node/video.json":
            nid = int(f.get("nodeId") or 0)
            node = node_of(nid)
            if node is None:
                self._json({"_code": 1, "msg": "node not found"})
                return
            if not unlocked(nid):
                self._json({"_code": 9, "msg": "当前视频尚未解锁，请先学完上一个视频"})
                return
            p = progress(nid)
            self._json(
                {
                    "_code": 0,
                    "result": {
                        "data": {
                            "videoDuration": node["videoDuration"],
                            "study_total": {
                                "duration": str(int(p * node["videoDuration"])),
                                "progress": str(p),
                                "state": "2" if p >= 0.92 else "0",
                            },
                        }
                    },
                }
            )
            return

        if path == "/api/node/study.json":
            nid = int(f.get("nodeId") or 0)
            sid = int(f.get("studyId") or 0)
            want = int(f.get("studyTime") or 0)
            node = node_of(nid)
            if node is None:
                self._json({"_code": 1, "msg": "node not found"})
                return
            if not unlocked(nid):
                self._json({"_code": 9, "msg": "当前视频尚未解锁，请先学完上一个视频"})
                return
            with STATE["lock"]:
                rec = STATE["records"].get(nid)
                if sid and rec and rec["sid"] == sid:
                    elapsed = time.time() - rec["created"]
                    cap = rec["base"] + elapsed               # 真实约束：封顶
                    learned = min(node["videoDuration"], cap, max(want, rec["base"]))
                    rec["learned"] = learned
                    # 用 learned 反推 created，使 progress 反映封顶后的值
                    rec["created"] = time.time() - (learned - rec["base"])
                    out = {"studyId": rec["sid"]}
                else:
                    base = min(max(want, 0), node["videoDuration"])
                    rec = {"sid": random.randint(100000, 999999), "created": time.time(), "base": base}
                    STATE["records"][nid] = rec
                    out = {"studyId": rec["sid"]}
            self._json({"_code": 0, "msg": "ok", "result": {"data": out}})
            return

        self._json({"_code": 1, "msg": f"no route {path}"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=17800)
    ap.add_argument("--courses", type=int, default=2)
    ap.add_argument("--nodes", type=int, default=12)
    ap.add_argument("--duration", type=int, default=90)
    ap.add_argument("--sequential", action="store_true")
    a = ap.parse_args()
    build(a.courses, a.nodes, a.duration, a.sequential)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    srv.daemon_threads = True
    print(f"mock platform on http://127.0.0.1:{a.port}  courses={a.courses} nodes={a.nodes} dur={a.duration} sequential={a.sequential}")
    srv.serve_forever()


if __name__ == "__main__":
    main()