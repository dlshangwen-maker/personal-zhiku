"""对话的测试：三类标注的诚实性、每位专家只用自己范围内的节点、共同讨论、笔记、出错重试。"""
import os, sys, json, re, tempfile, shutil, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
os.environ['ZHIKU_NO_KEYRING'] = '1'
os.environ['ZHIKU_RETRY_WAIT'] = '0'
import db, graph, experts, model, chat


class Fake(BaseHTTPRequestHandler):
    handler = None
    seen = []

    def log_message(self, *a): pass

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n))
        prompt = body['messages'][1]['content']
        Fake.seen.append(prompt)
        try:
            text = Fake.handler(prompt)
        except RuntimeError:
            self.send_response(500); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}'); return
        data = json.dumps({'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 10, 'completion_tokens': 5}}).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)


def honest(prompt):
    ids = [int(x) for x in re.findall(r'^\[(\d+)\]', prompt, re.M)]
    return json.dumps({'points': [{'text': '先看决定能否撤回', 'kind': '原文', 'refs': ids[:1]}, {'text': '两周的投入要先算损失', 'kind': '推断', 'refs': ids[:2]}]}, ensure_ascii=False)


def book(n=40):
    return {'title': '书', 'author': '林远', 'chapters': [{'n': 1, 'title': '章', 'paras': ['第 %d 段的内容足够长一些。' % i for i in range(1, n + 1)]}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['ZHIKU_DATA'] = os.path.join(self.tmp, '数据')
        Fake.handler, Fake.seen = staticmethod(honest), []
        self.fake = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.cfg = {'provider': 'openai', 'base_url': 'http://127.0.0.1:%d' % self.fake.server_address[1], 'model': 'm', 'api_key': 'k',
                    'timeout': 10, 'max_tokens': 1000, 'thinking': ''}
        self._orig = model._cfg
        model._cfg = lambda: dict(self.cfg)
        self.sid = graph.add_source(book(), 'a')[0]
        # 两个主题、两位专家：决策（8 个节点）和取舍（8 个节点）
        graph.add_nodes(self.sid, [{'kind': '观点', 'text': '决策观点%d' % i, 'author': '林远', 'ch': 1, 'p': i, 'topic': '决策'} for i in range(1, 9)])
        graph.add_nodes(self.sid, [{'kind': '观点', 'text': '取舍观点%d' % i, 'author': '林远', 'ch': 1, 'p': 10 + i, 'topic': '取舍'} for i in range(1, 9)])
        self.ids = experts.suggest()
        Fake.handler = staticmethod(lambda p: json.dumps({'framework': [], 'thinking': [], 'boundary': '', 'tagline': ''}))
        for i in self.ids:
            experts.generate(i, cfg=self.cfg)
        Fake.handler, Fake.seen = staticmethod(honest), []
        db.run('delete from model_calls')     # 准备阶段生成专家的记账不算，断言只看被测的那次提问

    def tearDown(self):
        model._cfg = self._orig
        self.fake.shutdown(); self.fake.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def thread(self, which=(0,)):
        t = chat.new_thread()
        chat.set_experts(t, [self.ids[i] for i in which])
        return t


class TestCleanPoints(unittest.TestCase):
    allowed = {1: '原文明说', 2: '据此推断', 3: '原文明说'}

    def test_ref_to_nonexistent_node_demotes_to_no_basis(self):
        pts = chat.clean_points({'points': [{'text': '甲', 'kind': '原文', 'refs': [999]}]}, self.allowed)
        self.assertEqual((pts[0]['kind'], pts[0]['refs']), ('无依据', []))

    def test_ref_outside_experts_scope_removed(self):
        pts = chat.clean_points({'points': [{'text': '甲', 'kind': '原文', 'refs': [1, 777]}]}, self.allowed)
        self.assertEqual(pts[0]['refs'], [1])

    def test_quote_citing_only_inferred_node_demoted_to_inference(self):
        pts = chat.clean_points({'points': [{'text': '甲', 'kind': '原文', 'refs': [2]}]}, self.allowed)
        self.assertEqual(pts[0]['kind'], '推断')

    def test_no_basis_has_no_refs(self):
        pts = chat.clean_points({'points': [{'text': '资料里没有谈到这个', 'kind': '无依据', 'refs': [1]}]}, self.allowed)
        self.assertEqual(pts[0]['refs'], [])

    def test_note_must_reference_attached_note(self):
        ok = chat.clean_points({'points': [{'text': '你写到…', 'kind': '笔记', 'note': 5}]}, self.allowed, {5})
        bad = chat.clean_points({'points': [{'text': '你写到…', 'kind': '笔记', 'note': 6}]}, self.allowed, {5})
        self.assertEqual(ok[0]['kind'], '笔记'); self.assertEqual(bad[0]['kind'], '无依据')

    def test_garbage_gives_honest_default(self):
        for raw in ({}, {'points': None}, {'points': [1, None, {'text': ''}]}, 'x', None):
            pts = chat.clean_points(raw, self.allowed)
            self.assertEqual(pts, [{'text': '资料里没有谈到这个', 'kind': '无依据', 'refs': []}])

    def test_unknown_kind_becomes_inference_not_quote(self):
        pts = chat.clean_points({'points': [{'text': '甲', 'kind': '胡写', 'refs': [1]}]}, self.allowed)
        self.assertEqual(pts[0]['kind'], '推断')


class TestAsk(Base):
    def test_expert_only_sees_own_nodes(self):
        t = self.thread((0,))
        chat.ask(t, '怎么办？', cfg=self.cfg)
        prompt = Fake.seen[-1]
        own = experts.get(self.ids[0])['topics'][0]
        other = '取舍' if own == '决策' else '决策'
        self.assertIn(own + '观点', prompt); self.assertNotIn(other + '观点', prompt)

    def test_refs_outside_scope_are_stripped_end_to_end(self):
        other_ids = [n['id'] for n in graph.live_nodes() if n['topic'] == ('取舍' if experts.get(self.ids[0])['topics'][0] == '决策' else '决策')]
        Fake.handler = staticmethod(lambda p: json.dumps({'points': [{'text': '偷看了别人的节点', 'kind': '原文', 'refs': other_ids[:2]}]}, ensure_ascii=False))
        t = self.thread((0,))
        chat.ask(t, '怎么办？', cfg=self.cfg)
        m = chat.get_thread(t)['messages'][-1]
        self.assertEqual(m['parts'][0]['kind'], '无依据', '引用了范围外的节点，等于没依据')

    def test_group_discussion_each_expert_answers_and_later_sees_earlier(self):
        t = self.thread((0, 1))
        made = chat.ask(t, '怎么办？', cfg=self.cfg)
        self.assertEqual(len(made), 2); self.assertEqual(len(Fake.seen), 2)
        self.assertNotIn('前面的专家已经这样回答', Fake.seen[0])
        self.assertIn('前面的专家已经这样回答', Fake.seen[1]); self.assertIn('先看决定能否撤回', Fake.seen[1])
        msgs = chat.get_thread(t)['messages']
        self.assertEqual([m['role'] for m in msgs], ['me', 'ex', 'ex'])
        self.assertEqual(db.rows("select task from model_calls")[0]['task'], '圆桌')

    def test_single_expert_logged_as_dialog(self):
        t = self.thread((0,))
        chat.ask(t, '怎么办？', cfg=self.cfg)
        self.assertEqual(db.rows("select task,obj from model_calls")[0]['task'], '对话')

    def test_stop_keeps_finished_answers(self):
        t = self.thread((0, 1))
        calls = {'n': 0}
        def stop():
            calls['n'] += 1
            return calls['n'] > 1
        made = chat.ask(t, '怎么办？', cfg=self.cfg, stop=stop)
        self.assertEqual(len(made), 1)
        self.assertEqual(chat.get_thread(t)['messages'][-1]['status'], 'done')

    def test_error_marks_message_and_others_continue_and_retry_works(self):
        state = {'n': 0}
        def flaky(p):
            state['n'] += 1
            if state['n'] <= 2:
                raise RuntimeError('boom')
            return honest(p)
        Fake.handler = staticmethod(flaky)
        t = self.thread((0, 1))
        chat.ask(t, '怎么办？', cfg=self.cfg)
        msgs = chat.get_thread(t)['messages']
        self.assertEqual([m['status'] for m in msgs[1:]], ['error', 'done'])
        self.assertTrue(msgs[1]['err'])
        chat.retry(msgs[1]['id'], cfg=self.cfg)
        self.assertEqual(chat.get_thread(t)['messages'][1]['status'], 'done')
        with self.assertRaises(ValueError):
            chat.retry(msgs[2]['id'], cfg=self.cfg)

    def test_empty_question_and_no_expert_rejected(self):
        t = self.thread((0,))
        with self.assertRaises(ValueError): chat.ask(t, '   ', cfg=self.cfg)
        t2 = chat.new_thread()
        with self.assertRaises(ValueError) as cm: chat.ask(t2, '问题', cfg=self.cfg)
        self.assertIn('选一位', str(cm.exception))

    def test_only_ready_experts_can_be_seated(self):
        s2 = graph.add_source(book(), 'b')[0]
        graph.add_nodes(s2, [{'kind': '观点', 'text': '风险观点%d' % i, 'author': '周岚', 'ch': 1, 'p': i, 'topic': '风险'} for i in range(1, 9)])
        new = experts.suggest()[0]                      # 可生成，还没生成
        t = chat.new_thread()
        self.assertEqual(chat.set_experts(t, [new, self.ids[0]]), [self.ids[0]])
        experts.soft_delete(self.ids[0])
        self.assertEqual(chat.set_experts(t, [self.ids[0]]), [], '已删除的专家不能入席')

    def test_title_from_first_question_and_rename_delete(self):
        t = self.thread((0,))
        chat.ask(t, '这是一个很长很长很长很长很长很长的问题吗', cfg=self.cfg)
        self.assertTrue(chat.get_thread(t)['title'].endswith('…'))
        chat.rename_thread(t, '换个名')
        self.assertEqual(chat.get_thread(t)['title'], '换个名')
        with self.assertRaises(ValueError): chat.rename_thread(t, '  ')
        chat.delete_thread(t)
        self.assertEqual([x['id'] for x in chat.list_threads()], [])

    def test_attached_note_goes_to_prompt_and_marked_as_not_expert_basis(self):
        mid = db.run("insert into marks(source,ch,p,kind,quote,note,t) values(?,?,?,?,?,?,?)", (self.sid, 1, 1, '想法', '一句', '我的项目也只有两周', 1))
        Fake.handler = staticmethod(lambda p: json.dumps({'points': [{'text': '你写到你的项目只有两周', 'kind': '笔记', 'note': mid}, {'text': '先看能否撤回', 'kind': '推断', 'refs': [int(re.findall(r'^\[(\d+)\]', p, re.M)[0])]}]}, ensure_ascii=False))
        t = self.thread((0,))
        chat.ask(t, '怎么办？', attach_marks=[mid], cfg=self.cfg)
        self.assertIn('我的项目也只有两周', Fake.seen[-1]); self.assertIn('不是你的依据', Fake.seen[-1])
        parts = chat.get_thread(t)['messages'][-1]['parts']
        self.assertEqual([p['kind'] for p in parts], ['笔记', '推断'])
        self.assertEqual(parts[0]['refs'], [], '笔记不冒充专家的依据')

    def test_usage_logged_per_expert(self):
        t = self.thread((0, 1))
        chat.ask(t, '怎么办？', cfg=self.cfg)
        self.assertEqual(len(db.rows("select * from model_calls where task='圆桌'")), 2)

    def test_node_source_returns_original_text_and_hides_after_delete(self):
        n = graph.live_nodes()[0]
        s = chat.node_source(n['id'])
        self.assertEqual(s['quote'], '第 %d 段的内容足够长一些。' % n['p']); self.assertEqual(s['source_title'], '书')
        graph.delete_source(self.sid)
        s2 = chat.node_source(n['id'])
        self.assertTrue(s2['source_deleted']); self.assertIsNone(s2['quote'])

    def test_many_nodes_are_capped(self):
        s = graph.add_source(book(300), 'big')[0]
        graph.add_nodes(s, [{'kind': '观点', 'text': '大主题观点%d' % i, 'author': '周岚', 'ch': 1, 'p': i, 'topic': '大主题'} for i in range(1, 201)])
        eid = experts.suggest()[0]
        experts.generate(eid, cfg=self.cfg)
        e = experts.get(eid)
        self.assertLessEqual(len(chat.relevant_nodes(e, '问题')), chat.MAX_NODES)


if __name__ == '__main__':
    unittest.main()
