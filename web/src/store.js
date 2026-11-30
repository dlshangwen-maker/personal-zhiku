'use strict';
/* 前端状态与动作。
   规则：
   1. 所有"改数据"的动作先调后端；成功后重新取数据，再让界面重画。后端返回错误时，把原因显示在出错的位置。
   2. 纯界面状态（开关面板、选中、草稿）只改 S，不调后端。
   3. 画面函数只读 S，不调后端、不改 S。
   dispatch(动作名, 参数) 是唯一入口，所以整套交互能在 node 里直接测试。 */

const KINDS = ['岗位', '领域', '思维'];
const KIND_TITLE = { 岗位: '岗位专家', 领域: '领域专家', 思维: '思维专家' };
const TYPES = ['观点', '概念', '方法', '案例', '原话'];
const TONE = { 岗位: 'blue', 领域: 'green', 思维: 'violet' };
const OUT_KINDS = { skill: { name: 'Skill', ext: 'md', description: '将资料整理为可复用的技能文件。' }, cards: { name: '记忆卡', ext: 'csv', description: '将原文重点拆成问答卡片。' },
                    web: { name: '网页', ext: 'html', description: '把重点和来源整理成独立网页。' }, ebook: { name: '电子书', ext: 'epub', description: '把多份资料编成可阅读的章节。' } };
const USAGE_TASKS = ['对话', '圆桌', '蒸馏', '生成专家', '进化', '转写', '资料生产', '测试连接'];
const SRC_STEPS = ['转成文字', '提炼', '合并图谱', '校验原话', '自查依据'];

let S = null, client = null, bridge = null, renderFn = () => {}, downloadFn = () => {};
// 画面读取的共享数据（由 bridge 从后端填入）
const D = { SRC: {}, NOTES: {}, TOPICS: [], TEDGES: [] };

function newState() {
  return {
    page: 'chat', panel: null, confirm: null, taskOpen: false, toast: null, ready: false, loadError: '',
    hasModel: false, dataDir: '', books: [], experts: [], nodes: [], threads: [], outputs: [], providers: [], modelList: [], tasksRemote: [],
    active: null, historyCollapsed: false, historyOpen: null, historyEdit: null, seatsCollapsed: false, sideOpen: false, composerPop: '', picker: null,
    expertsLayout: 'cards', expertCategory: 'all', batch: [], batchNotice: '', renaming: null, openGrow: null, showDeleted: false, showDelBooks: false,
    libSec: 'books', libView: 'list', libScope: 'all', libFocusExp: null, libGraphMode: 'circle', libGraphFull: false, graphAuthor: 'all', graphQuery: '',
    graph: { types: { 观点: 1, 概念: 1, 方法: 1, 案例: 1, 原话: 1 }, inferred: false },
    book: null, dtab: 'orig', ch: 0, hl: null, selTxt: null, noteEdit: null, metaEdit: null, sourceQuery: '', mineQ: '', mineBook: 'all',
    importOpen: false, importTab: 'file', importMsg: null, importBusy: false, link: '', sourceTitle: '', sourceText: '', production: null, preview: null,
    set: { tab: 'model', msg: null, model: null, modelBusy: false, uf: { range: 'all', task: 'all' }, usage: [], usageSummary: {}, folder: '' },
    nodeInfo: {}, expertInfo: {},
  };
}

const T = () => S.threads.find(t => t.id === S.active) || S.threads[0];
const ex = id => S.experts.find(e => e.id === String(id));
const bk = id => S.books.find(b => b.id === String(id));
const canChat = e => e && (e.st === 'ready' || e.st === 'growable');
const chatReady = () => S.experts.filter(canChat);
const liveBooks = () => S.books.filter(b => !b.deleted);
const liveNodes = () => S.nodes.filter(n => { const b = bk(n.srcBook); return b && !b.deleted; });
const bookTitle = b => (b.kind === '播客' ? '播客「' + b.title + '」' : '《' + b.title + '》');
const posText = (b, ch, p) => (b && b.kind === '播客' ? '第 ' + ch + ' 段' : '第 ' + ch + ' 章 第 ' + p + ' 段');
const markText = m => m.note || m.q;
const toast = (ok, t) => { S.toast = { ok, t }; };
const busy = e => ['generating', 'growing'].includes(e.st);

