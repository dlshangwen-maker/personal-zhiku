"""本机网页服务：只用 Python 标准库，不依赖任何框架。

安全约束（都有测试）：
1. 只监听 127.0.0.1，不对局域网开放。
2. 请求的 Host 必须是本机地址（防"域名指向本机"的跨站攻击）。
3. 写入类请求（POST/DELETE）必须是 JSON（上传文件除外，上传走专门接口），且 Origin 若有则必须是本机。
4. 接口永远不返回密钥，只返回"已设置"、末 4 位和存放位置。
5. 上传有大小上限；文件名只用来取扩展名，不拿来拼路径。

接口约定：成功返回 JSON；失败返回 {"error": "给读者看的中文消息"} 和对应的 HTTP 状态码。
所有"给读者看的消息"都是书面中性的中文，不暴露服务器、路径、堆栈这类信息。

用法：python3 server/app.py [--no-browser]
"""
import os, sys, json, re, time, tempfile, webbrowser, threading, io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config, db, model, secrets_store, importer, graph, experts, chat, ops, jobs, providers

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web')
LOCAL_NAMES = ('127.0.0.1', 'localhost')
MAX_BODY = 2 * 1024 * 1024
MAX_UPLOAD = 200 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.msg, self.code = msg, code


# ---------------- 视图：把数据库里的东西整理成前端要的样子 ----------------
def source_view(s):
    return {'id': s['id'], 'title': s['title'], 'author': s['author'], 'kind': s['kind'], 'fmt': s['fmt'], 'status': s['status'],
            'step': s['step'], 'progress': s['progress'], 'err': s['err'], 'permanent': bool(s['err_permanent']),
            'imported': time.strftime('%m-%d', time.localtime(s['imported'])), 'nodes': s.get('nodes', 0), 'deleted': bool(s['deleted'])}


def expert_view(e):
    return {'id': e['id'], 'name': e['name'], 'kind': e['kind'], 'tagline': e['tagline'], 'status': e['status'], 'topics': e['topics'],
            'dims': e['dims'], 'author_count': e['author_count'], 'node_count': e['node_count'], 'limited': e['limited'],
            'avatar_char': e['avatar_char'], 'progress': e['progress']}


def provider_models():
    return providers.all_models()


# ---------------- 接口实现 ----------------
def api_health(**_):
    return {'ok': True, 'version': config.VERSION}


def api_state(**_):
    """前端启动时一次取全：有没有模型、资料、专家、任务数"""
    return {'version': config.VERSION, 'has_model': bool(providers.all_models()), 'data_dir': config.data_dir(),
            'sources': [source_view(s) for s in graph.list_sources()], 'deleted_sources': [source_view(s) for s in graph.list_sources(True)],
            'experts': [expert_view(e) for e in experts.list_experts()], 'tasks': ops.task_list(), 'models': provider_models()}


def api_providers(**_):
    return {'providers': providers.list_public(), 'models': provider_models()}


def api_provider_save(body, pid=None, **_):
    try:
        return providers.save(body, pid)
    except ValueError as e:
        raise ApiError(str(e))


def api_provider_delete(pid, **_):
    providers.remove(pid)
    return {'ok': True}


def api_provider_test(body, pid, **_):
    mid = body.get('model') or ''
    cfg = providers.cfg_for('%s:%s' % (pid, mid)) if mid else None
    if not cfg:
        raise ApiError('请先选择要测试的模型')
    try:
        model.call('测试连接', '你是一个测试程序，只输出 JSON。', '请只输出 {"ok": true}', json_mode=True, cfg=cfg, obj=mid)
        return {'ok': True, 'message': '连接成功'}
    except model.ModelError as e:
        return {'ok': False, 'message': str(e)}


