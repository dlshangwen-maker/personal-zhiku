'use strict';
/* 画面（上）：外壳、专家圆桌、专家库。只读状态，返回 HTML 字符串。类名全部沿用设计稿 CSS。 */
/*NODE*/ const { D, T, ex, bk, canChat, chatReady, liveBooks, batchEligible, KINDS, KIND_TITLE, TONE, busy } = require('./store');

const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const btn = (label, act, id, cls = '') => '<button class="btn' + (cls ? ' ' + cls : '') + '" data-act="' + act + '"' + (id ? ' data-id="' + esc(id) + '"' : '') + (cls.split(' ').includes('dis') ? ' disabled' : '') + '>' + label + '</button>';
const bind = (path, extra) => ' data-bind="' + path + '" id="' + path.replace(/\./g, '_') + '"' + (extra || '');
const fmtN = n => String(n).replace(/\B(?=(\d{3})+$)/g, ',');
const current = on => on ? ' aria-current="page"' : '';

const ICONS = {
  compose: '<path d="M13 5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8M13.5 15.5l-4.2 1 1-4.2 7.8-7.8 3.2 3.2z"/>',
  chevronDown: '<path d="m6 9 6 6 6-6"/>', lens: '<circle cx="10.8" cy="10.8" r="5.8"/><path d="m15 15 4 4"/>',
  lock: '<rect x="6" y="10" width="12" height="10" rx="2"/><path d="M9 10V7a3 3 0 0 1 6 0v3"/>', sparkle: '<path d="M12 3c0 5 4 9 9 9-5 0-9 4-9 9 0-5-4-9-9-9 5 0 9-4 9-9z"/>',
  mark: '<path d="M3 7c3.2-1.6 6.6-1 9 1.2 2.4-2.2 5.8-2.8 9-1.2v11.5c-3.2-1.6-6.6-1-9 1.2-2.4-2.2-5.8-2.8-9-1.2z"/><path d="M12 8.2v11.5m-5.5-8c.9-.1 1.8.1 2.5.4m6 0c.7-.3 1.6-.5 2.5-.4"/>',
  chat: '<path d="M20.5 11.5a7.8 7.8 0 0 1-8 7.5 8.5 8.5 0 0 1-3-.5L5 20l1.2-3.8a7.2 7.2 0 0 1-1.7-4.7 8 8 0 0 1 16 0Z"/><path d="M9.5 11.5h6"/>',
  experts: '<path d="M15.5 20v-2a3.5 3.5 0 0 0-3.5-3.5H7.5A3.5 3.5 0 0 0 4 18v2m16 0v-2a3.5 3.5 0 0 0-2.8-3.4"/><circle cx="9.8" cy="8" r="3.1"/><path d="M16 5a3.1 3.1 0 0 1 0 6"/>',
  lib: '<rect x="4.5" y="4" width="5" height="16" rx="1"/><path d="M13 5h4.7L21 19l-4.5 1L13 5Z"/>',
  set: '<circle cx="12" cy="12" r="3"/><path d="m10 3-.6 2.3-1.7 1-2.3-.6-2 3.5 1.7 1.7v2.1l-1.7 1.8 2 3.5 2.3-.6 1.7 1L10 21h4l.6-2.3 1.7-1 2.3.6 2-3.5-1.7-1.8v-2.1l1.7-1.7-2-3.5-2.3.6-1.7-1L14 3z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', up: '<path d="M12 19V5m-6 6 6-6 6 6"/>',
  attach: '<path d="m8 13 5.8-5.8a2.2 2.2 0 0 1 3.1 3.1l-7.1 7.1a3.7 3.7 0 1 1-5.2-5.2l7.8-7.8"/>', chevron: '<path d="m9 6 6 6-6 6"/>',
  fold: '<path d="M14 7l-5 5 5 5m5-10-5 5 5 5"/>', unfold: '<path d="m5 7 5 5-5 5m5-10 5 5-5 5"/>',
  grid: '<rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><rect x="14" y="14" width="6" height="6" rx="1"/>',
  list: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.1M4 12h.1M4 18h.1"/>', menu: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>', check: '<path d="m5 12 4 4 10-10"/>',
  paper: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v5h4M9 12h6m-6 4h6"/>',
  graph: '<circle cx="5" cy="12" r="2.2"/><circle cx="17.5" cy="6" r="2.2"/><circle cx="17.5" cy="18" r="2.2"/><path d="m7 11 8.5-4m-8.5 6 8.5 4"/>',
};
const icon = name => '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">' + ICONS[name] + '</svg>';
const iconButton = (glyph, act, name, id = '', extra = '') => '<button class="icon-button' + (extra ? ' ' + extra : '') + '" data-act="' + act + '"' + (id ? ' data-id="' + id + '"' : '') +
  ' aria-label="' + esc(name) + '" title="' + esc(name) + '">' + icon(glyph) + '</button>';

