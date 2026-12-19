# -*- coding: utf-8 -*-
"""学习通第二方案真实浏览器离线测试（不需要学习通账号）。

  python tools/dev_fallback_browser_test.py

本地 HTTP 服务器提供一个带“恶意限速播放器”的模拟页面：页面脚本一旦看到速度>2×
就回写 1× 并 pause()，还会每 80ms 主动回写/暂停。第二方案注入 StudyFlow 守护后，
页面脚本始终只读到 1×，6 秒测试视频在约 1 秒内真实播完；如果页面被破坏后播完
但服务端不确认，第二方案必须返回失败，不能伪造完成。
"""
from __future__ import annotations
import io
import math
import os
import struct
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import playwright  # noqa: F401
except Exception:
    print("SKIP: 未安装 playwright（pip install playwright）")
    sys.exit(0)

from app.core.providers.chaoxing_fallback import find_edge, run_playback_fallback  # noqa: E402

if not find_edge():
    print("SKIP: 未找到 Microsoft Edge")
    sys.exit(0)


def make_wav(seconds: int = 6) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        frames = bytearray()
        for i in range(8000 * seconds):
            frames += struct.pack("<h", int(1200 * math.sin(2 * math.pi * 440 * i / 8000)))
        w.writeframes(bytes(frames))
    return buf.getvalue()


WAV = make_wav()
PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>模拟限速播放器</title></head>
<body><h1>模拟学习通课程页</h1><video id="v" width="640" src="/clip.wav"></video>
<script>
const v = document.getElementById('v');
window.__seen = [];
window.__hostile = false;
function look() {
  try {
    const r = v.playbackRate;
    window.__seen.push(r);
    if (!window.__hostile && r > 2) { v.playbackRate = 1; v.pause(); }
  } catch (e) {}
}
v.addEventListener('ratechange', look);
v.addEventListener('playing', () => { window.__hostile = true; });
setInterval(() => { look(); if (window.__hostile) { v.playbackRate = 1; v.pause(); } }, 80);
v.addEventListener('ended', () => {
  window.__hostile = false;
  const seen = [...new Set(window.__seen)].join(',');
  fetch('/ended?seen=' + encodeURIComponent(seen) + '&t=' + v.currentTime + '&d=' + v.duration);
});
</script></body></html>"""

STATE = {"done": False, "seen": "", "t": 0.0, "d": 0.0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, ctype, body):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/page":
            self._send(200, "text/html; charset=utf-8", PAGE.encode())
        elif u.path == "/clip.wav":
            self._send(200, "audio/wav", WAV)
        elif u.path == "/ended":
            q = parse_qs(u.query)
            STATE.update(done=True, seen=(q.get("seen") or [""])[0], t=float((q.get("t") or [0])[0]),
                         d=float((q.get("d") or [0])[0]))
            self._send(200, "text/plain", "ok")
        else:
            self._send(404, "text/plain", "no")


class FakeProvider:
    fallback_speed = 8.0
    fallback_confirm_wait = 4.0
    def __init__(self, url):
        self.url = url
        self.confirm_calls = 0
        self.allow = True
    def playback_url(self, node): return self.url
    def _browser_cookies(self): return {}
    def fallback_confirmed(self, node):
        self.confirm_calls += 1
        return bool(STATE["done"] and self.allow)


def main() -> int:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/page"
    node = SimpleNamespace(raw={"seq": 0}, dur=6, name="模拟限速视频")
    passed, failed = [], []
    def check(name, ok, detail=""):
        (passed if ok else failed).append(name)
        print(("  PASS " if ok else "  FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    try:
        print("[A] 模拟播放器主动回写 1× 并暂停：StudyFlow 守护下仍按约 8× 真实播完")
        STATE.update(done=False, seen="", t=0.0, d=0.0)
        prov = FakeProvider(url)
        progress = []
        started = time.monotonic()
        res = run_playback_fallback(prov, node, on_progress=progress.append, headless=True)
        wall = time.monotonic() - started
        print("     result:", res, "wall:", round(wall, 2), "progress_points:", len(progress))
        check("第二方案返回成功", bool(res.get("ok") and res.get("confirmed")), str(res))
        check("视频由浏览器真实播到 ended（duration≈6s）", abs(STATE["d"] - 6.0) < 0.2 and STATE["t"] >= 5.9, str(STATE))
        check("播放阶段墙钟显著快于 6 秒（真实加速，而非只改了显示）", float(res.get("playback_wall", 99)) < 3.0,
              f"playback_wall={res.get('playback_wall')} total={wall:.2f}s")
        check("页面脚本读到的速度始终是 1×（看不见真实倍速）", STATE["seen"] and set(STATE["seen"].split(",")) <= {"1"}, STATE["seen"])
        check("进度回调收到真实推进", len(progress) >= 2 and progress[-1].get("time", 0) > 5.0, str(progress[-3:]))
        check("以服务端确认结果为准（调用 fallback_confirmed）", prov.confirm_calls >= 1, str(prov.confirm_calls))
        print("[B] 视频播完但服务端不确认：必须失败，不能伪造完成")
        STATE.update(done=False, seen="", t=0.0, d=0.0)
        prov2 = FakeProvider(url); prov2.allow = False; prov2.fallback_confirm_wait = 0.3
        res2 = run_playback_fallback(prov2, node, headless=True)
        print("     result:", res2)
        check("播完但未确认 → ok=False/confirmed=False", res2.get("ok") is False and res2.get("confirmed") is False, str(res2))
        check("失败原因明确写未确认通过", "未确认通过" in str(res2.get("reason", "")), str(res2.get("reason")))
    finally:
        srv.shutdown()
    print(f"\n{'ALL PASS' if not failed else 'FAILED'}  ({len(passed)} passed, {len(failed)} failed)")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
