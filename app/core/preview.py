# -*- coding: utf-8 -*-
"""单账号课程预览：扫码登录/切换账号时，不启动引擎也能把主页面刷出来。

任务在后台线程跑：先 0.5 秒内拿到课程清单（loaded=False），再并行补章节/任务点，
前端轮询同一个接口，课程会一门门出现。
"""
from __future__ import annotations
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .loader import build_nodes, course_from_raw
from .models import Account, Course, now
from .providers import AuthFailed, ProviderError, Transport, make_provider


class PreviewJob:
    def __init__(self, key: str, cfg_account: dict[str, Any]) -> None:
        self.key = key
        self.cfg = dict(cfg_account)
        self.lock = threading.RLock()
        self.account = Account(
            username=str(cfg_account.get("username") or ""),
            base_url=str(cfg_account.get("base_url") or ""),
            platform=str(cfg_account.get("platform") or "yinghua"),
            school_id=int(cfg_account.get("school_id") or 0),
            password=str(cfg_account.get("password") or ""),
            session=str(cfg_account.get("session") or ""),
            uid=str(cfg_account.get("uid") or ""),
            name=str(cfg_account.get("name") or ""),
        )
        self.done = False
        self.error = ""
        self.created = time.time()
        self.thread = threading.Thread(target=self._run, daemon=True, name=f"preview-{self.key}")

    def start(self) -> None:
        self.thread.start()

    def _run(self) -> None:
        try:
            prov = make_provider(self.cfg, timeout=25.0)
            prov.login()
            raw_courses = prov.courses()
            entries: list[tuple[Course, bool]] = []
            for raw in raw_courses:
                course, finished = course_from_raw(raw)
                if course is not None:
                    entries.append((course, finished))
            with self.lock:
                self.account.courses = [c for c, _ in entries]
                self.account.status = "running"
            if entries:
                def load_one(course: Course, finished: bool) -> None:
                    try:
                        nodes = build_nodes(prov, course, finished)
                        err = ""
                    except (Transport, ProviderError) as e:
                        nodes, err = [], str(e)
                    with self.lock:
                        course.nodes = nodes
                        course.error = err
                        course.loaded = True

                workers = min(6, max(1, len(entries)))
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="preview") as ex:
                    futs = [ex.submit(load_one, c, f) for c, f in entries]
                    for fut in futs:
                        fut.result()
            with self.lock:
                self.account.status = "idle"
        except AuthFailed as e:
            self.error = f"登录被拒：{e}"
        except (Transport, ProviderError) as e:
            self.error = str(e)
        except Exception as e:  # noqa: BLE001
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self.done = True
            with self.lock:
                if self.error:
                    self.account.error = self.error
                    self.account.status = "error"

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            data = self.account.to_dict()
            data["loading"] = not self.done
            data["preview"] = True
            if self.error:
                data["error"] = self.error
            return data


class PreviewManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, PreviewJob] = {}

    @staticmethod
    def key_for(acct: dict[str, Any]) -> str:
        return f"{acct.get('platform') or 'yinghua'}:{acct.get('username') or ''}"

    def get_or_start(self, acct: dict[str, Any], refresh: bool = False) -> PreviewJob:
        key = self.key_for(acct)
        with self._lock:
            job = self._jobs.get(key)
            if job is None or refresh:
                job = PreviewJob(key, acct)
                self._jobs[key] = job
                job.start()
            return job

    def invalidate(self, acct: dict[str, Any]) -> None:
        with self._lock:
            self._jobs.pop(self.key_for(acct), None)

    def peek(self, key: str) -> PreviewJob | None:
        with self._lock:
            return self._jobs.get(key)


PREVIEWS = PreviewManager()