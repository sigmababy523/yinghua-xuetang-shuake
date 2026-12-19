# -*- coding: utf-8 -*-
"""学习通第二方案：协议上报被拦截时，用真实浏览器 + StudyFlow 倍速守护播放。

只在学习通账号上使用。真实播放和学习通页面自己的心跳负责计时，本模块不伪造
playingTime / isPassed；最终是否完成以服务端刷新后的任务点状态为准。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import time
from typing import Any, Callable

from ..store import PROFILE_DIR
from ..captcha import get_captcha_ocr
from .captcha_browser import BrowserCaptchaAssistant

# StudyFlow 0.2.0 guard.js 的主世界守护逻辑（原样内嵌，便于 PyInstaller 单文件打包）。
# 高于 2x 时页面脚本读取 playbackRate/defaultPlaybackRate 得到 1，站点自己的回写与 pause 被忽略。
GUARD_JS = r"""
(()=>{
  'use strict';
  const proto=HTMLMediaElement.prototype;
  const pd=Object.getOwnPropertyDescriptor(proto,'playbackRate');
  const dd=Object.getOwnPropertyDescriptor(proto,'defaultPlaybackRate');
  const nativePause=proto.pause;
  if(!pd||!pd.get||!pd.set||!dd||!dd.get||!dd.set)return;
  const lock=()=>{
    try{
      const el=document.documentElement;
      const v=el?+el.getAttribute('data-studyflow-rate'):0;
      return v>2&&v<=16?v:0;
    }catch{return 0;}
  };
  const isVideo=el=>el instanceof HTMLVideoElement;
  Object.defineProperty(proto,'playbackRate',{
    configurable:true,enumerable:pd.enumerable,
    get(){const actual=pd.get.call(this);return lock()&&isVideo(this)?1:actual;},
    set(value){if(lock()&&isVideo(this))return;pd.set.call(this,value);},
  });
  Object.defineProperty(proto,'defaultPlaybackRate',{
    configurable:true,enumerable:dd.enumerable,
    get(){const actual=dd.get.call(this);return lock()&&isVideo(this)?1:actual;},
    set(value){if(lock()&&isVideo(this))return;dd.set.call(this,value);},
  });
  Object.defineProperty(proto,'pause',{
    configurable:true,writable:true,enumerable:true,
    value:function(){if(lock()&&isVideo(this)&&!this.ended)return;return nativePause.call(this);},
  });
})();
"""

_VISIBLE_JS = """() => [...document.querySelectorAll('video')].filter(v =>
    v.getClientRects().length && getComputedStyle(v).visibility !== 'hidden')"""

_SETUP_JS = """({index, rate}) => {
  const list = [...document.querySelectorAll('video')].filter(v =>
    v.getClientRects().length && getComputedStyle(v).visibility !== 'hidden');
  const v = list[index];
  if (!v) return {ok: false, why: 'video-missing'};
  try {
    const el = document.documentElement;
    if (el) el.removeAttribute('data-studyflow-rate');
    v.defaultPlaybackRate = rate;
    v.playbackRate = rate;
    if (rate > 2 && el) el.setAttribute('data-studyflow-rate', String(rate));
    window.__studyflowFallbackVideo = v;
    return {ok: true, duration: Number.isFinite(v.duration) ? v.duration : 0,
            readyState: v.readyState,
            src: String(v.currentSrc || v.src || '').slice(-120)};
  } catch (e) { return {ok: false, why: String(e && e.message || e)}; }
}"""

_START_JS = """async () => {
  const v = window.__studyflowFallbackVideo;
  if (!v) return {ok: false, why: 'video-missing'};
  try { await v.play(); return {ok: true, paused: v.paused}; }
  catch (e) { return {ok: false, why: String(e && e.name || '') + ': ' + String(e && e.message || e)}; }
}"""

_READ_JS = """() => {
  const v = window.__studyflowFallbackVideo;
  if (!v) return null;
  return {ended: !!v.ended, paused: !!v.paused, currentTime: Number(v.currentTime) || 0,
          duration: Number.isFinite(v.duration) ? v.duration : 0, readyState: v.readyState,
          networkState: v.networkState, rate: (() => { try { return v.playbackRate; } catch (e) { return -1; } })(),
          error: v.error ? (v.error.code + ':' + v.error.message) : null};
}"""

_REASSERT_JS = """(rate) => {
  const v = window.__studyflowFallbackVideo;
  if (!v) return false;
  const el = document.documentElement;
  try {
    if (el) el.removeAttribute('data-studyflow-rate');
    if (Math.abs(v.defaultPlaybackRate - rate) > 1e-6) v.defaultPlaybackRate = rate;
    if (Math.abs(v.playbackRate - rate) > 1e-6) v.playbackRate = rate;
    if (rate > 2 && el) el.setAttribute('data-studyflow-rate', String(rate));
    return true;
  } catch (e) { return false; }
}"""

_CLEANUP_JS = """() => {
  const v = window.__studyflowFallbackVideo;
  const el = document.documentElement;
  if (el) el.removeAttribute('data-studyflow-rate');
  if (v) {
    try { if (!v.ended) v.pause(); } catch (e) {}
    try { v.defaultPlaybackRate = 1; v.playbackRate = 1; } catch (e) {}
  }
  return true;
}"""


def find_edge() -> str:
    """返回本机 Microsoft Edge 可执行文件；第二方案复用系统 Edge，不额外下载浏览器。"""
    env = os.environ.get("STUDYFLOW_EDGE", "").strip('" ')
    candidates = [env] if env else []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.environ.get("LOCALAPPDATA")):
        if base:
            candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    for name in ("msedge", "microsoft-edge"):
        hit = shutil.which(name)
        if hit:
            candidates.append(hit)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


def _locate(page: Any, ordinal: int) -> tuple[Any, int] | None:
    """按 iframe 树顺序找到第 ordinal 个可见 <video>，与 StudyFlow 插件选片顺序一致。"""
    left = max(0, int(ordinal))
    for frame in page.frames:
        try:
            count = int(frame.evaluate(f"() => ({_VISIBLE_JS})().length"))
        except Exception:
            continue
        if left < count:
            return frame, left
        left -= count
    return None


def _add_cookies(ctx: Any, cookies: dict[str, Any]) -> list[str]:
    skipped: list[str] = []
    for name, value in (cookies or {}).items():
        if not name or value is None:
            continue
        try:
            ctx.add_cookies([{"name": str(name), "value": str(value),
                              "domain": ".chaoxing.com", "path": "/", "secure": True}])
        except Exception:
            skipped.append(str(name))
    return skipped


def run_playback_fallback(provider: Any, node: Any, *, on_progress: Callable[[dict[str, Any]], None] | None = None,
                          stop_event: Any = None, headless: bool = False) -> dict[str, Any]:
    """用真实 Edge 播放节点对应视频。返回 {ok, confirmed, reason, ...}；不抛异常给调度线程。"""
    started = time.monotonic()
    raw = dict(getattr(node, "raw", {}) or {})
    if not provider.playback_url(node):
        return {"ok": False, "confirmed": False, "reason": "缺少可打开的学习通章节地址"}
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # 新依赖未安装时给出明确原因
        return {"ok": False, "confirmed": False,
                "reason": f"第二方案缺少 playwright 依赖（pip install playwright）: {e}"}
    edge = find_edge()
    if not edge:
        return {"ok": False, "confirmed": False, "reason": "本机未找到 Microsoft Edge，无法启动第二方案"}
    rate = float(getattr(provider, "fallback_speed", 8.0) or 8.0)
    rate = min(8.0, max(1.0, rate))
    url = provider.playback_url(node)
    ordinal = int(raw.get("seq") or 0)
    duration_hint = float(getattr(node, "dur", 0) or 0)
    account_key = str(getattr(provider, "user_id", "") or getattr(provider, "username", "") or "default")
    profile = os.path.join(PROFILE_DIR, "studyflow-fallback", hashlib.sha1(account_key.encode("utf-8")).hexdigest()[:12])
    os.makedirs(profile, exist_ok=True)
    stopped = lambda: bool(stop_event is not None and stop_event.is_set())
    if stopped():
        return {"ok": False, "confirmed": False, "reason": "已停止"}
    args = ["--autoplay-policy=no-user-gesture-required", "--no-first-run",
            "--disable-features=msEdgeSidebarV2", "--disable-session-crashed-bubble"]
    result: dict[str, Any] = {"ok": False, "confirmed": False, "reason": "第二方案未开始",
                              "speed": rate, "watched": 0.0, "duration": duration_hint,
                              "captcha_attempts": 0, "captcha_solved": 0}
    with sync_playwright() as pw:
        ctx = None
        page = None
        try:
            ctx = pw.chromium.launch_persistent_context(profile, executable_path=edge,
                                                        headless=bool(headless), args=args,
                                                        viewport={"width": 1280, "height": 860})
            ctx.add_init_script(GUARD_JS)
            _add_cookies(ctx, getattr(provider, "_browser_cookies", lambda: {})() or {})
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            _captcha_logger = (lambda msg: on_progress({"event": "captcha", "message": msg})) if on_progress else None
            captcha = BrowserCaptchaAssistant(get_captcha_ocr(), logger=_captcha_logger)
            # 等待可见 <video> 出现（页面脚本/iframe 懒加载）
            found = None
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline and not stopped():
                captcha.tick(page)
                found = _locate(page, ordinal)
                if found:
                    break
                page.wait_for_timeout(400)
            if not found:
                title = ""
                try:
                    title = page.title()
                except Exception:
                    pass
                result["reason"] = f"回退页面未找到第 {ordinal + 1} 个可见视频（当前页面：{title[:40]}）"
                return result
            frame, local_index = found
            setup = frame.evaluate(_SETUP_JS, {"index": local_index, "rate": rate})
            if not setup or not setup.get("ok"):
                result["reason"] = f"视频初始化失败：{(setup or {}).get('why', 'unknown')}"
                return result
            if setup.get("duration"):
                duration_hint = float(setup["duration"])
            # 等元数据，最多 20 秒
            meta_deadline = time.monotonic() + 20.0
            while time.monotonic() < meta_deadline and not stopped():
                captcha.tick(page)
                st0 = frame.evaluate(_READ_JS)
                if st0 and (st0.get("readyState", 0) >= 1 or st0.get("duration", 0) > 0):
                    if st0.get("duration", 0) > 0:
                        duration_hint = float(st0["duration"])
                    break
                page.wait_for_timeout(300)
            start = frame.evaluate(_START_JS)
            if not start or not start.get("ok"):
                result["reason"] = f"浏览器拒绝播放：{(start or {}).get('why', 'unknown')}"
                return result
            play_started_at = time.monotonic()
            # 以真实时长/倍速估算超时，并留出缓冲和站点慢响应余量
            base_time = duration_hint / max(rate, 0.25) if duration_hint > 0 else 600.0
            timeout = max(90.0, base_time * 3.0 + 60.0)
            hard_deadline = time.monotonic() + min(timeout, 3600.0)
            last_pos = -1.0
            last_progress_at = time.monotonic()
            last_reassert = 0.0
            completed = False
            stalled_reason = ""
            while time.monotonic() < hard_deadline and not stopped():
                page.wait_for_timeout(500)
                captcha.tick(page)
                if time.monotonic() - last_reassert >= 0.8:
                    try:
                        frame.evaluate(_REASSERT_JS, rate)
                    except Exception:
                        pass
                    last_reassert = time.monotonic()
                try:
                    st = frame.evaluate(_READ_JS)
                except Exception as e:
                    stalled_reason = f"读取播放状态失败：{e}"
                    break
                if not st:
                    stalled_reason = "视频元素丢失"
                    break
                dur = float(st.get("duration") or duration_hint or 0.0)
                pos = float(st.get("currentTime") or 0.0)
                result["watched"] = pos
                if dur > 0:
                    result["duration"] = dur
                if on_progress:
                    try:
                        on_progress({"time": pos, "duration": dur,
                                     "progress": (pos / dur) if dur > 0 else 0.0, "rate": rate})
                    except Exception:
                        pass
                if st.get("ended"):
                    completed = True
                    break
                if st.get("error"):
                    stalled_reason = f"视频播放错误：{st['error']}"
                    break
                if pos > last_pos + 0.001:
                    last_pos, last_progress_at = pos, time.monotonic()
                elif time.monotonic() - last_progress_at > 45.0:
                    stalled_reason = "视频超过 45 秒没有进度（可能被站点拦截、网络中断或需要人机验证）"
                    break
            try:
                frame.evaluate(_CLEANUP_JS)
            except Exception:
                pass
            result["captcha_attempts"], result["captcha_solved"] = captcha.attempts, captcha.solved
            result["playback_wall"] = round(time.monotonic() - play_started_at, 2)
            if stopped():
                result["reason"] = "已停止"
                return result
            if not completed:
                result["reason"] = stalled_reason or "视频在超时时间内未播放完成"
                return result
            result["watched"] = max(float(result.get("watched", 0.0)), float(result.get("duration", 0.0)))
            # 真实播放结束后，以协议账号刷新服务端任务点；不篡改 isPassed
            confirmed = False
            confirm_wait = float(getattr(provider, "fallback_confirm_wait", 30.0) or 30.0)
            confirm_deadline = time.monotonic() + max(0.0, confirm_wait)
            while True:
                try:
                    if provider.fallback_confirmed(node):
                        confirmed = True
                        break
                except Exception:
                    pass
                if stopped() or time.monotonic() >= confirm_deadline:
                    break
                page.wait_for_timeout(1500)
            result["confirmed"] = confirmed
            if confirmed:
                result["ok"] = True
                result["reason"] = f"真实播放完成（{rate:g}×），服务端已确认任务点通过"
            else:
                result["reason"] = (f"视频已真实播放到结尾（{rate:g}×，约 {result.get('watched', 0):.0f} 秒），"
                                    "但服务端未确认通过；可能被防快进/风控拦截或站点尚未刷新")
            return result
        except Exception as e:
            result["reason"] = f"第二方案浏览器异常：{type(e).__name__}: {str(e)[:220]}"
            return result
        finally:
            try:
                if page is not None and not page.is_closed():
                    page.close()
            except Exception:
                pass
            try:
                if ctx is not None:
                    ctx.close()
            except Exception:
                pass
            result["elapsed"] = round(time.monotonic() - started, 2)