function fail(e) { toast(false, e && e.message ? e.message : String(e)); }

async function run(fn) {
  try { await fn(); } catch (e) { fail(e); }
  renderFn();
}

// 改数据后统一的刷新：只取会变的部分，避免整页闪动
async function reload(parts) {
  const all = !parts || parts.includes('all');
  if (all || parts.includes('state')) await bridge.refreshLight();
  if (all || parts.includes('marks')) await bridge.refreshMarks();
  if (all || parts.includes('providers')) await bridge.refreshProviders();
  if (parts && parts.includes('threads')) await bridge.refreshThreads();
  bridge.startPolling();
}

// ===================== 动作 =====================
function dispatch(a, p) {
  p = p || {};
  const t = S.threads.length ? T() : null;
  switch (a) {
    // ---- 纯界面 ----
    case 'nav': if (['chat', 'exp', 'lib', 'set'].includes(p.id)) { Object.assign(S, { page: p.id, panel: null, picker: null, taskOpen: false, sideOpen: false, historyOpen: null, historyEdit: null,
        libGraphFull: false, preview: null, composerPop: '', selTxt: null, toast: null }); S.set.msg = null; if (p.id === 'set' && S.set.tab === 'usage') return run(bridge.refreshUsage); } break;
    case 'closePanel': S.panel = null; break;
    case 'openSrc': S.panel = { k: 'src', id: p.id }; return run(() => loadNodeInfo(String(p.id).replace(/^n/, '')));
    case 'openInfer': S.panel = { k: 'inf', id: p.id }; break;
    case 'openNote': S.panel = { k: 'note', id: p.id }; break;
    case 'openExpert': S.panel = { k: 'exp', id: p.id }; return run(() => loadExpertInfo(p.id));
    case 'openTopic': S.panel = { k: 'topic', id: p.id }; break;
    case 'openNode': S.panel = { k: 'node', id: p.id }; return run(() => loadNodeInfo(p.id));
    case 'toggleTasks': S.taskOpen = !S.taskOpen; break;
    case 'toggleHistory': S.historyCollapsed = !S.historyCollapsed; S.historyOpen = null; break;
    case 'collapseSeats': S.seatsCollapsed = !S.seatsCollapsed; break;
    case 'toggleSide': S.sideOpen = !S.sideOpen; break;
    case 'composerPop': S.composerPop = S.composerPop === p.id ? '' : p.id; break;
    case 'esc':
      if (S.picker) S.picker = null; else if (S.confirm) S.confirm = null; else if (S.historyEdit) S.historyEdit = null; else if (S.historyOpen) S.historyOpen = null;
      else if (S.composerPop) S.composerPop = ''; else if (S.production) S.production = null; else if (S.preview) S.preview = null; else if (S.importOpen) { S.importOpen = false; S.importMsg = null; }
      else if (S.noteEdit) S.noteEdit = null; else if (S.selTxt) S.selTxt = null; else if (S.metaEdit) S.metaEdit = null; else if (S.panel) S.panel = null;
      else if (S.libGraphFull) S.libGraphFull = false; else { S.taskOpen = false; S.sideOpen = false; S.renaming = null; S.toast = null; }
      break;
    case 'bind': setPath(p.p, p.v); break;
    case 'dismissToast': S.toast = null; break;
    case 'no': S.confirm = null; break;

    // ---- 对话 ----
    case 'openThread': if (S.threads.find(x => x.id === p.id)) { S.active = p.id; S.page = 'chat'; S.panel = null; S.historyOpen = null; S.historyEdit = null; S.composerPop = ''; return run(() => bridge.loadThread(p.id)); } break;
    case 'newChat': {
      // 已经有一个空的新对话时，不再多建一个，直接切过去
      const blank = S.threads.find(x => !x.msgs.length && !x.running);
      if (blank) { S.active = blank.id; S.page = 'chat'; S.panel = null; S.historyOpen = null; S.historyEdit = null; S.composerPop = ''; break; }
      return run(async () => { await bridge.createThread([]); S.page = 'chat'; S.panel = null; });
    }
    case 'threadMenu': S.historyOpen = S.historyOpen === p.id ? null : p.id; break;
    case 'threadRename': { const th = S.threads.find(x => x.id === p.id); if (th) S.historyEdit = { id: th.id, title: th.title, error: '' }; S.historyOpen = null; break; }
    case 'threadCancel': S.historyEdit = null; break;
    case 'threadSave': {
      const e = S.historyEdit; if (!e) break;
      if (!e.title.trim()) { e.error = '对话名称不能为空。'; break; }
      return run(async () => { await client.renameThread(S.threads.find(x => x.id === e.id)._id, e.title.trim()); S.threads.find(x => x.id === e.id).title = e.title.trim(); S.historyEdit = null; });
    }
    case 'threadDeleteAsk': { const th = S.threads.find(x => x.id === p.id); if (th && !th.running) { S.confirm = { k: 'thread', id: p.id }; S.historyOpen = null; } break; }
    case 'setDraft': if (t) t.draft = p.v; break;
    case 'toggleRoster': case 'pickExpert': case 'removeExpert': return run(() => changeSeats(a, p.id));
    case 'selectModel': return run(async () => { if (t) { await client.setThreadModel(t._id, p.id); t.modelId = p.id; } S.composerPop = ''; });
    case 'openModelSettings': S.set.tab = 'model'; return dispatch('nav', { id: 'set' });
    case 'pickerOpen': S.composerPop = ''; S.picker = { section: 'personal', query: '', sources: [...(t.sources || [])], outputs: [...(t.outputs || [])] }; break;
    case 'pickerTab': if (S.picker) S.picker.section = p.id; break;
    case 'pickerToggle': { const pk = S.picker; if (!pk) break; const f = pk.section === 'personal' ? 'sources' : 'outputs'; pk[f] = pk[f].includes(p.id) ? pk[f].filter(i => i !== p.id) : [...pk[f], p.id]; break; }
    case 'pickerConfirm': if (S.picker) { t.sources = S.picker.sources; t.outputs = S.picker.outputs; S.picker = null; } break;
    case 'pickerClose': S.picker = null; break;
    case 'toggleSource': t.sources = t.sources.filter(i => i !== p.id); break;
    case 'detachOutput': t.outputs = t.outputs.filter(i => i !== p.id); break;
    case 'attach': if (S.nodesMarks && t && !t.assets.includes(p.id)) t.assets.push(p.id); break;
    case 'detach': t.assets = t.assets.filter(i => i !== p.id); break;
    case 'send': return run(() => sendQuestion());
    case 'stop': return run(async () => { if (t) { await client.stopAsk(t._id); await bridge.loadThread(t.id); t.running = false; } });
    case 'retry': case 'regen': return run(async () => { await client.retryMessage(String(p.id).replace(/^m/, '')); await bridge.loadThread(t.id); bridge.startPolling(); });
    case 'copy': S.copied = p.id; break;

    // ---- 专家 ----
    case 'expertLayout': if (['cards', 'list'].includes(p.id)) S.expertsLayout = p.id; break;
    case 'expertCategory': S.expertCategory = p.id; break;
    case 'expertSelect': { const e = ex(p.id); if (e && !['deleted', 'generating', 'growing'].includes(e.st)) S.batch = S.batch.includes(p.id) ? S.batch.filter(i => i !== p.id) : [...S.batch, p.id]; S.batchNotice = ''; break; }
    case 'expertBatch': return batch(p.id);
    case 'suggestExperts': return run(async () => { const r = await client.suggestExperts(); await reload(['state']); toast(true, r.created ? '已根据图谱列出 ' + r.created + ' 位可生成的专家。' : '暂时没有新的可生成专家：资料还不够，或已经都列出了。'); });
    case 'gen': return run(async () => { await client.generateExpert(p.id); await reload(['state']); });
    case 'toggleGrow': S.openGrow = S.openGrow === p.id ? null : p.id; if (S.openGrow) return run(() => loadExpertInfo(p.id)); break;
    case 'grow': return run(async () => { await client.evolveExpert(p.id); S.openGrow = null; await reload(['state']); });
    case 'renameStart': S.renaming = { id: p.id, v: ex(p.id).name }; break;
    case 'renameInput': if (S.renaming) S.renaming.v = p.v; break;
    case 'renameSave': {
      if (!S.renaming) break;
      const v = S.renaming.v.trim();
      if (!v) { S.renaming.err = '名称不能为空'; break; }
      return run(async () => { try { await client.renameExpert(S.renaming.id, v); S.renaming = null; await reload(['state']); } catch (e) { S.renaming.err = e.message; } });
    }
    case 'renameCancel': S.renaming = null; break;
    case 'delAsk': S.confirm = { k: 'del', id: p.id }; break;
    case 'restore': return run(async () => { await client.restoreExpert(p.id); await reload(['state']); });
    case 'toggleDeleted': S.showDeleted = !S.showDeleted; break;
    case 'askFrom': return run(async () => {
      const e = S.panel && S.panel.k === 'exp' ? ex(S.panel.id) : null, txt = (p.id || '').trim();
      if (!e || !txt || !canChat(e)) return;
      await soloThread(e.id); T().draft = '关于“' + txt + '”，你怎么看？'; S.page = 'chat'; S.panel = null;
    });
    case 'focusExp': S.page = 'lib'; S.libSec = 'books'; S.book = null; S.libView = 'graph'; S.libScope = 'all'; S.panel = null; S.libFocusExp = S.libFocusExp === p.id ? null : p.id; break;
    case 'clearFocus': S.libFocusExp = null; break;

    // ---- 资料库 ----
    case 'libSec': S.libSec = p.id; S.libGraphFull = false; S.preview = null; if (p.id === 'books') S.libView = 'list'; S.book = null; S.selTxt = null; S.panel = null; if (p.id === 'mine' || p.id === 'produce') return run(() => bridge.refreshMarks().then(bridge.refreshOutputs)); break;
    case 'libViewSet': S.preview = null; S.libGraphFull = false; S.panel = null; S.page = 'lib'; S.libView = p.id; S.libSec = 'books'; S.book = null; if (p.id === 'graph') return run(bridge.refreshGraph); break;
    case 'libScopeSet': S.libScope = p.id; break;
    case 'libGraphMode': S.libGraphMode = p.id; break;
    case 'libGraphFull': S.libGraphFull = !S.libGraphFull; break;
    case 'graphAuthor': S.graphAuthor = p.id; break;
    case 'graphFocus': S.libFocusExp = p.id === 'all' ? null : p.id; break;
    case 'gtype': S.graph.types[p.id] = S.graph.types[p.id] ? 0 : 1; break;
    case 'ginf': S.graph.inferred = !S.graph.inferred; if (S.panel && S.panel.k === 'node') return run(() => loadNodeInfo(S.panel.id)); break;
    case 'splitAsk': S.confirm = { k: 'split', id: p.id }; break;
    case 'openBook': return run(async () => { const b = bk(p.id); if (!b || b.deleted || b.st !== 'done') return; await openBook(b, 0); });
    case 'backList': S.book = null; S.selTxt = null; S.noteEdit = null; S.metaEdit = null; break;
    case 'dtab': S.dtab = p.id; S.selTxt = null; if (p.id === 'gen') return run(() => bridge.loadBookInfo(bk(S.book))); break;
    case 'chap': return run(async () => { S.ch = +p.id; S.hl = null; S.selTxt = null; await bridge.loadChapter(bk(S.book), S.ch); });
    case 'openInLib': return run(() => openAt(p.id));
    case 'sel': { const b = bk(p.book), raw = b && b.chapters[p.ch - 1] && b.chapters[p.ch - 1].paras[p.p - 1], text = (p.text || '').trim();
      if (!raw || !text || !raw.includes(text)) { S.selTxt = null; break; } S.selTxt = { book: p.book, ch: p.ch, p: p.p, text }; break; }
    case 'clearSel': S.selTxt = null; break;
    case 'highlight': return run(async () => { const s = S.selTxt; if (!s) return; await client.addMark({ source: +s.book, ch: s.ch, p: s.p, kind: '划线', quote: s.text }); S.selTxt = null; await bridge.refreshMarks(); await bridge.loadChapter(bk(s.book), S.ch); });
    case 'noteStart': { const s = S.selTxt; if (!s) break; S.noteEdit = { book: s.book, ch: s.ch, p: s.p, q: s.text, v: '', err: '' }; S.selTxt = null; break; }
    case 'noteSave': {
      const e = S.noteEdit; if (!e) break;
      if (!e.v.trim()) { e.err = '想法不能为空'; break; }
      return run(async () => { try { await client.addMark({ source: +e.book, ch: e.ch, p: e.p, kind: '想法', quote: e.q, note: e.v.trim() }); S.noteEdit = null; await bridge.refreshMarks(); } catch (er) { e.err = er.message; } });
    }
    case 'noteCancel': S.noteEdit = null; break;
    case 'markDelAsk': S.confirm = { k: 'mark', id: p.id }; break;
    case 'askWith': return run(async () => { await soloThread(null); const tt = T(); if (!tt.assets.includes(p.id)) tt.assets.push(p.id); S.page = 'chat'; S.panel = null; });
    case 'mineBook': S.mineBook = p.id; break;
    case 'importOpen': Object.assign(S, { importOpen: true, importMsg: null, importTab: 'file', link: '', sourceText: '', sourceTitle: '', importBusy: false }); break;
    case 'importTab': S.importTab = p.id; S.importMsg = null; break;
    case 'importClose': S.importOpen = false; S.importMsg = null; break;
    case 'importFile': return run(() => importFile(p.file));
    case 'linkImport': return run(() => importText());
    case 'retryBook': return run(async () => { await client.retrySource(p.id); await reload(['state']); });
    case 'startWaiting': return run(async () => { await client.startWaiting(); await reload(['state']); });
    case 'removeBook': return run(async () => { await client.removeSource(p.id); await reload(['state']); });
    case 'metaStart': { const b = bk(p.id); if (b) S.metaEdit = { id: b.id, title: b.title, author: b.author, err: '' }; break; }
    case 'metaSave': {
      const e = S.metaEdit; if (!e) break;
      if (!e.title.trim() || !e.author.trim()) { e.err = '标题和作者都不能为空'; break; }
      return run(async () => { try { await client.editSource(e.id, { title: e.title.trim(), author: e.author.trim() }); S.metaEdit = null; await reload(['state']); } catch (er) { e.err = er.message; } });
    }
    case 'metaCancel': S.metaEdit = null; break;
    case 'bookDelAsk': S.confirm = { k: 'bdel', id: p.id }; break;
    case 'bookHardAsk': S.confirm = { k: 'bhard', id: p.id }; break;
    case 'bookRestore': return run(async () => { await client.restoreSource(p.id); await reload(['state']); });
    case 'toggleDelBooks': S.showDelBooks = !S.showDelBooks; break;
    case 'productionOpen': if (OUT_KINDS[p.id]) S.production = { type: p.id, title: '', selected: [], error: '' }; break;
    case 'productionClose': S.production = null; break;
    case 'productionToggle': { const f = S.production; if (f) { f.selected = f.selected.includes(p.id) ? f.selected.filter(i => i !== p.id) : [...f.selected, p.id]; f.error = ''; } break; }
    case 'productionStart': return run(async () => {
      const f = S.production; if (!f) return;
      if (!f.title.trim()) { f.error = '请填写产物标题。'; return; }
      if (!f.selected.length) { f.error = '请至少选择一份可用资料。'; return; }
      try { await client.createOutput({ kind: f.type, title: f.title.trim(), sources: f.selected.map(Number) }); S.production = null; S.libSec = 'produce'; await bridge.refreshOutputs(); bridge.startPolling(); }
      catch (e) { f.error = e.message; }
    });
    case 'outputOpen': return run(async () => { const o = S.outputs.find(x => x.id === p.id); if (o && o.status === 'done') { const full = await client.output(o._id); o.body = full.body; S.preview = p.id; } });
    case 'outputClose': S.preview = null; break;
    case 'outputDownload': return run(async () => { const o = S.outputs.find(x => x.id === p.id); if (!o) return; const full = await client.output(o._id); const k = OUT_KINDS[o.type] || { ext: 'txt' };
      downloadFn((o.type === 'skill' ? 'SKILL' : o.title) + '.' + k.ext, full.body || ''); });
    case 'outputDelete': return run(async () => { const o = S.outputs.find(x => x.id === p.id); if (o) { await client.deleteOutput(o._id); S.preview = null; await bridge.refreshOutputs(); } });

    // ---- 设置 ----
    case 'stab': if (['model', 'stt', 'data', 'usage'].includes(p.id)) { S.set.tab = p.id; S.set.msg = null; if (p.id === 'usage') return run(bridge.refreshUsage); if (p.id === 'data') return run(async () => { S.set.folder = (await client.folder()).path; }); } break;
    case 'usageFilter': return run(async () => { S.set.uf[p.k] = p.v; await bridge.refreshUsage(); });
    case 'modelNew': S.set.model = modelForm(); S.set.msg = null; break;
    case 'modelEdit': { const pr = S.providers.find(x => x.connectionId === p.id); if (pr) { S.set.model = modelForm(pr); S.set.msg = null; } break; }
    case 'modelCancel': S.set.model = null; S.set.msg = null; break;
    case 'sadv': if (S.set.model) S.set.model.adv = !S.set.model.adv; break;
    case 'ssave': return run(saveModel);
    case 'sclearkey': return run(async () => { const id = S.set.model && S.set.model.connectionId; if (!id) return; await client.deleteProvider(id); S.set.model = null; await bridge.refreshProviders(); await reload(['state']); S.set.msg = { ok: true, t: '已移除此提供商及其密钥' }; });
    case 'stest': return run(testModel);
    case 'sfolder': S.set.msg = { ok: true, t: '数据文件夹在：' + (S.dataDir || S.set.folder) + '。请在系统的文件管理器中打开它（浏览器里不能直接替你打开）。' }; break;
    case 'smode': S.set.stt = Object.assign({}, S.set.stt, { mode: p.id }); break;

    case 'yes': return run(() => confirmYes());
  }
  renderFn();
}

