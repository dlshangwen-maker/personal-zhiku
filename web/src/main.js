'use strict';
/* 浏览器入口：事件转发 + 渲染（保持焦点和滚动位置）。不含任何业务逻辑，业务都在 store.js。 */
(function () {
  if (typeof document === 'undefined') return;
  const client = makeClient((u, i) => fetch(u, i), '');
  const S = boot({ client, bridge: BRIDGE, render, download });

  function download(name, text) {
    const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
    const a = document.createElement('a'); a.href = url; a.download = name; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function render() {
    const root = document.getElementById('app'), f = document.activeElement, fid = f && f.id, ss = f && f.selectionStart;
    const msgs = document.getElementById('msgs'), thr = S.threads.length ? T() : null, same = msgs && thr && msgs.dataset.thread === thr.id;
    const top = same ? msgs.scrollTop : 0, atBottom = same && msgs.scrollHeight - msgs.clientHeight - msgs.scrollTop < 40;
    const key = S.page + S.libSec + S.libView + S.book, wr = root.querySelector('.wrap'), wt = wr ? wr.scrollTop : 0, samePage = root.dataset.section === key;
    root.dataset.section = key;
    const txt = document.querySelector('.txt'), ttop = txt ? txt.scrollTop : 0;
    const oldPicker = root.querySelector('.picker-table'), pickerTop = oldPicker ? oldPicker.scrollTop : 0;
    root.innerHTML = view(S);
    const np = root.querySelector('.picker-table'); if (np && oldPicker && np.dataset.section === oldPicker.dataset.section) np.scrollTop = pickerTop;
    const kf = root.querySelector('#set_model_key'); if (kf) kf.value = S.set.model.key;
    if (samePage && wr) { const w2 = root.querySelector('.wrap'); if (w2) w2.scrollTop = wt; }
    const m2 = document.getElementById('msgs'); if (m2) m2.scrollTop = atBottom || !same ? m2.scrollHeight : top;
    const t2 = document.querySelector('.txt'); if (t2) { t2.scrollTop = ttop; const on = t2.querySelector('.para.on'); if (on && S.hl && !S.hl.done) { on.scrollIntoView({ block: 'center' }); S.hl.done = true; } }
    if (fid) { const el = document.getElementById(fid); if (el && !el.closest('[inert]')) { el.focus({ preventScroll: true }); try { el.setSelectionRange(ss, ss); } catch (e) {} } }
    else if (f && f.dataset && f.dataset.act) { const r = Array.from(root.querySelectorAll('[data-act]')).find(el => el.dataset.act === f.dataset.act && el.dataset.id === f.dataset.id && !el.disabled && !el.closest('[inert]')); if (r) r.focus({ preventScroll: true }); }
    if (S.copied) { const id = S.copied; S.copied = null; copyAnswer(id); }
  }

  async function copyAnswer(id) {
    const m = S.threads.flatMap(t => t.msgs).find(x => x.id === id); if (!m) return;
    const text = m.answer.map(p => p.map(s => s.x || '').join('')).join('\n\n');
    try { await navigator.clipboard.writeText(text); } catch (e) { const ta = document.createElement('textarea'); ta.value = text; document.body.append(ta); ta.select(); try { document.execCommand('copy'); } catch (e2) {} ta.remove(); }
  }

  document.addEventListener('click', e => {
    const el = e.target.closest('[data-act]');
    if (!el || el.disabled) { if (S.composerPop && !e.target.closest('.model-anchor')) dispatch('composerPop', { id: S.composerPop }); if (S.taskOpen && !e.target.closest('.task-anchor')) dispatch('toggleTasks'); return; }
    if (el.tagName === 'INPUT' || el.tagName === 'SELECT' || el.tagName === 'OPTION') return;
    if (el.tagName === 'A') return;
    dispatch(el.dataset.act, { id: el.dataset.id });
  });
  document.addEventListener('dragover', e => { if (e.target.closest('.file-drop')) e.preventDefault(); });
  document.addEventListener('drop', e => { if (!e.target.closest('.file-drop')) return; e.preventDefault(); dispatch('importFile', { file: e.dataTransfer.files[0] }); });
  document.addEventListener('change', async e => {
    const el = e.target;
    if (el.id === 'localFile') { dispatch('importFile', { file: el.files[0] }); return; }
    if (el.id === 'restoreFile') {
      const file = el.files[0]; if (!file) return;
      try { await client.restore(await file.arrayBuffer()); toast(true, '已恢复。页面会重新载入。'); render(); setTimeout(() => location.reload(), 800); } catch (er) { S.set.msg = { ok: false, t: er.message }; render(); }
      return;
    }
    if (el.tagName === 'SELECT' && el.dataset.bind && el.dataset.bind.startsWith('set.uf.')) { dispatch('usageFilter', { k: el.dataset.bind.split('.')[2], v: el.value }); return; }
    if (el.tagName === 'SELECT' && el.dataset.act) { dispatch(el.dataset.act, { id: el.value }); return; }
    if (el.tagName === 'INPUT' && el.dataset.act) { dispatch(el.dataset.act, { id: el.dataset.id }); return; }
    if (el.dataset && el.dataset.bind && el.tagName === 'SELECT') dispatch('bind', { p: el.dataset.bind, v: el.value });
  });
  document.addEventListener('input', e => {
    const b = e.target.dataset && e.target.dataset.bind; if (!b) return;
    if (b === 'draft') { T().draft = e.target.value; e.target.style.height = 'auto'; e.target.style.height = Math.min(160, e.target.scrollHeight) + 'px'; }
    else if (b === 'rename' && S.renaming) S.renaming.v = e.target.value;
    else if (['sourceQuery', 'mineQ', 'graphQuery', 'picker.query'].includes(b)) dispatch('bind', { p: b, v: e.target.value });
    else if (e.target.tagName !== 'SELECT') setPath(b, e.target.value);
  });
  document.addEventListener('mouseup', () => {
    const sel = window.getSelection && window.getSelection();
    if (!sel || sel.isCollapsed || !sel.anchorNode) return;
    const a = sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement, para = a && a.closest && a.closest('.para');
    if (!para) return;
    dispatch('sel', { book: para.dataset.book, ch: +para.dataset.ch, p: +para.dataset.p, text: sel.toString() });
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') dispatch('esc');
    const composing = e.isComposing || e.keyCode === 229;      // 中文输入法选字时的回车不当作发送
    if (e.key === 'Enter' && !composing) {
      if (e.target.id === 'q' && !e.shiftKey) { e.preventDefault(); dispatch('send'); }
      if (e.target.id === 'historyEdit_title') { e.preventDefault(); dispatch('threadSave'); }
      if (e.target.id === 'rn') { e.preventDefault(); dispatch('renameSave'); }
      if (e.target.id === 'link') { e.preventDefault(); dispatch('linkImport'); }
    }
    if ((e.key === 'Enter' || e.key === ' ') && e.target.dataset && e.target.dataset.act && e.target.tagName === 'g') { e.preventDefault(); dispatch(e.target.dataset.act, { id: e.target.dataset.id }); }
  });
  window.addEventListener('DOMContentLoaded', () => { render(); load(); });
})();
