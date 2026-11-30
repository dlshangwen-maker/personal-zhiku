"""图谱存储：来源、片段、节点、关系的读写。蒸馏流水线和接口都通过这里读写数据库，不直接写 SQL。"""
import db, importer

KINDS = ('观点', '概念', '方法', '案例', '原话')
RELS = ('支持', '反对', '依赖', '说明', '演变', '同指')
BASIS = ('原文明说', '据此推断')


# ---------------- 来源 ----------------
def add_source(book, fp, kind='书', fmt='', url='', status='queued'):
    """把解析好的书写入数据库。同一个文件指纹已存在时返回已有的（不重复写）。返回 (id, 是否新建, 是否在已删除里)"""
    old = db.one('select id, deleted from sources where fingerprint=?', (fp,)) if fp else None
    if old:
        return old['id'], False, bool(old['deleted'])

    def work(c):
        cur = c.execute('insert into sources(title,author,kind,fmt,fingerprint,url,status,imported) values(?,?,?,?,?,?,?,?)',
                        (book['title'], book.get('author', ''), kind, fmt, fp, url, status, db.now()))
        sid = cur.lastrowid
        c.executemany('insert into segments(source,ch,p,ch_title,text) values(?,?,?,?,?)',
                      [(sid, ch['n'], i + 1, ch['title'], p) for ch in book['chapters'] for i, p in enumerate(ch['paras'])])
        return sid
    return db.tx(work), True, False


def get_source(sid):
    return db.one('select * from sources where id=?', (sid,))


def list_sources(deleted=False):
    out = db.rows('select * from sources where deleted=? order by imported desc', (1 if deleted else 0,))
    for s in out:
        s['nodes'] = db.one('select count(*) n from nodes where source=? and merged_into=0', (s['id'],))['n']
    return out


def set_source(sid, **kw):
    cols = ', '.join(k + '=?' for k in kw)
    db.run('update sources set %s where id=?' % cols, tuple(kw.values()) + (sid,))


def segments(sid, ch=None):
    if ch is None:
        return db.rows('select ch,p,ch_title,text from segments where source=? order by ch,p', (sid,))
    return db.rows('select ch,p,ch_title,text from segments where source=? and ch=? order by p', (sid, ch))


def chapters(sid):
    return db.rows('select ch, ch_title as title, count(*) as paras from segments where source=? group by ch order by ch', (sid,))


def seg_text(sid, ch, p):
    r = db.one('select text from segments where source=? and ch=? and p=?', (sid, ch, p))
    return r['text'] if r else None


def delete_source(sid, hard=False):
    """软删除：只打标记，数据保留可恢复。彻底删除：原文、片段、节点、关系、读者的划线和想法全部清除"""
    if not hard:
        db.run('update sources set deleted=1, deleted_t=? where id=?', (db.now(), sid))
        return

    def work(c):
        ids = [r[0] for r in c.execute('select id from nodes where source=?', (sid,))]
        if ids:
            q = ','.join('?' * len(ids))
            c.execute('delete from edges where a in (%s) or b in (%s)' % (q, q), ids + ids)
        c.execute('delete from nodes where source=?', (sid,))
        c.execute('delete from marks where source=?', (sid,))
        c.execute('delete from segments where source=?', (sid,))
        c.execute('delete from sources where id=?', (sid,))
    db.tx(work)


def restore_source(sid):
    db.run('update sources set deleted=0, deleted_t=0 where id=?', (sid,))


# ---------------- 节点和关系 ----------------
def add_nodes(sid, items):
    """items: [{kind, text, author, ch, p, basis, topic}]，返回写入的 id 列表。
    出处必须真实存在（来源里确有这一段），否则这个节点丢弃——没有出处的不收。"""
    ok_ids = []

    def work(c):
        for it in items:
            if it.get('kind') not in KINDS or not (it.get('text') or '').strip():
                continue
            if not c.execute('select 1 from segments where source=? and ch=? and p=?', (sid, it['ch'], it['p'])).fetchone():
                continue
            basis = it.get('basis') if it.get('basis') in BASIS else '原文明说'
            cur = c.execute('insert into nodes(kind,text,author,source,ch,p,basis,topic,created) values(?,?,?,?,?,?,?,?,?)',
                            (it['kind'], it['text'].strip(), it.get('author', ''), sid, it['ch'], it['p'], basis, it.get('topic', ''), db.now()))
            ok_ids.append(cur.lastrowid)
    db.tx(work)
    return ok_ids


def add_edge(a, b, rel, basis='原文明说', why='', why_basis=''):
    if rel not in RELS or a == b:
        return None
    if db.one('select 1 x from edges where a=? and b=? and rel=?', (a, b, rel)):
        return None
    return db.run('insert into edges(a,b,rel,basis,why,why_basis) values(?,?,?,?,?,?)', (a, b, rel, basis if basis in BASIS else '原文明说', why, why_basis))


def live_nodes(source=None):
    """未被合并掉、且所属资料没有被删除的节点"""
    sql = ('select n.* from nodes n join sources s on s.id=n.source where n.merged_into=0 and s.deleted=0')
    args = ()
    if source:
        sql += ' and n.source=?'; args = (source,)
    return db.rows(sql + ' order by n.id', args)


def merge_nodes(keep, drop):
    """把 drop 合并进 keep：drop 保留在库里（merged_into 指向 keep），因此可以拆开；关系改挂到 keep"""
    def work(c):
        c.execute('update nodes set merged_into=? where id=?', (keep, drop))
        c.execute('update edges set a=? where a=?', (keep, drop))
        c.execute('update edges set b=? where b=?', (keep, drop))
        c.execute('delete from edges where a=b')
    db.tx(work)


def split_node(keep):
    """拆开：被合并进 keep 的节点全部恢复成独立节点"""
    db.run('update nodes set merged_into=0 where merged_into=?', (keep,))


def merged_of(nid):
    return db.rows('select id,text,source,ch,p,author from nodes where merged_into=?', (nid,))


def edges_of(nid, show_inferred=False):
    rows = db.rows('select e.*, (case when e.a=? then e.b else e.a end) as other from edges e where e.a=? or e.b=?', (nid, nid, nid))
    if not show_inferred:
        rows = [r for r in rows if r['basis'] == '原文明说']
    return rows


def hidden_inferred_count(nid):
    return len([r for r in edges_of(nid, True) if r['basis'] != '原文明说'])
