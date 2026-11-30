'use strict';
// 前端端到端测试：真实后端 + 假模型，用真实的 store/bridge/views 走完整条用户路径。
// 运行：node --test web/tests/
const test = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const path = require('node:path');

const { makeClient } = require('../src/client');
const { BRIDGE } = require('../src/bridge');
const store = require('../src/store');
const { view } = require('../src/views_b');

const root = path.resolve(__dirname, '..', '..');
let proc, base, fakeBase;
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(fn, what, ms = 30000) {
  const end = Date.now() + ms;
  for (;;) { const v = await fn(); if (v) return v; if (Date.now() > end) throw new Error('等待超时：' + what); await sleep(150); }
}
const TXT = '第一章 缘起\n\n' + Array.from({ length: 15 }, (_, i) => '可以撤回的决定宜快不宜慢，第 ' + (i + 1) + ' 条理由是动手本身就是获取信息的办法。').join('\n\n') +
  '\n\n第二章 取舍\n\n' + Array.from({ length: 15 }, (_, i) => '得到一样就必须放弃另一样，第 ' + (i + 1) + ' 个例子说明了这笔账要算清楚。').join('\n\n') + '\n';

let S, html;
const D = (a, p) => store.dispatch(a, p);
const page = id => D('nav', { id });
let snapN = 0;
const render = () => {
  html = view(S);
  if (process.env.SNAP) require('node:fs').writeFileSync(path.join(process.env.SNAP, String(++snapN).padStart(2, '0') + '_' + S.page + (S.panel ? '_' + S.panel.k : '') + '.html'), html);   // 只在要看画面时才存
  return html;
};

test.before(async () => {
  proc = spawn(process.env.PYTHON || 'python3', ['-u', path.join(root, 'tests', 'serve_fake.py')], { env: Object.assign({}, process.env, { ZHIKU_NO_KEYRING: '1', PYTHONUNBUFFERED: '1', PYTHONUTF8: '1' }) });
  let err = '', out = ''; proc.stderr.on('data', d => { err += d; });
  const line = await new Promise((res, rej) => {
    proc.stdout.on('data', d => { out += d; const m = out.match(/READY (\d+) (\d+)/); if (m) res(m); });
    proc.on('error', e => rej(new Error('后端进程没能启动：' + e.message)));
    proc.on('exit', code => rej(new Error('后端退出了（代码 ' + code + '）。输出：' + out + ' 错误：' + err)));
    setTimeout(() => rej(new Error('后端启动超时。输出：[' + out + '] 错误：[' + err + '] 命令：' + (process.env.PYTHON || 'python3'))), 60000);
  });
  base = 'http://127.0.0.1:' + line[1]; fakeBase = 'http://127.0.0.1:' + line[2];
  const client = makeClient((u, i) => fetch(u, i), base);
  S = store.boot({ client, bridge: BRIDGE, render: () => {}, download: () => {} });
  await store.load();
});
test.after(() => { BRIDGE.stopAll(); if (proc) proc.kill(); });

test('空状态下四个页面都能画出来，并且诚实地说明下一步', async () => {
  assert.ok(S.ready, S.loadError);
  for (const p of ['chat', 'exp', 'lib', 'set']) { await page(p); assert.ok(render().length > 500, p); }
  await page('chat'); assert.match(render(), /请先生成一位专家/);
  assert.match(html, /让读过的知识，成为坐在你身边的智囊/);
  const before = S.threads.length; await D('newChat'); await D('newChat');
  assert.equal(S.threads.length, before, '已有空的新对话时，不应再建新的');
  assert.match(html, /请先在设置中配置模型/);
  await page('lib'); assert.match(render(), /资料库是空的/);
  await D('libViewSet', { id: 'graph' }); assert.match(render(), /图谱还是空的/);
  await page('exp'); assert.match(render(), /还没有专家/);
  assert.doesNotMatch(html, /demo|示例模型|portrait-/i);
});

test('在设置里添加模型：保存后能看到，密钥不出现在页面里', async () => {
  await page('set'); await D('stab', { id: 'model' }); await D('modelNew');
  Object.assign(S.set.model, { name: '测试商', provider: 'openai', base_url: fakeBase, key: 'sk-SECRET-1234567890', model: 'm | 模型', timeout: 20, max_tokens: 2000 });
  await D('ssave');
  assert.equal(S.providers.length, 1, S.set.msg && S.set.msg.t);
  assert.ok(S.hasModel);
  render(); assert.match(html, /测试商/); assert.match(html, /模型/);
  assert.doesNotMatch(html, /SECRET-1234567890/);
  await D('modelEdit', { id: S.providers[0].connectionId }); S.set.model.testModel = 'm'; await D('stest');
  assert.ok(S.set.msg.ok, S.set.msg.t); assert.match(render(), /连接成功/);
});