// ---------- 动作的具体实现 ----------
function setPath(path, v) {
  const ALLOWED = ['set', 'picker', 'link', 'sourceTitle', 'sourceText', 'sourceQuery', 'production', 'graphQuery', 'historyEdit', 'mineQ', 'noteEdit', 'metaEdit'];
  const ks = path.split('.');
  if (ks.some(k => ['__proto__', 'constructor', 'prototype'].includes(k)) || !ALLOWED.includes(ks[0])) return;
  let o = S;
  for (let i = 0; i < ks.length - 1; i++) { o = o[ks[i]]; if (o === undefined || o === null) return; }
  o[ks[ks.length - 1]] = v;
}

async function loadNodeInfo(id) {
  const r = await client.node(id, S.graph.inferred);
  S.nodeInfo[id] = r;
}
async function loadExpertInfo(id) { S.expertInfo[id] = await client.expert(id); }

async function soloThread(expertId) {
  const cur = S.threads.length ? T() : null;
  const reusable = cur && !cur.running && (!cur.msgs.length || (expertId && cur.experts.length === 1 && cur.experts[0] === String(expertId)));
  const th = reusable ? cur : await bridge.createThread([], cur ? cur.modelId : '');
  if (expertId) { const r = await client.setThreadExperts(th._id, [Number(expertId)]); th.experts = r.experts.map(String); }
  S.active = th.id; S.page = 'chat'; S.sideOpen = false; S.panel = null;
  return th;
}

