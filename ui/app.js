// 英华学堂刷课工具 前端：600ms 拉一次 /api/state，日志按 seq 增量续拉。
const S = { snap: null, seq: 0, cfg: null, cards: new Map(), logRows: 0, logFilter: 'all', expanded: new Set(), offline: false };
const $ = (id) => document.getElementById(id);
const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const pad2 = (n) => String(n).padStart(2, '0');
const fmtHMS = (s) => { s = Math.max(0, Math.floor(s)); return `${pad2(s / 3600 | 0)}:${pad2(s / 60 % 60 | 0)}:${pad2(s % 60)}`; };
function fmtMin(s) {
  s = Math.round(s);
  if (s <= 0) return '0 分钟';
  if (s < 60) return `${s} 秒`;
  if (s < 3600) return `${Math.round(s / 60)} 分钟`;
  const h = Math.floor(s / 3600), m = Math.round(s % 3600 / 60);
  return m ? `${h} 小时 ${m} 分` : `${h} 小时`;
}
const spanText = (lo, hi) => (!lo && !hi) ? '—' : (hi > lo * 1.05 ? `${fmtMin(lo)}–${fmtMin(hi)}` : fmtMin(lo));
const displayName = (a) => (a && (a.name || a.username)) || '';
const curAccs = () => (S.cfg && S.cfg.accounts) || [];
const blankAccount = () => ({ name: '', base_url: '', username: '', has_password: false });
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
function toast(text, kind = '') {
  const el = document.createElement('div');
  el.className = 'toast'; el.dataset.kind = kind; el.textContent = text;
  $('toasts').appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; setTimeout(() => el.remove(), 200); }, 2400);
}
let polling = false;
async function tick() {
  if (polling) return;
  polling = true;
  try {
    const d = await api(`/api/state?since=${S.seq}`);
    S.seq = d.logs.seq; S.offline = false;
    render(d.snapshot); appendLogs(d.logs.items);
  } catch (e) {
    if (!S.offline) {
      S.offline = true;
      const msg = (e && e.message) || String(e);
      document.body.dataset.lastError = msg;
      $('heroSub').textContent = '连接中断 · ' + msg.slice(0, 50);
    }
  } finally { polling = false; setTimeout(tick, 600); }
}
function render(snap) {
  S.snap = snap;
  const e = snap.engine, st = snap.stats, eta = snap.eta || { lo: 0, hi: 0 };
  const mode = e.mode, running = e.running, noAcc = !curAccs().length;
  const allDone = st.total > 0 && st.done >= st.total;
  let kick = '空闲', title = '准备好了', tone = 'idle';
  if (noAcc) { kick = '未设置'; title = '还没有账号'; }
  else if (e.error) { kick = '出错'; title = '出错了'; tone = 'error'; }
  else if (mode === 'paused') { kick = '已暂停'; title = '已暂停'; }
  else if (mode === 'stopping') { kick = '正在收尾'; title = '正在收尾'; }
  else if (running) { kick = '运行中'; tone = 'running'; title = eta.lo ? `还需 ${spanText(eta.lo, eta.hi)}` : '正在登录'; }
  else if (allDone) { kick = '已完成'; title = '全部刷完了'; tone = 'done'; }
  else if (st.total) { kick = '就绪'; }
  $('heroKicker').textContent = kick;
  $('heroKicker').dataset.mode = tone;
  $('heroTitle').textContent = title;
  const bits = [];
  if (noAcc) bits.push('填一次备注名、学号、密码和学校网址，以后点一下就开始');
  else if (e.error) bits.push(e.error);
  else {
    const courses = (snap.accounts || []).reduce((n, a) => n + (a.courses || []).length, 0);
    if (courses) bits.push(`${courses} 门课`);
    if (st.running) bits.push(`${st.running} 节在跑`);
    if (st.total) bits.push(`已完成 ${st.done}/${st.total}`);
    if (st.locked) bits.push(`${st.locked} 节待解锁`);
    if (st.failed) bits.push(`${st.failed} 节失败`);
    if (!bits.length) bits.push('还没登录，点「开始刷课」看看有什么要刷的');
  }
  $('heroSub').textContent = bits.join(' · ');
  $('meta').textContent = `墙钟 ${fmtHMS(st.wall)} · 学时 ${(st.credit / 3600).toFixed(1)}h · 压缩 ${st.ratio ? st.ratio.toFixed(1) + '×' : '—'}`;
  const [label, act] = noAcc ? ['添加账号', 'add'] : mode === 'paused' ? ['继续', 'resume']
    : mode === 'running' ? ['暂停', 'pause'] : mode === 'stopping' ? ['正在收尾', 'none']
    : allDone ? ['重新检查', 'start'] : ['开始刷课', 'start'];
  $('btnStart').textContent = label;
  $('btnStart').dataset.act = act;
  $('btnStart').disabled = mode === 'stopping';
  $('btnStop').hidden = !running || noAcc;
  $('btnStop').disabled = mode === 'stopping';
  $('btnScan').disabled = running;
  renderChips(); renderBoard(snap);
}
function renderChips() {
  const box = $('chips'), accs = curAccs();
  const running = !!(S.snap && S.snap.engine && S.snap.engine.running);
  const sig = accs.map((a) => `${a.username}:${a.name || ''}:${a.enabled ? 1 : 0}`).join('|') + (running ? '|R' : '');
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  box.innerHTML = accs.map((a) => `<button type="button" class="chip" aria-pressed="${a.enabled}" ${running ? 'disabled' : ''}
    title="${running ? '运行中不能改，先停止' : esc(`${a.username}\n${a.base_url}\n点一下切换这次刷不刷它`)}"><i aria-hidden="true"></i><span>${esc(displayName(a))}</span></button>`).join('');
  [...box.children].forEach((b, i) => b.addEventListener('click', () => toggleAccount(accs[i].username, !accs[i].enabled)));
}
async function toggleAccount(username, enabled) {
  try {
    const r = await api('/api/accounts/toggle', { username, enabled });
    if (!r.ok) return toast(r.error || '操作失败', 'error');
    S.cfg.accounts = r.accounts;
    $('chips').dataset.sig = '';
    renderChips();
    if (S.snap) renderBoard(S.snap);
  } catch (e) { toast('操作失败：' + e.message, 'error'); }
}
const enabledUsers = () => curAccs().filter((a) => a.enabled).map((a) => a.username);
function renderBoard(snap) {
  const board = $('board'), accounts = snap.accounts || [];
  if (!accounts.length) {
    if (board.dataset.mode === 'placeholder') return;
    board.dataset.mode = 'placeholder';
    board.innerHTML = curAccs().map((a) => `<div class="course"><div class="course-row" style="cursor:default">
      <span class="c-name"><b>${esc(displayName(a))}</b><small>${esc(a.username)} · ${esc(a.base_url)}</small></span>
      <span class="c-pct">—</span><span class="c-eta">待启动</span></div></div>`).join('');
    board.scrollTop = 0; S.cards.clear();
    return;
  }
  if (board.dataset.mode !== 'live') { board.dataset.mode = 'live'; board.innerHTML = ''; board.scrollTop = 0; S.cards.clear(); }
  const seen = new Set();
  for (const acct of accounts) for (const c of acct.courses || []) {
    const key = `${acct.username}/${c.id}`;
    seen.add(key);
    updateCourse(ensureCourse(key, board), c);
  }
  for (const [key, card] of S.cards) if (!seen.has(key)) { card.root.remove(); S.cards.delete(key); }
}
function chapterGroups(nodes) {
  const out = [];
  for (const n of nodes) {
    const name = n.chapter || '未分章';
    if (!out.length || out[out.length - 1].name !== name) out.push({ name, nodes: [] });
    out[out.length - 1].nodes.push(n);
  }
  return out;
}
const courseEta = (c, done) => !c.total ? '无视频节点' : done ? '已完成' : !c.eta_lo && !c.eta_hi ? ''
  : c.eta_hi > c.eta_lo * 1.05 ? `${fmtMin(c.eta_lo)}–${fmtMin(c.eta_hi)}` : `约 ${fmtMin(c.eta_lo)}`;
