"""专家：建议、生成、能力维度、进化、软删除。

专家是抽象角色（岗位 / 领域 / 思维），不指向具体的人。专家的"范围"是图谱里的若干主题；作者只是节点上的标签。
状态：suggested（可生成）→ generating → ready（已生成）→ evolvable（可进化）→ evolving → ready；deleted（软删除，可恢复）。
"""
import re, json
import db, graph, model

LEVEL_EDGES = [(0, 1), (2, 3), (4, 6), (7, 10), (11, 20)]   # 出处数 → 档位：0–1→0，2–3→1，4–6→2，7–10→3，11–20→4，21 及以上→5
MIN_NODES_TO_SUGGEST = 6    # 一个主题至少要有多少节点，才会被建议成专家（初值，需要用真书调）
MIN_TOPIC_SOURCES = 3       # 能力维度里一个主题至少要有多少处出处才展示为有档位


# ---------------- 能力维度 ----------------
def level_of(count):
    """独立原文出处数 → 0 到 5 档。0 档表示依据不足"""
    if count <= 1:
        return 0
    for lv, (lo, hi) in enumerate(LEVEL_EDGES[1:], start=1):
        if lo <= count <= hi:
            return lv
    return 5


def dimension_stats(node_rows):
    """按主题统计：独立原文出处数、作者数。
    "独立出处"：同一份资料的同一章同一段只算 1 处；不同的段、章、资料各算 1 处；
    同一个节点被多个关系引用不重复计数（这里按节点出处去重，天然不受关系影响）。"""
    by = {}
    for n in node_rows:
        t = n['topic'] or '（未分类）'
        d = by.setdefault(t, {'quotes': set(), 'authors': set()})
        d['quotes'].add((n['source'], n['ch'], n['p']))
        if n['author']:
            d['authors'].add(n['author'])
    return by


def compute_dims(node_rows, top=3):
    """取支撑出处最多的前 3 个主题；主题不足 3 个就只给实际有的，不凑数"""
    by = dimension_stats(node_rows)
    ranked = sorted(by.items(), key=lambda kv: (-len(kv[1]['quotes']), kv[0]))
    out = []
    for name, d in ranked[:top]:
        c = len(d['quotes'])
        out.append({'name': name, 'quote_count': c, 'author_count': len(d['authors']), 'level': level_of(c)})
    return out


def nodes_for(topics):
    ns = graph.live_nodes()
    return [n for n in ns if n['topic'] in set(topics)]


# ---------------- 建议 ----------------
KIND_BY_TOPIC_HINT = []   # 保留：以后可按主题名猜类型；首批由模型在生成建议时给出类型


def suggest(cfg=None):
    """根据图谱主题给出可生成的专家。依据不足（节点太少）的不建议。
    先用本机规则按主题聚合出候选，再请模型给每个候选起名和判断类型；模型不可用时用主题名兜底，不让整个功能卡住。"""
    ns = graph.live_nodes()
    topics = {}
    for n in ns:
        if n['topic']:
            topics.setdefault(n['topic'], []).append(n)
    existing = {tuple(sorted(json.loads(e['topics']))) for e in db.rows('select topics from experts')}
    made = []
    for t, items in sorted(topics.items(), key=lambda kv: -len(kv[1])):
        if len(items) < MIN_NODES_TO_SUGGEST:
            continue
        if (t,) in existing:
            continue
        made.append(_add(t + '专家' if len(t) <= 4 else t, '领域', [t], items))
    return made


def _add(name, kind, topics, items):
    authors = {n['author'] for n in items if n['author']}
    return db.run('insert into experts(name,kind,tagline,status,topics,author_count,node_count,dims,created,updated) values(?,?,?,?,?,?,?,?,?,?)',
                  (name, kind, '', 'suggested', db.jdump(topics), len(authors), len(items), db.jdump(compute_dims(items)), db.now(), db.now()))


def list_experts():
    out = db.rows('select * from experts order by id')
    for e in out:
        e['topics'] = db.jload(e['topics'], [])
        e['dims'] = db.jload(e['dims'], [])
        e['profile'] = db.jload(e['profile'], {})
        e['limited'] = e['author_count'] <= 1
        e['avatar_char'] = (e['name'] or '?')[0]        # 默认头像：名称首字；改名后自动跟着变
    return out


def get(eid):
    for e in list_experts():
        if e['id'] == eid:
            return e
    return None


# ---------------- 生成与进化 ----------------
PROFILE_SYSTEM = '你是知识整理助手。只依据给定的节点整理专家画像，不要补充节点里没有的内容。严格只输出 JSON。'
PROFILE_PROMPT = '''下面是图谱里与"{name}"相关的节点，每个节点前面有编号。请整理这位专家的画像。

要求：
1. framework：思想框架，列出他关心什么问题、持什么立场、看重什么。每条：text，basis（"原文明说"或"据此推断"），refs（它依据的节点编号列表，必须来自下面的节点）
2. thinking：思维方式，列出先看什么、用什么衡量、什么时候否定。每条同上
3. boundary：知识边界，一句话，写这些节点谈过什么、没谈到什么
4. 多位作者看法一致的写成共识；不一致的并列写成不同看法，不要合并成一个。没有依据的不要写，宁可少。
5. tagline：一句话定位（不超过 16 个字）

只输出：{{"framework":[...],"thinking":[...],"boundary":"...","tagline":"..."}}

节点：
{nodes}'''