async function changeSeats(a, id) {
  const th = T();
  if (!th || th.running) return;
  let ids = th.experts.slice();
  if (a === 'pickExpert') { if (!canChat(ex(id))) return; await soloThread(id); return; }
  if (a === 'toggleRoster') { if (!canChat(ex(id))) return; ids = ids.includes(String(id)) ? ids.filter(i => i !== String(id)) : [...ids, String(id)]; }
  if (a === 'removeExpert') ids = ids.filter(i => i !== String(id));
  const r = await client.setThreadExperts(th._id, ids.map(Number));
  th.experts = r.experts.map(String);
  th.mode = th.experts.length > 1 ? 'together' : 'each';
}

async function sendQuestion() {
  const th = T(), q = (th.draft || '').trim();
  if (!q || th.running || !S.hasModel || !th.experts.length) return;
  const marks = th.assets.map(Number);
  await client.ask(th._id, q, marks);
  th.draft = ''; th.assets = []; th.sources = []; th.outputs = []; th.running = true;
  await bridge.loadThread(th.id);
  th.running = true;
  bridge.startPolling();
}

async function batch(action) {
  if (S.batch.length < 2) return;
  const els = batchEligible(action);
  if (!els.length) return;
  const ids = els.map(e => e.id);
  if (action === 'consult') { const th = await bridge.createThread([], T() ? T().modelId : ''); const r = await client.setThreadExperts(th._id, ids.map(Number)); th.experts = r.experts.map(String); th.mode = 'together'; S.batch = []; S.page = 'chat'; renderFn(); return; }
  if (action === 'delete' || action === 'evolve') { S.confirm = { k: 'expertBatch', action, ids }; renderFn(); return; }
  if (action === 'generate') return run(async () => { const r = await client.batchExperts('generate', ids.map(Number)); S.batch = S.batch.filter(i => !ids.includes(i)); S.batchNotice = '已开始生成 ' + r.done + ' 位专家，可在后台任务里查看进度。'; await reload(['state']); });
}
function batchEligible(action) {
  return S.batch.map(ex).filter(e => e && e.st !== 'deleted' && ({ consult: canChat(e), generate: e.st === 'suggest', evolve: e.st === 'growable', delete: !busy(e) })[action]);
}