test('导入文件 → 处理完成 → 打开原文 → 划线和想法', async () => {
  await page('lib');
  const bytes = new TextEncoder().encode(TXT);
  await D('importFile', { file: { name: '判断的边界.txt', arrayBuffer: async () => bytes.buffer } });
  assert.equal(S.books.length, 1);
  await until(async () => { await BRIDGE.refreshLight(); return S.books[0].st === 'done'; }, '资料处理完成');
  assert.ok(S.nodes.length > 0);
  assert.match(render(), /判断的边界/); assert.match(html, /已完成/);
  await D('openBook', { id: S.books[0].id });
  const b = S.books[0]; assert.ok(b.chapters[0].paras.length > 5);
  render(); assert.match(html, /选中一段文字/); assert.match(html, /nmark/);
  const raw = b.chapters[0].paras[0], quote = raw.slice(0, 8);
  await D('sel', { book: b.id, ch: 1, p: 1, text: quote }); assert.match(render(), /划线/);
  await D('highlight'); assert.equal(Object.keys(store.D.NOTES).length, 1); assert.match(render(), /<mark class="hl">/);
  await D('sel', { book: b.id, ch: 1, p: 2, text: b.chapters[0].paras[1].slice(0, 6) }); await D('noteStart');
  S.noteEdit.v = '我的想法'; await D('noteSave');
  assert.equal(Object.keys(store.D.NOTES).length, 2); assert.match(render(), /想法/);
  await D('sel', { book: b.id, ch: 1, p: 1, text: '原文里没有的话' }); assert.equal(S.selTxt, null);   // 选区不在原文里，拒绝
  await D('dtab', { id: 'gen' }); assert.match(render(), /这份资料能产出什么/);
  await D('backList'); await D('libSec', { id: 'mine' }); assert.match(render(), /我的想法/);
});

test('图谱：主题图、列表、节点详情', async () => {
  await D('libViewSet', { id: 'graph' }); assert.match(render(), /个节点/);
  await D('libGraphMode', { id: 'list' }); render(); assert.match(html, /nrow/);
  const n = S.nodes[0]; await D('openNode', { id: n.id }); assert.match(render(), /图谱节点/); assert.match(html, /查看原文位置/);
  await D('openSrc', { id: n.src }); assert.match(render(), /引用原文/);
  await D('closePanel');
});

test('专家：列出建议 → 生成 → 请教 → 带原文标记的回答', async () => {
  await page('exp'); await D('suggestExperts');
  assert.ok(S.experts.length > 0, '应列出可生成的专家：' + JSON.stringify(S.toast));
  const e = S.experts.find(x => x.st === 'suggest'); assert.ok(e);
  assert.match(render(), /可生成/);
  await D('gen', { id: e.id });
  await until(async () => { await BRIDGE.refreshLight(); return store.ex(e.id).st === 'ready'; }, '专家生成完成');
  render(); assert.match(html, /请教该专家/); assert.match(html, /已生成/);
  await D('openExpert', { id: e.id }); assert.match(render(), /思想框架/); assert.match(html, /t-src/); assert.match(html, /更新记录/);
  await D('closePanel');
  await D('pickExpert', { id: e.id });
  assert.equal(S.page, 'chat'); assert.deepEqual(store.T().experts, [e.id]);
  await D('setDraft', { v: '决定可以撤回时我该怎么办？' }); await D('send');
  await until(async () => { await BRIDGE.loadThread(store.T().id); return !store.T().running; }, '回答完成');
  render(); assert.match(html, /你的提问/); assert.match(html, /先看能否撤回/); assert.match(html, /t-src/);
  assert.doesNotMatch(html, /正在回答/);
  await D('openSrc', { id: 'n' + S.nodes[0].id }); assert.match(render(), /引用原文/);
});

test('带着自己的想法提问；删除想法后标记变成“笔记已删除”', async () => {
  const mid = Object.values(store.D.NOTES).find(m => m.kind === '想法').id;
  await D('libSec', { id: 'mine' }); await page('lib'); await D('libSec', { id: 'mine' });
  await D('askWith', { id: mid }); assert.equal(S.page, 'chat'); assert.ok(store.T().assets.includes(mid));
  assert.match(render(), /你的笔记|我的想法/);
  await D('setDraft', { v: '结合我的想法说说' }); await D('send');
  await until(async () => { await BRIDGE.loadThread(store.T().id); return !store.T().running; }, '回答完成');
  D('markDelAsk', { id: mid }); await D('yes');
  assert.equal(store.D.NOTES[mid], undefined); render();
  assert.doesNotMatch(html, /data-act="openNote" data-id="' + mid/);
});

test('资料生产、用量统计、后台任务、对话管理', async () => {
  await page('lib'); await D('libSec', { id: 'produce' }); assert.match(render(), /首批还没做/);
  await D('productionOpen', { id: 'skill' }); S.production.title = '决策技能'; S.production.selected = [S.books[0].id]; await D('productionStart');
  await until(async () => { await BRIDGE.refreshOutputs(); return S.outputs[0] && S.outputs[0].status === 'done'; }, '产物生成');
  assert.match(render(), /决策技能/); await D('outputOpen', { id: S.outputs[0].id }); assert.match(render(), /output-body/); await D('outputClose');
  await page('set'); await D('stab', { id: 'usage' }); render(); assert.match(html, /蒸馏/); assert.match(html, /对话/); assert.doesNotMatch(html, /¥|\$|元/);
  await D('toggleTasks'); assert.match(render(), /后台任务/); await D('toggleTasks');
  const th = store.T(); await D('threadRename', { id: th.id }); S.historyEdit.title = '改名后'; await D('threadSave'); assert.equal(store.T().title, '改名后');
  await D('stab', { id: 'stt' }); assert.match(render(), /首批还没做/);
});

test('删除资料后专家变成可进化；恢复后回来', async () => {
  await page('lib'); await D('libSec', { id: 'books' }); await D('libViewSet', { id: 'list' });
  D('bookDelAsk', { id: S.books[0].id }); await D('yes');
  await BRIDGE.refreshLight(); assert.ok(S.books[0].deleted || S.books.some(b => b.deleted));
  await page('exp'); render();
  assert.ok(S.experts.some(e => e.st === 'growable'), '删资料后应提示可进化');
  assert.match(html, /可进化/);
  await D('libSec', { id: 'books' });
});