// 默认头像：首字 + 按类型着色。不使用任何人物图。
const avatar = e => '<span class="avatar kind-' + (TONE[e.kind] || 'blue') + '" aria-hidden="true">' + esc(e.char || (e.name || '?')[0]) + '</span>';

const LEVEL_WORD = ['', '很少', '较少', '一般', '较多', '很多'];
function expertise(e) {
  if (!e.dims || !e.dims.length) return '<div class="expertise"><div class="expertise-label">能力维度</div><p class="mu s">依据太少，暂时没有能力维度。</p></div>';
  return '<div class="expertise"><div class="expertise-label">能力维度 <span>按原文出处数计算</span></div>' + e.dims.map(d =>
    '<div class="ability" title="来自 ' + d.quote_count + ' 处原文 · ' + d.author_count + ' 位作者"><span>' + esc(d.name) + '</span><span class="ability-track" aria-label="' + d.level + ' / 5，来自 ' + d.quote_count +
    ' 处原文 · ' + d.author_count + ' 位作者">' + [1, 2, 3, 4, 5].map(i => '<i' + (i <= d.level ? ' class="filled"' : '') + '></i>').join('') + '</span></div>').join('') + '</div>';
}
const limitedNote = e => !e.limited || !e.n ? '' : e.au === 0 ? '<p class="limited">这些资料没有标注作者，作者数无法统计，请在资料库里补上作者。</p>' : '<p class="limited">依据有限：目前只来自 1 位作者，观点可能偏窄。</p>';

function railView(S) {
  const names = { chat: '专家圆桌', exp: '专家库', lib: '资料库', set: '设置' };
  const nav = (id, glyph) => '<button class="nv' + (S.page === id ? ' on' : '') + '" data-act="nav" data-id="' + id + '"' + current(S.page === id) + '>' + icon(glyph) + '<span>' + names[id] + '</span></button>';
  const running = taskItems(S).length;
  const tasks = '<div class="rel task-anchor"><button class="nv' + (S.taskOpen ? ' on' : '') + '" data-act="toggleTasks" aria-expanded="' + S.taskOpen + '">' + icon('sparkle') + '<span>后台任务' + (running ? '（' + running + '）' : '') + '</span></button>' +
    (S.taskOpen ? taskPop(S) : '') + '</div>';
  return '<aside class="rail"' + (dialogOpen(S) ? ' inert' : '') + '><button class="identity" data-act="nav" data-id="chat" aria-label="个人智库"><span class="brand-mark" aria-hidden="true"></span><strong>个人智库</strong></button>' +
    '<nav aria-label="主导航" class="primary-nav">' + nav('chat', 'chat') + nav('exp', 'experts') + nav('lib', 'lib') + '</nav><div class="rail-bottom">' + tasks + nav('set', 'set') + '</div></aside>';
}
const dialogOpen = S => Boolean(S.confirm || S.importOpen || S.production || S.picker);