async function openBook(b, ch) {
  await bridge.loadBookInfo(b);
  await bridge.loadChapter(b, ch);
  Object.assign(S, { page: 'lib', libSec: 'books', book: b.id, dtab: 'orig', ch, hl: null, panel: null, selTxt: null, noteEdit: null, metaEdit: null, libGraphFull: false });
}
async function openAt(id) {
  let loc = null;
  const sid = String(id);
  if (sid.startsWith('n')) { const n = S.nodes.find(x => x.src === sid); if (n) loc = { b: n.srcBook, ch: n.ch, p: n.p }; }
  else { const m = window_notes()[sid]; if (m) loc = { b: m.book, ch: m.ch, p: m.p }; }
  if (!loc) return;
  const b = bk(loc.b); if (!b || b.deleted) return;
  await openBook(b, loc.ch - 1);
  S.hl = { ch: loc.ch - 1, p: loc.p };
}
const window_notes = () => (typeof NOTES !== 'undefined' ? NOTES : {});

async function importFile(file) {
  if (!file) return;
  S.importBusy = true; S.importMsg = null; renderFn();
  try {
    const bytes = await file.arrayBuffer();
    const r = await client.importFile(bytes, file.name);
    if (r.duplicate) { S.importMsg = { ok: false, t: r.message }; return; }
    if (r.failed) { S.importOpen = false; S.libSec = 'books'; S.libView = 'list'; S.page = 'lib'; await reload(['state']); toast(false, r.message); return; }
    S.importOpen = false; S.page = 'lib'; S.libSec = 'books'; S.libView = 'list'; S.book = null;
    await reload(['state']);
    if (r.waiting_model) toast(true, '已导入。还没有接入模型，处理要等接入后点“开始处理”。');
  } finally { S.importBusy = false; }
}
async function importText() {
  const text = (S.sourceText || '').trim();
  if (!/^https?:\/\/\S+$/.test((S.link || '').trim())) { S.importMsg = { ok: false, t: '请粘贴以 http:// 或 https:// 开头的完整链接。' }; return; }
  if (!text) { S.importMsg = { ok: false, t: '请粘贴这个链接的正文。我们不会替你联网抓取页面；需要登录的页面也读不到。' }; return; }
  const r = await client.importText({ title: (S.sourceTitle || '').trim(), text, url: S.link.trim() });
  if (r.duplicate) { S.importMsg = { ok: false, t: r.message }; return; }
  S.importOpen = false; S.page = 'lib'; S.libSec = 'books'; S.libView = 'list';
  await reload(['state']);
}