def _render_nodes(ns, limit=120):
    return '\n'.join('[%d] (%s · %s) %s' % (n['id'], n['kind'], n['author'] or '未知', n['text']) for n in ns[:limit])


def _clean_profile(raw, valid_ids):
    """画像里每条必须引用真实存在的节点；引用不到的丢弃，不让模型编出"有依据"的样子"""
    def part(items):
        out = []
        for it in items or []:
            if not isinstance(it, dict) or not (it.get('text') or '').strip():
                continue
            refs = [r for r in (it.get('refs') or []) if isinstance(r, int) and r in valid_ids]
            if not refs:
                continue
            out.append({'text': it['text'].strip(), 'basis': it.get('basis') if it.get('basis') in graph.BASIS else '据此推断', 'refs': refs})
        return out
    return {'framework': part(raw.get('framework')), 'thinking': part(raw.get('thinking')),
            'boundary': str(raw.get('boundary') or '')[:300]}


def generate(eid, cfg=None, evolve=False):
    e = get(eid)
    if not e:
        raise ValueError('找不到这位专家')
    if e['status'] not in ('suggested', 'evolvable', 'generating', 'evolving'):
        raise ValueError('这位专家现在不能%s' % ('进化' if evolve else '生成'))
    db.run('update experts set status=?, progress=0, updated=? where id=?', ('evolving' if evolve else 'generating', db.now(), eid))
    ns = nodes_for(e['topics'])
    if not ns:
        db.run('update experts set status=?, updated=? where id=?', ('suggested', db.now(), eid))
        raise ValueError('这位专家相关的资料已被删除或没有依据，无法生成。')
    try:
        r = model.call('进化' if evolve else '生成专家', PROFILE_SYSTEM, PROFILE_PROMPT.format(name=e['name'], nodes=_render_nodes(ns)),
                       json_mode=True, cfg=cfg, obj=e['name'])
        raw = model.parse_json(r['text'])
    except Exception:
        db.run('update experts set status=?, updated=? where id=?', (e['status'] if e['status'] in ('suggested', 'evolvable') else 'suggested', db.now(), eid))
        raise
    prof = _clean_profile(raw, {n['id'] for n in ns})
    authors = {n['author'] for n in ns if n['author']}
    tagline = str(raw.get('tagline') or '')[:20]
    db.run('update experts set status=?, profile=?, tagline=?, dims=?, author_count=?, node_count=?, progress=100, updated=? where id=?',
           ('ready', db.jdump(prof), tagline or e['tagline'], db.jdump(compute_dims(ns)), len(authors), len(ns), db.now(), eid))
    db.run('insert into expert_log(expert,t,text) values(?,?,?)', (eid, db.now(),
           ('进化：依据 %d 位作者、%d 个节点' if evolve else '生成：依据 %d 位作者、%d 个节点') % (len(authors), len(ns))))
    return get(eid)


def mark_evolvable(source_ids=None):
    """资料有变化（新增、删除、恢复）后，调用：把相关的已生成专家标为"可进化"。
    相关 = 专家的主题里，有节点来自这些资料（或曾经来自）。"""
    changed = 0
    for e in list_experts():
        if e['status'] not in ('ready',):
            continue
        ns = nodes_for(e['topics'])
        if len(ns) != e['node_count']:
            db.run('update experts set status=?, updated=? where id=?', ('evolvable', db.now(), e['id'])); changed += 1
    return changed


def evolve_preview(eid):
    """进化说明：新增（或减少）多少个依据节点"""
    e = get(eid)
    ns = nodes_for(e['topics'])
    return {'before': e['node_count'], 'after': len(ns), 'delta': len(ns) - e['node_count']}


# ---------------- 改名、软删除、恢复 ----------------
def rename(eid, name):
    name = (name or '').strip()
    if not name:
        raise ValueError('名称不能为空')
    if len(name) > 30:
        raise ValueError('名称太长')
    db.run('update experts set name=?, updated=? where id=?', (name, db.now(), eid))


def soft_delete(eid):
    e = get(eid)
    if e and e['status'] != 'deleted':
        db.run('update experts set prev_status=?, status=?, updated=? where id=?', (e['status'], 'deleted', db.now(), eid))


def restore(eid):
    e = get(eid)
    if e and e['status'] == 'deleted':
        db.run('update experts set status=?, prev_status=\'\', updated=? where id=?', (e['prev_status'] or 'suggested', db.now(), eid))


# ---------------- 导出为 skill 文件夹（数据库为准，这是一份导出） ----------------
def export_skill(eid):
    e = get(eid)
    if not e or e['status'] == 'suggested':
        raise ValueError('这位专家还没有生成')
    lines = ['---', 'name: %s' % e['name'], 'description: %s' % (e['tagline'] or e['name']), '---', '',
             '# %s' % e['name'], '', '基于多位作者公开内容的综合，非任何一位本人。', '']
    p = e['profile']
    for title, key in (('思想框架', 'framework'), ('思维方式', 'thinking')):
        lines += ['## ' + title, '']
        lines += ['- %s（%s）' % (i['text'], i['basis']) for i in p.get(key, [])] or ['- 依据不足']
        lines.append('')
    lines += ['## 知识边界', '', p.get('boundary') or '依据不足', '']
    return '\n'.join(lines)
