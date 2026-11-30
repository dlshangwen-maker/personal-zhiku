'use strict';
/* 画面（下）：资料库、图谱、设置、抽屉、确认框、导入、资料生产，以及总入口 view()。 */
/*NODE*/ const { D, T, ex, bk, canChat, chatReady, liveBooks, liveNodes, bookTitle, posText, TYPES, KIND_TITLE, OUT_KINDS, USAGE_TASKS, SRC_STEPS } = require('./store');
/*NODE*/ const { esc, btn, bind, fmtN, icon, iconButton, avatar, sheet, drawer, expertise, expertRenameView, expertGrowthView, limitedNote, railView, chatView, expView, pickerView, dialogOpen, current } = require('./views_a');

const nodesOf = (S, b) => S.nodes.filter(n => D.SRC[n.src] && D.SRC[n.src].b === b.id);
const marksList = () => Object.values(D.NOTES);
const fromOf = m => { const b = bk(m.book); return b ? bookTitle(b) + ' · ' + posText(b, m.ch, m.p) : '（资料已删除）'; };

function statusCell(b) {
  if (b.st === 'waiting') return '<span class="st up">等待接入模型</span>';
  if (b.st === 'processing') { const i = Math.max(0, SRC_STEPS.indexOf(b.step)); return '<div>处理中 · ' + esc(b.step || '准备') + (i >= 0 && b.step ? ' ' + (i + 1) + '/5' : '') + '</div><div class="prog sm"><i style="width:' + b.pg + '%"></i></div>'; }
  if (b.st === 'failed') return '<div class="errt">失败：' + esc(b.fail) + '</div>';
  return '<span class="done-status"><i></i>已完成</span>';
}

function libList(S) {
  const live = liveBooks(), del = S.books.filter(b => b.deleted), q = S.sourceQuery.trim().toLowerCase();
  const rows = live.filter(b => (b.title + ' ' + b.kind + ' ' + b.author).toLowerCase().includes(q)).map(b => {
    const acts = b.st === 'done' ? btn('打开', 'openBook', b.id) + btn('删除', 'bookDelAsk', b.id)
      : b.st === 'failed' ? (b.perm ? '' : btn('重试', 'retryBook', b.id)) + btn('移除', 'removeBook', b.id)
      : b.st === 'waiting' ? btn('删除', 'bookDelAsk', b.id) : '<span class="mu">后台处理，可以先做别的</span>';
    return '<tr><td><div class="document"><span class="document-icon">' + icon('paper') + '</span><div><b>' + esc(b.title) + '</b><div class="mu s">' + esc(b.author) + ' · ' + esc(b.kind) + ' · ' + esc((b.fmt || '').toUpperCase()) + '</div></div></div></td><td>' + statusCell(b) + '</td><td class="mu">' + b.imported + '</td><td>' + (b.st === 'done' ? b.nodes : '—') + '</td><td class="ra">' + acts + '</td></tr>';
  }).join('');
  const waiting = live.some(b => b.st === 'waiting');
  const note = waiting ? '<p class="notice">有资料在等待处理。' + (S.hasModel ? btn('开始处理', 'startWaiting', '', 'pri') : '先到设置里接入一个模型。') + '</p>' : '';
  const table = live.length ? note + '<table class="tb"><tr><th>资料</th><th>状态</th><th>导入</th><th>节点</th><th></th></tr>' + (rows || '<tr><td colspan="5" class="mu">没有符合搜索条件的资料。</td></tr>') + '</table>'
    : '<div class="empty"><p>资料库是空的。导入一本书或一份文章，开始蒸馏。</p>' + btn('导入', 'importOpen', '', 'pri') + '</div>';
  const delSec = '<div class="sh dh"><button class="lnk" data-act="toggleDelBooks">已删除（' + del.length + '）' + (S.showDelBooks ? ' ▾' : ' ▸') + '</button></div>' +
    (S.showDelBooks ? (del.length ? '<table class="tb">' + del.map(b => '<tr class="dim"><td><b>' + esc(b.title) + '</b><div class="mu s">' + esc(b.author) + '</div></td><td class="mu">删除期间，它的节点不参与专家</td><td class="ra">' + btn('恢复', 'bookRestore', b.id) + btn('彻底删除', 'bookHardAsk', b.id, 'dangero') + '</td></tr>').join('') + '</table>' : '<div class="mu">没有已删除的资料。</div>') : '');
  return table + delSec;
}

