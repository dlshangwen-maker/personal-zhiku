"""接口层的端到端测试：走真实的 HTTP，把一条完整的用户路径从头走到尾。
模型用本机假服务器代替，不联网、不碰真实数据文件夹。"""
import os, sys, json, re, time, socket, tempfile, shutil, threading, unittest, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
os.environ['ZHIKU_NO_KEYRING'] = '1'
os.environ['ZHIKU_RETRY_WAIT'] = '0'
import config, db, app, jobs, distill, graph, experts, chat, providers, secrets_store

KEY = '{{API_KEY_dqrvdn5h}}'


class Fake(BaseHTTPRequestHandler):
    seen = []
    mode = 'ok'

    def log_message(self, *a): pass

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n))
        prompt = body['messages'][1]['content']
        Fake.seen.append(prompt)
        if Fake.mode == 'down':
            self.send_response(500); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}'); return
        text = self.answer(prompt)
        data = json.dumps({'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 50, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 30}}}).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

    def answer(self, prompt):
        if '请整理这位专家的画像' in prompt:
            ids = [int(x) for x in re.findall(r'^\[(\d+)\]', prompt, re.M)]
            return json.dumps({'framework': [{'text': '关心不确定时如何行动', 'basis': '原文明说', 'refs': ids[:2]}], 'thinking': [], 'boundary': '谈过决策', 'tagline': '在不确定中做判断'}, ensure_ascii=False)
        if '你的身份：' in prompt:
            ids = [int(x) for x in re.findall(r'^\[(\d+)\]', prompt, re.M)]
            return json.dumps({'points': [{'text': '先看能否撤回', 'kind': '原文', 'refs': ids[:1]}]}, ensure_ascii=False)
        if '请只输出 {"ok": true}' in prompt:
            return '{"ok": true}'
        segs = re.findall(r'^(\d+\.\d+)　(.+)$', prompt, re.M)
        nodes = [{'kind': '观点', 'text': '观点（%s）：%s' % (s, t[:10]), 'seg': s, 'basis': '原文明说', 'topic': '决策'} for s, t in segs[:6]]
        return json.dumps({'nodes': nodes, 'edges': []}, ensure_ascii=False)


TXT = '第一章 缘起\n\n' + '\n\n'.join('可以撤回的决定宜快不宜慢，第 %d 条理由是动手本身就是获取信息的办法。' % i for i in range(1, 16)) + \
      '\n\n第二章 取舍\n\n' + '\n\n'.join('得到一样就必须放弃另一样，第 %d 个例子说明了这笔账要算清楚。' % i for i in range(1, 16)) + '\n'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['ZHIKU_DATA'] = os.path.join(self.tmp, '数据 文件夹')
        Fake.seen, Fake.mode = [], 'ok'
        self.fake = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.base = 'http://127.0.0.1:%d' % self.fake.server_address[1]
        self.srv = app.make_server(0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]
        distill.CHUNK_CHARS = 300

    def tearDown(self):
        jobs.stop_all(); jobs.wait_all(10)
        self.srv.shutdown(); self.srv.server_close(); self.fake.shutdown(); self.fake.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def req(self, path, body=None, method=None, headers=None, raw=None):
        h = {'Host': '127.0.0.1:%d' % self.port}
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode(); h['Content-Type'] = 'application/json'
        h.update(headers or {})
        m = method or ('POST' if data is not None else 'GET')
        r = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path), data=data, headers=h, method=m)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                ct = resp.headers.get('Content-Type', '')
                b = resp.read()
                return resp.status, (json.loads(b.decode() or 'null') if 'json' in ct else b)
        except urllib.error.HTTPError as e:
            b = e.read()
            try:
                return e.code, json.loads(b.decode())
            except ValueError:
                return e.code, b

    def upload(self, name, content, **kw):
        if isinstance(content, str):
            content = content.encode('utf-8')
        return self.req('/api/import/file', method='POST', raw=content, headers={'X-Filename': urllib.request.quote(name), 'Content-Type': 'application/octet-stream', **kw})

    def add_model(self):
        c, j = self.req('/api/providers', {'name': '测试商', 'provider': 'openai', 'base_url': self.base, 'api_key': KEY, 'models_text': 'm | 模型', 'timeout': 20, 'max_tokens': 2000})
        self.assertEqual(c, 200, j)
        return j['id']

    def wait_source(self, sid, want=('done', 'failed'), t=30):
        end = time.time() + t
        while time.time() < end:
            jobs.wait('source', sid, 1)
            s = self.req('/api/sources/%d' % sid)[1]['source']
            if s['status'] in want:
                return s
            time.sleep(0.1)
        self.fail('资料没有在时限内处理完：' + str(s))

    def wait_expert(self, eid, want, t=30):
        end = time.time() + t
        while time.time() < end:
            jobs.wait('expert', eid, 1)
            e = self.req('/api/experts/%d' % eid)[1]
            if e['status'] in want:
                return e
            time.sleep(0.1)
        self.fail('专家没有到达状态 %s：%s' % (want, e['status']))

    def wait_ask(self, tid, t=30):
        end = time.time() + t
        while time.time() < end:
            jobs.wait('ask', tid, 1)
            th = self.req('/api/threads/%d' % tid)[1]
            if not th['running']:
                return th
            time.sleep(0.1)
        self.fail('对话没有在时限内结束')

    def full_flow(self):
        self.add_model()
        c, j = self.upload('判断的边界.txt', TXT)
        self.assertEqual(c, 200, j)
        sid = j['id']
        self.assertEqual(self.wait_source(sid)['status'], 'done')
        return sid


