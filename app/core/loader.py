# -*- coding: utf-8 -*-
"""课程/章节加载的共用逻辑：引擎发现与账号预览都走这里，避免两边口径不一致。"""
from __future__ import annotations
from typing import Any

from .models import Course, DONE, DONE_STATE, Node
from .providers import Provider


def course_from_raw(raw: dict[str, Any]) -> tuple[Course | None, bool]:
    cid = int(raw.get("id") or 0)
    if not cid:
        return None, False
    course = Course(id=cid, name=str(raw.get("name") or cid),
                    progress=float(raw.get("progress") or 0),
                    state=str(raw.get("state") or ""),
                    progress_text=str(raw.get("progress_text") or ""))
    finished = course.progress >= 0.999 or course.state == DONE_STATE
    return course, finished


def build_nodes(prov: Provider, course: Course, finished: bool = False) -> list[Node]:
    """只构建节点列表，不修改 course，调用方决定何时一次性挂上去。"""
    nodes: list[Node] = []
    for ref in prov.nodes(course.id):
        node = Node(id=ref.id, name=ref.name, chapter=ref.chapter, dur=ref.dur, raw=dict(ref.raw))
        if finished or bool(ref.raw.get("passed")):
            node.state, node.p = DONE, 1.0
            if node.dur:
                node.credited = node.dur
        else:
            try:
                played = int(ref.raw.get("play_ms") or 0) / 1000.0
            except (TypeError, ValueError):
                played = 0.0
            if played > 0 and node.dur:
                node.credited = int(min(played, node.dur))
                node.p = min(played / node.dur, 1.0)
        nodes.append(node)
    return nodes