// 后台任务：直接来自后端的任务列表（资料处理、专家生成/进化、资料生产）
function taskItems(S) { return (S.tasksRemote || []).filter(t => t.state === 'running'); }
function taskPop(S) {
  const all = S.tasksRemote || [];
  const rows = all.map(t => '<div class="task-row"><b>' + esc(t.label) + '</b><div class="mu s">' + (t.state === 'failed' ? '失败' : esc(t.step || '进行中') + ' · ' + (t.progress || 0) + '%') + '</div>' +
    (t.state === 'running' ? '<div class="prog sm"><i style="width:' + (t.progress || 0) + '%"></i></div>' : '') + (t.err ? '<div class="errt">' + esc(t.err) + '</div>' : '') + '</div>').join('');
  return '<div class="pop task-pop" role="dialog" aria-label="后台任务"><h4>后台任务</h4>' + (rows || '<p class="mu s">现在没有后台任务。</p>') + '</div>';
}

function historyView(S) {
  const toggle = iconButton(S.historyCollapsed ? 'unfold' : 'fold', 'toggleHistory', S.historyCollapsed ? '展开对话历史' : '收起对话历史');
  if (S.historyCollapsed) return '<aside class="history collapsed" aria-label="对话历史">' + toggle + iconButton('compose', 'newChat', '新建对话') + '</aside>';
  const hist = S.threads.map(h => {
    if (S.historyEdit && S.historyEdit.id === h.id) return '<div class="history-edit"><input id="historyEdit_title" data-bind="historyEdit.title" aria-label="对话名称" value="' + esc(S.historyEdit.title) + '">' +
      '<div class="acts">' + btn('取消', 'threadCancel') + btn('保存', 'threadSave', '', 'pri') + '</div>' + (S.historyEdit.error ? '<p class="errt">' + esc(S.historyEdit.error) + '</p>' : '') + '</div>';
    const menu = S.historyOpen === h.id ? '<div class="history-menu">' + btn('重命名', 'threadRename', h.id) + btn('删除', 'threadDeleteAsk', h.id, h.running ? 'dis' : 'dangero') + '</div>' : '';
    return '<div class="history-row"><button class="hi' + (h.id === S.active ? ' on' : '') + '" data-act="openThread" data-id="' + h.id + '"' + current(h.id === S.active) + ' title="' + esc(h.title) + '">' + icon('chat') + '<span>' + esc(h.title) + '</span></button>' +
      iconButton('menu', 'threadMenu', '管理对话：' + h.title, h.id, 'history-more') + menu + '</div>';
  }).join('');
  return '<aside class="history" aria-label="对话历史"><div class="history-head"><h2>对话历史</h2>' + toggle + '</div>' + btn(icon('compose') + '新建对话', 'newChat', '', 'new-thread') + '<div class="history-list">' + hist + '</div></aside>';
}

function sheet(title, close, content, footer, wide = false, label = title) {
  return '<div class="shade"><div class="sheet' + (wide ? ' wide' : '') + '" role="dialog" aria-modal="true" aria-label="' + esc(label) + '"><header class="sheet-head"><h3>' + esc(title) + '</h3>' + iconButton('close', close, '关闭') +
    '</header><div class="sheet-body">' + content + '</div><footer class="srow">' + footer + '</footer></div></div>';
}
function drawer(title, close, content, extra = '') {
  return '<aside class="panel' + (extra ? ' ' + extra : '') + '" aria-label="' + esc(title) + '"><header class="drawer-head"><h3>' + esc(title) + '</h3>' + iconButton('close', close, '关闭') + '</header><div class="drawer-body">' + content + '</div></aside>';
}