def api_import_file(handler, query, **_):
    """上传文件：请求体是文件内容，文件名在 X-Filename（只取扩展名）。返回新资料或"已有"的提示"""
    n = int(handler.headers.get('Content-Length') or 0)
    if n <= 0:
        raise ApiError('没有收到文件')
    if n > MAX_UPLOAD:
        raise ApiError('这个文件太大，已拒绝导入。', 413)
    name = unquote(handler.headers.get('X-Filename') or '')
    ext = os.path.splitext(name)[1].lower()
    if ext not in importer.SUPPORTED:
        raise ApiError('暂不支持 %s 格式。首批支持：%s。' % (ext or '无扩展名', '、'.join(importer.SUPPORTED)))
    fd, tmp = tempfile.mkstemp(suffix=ext)          # 临时文件名完全由系统生成，不用上传的文件名
    try:
        with os.fdopen(fd, 'wb') as f:
            left = n
            while left > 0:
                chunk = handler.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk); left -= len(chunk)
        fp = importer.fingerprint(tmp)
        old = db.one('select id, deleted from sources where fingerprint=?', (fp,))
        if old:
            return {'duplicate': True, 'deleted': bool(old['deleted']), 'id': old['id'],
                    'message': '这份资料在“已删除”里，可以在那里恢复。' if old['deleted'] else '这份资料已在资料库中。'}
        try:
            book = importer.load(tmp)
        except importer.ImportError_ as e:
            # 失败的也记一条，让读者在列表里看到原因（扫描版等重试没用的标为永久）
            title = os.path.splitext(os.path.basename(name))[0] or '未命名'
            sid = db.run("insert into sources(title,kind,fmt,fingerprint,status,err,err_permanent,imported) values(?,?,?,?,?,?,?,?)",
                         (title, '书', ext.lstrip('.'), '', 'failed', str(e), 1, db.now()))
            return {'id': sid, 'failed': True, 'message': str(e)}
        ext_name = ext.lstrip('.')
        # 文件里没有标题信息时，导入器会退回用文件名；这里的文件是系统生成的临时名，要换成用户的文件名
        if book['title'] == os.path.splitext(os.path.basename(tmp))[0]:
            book['title'] = os.path.splitext(os.path.basename(name))[0].strip()[:120] or '未命名'
        sid, new, deleted = graph.add_source(book, fp, kind='书', fmt=ext_name)
        started = jobs.start_source(sid)
        return {'id': sid, 'started': started, 'waiting_model': not started and not providers.all_models(), 'title': book['title']}
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def api_import_text(body, **_):
    """网页链接取不到正文时，读者粘贴正文导入"""
    text = (body.get('text') or '').strip()
    title = (body.get('title') or '').strip() or '粘贴的正文'
    if len(text) < 50:
        raise ApiError('正文太短，请粘贴完整的正文。')
    book = {'title': title, 'author': (body.get('author') or '').strip(), 'chapters': importer.chapters_from_text(text)}
    import hashlib
    fp = hashlib.sha256(text.encode('utf-8')).hexdigest()
    sid, new, deleted = graph.add_source(book, fp, kind='网页', fmt='文本', url=(body.get('url') or '')[:300])
    if not new:
        return {'duplicate': True, 'id': sid, 'message': '这份资料在“已删除”里，可以在那里恢复。' if deleted else '这份资料已在资料库中。'}
    started = jobs.start_source(sid)
    return {'id': sid, 'started': started}


def api_sources(query, **_):
    return {'sources': [source_view(s) for s in graph.list_sources(query.get('deleted') == '1')]}


def api_source(sid, **_):
    s = graph.get_source(sid)
    if not s:
        raise ApiError('找不到这份资料', 404)
    s['nodes'] = len(graph.live_nodes(sid))
    sm = distill.summarize(sid) if s['status'] == 'done' else None
    return {'source': source_view(s), 'chapters': graph.chapters(sid), 'summary': sm, 'explain': explain_source(s, sm)}


def explain_source(s, sm):
    """"这份资料能产出什么、不能产出什么"：根据真实数据写，不夸大"""
    if s['status'] != 'done' or not sm:
        return None
    if sm['nodes'] == 0:
        return '这份资料没有提出可以归入图谱的节点，所以暂时不能为任何专家提供依据。可能是内容太短，或没有明确的观点、方法。'
    parts = ['提出了 %d 个节点：%s。' % (sm['nodes'], '，'.join('%s %d' % (k, v) for k, v in sm['by_kind'].items() if v))]
    if sm['nodes'] < 8:
        parts.append('节点较少，暂时不足以单独支撑一位专家。')
    if sm['by_kind'].get('方法', 0) == 0 and sm['by_kind'].get('观点', 0) == 0:
        parts.append('没有提出观点和方法，难以归纳思考方式，所以不会为它生成思维专家。')
    return ''.join(parts)