class TestFullFlow(Base):
    def test_import_to_dialog_to_backup(self):
        sid = self.full_flow()
        # 资料详情和"能产出什么"的说明
        d = self.req('/api/sources/%d' % sid)[1]
        self.assertGreater(d['summary']['nodes'], 0)
        self.assertIn('提出了', d['explain'])
        self.assertEqual([c['title'] for c in d['chapters']], ['第一章 缘起', '第二章 取舍'])
        # 原文能读，每段带节点标记
        t = self.req('/api/sources/%d/text?ch=1' % sid)[1]
        self.assertTrue(any(sg['nodes'] for sg in t['segments']))
        # 建议专家 → 生成 → 对话
        n = self.req('/api/experts/suggest', {})[1]
        self.assertEqual(n['created'], 1)
        eid = n['experts'][0]['id']
        self.assertEqual(n['experts'][0]['status'], 'suggested')
        self.assertEqual(n['experts'][0]['avatar_char'], '决')
        self.assertEqual(self.req('/api/experts/%d/generate' % eid, {})[1]['started'], True)
        e = self.wait_expert(eid, ('ready',))
        self.assertTrue(e['profile']['framework']); self.assertEqual(e['tagline'], '在不确定中做判断')
        tid = self.req('/api/threads', {'experts': [eid]})[1]['id']
        self.assertTrue(self.req('/api/threads/%d/ask' % tid, {'question': '要不要先做功能 A？'})[1]['started'])
        th = self.wait_ask(tid)
        self.assertEqual([m['role'] for m in th['messages']], ['me', 'ex'])
        ans = th['messages'][1]
        self.assertEqual((ans['status'], ans['parts'][0]['kind']), ('done', '原文'))
        # 点"原文"标记 → 看到真实原文和位置
        nid = ans['parts'][0]['refs'][0]
        node = self.req('/api/nodes/%d' % nid)[1]
        self.assertIn('可以撤回的决定', node['source']['quote'])
        self.assertIn('决策专家', [u['name'] for u in node['used_by']])
        # 用量：蒸馏、生成专家、对话都记了，带对象名和缓存命中
        u = self.req('/api/usage')[1]['by_task']
        for k in ('蒸馏', '生成专家', '对话'):
            self.assertIn(k, u)
        self.assertGreater(u['对话']['cached'], 0)
        # 备份不含密钥，恢复可用
        c, zbytes = self.req('/api/backup')
        self.assertEqual(c, 200)
        self.assertNotIn(KEY.encode(), zbytes)
        import zipfile, io
        for nme in zipfile.ZipFile(io.BytesIO(zbytes)).namelist():
            self.assertNotIn(KEY.encode(), zipfile.ZipFile(io.BytesIO(zbytes)).read(nme), nme)
        self.assertEqual(self.req('/api/sources/%d?hard=1' % sid, method='DELETE', body=None)[0], 200)
        self.assertEqual(self.req('/api/state')[1]['sources'], [])
        c, j = self.req('/api/restore', method='POST', raw=zbytes, headers={'Content-Type': 'application/zip'})
        self.assertEqual(c, 200, j)
        self.assertEqual(len(self.req('/api/state')[1]['sources']), 1)

    def test_soft_delete_source_makes_expert_evolvable_then_restore(self):
        sid = self.full_flow()
        eid = self.req('/api/experts/suggest', {})[1]['experts'][0]['id']
        self.req('/api/experts/%d/generate' % eid, {}); self.wait_expert(eid, ('ready',))
        self.assertEqual(self.req('/api/sources/%d' % sid, method='DELETE')[0], 200)
        self.assertEqual(self.req('/api/experts/%d' % eid)[1]['status'], 'evolvable')
        self.assertEqual(self.req('/api/experts/%d' % eid)[1]['preview']['delta'], -self.req('/api/experts/%d' % eid)[1]['node_count'])
        self.assertEqual(len(self.req('/api/state')[1]['deleted_sources']), 1)
        self.req('/api/sources/%d/restore' % sid, {})
        self.assertEqual(len(self.req('/api/state')[1]['sources']), 1)
        self.assertEqual(self.req('/api/experts/%d/evolve' % eid, {})[1]['started'], True)
        self.wait_expert(eid, ('ready',))

    def test_two_experts_discussion_and_batch_counts(self):
        sid = self.full_flow()
        eid = self.req('/api/experts/suggest', {})[1]['experts'][0]['id']
        self.req('/api/experts/%d/generate' % eid, {}); self.wait_expert(eid, ('ready',))       # 先生成
        self.assertEqual(self.req('/api/experts/batch', {'action': 'evolve', 'ids': [eid]})[1]['done'], 0, '刚生成，没有新资料，不能进化')
        s2 = self.upload('另一本.txt', TXT.replace('宜快不宜慢', '要多想一想').replace('第一章 缘起', '第一章 开头'))[1]['id']    # 再来新资料
        self.wait_source(s2)
        self.assertEqual(self.req('/api/experts/%d' % eid)[1]['status'], 'evolvable')
        r = self.req('/api/experts/batch', {'action': 'evolve', 'ids': [eid]})[1]
        self.assertEqual(r['done'], 1, '只有可进化的才算')
        self.wait_expert(eid, ('ready',))
        self.assertEqual(self.req('/api/experts/batch', {'action': 'evolve', 'ids': [eid]})[1]['done'], 0, '已生成的不能再进化，数字如实')
        self.assertEqual(self.req('/api/experts/batch', {'action': 'delete', 'ids': [eid]})[1]['done'], 1)
        self.assertEqual(self.req('/api/experts/%d' % eid)[1]['status'], 'deleted')
        self.assertEqual(self.req('/api/experts/batch', {'action': 'delete', 'ids': [eid]})[1]['done'], 0)

    def test_marks_flow_and_ask_with_note(self):
        sid = self.full_flow()
        seg = self.req('/api/sources/%d/text?ch=1' % sid)[1]['segments'][0]
        quote = seg['text'][:8]
        self.assertEqual(self.req('/api/marks', {'source': sid, 'ch': 1, 'p': seg['p'], 'kind': '划线', 'quote': quote})[0], 200)
        self.assertTrue(self.req('/api/marks', {'source': sid, 'ch': 1, 'p': seg['p'], 'kind': '划线', 'quote': quote})[1].get('duplicate'))
        c, j = self.req('/api/marks', {'source': sid, 'ch': 1, 'p': seg['p'], 'kind': '划线', 'quote': '不在这一段里的话'})
        self.assertEqual(c, 400); self.assertIn('不在这一段', j['error'])
        self.assertEqual(self.req('/api/marks', {'source': sid, 'ch': 1, 'p': seg['p'], 'kind': '想法', 'quote': quote, 'note': ''})[0], 400)
        mid = self.req('/api/marks', {'source': sid, 'ch': 1, 'p': seg['p'], 'kind': '想法', 'quote': quote, 'note': '我也只有两周'})[1]['id']
        self.assertEqual(len(self.req('/api/marks?q=' + urllib.request.quote('两周'))[1]['marks']), 1)
        eid = self.req('/api/experts/suggest', {})[1]['experts'][0]['id']
        self.req('/api/experts/%d/generate' % eid, {}); self.wait_expert(eid, ('ready',))
        tid = self.req('/api/threads', {'experts': [eid]})[1]['id']
        self.req('/api/threads/%d/ask' % tid, {'question': '怎么办', 'marks': [mid]}); self.wait_ask(tid)
        self.assertIn('我也只有两周', Fake.seen[-1])
        self.assertEqual(self.req('/api/marks/%d' % mid, method='DELETE')[0], 200)
        self.assertEqual(self.req('/api/marks?q=' + urllib.request.quote('两周'))[1]['marks'], [])

    def test_graph_filters_and_expert_scope(self):
        sid = self.full_flow()
        g = self.req('/api/graph')[1]
        self.assertGreater(len(g['nodes']), 0); self.assertEqual(g['topics'][0]['name'], '决策')
        self.assertEqual(self.req('/api/graph?kind=' + urllib.request.quote('原话'))[1]['nodes'], [])
        self.assertEqual(self.req('/api/graph?q=' + urllib.request.quote('没有这个词'))[1]['nodes'], [])
        eid = self.req('/api/experts/suggest', {})[1]['experts'][0]['id']
        gf = self.req('/api/graph?expert=%d' % eid)[1]
        self.assertEqual(gf['focus']['name'], '决策专家'); self.assertTrue(all(n['in_scope'] for n in gf['nodes']))

    def test_merge_split_via_api(self):
        sid = self.full_flow()
        ns = graph.live_nodes(sid)
        keep, drop = ns[0]['id'], ns[1]['id']
        graph.merge_nodes(keep, drop)
        n = self.req('/api/nodes/%d' % keep)[1]
        self.assertEqual([m['id'] for m in n['merged_from']], [drop])
        self.assertEqual(self.req('/api/nodes/%d/split' % keep, {})[0], 200)
        self.assertEqual(self.req('/api/nodes/%d' % keep)[1]['merged_from'], [])

    def test_outputs_flow(self):
        sid = self.full_flow()
        c, j = self.req('/api/outputs', {'kind': 'skill', 'title': '决策复盘', 'sources': [sid]})
        self.assertEqual(c, 200, j)
        end = time.time() + 20
        while time.time() < end:
            jobs.wait('output', j['id'], 1)
            o = self.req('/api/outputs/%d' % j['id'])[1]
            if o['status'] in ('done', 'failed'):
                break
        self.assertEqual(o['status'], 'done'); self.assertIn('第 1 章', o['body'])
        self.assertEqual(self.req('/api/outputs', {'kind': 'skill', 'title': ' ', 'sources': [sid]})[0], 400)
        self.assertEqual(self.req('/api/outputs/%d' % j['id'], method='DELETE')[0], 200)