function seg(it, S) {
  if (it.x !== undefined) return esc(it.x);
  if (it.s) return '<button class="tag t-src" data-act="openSrc" data-id="' + it.s + '">原文</button>';
  if (it.i) return '<button class="tag t-inf" data-act="openInfer" data-id="' + it.i + '">推断</button>';
  if (it.n) return '<span class="tag t-none">无依据</span>';
  if (it.m) return D.NOTES[it.m] ? '<button class="tag t-mine" data-act="openNote" data-id="' + it.m + '">你的笔记</button>' : '<span class="tag t-none">笔记已删除</span>';
  return '';
}
const modelReady = (S, t) => S.hasModel && S.modelList.length > 0;
const modelFor = (S, t) => S.modelList.find(m => m.id === t.modelId) || S.modelList[0] || null;

function rosterView(S, t) {
  const selected = t.experts.filter(id => ex(id) && canChat(ex(id))), ready = chatReady();
  if (S.seatsCollapsed && !S.sideOpen) return '<div class="seat-strip">' + iconButton('fold', 'collapseSeats', '展开专家席') + '<div class="strip-faces">' +
    selected.map(id => '<span title="' + esc(ex(id).name) + '" role="img" aria-label="' + esc(ex(id).name) + '">' + avatar(ex(id)) + '</span>').join('') + '</div></div>';
  const groups = KINDS.map(kind => {
    const items = ready.filter(e => e.kind === kind);
    if (!items.length) return '';
    return '<section class="seat-group"><h3>' + KIND_TITLE[kind] + '</h3>' + items.map(e => {
      const on = selected.includes(e.id);
      return '<button type="button" class="seat-card tone-' + (TONE[e.kind] || 'blue') + (on ? ' on' : '') + '" data-act="toggleRoster" data-id="' + e.id + '" aria-pressed="' + on + '" aria-label="' + esc(e.name) + '" title="' + esc(e.tagline) + '">' + avatar(e) +
        '<span class="seat-card-copy"><strong>' + esc(e.name) + '</strong><small>' + esc((e.dims[0] && e.dims[0].name) || e.tagline || KIND_TITLE[e.kind]) + '</small></span><span class="seat-check" aria-hidden="true">' + (on ? icon('check') : icon('plus')) + '</span></button>';
    }).join('') + '</section>';
  }).join('');
  return '<div class="roster"><div class="roster-title"><h2>专家席</h2>' + iconButton('unfold', 'collapseSeats', '收起专家席', '', 'desk-seat') + iconButton('close', 'toggleSide', '关闭专家席', '', 'handset') + '</div>' +
    '<div class="seat-summary"><div class="seat-faces">' + selected.slice(0, 4).map(id => avatar(ex(id))).join('') + '</div><span>已选 <strong>' + selected.length + '</strong> 位专家</span></div>' +
    '<div class="roster-list">' + (groups || '<p class="mu s">生成后的专家会出现在这里。</p>') + '</div></div>';
}

function answerView(S, m, t) {
  const e = ex(m.ex) || { name: '专家', char: '?', kind: '领域' };
  const head = '<div class="who">' + avatar(e) + '<strong>' + esc(e.name) + '</strong></div>';
  if (m.st === 'pending') return '<div class="ans">' + head + '<div class="pend"><i></i><i></i><i></i> 正在回答…</div></div>';
  if (m.st === 'error' || m.st === 'stopped' && !m.answer.length) return '<div class="ans">' + head + '<div class="err">' + esc(m.error || (m.st === 'stopped' ? '已停止。' : '没有收到回答。')) + btn('重试', 'retry', m.id, t.running || !canChat(e) || !modelReady(S, t) ? 'dis' : '') + '</div></div>';
  const body = m.answer.map(p => '<p>' + p.map(s => seg(s, S)).join('') + '</p>').join('');
  const foot = '<div class="foot">' + (m.st === 'stopped' ? '<span class="mu">已停止</span>' : '') + '<button class="lnk" data-act="copy" data-id="' + m.id + '">复制</button>' +
    '<button class="lnk" data-act="regen" data-id="' + m.id + '"' + (t.running || !canChat(e) || !modelReady(S, t) ? ' disabled' : '') + '>重新生成</button></div>';
  return '<div class="ans">' + head + body + foot + '</div>';
}
function questionView(S, m) {
  const notes = (m.assets || []).map(id => D.NOTES[id] ? '<button class="tag t-mine" data-act="openNote" data-id="' + id + '">你的笔记</button>' : '<span class="tag t-none">笔记已删除</span>').join('');
  return '<div class="question"><span class="question-label">你的提问</span><div class="me">' + esc(m.text) + (notes ? '<div class="att">' + notes + '</div>' : '') + '</div></div>';
}