def api_source_text(sid, query, **_):
    s = graph.get_source(sid)
    if not s or s['deleted']:
        raise ApiError('找不到这份资料', 404)
    ch = int(query['ch']) if query.get('ch', '').isdigit() else None
    segs = graph.segments(sid, ch)
    # 每段是否有节点、是否有读者的划线和想法
    nodes = {}
    for n in graph.live_nodes(sid):
        nodes.setdefault((n['ch'], n['p']), []).append(n['id'])
    marks = db.rows('select id,ch,p,kind,quote,note from marks where source=?', (sid,))
    for sg in segs:
        sg['nodes'] = nodes.get((sg['ch'], sg['p']), [])
    return {'chapters': graph.chapters(sid), 'segments': segs, 'marks': [m for m in marks if ch is None or m['ch'] == ch]}


def api_source_edit(body, sid, **_):
    title, author = (body.get('title') or '').strip(), (body.get('author') or '').strip()
    if not title or not author:
        raise ApiError('标题和作者都不能为空')
    graph.set_source(sid, title=title, author=author)
    db.run('update nodes set author=? where source=?', (author, sid))
    return {'ok': True}


def api_source_retry(sid, **_):
    s = graph.get_source(sid)
    if not s:
        raise ApiError('找不到这份资料', 404)
    if s['err_permanent']:
        raise ApiError('这份资料重试没有用：' + s['err'])
    return {'started': jobs.start_source(sid)}


def api_start_waiting(**_):
    if not providers.all_models():
        raise ApiError('请先在设置中接入模型')
    return {'started': jobs.start_waiting_sources()}


def api_source_delete(sid, query, **_):
    hard = query.get('hard') == '1'
    s = graph.get_source(sid)
    if not s:
        raise ApiError('找不到这份资料', 404)
    jobs.stop('source', sid)
    graph.delete_source(sid, hard=hard)
    experts.mark_evolvable()
    return {'ok': True}


def api_source_restore(sid, **_):
    graph.restore_source(sid)
    experts.mark_evolvable()
    return {'ok': True}


def api_source_remove(sid, **_):
    """移除失败的资料（从列表里拿掉，没有数据可保留）"""
    s = graph.get_source(sid)
    if not s or s['status'] != 'failed':
        raise ApiError('只能移除处理失败的资料')
    graph.delete_source(sid, hard=True)
    return {'ok': True}


# ---- 划线和想法 ----
def api_marks(query, **_):
    sql = ('select m.id,m.source,m.ch,m.p,m.kind,m.quote,m.note,s.title from marks m join sources s on s.id=m.source '
           'where s.deleted=0')
    args = []
    if query.get('source', '').isdigit():
        sql += ' and m.source=?'; args.append(int(query['source']))
    q = (query.get('q') or '').strip()
    if q:
        sql += ' and (m.quote like ? or m.note like ?)'; args += ['%' + q + '%'] * 2
    return {'marks': db.rows(sql + ' order by m.id desc', tuple(args))}


def api_mark_add(body, **_):
    sid, ch, p = body.get('source'), body.get('ch'), body.get('p')
    quote, note, kind = (body.get('quote') or '').strip(), (body.get('note') or '').strip(), body.get('kind')
    if kind not in ('划线', '想法'):
        raise ApiError('类型不对')
    if kind == '想法' and not note:
        raise ApiError('想法不能为空')
    text = graph.seg_text(sid, ch, p) if all(isinstance(x, int) for x in (sid, ch, p)) else None
    if not text or not quote or quote not in text:
        raise ApiError('选中的文字不在这一段里')
    if kind == '划线' and db.one('select 1 x from marks where source=? and ch=? and p=? and kind=? and quote=?', (sid, ch, p, kind, quote)):
        return {'ok': True, 'duplicate': True}
    mid = db.run('insert into marks(source,ch,p,kind,quote,note,t) values(?,?,?,?,?,?,?)', (sid, ch, p, kind, quote, note, db.now()))
    return {'id': mid}