class TestEdgeCases(Base):
    def test_txt_title_comes_from_user_filename_not_temp_file(self):
        c, j = self.upload('判断的边界.txt', TXT)
        self.assertEqual(c, 200, j)
        self.assertEqual(j['title'], '判断的边界')
        self.assertEqual(self.req('/api/sources/%d' % j['id'])[1]['source']['title'], '判断的边界')

    def test_no_model_import_waits_then_starts_when_model_added(self):
        c, j = self.upload('书.txt', TXT)
        self.assertEqual(c, 200); sid = j['id']
        self.assertTrue(j['waiting_model'])
        self.assertEqual(self.req('/api/sources/%d' % sid)[1]['source']['status'], 'waiting_model')
        self.assertEqual(self.req('/api/sources/start', {})[0], 400, '没有模型时点开始处理要提示先接入')
        self.add_model()
        self.assertEqual(self.req('/api/sources/start', {})[1]['started'], 1)
        self.assertEqual(self.wait_source(sid)['status'], 'done')

    def test_duplicate_upload_and_deleted_duplicate(self):
        self.add_model()
        a = self.upload('书.txt', TXT)[1]; self.wait_source(a['id'])
        b = self.upload('改名后的书.txt', TXT)[1]
        self.assertTrue(b['duplicate']); self.assertEqual(b['id'], a['id']); self.assertIn('已在资料库', b['message'])
        self.assertEqual(len(Fake.seen) > 0, True)
        n = len(Fake.seen)
        self.upload('第三次.txt', TXT)
        self.assertEqual(len(Fake.seen), n, '重复导入不再调用模型，不花钱')
        self.req('/api/sources/%d' % a['id'], method='DELETE')
        self.assertIn('已删除', self.upload('又一次.txt', TXT)[1]['message'])

    def test_unsupported_and_broken_files_are_clear(self):
        c, j = self.upload('图.png', b'x')
        self.assertEqual(c, 400); self.assertIn('暂不支持', j['error'])
        c, j = self.upload('坏.epub', b'not a zip')
        self.assertEqual(c, 200); self.assertTrue(j['failed']); self.assertIn('损坏', j['message'])
        st = self.req('/api/state')[1]['sources'][0]
        self.assertEqual((st['status'], st['permanent']), ('failed', True))
        c, j = self.req('/api/sources/%d/retry' % st['id'], {})
        self.assertEqual(c, 400, '永久失败的重试没有用，要直说')
        self.assertEqual(self.req('/api/sources/%d/remove' % st['id'], {})[0], 200)
        self.assertEqual(self.req('/api/state')[1]['sources'], [])

    def test_upload_without_filename_extension_or_empty(self):
        self.assertEqual(self.upload('无扩展名', b'abc')[0], 400)
        c, j = self.req('/api/import/file', method='POST', raw=b'', headers={'X-Filename': 'a.txt', 'Content-Type': 'application/octet-stream'})
        self.assertEqual(c, 400)

    def test_paste_text_import(self):
        self.add_model()
        self.assertEqual(self.req('/api/import/text', {'text': '太短'})[0], 400)
        j = self.req('/api/import/text', {'title': '某篇文章', 'text': TXT})[1]
        self.assertEqual(self.wait_source(j['id'])['status'], 'done')
        self.assertTrue(self.req('/api/import/text', {'title': '某篇文章', 'text': TXT})[1]['duplicate'])

    def test_model_down_marks_failed_with_reason_then_retry_succeeds(self):
        self.add_model()
        Fake.mode = 'down'
        j = self.upload('书.txt', TXT)[1]
        s = self.wait_source(j['id'])
        self.assertEqual(s['status'], 'failed'); self.assertTrue(s['err'])
        Fake.mode = 'ok'
        self.assertEqual(self.req('/api/sources/%d/retry' % j['id'], {})[1]['started'], True)
        self.assertEqual(self.wait_source(j['id'])['status'], 'done')

    def test_edit_source_and_validation(self):
        self.add_model()
        sid = self.upload('书.txt', TXT)[1]['id']; self.wait_source(sid)
        self.assertEqual(self.req('/api/sources/%d/edit' % sid, {'title': '新名', 'author': ' '})[0], 400)
        self.req('/api/sources/%d/edit' % sid, {'title': '新名', 'author': '周岚'})
        self.assertEqual(self.req('/api/sources/%d' % sid)[1]['source']['author'], '周岚')
        self.assertTrue(all(n['author'] == '周岚' for n in graph.live_nodes(sid)), '改作者后节点标签跟着变')

    def test_expert_rename_validation_and_cannot_generate_wrong_state(self):
        sid = self.add_model() and self.upload('书.txt', TXT)[1]['id']; self.wait_source(sid)
        eid = self.req('/api/experts/suggest', {})[1]['experts'][0]['id']
        self.assertEqual(self.req('/api/experts/%d/rename' % eid, {'name': ' '})[0], 400)
        self.assertEqual(self.req('/api/experts/%d/rename' % eid, {'name': '决策顾问'})[0], 200)
        self.assertEqual(self.req('/api/experts/%d/evolve' % eid, {})[0], 400, '没生成的不能进化')
        self.req('/api/experts/%d/generate' % eid, {}); self.wait_expert(eid, ('ready',))
        self.assertEqual(self.req('/api/experts/%d/generate' % eid, {})[0], 400, '已生成的不能再生成')
        self.assertEqual(self.req('/api/experts/999')[0], 404)

    def test_generate_without_model_says_so(self):
        db.run("insert into experts(name,kind,status,topics,created,updated) values('决策专家','领域','suggested','[\"决策\"]',1,1)")
        c, j = self.req('/api/experts/1/generate', {})
        self.assertEqual(c, 400); self.assertIn('接入模型', j['error'])

    def test_ask_validation_and_busy(self):
        self.add_model()
        tid = self.req('/api/threads', {})[1]['id']
        self.assertEqual(self.req('/api/threads/%d/ask' % tid, {'question': ' '})[0], 400)
        c, j = self.req('/api/threads/%d/ask' % tid, {'question': '问题'})
        self.assertEqual(c, 200)          # 后台线程里会因为没选专家而记一条错误，不会让线程悄悄死掉
        th = self.wait_ask(tid)
        self.assertTrue(any(m['status'] == 'error' for m in th['messages']))
        self.assertEqual(self.req('/api/threads/999')[0], 404)

    def test_thread_management(self):
        tid = self.req('/api/threads', {})[1]['id']
        self.assertEqual(self.req('/api/threads/%d/rename' % tid, {'title': ' '})[0], 400)
        self.assertEqual(self.req('/api/threads/%d/rename' % tid, {'title': '改名'})[0], 200)
        self.assertEqual(self.req('/api/threads')[1]['threads'][0]['title'], '改名')
        self.assertEqual(self.req('/api/threads/%d/model' % tid, {'model': 'nope:x'})[0], 400)
        self.req('/api/threads/%d' % tid, method='DELETE')
        self.assertEqual(self.req('/api/threads')[1]['threads'], [])
        self.assertEqual(self.req('/api/threads/%d' % tid)[0], 404)

    def test_provider_edit_delete_and_models_listing(self):
        pid = self.add_model()
        st = self.req('/api/state')[1]
        self.assertTrue(st['has_model']); self.assertEqual(st['models'][0]['id'], pid + ':m')
        c, j = self.req('/api/providers/%s' % pid, {'name': '改名后', 'provider': 'openai', 'base_url': self.base, 'models_text': 'm\nn', 'api_key': ''})
        self.assertEqual(c, 200, j)       # 失败时把服务返回的具体原因带出来，别只看到 400
        self.assertEqual(len(self.req('/api/state')[1]['models']), 2)
        self.assertEqual(self.req('/api/providers/%s' % pid, method='DELETE')[0], 200)
        self.assertFalse(self.req('/api/state')[1]['has_model'])

    def test_usage_filters_and_csv_over_http(self):
        self.add_model(); sid = self.upload('书.txt', TXT)[1]['id']; self.wait_source(sid)
        self.assertIn('蒸馏', self.req('/api/usage?range=today')[1]['by_task'])
        self.assertEqual(self.req('/api/usage?task=' + urllib.request.quote('对话'))[1]['by_task'], {})
        c, data = self.req('/api/usage.csv?range=7')
        self.assertEqual(c, 200); self.assertIn('蒸馏'.encode(), data)

    def test_tasks_endpoint_and_restart_recovery(self):
        sid = graph.add_source({'title': '甲', 'author': '', 'chapters': [{'n': 1, 'title': '章', 'paras': ['一段足够长的文字内容。']}]}, 'z')[0]
        graph.set_source(sid, status='processing', step='提炼', progress=40)
        db.run("insert into experts(name,kind,status,prev_status,created,updated) values('历史专家','领域','generating','',1,1)")
        self.assertEqual(len(self.req('/api/tasks')[1]['tasks']), 2)
        self.assertEqual(jobs.recover_after_restart(), 2)
        self.assertEqual(self.req('/api/tasks')[1]['tasks'], [], '重启后不会永远卡在处理中')
        self.assertEqual(graph.get_source(sid)['step'], '已停止，可继续')

    def test_restore_rejects_garbage_without_touching_data(self):
        self.add_model(); sid = self.upload('书.txt', TXT)[1]['id']; self.wait_source(sid)
        c, j = self.req('/api/restore', method='POST', raw=b'garbage', headers={'Content-Type': 'application/zip'})
        self.assertEqual(c, 400)
        self.assertEqual(len(self.req('/api/state')[1]['sources']), 1)

    def test_folder_endpoint_and_assets_path_traversal_blocked(self):
        self.assertIn('数据 文件夹', self.req('/api/folder')[1]['path'])
        os.makedirs(os.path.join(app.WEB, 'assets'), exist_ok=True)
        self.assertEqual(self.req('/assets/../server/app.py')[0], 404)
        self.assertEqual(self.req('/assets/%2e%2e/server/app.py')[0], 404)

    def test_error_messages_never_leak_paths_or_traces(self):
        for path in ('/api/sources/999', '/api/nodes/999', '/api/experts/999', '/api/outputs/999'):
            c, j = self.req(path)
            self.assertEqual(c, 404)
            self.assertNotIn('/sessions', json.dumps(j, ensure_ascii=False)); self.assertNotIn('Traceback', json.dumps(j))


if __name__ == '__main__':
    unittest.main()