function pickerView(S) {
  const picker = S.picker;
  if (!picker) return '';
  const personal = picker.section === 'personal', query = picker.query.trim().toLowerCase();
  const books = liveBooks().filter(b => b.st === 'done').map(b => ({ id: b.id, title: b.title, type: b.kind, meta: b.author || '—' }));
  const outputs = S.outputs.filter(o => o.status === 'done').map(o => ({ id: o.id, title: o.title, type: o.type, meta: '' , art: o.type }));
  const available = (personal ? books : outputs).filter(i => [i.title, i.type, i.meta].join(' ').toLowerCase().includes(query));
  const checked = personal ? picker.sources : picker.outputs;
  const rows = available.map(i => '<label class="picker-row"><span class="picker-name"><input type="checkbox" data-act="pickerToggle" data-id="' + i.id + '" aria-label="' + esc(i.title) + '"' + (checked.includes(i.id) ? ' checked' : '') + '>' +
    '<span class="picker-doc">' + icon('paper') + '</span><strong>' + esc(i.title) + '</strong></span><span>' + esc(i.type) + '</span><span>' + esc(i.meta) + '</span></label>').join('');
  const filters = [['personal', '个人资料'], ['knowledge', '知识资产']].map(([id, l]) => '<button class="' + (picker.section === id ? 'on' : '') + '" data-act="pickerTab" data-id="' + id + '" aria-pressed="' + (picker.section === id) + '">' + l + '</button>').join('');
  const content = '<p class="notice">选择的资料会作为这次提问的参考，仅在你点“发送”后才发给你选的模型。</p><div class="picker-filters"><div class="seg2">' + filters + '</div><label class="picker-search">' + icon('lens') +
    '<input id="pickerQuery" data-bind="picker.query" type="search" value="' + esc(picker.query) + '" placeholder="搜索资料或资产" aria-label="搜索资料或资产"></label></div><div class="picker-table" data-section="' + picker.section + '"><div class="picker-row picker-columns"><span>名称</span><span>类型</span><span>' +
    (personal ? '作者' : '') + '</span></div>' + (rows || '<p class="picker-empty">' + (query ? '没有匹配的内容。' : personal ? '暂无可用资料。' : '暂无已生成的知识资产。') + '</p>') + '</div>';
  const count = picker.sources.length + picker.outputs.length;
  return sheet('从资料库选择', 'pickerClose', content, '<span class="picker-count">已选择 <strong>' + count + '</strong> 项</span><span class="sp"></span>' + btn('取消', 'pickerClose') + btn('确认添加', 'pickerConfirm', '', 'pri'), true).replace('sheet wide', 'sheet wide library-picker');
}

function modelMenu(S, cur) {
  const groups = {};
  S.modelList.forEach(m => (groups[m.provider_name] = groups[m.provider_name] || []).push(m));
  return '<div class="pop compose-pop model-pop" id="model-options" aria-label="选择模型">' + Object.keys(groups).map(name => '<div class="model-group"><div class="model-group-name">' + esc(name) + '</div>' +
    groups[name].map(m => '<button class="pi model-option' + (cur && m.id === cur.id ? ' on' : '') + '" data-act="selectModel" data-id="' + esc(m.id) + '"><span>' + esc(m.name) + '</span><span class="sp"></span>' + (cur && m.id === cur.id ? icon('check') : '') + '</button>').join('') + '</div>').join('') +
    '<button class="pi model-manage" data-act="openModelSettings">' + icon('set') + '模型管理</button></div>';
}

