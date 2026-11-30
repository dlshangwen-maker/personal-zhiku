"""蒸馏流水线：一份资料 → 知识图谱。

步骤（产品定义 v0.2 第十一节）：
  1 粗筛      在本机去掉明显无关的内容（目录、版权页、广告），不调用模型
  2 分段提炼  切块交给模型，提出节点和关系，只记原料不下结论
  3 合并      同义节点合并（保守：拿不准不合并，只连"同指"并标推断）
  4 校验原话  程序对照原文，对不上的原话丢弃或降级，不花 token
  5 自查依据  每个节点必须有真实的出处；没有出处的不收

每一步结束都把进度写进数据库；中断后（断网、额度用完、关机）再运行会从没做完的块接着做，已完成的块不重做。
节点只在"这一块的结果全部校验完"之后才写入，所以不会留下半个块的残留。
"""
import re, json
import db, model, graph, importer

CHUNK_CHARS = 3500        # 每块大约多少字送给模型（块的大小需要用真书调，这是初值）
MIN_CHUNK = 200

SYSTEM = ('你是知识整理助手。从给定的原文里提取知识节点和它们之间的关系。只依据原文，不要补充原文没有的内容。'
          '严格只输出 JSON，不要任何解释。')

PROMPT = '''下面是《{title}》的一段原文，每一段前面有编号（形如 3.12，表示第 3 章第 12 段）。

请提取：
- nodes：知识节点列表。每个节点：
  - kind：观点 / 概念 / 方法 / 案例 / 原话 之一
  - text：一句话概括；kind 为"原话"时，必须是原文里**逐字**出现的句子，不得改写
  - seg：它出自哪一段，写那一段的编号，例如 "3.12"
  - basis："原文明说"（原文直接说的）或"据此推断"（你从原文推出的，原文没有直说）
  - topic：它所属的主题，2 到 6 个字，例如"决策""取舍"
- edges：节点之间的关系列表。每条：a、b 是 nodes 里的下标（从 0 开始），rel 是 支持 / 反对 / 依赖 / 说明 / 演变 / 同指 之一，
  basis 同上；rel 为"演变"时可以加 why（原因）和 why_basis（"他自己说的"/"据材料推断"/"按他的思维推断"；都没有就不写 why）

要求：
1. 没有依据的不要写。宁可少，不要编。
2. 同一个意思不要重复写成多个节点。
3. 作者（{author}）只是标签，不要把"某某认为"写进 text。

只输出这样的 JSON：{{"nodes": [...], "edges": [...]}}

原文：
{text}'''


# ---------------- 步骤 1：粗筛 ----------------
NOISE = re.compile(r'^(目录|版权|ISBN|图书在版编目|出版社|出版发行|印刷|定价|责任编辑|版权所有|All rights reserved)', re.I)


def prefilter(segs):
    """去掉明显无关的段。保守：宁可留着，不要误删正文"""
    out = []
    for s in segs:
        t = s['text'].strip()
        if len(t) < 6:
            continue
        if NOISE.match(t) and len(t) < 80:
            continue
        if re.fullmatch(r'[\d\s\-–.…·]+', t):
            continue
        out.append(s)
    return out


def make_chunks(segs):
    """按段累积，凑到约 CHUNK_CHARS 字为一块；不在段中间切。返回 [[seg, ...], ...]"""
    chunks, cur, n = [], [], 0
    for s in segs:
        cur.append(s); n += len(s['text'])
        if n >= CHUNK_CHARS:
            chunks.append(cur); cur, n = [], 0
    if cur:
        if chunks and n < MIN_CHUNK:
            chunks[-1] += cur
        else:
            chunks.append(cur)
    return chunks


def render_chunk(chunk):
    return '\n\n'.join('%d.%d　%s' % (s['ch'], s['p'], s['text']) for s in chunk)


# ---------------- 步骤 2、4、5：提炼与校验 ----------------
def _norm(s):
    return re.sub(r'\s+', '', s or '')


