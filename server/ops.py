"""用量统计、后台任务、备份与恢复、资料生产。

用量：只显示 token，不换算成钱。接口没有返回用量的（usage_known=0）显示"未知"，不当成 0，汇总里单独计数。
备份：导出的数据包**不含密钥**（密钥在系统凭据库，或 secret.key 文件，两者都不进包）。恢复前先验证，旧数据先改名保留，不删。
资料生产：每条内容要么是摘录（原句加位置），要么是概括（附依据的节点和位置）；没有出处的不生成。
"""
import os, io, json, time, zipfile, shutil, sqlite3
import config, db, graph, experts, model

TASKS_FOR_USAGE = ['对话', '圆桌', '蒸馏', '生成专家', '进化', '转写', '资料生产', '测试连接']


# ---------------- 用量 ----------------
def usage_summary(since_day=None, task=None):
    """since_day: 'YYYY-MM-DD'，只看这一天及以后；task: 只看某个环节。返回汇总和明细"""
    where, args = ['1=1'], []
    if since_day:
        where.append('day>=?'); args.append(since_day)
    if task:
        where.append('task=?'); args.append(task)
    w = ' and '.join(where)
    detail = db.rows('select t,day,task,obj,model,ok,ms,tokens_in,tokens_out,tokens_cached,usage_known,err from model_calls where %s order by id desc limit 500' % w, tuple(args))
    by = {}
    for r in db.rows('select task, count(*) n, sum(ok) ok, sum(case when usage_known=1 then tokens_in else 0 end) tin, '
                     'sum(case when usage_known=1 then tokens_out else 0 end) tout, sum(case when usage_known=1 then tokens_cached else 0 end) tc, '
                     'sum(case when usage_known=0 then 1 else 0 end) unknown from model_calls where %s group by task' % w, tuple(args)):
        by[r['task']] = {'count': r['n'], 'ok': r['ok'] or 0, 'in': r['tin'] or 0, 'out': r['tout'] or 0, 'cached': r['tc'] or 0, 'unknown': r['unknown'] or 0,
                         'hit_rate': (round(100 * (r['tc'] or 0) / r['tin']) if r['tin'] else None)}
    return {'by_task': by, 'detail': detail, 'tasks': TASKS_FOR_USAGE}


def usage_csv(rows):
    """明细导出为表格（CSV）。含"未知"，不把未知写成 0"""
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['时间', '环节', '对象', '模型', '输入token', '输出token', '缓存命中token', '耗时(秒)', '结果'])
    for r in rows:
        k = r['usage_known']
        w.writerow([time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['t'])), r['task'], r['obj'], r['model'],
                    r['tokens_in'] if k else '未知', r['tokens_out'] if k else '未知', r['tokens_cached'] if k else '未知',
                    round(r['ms'] / 1000, 1), '成功' if r['ok'] else '失败'])
    return '﻿' + buf.getvalue()      # 带 BOM，Excel 打开中文不乱码


# ---------------- 后台任务 ----------------
def task_list():
    """统一的"后台任务"入口要显示的东西：处理中的资料、生成/进化中的专家、制作中的产物"""
    out = []
    for s in db.rows("select id,title,step,progress,status,err from sources where deleted=0 and status in ('processing','failed','queued')"):
        if s['status'] == 'queued':
            continue
        out.append({'type': 'source', 'id': s['id'], 'label': '处理资料 · ' + s['title'], 'step': s['step'], 'progress': s['progress'], 'state': 'failed' if s['status'] == 'failed' else 'running', 'err': s['err']})
    for e in db.rows("select id,name,status,progress from experts where status in ('generating','evolving')"):
        out.append({'type': 'expert', 'id': e['id'], 'label': ('进化专家 · ' if e['status'] == 'evolving' else '生成专家 · ') + e['name'], 'step': '', 'progress': e['progress'], 'state': 'running', 'err': ''})
    for o in db.rows("select id,title,status,progress,err from outputs where status in ('running','failed')"):
        out.append({'type': 'output', 'id': o['id'], 'label': '制作 · ' + o['title'], 'step': '', 'progress': o['progress'], 'state': 'failed' if o['status'] == 'failed' else 'running', 'err': o['err']})
    return out


# ---------------- 备份与恢复 ----------------
BACKUP_FILES = ['zhiku.db', 'settings.json']       # 注意：不包含 secret.key


def make_backup(dest_path):
    """把数据库（含资料、图谱、专家、对话、划线想法）和不敏感设置打成一个 zip。不含密钥。"""
    if not os.path.isdir(config.data_dir()):
        raise ValueError('还没有数据可以备份')
    db_path = config.path('zhiku.db')
    # 用 SQLite 自带的在线备份，复制出一致的快照，避免正在写入时复制出损坏的库
    snap = dest_path + '.snap'
    src = sqlite3.connect(db_path); dst = sqlite3.connect(snap)
    try:
        src.backup(dst)
    finally:
        src.close(); dst.close()
    try:
        with zipfile.ZipFile(dest_path, 'w', zipfile.ZIP_DEFLATED) as z:
            z.write(snap, 'zhiku.db')
            sp = os.path.join(config.data_dir(), 'settings.json')
            if os.path.exists(sp):
                z.write(sp, 'settings.json')
            z.writestr('备份说明.txt', '这是个人智库的数据备份。不包含 API 密钥，恢复后需要在设置里重新填写密钥。\n')
    finally:
        if os.path.exists(snap):
            os.remove(snap)
    return dest_path