function composerView(S, t, selected, enabled) {
  const model = modelFor(S, t), menuOpen = S.composerPop === 'models';
  const chip = (title, id, act) => '<span class="chip">' + icon('paper') + esc(title) + '<button class="x" data-act="' + act + '" data-id="' + id + '" aria-label="移除' + esc(title) + '">×</button></span>';
  const attached = [...t.sources.filter(id => bk(id) && !bk(id).deleted).map(id => chip(bk(id).title, id, 'toggleSource')), ...t.outputs.map(id => { const o = S.outputs.find(x => x.id === id); return o ? chip(o.title, id, 'detachOutput') : ''; })].join('');
  const notes = t.assets.filter(id => D.NOTES[id]).map(id => '<span class="chip mine">' + esc((D.NOTES[id].note || D.NOTES[id].q).slice(0, 18)) + '<button class="x" data-act="detach" data-id="' + id + '" aria-label="移除笔记">×</button></span>').join('');
  const canSend = enabled && selected.length;
  const sourceNote = t.sources.length || t.outputs.length ? '<p class="notice">整份资料和产物作为附件的功能首批还没做：现在只有划线和想法会随问题发给专家。</p>' : '';
  return '<div class="bar">' + (!enabled ? '<div class="chat-notice">请先在设置中配置模型。' + btn('去设置', 'openModelSettings') + '</div>' : '') + '<div class="composer">' + (attached || notes ? '<div class="chips composer-attached">' + attached + notes + '</div>' : '') + sourceNote +
    '<textarea id="q" rows="2" data-bind="draft" aria-label="提问" placeholder="' + (!enabled ? '请先配置模型' : selected.length ? '向席上的专家提问…' : '请先选择一位专家') + '"' + (canSend ? '' : ' disabled') + '>' + esc(t.draft) + '</textarea>' +
    '<div class="compose-tools"><button class="btn compose-control" data-act="pickerOpen" aria-haspopup="dialog">' + icon('attach') + '资料</button><span class="sp"></span><span class="rel model-anchor"><button class="btn compose-control model-trigger" id="model-trigger" data-act="composerPop" data-id="models" aria-expanded="' + menuOpen + '"><span>' +
    esc(model ? model.name : '选择模型') + '</span>' + icon('chevronDown') + '</button>' + (menuOpen ? modelMenu(S, model) : '') + '</span>' + (t.running ? btn('停止', 'stop', '', 'danger') : btn('发送' + icon('up'), 'send', '', canSend ? 'pri send' : 'pri send dis')) + '</div></div></div>';
}

function chatView(S) {
  const t = T(), selected = t.experts.filter(id => ex(id) && canChat(ex(id))), ready = chatReady(), noExperts = !ready.length;
  const empty = !t.msgs.length ? '<div class="empty roundtable-empty">' + (!noExperts ? '<div class="empty-portraits">' + ready.slice(0, 3).map(avatar).join('') + '</div>' : '') +
    '<h2>' + (noExperts ? '请先生成一位专家' : selected.length ? '想向专家请教什么？' : '选择一位专家') + '</h2><p>让读过的知识，成为坐在你身边的智囊。</p>' + (noExperts ? btn('前往专家库', 'nav', 'exp', 'pri') : '') + '</div>' : '';
  const messages = t.msgs.map(m => m.role === 'me' ? questionView(S, m) : answerView(S, m, t)).join('');
  return '<section class="page chat-page">' + historyView(S) + '<div class="col chat-col"><header class="roundtable-head"><div class="roundtable-copy"><h1 title="' + esc(t.title) + '">' + esc(t.title) + '</h1></div><div class="hero-meta">' +
    (selected.length ? '<span class="hero-seats">' + selected.slice(0, 4).map(id => avatar(ex(id))).join('') + '</span>' : '') + '<span>' + selected.length + ' 位专家参与</span></div>' + iconButton('experts', 'toggleSide', '打开专家席', '', 'handset') + '</header>' +
    '<div class="decl">基于多位作者公开内容的综合。专家及头像均为虚构，不代表任何一位本人。</div><div class="msgs" id="msgs" data-thread="' + t.id + '"><div class="transcript">' + messages + empty + '</div></div>' + composerView(S, t, selected, modelReady(S, t)) + '</div>' +
    '<aside class="seat-pane' + (S.sideOpen ? ' open' : '') + (S.seatsCollapsed ? ' is-collapsed' : '') + ((S.panel || S.preview) ? ' obscured' : '') + '" aria-label="专家席">' + rosterView(S, t) + '</aside></section>';
}

