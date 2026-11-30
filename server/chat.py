"""对话：专家回答的生成、三类标注、共同讨论、对话历史。

核心保证（都有测试）：
1. 每位专家只能依据**自己范围内**的图谱节点回答；提示里只放他的节点。
2. 回答里的每一条依据标记，必须引用真实存在、且在这位专家范围内的节点；否则这个观点降级为"无依据"，不能冒充有依据。
3. 回答分三类标注：原文（引用节点原文）、推断（据节点推出）、无依据（资料里没谈到）。读者附上的笔记另标"你的笔记"。
4. 共同讨论：勾选 N 位专家 = 依次回答 N 次；后面的专家能看到前面专家的回答并回应。
"""
import json, re
import db, graph, experts, model

SYSTEM = ('你是一位专家，只依据下面给你的"资料节点"回答问题，不得使用节点之外的任何事实。'
          '回答由若干条"观点"组成；每条观点必须标明依据类型：'
          '"原文"（节点里的话直接说了）、"推断"（你从节点推出，节点没直说）、"无依据"（这些节点里没谈到，直说资料里没有谈到）。'
          '每条观点还要列出它依据的节点编号 refs（"无依据"时 refs 为空）。'
          '如果另有读者附上的笔记，它是读者自己的话，不是你的依据：引用它时单独写成 kind 为"笔记"的观点。'
          '你是基于多位作者公开内容的综合，不是任何一位本人。辅助读者做判断，不替读者做决定。'
          '严格只输出 JSON。')

PROMPT = '''你的身份：{name}（{tagline}）。

你可以依据的资料节点（编号 [id]）：
{nodes}
{previous}{notes}
读者的问题：{question}

只输出：{{"points":[{{"text":"这一条观点","kind":"原文|推断|无依据|笔记","refs":[节点编号],"note":"笔记编号，仅 kind 为笔记时填"}}]}}
要求：每条观点一句或两句；资料里没有谈到的，写一条 kind 为"无依据"、text 为"资料里没有谈到这个"的观点；不要补充节点之外的内容。'''

MAX_NODES = 80


def _render(ns):
    return '\n'.join('[%d] (%s · %s) %s' % (n['id'], n['kind'], n['author'] or '未知', n['text']) for n in ns[:MAX_NODES])


def relevant_nodes(expert, question):
    """给这位专家的节点：只取他范围内的。节点多时，按和问题的字面相关度取前 MAX_NODES 个（粗筛，不调用模型）"""
    ns = experts.nodes_for(expert['topics'])
    if len(ns) <= MAX_NODES:
        return ns
    qs = set(re.findall(r'[一-鿿]{1,}', question))
    chars = set(''.join(qs))
    def score(n):
        return sum(1 for c in set(n['text']) if c in chars)
    return sorted(ns, key=lambda n: -score(n))[:MAX_NODES]


def clean_points(raw, allowed_ids, note_ids=()):
    """把模型的回答变成可展示的片段。**这是"每句都有依据"的最后一道关**：
    - 引用不存在、或不在这位专家范围内的节点 → 去掉那个引用；
    - 一条"原文/推断"去掉全部引用后没有任何依据 → 降级为"无依据"（不能冒充有依据）；
    - "原文"但引用的节点是推断出来的（basis 为据此推断）→ 降级为"推断"，标注必须诚实；
    - "笔记"必须引用读者真的附上的笔记。"""
    out = []
    pts = raw.get('points') if isinstance(raw, dict) else None
    for p in pts or []:
        if not isinstance(p, dict) or not (p.get('text') or '').strip():
            continue
        kind = p.get('kind') if p.get('kind') in ('原文', '推断', '无依据', '笔记') else '推断'
        text = p['text'].strip()
        if kind == '笔记':
            nid = p.get('note')
            if nid in note_ids:
                out.append({'text': text, 'kind': '笔记', 'refs': [], 'note': nid})
            else:
                out.append({'text': text, 'kind': '无依据', 'refs': []})
            continue
        refs = [r for r in (p.get('refs') or []) if isinstance(r, int) and r in allowed_ids]
        if kind in ('原文', '推断') and not refs:
            out.append({'text': text, 'kind': '无依据', 'refs': []})
            continue
        if kind == '无依据':
            out.append({'text': text, 'kind': '无依据', 'refs': []})
            continue
        if kind == '原文':
            basis = [allowed_ids[r] for r in refs]
            if any(b != '原文明说' for b in basis):
                kind = '推断'
        out.append({'text': text, 'kind': kind, 'refs': refs})
    if not out:
        out = [{'text': '资料里没有谈到这个', 'kind': '无依据', 'refs': []}]
    return out


# ---------------- 对话和消息 ----------------
def new_thread(expert_ids=None, model_id=''):
    return db.run('insert into threads(title,experts,model,created,updated) values(?,?,?,?,?)',
                  ('新对话', db.jdump(expert_ids or []), model_id, db.now(), db.now()))


def get_thread(tid):
    t = db.one('select * from threads where id=?', (tid,))
    if not t:
        return None
    t['experts'] = db.jload(t['experts'], [])
    t['messages'] = [dict(m, parts=db.jload(m['parts'], []), attachments=db.jload(m['attachments'], [])) for m in
                     db.rows('select * from messages where thread=? order by id', (tid,))]
    return t


def list_threads():
    return db.rows('select id,title,updated from threads where deleted=0 order by updated desc')


