# -*- coding: utf-8 -*-
"""环形日志缓冲 + 递增序号，供 UI 增量拉取。"""
from __future__ import annotations
import os, threading, time
from collections import deque
from typing import Any

LEVELS = ("debug", "info", "warn", "error", "success")


class EventBus:
    def __init__(self, capacity: int = 4000, log_path: str | None = None):
        self._buf: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._seq, self._lock, self._file = 0, threading.RLock(), None
        if log_path:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            self._file = open(log_path, "a", encoding="utf-8", buffering=1)

    def emit(self, level: str, text: str, scope: str = "", course: str = "", node: str = "") -> int:
        level = level if level in LEVELS else "info"
        with self._lock:
            self._seq += 1
            ts = round(time.time(), 3)
            self._buf.append({"seq": self._seq, "ts": ts, "level": level, "text": text,
                              "scope": scope, "course": course, "node": node})
            if self._file:
                try:
                    tags = "".join(f"[{t}]" for t in (scope, course, node) if t)
                    self._file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))}"
                                     f" [{level.upper()}]{tags} {text}\n")
                except Exception:
                    pass
            return self._seq

    def info(self, text: str, **kw) -> int: return self.emit("info", text, **kw)
    def warn(self, text: str, **kw) -> int: return self.emit("warn", text, **kw)
    def error(self, text: str, **kw) -> int: return self.emit("error", text, **kw)
    def success(self, text: str, **kw) -> int: return self.emit("success", text, **kw)

    def since(self, seq: int = 0, limit: int = 600) -> dict[str, Any]:
        with self._lock:
            return {"seq": self._seq, "items": [i for i in self._buf if i["seq"] > seq][-limit:]}

    def close(self) -> None:
        if self._file:
            self._file.close()
            self._file = None
