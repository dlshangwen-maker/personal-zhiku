"""图谱存储与蒸馏流水线的测试。全部用假的模型接口（本机假服务器），不联网，不碰真实数据文件夹。"""
import os, sys, json, tempfile, shutil, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
os.environ['ZHIKU_NO_KEYRING'] = '1'
os.environ['ZHIKU_RETRY_WAIT'] = '0'
import config, db, graph, distill, model, importer


class Fake(BaseHTTPRequestHandler):
    """假的模型接口。handler(prompt) 返回要回给模型调用方的 JSON 文本；每次调用的提示词存进 seen"""
    handler = None
    seen = []
    fail_next = 0

    def log_message(self, *a): pass

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n))
        prompt = body['messages'][1]['content']
        Fake.seen.append(prompt)
        if Fake.fail_next > 0:
            Fake.fail_next -= 1
            self.send_response(401); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')
            return
        text = Fake.handler(prompt)
        data = json.dumps({'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}],
                           'usage': {'prompt_tokens': len(prompt), 'completion_tokens': len(text)}}).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)


def good_handler(prompt):
    """一个"老实"的模型：为提示里出现的每个 N.M 编号的第一段给一个观点，第二段给一个原话（逐字）"""
    import re
    segs = re.findall(r'^(\d+\.\d+)　(.+)$', prompt, re.M)
    nodes, edges = [], []
    for i, (seg, text) in enumerate(segs[:4]):
        if i % 2 == 0:
            nodes.append({'kind': '观点', 'text': '观点：' + text[:12], 'seg': seg, 'basis': '原文明说', 'topic': '决策'})
        else:
            nodes.append({'kind': '原话', 'text': text[:10], 'seg': seg, 'basis': '原文明说', 'topic': '决策'})
    if len(nodes) >= 2:
        edges.append({'a': 1, 'b': 0, 'rel': '说明', 'basis': '原文明说'})
    return json.dumps({'nodes': nodes, 'edges': edges}, ensure_ascii=False)


