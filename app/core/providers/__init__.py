# -*- coding: utf-8 -*-
"""平台注册表：按账号配置里的 platform 字段造 provider。"""
from __future__ import annotations
from typing import Any

from .base import (AuthFailed, CaptchaRequired, Locked, NodeRef, Progress, Provider, ProviderError,
                   Report, Transport)
from .chaoxing import ChaoxingProvider
from .yinghua import YinghuaProvider

REGISTRY: dict[str, type[Provider]] = {
    YinghuaProvider.key: YinghuaProvider,
    ChaoxingProvider.key: ChaoxingProvider,
}
DEFAULT_PLATFORM = YinghuaProvider.key


def make_provider(account: dict[str, Any], timeout: float = 25.0,
                  stop_event: Any = None) -> Provider:
    key = str(account.get("platform") or DEFAULT_PLATFORM).strip().lower()
    cls = REGISTRY.get(key, YinghuaProvider)
    return cls(account, timeout=timeout, stop_event=stop_event)


def platform_choices() -> list[dict[str, Any]]:
    """给界面用的平台清单。"""
    out = []
    for key, cls in REGISTRY.items():
        out.append({"key": key, "label": cls.label, "needs_base_url": cls.needs_base_url,
                    "needs_school_id": cls.needs_school_id, "note": cls.note,
                    "target": cls.target_default, "report": cls.report_default,
                    "concurrency": cls.concurrency_default, "pace": cls.pace_mode})
    return out


__all__ = ["AuthFailed", "CaptchaRequired", "Locked", "NodeRef", "Progress", "Provider", "ProviderError",
           "Report", "Transport", "REGISTRY", "DEFAULT_PLATFORM", "make_provider",
           "platform_choices", "ChaoxingProvider", "YinghuaProvider"]