function applyOpen(card, key) {
  const open = S.expanded.has(key);
  card.root.dataset.open = open ? '1' : '0';
  card.row.setAttribute('aria-expanded', open ? 'true' : 'false');
  card.detail.hidden = !open;
}
function ensureCourse(key, board) {
  let card = S.cards.get(key);
  if (card) return card;
  const root = document.createElement('article');
  root.className = 'course'; root.dataset.key = key;
  root.innerHTML = `<button class="course-row" aria-expanded="false">
      <span class="c-name"><b></b><small></small></span><span class="c-pct">—</span><span class="c-eta"></span>
      <svg class="c-chev" viewBox="0 0 10 10" aria-hidden="true"><path d="M3.2 1.6 7 5 3.2 8.4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
    </button><div class="c-barwrap"><div class="c-bar"><i></i></div></div><div class="c-detail" hidden></div>`;
  const q = (s) => root.querySelector(s);
  card = { root, row: q('.course-row'), name: q('.c-name b'), sub: q('.c-name small'), pct: q('.c-pct'),
           eta: q('.c-eta'), bar: q('.c-bar'), detail: q('.c-detail'), barEls: new Map(), sig: '' };
  card.row.addEventListener('click', () => {
    S.expanded.has(key) ? S.expanded.delete(key) : S.expanded.add(key);
    applyOpen(card, key);
  });
  applyOpen(card, key);
  S.cards.set(key, card); board.appendChild(root);
  return card;
}
function updateCourse(card, c) {
  const done = c.total > 0 && c.done_pct >= 0.999;
  const groups = c.total ? chapterGroups(c.nodes) : [];
  card.root.dataset.done = done ? '1' : '0';
  card.name.textContent = c.name;
  card.sub.textContent = c.total ? `${groups.length} 章 · ${c.total} 节` : '只有实践 / 作业节点，没有可加速的视频';
  card.pct.textContent = c.total ? Math.round(c.avg_p * 100) + '%' : '—';
  card.eta.textContent = courseEta(c, done);
  card.bar.style.setProperty('--p', String(c.avg_p || 0));
  if (!c.total) return;
  const sig = groups.map((g) => g.name + ':' + g.nodes.map((n) => n.id).join(',')).join('|');
  if (sig !== card.sig) {
    card.sig = sig; card.detail.innerHTML = ''; card.barEls.clear();
    for (const g of groups) {
      const row = document.createElement('div');
      row.className = 'ch';
      row.innerHTML = `<span class="ch-name" title="${esc(g.name)}">${esc(g.name)}</span><div class="ch-strip"></div>`;
      const strip = row.querySelector('.ch-strip');
      for (const n of g.nodes) {
        const b = document.createElement('span');
        b.className = 'bar'; b.dataset.state = n.state;
        b.appendChild(document.createElement('i'));
        strip.appendChild(b); card.barEls.set(n.id, b);
      }
      card.detail.appendChild(row);
    }
  }
  for (const n of c.nodes) {
    const b = card.barEls.get(n.id);
    if (!b) continue;
    const v = Math.round((['done', 'locked', 'failed'].includes(n.state) ? 1 : n.state === 'idle' ? 0 : n.p) * 100) / 100;
    if (b.dataset.v !== String(v)) { b.dataset.v = String(v); b.style.setProperty('--v', v); }
    if (b.dataset.state !== n.state) b.dataset.state = n.state;
    const tip = `${n.name}\n${n.dur}s · ${Math.round(n.p * 100)}%${n.msg ? '\n' + n.msg : ''}`;
    if (b._tip !== tip) { b._tip = tip; b.title = tip; }
  }
}
const LOG_MAX = 400;
const passFilter = (lv) => S.logFilter === 'all' ? lv !== 'debug' : S.logFilter === lv;
function appendLogs(items) {
  if (!items || !items.length) return;
  const list = $('logList');
  const empty = list.querySelector('.log-empty');
  if (empty) empty.remove();
  const frag = document.createDocumentFragment();
  for (const it of items) {
    if (!passFilter(it.level)) continue;
    const row = document.createElement('div');
    row.className = 'log-row'; row.dataset.lv = it.level;
    const t = new Date(it.ts * 1000);
    const where = it.node ? `${it.course || it.scope} · ${it.node}` : (it.course || it.scope);
    row.innerHTML = `<span class="log-t">${pad2(t.getHours())}:${pad2(t.getMinutes())}:${pad2(t.getSeconds())}</span>`
      + `<span class="log-m">${where ? `<span class="where">${esc(where)}</span> ` : ''}${esc(it.text)}</span>`;
    frag.appendChild(row); S.logRows++;
  }
  list.appendChild(frag);
  while (S.logRows > LOG_MAX && list.firstElementChild) { list.firstElementChild.remove(); S.logRows--; }
  list.scrollTop = list.scrollHeight;
}
$('logFilter').addEventListener('change', (e) => {
  S.logFilter = e.target.value;
  $('logList').innerHTML = '<p class="log-empty">切换过滤，重新拉取…</p>';
  S.logRows = 0; S.seq = Math.max(0, S.seq - 400);
});
$('btnLogClear').addEventListener('click', () => {
  $('logList').innerHTML = '<p class="log-empty">已清空视图，新日志继续追加</p>'; S.logRows = 0;
});
function setLog(open) {
  document.body.dataset.log = open ? '1' : '0';
  $('btnLogToggle').setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open) $('logList').scrollTop = $('logList').scrollHeight;
}
setLog(true);
$('btnLogToggle').addEventListener('click', () => setLog(document.body.dataset.log !== '1'));
async function control(action, okText, extra) {
  try {
    const r = await api('/api/control', { action, ...extra });
    toast(r.ok ? okText : (r.error || '操作失败'), r.ok ? 'ok' : 'error');
  } catch (e) { toast('请求失败：' + e.message, 'error'); }
}
function startArgs() {
  if (!curAccs().length) { toast('还没有账号，先添加一个', 'error'); openAccounts(); return null; }
  const only = enabledUsers();   // 一个都没勾就按全部跑
  return only.length ? { only } : {};
}
$('btnStart').addEventListener('click', () => {
  const act = $('btnStart').dataset.act || 'start';
  if (act === 'add') return openAccounts();
  if (act === 'pause') return control('pause', '已暂停');
  if (act === 'resume') return control('resume', '继续执行');
  if (act === 'none') return;
  const extra = startArgs();
  if (extra) control('start', '已开始刷课', extra);
});
$('btnStop').addEventListener('click', () => control('stop', '正在停止'));
$('btnScan').addEventListener('click', () => { const extra = startArgs(); if (extra) control('start-dry', '只读扫描已开始，不提交学时', extra); });
$('btnExport').addEventListener('click', async () => {
  try {
    const r = await api('/api/export', {});
    toast(r.ok ? '报告已写入 reports/' : (r.error || '导出失败'), r.ok ? 'ok' : 'error');
  } catch (e) { toast('导出失败：' + e.message, 'error'); }
});
const winctl = (action) => api('/api/window', { action }).catch(() => ({ ok: false }));
const ICON_MAX = '<rect x="2.7" y="2.7" width="6.6" height="6.6" rx="1" fill="none" stroke="currentColor" stroke-width="1.1"/>';
const ICON_RESTORE = '<rect x="2.2" y="3.6" width="5.2" height="5.2" rx="1" fill="none" stroke="currentColor" stroke-width="1"/><path d="M4.2 2.4h4.1a1 1 0 0 1 1 1v4.1" fill="none" stroke="currentColor" stroke-width="1"/>';
function setMaxIcon(maxed) {
  const el = $('btnMax');
  el.innerHTML = `<svg viewBox="0 0 12 12" aria-hidden="true">${maxed ? ICON_RESTORE : ICON_MAX}</svg>`;
  el.title = el.ariaLabel = maxed ? '还原' : '最大化';
}
$('btnMin').addEventListener('click', () => winctl('minimize'));
const toggleMax = async () => { const r = await winctl('maximize'); if (r && r.ok) setMaxIcon(!!r.maximized); };
$('btnMax').addEventListener('click', toggleMax);
document.querySelector('.titlebar').addEventListener('dblclick', (e) => { if (!e.target.closest('button')) toggleMax(); });
$('btnClose').addEventListener('click', async () => {
  const r = await winctl('close');
  if (r && r.hidden) toast('已收进托盘，右键托盘图标可退出', 'ok');
});
function paintConc(v) {
  const el = $('optConc');
  const n = Math.min(99, Math.max(1, Math.round(v) || 8));
  el.value = String(n); $('valConc').textContent = String(n);
  el.style.setProperty('--fill', ((n - 1) / 98) * 100 + '%');
}
let concTimer = 0;
$('optConc').addEventListener('input', (e) => paintConc(Number(e.target.value)));
$('optConc').addEventListener('change', (e) => {
  const n = Math.min(99, Math.max(1, Math.round(Number(e.target.value))));
  paintConc(n);
  clearTimeout(concTimer);
  concTimer = setTimeout(async () => {
    try {
      S.cfg = await api('/api/config', { global: { concurrency: n } });
      toast(`同时开 ${n} 节`, 'ok');
    } catch (err) { toast('改并发失败：' + err.message, 'error'); }
  }, 120);
});
function setSheet(id, open) {
  const el = $(id);
  el.classList.toggle('open', open);
  el.setAttribute('aria-hidden', open ? 'false' : 'true');
  if (open) { el.querySelector('.sheet-box').focus(); loadConfig(); }
}
const openSettings = () => setSheet('settings', true);
const closeSettings = () => setSheet('settings', false);
const openAccounts = () => setSheet('accounts', true);
const closeAccounts = () => { setSheet('accounts', false); loadConfig(); };  // 丢弃未保存的编辑
async function loadConfig() {
  try {
    const cfg = S.cfg = await api('/api/config');
    $('aboutText').textContent = `${cfg.app.name} v${cfg.app.version} · 配置 ${cfg.paths.base}`;
    paintConc(Number((cfg.global || {}).concurrency || 8));
    renderAccounts(cfg.accounts || []);
    const urls = [...new Set((cfg.accounts || []).map((a) => a.base_url).filter(Boolean))];
    $('urlList').innerHTML = urls.map((u) => `<option value="${esc(u)}"></option>`).join('');
    renderChips();
    if (S.snap) renderBoard(S.snap);
  } catch (e) { toast('读取配置失败：' + e.message, 'error'); }
}
const EYE = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1.4 8s2.5-4.3 6.6-4.3S14.6 8 14.6 8s-2.5 4.3-6.6 4.3S1.4 8 1.4 8Z" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="8" cy="8" r="1.9" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>';
const EYE_OFF = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1.4 8s2.5-4.3 6.6-4.3S14.6 8 14.6 8s-2.5 4.3-6.6 4.3S1.4 8 1.4 8Z" fill="none" stroke="currentColor" stroke-width="1.2" opacity=".45"/><path d="M2.6 13 13.4 3" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>';
function renderAccounts(accounts) {
  const box = $('accountList');
  box.innerHTML = '';
  (accounts.length ? accounts : [blankAccount()]).forEach((a) => box.appendChild(accountCard(a)));
}
function accountCard(a) {
  const card = document.createElement('div');
  card.className = 'acc-card';
  card.innerHTML = `<label class="fld"><span class="fld-l">备注名</span>
      <input class="i-name" maxlength="24" autocomplete="off" placeholder="比如：我的刷课号" value="${esc(a.name || '')}"></label>
    <div class="fld-row"><label class="fld"><span class="fld-l">学号</span>
        <input class="i-user" autocomplete="off" placeholder="登录用的学号" value="${esc(a.username || '')}"></label>
      <div class="fld"><span class="fld-l">密码</span><span class="fld-pass">
        <input class="i-pass" type="password" autocomplete="new-password" aria-label="密码" placeholder="${a.broken ? '这台电脑解不开，请重新输入' : '登录密码'}" value="${esc(a.password || '')}">
        <button type="button" class="eye" aria-label="显示密码" aria-pressed="false">${EYE}</button></span>
        ${a.broken ? '<p class="fld-hint bad">密码是在别的电脑上存的，这里解不开；重新填一次就能用。</p>' : ''}</div></div>
    <label class="fld"><span class="fld-l">网址</span>
      <input class="i-base" list="urlList" autocomplete="off" placeholder="https://学校教务平台地址" value="${esc(a.base_url || '')}"></label>
    <p class="fld-hint">填学校教务平台的首页地址，例如 https://jw.xxx.edu.cn；不要带 /api 或登录页路径，末尾斜杠可以不写。</p>
    <div class="acc-foot"><button class="btn sm b-test">测试登录</button><span class="acc-result"></span>
      <span class="spacer"></span><button class="btn sm b-del">删除</button></div>`;
  const q = (s) => card.querySelector(s);
  q('.b-del').addEventListener('click', () => {
    card.remove();
    if (!$('accountList').children.length) $('accountList').appendChild(accountCard(blankAccount()));
  });
  const pass = q('.i-pass'), eye = q('.eye');
  eye.addEventListener('click', () => {
    const show = pass.type === 'password';
    pass.type = show ? 'text' : 'password';
    eye.innerHTML = show ? EYE_OFF : EYE;
    eye.setAttribute('aria-pressed', String(show));
    eye.setAttribute('aria-label', show ? '隐藏密码' : '显示密码');
  });
  q('.b-test').addEventListener('click', async (ev) => {
    const btn = ev.currentTarget, out = q('.acc-result');
    btn.disabled = true; out.textContent = '登录中…'; out.dataset.kind = '';
    try {
      const r = await api('/api/test-login', { account: {
        base_url: q('.i-base').value.trim(), username: q('.i-user').value.trim(), password: pass.value } });
      if (r.ok) {
        out.dataset.kind = 'ok'; out.textContent = `登录成功 · ${r.courses} 门在学`;
        toast(`登录成功，${r.courses} 门在学：${(r.names || []).join('、')}`, 'ok');
      } else { out.dataset.kind = 'bad'; out.textContent = r.error || '登录失败'; }
    } catch (e) { out.dataset.kind = 'bad'; out.textContent = e.message; }
    btn.disabled = false;
  });
  return card;
}
const collectAccounts = () => [...document.querySelectorAll('#accountList .acc-card')].map((c) => ({
  name: c.querySelector('.i-name').value.trim(), username: c.querySelector('.i-user').value.trim(),
  password: c.querySelector('.i-pass').value, base_url: c.querySelector('.i-base').value.trim(),
})).filter((a) => a.username);
$('btnSettings').addEventListener('click', openSettings);
$('btnAddAcc').addEventListener('click', openAccounts);
$('btnCloseSettings').addEventListener('click', closeSettings);
$('btnCloseSettings2').addEventListener('click', closeSettings);
$('btnCloseAccounts').addEventListener('click', closeAccounts);
$('btnAccCancel').addEventListener('click', closeAccounts);
$('btnAddAccount').addEventListener('click', () => {
  const first = $('accountList').querySelector('.acc-card');
  if (first && !['.i-user', '.i-name', '.i-base'].some((s) => first.querySelector(s).value.trim())) {
    return first.querySelector('.i-name').focus();   // 只有一张空卡时别叠一张
  }
  const card = accountCard(blankAccount());
  $('accountList').appendChild(card);
  card.querySelector('.i-name').focus();
});
$('settings').addEventListener('click', (e) => { if (e.target.id === 'settings') closeSettings(); });
$('accounts').addEventListener('click', (e) => { if (e.target.id === 'accounts') closeAccounts(); });
$('btnAccSave').addEventListener('click', async () => {
  const btn = $('btnAccSave');
  btn.disabled = true;
  try {
    S.cfg = await api('/api/config', { accounts: collectAccounts() });
    toast('账号已保存', 'ok');
    setSheet('accounts', false);
    renderChips();
    if (S.snap) renderBoard(S.snap);
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
  btn.disabled = false;
});
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  if ($('accounts').classList.contains('open')) return closeAccounts();
  if ($('settings').classList.contains('open')) return closeSettings();
});
window.addEventListener('error', (e) => {
  document.body.dataset.lastError = 'window.error: ' + (e.message || '');
  toast('界面异常：' + (e.message || '未知'), 'error');
});
window.addEventListener('unhandledrejection', (e) => {
  toast('界面异常：' + ((e.reason && e.reason.message) || e.reason || '未知'), 'error');
});
(async function boot() {
  const ws = await winctl('state');
  if (ws && ws.ok) setMaxIcon(!!ws.maximized);
  await loadConfig();
  const hash = location.hash;   // 深链只用来截图/调试，用完清掉
  if (hash === '#settings') openSettings();
  else if (hash === '#accounts') openAccounts();
  if (hash) history.replaceState(null, '', location.pathname);
  tick();
})();