BOOK = {'title': '判断的边界', 'author': '林远', 'chapters': [
    {'n': 1, 'title': '第一章 缘起', 'paras': ['可以撤回的决定，宜快不宜慢，因为动手本身就是获取信息的办法。' * 3, '损失只要在可承受的范围内，就值得一试，不必等到想清楚。' * 3]},
    {'n': 2, 'title': '第二章 取舍', 'paras': ['得到一样东西就必须放弃另一样，说不用放弃的是还没算清账。' * 3, '先写下这件事究竟要达成什么，再去比较各种方案。' * 3]}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['ZHIKU_DATA'] = os.path.join(self.tmp, '数据 文件夹')
        Fake.handler, Fake.seen, Fake.fail_next = staticmethod(good_handler), [], 0
        self.fake = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.cfg = {'provider': 'openai', 'base_url': 'http://127.0.0.1:%d' % self.fake.server_address[1], 'model': 'm', 'api_key': 'k',
                    'timeout': 10, 'max_tokens': 1000, 'thinking': ''}
        distill.CHUNK_CHARS = 120      # 让测试的小书也切成多块

    def tearDown(self):
        self.fake.shutdown(); self.fake.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def new_source(self, book=BOOK, fp='fp1'):
        return graph.add_source(book, fp)[0]


class TestSources(Base):
    def test_add_and_duplicate(self):
        sid, new, deleted = graph.add_source(BOOK, 'abc')
        self.assertTrue(new)
        sid2, new2, deleted2 = graph.add_source(BOOK, 'abc')
        self.assertEqual((sid2, new2, deleted2), (sid, False, False))
        self.assertEqual(db.one('select count(*) n from segments where source=?', (sid,))['n'], 4)

    def test_duplicate_of_deleted_is_reported(self):
        sid = self.new_source(fp='x')
        graph.delete_source(sid)
        sid2, new, deleted = graph.add_source(BOOK, 'x')
        self.assertEqual((sid2, new, deleted), (sid, False, True))

    def test_soft_delete_hides_nodes_and_restore_brings_back(self):
        sid = self.new_source()
        graph.add_nodes(sid, [{'kind': '观点', 'text': '甲', 'ch': 1, 'p': 1}])
        self.assertEqual(len(graph.live_nodes()), 1)
        graph.delete_source(sid)
        self.assertEqual(len(graph.live_nodes()), 0)
        self.assertEqual(len(graph.list_sources(deleted=True)), 1)
        graph.restore_source(sid)
        self.assertEqual(len(graph.live_nodes()), 1)

    def test_hard_delete_removes_everything(self):
        sid = self.new_source()
        ids = graph.add_nodes(sid, [{'kind': '观点', 'text': '甲', 'ch': 1, 'p': 1}, {'kind': '观点', 'text': '乙', 'ch': 1, 'p': 2}])
        graph.add_edge(ids[0], ids[1], '支持')
        db.run("insert into marks(source,ch,p,kind,quote,t) values(?,?,?,?,?,?)", (sid, 1, 1, '划线', '句', 1))
        graph.delete_source(sid, hard=True)
        for t in ('sources', 'segments', 'nodes', 'edges', 'marks'):
            self.assertEqual(db.one('select count(*) n from %s' % t)['n'], 0, t)


class TestNodes(Base):
    def test_node_without_real_source_is_dropped(self):
        sid = self.new_source()
        ids = graph.add_nodes(sid, [{'kind': '观点', 'text': '有出处', 'ch': 1, 'p': 1},
                                    {'kind': '观点', 'text': '出处不存在', 'ch': 9, 'p': 9},
                                    {'kind': '乱写', 'text': '类型不对', 'ch': 1, 'p': 1},
                                    {'kind': '观点', 'text': '  ', 'ch': 1, 'p': 1}])
        self.assertEqual(len(ids), 1)

    def test_merge_split_keeps_sources(self):
        sid = self.new_source()
        a, b = graph.add_nodes(sid, [{'kind': '观点', 'text': '甲', 'ch': 1, 'p': 1}, {'kind': '观点', 'text': '甲', 'ch': 2, 'p': 1}])
        c, = graph.add_nodes(sid, [{'kind': '观点', 'text': '丙', 'ch': 1, 'p': 2}])
        graph.add_edge(b, c, '支持')
        graph.merge_nodes(a, b)
        live = [n['id'] for n in graph.live_nodes()]
        self.assertIn(a, live); self.assertNotIn(b, live)
        self.assertEqual(len(graph.merged_of(a)), 1)
        self.assertEqual(graph.edges_of(a)[0]['other'], c, '关系改挂到了主节点上')
        graph.split_node(a)
        self.assertIn(b, [n['id'] for n in graph.live_nodes()])

    def test_inferred_edges_hidden_by_default_and_counted(self):
        sid = self.new_source()
        a, b = graph.add_nodes(sid, [{'kind': '观点', 'text': '甲', 'ch': 1, 'p': 1}, {'kind': '观点', 'text': '乙', 'ch': 1, 'p': 2}])
        graph.add_edge(a, b, '反对', basis='据此推断')
        self.assertEqual(len(graph.edges_of(a)), 0)
        self.assertEqual(graph.hidden_inferred_count(a), 1)
        self.assertEqual(len(graph.edges_of(a, show_inferred=True)), 1)

    def test_bad_edges_rejected(self):
        sid = self.new_source()
        a, = graph.add_nodes(sid, [{'kind': '观点', 'text': '甲', 'ch': 1, 'p': 1}])
        self.assertIsNone(graph.add_edge(a, a, '支持'))
        self.assertIsNone(graph.add_edge(a, a + 1, '乱写'))


class TestValidate(Base):
    def chunk(self):
        return [{'ch': 1, 'p': 1, 'text': '可以撤回的决定，宜快不宜慢。'}, {'ch': 1, 'p': 2, 'text': '损失可承受，就值得试。'}]

    def test_quote_must_appear_verbatim_else_downgraded(self):
        raw = {'nodes': [{'kind': '原话', 'text': '可以撤回的决定，宜快不宜慢。', 'seg': '1.1'},
                         {'kind': '原话', 'text': '这是模型自己编的一句话', 'seg': '1.1'}]}
        items, _, rep = distill.validate_chunk_result(raw, self.chunk(), 1)
        self.assertEqual(items[0]['kind'], '原话')
        self.assertEqual((items[1]['kind'], items[1]['basis']), ('观点', '据此推断'))
        self.assertEqual(rep['downgraded'], 1)

    def test_quote_in_wrong_segment_is_downgraded(self):
        raw = {'nodes': [{'kind': '原话', 'text': '损失可承受，就值得试。', 'seg': '1.1'}]}
        items, _, _ = distill.validate_chunk_result(raw, self.chunk(), 1)
        self.assertEqual(items[0]['kind'], '观点')

    def test_whitespace_differences_in_quote_tolerated(self):
        raw = {'nodes': [{'kind': '原话', 'text': '可以撤回的决定， 宜快不宜慢。', 'seg': '1.1'}]}
        items, _, _ = distill.validate_chunk_result(raw, self.chunk(), 1)
        self.assertEqual(items[0]['kind'], '原话')

    def test_node_with_invented_segment_dropped(self):
        raw = {'nodes': [{'kind': '观点', 'text': '甲', 'seg': '7.7'}, {'kind': '观点', 'text': '乙', 'seg': '1.2'}]}
        items, _, rep = distill.validate_chunk_result(raw, self.chunk(), 1)
        self.assertEqual([i['text'] for i in items], ['乙'])
        self.assertEqual(rep['dropped_no_seg'], 1)

    def test_edges_follow_node_indexes_after_drops(self):
        raw = {'nodes': [{'kind': '观点', 'text': '甲', 'seg': '7.7'}, {'kind': '观点', 'text': '乙', 'seg': '1.1'}, {'kind': '观点', 'text': '丙', 'seg': '1.2'}],
               'edges': [{'a': 1, 'b': 2, 'rel': '支持'}, {'a': 0, 'b': 1, 'rel': '支持'}, {'a': 1, 'b': 2, 'rel': '乱写'}]}
        items, edges, _ = distill.validate_chunk_result(raw, self.chunk(), 1)
        self.assertEqual(len(items), 2)
        self.assertEqual(edges, [{'a': 0, 'b': 1, 'rel': '支持', 'basis': '原文明说', 'why': '', 'why_basis': ''}])

    def test_evolution_reason_needs_basis_type(self):
        raw = {'nodes': [{'kind': '观点', 'text': '甲', 'seg': '1.1'}, {'kind': '观点', 'text': '乙', 'seg': '1.2'}],
               'edges': [{'a': 0, 'b': 1, 'rel': '演变', 'why': '因为后来经历了某事'},
                         {'a': 1, 'b': 0, 'rel': '演变', 'why': '他自己说改主意了', 'why_basis': '他自己说的'}]}
        _, edges, _ = distill.validate_chunk_result(raw, self.chunk(), 1)
        self.assertEqual(edges[0]['why'], '', '没说依据类型的原因不收，不编造')
        self.assertEqual((edges[1]['why'], edges[1]['why_basis']), ('他自己说的改主意了'.replace('的改', '改'), '他自己说的'))

    def test_garbage_shapes_do_not_crash(self):
        for raw in ({}, {'nodes': None}, {'nodes': [1, 'x', None]}, {'nodes': [{'kind': '观点'}], 'edges': ['x', {'a': 'z'}]}):
            distill.validate_chunk_result(raw, self.chunk(), 1)


class TestPrefilterChunk(Base):
    def test_prefilter_drops_noise_but_keeps_text(self):
        segs = [{'ch': 1, 'p': 1, 'text': '目录'}, {'ch': 1, 'p': 2, 'text': 'ISBN 978-7-xxx'}, {'ch': 1, 'p': 3, 'text': '1 2 3 4'},
                {'ch': 1, 'p': 4, 'text': '这是一段正常的正文内容。'}, {'ch': 1, 'p': 5, 'text': '版权页的介绍文字写得很长很长，其实是正文里讲版权制度的一段话，不应被误删，因为它超过了八十个字的限制。' * 2}]
        out = distill.prefilter(segs)
        self.assertEqual([s['p'] for s in out], [4, 5])

    def test_chunks_never_split_a_paragraph_and_cover_all(self):
        segs = [{'ch': 1, 'p': i, 'text': '字' * 50} for i in range(1, 21)]
        chunks = distill.make_chunks(segs)
        flat = [s['p'] for c in chunks for s in c]
        self.assertEqual(flat, list(range(1, 21)))
        self.assertGreater(len(chunks), 1)


class TestPipeline(Base):
    def test_full_run_writes_graph_with_valid_sources(self):
        sid = self.new_source()
        rep = distill.process_source(sid, cfg=self.cfg)
        self.assertEqual(graph.get_source(sid)['status'], 'done')
        ns = graph.live_nodes(sid)
        self.assertGreater(len(ns), 0)
        for n in ns:                                 # 每个节点的出处都真实存在
            self.assertIsNotNone(graph.seg_text(sid, n['ch'], n['p']))
        for n in ns:
            if n['kind'] == '原话':
                self.assertIn(n['text'], graph.seg_text(sid, n['ch'], n['p']))
        self.assertEqual(rep['summary']['nodes'], len(ns))

    def test_usage_recorded_with_object_name(self):
        sid = self.new_source()
        distill.process_source(sid, cfg=self.cfg)
        r = db.rows("select task,obj,usage_known from model_calls")
        self.assertTrue(r and all(x['task'] == '蒸馏' and x['obj'] == '《判断的边界》' and x['usage_known'] == 1 for x in r))

    def test_resume_skips_finished_chunks_and_makes_no_duplicates(self):
        sid = self.new_source()
        calls = {'n': 0}
        def stop_after_first():
            calls['n'] += 1
            return len(Fake.seen) >= 1       # 第一块做完后停
        rep1 = distill.process_source(sid, cfg=self.cfg, should_stop=stop_after_first)
        self.assertTrue(rep1.get('stopped'))
        n1, calls1 = len(graph.live_nodes(sid)), len(Fake.seen)
        rep2 = distill.process_source(sid, cfg=self.cfg)
        self.assertGreater(rep2['skipped'], 0, '已完成的块被跳过')
        self.assertEqual(len(Fake.seen) - calls1, rep2['chunks'] - rep2['skipped'], '只为没做过的块调用模型')
        self.assertGreaterEqual(len(graph.live_nodes(sid)), n1)
        texts = [(n['kind'], n['text'], n['ch'], n['p']) for n in graph.live_nodes(sid)]
        self.assertEqual(len(texts), len(set(texts)), '重跑不产生重复节点')

    def test_api_failure_stops_cleanly_and_can_be_retried(self):
        sid = self.new_source()
        Fake.fail_next = 99
        rep = distill.process_source(sid, cfg=self.cfg)
        s = graph.get_source(sid)
        self.assertEqual(s['status'], 'failed'); self.assertIn('401', s['err'])
        self.assertEqual(len(graph.live_nodes(sid)), 0)
        Fake.fail_next = 0
        distill.process_source(sid, cfg=self.cfg)
        self.assertEqual(graph.get_source(sid)['status'], 'done')

    def test_model_inventing_everything_yields_no_nodes_and_says_so(self):
        Fake.handler = staticmethod(lambda p: json.dumps({'nodes': [{'kind': '观点', 'text': '编的', 'seg': '99.99'}], 'edges': []}))
        sid = self.new_source()
        rep = distill.process_source(sid, cfg=self.cfg)
        self.assertEqual(len(graph.live_nodes(sid)), 0)
        self.assertGreater(rep['dropped'], 0)

    def test_bad_json_from_model_is_reported_not_crashing(self):
        Fake.handler = staticmethod(lambda p: '这不是 JSON')
        sid = self.new_source()
        rep = distill.process_source(sid, cfg=self.cfg)
        self.assertTrue(rep['failed_chunks'])
        self.assertEqual(graph.get_source(sid)['status'], 'failed')

    def test_identical_nodes_merged_conservatively(self):
        sid = self.new_source()
        graph.add_nodes(sid, [{'kind': '观点', 'text': '可撤回的决定应快速做', 'ch': 1, 'p': 1},
                              {'kind': '观点', 'text': '可撤回的决定应快速做。', 'ch': 2, 'p': 1},
                              {'kind': '概念', 'text': '可撤回的决定应快速做', 'ch': 1, 'p': 2},
                              {'kind': '观点', 'text': '损失可承受就值得试', 'ch': 1, 'p': 2}])
        self.assertEqual(distill.merge_pass(sid), 1, '只合并同类、文字几乎一样的；不同类型和不同内容的不合并')
        self.assertEqual(len(graph.live_nodes(sid)), 3)


if __name__ == '__main__':
    unittest.main()
