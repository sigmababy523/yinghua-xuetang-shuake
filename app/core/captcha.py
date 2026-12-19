# -*- coding: utf-8 -*-
"""本地验证码 OCR（ddddocr common.onnx / charsets.json，ONNX Runtime CPU）。

只做“看见验证码图片 → 识别文字”的通用能力，不上传任何图片或 Cookie。
模型查找顺序：显式目录 → STUDYFLOW_CAPTCHA_DIR → exe 同目录 models/ →
打包内 captcha_assets/ → app/core/captcha_assets/。
"""
from __future__ import annotations
import base64
import io
import json
import os
import re
import sys
import threading
from typing import Any

import numpy as np
from PIL import Image

_LOCK = threading.RLock()
_SOLVER: "CaptchaOcr | None" = None

CAPTCHA_HINTS = ("验证码", "滑块", "拖动", "人机验证", "安全验证", "图形验证", "点选验证",
                 "captcha", "verify code", "verification code", "checkcode", "imgcode")


def has_captcha_hint(text: Any) -> bool:
    low = str(text or "").lower()
    return any(k.lower() in low for k in CAPTCHA_HINTS)


def _candidate_dirs(model_dir: str = "") -> list[str]:
    out: list[str] = []
    if model_dir:
        out.append(model_dir)
    env = os.environ.get("STUDYFLOW_CAPTCHA_DIR", "").strip('" ')
    if env:
        out.append(env)
    try:
        from .store import BASE_DIR
        out += [os.path.join(BASE_DIR, "models"), os.path.join(BASE_DIR, "captcha_assets")]
    except Exception:
        pass
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        out += [os.path.join(meipass, "captcha_assets"), os.path.join(meipass, "models")]
    out.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "captcha_assets"))
    return out


