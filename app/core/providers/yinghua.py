# -*- coding: utf-8 -*-
"""英华系（英华学堂 / 英华慕课 / 各类套壳）适配。

协议实现在 app/core/platform.py，这里只做接口转换：平台约束是
「单节学时上限 = 学习记录创建以来的真实经过时间」，所以 pace_mode=realtime，
提速只能靠引擎的并行调度。
"""
from __future__ import annotations
from typing import Any

from ..platform import (LOCK_CODE, AuthFailed as _AuthFailed, CaptchaRequired as _CaptchaRequired, Locked as _Locked,
                        Platform, PlatformError as _PlatformError,
                        Transport as _Transport, progress_of)
from .base import (AuthFailed, CaptchaRequired, Locked, NodeRef, Progress, Provider, ProviderError,
                   Report, Transport)


class YinghuaProvider(Provider):
    key = "yinghua"
    label = "英华学堂 / 套壳平台"
    pace_mode = "realtime"
    needs_base_url = True
    needs_school_id = True
    target_default = 0.92
    report_default = 20.0
    concurrency_default = 8
    note = "按真实经过时间计学时，靠多节点并行压墙钟。"

    def __init__(self, account: dict[str, Any], timeout: float = 25.0, stop_event: Any = None) -> None:
        super().__init__(account, timeout, stop_event)
        self.school_id = int(account.get("school_id") or 0)
        self.api = Platform(self.base_url, timeout=timeout, stop_event=stop_event)
        self.token = ""

    # --- 生命周期 -----------------------------------------------------
    def login(self) -> None:
        try:
            self.token = self.api.login(self.username, self.password, self.school_id)
        except _AuthFailed as e:
            raise AuthFailed(str(e)) from e
        except _PlatformError as e:
            raise ProviderError(str(e)) from e

    @property
    def logged_in(self) -> bool:
        return bool(self.api.token)

    def courses(self) -> list[dict[str, Any]]:
        try:
            raw = self.api.courses()
        except _CaptchaRequired as e:
            raise CaptchaRequired(str(e)) from e
        except _Transport as e:
            raise Transport(str(e)) from e
        except _PlatformError as e:
            raise ProviderError(str(e)) from e
        out = []
        for r in raw:
            cid = r.get("id")
            if not cid:
                continue
            out.append({"id": int(cid), "name": str(r.get("name") or cid),
                        "progress": float(r.get("progress") or 0),
                        "state": str(r.get("state") or ""),
                        "progress_text": str(r.get("progress1") or "")})
        return out

    def nodes(self, course_id: int) -> list[NodeRef]:
        try:
            raw = self.api.videos(course_id)
        except _Transport as e:
            raise Transport(str(e)) from e
        except _PlatformError as e:
            raise ProviderError(str(e)) from e
        out = []
        for v in raw:
            try:
                dur = int(float(v.get("videoDuration") or v.get("duration") or 0))
            except (TypeError, ValueError):
                dur = 0
            out.append(NodeRef(id=int(v.get("id") or 0), name=str(v.get("name") or ""),
                               chapter=str(v.get("_chapter") or ""), dur=dur,
                               raw={"node_id": int(v.get("id") or 0)}))
        return out

    # --- 进度 ---------------------------------------------------------
    def inspect(self, node: NodeRef) -> Progress:
        try:
            data = self.api.node_info(node.raw.get("node_id") or node.id)
        except _Locked as e:
            raise Locked(str(e)) from e
        except _CaptchaRequired as e:
            raise CaptchaRequired(str(e)) from e
        except _Transport as e:
            raise Transport(str(e)) from e
        except _PlatformError as e:
            raise ProviderError(str(e)) from e
        p, state, dur = progress_of(data)
        return Progress(p=p, done=(state == "2" or p >= 0.999), dur=dur)

    def open(self, node: NodeRef, base: int) -> int:
        try:
            code, msg, sid = self.api.submit(node.raw.get("node_id") or node.id, 0, base)
        except _CaptchaRequired as e:
            raise CaptchaRequired(str(e)) from e
        except _Transport as e:
            raise Transport(str(e)) from e
        except _PlatformError as e:
            raise ProviderError(str(e)) from e
        if code == LOCK_CODE:
            raise Locked(msg or "尚未解锁")
        if code != 0:
            raise ProviderError(msg or "开表失败")
        return sid

    def report(self, node: NodeRef, sid: int, want: int) -> Report:
        try:
            code, msg, sid2 = self.api.submit(node.raw.get("node_id") or node.id, sid, want)
        except _CaptchaRequired as e:
            raise CaptchaRequired(str(e)) from e
        except _Transport as e:
            raise Transport(str(e)) from e
        except _PlatformError as e:
            raise ProviderError(str(e)) from e
        if code == LOCK_CODE:
            raise Locked(msg or "尚未解锁")
        return Report(code=code, msg=msg, sid=sid2 or sid, done=False)