function modelForm(pr) {
  return { connectionId: pr ? pr.connectionId : '', name: pr ? pr.name : '', provider: pr ? pr.provider : 'openai', base_url: pr ? pr.base_url : '', key: '', keyTail: pr ? pr.keyTail : '',
           model: pr ? pr.models.map(m => m.model + (m.name !== m.model ? ' | ' + m.name : '')).join('\n') : '', adv: false, timeout: pr ? pr.timeout : 300, max_tokens: pr ? pr.max_tokens : 32000,
           thinking: pr ? pr.thinking : '', testModel: '' };
}
function providerBody(f) {
  return { name: f.name, provider: f.provider, base_url: f.base_url, api_key: f.key, models_text: f.model, timeout: f.timeout, max_tokens: f.max_tokens, thinking: f.thinking };
}
async function saveModel() {
  const f = S.set.model; if (!f || S.set.modelBusy) return;
  S.set.modelBusy = true; renderFn();
  try {
    const pv = await client.saveProvider(providerBody(f), f.connectionId || undefined);
    S.set.model = null; await bridge.refreshProviders(); await reload(['state']);
    S.set.msg = { ok: true, t: '已保存 ' + pv.name };
  } catch (e) { S.set.msg = { ok: false, t: e.message }; }
  finally { S.set.modelBusy = false; }
}
async function testModel() {
  const f = S.set.model; if (!f || S.set.modelBusy) return;
  S.set.modelBusy = true; S.set.msg = null; renderFn();
  try {
    let id = f.connectionId;
    if (!id) { const pv = await client.saveProvider(providerBody(f)); id = pv.id; f.connectionId = id; await bridge.refreshProviders(); }
    else if (f.key.trim()) { await client.saveProvider(providerBody(f), id); f.key = ''; await bridge.refreshProviders(); }
    const first = (f.model.split(/\r?\n/)[0] || '').split('|')[0].trim();
    const r = await client.testProvider(id, f.testModel || first);
    S.set.msg = { ok: r.ok, t: r.ok ? (f.testModel || first) + ' 连接成功' : r.message };
    await reload(['state']);
  } catch (e) { S.set.msg = { ok: false, t: e.message }; }
  finally { S.set.modelBusy = false; }
}

