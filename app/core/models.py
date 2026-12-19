# -*- coding: utf-8 -*-
"""数据模型：账号 / 课程 / 节点。单节时限=真实经过时间；>=0.92 服务端置完成。"""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from typing import Any

IDLE, LOCKED, OPENING, RUNNING, DONE, FAILED = "idle", "locked", "opening", "running", "done", "failed"
TARGET_DEFAULT, DONE_STATE = 0.92, "2"


def now() -> float:
    return time.time()


@dataclass
class Node:
    id: int
    name: str
    chapter: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    state: str = IDLE
    p: float = 0.0
    dur: int = 0
    sid: int = 0
    origin: int = 0
    credited: int = 0
    opened_at: float = 0.0
    next_at: float = 0.0
    locks: int = 0
    fails: int = 0
    finish_checks: int = 0
    msg: str = ""
    in_flight: bool = False
    finished_at: float = 0.0
    fallback: str = ""       # 学习通第二方案："" | queued | running | done | failed
    via: str = ""            # "" | protocol | studyflow

    def elapsed(self, ts: float | None = None) -> float:
        return max((ts or now()) - self.opened_at, 0.0) if self.opened_at else 0.0

    def estimate(self, ts: float | None = None) -> int:
        if self.state == DONE:
            return max(self.credited, int(self.dur * self.p) if self.dur else 0)
        if not self.opened_at:
            return self.credited
        raw = self.origin + self.elapsed(ts)
        return int(max(min(raw, self.dur) if self.dur else raw, self.credited))

    def ratio(self, ts: float | None = None) -> float:
        if self.state == DONE:
            return 1.0
        return max(self.p, min(self.estimate(ts) / self.dur, 1.0)) if self.dur else self.p

    def remain_seconds(self, target: float = TARGET_DEFAULT, ts: float | None = None) -> float:
        if self.state == DONE or not self.dur:
            return 0.0
        return max(self.dur * target - self.estimate(ts), 0.0)

    def to_dict(self, ts: float | None = None) -> dict[str, Any]:
        ts = ts or now()
        return {"id": self.id, "name": self.name, "chapter": self.chapter, "state": self.state,
                "p": round(self.ratio(ts), 4), "sp": round(self.p, 4), "dur": self.dur, "sid": self.sid,
                "credited": self.credited, "elapsed": int(self.elapsed(ts)), "locks": self.locks,
                "fails": self.fails, "msg": self.msg, "fallback": self.fallback, "via": self.via}


@dataclass
class Course:
    id: int
    name: str
    progress: float = 0.0
    state: str = ""
    progress_text: str = ""
    nodes: list[Node] = field(default_factory=list)
    loaded: bool = False
    error: str = ""

    def counts(self) -> dict[str, int]:
        c = dict.fromkeys((IDLE, LOCKED, OPENING, RUNNING, DONE, FAILED), 0)
        for n in self.nodes:
            c[n.state] = c.get(n.state, 0) + 1
        return c

    def remain_seconds(self, target: float = TARGET_DEFAULT, ts: float | None = None) -> int:
        ts = ts or now()
        return int(sum(n.remain_seconds(target, ts) for n in self.nodes if n.state != DONE and n.dur))

    def eta(self, target: float = TARGET_DEFAULT, ts: float | None = None) -> tuple[int, int, int]:
        ts = ts or now()
        lo = hi = 0.0
        locked = 0
        for n in self.nodes:
            if n.state == DONE:
                continue
            locked += n.state == LOCKED
            r = n.remain_seconds(target, ts)
            lo, hi = max(lo, r), hi + r
        return int(lo), int(hi if locked else lo), locked

    def to_dict(self, target: float = TARGET_DEFAULT, ts: float | None = None) -> dict[str, Any]:
        ts = ts or now()
        c, lo, hi, locked = self.counts(), *self.eta(target, ts)
        n = len(self.nodes)
        avg = sum(x.ratio(ts) for x in self.nodes) / n if n else self.progress
        return {"id": self.id, "name": self.name, "progress": round(self.progress, 4), "avg_p": round(avg, 4),
                "eta_lo": lo, "eta_hi": hi, "state": self.state, "progress_text": self.progress_text,
                "loaded": self.loaded, "error": self.error, "counts": c, "total": n,
                "total_dur": sum(x.dur for x in self.nodes), "remain": self.remain_seconds(target, ts),
                "done_pct": round((c[DONE] / n) if n else self.progress, 4),
                "nodes": [x.to_dict(ts) for x in self.nodes]}


@dataclass
class Account:
    username: str
    base_url: str
    platform: str = "yinghua"
    school_id: int = 0
    password: str = ""
    session: str = ""
    uid: str = ""
    name: str = ""
    status: str = "idle"
    error: str = ""
    courses: list[Course] = field(default_factory=list)
    login_at: float = 0.0

    def to_dict(self, target: float = TARGET_DEFAULT, ts: float | None = None) -> dict[str, Any]:
        ts = ts or now()
        return {"name": self.name or self.username, "username": self.username, "base_url": self.base_url,
                "platform": self.platform, "school_id": self.school_id, "status": self.status,
                "has_session": bool(self.session),
                "error": self.error, "courses": [c.to_dict(target, ts) for c in self.courses]}


@dataclass
class Stats:
    started_at: float = 0.0
    stopped_at: float = 0.0
    credit_baseline: int = 0
    nodes_total: int = 0
    nodes_done: int = 0
    nodes_running: int = 0
    nodes_locked: int = 0
    nodes_failed: int = 0

    def to_dict(self, credit: int, ts: float | None = None) -> dict[str, Any]:
        ts = ts or now()
        wall = int(max((self.stopped_at or ts) - self.started_at, 0)) if self.started_at else 0
        gained = max(credit - self.credit_baseline, 0)
        return {"wall": wall, "credit": gained, "total_credit": credit,
                "ratio": round(gained / wall, 2) if wall and gained else 0.0, "total": self.nodes_total,
                "done": self.nodes_done, "running": self.nodes_running,
                "locked": self.nodes_locked, "failed": self.nodes_failed}