def validate_chunk_result(raw, chunk, source_id):
    """把模型的输出变成可入库的节点和关系。返回 (items, edges, 报告)。
    这是产品的质量底线：不合法的一律丢弃，并记下丢了多少、为什么。"""
    report = {'dropped_no_seg': 0, 'dropped_bad_kind': 0, 'dropped_quote_mismatch': 0, 'downgraded': 0, 'kept': 0}
    valid_segs = {'%d.%d' % (s['ch'], s['p']): s for s in chunk}
    items, index_map = [], {}
    for i, n in enumerate(raw.get('nodes') or []):
        if not isinstance(n, dict) or n.get('kind') not in graph.KINDS or not (n.get('text') or '').strip():
            report['dropped_bad_kind'] += 1
            continue
        seg = valid_segs.get(str(n.get('seg', '')).strip())
        if not seg:
            report['dropped_no_seg'] += 1      # 没有真实出处的不收
            continue
        basis = n.get('basis') if n.get('basis') in graph.BASIS else '原文明说'
        text = n['text'].strip()
        if n['kind'] == '原话':
            # 原话必须逐字出现在它声称的那一段里；对不上就降级为"观点"并标推断，不丢内容但不冒充原话
            if _norm(text) not in _norm(seg['text']):
                n2 = dict(n, kind='观点', basis='据此推断')
                report['downgraded'] += 1
                n = n2
                basis = '据此推断'
        items.append({'kind': n['kind'], 'text': text, 'author': '', 'ch': seg['ch'], 'p': seg['p'],
                      'basis': basis, 'topic': (n.get('topic') or '').strip()[:12]})
        index_map[i] = len(items) - 1
        report['kept'] += 1
    edges = []
    for e in raw.get('edges') or []:
        if not isinstance(e, dict):
            continue
        a, b = index_map.get(e.get('a')), index_map.get(e.get('b'))
        if a is None or b is None or e.get('rel') not in graph.RELS:
            continue
        why = (e.get('why') or '').strip()
        wb = e.get('why_basis') if e.get('why_basis') in ('他自己说的', '据材料推断', '按他的思维推断') else ''
        if why and not wb:
            why = ''          # 说了原因却没说依据类型的，原因不收（不编造）
        edges.append({'a': a, 'b': b, 'rel': e['rel'], 'basis': e.get('basis') if e.get('basis') in graph.BASIS else '原文明说',
                      'why': why, 'why_basis': wb})
    return items, edges, report


# ---------------- 步骤 3：合并 ----------------
def _key(text):
    return re.sub(r'[\s，。、；：！？“”‘’"\'（）()\-—]', '', text)


def merge_pass(source_id):
    """保守合并：只合并"文字完全一样（忽略标点空白）"的同类节点；其余相近的不合并。
    语义同义的合并（'护城河'和'竞争壁垒'）需要模型判断，这里只连"同指"并标为推断，由读者决定拆合。"""
    nodes = graph.live_nodes(source_id)
    seen, merged = {}, 0
    for n in nodes:
        k = (n['kind'], _key(n['text']))
        if k in seen:
            graph.merge_nodes(seen[k], n['id']); merged += 1
        else:
            seen[k] = n['id']
    return merged


