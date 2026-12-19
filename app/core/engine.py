# -*- coding: utf-8 -*-
"""调度引擎：贪心并行 + 学时补报 + 达标收线。单节时限=真实时间，只能靠并行变快。"""
from __future__ import annotations
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .events import EventBus
from .loader import build_nodes, course_from_raw
from .models import (DONE, DONE_STATE, FAILED, IDLE, LOCKED, OPENING, RUNNING,
                     Account, Course, Node, Stats, now)
from .providers import (REGISTRY, AuthFailed, CaptchaRequired, Locked, NodeRef, Progress, Provider,
                        ProviderError, Transport, make_provider)
from .store import Config

LOCK_BACKOFF_MAX, MAX_FAILS = 60.0, 5


def lock_delay(locks: int) -> float:
    return min(8.0 * (2 ** max(locks - 1, 0)), LOCK_BACKOFF_MAX)


class Engine:
    def __init__(self, cfg: Config, bus: EventBus) -> None:
        self.cfg, self.bus = cfg, bus
        self._lock, self._stop, self._pause = threading.RLock(), threading.Event(), threading.Event()
        self._threads: list[threading.Thread] = []
        self._pool: ThreadPoolExecutor | None = None
        self._provs: dict[str, Provider] = {}
        self.accounts: list[Account] = []
        self.items: list[tuple[Account, Course, Node]] = []
        self.stats = Stats()
        self.mode, self.dry, self.error = "idle", False, ""
        self._target, self._report, self._poll, self._conc = cfg.target, cfg.report, cfg.poll, cfg.concurrency

    @property
    def running(self) -> bool:
        return self.mode in ("running", "paused", "stopping")

    def options(self) -> dict[str, Any]:
        return {"target": self._target, "report": self._report, "poll": self._poll, "concurrency": self._conc}

    def set_options(self, opts: dict[str, Any]) -> dict[str, Any]:
        spec = {"target": (float, .80, .999), "report": (float, 5.0, 120.0),
                "poll": (float, .5, 10.0), "concurrency": (int, 1, 99)}
        with self._lock:
            for k, (cast, lo, hi) in spec.items():
                if k in opts:
                    try:
                        setattr(self, "_conc" if k == "concurrency" else "_" + k, min(max(cast(opts[k]), lo), hi))
                    except (TypeError, ValueError):
                        pass
        self.cfg.global_cfg.update(self.options())
        try:
            self.cfg.save()
        except Exception:
            pass
        return self.options()

    def start(self, dry: bool = False, only: list[str] | None = None) -> dict[str, Any]:
        with self._lock:
            if self.running: return {"ok": False, "error": "引擎已在运行"}
            if not self.cfg.accounts: return {"ok": False, "error": "还没有配置账号"}
            picked = [a for a in self.cfg.accounts if a.get("username") in set(only)] if only is not None \
                else [a for a in self.cfg.accounts if a.get("enabled", True)]
            picked = picked or list(self.cfg.accounts)
            self._stop.clear(); self._pause.clear()
            self.dry, self.mode, self.error = dry, "running", ""
            self._provs.clear()
            self.accounts = [Account(username=a.get("username", ""), base_url=a.get("base_url", ""),
                                     platform=str(a.get("platform") or "yinghua"),
                                     school_id=int(a.get("school_id") or 0), password=a.get("password", ""),
                                     session=str(a.get("session") or ""), uid=str(a.get("uid") or ""),
                                     name=str(a.get("name") or "")) for a in picked]
            self.items, self.stats = [], Stats(started_at=now())
            self._pool = None if dry else ThreadPoolExecutor(max_workers=99, thread_name_prefix="mooc-step")
            self.bus.info(f"{'只读扫描' if dry else '加速执行'}启动 · 目标 {self._target*100:.0f}% · "
                          f"补报 {self._report:.0f}s · 并发 {self._conc} · 账号 {len(self.accounts)}", scope="引擎")
            workers = [threading.Thread(target=self._discover, args=(a,), daemon=True) for a in self.accounts]
            if not dry: workers.append(threading.Thread(target=self._scheduler, daemon=True, name="scheduler"))
            self._threads = []
            for t in workers:
                t.start(); self._threads.append(t)
            return {"ok": True}

    def pause(self) -> dict[str, Any]:
        if self.mode != "running": return {"ok": False, "error": "当前不在运行"}
        self._pause.set(); self.mode = "paused"
        self.bus.warn("已暂停：进行中的请求会收尾，之后不再发起新动作", scope="引擎")
        return {"ok": True}

    def resume(self) -> dict[str, Any]:
        if self.mode != "paused": return {"ok": False, "error": "当前没有暂停"}
        self._pause.clear(); self.mode = "running"
        self.bus.info("继续执行", scope="引擎")
        return {"ok": True}

    def stop(self, hard: bool = False) -> dict[str, Any]:
        with self._lock:
            if not self.running: return {"ok": False, "error": "引擎未运行"}
            self.mode = "stopping"; self._stop.set(); self._pause.clear()
        if hard:
            pool, self._pool = self._pool, None
            if pool is not None:
                try: pool.shutdown(wait=False, cancel_futures=True)
                except Exception: pass
        self._shutdown_pool(final_status="idle")
        self.bus.info("已停止" + ("（硬停）" if hard else "（软停）"), scope="引擎")
        return {"ok": True}

    def _shutdown_pool(self, final_status: str = "idle", join: bool = True) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            try: pool.shutdown(wait=True, cancel_futures=True)
            except Exception: pass
        if join:
            for t in list(self._threads):
                if t is not threading.current_thread(): t.join(timeout=5.0)
        with self._lock:
            self.mode = "idle"; self.stats.stopped_at = now()
            for a in self.accounts:
                if a.status in ("running", "logging", "paused"): a.status = final_status

    def _provider(self, acct: Account) -> Provider:
        key = f"{acct.platform}:{acct.username}"
        prov = self._provs.get(key)
        if prov is None:
            prov = self._provs[key] = make_provider(
                {"username": acct.username, "password": acct.password, "base_url": acct.base_url,
                 "platform": acct.platform, "school_id": acct.school_id,
                 "session": acct.session, "uid": acct.uid}, stop_event=self._stop)
            self._sync_fallback(prov)
        return prov

    # --- 学习通第二方案（StudyFlow 真实播放兜底）；英华等其它 provider 不进入 ---------
    def _sync_fallback(self, prov: Provider) -> None:
        if getattr(prov, "playback_fallback", False):
            prov.fallback_enabled = bool(getattr(self.cfg, "cx_fallback", True))
            prov.fallback_speed = float(getattr(self.cfg, "cx_fallback_rate", 8.0) or 8.0)

    def _fallback_available(self, acct: Account, node: Node, prov: Provider | None = None) -> bool:
        if acct.platform != "chaoxing" or not isinstance(node.raw, dict) or node.raw.get("is_audio"):
            return False
        prov = prov or self._provider(acct)
        if not getattr(prov, "playback_fallback", False) or not bool(getattr(self.cfg, "cx_fallback", True)):
            return False
        return node.fallback not in ("done", "running", "failed")

    def _run_fallback(self, acct: Account, course: Course, node: Node, prov: Provider, reason: str) -> bool:
        """第一方案被拦截：自动切到第二方案（真实浏览器 + StudyFlow 倍速守护）。"""
        if not self._fallback_available(acct, node, prov):
            return False
        self._sync_fallback(prov)
        node.fallback, node.via, node.state = "running", "studyflow", RUNNING
        node.next_at, node.finished_at = 0.0, 0.0
        node.msg = f"第一方案被拦截（{reason}），已自动切换第二方案：StudyFlow 倍速真实播放"
        self.bus.warn(node.msg, scope=acct.username, course=course.name, node=node.name)
        last_pct = [-10]

        def on_progress(info: dict[str, Any]) -> None:
            try:
                if info.get("event") == "captcha":
                    text = str(info.get("message") or "已识别并提交图形验证码")
                    node.msg = "第二方案 · " + text
                    self.bus.warn(node.msg, scope=acct.username, course=course.name, node=node.name)
                    return
                dur, pos, p = float(info.get("duration") or 0), float(info.get("time") or 0), float(info.get("progress") or 0)
                if dur > 0:
                    node.dur = int(round(dur))
                    node.credited = max(node.credited, int(min(pos, dur)))
                if p > 0:
                    node.p = max(node.p, min(p, 1.0))
                pct = int(max(0.0, min(1.0, p)) * 100)
                if pct >= last_pct[0] + 10:
                    last_pct[0] = pct
                    node.msg = f"第二方案真实播放中 {pct}%（{float(info.get('rate') or 0):g}×）"
                    self.bus.info(node.msg, scope=acct.username, course=course.name, node=node.name)
            except Exception:
                pass

        try:
            res = prov.fallback_play(node, on_progress)  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "confirmed": False, "reason": f"{type(e).__name__}: {e}"}
        if not isinstance(res, dict):
            res = {"ok": False, "confirmed": False, "reason": "第二方案返回异常"}
        if res.get("ok"):
            node.p = 1.0
            if node.dur:
                node.credited = node.dur
            node.fallback = "done"
            self._mark_done(acct, course, node, 1.0)
            node.msg = str(res.get("reason") or "第二方案已完成")
            self.bus.success("第二方案完成：" + node.msg, scope=acct.username, course=course.name, node=node.name)
            return True
        why = str(res.get("reason") or "未知原因")
        if self._stop.is_set() or why == "已停止":
            node.state, node.fallback, node.via, node.next_at = IDLE, "", "", 0.0
            node.msg = "第二方案已停止"
            return False
        node.state, node.fallback, node.via = FAILED, "failed", "studyflow"
        node.next_at, node.finished_at = float("inf"), now()
        node.msg = "第二方案失败：" + why
        self.bus.error(node.msg, scope=acct.username, course=course.name, node=node.name)
        return False

    def _discover(self, acct: Account) -> None:
        backoff = 5.0
        while not self._stop.is_set():
            acct.status, acct.error = "logging", ""
            self.bus.info("登录中…", scope=acct.username)
            try:
                prov = self._provider(acct)
                if not getattr(prov, "logged_in", False): prov.login()
                acct.login_at, acct.status = now(), "running"
                self.bus.success("登录成功", scope=acct.username)
                return self._load_courses(acct, prov)
            except AuthFailed as e:
                acct.status, acct.error = "error", f"登录被拒: {e}"
                return self.bus.error(f"登录失败：{e}", scope=acct.username)
            except Exception as e:  # noqa: BLE001
                acct.status, acct.error = "error", str(e)
                self.bus.error(f"{e}", scope=acct.username)
                if self.dry or self._stop.is_set(): return
                self.bus.warn(f"{backoff:.0f} 秒后重试登录", scope=acct.username)
                if self._stop.wait(backoff): return
                backoff = min(backoff * 2, 120.0)

    def _load_courses(self, acct: Account, prov: Provider) -> None:
        raw_courses = prov.courses()
        self.bus.info(f"在学课程 {len(raw_courses)} 门", scope=acct.username)
        entries: list[tuple[Course, bool]] = []
        for raw in raw_courses:
            course, finished = course_from_raw(raw)
            if course is not None:
                entries.append((course, finished))
        # 先把课程名单挂到快照里（loaded=False），界面立刻能看到全部课程名
        with self._lock:
            acct.courses.extend(c for c, _ in entries)

        def worker(course: Course, finished: bool) -> None:
            try:
                nodes = build_nodes(prov, course, finished)
                protected = [n for n in nodes if n.state != DONE and n.raw.get("protected")]
                queued_fallback = 0
                if protected:
                    for n in protected:
                        if (not self.dry and acct.platform == "chaoxing" and getattr(prov, "playback_fallback", False)
                                and bool(getattr(self.cfg, "cx_fallback", True)) and not n.raw.get("is_audio")):
                            n.fallback = "queued"
                            n.msg = "第一方案不支持防快进视频（ff_1），已排队第二方案：StudyFlow 倍速真实播放"
                            queued_fallback += 1
                            continue
                        n.state, n.msg, n.finished_at = (
                            FAILED, "防快进视频，当前协议无法加速，需真实播放/官方客户端", now())
                with self._lock:
                    course.nodes = nodes
                    course.loaded = True
                    self.items.extend((acct, course, n) for n in nodes)
                tag = (f"已完成，{len(nodes)} 节跳过" if finished
                       else f"{len(nodes)} 节，进度 {course.progress*100:.0f}%")
                if protected:
                    if queued_fallback == len(protected):
                        tag += f"；防快进 {queued_fallback} 节转第二方案真实播放"
                    elif queued_fallback:
                        tag += f"；防快进 {queued_fallback} 节转第二方案，{len(protected) - queued_fallback} 节跳过"
                    else:
                        tag += f"；防快进 {len(protected)} 节已跳过"
                self.bus.info(f"《{course.name}》{tag}", scope=acct.username)
            except (Transport, ProviderError) as e:
                with self._lock:
                    course.error, course.loaded = str(e), True
                self.bus.warn(f"《{course.name}》任务点拉取失败：{e}", scope=acct.username)
            except Exception as e:  # noqa: BLE001
                with self._lock:
                    course.error, course.loaded = f"{type(e).__name__}: {e}", True
                self.bus.warn(f"《{course.name}》任务点拉取失败：{course.error}", scope=acct.username)

        if entries:
            with ThreadPoolExecutor(max_workers=min(6, len(entries)),
                                    thread_name_prefix="discover") as ex:
                futs = [ex.submit(worker, c, f) for c, f in entries]
                for fut in futs:
                    fut.result()
        with self._lock:
            self.stats.credit_baseline = sum(n.estimate() for _, _, n in self.items)
            self.stats.nodes_total = sum(len(c.nodes) for c in acct.courses)
            pending = sum(n.state not in (DONE, FAILED) for c in acct.courses for n in c.nodes)
            skipped = sum(n.state == FAILED for c in acct.courses for n in c.nodes)
        if self.dry:
            self._report_plan(acct, [c for c, _ in entries])
            with self._lock:
                if all(a.status in ("idle", "error", "done") for a in self.accounts):
                    self.stats.stopped_at = now(); self._stop.set(); self.mode = "idle"
                    self.stats.credit_baseline = sum(n.estimate() for _, _, n in self.items)
            return
        if pending == 0:
            acct.status = "done"
            self.bus.success("全部课程已完成" if skipped == 0
                             else f"可推进节点已完成，另有 {skipped} 节防快进视频需真实播放",
                             scope=acct.username)
        else:
            extra = f"，跳过防快进 {skipped} 节" if skipped else ""
            self.bus.info(f"待处理节点 {pending} 个{extra}，开始推进", scope=acct.username)

    def _report_plan(self, acct: Account, courses: list[Course]) -> None:
        for c in courses:
            left = sum(n.state != DONE for n in c.nodes)
            self.bus.info(f"《{c.name}》待学 {left} 节 / 共 {len(c.nodes)} 节，"
                          f"1:1 口径还需 {c.remain_seconds(self._target)/60:.1f} 分钟", scope=acct.username)
        acct.status = "idle"

    def _acct_cap(self, acct: Account) -> int:
        """burst 类平台单账号并发封顶（provider 建议值），realtime 用全局并发。"""
        cls = REGISTRY.get(acct.platform)
        if cls is not None and cls.pace_mode == "burst":
            return max(1, min(self._conc, cls.concurrency_default))
        return self._conc

    def _scheduler(self) -> None:
        self.bus.info("调度器就绪", scope="引擎")
        while not self._stop.is_set():
            try:
                if self._pause.is_set(): self._stop.wait(0.2); continue
                ts, pool = now(), self._pool
                if pool is None: break
                with self._lock: items = list(self.items)
                inflight, dispatched = sum(n.in_flight for _, _, n in items), 0
                per_acct: dict[str, int] = {}
                for acct, _, node in items:
                    if node.in_flight:
                        per_acct[acct.username] = per_acct.get(acct.username, 0) + 1
                for acct, course, node in items:
                    if self._stop.is_set() or inflight >= self._conc: break
                    if node.state in (DONE, FAILED) or node.in_flight or ts < node.next_at: continue
                    cap = self._acct_cap(acct)
                    if per_acct.get(acct.username, 0) >= cap: continue
                    node.in_flight = True; inflight += 1
                    per_acct[acct.username] = per_acct.get(acct.username, 0) + 1
                    pool.submit(self._step, acct, course, node); dispatched += 1
                if dispatched == 0: self._check_finished()
                self._stop.wait(self._poll)
            except Exception as e:  # noqa: BLE001
                self.bus.error(f"调度异常：{e}", scope="引擎"); self._stop.wait(1.0)
        self.bus.info("调度器退出", scope="引擎")

    def _check_finished(self) -> None:
        with self._lock:
            if any(n.state not in (DONE, FAILED) for _, _, n in self.items) \
                    or any(a.status in ("logging", "running") for a in self.accounts) or self.mode != "running":
                return
            self.mode = "stopping"; self._stop.set()
        self.bus.success("所有节点已到收线阈值，引擎收工", scope="引擎")
        threading.Thread(target=self._shutdown_pool, kwargs={"final_status": "done"}, daemon=True).start()

    def _mark_locked(self, node: Node, ts: float) -> None:
        node.locks += 1; node.state, node.msg = LOCKED, "未解锁"
        node.next_at = ts + lock_delay(node.locks)

    def _on_locked(self, acct: Account, course: Course, node: Node, prov: Provider, err: Locked,
                   ts: float, announce: bool = False) -> None:
        msg = str(err or "未解锁")
        if self._fallback_available(acct, node, prov) and any(k in msg for k in ("拿不到 dtoken", "状态异常")):
            self.bus.warn(f"第一方案被拦截（{msg}），自动切换第二方案", scope=acct.username,
                          course=course.name, node=node.name)
            self._run_fallback(acct, course, node, prov, msg)
            return
        first = node.locks == 0
        self._mark_locked(node, ts)
        if announce and first:
            self.bus.info(f"《{course.name}》{node.name} 未解锁，转入退避",
                          scope=acct.username, course=course.name, node=node.name)

    def _step(self, acct: Account, course: Course, node: Node) -> None:
        prov, ts = self._provider(acct), now()
        burst = prov.pace_mode == "burst"
        gap = (max(prov.report_default, 0.2) if burst else 0.0) or self._report
        where = {"scope": acct.username, "course": course.name, "node": node.name}
        ref = NodeRef(id=node.id, name=node.name, chapter=node.chapter, dur=node.dur, raw=node.raw)
        try:
            batch_delay = float(getattr(prov, "batch_delay", 0.0) or 0.0)
            if batch_delay:
                if node.raw.get("protected"):
                    if self._fallback_available(acct, node, prov):
                        self._run_fallback(acct, course, node, prov, "防快进视频 ff_1：第一方案协议上报不通过")
                        return
                    node.state, node.msg, node.finished_at = (
                        FAILED, "防快进视频，当前协议无法加速，需真实播放/官方客户端", now())
                    self.bus.warn(f"《{course.name}》{node.name} 是防快进视频，已跳过", **where)
                    return
                if node.state in (IDLE, LOCKED) or not node.opened_at:
                    try:
                        prog = prov.inspect(ref)
                    except Locked as e:
                        self._on_locked(acct, course, node, prov, e, ts, announce=True)
                        return
                    node.raw.update(ref.raw)
                    node.p = prog.p
                    if prog.dur: node.dur = prog.dur
                    if prog.done: return self._mark_done(acct, course, node, max(prog.p, node.p))
                    if not node.dur:
                        return self._fail(acct, course, node, "平台未返回视频时长")
                    base = int(node.dur * prog.p)
                    sid = prov.open(ref, base)
                    node.state, node.sid, node.origin = OPENING, sid or node.sid, base
                    node.credited = max(node.credited, base)
                    node.opened_at, node.next_at = ts, ts + batch_delay
                    node.finish_checks, node.msg = 0, ""
                    self.bus.emit("debug", f"开表 dur={node.dur}s 起点={base}s · {batch_delay:.0f}s 后一次收线", **where)
                    return
                node.state = RUNNING
                res = prov.report(ref, node.sid, node.dur)
                node.raw.update(ref.raw)
                if res.code != 0:
                    if self._fallback_available(acct, node, prov):
                        self._run_fallback(acct, course, node, prov, f"协议上报被拒：{res.msg or '未知响应'}")
                        return
                    return self._fail(acct, course, node, res.msg or "上报被拒")
                node.sid, node.credited, node.msg = res.sid or node.sid, max(node.credited, node.dur), res.msg
                if res.done:
                    return self._mark_done(acct, course, node, 1.0)
                node.finish_checks += 1
                if node.finish_checks >= 3:
                    if self._fallback_available(acct, node, prov):
                        self._run_fallback(acct, course, node, prov,
                                           f"满时长上报未返回 isPassed：{res.msg or '平台未判定完成'}")
                        return
                    return self._fail(acct, course, node, f"满时长上报未返回 isPassed：{res.msg or '平台未判定完成'}")
                node.next_at = ts + batch_delay
                self.bus.warn(f"未收线，{batch_delay:.0f} 秒后再报一次", **where)
                return

            if node.state in (IDLE, LOCKED) or not node.opened_at:
                try:
                    prog = prov.inspect(ref)
                except Locked as e:
                    self._on_locked(acct, course, node, prov, e, ts, announce=True)
                    return
                node.raw.update(ref.raw)
                node.p = prog.p
                if prog.dur: node.dur = prog.dur
                reached = prog.done or (not burst and prog.p >= self._target)
                if reached:
                    return self._mark_done(acct, course, node, max(prog.p, node.p))
                base = int(node.dur * prog.p) if node.dur else 0
                sid = prov.open(ref, base)
                node.state, node.sid, node.origin = OPENING, sid or node.sid, base
                node.credited = max(node.credited, base)
                node.opened_at, node.next_at = ts, ts + gap
                node.finish_checks, node.msg = 0, ""
                self.bus.emit("debug", f"开表 dur={node.dur}s 起点={base}s", **where)
                return

            if burst:
                ceiling = (node.dur + 3) if node.dur else 0
                step = max(int((node.dur or 180) / 6), 15)
                want = node.credited + step
                if ceiling: want = min(want, ceiling)
            else:
                elapsed = ts - node.opened_at
                want = int(min(node.origin + elapsed, node.dur) if node.dur else node.origin + elapsed)

            verify_sec = node.dur if burst else (int(node.dur * self._target) if node.dur else 0)
            if want > node.credited:
                res = prov.report(ref, node.sid, want)
                node.raw.update(ref.raw)
                if res.code != 0:
                    return self._fail(acct, course, node, res.msg or "上报被拒")
                node.sid, node.credited, node.msg = res.sid or node.sid, want, res.msg
                if res.done: return self._mark_done(acct, course, node, 1.0)
            node.state = RUNNING
            near_target = bool(verify_sec) and want >= verify_sec - 1
            past_end = (not burst) and bool(node.dur) and (ts - node.opened_at) > node.dur * 1.5 + 300
            if not node.dur or near_target or past_end:
                try:
                    prog = prov.inspect(ref)
                except Locked as e:
                    self._on_locked(acct, course, node, prov, e, ts)
                    return
                node.raw.update(ref.raw)
                node.p = prog.p
                reached = prog.done or (not burst and prog.p >= self._target)
                if reached:
                    return self._mark_done(acct, course, node, prog.p)
                if past_end and not near_target:
                    if self._fallback_available(acct, node, prov):
                        self._run_fallback(acct, course, node, prov, "服务端未确认完成，可能被限速")
                        return
                    return self._fail(acct, course, node, "服务端未确认完成，可能被限速")
                if near_target:
                    node.finish_checks += 1
                    if burst and node.finish_checks >= 8:
                        if self._fallback_available(acct, node, prov):
                            self._run_fallback(acct, course, node, prov, "上报到满时长仍未收到 isPassed")
                            return
                        return self._fail(acct, course, node, "上报到满时长仍未收到 isPassed")
                    node.next_at = ts + min(2.0 * (2 ** min(node.finish_checks - 1, 3)), 15.0)
                    return
            node.next_at = ts + gap
        except Locked as e:
            self._on_locked(acct, course, node, prov, e, ts)
        except CaptchaRequired as e:
            node.state, node.fallback, node.finished_at, node.next_at = FAILED, "captcha_skipped", now(), float("inf")
            node.msg = f"人机验证已跳过：{e}"
            self.bus.warn(f"《{course.name}》{node.name} {node.msg}", scope=acct.username, course=course.name, node=node.name)
        except (Transport, ProviderError) as e:
            self._fail(acct, course, node, str(e))
        except Exception as e:  # noqa: BLE001
            self._fail(acct, course, node, f"{type(e).__name__}: {e}")
        finally:
            node.in_flight = False

    def _mark_done(self, acct: Account, course: Course, node: Node, p: float) -> None:
        node.state, node.p = DONE, max(p, node.p)
        node.credited, node.finished_at, node.msg = max(node.credited, node.estimate()), now(), ""
        wake = now() + 2.0
        with self._lock:
            for _, c2, n2 in self.items:
                if c2.id == course.id and n2.state == LOCKED:
                    n2.locks = 0; n2.next_at = min(n2.next_at, wake)
        left = sum(n.state not in (DONE, FAILED) for n in course.nodes)
        with self._lock:
            if acct.status == "running" and not any(
                    n.state not in (DONE, FAILED) for a2, _, n in self.items if a2 is acct):
                acct.status = "done"
        self.bus.success(f"收线 {p*100:.0f}%" + (f" · 剩 {left} 节" if left else "，本课全部完成"),
                         scope=acct.username, course=course.name, node=node.name)

    def _fail(self, acct: Account, course: Course, node: Node, msg: str) -> None:
        node.fails, node.msg = node.fails + 1, msg
        if self._fallback_available(acct, node):
            blocked = any(k in msg for k in ("HTTP 403", "HTTP 401", "状态异常", "isPassed", "上报被拒", "风控"))
            if node.fails >= MAX_FAILS or blocked:
                self.bus.warn(f"第一方案失败（{msg}），自动切换第二方案", scope=acct.username,
                              course=course.name, node=node.name)
                self._run_fallback(acct, course, node, self._provider(acct), msg)
                return
        if node.fails >= MAX_FAILS:
            node.state, node.next_at = FAILED, float("inf")
            return self.bus.error(f"连续失败 {node.fails} 次，放弃：{msg}",
                                  scope=acct.username, course=course.name, node=node.name)
        node.next_at = now() + min(5.0 * node.fails, 60.0)
        self.bus.warn(f"第 {node.fails} 次失败：{msg}", scope=acct.username, course=course.name, node=node.name)

    def retry_node(self, node_id: int) -> dict[str, Any]:
        with self._lock:
            for acct, course, node in self.items:
                if node.id == node_id:
                    node.state, node.fails, node.locks, node.next_at, node.msg = IDLE, 0, 0, 0.0, ""
                    node.fallback, node.via, node.finished_at = "", "", 0.0
                    self.bus.info("手动重试", scope=acct.username, course=course.name, node=node.name)
                    return {"ok": True}
        return {"ok": False, "error": "未找到节点"}

    def skip_course(self, course_id: int) -> dict[str, Any]:
        with self._lock:
            hit = False
            for _, course, node in self.items:
                if course.id == course_id and node.state != DONE:
                    node.state, node.next_at, hit = DONE, float("inf"), True
            if hit: self.bus.warn(f"课程 {course_id} 已手动跳过", scope="引擎")
        return {"ok": hit}

    def snapshot(self) -> dict[str, Any]:
        ts = now()
        with self._lock:
            accounts = [a.to_dict(self._target, ts) for a in self.accounts]
            nodes = [n for _, _, n in self.items]
            s = self.stats
            s.nodes_total = len(nodes)
            s.nodes_done = sum(n.state == DONE for n in nodes)
            s.nodes_running = sum(n.state in (RUNNING, OPENING) for n in nodes)
            s.nodes_locked = sum(n.state == LOCKED for n in nodes)
            s.nodes_failed = sum(n.state == FAILED for n in nodes)
            credit = sum(n.estimate() for n in nodes)
            s.credit_baseline = s.credit_baseline or credit
            stats = s.to_dict(credit, ts)
            eta_lo = eta_hi = 0
            remain = need = have = 0.0
            for a in self.accounts:
                for c in a.courses:
                    lo, hi, _ = c.eta(self._target, ts)
                    eta_lo, eta_hi = max(eta_lo, lo), max(eta_hi, hi)
                    for n in c.nodes:
                        if n.dur:
                            need += n.dur * self._target
                            have += min(n.estimate(ts), n.dur * self._target)
                            remain += n.remain_seconds(self._target, ts)
        return {"ts": round(ts, 3),
                "engine": {"mode": self.mode, "dry": self.dry, "running": self.running,
                           "paused": self.mode == "paused", "error": self.error, **self.options()},
                "stats": stats,
                "eta": {"lo": int(eta_lo), "hi": int(eta_hi), "remain": int(remain),
                        "finish_at": round(ts + eta_lo, 3) if eta_lo else 0,
                        "progress": round(have / need, 4) if need else 0.0},
                "accounts": accounts}
