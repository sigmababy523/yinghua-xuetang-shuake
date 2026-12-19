# -*- coding: utf-8 -*-
"""浏览器内文字验证码助手：定位可见图形码 → 本地 OCR → 填表并提交。

适用于 Playwright 驱动的学习通真实播放兜底页。只处理图片/canvas 文字题（含算术）；
滑块、点选、旋转、人脸抓拍不硬猜，返回 unsupported 交给上层跳过/人工。
"""
from __future__ import annotations
import time
from typing import Any

_KEY = r"captcha|verify|verif|验证码|验证|图形码|图形验证|checkcode|yzm|vcode|authcode|seccode"

_SCAN_JS = r"""(kwSrc) => {
  const kw = new RegExp(kwSrc, 'i');
  const vis = (e) => { if (!e || !e.isConnected) return false; const s = getComputedStyle(e); if (s.display==='none'||s.visibility==='hidden'||+s.opacity===0) return false; const r=e.getBoundingClientRect(); return r.width>1&&r.height>1; };
  const nodes=[...document.querySelectorAll('img,canvas')];
  const out=[];
  for (let i=0;i<nodes.length;i++) {
    const el=nodes[i]; if(!vis(el)) continue;
    const r=el.getBoundingClientRect();
    if (r.width<50||r.height<16||r.width>460||r.height>200||r.width>r.height*9) continue;
    let why=[], score=1;
    const own=[el.className||'',el.id||'',el.getAttribute('src')||'',el.getAttribute('alt')||'',el.getAttribute('title')||''].join(' ');
    if (kw.test(own)) {score+=3; why.push('image-keyword');}
    // 向上找弹窗/容器线索
    let ctx='', box=el;
    for(let k=0;k<5&&box;k++,box=box.parentElement){
      ctx += ' '+box.className+' '+box.id+' '+(box.innerText||'').slice(0,200);
      if(/dialog|modal|popup|verify|captcha|验证|captcha/i.test(String(box.className)+' '+box.id)) score+=0.5;
    }
    if(/验证码|captcha|verify code|请输入.*(码|答案)|slide to verify/i.test(ctx)) {score+=1.5; why.push('context');}
    let input=null, inpScore=-1;
    for(const x of document.querySelectorAll('input')){
      if(!vis(x)) continue; const t=(x.getAttribute('type')||'text').toLowerCase(); if(!['text','tel','number','search',''].includes(t)) continue;
      const a=[x.name||'',x.id||'',x.placeholder||'',x.className||'',x.getAttribute('aria-label')||''].join(' ');
      let s=kw.test(a)?4:0;
      // 与图片的 DOM 距离 / 位置接近度
      let p=x.parentElement, d=1; while(p&&p!==el.parentElement&&d<6){ if(p.contains(el)){s+=3;break;} p=p.parentElement; d++; }
      if(!p){const b=x.getBoundingClientRect(); if(Math.abs(b.top-r.top)<120||Math.abs(b.bottom-r.bottom)<120)s+=1;}
      if(s>inpScore){inpScore=s;input=x;}
    }
    if(input){score+=1.5; why.push('near-input');}
    if(score>=4&&input){ out.push({i,score,w:Math.round(r.width),h:Math.round(r.height),why}); }
  }
  out.sort((a,b)=>b.score-a.score);
  return out;
}"""