def verify_backup(path):
    """恢复前先验证：是 zip、里面有 zhiku.db、数据库能打开且有 sources 表；没有密钥文件"""
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError('这不是有效的备份文件。')
    names = set(z.namelist())
    if 'zhiku.db' not in names:
        raise ValueError('这个备份里没有数据库，可能不是个人智库的备份。')
    if any(os.path.basename(n).startswith('secret.key') for n in names):      # secret.key 和 secret.keys 都不该在备份里
        raise ValueError('备份里不应包含密钥文件，已拒绝。')
    if sum(i.file_size for i in z.infolist()) > 5 * 1024 ** 3:
        raise ValueError('备份文件太大。')
    tmp = path + '.chk'
    try:
        with open(tmp, 'wb') as f:
            f.write(z.read('zhiku.db'))
        c = sqlite3.connect(tmp)
        try:
            c.execute('select count(*) from sources').fetchone()
        except sqlite3.DatabaseError:
            raise ValueError('备份里的数据库读不出来，可能已损坏。')
        finally:
            c.close()
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return True


def restore_backup(path):
    """先验证，再恢复；旧数据不删，改名为 _恢复前_时间 保留在数据文件夹里"""
    verify_backup(path)
    d = config.data_dir()
    stamp = time.strftime('%Y%m%d-%H%M%S')
    keep = os.path.join(d, '_恢复前_' + stamp)
    os.makedirs(keep, exist_ok=True)
    for n in BACKUP_FILES:
        p = os.path.join(d, n)
        if os.path.exists(p):
            shutil.move(p, os.path.join(keep, n))
    with zipfile.ZipFile(path) as z:
        z.extract('zhiku.db', d)
        if 'settings.json' in z.namelist():
            z.extract('settings.json', d)
    return keep


# ---------------- 资料生产 ----------------
KINDS_OUT = {'skill': 'Skill', 'cards': '记忆卡', 'web': '网页', 'ebook': '电子书'}


def _excerpts(source_ids, limit=40):
    """从图谱里取可追溯的材料：每条 = (文字, 作者, 来源标题, 章, 段, 是摘录还是概括)"""
    out = []
    for sid in source_ids:
        s = graph.get_source(sid)
        if not s or s['deleted']:
            continue
        for n in graph.live_nodes(sid)[:limit]:
            quote = graph.seg_text(sid, n['ch'], n['p'])
            if not quote:
                continue
            out.append({'node': n['id'], 'text': n['text'], 'kind': n['kind'], 'author': n['author'], 'title': s['title'],
                        'ch': n['ch'], 'p': n['p'], 'quote': quote, 'is_quote': n['kind'] == '原话'})
    return out


def create_output(kind, title, source_ids):
    if kind not in KINDS_OUT:
        raise ValueError('不支持这种产物')
    title = (title or '').strip()
    if not title:
        raise ValueError('请先给产物起个名字')
    ids = [i for i in source_ids if (graph.get_source(i) or {}).get('status') == 'done' and not graph.get_source(i)['deleted']]
    if not ids:
        raise ValueError('请先选择已处理完成的资料')
    return db.run('insert into outputs(kind,title,sources,status,created) values(?,?,?,?,?)', (kind, title, db.jdump(ids), 'queued', db.now()))


def build_output(oid):
    """首批：Skill 和记忆卡由本机规则直接从图谱生成（不调用模型，所以每一条都有出处、不会编）。
    网页和电子书排后（需要模型整理版式）。"""
    o = db.one('select * from outputs where id=?', (oid,))
    if not o:
        raise ValueError('找不到这个产物')
    items = _excerpts(db.jload(o['sources'], []))
    if not items:
        db.run("update outputs set status='failed', err=? where id=?", ('选中的资料里还没有可用的节点，所以没有生成任何内容。', oid))
        return None
    db.run("update outputs set status='running', progress=10 where id=?", (oid,))
    if o['kind'] == 'skill':
        body = _skill(o['title'], items)
    elif o['kind'] == 'cards':
        body = json.dumps(_cards(items), ensure_ascii=False)
    else:
        db.run("update outputs set status='failed', err=? where id=?", ('网页和电子书首批还没做。', oid))
        return None
    db.run("update outputs set status='done', progress=100, body=? where id=?", (body, oid))
    return body


def _skill(title, items):
    lines = ['---', 'name: %s' % title, 'description: 根据所选资料处理“%s”相关问题，并提供可核对的出处。' % title, '---', '', '# %s' % title, '',
             '## 使用说明', '', '1. 明确任务需要回答的问题。', '2. 在下列资料中查找可以佐证的段落，并注明出处。', '3. 清楚标记要求补充资料的地方。', '', '## 来源与摘录', '']
    cur = None
    for it in items:
        if it['title'] != cur:
            cur = it['title']; lines += ['### ' + cur, '']
            if it['author']:
                lines += ['作者：' + it['author'], '']
        lines += ['> ' + it['quote'], '', '第 %d 章 · 第 %d 段' % (it['ch'], it['p']), '']
        if not it['is_quote']:
            lines += ['概括（%s）：%s' % (it['kind'], it['text']), '']
    return '\n'.join(lines)


def _cards(items):
    cards = []
    for it in items:
        if it['kind'] in ('观点', '方法', '概念'):
            cards.append({'q': '“%s”是什么意思？' % it['text'][:30] if it['kind'] == '概念' else '关于这一点，资料里怎么说？', 'a': it['text'],
                          'source': '%s · 第 %d 章 · 第 %d 段' % (it['title'], it['ch'], it['p']), 'quote': it['quote']})
    return cards