def api_mark_delete(mid, **_):
    db.run('delete from marks where id=?', (mid,))
    return {'ok': True}


# ---- 图谱 ----
def api_graph(query, **_):
    """图谱主题、节点、筛选。filters：source、author、expert、kind（逗号分隔）、q、inferred=1"""
    ns = graph.live_nodes(int(query['source']) if query.get('source', '').isdigit() else None)
    if query.get('author') and query['author'] != 'all':
        ns = [n for n in ns if n['author'] == query['author']]
    kinds = [k for k in (query.get('kind') or '').split(',') if k in graph.KINDS]
    if kinds:
        ns = [n for n in ns if n['kind'] in kinds]
    q = (query.get('q') or '').strip()
    if q:
        ns = [n for n in ns if q in n['text']]
    focus = None
    if query.get('expert', '').isdigit():
        e = experts.get(int(query['expert']))
        if e:
            topics = set(e['topics'])
            focus = {'id': e['id'], 'name': e['name']}
            for n in ns:
                n['in_scope'] = n['topic'] in topics
            ns_scoped = [n for n in ns if n['in_scope']]
            if query.get('only_scope') == '1':
                ns = ns_scoped
    topics = {}
    for n in ns:
        topics.setdefault(n['topic'] or '（未分类）', []).append(n['id'])
    authors = sorted({n['author'] for n in graph.live_nodes() if n['author']})
    titles = {s_['id']: s_['title'] for s_ in db.rows('select id,title from sources')}
    live_experts = [e for e in experts.list_experts() if e['status'] in ('ready', 'evolvable', 'generating', 'evolving')]
    def used(n):
        return [e['id'] for e in live_experts if (n['topic'] or '（未分类）') in e['topics'] or n['topic'] in e['topics']]
    return {'topics': [{'name': k, 'count': len(v)} for k, v in sorted(topics.items(), key=lambda kv: -len(kv[1]))],
            'nodes': [{'id': n['id'], 'kind': n['kind'], 'text': n['text'], 'author': n['author'], 'topic': n['topic'], 'source': n['source'],
                       'source_title': titles.get(n['source'], ''), 'quote': graph.seg_text(n['source'], n['ch'], n['p']) or '',
                       'ch': n['ch'], 'p': n['p'], 'basis': n['basis'], 'in_scope': n.get('in_scope', True), 'users': used(n)} for n in ns],
            'authors': authors, 'focus': focus}


def api_node(nid, query, **_):
    n = db.one('select * from nodes where id=?', (nid,))
    if not n:
        raise ApiError('找不到这个节点', 404)
    show = query.get('inferred') == '1'
    rels = {}
    for e in graph.edges_of(nid, show):
        o = db.one('select id,text,author,basis from nodes where id=?', (e['other'],))
        if o:
            rels.setdefault(e['rel'], []).append({'node': o['id'], 'text': o['text'], 'author': o['author'], 'basis': e['basis'],
                                                  'why': e['why'], 'why_basis': e['why_basis']})
    used_by = [{'id': e['id'], 'name': e['name']} for e in experts.list_experts()
               if e['status'] in ('ready', 'evolvable') and n['topic'] in e['topics']]
    return {'node': {k: n[k] for k in ('id', 'kind', 'text', 'author', 'topic', 'basis', 'ch', 'p', 'source')}, 'source': chat.node_source(nid),
            'relations': rels, 'hidden_inferred': 0 if show else graph.hidden_inferred_count(nid),
            'merged_from': [dict(m) for m in graph.merged_of(nid)], 'used_by': used_by}


def api_node_split(nid, **_):
    graph.split_node(nid)
    return {'ok': True}


# ---- 专家 ----
def api_experts(**_):
    return {'experts': [expert_view(e) for e in experts.list_experts()]}