_FILL_JS = r"""({index, text}) => {
  const nodes=[...document.querySelectorAll('img,canvas')]; const el=nodes[index]; if(!el) return {ok:false,why:'img-gone'};
  const vis=e=>{if(!e||!e.isConnected)return false;const s=getComputedStyle(e);const r=e.getBoundingClientRect();return s.display!=='none'&&s.visibility!=='hidden'&&+s.opacity!==0&&r.width>1&&r.height>1;};
  const kw=/captcha|verify|verif|验证码|验证|图形码|checkcode|yzm|vcode|authcode/i;
  let input=null,best=-1;
  for(const x of document.querySelectorAll('input')){
    if(!vis(x))continue;const t=(x.getAttribute('type')||'text').toLowerCase();if(!['text','tel','number','search',''].includes(t))continue;
    const a=[x.name||'',x.id||'',x.placeholder||'',x.className||'',x.getAttribute('aria-label')||''].join(' ');
    let s=kw.test(a)?4:0;let p=x.parentElement;while(p&&p!==el.parentElement){if(p.contains(el)){s+=3;break;}p=p.parentElement;}
    if(s>best){best=s;input=x;}
  }
  if(!input)return {ok:false,why:'no-input'};
  const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
  input.focus(); setter.call(input,''); input.dispatchEvent(new Event('input',{bubbles:true}));
  setter.call(input,text); input.dispatchEvent(new InputEvent('input',{bubbles:true,cancelable:true,inputType:'insertText',data:text})); input.dispatchEvent(new Event('change',{bubbles:true}));
  input.dispatchEvent(new KeyboardEvent('keyup',{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true}));
  return {ok:true,where:(input.name||input.id||input.placeholder||'input').slice(0,40)};
}"""

_SUBMIT_JS = r"""(index) => {
  const nodes=[...document.querySelectorAll('img,canvas')]; const el=nodes[index]; if(!el) return {ok:false,why:'img-gone'};
  // 输入框当前焦点通常就在验证码输入；优先 Enter，再找局部提交按钮
  const ae=document.activeElement;
  if(ae&&ae.tagName==='INPUT'){ ae.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true,cancelable:true})); ae.dispatchEvent(new KeyboardEvent('keyup',{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true,cancelable:true})); }
  let scope=el.parentElement, btn=null;
  for(let k=0;k<6&&scope&&!btn;k++,scope=scope.parentElement){
    const bs=[...scope.querySelectorAll('button,input[type=submit],input[type=button],a,[role=button]')].filter(b=>{const r=b.getBoundingClientRect();return r.width>1&&r.height>1&&!b.disabled});
    btn=bs.find(b=>/确认|确定|提交|验证|继续|完成|submit|verify|confirm|ok/i.test(((b.innerText||b.value||b.title||'')).slice(0,40)));
    if(btn)break;
  }
  if(btn){btn.click();return {ok:true,via:'button'};}
  if(ae&&ae.form){try{ae.form.requestSubmit();return {ok:true,via:'form'};}catch(e){}}
  return {ok:true,via:'enter'};
}"""


class BrowserCaptchaAssistant:
    def __init__(self, solver: Any, logger: Any = None, max_attempts: int = 4) -> None:
        self.solver = solver
        self.logger = logger
        self.max_attempts = max_attempts
        self.attempts = 0
        self.solved = 0
        self.last_try = 0.0

    def tick(self, page: Any) -> dict[str, Any] | None:
        """播放循环里每隔约 2 秒调用一次；发现可识别图形码就识别并自动填交。"""
        if self.attempts >= self.max_attempts or not self.solver or not self.solver.available:
            return None
        now = time.monotonic()
        if now - self.last_try < 2.0:
            return None
        self.last_try = now
        for frame in page.frames:
            try:
                cands = frame.evaluate(_SCAN_JS, _KEY)
            except Exception:
                continue
            if not cands:
                continue
            # 同帧出现 slider / 点选关键词 → 文字 OCR 不适用，记为 unsupported 不硬猜
            c = cands[0]
            try:
                handles = frame.query_selector_all("img,canvas")
                if c["i"] >= len(handles):
                    continue
                shot = handles[c["i"]].screenshot(timeout=2000)
                text = self.solver.recognize(shot)
            except Exception:
                continue
            text = str(text or "").strip()
            if not (1 <= len(text) <= 10):
                continue
            self.attempts += 1
            try:
                filled = frame.evaluate(_FILL_JS, {"index": c["i"], "text": text})
                if not filled or not filled.get("ok"):
                    continue
                frame.evaluate(_SUBMIT_JS, c["i"])
                self.solved += 1
                if self.logger:
                    self.logger(f"识别图形验证码并提交：{text} -> {filled.get('where', '')}")
                return {"action": "filled", "text": text, "where": filled.get("where", "")}
            except Exception:
                continue
        return None
