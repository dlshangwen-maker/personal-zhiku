'use strict';
/* API 客户端：前端和后端之间的唯一通道。只发给本机服务；密钥永远不经过这里。
   fetch 通过参数注入，所以能在 node 里直接对真实后端做端到端测试。 */

function makeClient(fetchImpl, base) {
  base = base || '';
  async function call(method, path, body, opts) {
    const init = { method, headers: {} };
    if (opts && opts.raw !== undefined) { init.body = opts.raw; Object.assign(init.headers, opts.headers || {}); }
    else if (body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
    let r;
    try { r = await fetchImpl(base + path, init); }
    catch (e) { throw Object.assign(new Error('连不上本机服务。请确认程序仍在运行。'), { network: true }); }
    const ct = (r.headers && r.headers.get && r.headers.get('Content-Type')) || '';
    let data = null;
    try { data = ct.includes('json') ? await r.json() : await r.text(); } catch (e) { data = null; }
    if (!r.ok) {
      const err = new Error((data && data.error) || '请求失败（' + r.status + '）');
      err.status = r.status;
      throw err;
    }
    return data;
  }
  const q = obj => {
    const parts = Object.entries(obj || {}).filter(([, v]) => v !== undefined && v !== null && v !== '' && v !== 'all')
      .map(([k, v]) => encodeURIComponent(k) + '=' + encodeURIComponent(v));
    return parts.length ? '?' + parts.join('&') : '';
  };
  const j = (m, p, b) => call(m, p, b);
  return {
    state: () => j('GET', '/api/state'),
    providers: () => j('GET', '/api/providers'),
    saveProvider: (form, id) => j('POST', '/api/providers' + (id ? '/' + id : ''), form),
    deleteProvider: id => j('DELETE', '/api/providers/' + id),
    testProvider: (id, model) => j('POST', '/api/providers/' + id + '/test', { model }),
    importFile: (bytes, name) => call('POST', '/api/import/file', undefined, { raw: bytes, headers: { 'X-Filename': encodeURIComponent(name), 'Content-Type': 'application/octet-stream' } }),
    importText: form => j('POST', '/api/import/text', form),
    source: id => j('GET', '/api/sources/' + id),
    sourceText: (id, ch) => j('GET', '/api/sources/' + id + '/text' + q({ ch })),
    editSource: (id, form) => j('POST', '/api/sources/' + id + '/edit', form),
    retrySource: id => j('POST', '/api/sources/' + id + '/retry', {}),
    startWaiting: () => j('POST', '/api/sources/start', {}),
    deleteSource: (id, hard) => j('DELETE', '/api/sources/' + id + (hard ? '?hard=1' : '')),
    restoreSource: id => j('POST', '/api/sources/' + id + '/restore', {}),
    removeSource: id => j('POST', '/api/sources/' + id + '/remove', {}),
    marks: f => j('GET', '/api/marks' + q(f)),
    addMark: m => j('POST', '/api/marks', m),
    deleteMark: id => j('DELETE', '/api/marks/' + id),
    graph: f => j('GET', '/api/graph' + q(f)),
    node: (id, inferred) => j('GET', '/api/nodes/' + id + q({ inferred: inferred ? 1 : '' })),
    splitNode: id => j('POST', '/api/nodes/' + id + '/split', {}),
    suggestExperts: () => j('POST', '/api/experts/suggest', {}),
    expert: id => j('GET', '/api/experts/' + id),
    generateExpert: id => j('POST', '/api/experts/' + id + '/generate', {}),
    evolveExpert: id => j('POST', '/api/experts/' + id + '/evolve', {}),
    renameExpert: (id, name) => j('POST', '/api/experts/' + id + '/rename', { name }),
    deleteExpert: id => j('DELETE', '/api/experts/' + id),
    restoreExpert: id => j('POST', '/api/experts/' + id + '/restore', {}),
    batchExperts: (action, ids) => j('POST', '/api/experts/batch', { action, ids }),
    exportExpert: id => j('GET', '/api/experts/' + id + '/export'),
    threads: () => j('GET', '/api/threads'),
    newThread: (experts, model) => j('POST', '/api/threads', { experts, model }),
    thread: id => j('GET', '/api/threads/' + id),
    setThreadExperts: (id, ids) => j('POST', '/api/threads/' + id + '/experts', { ids }),
    setThreadModel: (id, model) => j('POST', '/api/threads/' + id + '/model', { model }),
    renameThread: (id, title) => j('POST', '/api/threads/' + id + '/rename', { title }),
    deleteThread: id => j('DELETE', '/api/threads/' + id),
    ask: (id, question, marks) => j('POST', '/api/threads/' + id + '/ask', { question, marks: marks || [] }),
    stopAsk: id => j('POST', '/api/threads/' + id + '/stop', {}),
    retryMessage: id => j('POST', '/api/messages/' + id + '/retry', {}),
    usage: f => j('GET', '/api/usage' + q(f)),
    usageCsvUrl: f => '/api/usage.csv' + q(f),
    tasks: () => j('GET', '/api/tasks'),
    restore: bytes => call('POST', '/api/restore', undefined, { raw: bytes, headers: { 'Content-Type': 'application/zip' } }),
    outputs: () => j('GET', '/api/outputs'),
    createOutput: form => j('POST', '/api/outputs', form),
    output: id => j('GET', '/api/outputs/' + id),
    deleteOutput: id => j('DELETE', '/api/outputs/' + id),
    folder: () => j('GET', '/api/folder'),
  };
}

if (typeof module !== 'undefined') module.exports = { makeClient };