# ---------------- 主流程 ----------------
def process_source(sid, on_progress=None, cfg=None, should_stop=None):
    """处理一份资料，可以反复调用：已经做完的块会跳过。返回报告字典。
    on_progress(step, percent)：进度回调，给后台任务入口用。
    should_stop()：返回 True 时在下一个块之前停下（用户停止或应用退出）。"""
    src = graph.get_source(sid)
    if not src:
        raise ValueError('找不到这份资料')
    on_progress = on_progress or (lambda step, pct: None)
    segs = prefilter(graph.segments(sid))
    chunks = make_chunks(segs)
    total = max(1, len(chunks))
    done = _done_chunks(sid)
    report = {'chunks': len(chunks), 'skipped': 0, 'kept': 0, 'downgraded': 0, 'dropped': 0, 'failed_chunks': [], 'merged': 0}
    graph.set_source(sid, status='processing', step='提炼', progress=0, err='')
    on_progress('提炼', 0)
    for i, chunk in enumerate(chunks):
        if should_stop and should_stop():
            graph.set_source(sid, status='queued', step='已停止')
            report['stopped'] = True
            return report
        key = '%d.%d-%d.%d' % (chunk[0]['ch'], chunk[0]['p'], chunk[-1]['ch'], chunk[-1]['p'])
        if key in done:
            report['skipped'] += 1
        else:
            try:
                r = model.call('蒸馏', SYSTEM, PROMPT.format(title=src['title'], author=src['author'] or '未知', text=render_chunk(chunk)),
                               json_mode=True, cfg=cfg, obj='《%s》' % src['title'])
                raw = model.parse_json(r['text'])
                items, edges, rep = validate_chunk_result(raw, chunk, sid)
                for it in items:
                    it['author'] = src['author'] or ''
                _save_chunk(sid, key, items, edges)
                report['kept'] += rep['kept']; report['downgraded'] += rep['downgraded']
                report['dropped'] += rep['dropped_no_seg'] + rep['dropped_bad_kind']
            except model.TruncatedOutput as e:
                report['failed_chunks'].append((key, '模型的回答被截断：' + str(e)))
            except (model.ModelError, ValueError) as e:
                err = str(e)
                if isinstance(e, model.ModelError) and not isinstance(e, model.BadOutput):
                    graph.set_source(sid, status='failed', step='提炼', err=err, err_permanent=0)
                    report['aborted'] = err
                    return report                      # 接口层面的错（密钥、额度、网络）：整份停下，已完成的块保留，修好后重试
                report['failed_chunks'].append((key, err))
        pct = int(70 * (i + 1) / total)
        graph.set_source(sid, progress=pct)
        on_progress('提炼', pct)
    on_progress('合并图谱', 80)
    graph.set_source(sid, step='合并图谱', progress=80)
    report['merged'] = merge_pass(sid)
    on_progress('校验', 95)
    graph.set_source(sid, step='校验原话', progress=95)
    report['summary'] = summarize(sid)
    if report['failed_chunks'] and not report['kept']:
        graph.set_source(sid, status='failed', step='提炼', err='所有内容块都没有成功提炼。可以稍后重试。')
    else:
        graph.set_source(sid, status='done', step='', progress=100, err='')
    on_progress('完成', 100)
    return report


# 已完成的块：存在 nodes 表之外，用一张极小的表记（块的范围），避免重复调用模型
def _ensure():
    db.run('create table if not exists chunks_done(source integer, key text, primary key(source, key))')


def _done_chunks(sid):
    _ensure()
    return {r['key'] for r in db.rows('select key from chunks_done where source=?', (sid,))}


def _save_chunk(sid, key, items, edges):
    """一块的结果在同一个事务里写入：节点、关系、"这块做完了"的标记，要么全成功要么全不写"""
    _ensure()

    def work(c):
        ids = []
        for it in items:
            if not c.execute('select 1 from segments where source=? and ch=? and p=?', (sid, it['ch'], it['p'])).fetchone():
                ids.append(None); continue
            cur = c.execute('insert into nodes(kind,text,author,source,ch,p,basis,topic,created) values(?,?,?,?,?,?,?,?,?)',
                            (it['kind'], it['text'], it['author'], sid, it['ch'], it['p'], it['basis'], it['topic'], db.now()))
            ids.append(cur.lastrowid)
        for e in edges:
            a, b = ids[e['a']], ids[e['b']]
            if a and b and a != b:
                c.execute('insert into edges(a,b,rel,basis,why,why_basis) values(?,?,?,?,?,?)', (a, b, e['rel'], e['basis'], e['why'], e['why_basis']))
        c.execute('insert or replace into chunks_done(source,key) values(?,?)', (sid, key))
    db.tx(work)


def summarize(sid):
    """"这份资料能产出什么、不能产出什么"的说明用的数据"""
    ns = graph.live_nodes(sid)
    counts = {k: 0 for k in graph.KINDS}
    for n in ns:
        counts[n['kind']] += 1
    topics = {}
    for n in ns:
        if n['topic']:
            topics[n['topic']] = topics.get(n['topic'], 0) + 1
    return {'nodes': len(ns), 'by_kind': counts, 'topics': topics}