def api_experts_suggest(**_):
    ids = experts.suggest()
    return {'created': len(ids), 'experts': [expert_view(e) for e in experts.list_experts()]}


def api_expert(eid, **_):
    e = experts.get(eid)
    if not e:
        raise ApiError('找不到这位专家', 404)
    log = db.rows('select t,text from expert_log where expert=? order by id desc', (eid,))
    v = expert_view(e)
    v.update({'profile': e['profile'], 'log': [{'t': time.strftime('%m-%d', time.localtime(x['t'])), 'text': x['text']} for x in log],
              'preview': experts.evolve_preview(eid) if e['status'] == 'evolvable' else None})
    return v


def api_expert_generate(eid, evolve=False, **_):
    e = experts.get(eid)
    if not e:
        raise ApiError('找不到这位专家', 404)
    ok_states = ('evolvable',) if evolve else ('suggested',)
    if e['status'] not in ok_states:
        raise ApiError('这位专家现在不能%s' % ('进化' if evolve else '生成'))
    try:
        started = jobs.start_expert(eid, evolve=evolve)
    except ValueError as ex_:
        raise ApiError(str(ex_))
    return {'started': started}


def api_expert_rename(body, eid, **_):
    try:
        experts.rename(eid, body.get('name'))
    except ValueError as e:
        raise ApiError(str(e))
    return {'ok': True}


def api_expert_delete(eid, **_):
    experts.soft_delete(eid)
    return {'ok': True}


def api_expert_restore(eid, **_):
    experts.restore(eid)
    return {'ok': True}


def api_expert_batch(body, **_):
    """批量：generate / evolve / delete。返回每个动作实际符合条件并执行的人数"""
    act, ids = body.get('action'), [i for i in (body.get('ids') or []) if isinstance(i, int)]
    if act not in ('generate', 'evolve', 'delete'):
        raise ApiError('不支持这个操作')
    done = 0
    for eid in ids:
        e = experts.get(eid)
        if not e:
            continue
        if act == 'delete' and e['status'] != 'deleted':
            experts.soft_delete(eid); done += 1
        elif act == 'generate' and e['status'] == 'suggested':
            if jobs.start_expert(eid): done += 1
        elif act == 'evolve' and e['status'] == 'evolvable':
            if jobs.start_expert(eid, evolve=True): done += 1
    return {'done': done}


def api_expert_export(eid, **_):
    try:
        return {'text': experts.export_skill(eid)}
    except ValueError as e:
        raise ApiError(str(e))


# ---- 对话 ----
def api_threads(**_):
    return {'threads': chat.list_threads()}


def api_thread_new(body, **_):
    tid = chat.new_thread(model_id=body.get('model') or '')
    if body.get('experts'):
        chat.set_experts(tid, [i for i in body['experts'] if isinstance(i, int)])
    return {'id': tid}


def api_thread(tid, **_):
    t = chat.get_thread(tid)
    if not t or t['deleted']:
        raise ApiError('找不到这条对话', 404)
    t['running'] = jobs.is_running('ask', tid)
    return t


def api_thread_experts(body, tid, **_):
    return {'experts': chat.set_experts(tid, [i for i in body.get('ids', []) if isinstance(i, int)])}


def api_thread_model(body, tid, **_):
    mid = body.get('model') or ''
    if mid and not providers.cfg_for(mid):
        raise ApiError('这个模型不存在')
    db.run('update threads set model=? where id=?', (mid, tid))
    return {'ok': True}


def api_thread_rename(body, tid, **_):
    try:
        chat.rename_thread(tid, body.get('title'))
    except ValueError as e:
        raise ApiError(str(e))
    return {'ok': True}


def api_thread_delete(tid, **_):
    jobs.stop('ask', tid)
    chat.delete_thread(tid)
    return {'ok': True}


def api_ask(body, tid, **_):
    try:
        started = jobs.start_ask(tid, body.get('question'), [i for i in body.get('marks', []) if isinstance(i, int)])
    except ValueError as e:
        raise ApiError(str(e))
    return {'started': started}


def api_ask_stop(tid, **_):
    return {'stopped': jobs.stop('ask', tid)}


