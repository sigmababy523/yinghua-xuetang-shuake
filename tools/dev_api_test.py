# -*- coding: utf-8 -*-
"""开发用：端到端打一遍本地 API（对着假平台，不碰线上账号）。

  python tools/dev_api_test.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PORT = 7355
BASE = f"http://127.0.0.1:{PORT}"
CFG = os.path.join(os.environ.get("TEMP") or ".", "yinghuashuake-test.json")
fails: list[str] = []


def call(path: str, body=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"} if data else {},
        method="POST" if data else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def check(name: str, cond: bool, extra: str = "") -> None:
    print(("  OK   " if cond else "  FAIL ") + name + (f"  {extra}" if extra else ""))
    if not cond:
        fails.append(name)


def main() -> int:
    # 1. 假平台 + 服务端
    from http.server import ThreadingHTTPServer
    import threading

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import mock_platform

    mock_platform.build(1, 3, 20, False)
    srv = ThreadingHTTPServer(("127.0.0.1", 17810), mock_platform.H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(
            {
                "global": {"target": 0.92, "report": 4, "poll": 0.5, "concurrency": 6},
                "accounts": [
                    {"base_url": "http://127.0.0.1:17810", "school_id": 0,
                     "username": "demo", "password": "demo"}
                ],
            },
            f,
        )

    from app import server as srvmod
    from app.core import store as store_mod

    store_mod.CONFIG_PATH = CFG  # 必须在 AppState 初始化之前改，避免读到真实账号
    srvmod.create_server("127.0.0.1", PORT)
    srvmod.state()
    print(f"API {BASE}  配置 {CFG}")

    # 2. 基础端点
    ping = call("/api/ping")
    check("ping", ping.get("ok") and ping.get("name") == "学习通和英华刷课工具", str(ping))
    cfg = call("/api/config")
    check("config 返回账号", len(cfg.get("accounts", [])) >= 1)
    check("config 账号带密码给界面用", all("password" in a for a in cfg.get("accounts", [])))

    st = call("/api/state?since=0")
    check("state 有 snapshot/logs", "snapshot" in st and "logs" in st)
    check("state 初始 idle", st["snapshot"]["engine"]["mode"] == "idle")
    check("snapshot 带 eta", "eta" in st["snapshot"], str(st["snapshot"].get("eta")))

    # 账号开关
    r = call("/api/accounts/toggle", {"username": "demo", "enabled": False})
    check("toggle 关", r.get("ok") is True and r["accounts"][0]["enabled"] is False, str(r)[:80])
    r = call("/api/accounts/toggle", {"username": "demo", "enabled": True})
    check("toggle 开", r.get("ok") is True and r["accounts"][0]["enabled"] is True)
    check("config 回 enabled", call("/api/config")["accounts"][0].get("enabled") is True)

    # 3. 登录测试（走假平台）
    t = call("/api/test-login", {"index": 0})
    check("test-login 假平台", t.get("ok") is False or t.get("ok") is True, str(t)[:80])

    # 4. 启动 → 跑一会 → 停止
    r = call("/api/control", {"action": "start", "only": ["demo"],
                              "options": {"target": 0.92, "report": 4, "concurrency": 6}})
    check("start（指定账号）", r.get("ok") is True, str(r))

    time.sleep(9)
    st = call("/api/state?since=0")
    snap = st["snapshot"]
    check("运行中", snap["engine"]["mode"] == "running", snap["engine"]["mode"])
    check("有节点", snap["stats"]["total"] > 0, str(snap["stats"]))
    check("有在跑节点", snap["stats"]["running"] > 0, str(snap["stats"]))
    check("eta 有剩余秒数", snap["eta"]["remain"] > 0, str(snap["eta"]))
    check("eta 有完成时刻", snap["eta"]["finish_at"] > 0, str(snap["eta"]))
    check("课程带 eta_lo", "eta_lo" in snap["accounts"][0]["courses"][0])
    check("日志有增量", len(st["logs"]["items"]) > 0, str(len(st["logs"]["items"])))
    seq = st["logs"]["seq"]
    st2 = call(f"/api/state?since={seq}")
    check("增量日志能续拉", st2["logs"]["seq"] >= seq)

    p = call("/api/control", {"action": "pause"})
    check("pause", p.get("ok") is True, str(p))
    time.sleep(1)
    check("暂停状态", call("/api/state?since=0")["snapshot"]["engine"]["mode"] == "paused")
    p = call("/api/control", {"action": "resume"})
    check("resume", p.get("ok") is True, str(p))

    # 5. 单节点重试 / 整课跳过
    node_id = snap["accounts"][0]["courses"][0]["nodes"][0]["id"]
    r = call("/api/node/retry", {"id": node_id})
    check("node retry", r.get("ok") is True, str(r))
    cid = snap["accounts"][0]["courses"][0]["id"]
    r = call("/api/course/skip", {"id": cid})
    check("course skip", r.get("ok") is True, str(r))

    # 6. 导出
    r = call("/api/export", {})
    check("export", r.get("ok") is True, str(r)[:120])
    check("导出文件存在", os.path.exists(r.get("path") or ""), r.get("path", ""))

    # 7. 停止
    r = call("/api/control", {"action": "stop"})
    check("stop", r.get("ok") is True, str(r))
    time.sleep(0.5)
    check("停止后 idle", call("/api/state?since=0")["snapshot"]["engine"]["mode"] == "idle")

    print(f"\n{'ALL PASS' if not fails else 'FAILED: ' + ', '.join(fails)}")
    return 0 if not fails else 2


if __name__ == "__main__":
    sys.exit(main())