function expertStatus(e) {
  const states = { ready: ['', '已生成'], growable: ['up', '可进化'], suggest: ['', '可生成'], generating: ['run', '生成中'], growing: ['run', '进化中'], deleted: ['', '已删除'] };
  const [tone, label] = states[e.st], symbol = { ready: 'check', growable: 'sparkle', suggest: 'lock' }[e.st];
  return '<span class="st ' + tone + ' status-' + e.st + '">' + (symbol ? icon(symbol) : '') + label + '</span>';
}
function expertRenameView(S, e) {
  const edit = S.renaming;
  if (!edit || edit.id !== e.id) return '';
  return '<div class="ren"><input id="rn" data-bind="rename" aria-label="专家名称" value="' + esc(edit.v) + '">' + btn('取消', 'renameCancel') + btn('保存', 'renameSave', '', 'pri') + (edit.err ? '<div class="errt">' + esc(edit.err) + '</div>' : '') + '</div>';
}
function expertGrowthView(S, e) {
  const info = S.expertInfo[e.id];
  if (e.st !== 'growable' || S.openGrow !== e.id || !info || !info.preview) return '';
  const p = info.preview, text = p.delta >= 0 ? '资料有新增，依据节点从 ' + p.before + ' 个变为 ' + p.after + ' 个（新增 ' + p.delta + ' 个）。' : '有资料被删除，依据节点从 ' + p.before + ' 个变为 ' + p.after + ' 个，需要去掉 ' + (-p.delta) + ' 个节点的影响。';
  return '<div class="grow">' + text + '点“更新”才开始进化。' + btn('更新', 'grow', e.id, 'pri') + '</div>';
}

function cardView(S, e) {
  const checked = S.batch.includes(e.id), isBusy = busy(e), inDrawer = S.panel && S.panel.k === 'exp' && S.panel.id === e.id;
  const edit = S.renaming && S.renaming.id === e.id && !inDrawer ? expertRenameView(S, e) : '';
  const actions = e.st === 'suggest' ? btn('生成', 'gen', e.id, S.hasModel ? 'pri' : 'dis') : isBusy ? '' : btn('请教该专家', 'pickExpert', e.id, 'pri') + btn('详情', 'openExpert', e.id) + (e.st === 'growable' ? btn('进化', 'toggleGrow', e.id) : '');
  const progress = isBusy ? '<div class="prog"><i style="width:' + (e.pg || 0) + '%"></i></div><div class="mu s">' + (e.pg || 0) + '%，可以继续做别的事</div>' : '';
  const picture = '<div class="character-art"><div class="character-image" aria-hidden="true">' + avatar(e) + '</div><div class="character-top">' + expertStatus(e) + '<label class="character-select" title="选择' + esc(e.name) + '"><input type="checkbox" data-act="expertSelect" data-id="' + e.id + '" aria-label="选择' + esc(e.name) + '"' + (checked ? ' checked' : '') + (isBusy ? ' disabled' : '') + '></label></div></div>';
  return '<article class="character tone-' + (TONE[e.kind] || 'blue') + ' character-' + e.st + (checked ? ' selected' : '') + '">' + picture + '<div class="character-body">' +
    (edit || '<header class="character-name"><h3>' + esc(e.name) + '</h3><span>' + KIND_TITLE[e.kind] + '</span><span class="list-status">' + expertStatus(e) + '</span></header>') +
    '<p class="character-line">' + esc(e.tagline || (e.st === 'suggest' ? '依据足够，可以生成' : '')) + '</p><div class="character-meta">' + e.au + ' 位作者 · ' + e.n + ' 个依据节点</div>' + limitedNote(e) + expertise(e) + progress + (inDrawer ? '' : expertGrowthView(S, e)) +
    '<div class="character-actions">' + actions + '</div></div></article>';
}