function libDetail(S, b) {
  const me = S.metaEdit && S.metaEdit.id === b.id;
  const head = me ? '<div class="ren"><input id="metaEdit_title" data-bind="metaEdit.title" value="' + esc(S.metaEdit.title) + '" aria-label="标题"><input id="metaEdit_author" data-bind="metaEdit.author" value="' + esc(S.metaEdit.author) + '" aria-label="作者">' + btn('保存', 'metaSave', '', 'pri') + btn('取消', 'metaCancel') + (S.metaEdit.err ? '<div class="errt">' + esc(S.metaEdit.err) + '</div>' : '') + '</div>'
    : '<h2 class="dt">' + esc(b.title) + '</h2><span class="mu">' + esc(b.author) + ' · ' + esc(b.kind) + '</span>' + btn('编辑', 'metaStart', b.id) + btn('删除', 'bookDelAsk', b.id);
  const tabs = '<div class="tabs"><button class="' + (S.dtab === 'orig' ? 'on' : '') + '" data-act="dtab" data-id="orig">原文</button><button class="' + (S.dtab === 'gen' ? 'on' : '') + '" data-act="dtab" data-id="gen">生成的资产</button></div>';
  let body;
  if (S.dtab === 'orig') {
    const list = b.chapters.map((c, i) => '<button class="ci' + (i === S.ch ? ' on' : '') + '" data-act="chap" data-id="' + i + '">' + esc(c.title) + '</button>').join('');
    const ch = b.chapters[S.ch] || { title: '', paras: [] }, ci = S.ch;
    const ps = ch.paras.map((raw, k) => {
      const pi = k + 1, ms = marksList().filter(m => m.book === b.id && m.ch === ci + 1 && m.p === pi);
      const pos = ms.map(m => ({ m, i: raw.indexOf(m.q) })).filter(x => x.i >= 0).sort((x, y) => x.i - y.i);
      let h = '', c = 0;
      pos.forEach(({ m, i }) => { if (i < c) return; h += esc(raw.slice(c, i)) + '<mark class="hl' + (m.kind === '想法' ? ' th' : '') + '">' + esc(m.q) + '</mark>' + (m.kind === '想法' ? '<button class="tag t-mine" data-act="openNote" data-id="' + m.id + '">想法</button>' : ''); c = i + m.q.length; });
      h += esc(raw.slice(c));
      const on = S.hl && S.hl.ch === ci && S.hl.p === pi;
      const pn = nodesOf(S, b).filter(n => D.SRC[n.src].ch === ci + 1 && D.SRC[n.src].p === pi);
      const nodeMark = pn.length ? '<button class="nmark" data-act="openNode" data-id="' + pn[0].id + '" aria-label="看这段的节点">' + pn.length + ' 个节点</button>' : '';
      return '<p class="para' + (on ? ' on' : '') + '" data-book="' + b.id + '" data-ch="' + (ci + 1) + '" data-p="' + pi + '"><span class="pn">' + pi + '</span>' + h + nodeMark + '</p>';
    }).join('');
    const sel = S.selTxt ? '<div class="selbar"><span class="mu">已选中</span><span class="q">“' + esc(S.selTxt.text.length > 28 ? S.selTxt.text.slice(0, 28) + '…' : S.selTxt.text) + '”</span>' + btn('划线', 'highlight', '', 'pri') + btn('写想法', 'noteStart') + btn('取消', 'clearSel') + '</div>' : '';
    const ne = S.noteEdit ? '<div class="selbar col2"><div class="q">“' + esc(S.noteEdit.q.length > 40 ? S.noteEdit.q.slice(0, 40) + '…' : S.noteEdit.q) + '”</div><textarea id="noteEdit_v" rows="2" data-bind="noteEdit.v" placeholder="写下你的想法">' + esc(S.noteEdit.v) + '</textarea><div class="srow">' + (S.noteEdit.err ? '<span class="errt">' + esc(S.noteEdit.err) + '</span>' : '') + btn('取消', 'noteCancel') + btn('保存', 'noteSave', '', 'pri') + '</div></div>' : '';
    body = '<div class="reader"><aside class="chs">' + list + '</aside><article class="txt"><h3 class="ch">' + esc(ch.title) + '</h3><div class="mu s hint">选中一段文字，可以划线或写想法。</div>' + ps + '</article>' + sel + ne + '</div>';
  } else {
    const ns = nodesOf(S, b), sm = b.summary, by = (sm && sm.by_kind) || {};
    const summary = '<div class="sum"><h3>这份资料能产出什么、不能产出什么</h3><div class="kv">' + esc(b.explain || '暂无说明。') + '</div>' + (ns.length ? '<div class="kv">节点：' + TYPES.map(t => t + ' ' + (by[t] || 0)).join('，') + '。</div>' : '') + '</div>';
    const groups = TYPES.map(tp => { const l = ns.filter(n => n.tp === tp); return l.length ? '<div class="sh">' + tp + '（' + l.length + '）</div>' + l.map(n => '<div class="nrow2"><button class="nrow" data-act="openInLib" data-id="' + n.src + '"><span class="ty">' + n.tp + '</span>' + esc(n.t) + '<span class="mu"> · ' + posText(b, D.SRC[n.src].ch, D.SRC[n.src].p) + '</span></button></div>').join('') : ''; }).join('');
    body = '<div class="wrap">' + summary + (groups || '<div class="mu mt">还没有节点。</div>') + '</div>';
  }
  return '<div class="col"><div class="dhead"><button class="lnk" data-act="backList">‹ 资料库</button>' + head + '</div>' + tabs + body + '</div>';
}

function libMine(S) {
  const q = (S.mineQ || '').trim(), all = marksList(), withMarks = [...new Set(all.map(m => m.book))].filter(id => bk(id));
  const list = all.filter(m => (S.mineBook === 'all' || m.book === S.mineBook) && (!q || (m.q + m.note).includes(q)));
  const chips = '<div class="gbar"><input id="mineQ" data-bind="mineQ" value="' + esc(S.mineQ) + '" placeholder="搜索划线和想法"><button class="chipf' + (S.mineBook === 'all' ? ' on' : '') + '" data-act="mineBook" data-id="all">全部</button>' +
    withMarks.map(id => '<button class="chipf' + (S.mineBook === id ? ' on' : '') + '" data-act="mineBook" data-id="' + id + '">' + esc(bk(id).title) + '</button>').join('') + '</div>';
  const items = list.map(m => '<div class="mk"><blockquote class="' + (m.kind === '想法' ? 'mine' : 'hlq') + '">' + esc(m.q) + '</blockquote>' + (m.note ? '<div class="mn">' + esc(m.note) + '</div>' : '') + '<div class="kv">' + esc(fromOf(m)) + '</div><div class="acts">' +
    btn('回到原文', 'openInLib', m.id) + btn('拿去问专家', 'askWith', m.id, 'pri') + btn('删除', 'markDelAsk', m.id) + '</div></div>').join('');
  const empty = !all.length ? '还没有划线和想法。在资料的原文里选中文字，就可以划线或写想法。' : '没有符合筛选的划线和想法。';
  return chips + '<div class="wrap">' + (items || '<div class="empty"><p>' + empty + '</p></div>') + '</div>';
}

