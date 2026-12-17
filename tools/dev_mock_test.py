# -*- coding: utf-8 -*-
"""开发用：拿本地假平台跑真调度，验证并行、收线、锁定退避、暂停停止。

  1. 另开一个终端：python tools/mock_platform.py --port 17800 --courses 2 --nodes 8 --duration 60
  2. python tools/dev_mock_test.py --port 17800 --seconds 90
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.core.engine import Engine  # noqa: E402
from app.core.events import EventBus  # noqa: E402
from app.core.store import Config  # noqa: E402

LEVEL = {"info": " ", "warn": "!", "error": "X", "success": "+"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=17800)
    ap.add_argument("--seconds", type=float, default=90)
    ap.add_argument("--target", type=float, default=0.92)
    ap.add_argument("--report", type=float, default=6.0)
    ap.add_argument("--conc", type=int, default=8)
    ap.add_argument("--pause-at", type=float, default=0.0, help="第几秒暂停 5 秒再继续")
    ap.add_argument("--spawn", action="store_true", help="在进程内起假平台，不用另开终端")
    ap.add_argument("--courses", type=int, default=2)
    ap.add_argument("--nodes", type=int, default=8)
    ap.add_argument("--duration", type=int, default=60)
    ap.add_argument("--sequential", action="store_true")
    a = ap.parse_args()

    if a.spawn:
        import threading
        from http.server import ThreadingHTTPServer

        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import mock_platform

        mock_platform.build(a.courses, a.nodes, a.duration, a.sequential)
        srv = ThreadingHTTPServer(("127.0.0.1", a.port), mock_platform.H)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print(f"内置假平台 127.0.0.1:{a.port} · {a.courses} 门 × {a.nodes} 节 × {a.duration}s · 顺序锁={a.sequential}")

    cfg = Config()
    cfg.accounts = [
        {"base_url": f"http://127.0.0.1:{a.port}", "school_id": 0,
         "username": "demo", "password": "demo"}
    ]
    cfg.global_cfg.update(target=a.target, report=a.report, concurrency=a.conc)
    bus = EventBus(4000)
    eng = Engine(cfg, bus)
    print("start ->", eng.start(dry=False))

    since = 0
    t0 = time.time()
    paused = False
    while time.time() - t0 < a.seconds:
        el = time.time() - t0
        if a.pause_at and not paused and el > a.pause_at:
            paused = True
            print(f"\n--- {el:.0f}s 暂停 ---")
            eng.pause()
            time.sleep(4)
            print("--- 继续 ---")
            eng.resume()
        if not eng.running:
            break
        snap = eng.snapshot()
        s, e = snap["stats"], snap["engine"]
        print(
            f"\r[{el:5.0f}s][{e['mode']:8}] 学时 {s['credit']/60:6.1f}min 压缩 {s['ratio']:5.1f}x "
            f"在跑 {s['running']:3} 完成 {s['done']:3}/{s['total']:3} 锁定 {s['locked']:2} 失败 {s['failed']:2}",
            end="", flush=True,
        )
        logs = bus.since(since, limit=30)
        for it in logs["items"]:
            print(f"\n {LEVEL.get(it['level'],'?')} [{it['course'] or it['scope']}] {it['text'][:110]}")
        since = logs["seq"]
        time.sleep(1.0)

    if eng.running:
        print("\n到达时限，停止")
        eng.stop(hard=False)

    snap = eng.snapshot()
    print("\n\n---- 最终 ----")
    total = done = 0
    for acct in snap["accounts"]:
        for c in acct["courses"]:
            total += c["total"]
            done += c["counts"]["done"]
            print(f"《{c['name']}》 {c['total']} 节 完成 {c['counts']['done']} 失败 {c['counts']['failed']}")
    s = snap["stats"]
    print(f"墙钟 {s['wall']}s  学时 {s['credit']/60:.1f}min  压缩 {s['ratio']}x  完成 {done}/{total}")
    print("RESULT:", "PASS" if total and done == total else "FAIL")
    return 0 if total and done == total else 2


if __name__ == "__main__":
    sys.exit(main())