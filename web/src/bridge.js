'use strict';
/* 数据桥：把后端的真实数据装进设计画面代码读取的那些全局对象。
   画面函数照旧读 S / SRC / NOTES / INFER / PROFILE / TOPICS / TEDGES，不知道数据已经是真的了。
   所有"改数据"的动作先调后端，成功后调用这里的 refresh，再 render。
   设计原型里在前端模拟后端的部分（tick 推进、runRound 直连模型、startBook 造书、createOutput 假生成、演示数据）都不使用。 */

const BRIDGE = (() => {
  let client, hooks, pollTimer = null, alive = true;
  const chapterCache = new Map();

  const TONES = { 岗位: 'blue', 领域: 'green', 思维: 'violet' };
  const ST = { suggested: 'suggest', generating: 'generating', ready: 'ready', evolvable: 'growable', evolving: 'growing', deleted: 'deleted' };
  const SRC_ST = { queued: 'processing', waiting_model: 'waiting', processing: 'processing', done: 'done', failed: 'failed' };

  const need = (o, keys, where) => { for (const k of keys) if (o == null || o[k] === undefined) throw new Error('后端缺少字段：' + where + '.' + k); return o; };
  const clearObj = o => { for (const k of Object.keys(o)) delete o[k]; };

  function init(deps) { client = deps.client; hooks = deps.hooks; }

  // ---------- 翻译：后端形状 → 画面形状 ----------
  const toExpert = e => {
    need(e, ['id', 'name', 'kind', 'status', 'dims'], '专家');
    if (!ST[e.status]) throw new Error('未知的专家状态：' + e.status);
    return { id: String(e.id), name: e.name, kind: e.kind, st: ST[e.status], au: e.author_count, n: e.node_count, limited: !!e.limited,
             pg: e.progress || 0, tagline: e.tagline || '', topics: e.topics || [], dims: e.dims || [], char: e.avatar_char || (e.name || '?')[0] };
  };
  const toBook = s => {
    need(s, ['id', 'title', 'kind', 'status', 'imported'], '资料');
    if (!SRC_ST[s.status]) throw new Error('未知的资料状态：' + s.status);
    return { id: String(s.id), title: s.title, author: s.author || '未知', kind: s.kind, fmt: s.fmt || '', st: SRC_ST[s.status], pg: s.progress || 0, step: s.step || '',
             imported: s.imported, deleted: !!s.deleted, fail: s.err || '', perm: !!s.permanent, nodes: s.nodes || 0, chapters: [], ex: [], lim: [] };
  };
  const toNode = n => {
    need(n, ['id', 'kind', 'text', 'source', 'ch', 'p'], '节点');
    return { id: String(n.id), tp: n.kind, t: n.text, au: n.author || '', src: 'n' + n.id, srcBook: String(n.source), tp0: n.topic || '（未分类）', users: (n.users || []).map(String), rel: [], basis: n.basis };
  };
  const toMark = m => ({ id: String(m.id), kind: m.kind, book: String(m.source), ch: m.ch, p: m.p, q: m.quote, note: m.note || '' });
  const toProvider = p => {
    need(p, ['id', 'name', 'provider', 'base_url', 'models'], '模型提供商');
    return { connectionId: p.id, name: p.name, provider: p.provider, base_url: p.base_url, timeout: p.timeout, max_tokens: p.max_tokens, thinking: p.thinking || '',
             keySet: !!p.key_set, keyTail: p.key_tail || '', keyStore: p.key_store || '', models: p.models.map(m => ({ id: p.id + ':' + m.model, model: m.model, name: m.name })) };
  };
  const toOutput = o => ({ id: 'o' + o.id, _id: o.id, type: o.kind, title: o.title, status: o.status === 'queued' ? 'running' : o.status, progress: o.progress || 0,
                           sources: [], requirement: '', err: o.err || '', body: o.body || '', cards: [] });

  // 回答片段：后端 {text, kind, refs, note} → 画面的 [[{x},{s},{i},{n},{m}...]]
  const toParts = parts => {
    if (!Array.isArray(parts)) throw new Error('后端缺少字段：回答.parts');
    return parts.map(p => {
      need(p, ['text', 'kind'], '回答片段');
      const out = [{ x: p.text }];
      if (p.kind === '原文' && p.refs && p.refs.length) out.push({ s: 'n' + p.refs[0] });
      else if (p.kind === '推断' && p.refs && p.refs.length) out.push({ i: 'inf' + p.refs.join('_') });
      else if (p.kind === '笔记' && p.note != null) out.push({ m: String(p.note) });
      else out.push({ n: 1 });
      return out;
    });
  };
  const toMessage = (m, group) => {
    need(m, ['id', 'role'], '消息');
    if (m.role === 'me') return { role: 'me', id: 'm' + m.id, text: m.text, assets: (m.attachments || []).map(String), sources: [], outputs: [] };
    return { role: 'ex', id: 'm' + m.id, ex: String(m.expert), st: m.status, round: 1, error: m.err || '', answer: m.status === 'done' ? toParts(m.parts) : [],
             assets: [], mode: group ? 'together' : 'each', group, modelName: '' };
  };
  const toThread = t => {
    need(t, ['id', 'title', 'experts', 'messages'], '对话');
    const group = (t.experts || []).length > 1;
    return { id: 't' + t.id, _id: t.id, title: t.title, experts: t.experts.map(String), mode: group ? 'together' : 'each', round: 1, assets: [], sources: [], outputs: [],
             draft: '', modelId: t.model || '', web: false, running: !!t.running, msgs: t.messages.map(m => toMessage(m, group)) };
  };
  const toUsage = r => {
    const d = new Date(r.t * 1000), pad = x => (x < 10 ? '0' : '') + x;
    return { d: pad(d.getMonth() + 1) + '-' + pad(d.getDate()), t: pad(d.getHours()) + ':' + pad(d.getMinutes()), task: r.task, obj: r.obj || r.model || '',
             in: r.tokens_in, out: r.tokens_out, cached: r.tokens_cached, ms: r.ms, ok: r.ok ? 1 : 0, known: r.usage_known ? 1 : 0 };
  };

  // ---------- 刷新：把后端数据装进画面的全局对象 ----------
  async function refreshAll() {
    const st = await client.state();
    const S = hooks.S();
    S.hasModel = st.has_model; S.dataDir = st.data_dir; S.modelList = st.models;
    S.books = st.sources.map(toBook).concat(st.deleted_sources.map(toBook).map(b => Object.assign(b, { deleted: true })));
    S.experts = st.experts.map(toExpert);
    S.tasksRemote = st.tasks;
    await Promise.all([refreshProviders(), refreshGraph(), refreshMarks(), refreshThreads(), refreshOutputs()]);
  }
  async function refreshProviders() {
    const r = await client.providers();
    hooks.S().providers = r.providers.map(toProvider);
  }
  async function refreshGraph() {
    const g = await client.graph({});
    const S = hooks.S();
    S.nodes = g.nodes.map(toNode);
    const SRC = hooks.SRC(); clearObj(SRC);
    for (const n of g.nodes) SRC['n' + n.id] = { b: String(n.source), ch: n.ch, p: n.p, au: n.author || '', q: n.quote || '' };
    const T = hooks.TOPICS(), E = hooks.TEDGES(); T.length = 0; E.length = 0;
    const cx = 350, cy = 200, count = g.topics.length;
    g.topics.forEach((t, i) => {
      const a = (Math.PI * 2 * i) / Math.max(1, count) - Math.PI / 2, R = count > 1 ? 130 : 0;
      T.push({ id: t.name, name: t.name, x: Math.round(cx + R * Math.cos(a)), y: Math.round(cy + R * Math.sin(a) * 0.8) });
    });
    for (let i = 1; i < T.length; i++) E.push([T[0].id, T[i].id]);
  }
  async function refreshMarks() {
    const r = await client.marks({});
    const N = hooks.NOTES(); clearObj(N);
    for (const m of r.marks) N[String(m.id)] = toMark(m);
  }
  async function refreshOutputs() {
    const r = await client.outputs();
    hooks.S().outputs = r.outputs.map(toOutput);
  }
  async function refreshThreads() {
    const S = hooks.S();
    const r = await client.threads();
    const keep = new Map((S.threads || []).map(t => [t.id, t]));
    S.threads = r.threads.map(row => keep.get('t' + row.id) || { id: 't' + row.id, _id: row.id, title: row.title, experts: [], mode: 'each', round: 1, assets: [], sources: [], outputs: [], draft: '', modelId: '', web: false, running: false, msgs: [] });
    if (!S.threads.length) await createThread([]);
    if (!S.threads.find(t => t.id === S.active)) S.active = S.threads[0].id;
    await loadThread(S.active);
  }
  async function loadThread(id) {
    const S = hooks.S(), t = S.threads.find(x => x.id === id);
    if (!t) return;
    const full = toThread(await client.thread(t._id));
    Object.assign(t, full, { draft: t.draft, assets: t.assets, sources: t.sources, outputs: t.outputs, id });
  }
  async function refreshUsage() {
    const S = hooks.S(), f = S.set.uf;
    const r = await client.usage({ range: f.range === 'all' ? '' : f.range, task: f.task });
    S.set.usage = r.detail.map(toUsage);
  }
  async function createThread(experts, model) {
    const S = hooks.S(), r = await client.newThread((experts || []).map(Number), model || '');
    const t = { id: 't' + r.id, _id: r.id, title: '新对话', experts: (experts || []).map(String), mode: 'each', round: 1, assets: [], sources: [], outputs: [], draft: '', modelId: model || '', web: false, running: false, msgs: [] };
    S.threads.unshift(t); S.active = t.id;
    return t;
  }

  // ---------- 资料正文：按章读取 ----------
  async function loadChapter(book, chIndex) {
    const key = book.id + ':' + (chIndex + 1);
    if (!chapterCache.has(key)) {
      const r = await client.sourceText(book.id, chIndex + 1);
      chapterCache.set(key, r);
      if (!book.chapters.length) book.chapters = r.chapters.map(c => ({ title: c.title, paras: [] }));
      if (book.chapters[chIndex]) book.chapters[chIndex].paras = r.segments.map(s => s.text);
    }
    return chapterCache.get(key);
  }
  async function loadBookInfo(book) {
    if (book.chapters.length && book._info) return;
    const d = await client.source(book.id);
    book.chapters = d.chapters.map(c => ({ title: c.title, paras: [] }));
    book._info = true; book.explain = d.explain; book.summary = d.summary;
  }
  const dropChapters = id => { for (const k of [...chapterCache.keys()]) if (!id || k.startsWith(id + ':')) chapterCache.delete(k); };

  // ---------- 轮询：对话、处理中的资料、生成中的专家 ----------
  function startPolling() {
    if (pollTimer) return;
    pollTimer = setInterval(async () => {
      if (!alive) return;
      try {
        const S = hooks.S(), t = S.threads.find(x => x.id === S.active);
        if (t && t.running) await loadThread(t.id);
        const busy = (S.books || []).some(b => b.st === 'processing') || (S.experts || []).some(e => ['generating', 'growing'].includes(e.st)) || (S.outputs || []).some(o => o.status === 'running');
        if (busy) await refreshLight();
        if (!(t && t.running) && !busy) { clearInterval(pollTimer); pollTimer = null; }
        hooks.render();
      } catch (e) { /* 轮询失败不打断界面 */ }
    }, 1200);
  }
  async function refreshLight() {
    const st = await client.state(), S = hooks.S();
    S.books = st.sources.map(toBook).concat(st.deleted_sources.map(toBook).map(b => Object.assign(b, { deleted: true })));
    S.experts = st.experts.map(toExpert); S.tasksRemote = st.tasks; S.hasModel = st.has_model;
    await refreshGraph(); await refreshOutputs();
  }
  const stopAll = () => { alive = false; if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } };

  return { init, refreshAll, refreshProviders, refreshGraph, refreshMarks, refreshOutputs, refreshThreads, refreshUsage, refreshLight, loadThread, loadChapter, loadBookInfo,
           createThread, dropChapters, startPolling, stopAll, toBook, toExpert, toNode, toParts, toThread, toMark, toProvider, toOutput, toUsage, TONES };
})();

if (typeof module !== 'undefined') module.exports = { BRIDGE };
