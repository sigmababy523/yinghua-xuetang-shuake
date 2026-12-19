// 学习通和英华刷课工具 前端：600ms 拉一次 /api/state，日志按 seq 增量续拉。
const S = { snap: null, seq: 0, cfg: null, cards: new Map(), logRows: 0, logFilter: 'all', expanded: new Set(), offline: false, previews: {} };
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
const blankAccount = () => ({ name: '', platform: 'yinghua', base_url: '', username: '', has_password: false, has_session: false });
const PLATFORMS = () => (S.cfg && S.cfg.platforms) || [{ key: 'yinghua', label: '英华学堂 / 套壳平台', needs_base_url: true }];
const platMeta = (key) => PLATFORMS().find((p) => p.key === key) || PLATFORMS()[0];
const platLabel = (key) => platMeta(key).label;
const platOptions = (cur) => PLATFORMS().map((p) =>
  `<option value="${esc(p.key)}"${p.key === cur ? ' selected' : ''}>${esc(p.label)}</option>`).join('');
const VIEW_KEY = 'shuake.view';
let selectedView = localStorage.getItem(VIEW_KEY) || '';
const viewKey = (a) => `${a.platform || 'yinghua'}:${a.username || ''}`;
const selectedAccount = () => {
  const accs = curAccs();
  if (!accs.length) return null;
  let a = accs.find((x) => viewKey(x) === selectedView);
  if (!a) {
    a = accs.find((x) => x.enabled !== false) || accs[0];
    selectedView = viewKey(a);
  }
  return a;
};
function setSelectedView(key) {
  selectedView = key;
  try { localStorage.setItem(VIEW_KEY, key); } catch (e) { /* ignore */ }
}
function currentAccountData(snap) {
  const acct = selectedAccount();
  if (!acct) return null;
  const key = viewKey(acct);
  const live = ((snap && snap.accounts) || []).find((a) =>
    a.username === acct.username && (a.platform || 'yinghua') === (acct.platform || 'yinghua'));
  if (snap && snap.engine && snap.engine.running && live) return live;
  return S.previews[key] || live || null;
}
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
function syncPreviews(snap) {
  if (!(snap && snap.engine && snap.engine.running)) return;
  for (const a of snap.accounts || []) {
    if (!a.username) continue;
    S.previews[viewKey(a)] = a;
  }
}
function render(snap) {
  S.snap = snap;
  syncPreviews(snap);
  const e = snap.engine, st = snap.stats, eta = snap.eta || { lo: 0, hi: 0 };
  const mode = e.mode, running = e.running, noAcc = !curAccs().length;
  const view = currentAccountData(snap);
  const viewCourses = (view && view.courses) || [];
  const viewNodes = viewCourses.flatMap((c) => c.nodes || []);
  const viewDone = viewNodes.length > 0 && viewNodes.every((n) => n.state === 'done');
  const allDone = st.total > 0 && st.done >= st.total;
  let kick = '空闲', title = '准备好了', tone = 'idle';
  if (noAcc) { kick = '未设置'; title = '还没有账号'; }
  else if (e.error) { kick = '出错'; title = '出错了'; tone = 'error'; }
  else if (mode === 'paused') { kick = '已暂停'; title = '已暂停'; }
  else if (mode === 'stopping') { kick = '正在收尾'; title = '正在收尾'; }
  else if (running) { kick = '运行中'; tone = 'running'; title = eta.lo ? `还需 ${spanText(eta.lo, eta.hi)}` : '正在登录'; }
  else if (allDone) { kick = '已完成'; title = '全部刷完了'; tone = 'done'; }
  else if (view && view.loading) { kick = '加载中'; title = '正在读取课程…'; tone = 'running'; }
  else if (view && viewDone) { kick = '已完成'; title = '全部刷完了'; tone = 'done'; }
  else if (view && viewCourses.length) { kick = '就绪'; title = `${viewCourses.length} 门课`; }
  else if (st.total) { kick = '就绪'; }
  $('heroKicker').textContent = kick;
  $('heroKicker').dataset.mode = tone;
  $('heroTitle').textContent = title;
  const bits = [];
  if (noAcc) bits.push('点顶部「扫码登录」用学习通 App 扫码，或者点「添加账号」填账号密码');
  else if (e.error) bits.push(e.error);
  else if (running) {
    const courses = (snap.accounts || []).reduce((n, a) => n + (a.courses || []).length, 0);
    if (courses) bits.push(`${courses} 门课`);
    if (st.running) bits.push(`${st.running} 节在跑`);
    if (st.total) bits.push(`已完成 ${st.done}/${st.total}`);
    if (st.locked) bits.push(`${st.locked} 节待解锁`);
    if (st.failed) bits.push(`${st.failed} 节失败`);
    if (!bits.length) bits.push('正在登录…');
  } else if (view) {
    if (displayName(view)) bits.push(displayName(view));
    if (view.error) bits.push(view.error);
    if (viewCourses.length) bits.push(`${viewCourses.length} 门课`);
    if (view.loading) bits.push('正在读取章节…');
    if (viewCourses.length && !view.loading) {
      const total = viewCourses.reduce((n, c) => n + (c.total || 0), 0);
      const done = viewCourses.reduce((n, c) => n + ((c.counts && c.counts.done) || 0), 0);
      const remain = viewCourses.reduce((n, c) => n + (c.remain || 0), 0);
      if (total) bits.push(`已完成 ${done}/${total}`);
      if (remain && !viewDone) bits.push(`预计 ${fmtMin(remain)}`);
      else if (!total) bits.push('没有可加速的视频节点');
    }
    if (!bits.length) bits.push('还没有课程，点「开始刷课」拉取');
  } else {
    bits.push('点「开始刷课」拉取课程');
  }
  $('heroSub').textContent = bits.join(' · ');
  $('meta').textContent = `墙钟 ${fmtHMS(st.wall)} · 学时 ${(st.credit / 3600).toFixed(1)}h · 压缩 ${st.ratio ? st.ratio.toFixed(1) + '×' : '—'}`;
  const idleChecked = viewCourses.length ? (view.loading ? false : viewDone) : allDone;
  const [label, act] = noAcc ? ['添加账号', 'add'] : mode === 'paused' ? ['继续', 'resume']
    : mode === 'running' ? ['暂停', 'pause'] : mode === 'stopping' ? ['正在收尾', 'none']
    : idleChecked ? ['重新检查', 'start'] : ['开始刷课', 'start'];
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
  const sel = selectedAccount();
  const selKey = sel ? viewKey(sel) : '';
  const sig = accs.map((a) => `${viewKey(a)}:${a.name || ''}:${a.enabled ? 1 : 0}`).join('|') + '|' + selKey;
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  box.innerHTML = accs.map((a) => {
    const p = a.platform || 'yinghua';
    return `<button type="button" class="chip" data-on="${a.enabled ? 1 : 0}" aria-pressed="${viewKey(a) === selKey}"
      title="${esc(`${displayName(a)}\n${platLabel(p)}\n${a.username}\n${a.enabled ? '参与刷课' : '未参与刷课（在管理账号里勾选）'}\n点一下查看这个账号`)}"><i aria-hidden="true"></i><em class="chip-tag">${platShort(p)}</em><span>${esc(displayName(a))}</span></button>`;
  }).join('');
  [...box.children].forEach((b, i) => b.addEventListener('click', () => selectAccount(viewKey(accs[i]))));
}
const enabledUsers = () => curAccs().filter((a) => a.enabled).map((a) => a.username);
function selectAccount(key, opts = {}) {
  setSelectedView(key);
  $('chips').dataset.sig = '';
  renderChips();
  if (S.snap) render(S.snap);
  const acct = selectedAccount();
  if (acct) {
    const pv = S.previews[key];
    if (opts.refresh || !pv || pv.error) loadPreview(acct, !!opts.refresh);
  }
}
function ensureInitialPreview() {
  const acct = selectedAccount();
  if (!acct) return;
  const key = viewKey(acct);
  if (!S.previews[key]) loadPreview(acct, false);
}
function renderBoard(snap) {
  const board = $('board');
  const acct = selectedAccount();
  const data = currentAccountData(snap);
  if (!data) {
    board.dataset.mode = 'placeholder';
    board.innerHTML = acct ? `<div class="course"><div class="course-row" style="cursor:default">
      <span class="c-name"><b>${esc(displayName(acct))}</b><small>${esc(acct.username)} · ${esc(platLabel(acct.platform || 'yinghua'))}</small></span>
      <span class="c-pct">—</span><span class="c-eta">待加载</span></div></div>` : '';
    board.scrollTop = 0; S.cards.clear();
    return;
  }
  const courses = data.courses || [];
  if (!courses.length) {
    board.dataset.mode = 'placeholder';
    const status = data.loading ? '正在读取课程…' : (data.error ? '加载失败' : '暂无课程');
    board.innerHTML = `<div class="course"><div class="course-row" style="cursor:default">
      <span class="c-name"><b>${esc(displayName(data))}</b><small>${esc(data.username || '')} · ${esc(platLabel(data.platform || 'yinghua'))}</small></span>
      <span class="c-pct">—</span><span class="c-eta">${esc(status)}</span></div>
      ${data.error ? `<div class="c-detail" style="padding:0 24px 12px;color:var(--red)">${esc(data.error)}</div>` : ''}</div>`;
    board.scrollTop = 0; S.cards.clear();
    return;
  }
  if (board.dataset.mode !== 'live') { board.dataset.mode = 'live'; board.innerHTML = ''; board.scrollTop = 0; S.cards.clear(); }
  const seen = new Set();
  for (const c of courses) {
    const key = `${data.username}/${c.id}`;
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
  if (c.loaded === false) {
    card.root.dataset.done = '0';
    card.name.textContent = c.name;
    card.sub.textContent = '正在读取章节…';
    card.pct.textContent = '—';
    card.eta.textContent = '加载中';
    card.bar.style.setProperty('--p', '0');
    return;
  }
  const done = c.total > 0 && c.done_pct >= 0.999;
  const groups = c.total ? chapterGroups(c.nodes) : [];
  card.root.dataset.done = done ? '1' : '0';
  card.name.textContent = c.name;
  card.sub.textContent = c.error ? `加载失败：${c.error}`
    : (c.total ? `${groups.length} 章 · ${c.total} 节` : '只有实践 / 作业节点，没有可加速的视频');
  card.pct.textContent = c.total ? Math.round(c.avg_p * 100) + '%' : '—';
  card.eta.textContent = c.error ? '' : courseEta(c, done);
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
  if (!curAccs().length) { toast('还没有账号，先添加一个', 'error'); openAddAccount(); return null; }
  const only = enabledUsers();
  if (only.length) return { only };
  const sel = selectedAccount();
  return sel ? { only: [sel.username] } : {};
}
$('btnStart').addEventListener('click', () => {
  const act = $('btnStart').dataset.act || 'start';
  if (act === 'add') return openAddAccount();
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
function paintCxRate(v) {
  const el = $('optCxRate');
  if (!el) return;
  const n = Math.min(8, Math.max(1, Math.round((Number(v) || 8) * 4) / 4));
  el.value = String(n); $('valCxRate').textContent = `${n}×`;
  el.style.setProperty('--fill', ((n - 1) / 7) * 100 + '%');
}
async function saveCxFallback() {
  const enabled = !!($('optCxFallback') && $('optCxFallback').checked);
  const rate = Math.min(8, Math.max(1, Number($('optCxRate').value) || 8));
  try {
    S.cfg = await api('/api/config', { global: { cx_fallback: enabled, cx_fallback_rate: rate } });
    toast(enabled ? `学习通第二方案已开启 · 回退 ${rate}×` : '学习通第二方案已关闭', 'ok');
  } catch (err) { toast('保存学习通第二方案失败：' + err.message, 'error'); }
}
if ($('optCxFallback')) $('optCxFallback').addEventListener('change', saveCxFallback);
if ($('optCxRate')) {
  $('optCxRate').addEventListener('input', (e) => paintCxRate(Number(e.target.value)));
  $('optCxRate').addEventListener('change', saveCxFallback);
}
function setSheet(id, open, refresh = false) {
  const el = $(id);
  if (!el) return;
  el.classList.toggle('open', open);
  el.setAttribute('aria-hidden', open ? 'false' : 'true');
  if (open) {
    const box = el.querySelector('.sheet-box');
    if (box) box.focus();
    if (refresh) loadConfig();
  }
}
const openSettings = () => setSheet('settings', true, true);
const closeSettings = () => setSheet('settings', false);
const closeAccountForm = () => setSheet('accountForm', false);
const closeManage = () => setSheet('manage', false);
const platShort = (key) => (key === 'chaoxing' ? '学' : '英');
let formMode = 'add';
let formOriginal = null;
async function loadConfig() {
  try {
    const cfg = S.cfg = await api('/api/config');
    $('aboutText').textContent = `${cfg.app.name} v${cfg.app.version} · 配置 ${cfg.paths.base}`;
    paintConc(Number((cfg.global || {}).concurrency || 8));
    if ($('optCxFallback')) $('optCxFallback').checked = (cfg.global || {}).cx_fallback !== false;
    paintCxRate(Number((cfg.global || {}).cx_fallback_rate || 8));
    const urls = [...new Set((cfg.accounts || []).map((a) => a.base_url).filter(Boolean))];
    $('urlList').innerHTML = urls.map((u) => `<option value="${esc(u)}"></option>`).join('');
    renderChips();
    if ($('manage') && $('manage').classList.contains('open')) renderManageList(cfg.accounts || []);
    if (S.snap) render(S.snap);
  } catch (e) { toast('读取配置失败：' + e.message, 'error'); }
}
const EYE = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1.4 8s2.5-4.3 6.6-4.3S14.6 8 14.6 8s-2.5 4.3-6.6 4.3S1.4 8 1.4 8Z" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="8" cy="8" r="1.9" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>';
const EYE_OFF = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1.4 8s2.5-4.3 6.6-4.3S14.6 8 14.6 8s-2.5 4.3-6.6 4.3S1.4 8 1.4 8Z" fill="none" stroke="currentColor" stroke-width="1.2" opacity=".45"/><path d="M2.6 13 13.4 3" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>';
function accountCard(a, opts = {}) {
  const card = document.createElement('div');
  card.className = 'acc-card';
  card.dataset.uid = a.uid || '';
  card.innerHTML = `<div class="fld-row"><label class="fld"><span class="fld-l">平台</span>
      <select class="i-plat">${platOptions(a.platform || 'yinghua')}</select></label>
      <label class="fld"><span class="fld-l">备注名</span>
      <input class="i-name" maxlength="24" autocomplete="off" placeholder="比如：我的刷课号" value="${esc(a.name || '')}"></label></div>
    <div class="fld-row"><label class="fld"><span class="fld-l lbl-user">学号</span>
        <input class="i-user" autocomplete="off" placeholder="登录用的学号" value="${esc(a.username || '')}"></label>
      <div class="fld"><span class="fld-l">密码</span><span class="fld-pass">
        <input class="i-pass" type="password" autocomplete="new-password" aria-label="密码" placeholder="${a.broken ? '这台电脑解不开，请重新输入' : '登录密码'}" value="${esc(a.password || '')}">
        <button type="button" class="eye" aria-label="显示密码" aria-pressed="false">${EYE}</button></span>
        ${a.broken ? '<p class="fld-hint bad">密码是在别的电脑上存的，这里解不开；重新填一次就能用。</p>' : ''}</div></div>
    <label class="fld wrap-base"><span class="fld-l">网址</span>
      <input class="i-base" list="urlList" autocomplete="off" placeholder="https://学校教务平台地址" value="${esc(a.base_url || '')}"></label>
    <p class="fld-hint wrap-base">填学校教务平台的首页地址，例如 https://jw.xxx.edu.cn；不要带 /api 或登录页路径，末尾斜杠可以不写。</p>
    <p class="fld-hint plat-note"></p>
    <p class="fld-hint qr-state"></p>
    <div class="acc-foot"><button class="btn sm b-test">测试登录</button>
      <label class="acc-on"><input type="checkbox" class="i-on" ${a.enabled !== false ? 'checked' : ''}>参与刷课</label>
      <span class="acc-result"></span></div>`;
  const q = (s) => card.querySelector(s);
  const syncPlat = () => {
    const meta = platMeta(q('.i-plat').value);
    card.querySelectorAll('.wrap-base').forEach((el) => { el.style.display = meta.needs_base_url ? '' : 'none'; });
    const note = q('.plat-note');
    note.textContent = meta.note || '';
    note.style.display = meta.note ? '' : 'none';
    const isXxt = meta.key === 'chaoxing';
    q('.lbl-user').textContent = isXxt ? '手机号 / 账号' : '学号';
    q('.i-user').placeholder = isXxt ? '学习通绑定的手机号或账号' : '登录用的学号';
    const qs = q('.qr-state');
    qs.style.display = isXxt ? '' : 'none';
    qs.dataset.kind = ''; qs.textContent = '';
    if (isXxt) {
      if (a.session_broken) { qs.dataset.kind = 'bad'; qs.textContent = '扫码会话在这台电脑解不开，请重新扫码'; }
      else if (a.has_session) { qs.dataset.kind = 'ok'; qs.textContent = '已绑定扫码登录（免密码）'; }
    }
  };
  q('.i-plat').addEventListener('change', syncPlat);
  syncPlat();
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
        platform: q('.i-plat').value, base_url: q('.i-base').value.trim(),
        username: q('.i-user').value.trim(), password: pass.value,
        uid: card.dataset.uid || '' } });
      if (r.ok) {
        out.dataset.kind = 'ok'; out.textContent = `登录成功 · ${r.courses} 门在学`;
        toast(`登录成功，${r.courses} 门在学：${(r.names || []).join('、')}`, 'ok');
      } else { out.dataset.kind = 'bad'; out.textContent = r.error || '登录失败'; }
    } catch (e) { out.dataset.kind = 'bad'; out.textContent = e.message; }
    btn.disabled = false;
  });
  return card;
}
const collectFormAccount = (c) => ({
  name: c.querySelector('.i-name').value.trim(),
  username: c.querySelector('.i-user').value.trim(),
  password: c.querySelector('.i-pass').value,
  base_url: c.querySelector('.i-base').value.trim(),
  platform: c.querySelector('.i-plat').value,
  uid: c.dataset.uid || '',
  enabled: c.querySelector('.i-on').checked,
});
function openAddAccount() {
  formMode = 'add'; formOriginal = null;
  $('accountFormTitle').textContent = '添加账号';
  $('accountFormNote').textContent = '这里只会出现这一个新账号，不会把之前的账号带出来。填完点保存；学习通也可以直接点顶部「扫码登录」。';
  $('btnFormSave').textContent = '添加账号';
  const box = $('accountFormBox');
  box.innerHTML = '';
  box.appendChild(accountCard(blankAccount(), { mode: 'add' }));
  setSheet('accountForm', true);
}
function openEditAccount(a) {
  formMode = 'edit';
  formOriginal = { platform: a.platform || 'yinghua', username: a.username || '' };
  $('accountFormTitle').textContent = '编辑账号';
  $('accountFormNote').textContent = '只修改这一个账号。密码留空表示保持原密码不变；学习通扫码账号改备注名即可，不必填密码。';
  $('btnFormSave').textContent = '保存修改';
  const box = $('accountFormBox');
  box.innerHTML = '';
  box.appendChild(accountCard(a, { mode: 'edit' }));
  closeManage();
  setSheet('accountForm', true);
}
async function openManageAccounts() {
  await loadConfig();
  renderManageList(S.cfg.accounts || []);
  setSheet('manage', true);
}
function renderManageList(accounts) {
  const box = $('manageList');
  if (!box) return;
  box.innerHTML = '';
  if (!accounts.length) {
    box.innerHTML = '<p class="note">还没有账号。点顶部「＋ 添加账号」或「扫码登录」添加。</p>';
    return;
  }
  for (const a of accounts) {
    const plat = a.platform || 'yinghua';
    const row = document.createElement('div');
    row.className = 'manage-row';
    const status = a.has_session ? '扫码会话' : (a.has_password ? '密码登录' : '未登录');
    row.innerHTML = `<span class="mg-badge">${plat === 'chaoxing' ? '学习通' : '英华'}</span>
      <span class="mg-main"><b>${esc(displayName(a))}</b><small>${esc(a.username)} · ${esc(status)}${a.enabled === false ? ' · 不参与刷课' : ''}</small></span>
      <label class="acc-on"><input type="checkbox" class="mg-on" ${a.enabled !== false ? 'checked' : ''}>参与刷课</label>
      <button class="btn sm mg-edit">编辑</button>
      <button class="btn sm mg-del">删除</button>`;
    row.querySelector('.mg-on').addEventListener('change', async (e) => {
      const on = e.target.checked;
      try {
        const r = await api('/api/accounts/toggle', { platform: plat, username: a.username, enabled: on });
        if (!r.ok) throw new Error(r.error || '操作失败');
        S.cfg.accounts = r.accounts;
        $('chips').dataset.sig = '';
        renderChips();
        renderManageList(r.accounts);
        if (S.snap) render(S.snap);
      } catch (err) {
        e.target.checked = !on;
        toast('操作失败：' + err.message, 'error');
      }
    });
    row.querySelector('.mg-edit').addEventListener('click', () => openEditAccount(a));
    let armed = false, timer = 0;
    const delBtn = row.querySelector('.mg-del');
    delBtn.addEventListener('click', async () => {
      if (!armed) {
        armed = true; delBtn.classList.add('armed'); delBtn.textContent = '确认删除';
        timer = setTimeout(() => { armed = false; delBtn.classList.remove('armed'); delBtn.textContent = '删除'; }, 3000);
        return;
      }
      clearTimeout(timer);
      delBtn.disabled = true;
      try {
        const r = await api('/api/accounts/delete', { platform: plat, username: a.username });
        if (!r.ok) throw new Error(r.error || '删除失败');
        const key = viewKey(a);
        delete S.previews[key];
        clearTimeout(previewTimers[key]); delete previewTimers[key];
        previewForce.delete(key);
        S.cfg.accounts = r.accounts;
        if (selectedView === key) {
          const next = r.accounts.find((x) => x.enabled !== false) || r.accounts[0];
          setSelectedView(next ? viewKey(next) : '');
        }
        $('chips').dataset.sig = '';
        renderChips();
        renderManageList(r.accounts);
        if (S.snap) render(S.snap);
        if (selectedAccount()) ensureInitialPreview();
        toast('账号已删除', 'ok');
      } catch (err) {
        delBtn.disabled = false;
        toast('删除失败：' + err.message, 'error');
      }
    });
    box.appendChild(row);
  }
}