function libTabs(S) {
  const graph = S.libSec === 'books' && S.libView !== 'list';
  const nav = (label, act, id, on, glyph) => '<button class="' + (on ? 'on' : '') + '" data-act="' + act + '" data-id="' + id + '"' + current(on) + '>' + icon(glyph) + label + '</button>';
  return '<header class="page-heading library-heading"><div><h1>资料库</h1><p>导入资料、查看蒸馏结果，回到原文核对依据。</p></div>' + btn(icon('plus') + '导入', 'importOpen', '', 'pri library-import') + '</header>' +
    '<div class="tabs top library-tabs">' + nav('个人资料', S.libSec === 'mine' ? 'libSec' : 'libViewSet', S.libSec === 'mine' ? 'books' : 'list', !graph && S.libSec === 'books', 'paper') +
    nav('知识资产', 'libSec', ['mine', 'produce'].includes(S.libSec) ? S.libSec : 'produce', ['mine', 'produce'].includes(S.libSec), 'mark') + nav('知识图谱', 'libViewSet', 'graph', graph, 'graph') + '</div>';
}

function libView(S) {
  const b = S.book ? bk(S.book) : null;
  if (S.libView === 'graph' && S.libSec === 'books' && !b) return '<section class="page"><div class="col' + (S.libGraphFull ? ' gfullwrap' : '') + '">' + (S.libGraphFull ? '' : libTabs(S)) + libGraphPage(S) + '</div></section>';
  let body;
  if (S.libSec === 'produce' || S.libSec === 'mine') {
    const toggle = '<div class="asset-switch"><div class="seg2"><button class="' + (S.libSec === 'produce' ? 'on' : '') + '" data-act="libSec" data-id="produce">资料生产</button><button class="' + (S.libSec === 'mine' ? 'on' : '') + '" data-act="libSec" data-id="mine">划线与想法</button></div></div>';
    body = toggle + (S.libSec === 'produce' ? productionView(S) : libMine(S));
  } else if (b) return '<section class="page">' + libDetail(S, b) + '</section>';
  else body = '<div class="wrap library-list"><div class="listing-head"><h2>全部资料</h2><span class="mu">' + liveBooks().length + ' 份资料</span><span class="sp"></span><input type="search" id="sourceQuery" data-bind="sourceQuery" value="' + esc(S.sourceQuery) + '" placeholder="搜索资料" aria-label="搜索资料"></div>' + libList(S) + '</div>';
  return '<section class="page"><div class="col">' + libTabs(S) + body + '</div></section>';
}

const graphNode = id => liveNodes().find(n => n.id === id);
function filteredGraphNodes(S) {
  const query = S.graphQuery.trim().toLowerCase(), scoped = bk(S.libScope);
  return liveNodes().filter(n => S.graph.types[n.tp] && (!scoped || D.SRC[n.src].b === scoped.id) && (S.graphAuthor === 'all' || n.au === S.graphAuthor) &&
    (!S.libFocusExp || (n.users || []).includes(S.libFocusExp)) && (!query || (n.t + ' ' + n.au).toLowerCase().includes(query)));
}

