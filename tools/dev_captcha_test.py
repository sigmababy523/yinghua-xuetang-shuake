# -*- coding: utf-8 -*-
"""图形验证码本地自测（可选）。

  set STUDYFLOW_CAPTCHA_DIR=<含 common.onnx charsets.json 的目录>
  python tools/dev_captcha_test.py

验证：本地 ONNX OCR 能识合成图/ dataURL；算术求解；真实 Edge 中助手能找到图形码、
识别、填入关联 input 并点击提交按钮。未设置模型或未装 playwright 时只测试算术/提示函数。
"""
from __future__ import annotations
import base64
import io
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.core.captcha import CAPTCHA_HINTS, get_captcha_ocr, has_captcha_hint, solve_arithmetic  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  {detail}" if detail and not ok else ""))


def main() -> int:
    print("[1] 算术验证码 / 文本提示")
    check("3+5=? -> 8", solve_arithmetic("3+5=?") == "8", solve_arithmetic("3+5=?"))
    check("9-4= -> 5", solve_arithmetic("9-4=") == "5")
    check("6×7=? -> 42", solve_arithmetic("6×7=?") == "42")
    check("8÷2 -> 4", solve_arithmetic("8÷2") == "4")
    check("普通文本原样返回", solve_arithmetic("A1b2") == "A1b2")
    check("能识别验证码/滑块/风控提示", all(has_captcha_hint(x) for x in ("请输入验证码", "请完成滑块验证", "captcha required")))
    solver = get_captcha_ocr()
    if not solver.available:
        print("  SKIP OCR 模型测试：" + solver.error)
        print("  SKIP 浏览器填交测试：无模型")
        print(f"\n{'ALL PASS' if not FAIL else 'FAILED'}  ({len(PASS)} passed, {len(FAIL)} failed)")
        return 0 if not FAIL else 1
    from PIL import Image, ImageDraw, ImageFont
    font_path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf")
    try:
        font = ImageFont.truetype(font_path, 46)
    except Exception:
        font = ImageFont.load_default()
    img = Image.new("RGBA", (200, 68), (255, 255, 255, 255))
    ImageDraw.Draw(img).text((10, 3), "A1b2", font=font, fill=(15, 15, 15, 255))
    buf = io.BytesIO(); img.save(buf, "PNG"); png = buf.getvalue()
    print("[2] 本地 ONNX OCR（common.onnx + charsets.json）")
    text = solver.recognize(png)
    check("合成字符图识别为 A1b2", text == "A1b2", text)
    text2 = solver.recognize("data:image/png;base64," + base64.b64encode(png).decode())
    check("dataURL 输入可识别", text2 == "A1b2", text2)
    try:
        import playwright  # noqa: F401
        from playwright.sync_api import sync_playwright
        from app.core.providers.captcha_browser import BrowserCaptchaAssistant
    except Exception as e:
        print("  SKIP 浏览器填交测试：", e)
        print(f"\n{'ALL PASS' if not FAIL else 'FAILED'}  ({len(PASS)} passed, {len(FAIL)} failed)")
        return 0 if not FAIL else 1
    state = {"code": ""}
    page_html = "<!doctype html><meta charset=utf-8><body style='padding:40px'><h3>安全验证</h3><div class='verify-box'><img id='cap' src='/captcha.png' width='200' height='68' alt='请输入验证码'><br><input name='captchaCode' placeholder='请输入验证码'><button type='button' onclick=\"fetch('/submit?code='+encodeURIComponent(document.querySelector('input').value))\">确认</button></div></body>"
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/page":
                data, ct = page_html.encode("utf-8"), "text/html; charset=utf-8"
            elif u.path == "/captcha.png":
                data, ct = png, "image/png"
            elif u.path == "/submit":
                state["code"] = (parse_qs(u.query).get("code") or [""])[0]
                data, ct = b"ok", "text/plain"
            else:
                self.send_response(404); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    from app.core.providers.chaoxing_fallback import find_edge
    edge = find_edge()
    if not edge:
        print("  SKIP 浏览器填交测试：未找到 Edge")
    else:
        print("[3] 真实 Edge：定位图片验证码 → OCR → 填输入框 → 点击确认")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=edge, headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}/page")
            logs = []
            asst = BrowserCaptchaAssistant(solver, logger=logs.append)
            res = None
            for _ in range(12):
                res = asst.tick(page)
                if res: break
                time.sleep(0.4)
            time.sleep(0.8)
            check("助手返回 filled 结果", bool(res and res.get("action") == "filled"), str(res))
            check("输入框收到 OCR 答案 A1b2 并提交", state["code"] == "A1b2", state["code"])
            check("日志包含识别文本", any("A1b2" in x for x in logs), str(logs))
            browser.close()
    srv.shutdown()
    print(f"\n{'ALL PASS' if not FAIL else 'FAILED'}  ({len(PASS)} passed, {len(FAIL)} failed)")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
