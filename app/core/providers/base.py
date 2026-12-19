# -*- coding: utf-8 -*-
"""平台适配层：把「登录 / 课程 / 任务点 / 进度上报」抽成统一接口。

引擎只认这五个方法与三个节奏参数，具体平台差异全部关在子类里：
  - pace_mode = "realtime"：平台按「记录创建以来的真实经过时间」封顶学时，
    只能靠多节点并行压缩墙钟（英华系）。
  - pace_mode = "burst"：平台允许一次上报跳到任意位置，靠单节点大步推进
    更快，并发反而增加风控面（学习通系）。
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """平台层可预期错误。"""


class Locked(ProviderError):
    """任务点尚未解锁，需要退避重试。"""


class AuthFailed(ProviderError):
    """凭据被拒。"""


class Transport(ProviderError):
    """网络层失败，可重试。"""


class CaptchaRequired(ProviderError):
    """平台要求验证码/滑块/人机验证，自动方案无法通过时跳过该任务，避免继续触发风控。"""


@dataclass
class Progress:
    p: float = 0.0          # 0..1
    done: bool = False      # 服务端是否已判定完成
    dur: int = 0            # 任务点总时长（秒），0 表示平台未给出
    msg: str = ""


@dataclass
class Report:
    code: int = 0           # 0 = 成功
    msg: str = ""
    sid: int = 0            # 平台侧的学习记录 id（没有就沿用旧的）
    done: bool = False      # 服务端已确认该任务点完成


@dataclass
class NodeRef:
    """引擎交给 provider 的任务点视图，provider 只在 raw 里放自己的字段。"""
    id: int
    name: str
    chapter: str = ""
    dur: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


class Provider:
    key: str = ""                    # 配置文件里 account.platform 的取值
    label: str = ""                  # 界面显示名
    pace_mode: str = "realtime"      # realtime | burst
    needs_base_url: bool = True      # 是否需要填平台网址
    needs_school_id: bool = False
    target_default: float = 0.92
    report_default: float = 20.0
    concurrency_default: int = 8
    note: str = ""                   # 界面上的补充说明

    def __init__(self, account: dict[str, Any], timeout: float = 25.0,
                 stop_event: Any = None) -> None:
        self.account = account
        self.timeout = timeout
        self._stop = stop_event
        self.base_url = str(account.get("base_url") or "").rstrip("/")
        self.username = str(account.get("username") or "")
        self.password = str(account.get("password") or "")
        self.extra = dict(account.get("extra") or {})

    # --- 子类必须实现 -------------------------------------------------
    def login(self) -> None:
        raise NotImplementedError

    def courses(self) -> list[dict[str, Any]]:
        """[{id, name, progress, state, progress_text}]"""
        raise NotImplementedError

    def nodes(self, course_id: int) -> list[NodeRef]:
        """该课程下所有可刷任务点。"""
        raise NotImplementedError

    def inspect(self, node: NodeRef) -> Progress:
        """查当前进度。未解锁抛 Locked。"""
        raise NotImplementedError

    def open(self, node: NodeRef, base: int) -> int:
        """开局：创建/占位学习记录，返回 sid。没有概念的平台返回 0。"""
        raise NotImplementedError

    def report(self, node: NodeRef, sid: int, want: int) -> Report:
        """把已学秒数推到 want。"""
        raise NotImplementedError

    def close(self) -> None:
        """释放连接。"""

    # --- 通用小工具 ---------------------------------------------------
    def stopped(self) -> bool:
        return bool(self._stop is not None and self._stop.is_set())