function libGraphPage(S) {
  const scope = S.libScope, books = liveBooks(), scoped = bk(scope), focus = ex(S.libFocusExp);
  const types = TYPES.map(t => '<button class="chipf' + (S.graph.types[t] ? ' on' : '') + '" data-act="gtype" data-id="' + t + '" aria-pressed="' + Boolean(S.graph.types[t]) + '">' + t + '</button>').join('');
  const opt = (arr, cur) => arr.map(([id, name]) => '<option value="' + esc(id) + '"' + (id === cur ? ' selected' : '') + '>' + esc(name) + '</option>').join('');
  const filters = '<div class="gbar graph-bar"><label>资料<select id="graphSource" data-act="libScopeSet">' + opt([['all', '全部资料'], ...books.map(b => [b.id, b.title])], scope) + '</select></label><label>作者<select id="graphAuthor" data-act="graphAuthor">' +
    opt([['all', '全部作者'], ...[...new Set(liveNodes().map(n => n.au).filter(Boolean))].map(n => [n, n])], S.graphAuthor) + '</select></label><label>专家<select id="graphExpert" data-act="graphFocus">' + opt([['all', '全部专家'], ...chatReady().map(e => [e.id, e.name])], S.libFocusExp || 'all') +
    '</select></label><input type="search" id="graphQuery" data-bind="graphQuery" placeholder="搜索图谱节点" aria-label="搜索图谱节点" value="' + esc(S.graphQuery) + '"><span class="sp"></span><span class="seg2"><button class="' + (S.libGraphMode === 'circle' ? 'on' : '') + '" data-act="libGraphMode" data-id="circle">主题图</button><button class="' + (S.libGraphMode === 'list' ? 'on' : '') + '" data-act="libGraphMode" data-id="list">列表</button></span>' +
    '<button class="btn" data-act="libGraphFull">' + (S.libGraphFull ? '收起' : '全屏') + '</button></div><div class="gbar graph-bar"><span class="mu s">节点类型</span>' + types +
    '<label class="graph-check"><input type="checkbox" data-act="ginf"' + (S.graph.inferred ? ' checked' : '') + '> 在节点详情里显示推断的跨作者关系</label>' + (focus ? '<span class="chip">只看：' + esc(focus.name) + ' <button class="x" data-act="clearFocus" aria-label="取消筛选">×</button></span>' : '') + '</div>';
  const LN = filteredGraphNodes(S), bucket = new Map(D.TOPICS.map(t => [t.id, LN.filter(n => n.tp0 === t.id)]));
  const circle = D.TOPICS.map(t => { const n = bucket.get(t.id).length, active = S.panel && S.panel.k === 'topic' && S.panel.id === t.id, r = 30 + Math.sqrt(n) * 14;
    return '<g class="tc' + (n ? '' : ' muted') + (active ? ' on' : '') + '" data-act="openTopic" data-id="' + esc(t.id) + '" tabindex="0" role="button" aria-label="' + esc(t.name) + ' · ' + n + ' 个节点"><circle cx="' + t.x + '" cy="' + t.y + '" r="' + r + '"/><text x="' + t.x + '" y="' + (t.y - 2) + '">' + esc(t.name) + '</text><text class="sm" x="' + t.x + '" y="' + (t.y + 16) + '">' + n + ' 个节点</text></g>'; }).join('');
  const pos = Object.fromEntries(D.TOPICS.map(t => [t.id, t]));
  const edges = D.TEDGES.map(([a, b]) => '<line x1="' + pos[a].x + '" y1="' + pos[a].y + '" x2="' + pos[b].x + '" y2="' + pos[b].y + '" class="ed' + (!bucket.get(a).length || !bucket.get(b).length ? ' muted' : '') + '"/>').join('');
  let body;
  if (!LN.length) {
    const empty = liveNodes().length ? (scoped && !nodesOf(S, scoped).length ? '这份资料还没有节点。' : '当前筛选下没有节点。') : '图谱还是空的。导入资料并处理完成后，这里会出现节点。';
    body = '<div class="empty"><p>' + empty + '</p>' + (!liveNodes().length ? btn('去资料库', 'libViewSet', 'list', 'pri') : '') + '</div>';
  } else if (S.libGraphMode === 'list') {
    body = '<div class="wrap graph-list">' + D.TOPICS.map(t => { const l = bucket.get(t.id); return '<div class="sh">' + esc(t.name) + '（' + l.length + '）</div>' + (l.length ? l.map(n => '<button class="nrow" data-act="openNode" data-id="' + n.id + '"><span class="ty">' + n.tp + '</span>' + esc(n.t) + '<span class="mu"> · ' + esc(n.au) + '</span></button>').join('') : '<div class="mu">当前筛选下没有节点。</div>'); }).join('') + '</div>';
  } else {
    body = '<svg viewBox="0 0 700 420" class="gsvg" aria-label="按主题聚合的知识图谱">' + edges + circle + '</svg><div class="mu glead">' + (focus ? '只显示「' + esc(focus.name) + '」使用的依据。' : '图按主题聚合，点开一个主题查看节点。') + '</div>';
  }
  return '<section class="graph-layout' + (S.libGraphFull ? ' full' : '') + '"><div class="gtop">' + filters + '</div><div class="gbody' + (S.libGraphFull ? ' full' : '') + '">' + body + '</div></section>';
}

function importView(S) {
  if (!S.importOpen) return '';
  const isLink = S.importTab === 'link', msg = S.importMsg ? '<p class="notice error" role="alert">' + esc(S.importMsg.t) + '</p>' : '';
  const tabs = '<div class="seg2 import-tabs"><button class="' + (!isLink ? 'on' : '') + '" data-act="importTab" data-id="file">本地文件</button><button class="' + (isLink ? 'on' : '') + '" data-act="importTab" data-id="link">粘贴网页正文</button></div>';
  const linkFields = '<p class="notice">不会替你联网抓取页面：请打开网页，把正文复制到这里，再填上它的链接作为出处。</p><label class="fl">链接地址<input id="link" data-bind="link" value="' + esc(S.link) + '" placeholder="https://…" inputmode="url"></label>' +
    '<label class="fl">资料标题（选填）<input id="sourceTitle" data-bind="sourceTitle" value="' + esc(S.sourceTitle) + '"></label><label class="fl">粘贴正文<textarea id="sourceText" data-bind="sourceText" rows="6" placeholder="粘贴正文">' + esc(S.sourceText) + '</textarea></label>';
  const files = '<label class="file-drop">' + icon('up') + '<strong>' + (S.importBusy ? '正在导入…' : '选择文件或拖入这里') + '</strong><span>EPUB、PDF、DOCX、TXT、Markdown</span><input id="localFile" type="file" accept=".epub,.pdf,.docx,.txt,.md,.markdown" aria-label="选择文件"></label>' +
    '<p class="mu s">播客音频和链接转写首批还没做。有文字稿的话，可以用“粘贴网页正文”导入。</p>';
  return sheet('导入资料', 'importClose', tabs + (isLink ? linkFields : files) + msg, btn('取消', 'importClose') + (isLink ? btn('导入', 'linkImport', '', 'pri') : ''), true);
}