def api_retry(mid, **_):
    m = db.one('select thread from messages where id=?', (mid,))
    if not m:
        raise ApiError('找不到这条回答', 404)
    cfg = providers.default_cfg()
    t = chat.get_thread(m['thread'])
    cfg = (providers.cfg_for(t['model']) if t and t['model'] else None) or cfg
    if not cfg:
        raise ApiError('请先在设置中接入模型')
    try:
        chat.retry(mid, cfg=cfg)
    except ValueError as e:
        raise ApiError(str(e))
    return {'ok': True}


# ---- 用量、任务、备份、产物 ----
def api_usage(query, **_):
    day = {'today': time.strftime('%Y-%m-%d'), '7': time.strftime('%Y-%m-%d', time.localtime(time.time() - 6 * 86400))}.get(query.get('range'))
    return ops.usage_summary(since_day=day, task=query.get('task') or None)


def api_usage_csv(query, **_):
    day = {'today': time.strftime('%Y-%m-%d'), '7': time.strftime('%Y-%m-%d', time.localtime(time.time() - 6 * 86400))}.get(query.get('range'))
    return ('text/csv; charset=utf-8', ops.usage_csv(ops.usage_summary(since_day=day, task=query.get('task') or None)['detail']).encode('utf-8'))


def api_tasks(**_):
    return {'tasks': ops.task_list()}


def api_backup(**_):
    fd, tmp = tempfile.mkstemp(suffix='.zip'); os.close(fd)
    try:
        ops.make_backup(tmp)
        with open(tmp, 'rb') as f:
            data = f.read()
    except ValueError as e:
        raise ApiError(str(e))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return ('application/zip', data)


def api_restore(handler, **_):
    n = int(handler.headers.get('Content-Length') or 0)
    if n <= 0 or n > 5 * 1024 ** 3:
        raise ApiError('备份文件不对')
    fd, tmp = tempfile.mkstemp(suffix='.zip')
    try:
        with os.fdopen(fd, 'wb') as f:
            left = n
            while left > 0:
                c = handler.rfile.read(min(1 << 20, left))
                if not c:
                    break
                f.write(c); left -= len(c)
        try:
            keep = ops.restore_backup(tmp)
        except ValueError as e:
            raise ApiError(str(e))
        return {'ok': True, 'kept': os.path.basename(keep)}
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def api_outputs(**_):
    rows = db.rows('select id,kind,title,sources,status,progress,err,created from outputs order by id desc')
    for r in rows:
        r['sources'] = db.jload(r['sources'], [])
        r['kind_name'] = ops.KINDS_OUT.get(r['kind'], r['kind'])
    return {'outputs': rows}


def api_output_create(body, **_):
    try:
        oid = ops.create_output(body.get('kind'), body.get('title'), [i for i in body.get('sources', []) if isinstance(i, int)])
    except ValueError as e:
        raise ApiError(str(e))
    jobs.start_output(oid)
    return {'id': oid}


def api_output(oid, **_):
    o = db.one('select * from outputs where id=?', (oid,))
    if not o:
        raise ApiError('找不到这个产物', 404)
    o['sources'] = db.jload(o['sources'], [])
    return o


def api_output_delete(oid, **_):
    db.run('delete from outputs where id=?', (oid,))
    return {'ok': True}


def api_folder(**_):
    return {'path': config.data_dir()}