def decode_image_payload(value: Any) -> bytes:
    """把 data URL / 裸 base64 / bytes 解成图片字节；不是图片返回空。"""
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        return raw if raw[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1", b"GIF8", b"RIFF") else b""
    if not isinstance(value, str):
        return b""
    s = value.strip()
    m = re.match(r"^data:image/[^;]+;base64,(.+)$", s, re.S | re.I)
    if m:
        s = m.group(1)
    if len(s) < 24 or len(s) > 4_000_000:
        return b""
    if not re.fullmatch(r"[A-Za-z0-9+/=\s]+", s):
        return b""
    try:
        raw = base64.b64decode(s, validate=False)
        return raw if raw[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1", b"GIF8", b"RIFF") else b""
    except Exception:
        return b""


def find_image_in_response(obj: Any) -> bytes:
    """协议 JSON 里常见的图片字段：bytes / data URL / base64。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if re.search(r"(img|image|captcha|pic|photo|base64|code)", str(k), re.I):
                raw = decode_image_payload(v)
                if raw:
                    return raw
        for v in obj.values():
            if isinstance(v, (dict, list)):
                raw = find_image_in_response(v)
                if raw:
                    return raw
    elif isinstance(obj, list):
        for v in obj:
            raw = find_image_in_response(v)
            if raw:
                return raw
    return b""


def solve_arithmetic(text: str) -> str:
    """算术验证码：识出 '3+5=?' 返回 '8'，其它原样返回。"""
    raw = str(text or "").strip()
    clean = re.sub(r"[?？=＝\s]", "", raw).replace("X", "x").replace("×", "*").replace("÷", "/")
    clean = clean.replace("x", "*")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([+\-*/])(\d+(?:\.\d+)?)", clean)
    if not m:
        return raw
    a, op, b = float(m.group(1)), m.group(2), float(m.group(3))
    try:
        val = {"+": a + b, "-": a - b, "*": a * b, "/": (a / b) if b else None}[op]
    except Exception:
        return raw
    if val is None:
        return raw
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return ("%.2f" % val).rstrip("0").rstrip(".")


class CaptchaOcr:
    def __init__(self, model_dir: str = "") -> None:
        self.model_dir = ""
        self.model_path = ""
        self.charsets_path = ""
        self.charsets: list[str] = []
        self.session: Any = None
        self.input_name = ""
        self.error = ""
        for d in _candidate_dirs(model_dir):
            mp, cp = os.path.join(d, "common.onnx"), os.path.join(d, "charsets.json")
            if os.path.isfile(mp) and os.path.isfile(cp):
                self.model_dir, self.model_path, self.charsets_path = d, mp, cp
                break
        if not self.model_path:
            self.error = "未找到 OCR 模型文件 common.onnx / charsets.json（放到 exe 同目录 models/）"
            return
        try:
            with open(self.charsets_path, encoding="utf-8") as f:
                self.charsets = json.load(f)
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.log_severity_level = 3
            self.session = ort.InferenceSession(self.model_path, sess_options=so,
                                                providers=["CPUExecutionProvider"])
            self.input_name = self.session.get_inputs()[0].name
        except Exception as e:
            self.error = f"OCR 模型加载失败：{type(e).__name__}: {e}"
            self.session = None

    @property
    def available(self) -> bool:
        return self.session is not None and bool(self.charsets)

    @staticmethod
    def _prepare(pil: Image.Image) -> np.ndarray:
        # 与 Mieru-OCR / ddddocr common 一致：透明白底合成 → 灰度 → 双线性缩放到高 64 → /255
        rgba = pil.convert("RGBA")
        arr = np.asarray(rgba).astype(np.float32)
        alpha = arr[:, :, 3:4] / 255.0
        rgb = arr[:, :, :3] * alpha + 255.0 * (1.0 - alpha)
        gray = np.clip(np.rint(0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]), 0, 255).astype(np.uint8)
        h, w = gray.shape
        if not h or not w:
            raise ValueError("空图片")
        nh = 64
        nw = max(1, int(w * (nh / h)))
        xs = np.arange(nw, dtype=np.float32) * (w / nw)
        ys = np.arange(nh, dtype=np.float32) * (h / nh)
        x1 = np.floor(xs).astype(int); x2 = np.minimum(x1 + 1, w - 1); fx = (xs - x1)[None, :]
        y1 = np.floor(ys).astype(int); y2 = np.minimum(y1 + 1, h - 1); fy = (ys - y1)[:, None]
        g = gray.astype(np.float32)
        res = (g[y1[:, None], x1[None, :]] * (1 - fx) * (1 - fy) + g[y1[:, None], x2[None, :]] * fx * (1 - fy)
               + g[y2[:, None], x1[None, :]] * (1 - fx) * fy + g[y2[:, None], x2[None, :]] * fx * fy)
        resized = np.clip(np.rint(res), 0, 255).astype(np.float32) / 255.0
        return resized.reshape(1, 1, nh, nw)

    def recognize(self, image: Any, *, arithmetic: bool = True) -> str:
        """image 可为图片字节 / data URL / base64 / PIL.Image；返回识别文本（失败空串异常上抛）。"""
        if not self.available:
            raise RuntimeError(self.error or "OCR 不可用")
        if isinstance(image, Image.Image):
            pil = image
        else:
            raw = decode_image_payload(image) if not isinstance(image, (bytes, bytearray)) else bytes(image)
            if not raw:
                raise ValueError("验证码图片数据为空或不是图片")
            pil = Image.open(io.BytesIO(raw))
            pil.load()
        x = self._prepare(pil)
        with _LOCK:
            out = self.session.run(None, {self.input_name: x})[0]
        ids = [int(v) for v in np.asarray(out).reshape(-1).tolist()]
        chars: list[str] = []
        prev = None
        for idx in ids:
            if idx != prev and 0 < idx < len(self.charsets):
                ch = self.charsets[idx]
                if ch:
                    chars.append(ch)
            prev = idx
        text = "".join(chars).strip()
        return solve_arithmetic(text) if arithmetic else text


def get_captcha_ocr(model_dir: str = "") -> CaptchaOcr:
    global _SOLVER
    with _LOCK:
        if _SOLVER is None or (model_dir and _SOLVER.model_dir != model_dir):
            _SOLVER = CaptchaOcr(model_dir)
        return _SOLVER


def captcha_answer_from_response(resp: Any) -> str:
    """协议返回里如有 base64/dataURL 验证码图，尝试 OCR 出答案。"""
    raw = find_image_in_response(resp)
    if not raw:
        return ""
    solver = get_captcha_ocr()
    if not solver.available:
        return ""
    try:
        return solver.recognize(raw)
    except Exception:
        return ""