function productionView(S) {
  const typeCards = Object.entries(OUT_KINDS).map(([id, meta]) => { const ok = id === 'skill' || id === 'cards';
    return '<section class="type-card"><div class="type-icon type-' + id + '" aria-hidden="true"></div><div><h3>' + meta.name + '</h3><p>' + (ok ? meta.description : '首批还没做。') + '</p></div>' + (ok ? '<button class="btn" data-act="productionOpen" data-id="' + id + '" aria-label="制作' + meta.name + '">制作</button>' : '<span class="mu s">首批没做</span>') + '</section>'; }).join('');
  const rows = S.outputs.map(o => { const k = OUT_KINDS[o.type] || { name: o.type };
    const status = o.status === 'running' ? '<span class="st run">正在生成 · ' + o.progress + '%</span><progress value="' + o.progress + '" max="100"></progress>' : o.status === 'done' ? '<span class="done-status"><i></i>已完成</span>' : '<span class="errt">失败：' + esc(o.err) + '</span>';
    const acts = o.status === 'done' ? btn('预览', 'outputOpen', o.id) + btn('下载', 'outputDownload', o.id) + btn('删除', 'outputDelete', o.id) : o.status === 'failed' ? btn('删除', 'outputDelete', o.id) : '';
    return '<tr><td><b>' + esc(o.title) + '</b></td><td>' + k.name + '</td><td>' + status + '</td><td class="ra">' + acts + '</td></tr>'; }).join('');
  return '<div class="wrap production-page"><div class="type-grid">' + typeCards + '</div><div class="listing-head output-heading"><h2>我的产物</h2></div>' +
    (rows ? '<table class="tb"><tr><th>名称</th><th>类型</th><th>生成状态</th><th>操作</th></tr>' + rows + '</table>' : '<div class="production-empty"><span class="document-icon">' + icon('paper') + '</span><strong>暂无产物</strong><p>选择上方的一种类型，用已导入的资料开始制作。</p></div>') + '</div>';
}
function productionForm(S) {
  const f = S.production; if (!f) return '';
  const list = liveBooks().filter(b => b.st === 'done').map(b => '<label class="source-option"><input type="checkbox" data-act="productionToggle" data-id="' + b.id + '"' + (f.selected.includes(b.id) ? ' checked' : '') + '><span>' + esc(b.title) + '</span><span class="mu s">' + esc(b.kind) + '</span></label>').join('');
  const content = '<label class="fl">产物标题<input id="production_title" data-bind="production.title" maxlength="80" value="' + esc(f.title) + '" placeholder="输入标题"></label><fieldset class="source-list"><legend>来源资料</legend>' + (list || '<p class="mu">暂无可用资料。请先导入并处理资料。</p>') + '</fieldset>' + (f.error ? '<p class="notice error" role="alert">' + esc(f.error) + '</p>' : '');
  return sheet('制作' + OUT_KINDS[f.type].name, 'productionClose', content, btn('取消', 'productionClose') + btn('开始生成', 'productionStart', '', list ? 'pri' : 'dis'), true);
}
function outputView(S) {
  const o = S.outputs.find(x => x.id === S.preview); if (!o) return '';
  const k = OUT_KINDS[o.type] || { name: o.type, ext: 'txt' };
  return drawer(o.title, 'outputClose', '<div class="output-title"><span class="mu">' + k.name + '</span><span class="sp"></span>' + btn('下载', 'outputDownload', o.id, 'pri') + '</div><pre class="output-body">' + esc(o.body || '') + '</pre>', 'output-panel');
}

function providerView(S) {
  const st = S.set, form = st.model;
  const message = st.msg ? '<p class="notice' + (st.msg.ok ? '' : ' error') + '" role="status">' + esc(st.msg.t) + '</p>' : '';
  const field = (label, path, value, options = '') => '<label class="fl">' + label + '<input' + bind('set.model.' + path) + ' value="' + esc(value) + '" ' + options + ' autocomplete="off"></label>';
  const editor = !form ? '' : (() => {
    const listed = form.model.split(/\r?\n/).map(l => l.split('|')[0].trim()).filter(Boolean);
    const protocols = [['openai', 'OpenAI 兼容接口'], ['anthropic', 'Anthropic 接口']].map(([id, l]) => '<option value="' + id + '"' + (id === form.provider ? ' selected' : '') + '>' + l + '</option>').join('');
    const tests = listed.length > 1 ? '<label class="provider-test-target">测试模型<select' + bind('set.model.testModel') + '>' + listed.map(m => '<option value="' + esc(m) + '"' + (m === form.testModel ? ' selected' : '') + '>' + esc(m) + '</option>').join('') + '</select></label>' : '';
    return '<div class="provider-editor"><div class="provider-grid">' + field('提供商名称', 'name', form.name, 'placeholder="例如 DeepSeek"') + '<label class="fl">接口类型<select' + bind('set.model.provider') + '>' + protocols + '</select></label>' +
      field('接口地址', 'base_url', form.base_url, 'placeholder="例如 https://api.deepseek.com"') + field('API 密钥', 'key', '', form.keyTail ? 'type="password" placeholder="已保存 ' + esc(form.keyTail) + ' · 留空保留"' : 'type="password" placeholder="输入此提供商的 API 密钥"') +
      '<label class="fl provider-model-input">模型 ID<textarea' + bind('set.model.model') + ' rows="3" placeholder="每行一个模型">' + esc(form.model) + '</textarea><span>每行一个模型 ID。可在 ID 后用「|」添加显示名称。</span></label></div>' +
      '<button class="btn provider-advanced" aria-expanded="' + form.adv + '" data-act="sadv">' + icon('chevronDown') + '高级设置</button>' + (form.adv ? '<div class="provider-grid provider-extra">' + field('超时（秒）', 'timeout', form.timeout, 'type="number" min="5" max="3600"') + field('最大输出长度', 'max_tokens', form.max_tokens, 'type="number" min="256" max="1000000"') +
        '<label class="fl">思考模式<select' + bind('set.model.thinking') + '><option value="">使用默认值</option><option value="enabled"' + (form.thinking === 'enabled' ? ' selected' : '') + '>开启</option><option value="disabled"' + (form.thinking === 'disabled' ? ' selected' : '') + '>关闭</option></select></label></div>' : '') +
      message + '<div class="provider-actions">' + tests + btn('测试连接', 'stest', '', st.modelBusy ? 'dis' : '') + '<span class="sp"></span>' + (form.connectionId ? btn('移除提供商', 'sclearkey', '', 'dangero') : '') + btn('取消', 'modelCancel') + btn('保存', 'ssave', '', 'pri' + (st.modelBusy ? ' dis' : '')) + '</div></div>';
  })();
  const row = (name, desc, status, tone, right, content = '') => '<section class="provider-card' + (content ? ' editing' : '') + '"><header><div class="provider-ident"><h3>' + esc(name) + '</h3><p>' + esc(desc) + '</p></div><span class="sp"></span><span class="provider-status ' + tone + '"><i></i>' + esc(status) + '</span>' + right + '</header>' + content + '</section>';
  const configured = S.providers.map(p => { const edit = form && form.connectionId === p.connectionId;
    return row(p.name, p.provider === 'anthropic' ? 'Anthropic 接口' : 'OpenAI 兼容接口', p.keySet ? '已配置' : '缺少密钥', p.keySet ? 'ready' : 'neutral', edit ? '' : btn('编辑', 'modelEdit', p.connectionId),
      edit ? editor : '<div class="provider-models">' + p.models.map(m => '<div><span>' + esc(m.name) + '</span>' + (m.name !== m.model ? '<small>' + esc(m.model) + '</small>' : '') + '</div>').join('') + '<div class="mu s">密钥 ' + esc(p.keyTail || '') + ' · 保存在' + esc(p.keyStore || '本机') + '</div></div>'); }).join('');
  const added = form && !form.connectionId;
  return '<section class="provider-page"><h2>模型服务</h2><p class="mu">按提供商配置你自己的 API，同一个密钥可用于该提供商的多个模型。</p><div class="provider-list">' + configured + (added ? row('添加模型提供商', '连接你已有的模型 API', '待配置', 'neutral', '', editor) : '') + '</div>' + (!form ? message : '') +
    (!added ? '<button class="provider-add" data-act="modelNew">' + icon('plus') + '添加模型提供商</button>' : '') + '<p class="mu provider-note">密钥只保存在这台电脑上（系统钥匙串，没有时用权限受限的文件），不会出现在备份里，也不会再显示出来。选用模型后，提问和相关原文会发送到它的接口。</p></section>';
}