# ---------------- 路由表 ----------------
# (方法, 正则, 函数, 需要原始请求对象, 是否是上传)。命名分组会作为关键字参数传给函数，数字类的转成 int。
ROUTES = [
    ('GET', r'/api/health', api_health), ('GET', r'/api/state', api_state),
    ('GET', r'/api/providers', api_providers), ('POST', r'/api/providers', api_provider_save),
    ('POST', r'/api/providers/(?P<pid>[a-z0-9]+)', api_provider_save), ('DELETE', r'/api/providers/(?P<pid>[a-z0-9]+)', api_provider_delete),
    ('POST', r'/api/providers/(?P<pid>[a-z0-9]+)/test', api_provider_test),
    ('POST', r'/api/import/file', api_import_file), ('POST', r'/api/import/text', api_import_text),
    ('GET', r'/api/sources', api_sources), ('GET', r'/api/sources/(?P<sid>\d+)', api_source),
    ('GET', r'/api/sources/(?P<sid>\d+)/text', api_source_text), ('POST', r'/api/sources/(?P<sid>\d+)/edit', api_source_edit),
    ('POST', r'/api/sources/(?P<sid>\d+)/retry', api_source_retry), ('POST', r'/api/sources/start', api_start_waiting),
    ('DELETE', r'/api/sources/(?P<sid>\d+)', api_source_delete), ('POST', r'/api/sources/(?P<sid>\d+)/restore', api_source_restore),
    ('POST', r'/api/sources/(?P<sid>\d+)/remove', api_source_remove),
    ('GET', r'/api/marks', api_marks), ('POST', r'/api/marks', api_mark_add), ('DELETE', r'/api/marks/(?P<mid>\d+)', api_mark_delete),
    ('GET', r'/api/graph', api_graph), ('GET', r'/api/nodes/(?P<nid>\d+)', api_node), ('POST', r'/api/nodes/(?P<nid>\d+)/split', api_node_split),
    ('GET', r'/api/experts', api_experts), ('POST', r'/api/experts/suggest', api_experts_suggest), ('POST', r'/api/experts/batch', api_expert_batch),
    ('GET', r'/api/experts/(?P<eid>\d+)', api_expert),
    ('POST', r'/api/experts/(?P<eid>\d+)/generate', api_expert_generate),
    ('POST', r'/api/experts/(?P<eid>\d+)/evolve', lambda **kw: api_expert_generate(evolve=True, **kw)),
    ('POST', r'/api/experts/(?P<eid>\d+)/rename', api_expert_rename), ('DELETE', r'/api/experts/(?P<eid>\d+)', api_expert_delete),
    ('POST', r'/api/experts/(?P<eid>\d+)/restore', api_expert_restore), ('GET', r'/api/experts/(?P<eid>\d+)/export', api_expert_export),
    ('GET', r'/api/threads', api_threads), ('POST', r'/api/threads', api_thread_new), ('GET', r'/api/threads/(?P<tid>\d+)', api_thread),
    ('POST', r'/api/threads/(?P<tid>\d+)/experts', api_thread_experts), ('POST', r'/api/threads/(?P<tid>\d+)/model', api_thread_model),
    ('POST', r'/api/threads/(?P<tid>\d+)/rename', api_thread_rename), ('DELETE', r'/api/threads/(?P<tid>\d+)', api_thread_delete),
    ('POST', r'/api/threads/(?P<tid>\d+)/ask', api_ask), ('POST', r'/api/threads/(?P<tid>\d+)/stop', api_ask_stop),
    ('POST', r'/api/messages/(?P<mid>\d+)/retry', api_retry),
    ('GET', r'/api/usage', api_usage), ('GET', r'/api/usage.csv', api_usage_csv), ('GET', r'/api/tasks', api_tasks),
    ('GET', r'/api/backup', api_backup), ('POST', r'/api/restore', api_restore),
    ('GET', r'/api/outputs', api_outputs), ('POST', r'/api/outputs', api_output_create),
    ('GET', r'/api/outputs/(?P<oid>\d+)', api_output), ('DELETE', r'/api/outputs/(?P<oid>\d+)', api_output_delete),
    ('GET', r'/api/folder', api_folder),
]
COMPILED = [(m, re.compile('^' + p + '$'), f) for m, p, f in ROUTES]
RAW_UPLOAD = (api_import_file, api_restore)       # 这两个自己读请求体（二进制），不走"必须是 JSON"的检查
import distill   # noqa: E402  explain_source 用