const QR = { sid: '', timer: 0, seq: 0 };
const previewTimers = {};
const previewForce = new Set();
async function loadPreview(acct, force = false) {
  if (!acct || !acct.username) return;
  const key = viewKey(acct);
  if (!S.previews) S.previews = {};
  const pv = S.previews[key];
  if (!force && pv && !pv.loading && !pv.error) return;
  if (!force && previewTimers[key]) return;
  if (force) {
    clearTimeout(previewTimers[key]); delete previewTimers[key];
    previewForce.add(key);
    S.previews[key] = { ...acct, courses: [], loading: true, preview: true, error: '' };
  } else if (!pv) {
    previewForce.add(key);
    S.previews[key] = { ...acct, courses: [], loading: true, preview: true, error: '' };
  }
  if (S.snap) render(S.snap);
  try {
    const r = await api('/api/account/preview', {
      username: acct.username, platform: acct.platform || 'yinghua', refresh: previewForce.has(key),
    });
    previewForce.delete(key);
    if (r.ok && r.account) S.previews[key] = r.account;
    else S.previews[key] = { ...(S.previews[key] || acct), courses: [], loading: false, error: r.error || '加载失败', preview: true };
  } catch (e) {
    previewForce.delete(key);
    S.previews[key] = { ...(S.previews[key] || acct), courses: [], loading: false, error: e.message || String(e), preview: true };
  }
  const cur = S.previews[key];
  if (S.snap) {
    const sel = selectedAccount();
    if (sel && viewKey(sel) === key) render(S.snap);
    else renderChips();
  }
  if (cur && cur.loading) {
    previewTimers[key] = setTimeout(() => { delete previewTimers[key]; loadPreview(acct, false); }, 700);
  }
}
function cancelQrPolling() {
  QR.seq += 1;
  if (QR.timer) { clearTimeout(QR.timer); QR.timer = 0; }
  QR.sid = '';
  return QR.seq;
}
function closeQrModal() {
  cancelQrPolling();
  $('qrModal').classList.remove('open');
  $('qrModal').setAttribute('aria-hidden', 'true');
}
function openQrModal() {
  $('qrModal').classList.add('open');
  $('qrModal').setAttribute('aria-hidden', 'false');
  const box = $('qrModal').querySelector('.sheet-box');
  if (box) box.focus();
  startQr();
}
async function startQr() {
  const my = cancelQrPolling();
  const img = $('qrImage'), status = $('qrStatus'), refresh = $('btnQrRefresh');
  img.style.visibility = 'hidden'; img.removeAttribute('src');
  status.dataset.kind = ''; status.textContent = '正在生成二维码…';
  refresh.disabled = true;
  try {
    const r = await api('/api/qr/start', {});
    if (my !== QR.seq) return;
    if (!r.ok) throw new Error(r.error || '二维码生成失败');
    QR.sid = r.sid;
    img.src = r.image; img.style.visibility = 'visible';
    status.textContent = '请用学习通 App 扫描二维码';
    refresh.disabled = false;
    pollQr(my);
  } catch (e) {
    if (my !== QR.seq) return;
    status.dataset.kind = 'bad'; status.textContent = e.message || String(e);
    refresh.disabled = false;
  }
}
async function pollQr(my) {
  if (my !== QR.seq || !QR.sid) return;
  try {
    const r = await api('/api/qr/poll', { sid: QR.sid });
    if (my !== QR.seq) return;
    const status = $('qrStatus');
    if (!r.ok) {
      status.dataset.kind = 'bad'; status.textContent = r.message || '轮询失败';
    } else if (r.state === 'success') {
      QR.seq += 1; QR.timer = 0; QR.sid = '';
      closeQrModal();
      const account = r.account || { username: r.username || '', platform: 'chaoxing', name: r.display_name || '' };
      toast('扫码登录成功，已自动切换账号', 'ok');
      closeAccountForm();
      closeManage();
      await loadConfig();
      const key = viewKey(account);
      setSelectedView(key);
      $('chips').dataset.sig = '';
      renderChips();
      if (S.snap) render(S.snap);
      loadPreview(account, true);
      return;
    } else if (r.state === 'scanned') {
      status.dataset.kind = 'ok'; status.textContent = r.message || '已扫码，请在手机上确认登录';
    } else if (r.state === 'waiting') {
      status.dataset.kind = ''; status.textContent = r.message || '请用学习通 App 扫描二维码';
    } else if (r.state === 'expired' || r.state === 'cancelled') {
      QR.seq += 1; QR.timer = 0; QR.sid = '';
      status.dataset.kind = 'bad'; status.textContent = r.message || '二维码已失效，请刷新';
      $('qrImage').style.visibility = 'hidden';
      $('btnQrRefresh').disabled = false;
      return;
    } else if (r.state === 'error') {
      status.dataset.kind = 'bad'; status.textContent = r.message || '扫码登录失败';
    }
  } catch (e) {
    if (my !== QR.seq) return;
    const status = $('qrStatus');
    status.dataset.kind = 'bad'; status.textContent = '网络异常：' + (e.message || e);
  }
  if (my === QR.seq) QR.timer = setTimeout(() => pollQr(my), 2000);
}
$('btnCloseQr').addEventListener('click', closeQrModal);
$('btnQrRefresh').addEventListener('click', () => startQr());
$('qrModal').addEventListener('click', (e) => { if (e.target.id === 'qrModal') closeQrModal(); });
$('btnSettings').addEventListener('click', openSettings);
$('btnAddAcc').addEventListener('click', openAddAccount);
$('btnQrTop').addEventListener('click', openQrModal);
$('btnManageAcc').addEventListener('click', openManageAccounts);
$('btnCloseSettings').addEventListener('click', closeSettings);
$('btnCloseSettings2').addEventListener('click', closeSettings);
$('btnCloseForm').addEventListener('click', closeAccountForm);
$('btnFormCancel').addEventListener('click', closeAccountForm);
$('btnCloseManage').addEventListener('click', closeManage);
$('btnManageClose').addEventListener('click', closeManage);
$('settings').addEventListener('click', (e) => { if (e.target.id === 'settings') closeSettings(); });
$('accountForm').addEventListener('click', (e) => { if (e.target.id === 'accountForm') closeAccountForm(); });
$('manage').addEventListener('click', (e) => { if (e.target.id === 'manage') closeManage(); });
$('chips').addEventListener('wheel', (e) => {
  if (!e.deltaY) return;
  e.currentTarget.scrollLeft += e.deltaY;
  e.preventDefault();
}, { passive: false });
$('btnFormSave').addEventListener('click', async () => {
  const btn = $('btnFormSave');
  const card = $('accountFormBox').querySelector('.acc-card');
  if (!card) return;
  const data = collectFormAccount(card);
  if (!data.username) { toast('请填写学号 / 手机号', 'error'); return; }
  btn.disabled = true;
  try {
    const wasAdd = formMode === 'add';
    const r = wasAdd
      ? await api('/api/accounts/add', { account: data })
      : await api('/api/accounts/update', { original: formOriginal, account: data });
    if (!r.ok) throw new Error(r.error || '保存失败');
    const saved = r.account;
    const newKey = viewKey(saved);
    let switchTo = wasAdd;
    if (!wasAdd && formOriginal) {
      const oldKey = viewKey(formOriginal);
      delete S.previews[oldKey];
      clearTimeout(previewTimers[oldKey]); delete previewTimers[oldKey];
      previewForce.delete(oldKey);
      if (selectedView === oldKey) { switchTo = true; setSelectedView(newKey); }
    }
    delete S.previews[newKey];
    clearTimeout(previewTimers[newKey]); delete previewTimers[newKey];
    previewForce.delete(newKey);
    S.cfg.accounts = r.accounts;
    closeAccountForm();
    await loadConfig();
    if (switchTo) {
      setSelectedView(newKey);
      $('chips').dataset.sig = '';
      renderChips();
      if (S.snap) render(S.snap);
      loadPreview(saved, true);
    }
    toast(wasAdd ? '账号已添加并切换' : '账号已更新', 'ok');
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
  btn.disabled = false;
});
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  if ($('qrModal').classList.contains('open')) return closeQrModal();
  if ($('accountForm').classList.contains('open')) return closeAccountForm();
  if ($('manage').classList.contains('open')) return closeManage();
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
  else if (hash === '#manage') openManageAccounts();
  else if (hash === '#accounts') openAddAccount();
  if (hash) history.replaceState(null, '', location.pathname);
  tick();
  ensureInitialPreview();
})();