function setView(S) {
  const s = S.set, tabs = [['model', '模型服务'], ['stt', '转写'], ['data', '本地数据'], ['usage', '用量统计']];
  const side = '<aside class="side">' + tabs.map(([id, l]) => '<button class="hi' + (s.tab === id ? ' on' : '') + '" data-act="stab" data-id="' + id + '">' + l + '</button>').join('') + '</aside>';
  const msg = s.msg ? '<div class="' + (s.msg.ok ? 'okt' : 'errt') + ' mt">' + esc(s.msg.t) + '</div>' : '';
  let body = '';
  if (s.tab === 'model') body = providerView(S);
  if (s.tab === 'stt') body = '<h2>转写</h2><p class="notice">播客音频转文字首批还没做，这里没有可用的设置。有文字稿的话，可在资料库用“粘贴网页正文”导入。</p>';
  if (s.tab === 'data') body = '<h2>本地数据</h2><div class="mu s">资料、图谱、专家配置和对话都存放在这个文件夹，不会上传到任何地方。</div><div class="path">' + esc(S.dataDir || s.folder) + '</div><div class="acts mt">' + btn('怎么打开这个文件夹', 'sfolder') + '</div>' +
    '<div class="sh">备份与恢复</div><div class="mu s">备份包含资料、图谱、专家、对话、划线和想法；不包含模型密钥，恢复后需要重新填写密钥。</div><div class="acts mt"><a class="btn" href="/api/backup" download="个人智库备份.zip">导出全部数据</a><label class="btn">从备份恢复<input id="restoreFile" type="file" accept=".zip" hidden></label></div>' + msg;
  if (s.tab === 'usage') {
    const f = s.uf, rs = s.usage, sum = {};
    rs.forEach(r => { const o = sum[r.task] = sum[r.task] || { n: 0, i: 0, o: 0, c: 0, u: 0 }; o.n++; o.i += r.in; o.o += r.out; o.c += r.cached; if (!r.known) o.u++; });
    const rate = o => o.i > 0 ? Math.round(o.c * 100 / o.i) + '%' : '—';
    const sel = (path, val, opts) => '<select' + bind(path) + ' data-uf="1">' + opts.map(([v, l]) => '<option value="' + v + '"' + (val === v ? ' selected' : '') + '>' + l + '</option>').join('') + '</select>';
    const tasks = USAGE_TASKS.concat(Object.keys(sum).filter(k => !USAGE_TASKS.includes(k)));
    body = '<h2>用量统计</h2><div class="mu s">只显示 token，不换算成钱：各家单价不同，也会变。有些调用接口不返回用量，会显示“未知”，不当作 0。</div><div class="gbar nb">' + sel('set.uf.range', f.range, [['today', '今天'], ['7', '近 7 天'], ['all', '全部']]) +
      sel('set.uf.task', f.task, [['all', '全部环节']].concat(USAGE_TASKS.map(x => [x, x]))) + '<span class="sp"></span><a class="btn" href="/api/usage.csv' + (f.range !== 'all' ? '?range=' + f.range : '') + '" download="用量.csv">导出表格</a></div>' +
      '<table class="tb"><tr><th>环节</th><th>次数</th><th>输入 token</th><th>输出 token</th><th>缓存命中</th></tr>' + (Object.keys(sum).length ? tasks.filter(k => sum[k]).map(k => { const o = sum[k]; return '<tr><td>' + esc(k) + '</td><td>' + o.n + '</td><td>' + fmtN(o.i) + (o.u ? '<span class="mu s">（' + o.u + ' 次未返回用量）</span>' : '') + '</td><td>' + fmtN(o.o) + '</td><td>' + rate(o) + '</td></tr>'; }).join('') : '<tr><td colspan="5" class="mu">这个范围内没有调用记录。</td></tr>') + '</table>' +
      '<div class="sh">明细</div><table class="tb"><tr><th>时间</th><th>环节</th><th>对象</th><th>输入</th><th>输出</th><th>缓存</th><th>耗时</th><th>结果</th></tr>' +
      (rs.length ? rs.map(r => '<tr><td class="mu">' + r.d + ' ' + r.t + '</td><td>' + esc(r.task) + '</td><td>' + esc(r.obj) + '</td><td>' + (r.known ? fmtN(r.in) : '未知') + '</td><td>' + (r.known ? fmtN(r.out) : '未知') + '</td><td>' + (r.known ? fmtN(r.cached) : '未知') + '</td><td class="mu">' + (r.ms / 1000).toFixed(1) + ' 秒</td><td>' + (r.ok ? '成功' : '<span class="errt">失败</span>') + '</td></tr>').join('') : '<tr><td colspan="8" class="mu">没有符合筛选的记录。</td></tr>') + '</table>' + msg;
  }
  return '<section class="page settings-page"><div class="col"><header class="page-heading library-heading"><h1>设置</h1></header><div class="settings-body">' + side + '<div class="wrap narrow">' + body + '</div></div></div></section>';
}

