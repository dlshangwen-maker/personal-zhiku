"""后台任务调度：耗时的事（处理资料、生成/进化专家、制作产物）放到后台线程做，读者可以继续用别的功能。

规则：
- 同一件事（同一份资料、同一位专家）同一时间只跑一个，重复点击不会重复开工、不重复花钱。
- 用户停止或应用退出时，处理资料在下一个块之前停下（已完成的块保留，下次接着做）。
- 应用重启后，上次没做完的"处理中"状态会被整理成"已停止，可继续"，不会永远卡在处理中。
- 后台线程里出的错都记到对应对象的 err 上，不让线程悄悄死掉。
"""
import threading
import db, graph, distill, experts, ops, providers

_lock = threading.Lock()
_running = {}        # (类型, id) → {'stop': Event, 'thread': Thread}


def _key(kind, ref):
    return (kind, ref)


def is_running(kind, ref):
    with _lock:
        return _key(kind, ref) in _running


def _spawn(kind, ref, fn):
    """启动后台任务。已经在跑的返回 False（不重复开工）"""
    with _lock:
        if _key(kind, ref) in _running:
            return False
        stop = threading.Event()

        def wrapper():
            try:
                fn(stop)
            finally:
                with _lock:
                    _running.pop(_key(kind, ref), None)
        th = threading.Thread(target=wrapper, daemon=True)
        _running[_key(kind, ref)] = {'stop': stop, 'thread': th}
        th.start()
        return True


def stop(kind, ref):
    with _lock:
        t = _running.get(_key(kind, ref))
    if t:
        t['stop'].set()
        return True
    return False


def stop_all():
    with _lock:
        ts = list(_running.values())
    for t in ts:
        t['stop'].set()


def wait(kind, ref, timeout=30):
    """测试用：等一个后台任务结束"""
    with _lock:
        t = _running.get(_key(kind, ref))
    if t:
        t['thread'].join(timeout)


def wait_all(timeout=30):
    with _lock:
        ts = [t['thread'] for t in _running.values()]
    for th in ts:
        th.join(timeout)


# ---------------- 具体任务 ----------------
def start_source(sid, cfg_fn=None):
    """处理一份资料。没有可用模型时标为"等待接入模型"，不启动。"""
    cfg_fn = cfg_fn or providers.default_cfg
    s = graph.get_source(sid)
    if not s or s['deleted']:
        raise ValueError('找不到这份资料')
    cfg = cfg_fn()
    if not cfg:
        graph.set_source(sid, status='waiting_model', step='', err='')
        return False

    def run(stop_ev):
        try:
            distill.process_source(sid, cfg=cfg, should_stop=stop_ev.is_set)
            experts.mark_evolvable()
        except Exception as e:
            graph.set_source(sid, status='failed', err=str(e)[:300])
    graph.set_source(sid, status='processing', err='')
    return _spawn('source', sid, run)


def start_waiting_sources(cfg_fn=None):
    """接入模型后，读者点"开始处理"：把所有"等待接入模型"的资料开工"""
    n = 0
    for s in db.rows("select id from sources where status='waiting_model' and deleted=0"):
        if start_source(s['id'], cfg_fn):
            n += 1
    return n


def start_expert(eid, evolve=False, cfg_fn=None):
    cfg_fn = cfg_fn or providers.default_cfg
    cfg = cfg_fn()
    if not cfg:
        raise ValueError('请先在设置中接入模型')
    e = experts.get(eid)
    if not e:
        raise ValueError('找不到这位专家')

    def run(stop_ev):
        try:
            experts.generate(eid, cfg=cfg, evolve=evolve)
        except Exception as ex_:
            db.run('insert into expert_log(expert,t,text) values(?,?,?)', (eid, db.now(), '%s失败：%s' % ('进化' if evolve else '生成', str(ex_)[:120])))
    return _spawn('expert', eid, run)


def start_output(oid):
    def run(stop_ev):
        try:
            ops.build_output(oid)
        except Exception as e:
            db.run("update outputs set status='failed', err=? where id=?", (str(e)[:200], oid))
    db.run("update outputs set status='running', progress=5, err='' where id=?", (oid,))
    return _spawn('output', oid, run)


def recover_after_restart():
    """应用启动时调用：上次没做完的任务整理成可继续的状态，不让界面永远显示"处理中"""
    n = 0
    for s in db.rows("select id from sources where status='processing'"):
        graph.set_source(s['id'], status='queued', step='已停止，可继续'); n += 1
    for e in db.rows("select id, prev_status from experts where status in ('generating','evolving')"):
        db.run("update experts set status=? where id=?", ('suggested' if e['prev_status'] != 'ready' else 'evolvable', e['id'])); n += 1
    for o in db.rows("select id from outputs where status='running'"):
        db.run("update outputs set status='failed', err='上次没有做完，请重新制作。' where id=?", (o['id'],)); n += 1
    return n


def start_ask(tid, question, attach_marks, cfg_fn=None):
    """对话提问放到后台：每位专家的回答写入数据库后读者立刻能看到（前端轮询），可以停止。"""
    import chat
    cfg_fn = cfg_fn or providers.default_cfg
    t = chat.get_thread(tid)
    if not t:
        raise ValueError('找不到这条对话')
    cfg = providers.cfg_for(t['model']) if t['model'] else None
    cfg = cfg or cfg_fn()
    if not cfg:
        raise ValueError('请先在设置中接入模型')
    if is_running('ask', tid):
        raise ValueError('上一个问题还在回答，请等它结束或先停止')

    def run(stop_ev):
        try:
            chat.ask(tid, question, attach_marks=attach_marks, cfg=cfg, stop=stop_ev.is_set)
        except Exception as e:
            db.run("insert into messages(thread,role,status,err,t) values(?,?,?,?,?)", (tid, 'ex', 'error', str(e)[:200], db.now()))
    # 先在这里校验问题，避免后台线程里才报错
    if not (question or '').strip():
        raise ValueError('请先输入问题')
    return _spawn('ask', tid, run)