class Handler(BaseHTTPRequestHandler):
    server_version = 'Zhiku'

    def log_message(self, *a):
        pass   # 不写访问日志：请求里可能有读者的内容

    def _send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        host = (self.headers.get('Host') or '').rsplit(':', 1)[0].lower()
        return host in LOCAL_NAMES

    def _guard(self, writing, raw, method_needs_json=True):
        if not self._host_ok():
            self._send(403, {'error': '只接受本机访问'}); return False
        if writing:
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).hostname not in LOCAL_NAMES:
                self._send(403, {'error': '来源不被允许'}); return False
            # POST 必须是 JSON（防跨站表单提交）；DELETE 通常没有请求体，只检查 Origin
            if method_needs_json and not raw and not (self.headers.get('Content-Type') or '').startswith('application/json'):
                self._send(415, {'error': '需要 JSON 请求'}); return False
        return True

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > MAX_BODY:
            raise ApiError('请求太大', 413)
        return json.loads(self.rfile.read(n).decode('utf-8') or '{}') if n else {}

    def _dispatch(self, method):
        u = urlparse(self.path)
        path = u.path
        if method == 'GET' and path in ('/', '/index.html'):
            if not self._host_ok():
                return self._send(403, {'error': '只接受本机访问'})
            try:
                with open(os.path.join(WEB, 'index.html'), 'rb') as f:
                    return self._send(200, f.read(), 'text/html; charset=utf-8')
            except OSError:
                return self._send(404, {'error': '界面文件不存在'})
        if method == 'GET' and path.startswith('/assets/'):
            if not self._host_ok():
                return self._send(403, {'error': '只接受本机访问'})
            rel = os.path.normpath(path[len('/assets/'):])
            full = os.path.realpath(os.path.join(WEB, 'assets', rel))
            if not full.startswith(os.path.realpath(os.path.join(WEB, 'assets')) + os.sep) or not os.path.isfile(full):
                return self._send(404, {'error': '没有这个文件'})
            ct = {'.css': 'text/css', '.js': 'text/javascript', '.png': 'image/png', '.webp': 'image/webp', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml'}.get(os.path.splitext(full)[1], 'application/octet-stream')
            with open(full, 'rb') as f:
                return self._send(200, f.read(), ct)
        for m, rx, fn in COMPILED:
            if m != method:
                continue
            mt = rx.match(path)
            if not mt:
                continue
            raw = fn in RAW_UPLOAD
            if not self._guard(method != 'GET', raw, method_needs_json=(method == 'POST')):
                return
            try:
                kw = {k: (int(v) if v.isdigit() else v) for k, v in mt.groupdict().items()}
                query = {k: v[0] for k, v in parse_qs(u.query).items()}
                if raw:
                    r = fn(handler=self, query=query, **kw)
                elif method == 'GET' or method == 'DELETE':
                    r = fn(query=query, **kw)
                else:
                    r = fn(body=self._body(), query=query, **kw)
                if isinstance(r, tuple):
                    ctype, data = r
                    return self._send(200, data, ctype, {'Content-Disposition': 'attachment'})
                return self._send(200, r)
            except ApiError as e:
                return self._send(e.code, {'error': e.msg})
            except config.SettingsError as e:
                return self._send(400, {'error': str(e)})
            except (ValueError, json.JSONDecodeError):
                return self._send(400, {'error': '请求内容不对'})
            except Exception as e:
                return self._send(500, {'error': '服务出错：' + type(e).__name__})
        if not self._host_ok():
            return self._send(403, {'error': '只接受本机访问'})
        self._send(404, {'error': '没有这个接口'})

    def do_GET(self): self._dispatch('GET')
    def do_POST(self): self._dispatch('POST')
    def do_DELETE(self): self._dispatch('DELETE')


def make_server(port=None):
    """只绑定 127.0.0.1；port=0 表示让系统挑一个空闲端口（测试用）"""
    return ThreadingHTTPServer((config.HOST, config.port() if port is None else port), Handler)


def main():
    jobs.recover_after_restart()
    srv = make_server()
    url = f'http://{config.HOST}:{srv.server_address[1]}/'
    print('个人智库已启动：' + url)
    print('数据文件夹：' + config.data_dir())
    print('关闭这个窗口，或按 Ctrl+C，即可退出。')
    if '--no-browser' not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        jobs.stop_all()


if __name__ == '__main__':
    main()