function panelView(S) {
  const p = S.panel; if (!p) return '';
  let title, h = '';
  const nodeBtn = n => '<button class="nrow" data-act="openNode" data-id="' + n.id + '"><span class="ty">' + n.tp + '</span>' + esc(n.t) + '<span class="mu"> · ' + esc(n.au) + '</span></button>';
  if (p.k === 'src') {
    const s = D.SRC[p.id]; title = '引用原文';
    if (!s) h = '<div class="mu">这条引用已不存在。</div>';
    else { const b = bk(s.b); h = '<blockquote>' + esc(s.q) + '</blockquote><div class="kv">作者：' + esc(s.au) + '</div><div class="kv">来源：' + (b ? esc(bookTitle(b)) : '（资料已删除）') + '</div><div class="kv">位置：' + (b ? posText(b, s.ch, s.p) : '—') + '</div><div class="mt">' + (b && !b.deleted ? btn('在资料库中打开', 'openInLib', p.id) : '<span class="mu">这份资料已被删除，无法打开原文。</span>') + '</div>'; }
  }
  if (p.k === 'inf') {
    title = '据此推断'; const ids = String(p.id).replace(/^inf/, '').split('_');
    h = '<div class="kv">这条结论不是原文直接说的，是专家根据下面的节点推出来的：</div>' + ids.map(id => { const n = S.nodes.find(x => x.id === id); return n ? nodeBtn(n) : ''; }).join('') + '<div class="kv">依据状态：据此推断</div>';
  }
  if (p.k === 'note') {
    const m = D.NOTES[p.id]; title = m ? '你的' + m.kind : '你的笔记';
    h = m ? '<blockquote class="mine">' + esc(m.q) + '</blockquote>' + (m.note ? '<div class="big">' + esc(m.note) + '</div>' : '') + '<div class="kv">' + esc(fromOf(m)) + '</div><div class="mt">' + btn('回到原文', 'openInLib', m.id) + '</div><div class="mu s">这是你自己的内容，只作为这次提问的材料，不属于专家的依据，也不进入图谱。</div>' : '<div class="mu">这条笔记已删除。</div>';
  }
  if (p.k === 'exp') {
    const e = ex(p.id); title = e.name;
    const info = S.expertInfo[e.id], pr = (info && info.profile) || {}, log = (info && info.log) || [];
    const tag = r => r.basis === '原文明说' ? '<button class="tag t-src" data-act="openSrc" data-id="n' + r.refs[0] + '">原文</button>' : '<button class="tag t-inf" data-act="openInfer" data-id="inf' + r.refs.join('_') + '">推断</button>';
    const sec = (t, arr) => '<div class="sh">' + t + '</div>' + (arr && arr.length ? '<ul>' + arr.map(r => '<li>' + esc(r.text) + tag(r) + '<button class="lnk ask" data-act="askFrom" data-id="' + esc(r.text) + '">拿这条追问</button></li>').join('') + '</ul>' : '<div class="mu">这一项的依据还不足，没有生成。</div>');
    const acts = e.st === 'deleted' ? btn('恢复', 'restore', e.id) : '<div class="acts mt">' + btn('请教该专家', 'pickExpert', e.id, canChat(e) ? 'pri' : 'dis') + btn('查看依据图谱', 'focusExp', e.id) + btn('改名', 'renameStart', e.id) + btn('删除', 'delAsk', e.id) + (e.st === 'growable' ? btn('进化', 'toggleGrow', e.id) : '') + '</div>';
    h = '<div class="drawer-persona tone-' + (e.kind === '岗位' ? 'blue' : e.kind === '领域' ? 'green' : 'violet') + '">' + avatar(e) + '<div><strong>' + KIND_TITLE[e.kind] + '</strong><p>' + esc(e.tagline) + '</p></div></div>' + expertise(e) + limitedNote(e) + acts + expertRenameView(S, e) + expertGrowthView(S, e) +
      (e.st === 'growing' ? '<p class="notice">进化中 · ' + (e.pg || 0) + '%</p>' : '') + '<div class="decl2 mt">基于多位作者公开内容的综合，非任何一位本人。' + (e.au === 1 ? '<br>目前依据只来自 1 位作者。' : '') + '</div>' + sec('思想框架', pr.framework) + sec('思维方式', pr.thinking) +
      '<div class="sh">知识边界</div><div>' + (pr.boundary ? esc(pr.boundary) : '<span class="mu">依据不足，暂无。</span>') + '</div><div class="sh">依据</div><div>来自 ' + e.au + ' 位作者，' + e.n + ' 个节点</div><div class="sh">更新记录</div>' +
      (log.length ? log.map(l => '<div class="kv">' + l.t + ' · ' + esc(l.text) + '</div>').join('') : '<div class="mu">还没有记录。</div>');
  }
  if (p.k === 'topic') {
    const tp = D.TOPICS.find(t => t.id === p.id), l = filteredGraphNodes(S).filter(n => n.tp0 === p.id); title = '主题：' + (tp ? tp.name : p.id);
    h = '<div class="kv">' + l.length + ' 个节点，点节点看关系和出处</div>' + (l.length ? l.map(nodeBtn).join('') : '<div class="mu mt">当前筛选下没有节点。</div>');
  }
  if (p.k === 'node') {
    const n = graphNode(p.id), info = S.nodeInfo[p.id]; title = '图谱节点';
    if (!n) h = '<div class="mu">这个节点已不存在。</div>';
    else {
      const rels = info ? info.relations : {}, users = (info && info.used_by) || [];
      h = '<span class="ty">' + n.tp + '</span><div class="big">' + esc(n.t) + '</div><div class="kv">作者：' + esc(n.au) + '</div><div class="kv">依据状态：' + esc(n.basis || '原文明说') + '</div><div class="mt"><button class="tag t-src" data-act="openSrc" data-id="' + n.src + '">查看原文位置</button></div>' +
        '<div class="sh">被这些专家用到</div>' + (users.length ? users.map(u => canChat(ex(u.id)) ? '<button class="nrow" data-act="pickExpert" data-id="' + u.id + '">' + esc(u.name) + '<span class="mu"> · 去对话</span></button>' : '').join('') : '<div class="mu">还没有专家用到它。</div>') +
        Object.keys(rels).map(k => '<div class="sh">' + esc(k) + '</div>' + rels[k].map(r => '<button class="nrow" data-act="openNode" data-id="' + r.node + '">' + esc(r.text) + (r.basis === '据此推断' ? '<span class="tag t-inf">推断</span>' : '') + '</button>' + (r.why ? '<div class="kv">为什么：' + esc(r.why) + '</div>' : '')).join('')).join('') +
        (info && info.hidden_inferred ? '<div class="mu mt">另有 ' + info.hidden_inferred + ' 条推断出来的跨作者关系，已隐藏。可在筛选条里打开。</div>' : '') +
        (info && info.merged_from && info.merged_from.length ? '<div class="sh">合并自</div>' + info.merged_from.map(m => '<div class="kv">' + esc(m.text) + '</div>').join('') + '<div class="mt">' + btn('拆开', 'splitAsk', n.id) + '</div><div class="mu s">合并错了可以拆开，恢复成原来的节点。</div>' : '');
    }
  }
  return drawer(title, 'closePanel', h);
}