function expView(S) {
  const category = S.expertCategory || 'all', live = S.experts.filter(e => e.st !== 'deleted'), deleted = S.experts.filter(e => e.st === 'deleted');
  const list = live.filter(e => category === 'all' || category === e.kind);
  const filters = [['all', '全部'], ...KINDS.map(k => [k, KIND_TITLE[k]])].map(([id, l]) => '<button class="chipf' + (id === category ? ' on' : '') + '" data-act="expertCategory" data-id="' + id + '">' + l + '</button>').join('');
  const layout = '<div class="seg2"><button class="' + (S.expertsLayout === 'cards' ? 'on' : '') + '" data-act="expertLayout" data-id="cards">' + icon('grid') + ' 人物卡</button><button class="' + (S.expertsLayout === 'list' ? 'on' : '') + '" data-act="expertLayout" data-id="list">' + icon('list') + ' 列表</button></div>';
  const batch = S.batch.length > 1 ? '<div class="batchbar"><span class="mu">已选择 ' + S.batch.length + ' 位专家</span><span class="sp"></span>' +
    [['consult', '请教', 'pri'], ['generate', '生成', ''], ['evolve', '进化', ''], ['delete', '删除', 'dangero']].map(([id, name, v]) => { const c = batchEligible(id).length; return btn(name + ' ' + c, 'expertBatch', id, v + (c ? '' : ' dis')); }).join('') + '</div>' : '';
  const recover = '<div class="sh dh"><button class="lnk" data-act="toggleDeleted">已删除（' + deleted.length + '）' + (S.showDeleted ? ' ▾' : ' ▸') + '</button></div>' +
    (S.showDeleted ? deleted.map(e => '<div class="deleted-expert">' + avatar(e) + '<strong>' + esc(e.name) + '</strong><span class="sp"></span>' + btn('恢复', 'restore', e.id) + '</div>').join('') : '');
  const emptyMsg = S.books.some(b => !b.deleted && b.st === 'done') ? '还没有专家。点“从图谱列出可生成的专家”，软件会按已有资料给出建议。' : '还没有专家。先在资料库导入并处理资料。';
  return '<section class="page"><div class="wrap expert-directory"><header class="page-heading"><h1>专家库</h1><p>检查专家的知识边界，选择适合这次问题的视角。</p>' + btn(icon('sparkle') + '从图谱列出可生成的专家', 'suggestExperts', '', S.nodes.length ? '' : 'dis') + '</header><div class="expert-tools"><div class="expert-filters">' + filters + '</div>' + layout + '</div>' +
    batch + (S.batchNotice ? '<p class="notice">' + esc(S.batchNotice) + '</p>' : '') + '<div class="characters ' + S.expertsLayout + '">' + (list.length ? list.map(e => cardView(S, e)).join('') : '<div class="empty"><p>' + emptyMsg + '</p></div>') + '</div>' + recover + '</div></section>';
}

if (typeof module !== 'undefined') module.exports = { esc, btn, bind, fmtN, icon, iconButton, avatar, sheet, drawer, seg, expertise, expertRenameView, expertGrowthView, limitedNote, railView, chatView, expView, pickerView, dialogOpen, taskItems, expertStatus, current };