def rename_thread(tid, title):
    title = (title or '').strip()
    if not title:
        raise ValueError('名称不能为空')
    db.run('update threads set title=? where id=?', (title[:40], tid))


def delete_thread(tid):
    db.run('update threads set deleted=1 where id=?', (tid,))


def set_experts(tid, expert_ids):
    ok = [e['id'] for e in experts.list_experts() if e['id'] in expert_ids and e['status'] in ('ready', 'evolvable')]
    db.run('update threads set experts=? where id=?', (db.jdump(ok), tid))
    return ok


def ask(tid, question, attach_marks=(), cfg=None, stop=None):
    """向这条对话里勾选的每位专家各提问一次。返回新增的消息列表。
    stop(): 返回 True 时不再调用后面的专家（用户点了停止）；已完成的保留。"""
    question = (question or '').strip()
    if not question:
        raise ValueError('请先输入问题')
    t = get_thread(tid)
    if not t:
        raise ValueError('找不到这条对话')
    exps = [e for e in (experts.get(i) for i in t['experts']) if e and e['status'] in ('ready', 'evolvable')]
    if not exps:
        raise ValueError('请先在专家席里选一位已生成的专家')
    marks = {m['id']: m for m in (db.one('select * from marks where id=?', (i,)) for i in attach_marks) if m}
    if t['title'] == '新对话':
        db.run('update threads set title=? where id=?', (question[:16] + ('…' if len(question) > 16 else ''), tid))
    me = db.run('insert into messages(thread,role,text,attachments,t) values(?,?,?,?,?)',
                (tid, 'me', question, db.jdump(list(marks)), db.now()))
    made, earlier = [], []
    note_block = ''
    if marks:
        note_block = '\n读者附上的笔记（是读者自己的话，不是你的依据）：\n' + '\n'.join(
            '[笔记%d] %s' % (i, (m['note'] or m['quote'])) for i, m in marks.items()) + '\n'
    for e in exps:
        if stop and stop():
            break
        ns = relevant_nodes(e, question)
        allowed = {n['id']: n['basis'] for n in ns}
        prev = ''
        if earlier:
            prev = '\n前面的专家已经这样回答（你可以回应、补充或不同意，但仍只依据你的节点）：\n' + '\n'.join(
                '- %s：%s' % (n, ' '.join(p['text'] for p in parts)) for n, parts in earlier) + '\n'
        prompt = PROMPT.format(name=e['name'], tagline=e['tagline'] or '', nodes=_render(ns) or '（没有节点）', previous=prev, notes=note_block, question=question)
        mid = db.run('insert into messages(thread,role,expert,status,t) values(?,?,?,?,?)', (tid, 'ex', e['id'], 'pending', db.now()))
        try:
            r = model.call('圆桌' if len(exps) > 1 else '对话', SYSTEM, prompt, json_mode=True, cfg=cfg, obj=e['name'])
            raw = model.parse_json(r['text'])
            parts = clean_points(raw, allowed, set(marks))
            db.run('update messages set parts=?, status=? where id=?', (db.jdump(parts), 'done', mid))
            earlier.append((e['name'], parts))
        except Exception as ex_:
            db.run('update messages set status=?, err=? where id=?', ('error', _short(ex_), mid))
        made.append(mid)
    db.run('update threads set updated=? where id=?', (db.now(), tid))
    return made


def retry(mid, cfg=None):
    m = db.one('select * from messages where id=?', (mid,))
    if not m or m['status'] != 'error':
        raise ValueError('这条回答不需要重试')
    q = db.one("select text, attachments from messages where thread=? and role='me' and id<? order by id desc limit 1", (m['thread'], mid))
    e = experts.get(m['expert'])
    ns = relevant_nodes(e, q['text'])
    allowed = {n['id']: n['basis'] for n in ns}
    marks = {i: db.one('select * from marks where id=?', (i,)) for i in db.jload(q['attachments'], [])}
    marks = {i: x for i, x in marks.items() if x}
    note_block = ''
    if marks:
        note_block = '\n读者附上的笔记（是读者自己的话，不是你的依据）：\n' + '\n'.join('[笔记%d] %s' % (i, (x['note'] or x['quote'])) for i, x in marks.items()) + '\n'
    prompt = PROMPT.format(name=e['name'], tagline=e['tagline'] or '', nodes=_render(ns) or '（没有节点）', previous='', notes=note_block, question=q['text'])
    try:
        r = model.call('对话', SYSTEM, prompt, json_mode=True, cfg=cfg, obj=e['name'])
        parts = clean_points(model.parse_json(r['text']), allowed, set(marks))
        db.run('update messages set parts=?, status=?, err=? where id=?', (db.jdump(parts), 'done', '', mid))
    except Exception as ex_:
        db.run('update messages set status=?, err=? where id=?', ('error', _short(ex_), mid))


def _short(e):
    return str(e)[:200]


def node_source(nid):
    """点"原文"标记：返回片段原文、作者、来源、位置，供右侧面板显示"""
    n = db.one('select n.*, s.title as src_title, s.deleted as src_deleted from nodes n join sources s on s.id=n.source where n.id=?', (nid,))
    if not n:
        return None
    return {'node': n['id'], 'kind': n['kind'], 'text': n['text'], 'author': n['author'], 'basis': n['basis'],
            'source_id': n['source'], 'source_title': n['src_title'], 'source_deleted': bool(n['src_deleted']),
            'ch': n['ch'], 'p': n['p'], 'quote': None if n['src_deleted'] else graph.seg_text(n['source'], n['ch'], n['p'])}