function confirmView(S) {
  const c = S.confirm; if (!c) return '';
  let title, body, ok;
  if (c.k === 'expertBatch') {
    const del = c.action === 'delete', names = c.ids.map(ex).filter(Boolean);
    return sheet(del ? '删除 ' + names.length + ' 位专家' : '进化 ' + names.length + ' 位专家', 'no', '<p>' + (del ? '选中的专家会移到「已删除」，可以恢复。' : '进化会用新的资料依据更新专家画像。') + '</p><ul>' + names.map(e => '<li>' + esc(e.name) + '</li>').join('') + '</ul>', btn('取消', 'no') + btn(del ? '确认删除' : '开始进化', 'yes', '', del ? 'danger' : 'pri'), false, '确认');
  }
  if (c.k === 'thread') { const t = S.threads.find(x => x.id === c.id); title = '删除“' + (t ? t.title : '') + '”？'; body = '这段对话会被移除，无法恢复。'; ok = '删除'; }
  else if (c.k === 'del') { title = '删除“' + ex(c.id).name + '”？'; body = '删除后收进“已删除”，可以恢复。'; ok = '删除'; }
  else if (c.k === 'split') { title = '拆开这个节点？'; body = '它会恢复成合并前的节点，各自保留来源。'; ok = '拆开'; }
  else if (c.k === 'mark') { title = '删除这条' + (D.NOTES[c.id] ? D.NOTES[c.id].kind : '笔记') + '？'; body = '删除后无法恢复。原文不受影响。'; ok = '删除'; }
  else if (c.k === 'bdel') { title = '删除“' + bk(c.id).title + '”？'; body = '删除后收进“已删除”，可以恢复。删除期间，它产出的节点不再参与专家，相关专家会提示可以进化。'; ok = '删除'; }
  else { title = '彻底删除“' + bk(c.id).title + '”？'; body = '这个操作不能恢复。原文件、片段、节点，以及你在它上面的划线和想法，都会被清除；相关专家会提示可以进化。'; ok = '彻底删除'; }
  return sheet(title, 'no', '<p>' + body + '</p>', btn('取消', 'no') + btn(ok, 'yes', '', c.k === 'split' ? 'pri' : 'danger'), false, '确认');
}

function toastView(S) { return S.toast ? '<div class="toast ' + (S.toast.ok ? 'ok' : 'bad') + '" role="status">' + esc(S.toast.t) + '<button class="x" data-act="dismissToast" aria-label="关闭">×</button></div>' : ''; }

function view(S) {
  if (S.loadError) return '<div class="boot-error"><h2>连不上本机服务</h2><p>' + esc(S.loadError) + '</p><p class="mu">请确认启动程序的窗口还开着，然后刷新页面。</p></div>';
  if (!S.ready) return '<div class="boot-error"><p class="mu">正在载入…</p></div>';
  const page = { chat: chatView, exp: expView, lib: libView, set: setView }[S.page](S);
  return railView(S) + '<div class="workspace"' + (dialogOpen(S) ? ' inert' : '') + '><main id="workspace-main" class="main' + (S.page === 'chat' ? ' dialogue-main' : '') + '">' + page + (S.preview ? outputView(S) : panelView(S)) + '</main></div>' +
    importView(S) + productionForm(S) + pickerView(S) + confirmView(S) + toastView(S);
}

if (typeof module !== 'undefined') module.exports = { view, libView, setView, panelView, confirmView, importView, productionView };