async function confirmYes() {
  const c = S.confirm; S.confirm = null; if (!c) return;
  if (c.k === 'thread') { const th = S.threads.find(x => x.id === c.id); await client.deleteThread(th._id); S.threads = S.threads.filter(x => x.id !== c.id); if (!S.threads.length) await bridge.createThread([]); if (S.active === c.id) S.active = S.threads[0].id; await bridge.loadThread(S.active); }
  if (c.k === 'del') { await client.deleteExpert(c.id); S.panel = null; await reload(['state']); await bridge.refreshThreads(); }
  if (c.k === 'expertBatch') {
    const r = await client.batchExperts(c.action === 'delete' ? 'delete' : 'evolve', c.ids.map(Number));
    S.batch = S.batch.filter(i => !c.ids.includes(i));
    S.batchNotice = c.action === 'delete' ? '已移到「已删除」，可随时恢复。' : '已开始进化 ' + r.done + ' 位专家，可在后台任务里查看进度。';
    await reload(['state']); await bridge.refreshThreads();
  }
  if (c.k === 'split') { await client.splitNode(c.id); S.panel = null; await bridge.refreshGraph(); }
  if (c.k === 'mark') { await client.deleteMark(c.id); S.panel = null; await bridge.refreshMarks(); S.threads.forEach(th => { th.assets = th.assets.filter(x => x !== c.id); }); if (S.book) await bridge.loadChapter(bk(S.book), S.ch); }
  if (c.k === 'bdel') { await client.deleteSource(c.id, false); if (S.libScope === c.id) S.libScope = 'all'; if (S.book === c.id) S.book = null; S.panel = null; bridge.dropChapters(c.id); await reload(['all']); }
  if (c.k === 'bhard') { await client.deleteSource(c.id, true); if (S.libScope === c.id) S.libScope = 'all'; if (S.book === c.id) S.book = null; S.panel = null; bridge.dropChapters(c.id); await reload(['all']); }
}

function boot(deps) {
  client = deps.client; bridge = deps.bridge; renderFn = deps.render || (() => {}); downloadFn = deps.download || (() => {}); S = newState();
  bridge.init({ client, hooks: { S: () => S, SRC: () => D.SRC, TOPICS: () => D.TOPICS, TEDGES: () => D.TEDGES, NOTES: () => D.NOTES, render: () => renderFn() } });
  return S;
}
async function load() {
  try { await bridge.refreshAll(); S.ready = true; S.loadError = ''; }
  catch (e) { S.loadError = e.message; }
  renderFn();
}

if (typeof module !== 'undefined') module.exports = { D, boot, load, dispatch, setPath, liveNodes, getState: () => S, T, ex, bk, canChat, chatReady, liveBooks, bookTitle, posText, markText, batchEligible,
  KINDS, KIND_TITLE, TYPES, TONE, OUT_KINDS, USAGE_TASKS, SRC_STEPS, busy };
