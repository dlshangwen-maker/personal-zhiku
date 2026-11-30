"""专家的测试：建议、能力维度的计算规则、生成、进化、软删除。用假模型接口。"""
import os, sys, json, tempfile, shutil, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
os.environ['ZHIKU_NO_KEYRING'] = '1'
os.environ['ZHIKU_RETRY_WAIT'] = '0'
import db, graph, experts, model


class Fake(BaseHTTPRequestHandler):
    handler = None
    seen = []

    def log_message(self, *a): pass

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n))
        prompt = body['messages'][1]['content']
        Fake.seen.append(prompt)
        text = Fake.handler(prompt)
        data = json.dumps({'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 10, 'completion_tokens': 5}}).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)


def profile_handler(prompt):
    import re
    ids = [int(x) for x in re.findall(r'^\[(\d+)\]', prompt, re.M)]
    return json.dumps({'framework': [{'text': '关心信息不足时如何行动', 'basis': '原文明说', 'refs': ids[:2]},
                                     {'text': '编出来的、引用了不存在节点的一条', 'basis': '原文明说', 'refs': [999999]},
                                     {'text': '没有任何引用的一条', 'basis': '原文明说', 'refs': []}],
                       'thinking': [{'text': '先判断能否撤回', 'basis': '据此推断', 'refs': ids[:1]}],
                       'boundary': '谈过决策时机；没有谈到融资。', 'tagline': '在不确定中做可复盘的判断'}, ensure_ascii=False)


def book(title, author, n_paras):
    return {'title': title, 'author': author, 'chapters': [{'n': 1, 'title': '章', 'paras': ['第 %d 段的内容足够长一些。' % i for i in range(1, n_paras + 1)]}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['ZHIKU_DATA'] = os.path.join(self.tmp, '数据')
        Fake.handler, Fake.seen = staticmethod(profile_handler), []
        self.fake = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.cfg = {'provider': 'openai', 'base_url': 'http://127.0.0.1:%d' % self.fake.server_address[1], 'model': 'm', 'api_key': 'k',
                    'timeout': 10, 'max_tokens': 1000, 'thinking': ''}
        # 模型调用层默认读设置；这里统一用假配置
        self._orig = model._cfg
        model._cfg = lambda: dict(self.cfg)

    def tearDown(self):
        model._cfg = self._orig
        self.fake.shutdown(); self.fake.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fill(self, sid, topic, n, author='林远', start=1, kind='观点'):
        graph.add_nodes(sid, [{'kind': kind, 'text': '%s的节点%d' % (topic, i), 'author': author, 'ch': 1, 'p': i, 'topic': topic} for i in range(start, start + n)])


class TestDimensions(Base):
    def test_levels_follow_rule(self):
        for c, want in {0: 0, 1: 0, 2: 1, 3: 1, 4: 2, 6: 2, 7: 3, 10: 3, 11: 4, 20: 4, 21: 5, 99: 5}.items():
            self.assertEqual(experts.level_of(c), want, c)

    def test_same_paragraph_counts_once(self):
        sid = graph.add_source(book('甲', '林远', 5), 'a')[0]
        graph.add_nodes(sid, [{'kind': '观点', 'text': '同一段里的三个节点%d' % i, 'author': '林远', 'ch': 1, 'p': 1, 'topic': '决策'} for i in range(3)])
        d = experts.compute_dims(graph.live_nodes())
        self.assertEqual(d[0]['quote_count'], 1, '同一段只算 1 处')
        self.assertEqual(d[0]['level'], 0)

    def test_distinct_paragraphs_and_sources_each_count(self):
        s1 = graph.add_source(book('甲', '林远', 5), 'a')[0]
        s2 = graph.add_source(book('乙', '周岚', 5), 'b')[0]
        self.fill(s1, '决策', 3, '林远'); self.fill(s2, '决策', 3, '周岚')
        d = experts.compute_dims(graph.live_nodes())
        self.assertEqual((d[0]['quote_count'], d[0]['author_count']), (6, 2), '不同资料的相同段号是不同出处')

    def test_top_three_by_count_and_no_padding(self):
        s = graph.add_source(book('甲', '林远', 30), 'a')[0]
        self.fill(s, '决策', 8); self.fill(s, '取舍', 5, start=9); self.fill(s, '风险', 3, start=14); self.fill(s, '时间', 1, start=17)
        d = experts.compute_dims(graph.live_nodes())
        self.assertEqual([x['name'] for x in d], ['决策', '取舍', '风险'])
        s2 = graph.add_source(book('乙', '周岚', 6), 'b')[0]
        self.fill(s2, '只有一个主题', 2)
        d2 = experts.compute_dims(experts.nodes_for(['只有一个主题']))
        self.assertEqual(len(d2), 1, '主题不足 3 个就只给实际有的，不凑数')

    def test_quote_count_independent_of_edges(self):
        s = graph.add_source(book('甲', '林远', 5), 'a')[0]
        a, b = graph.add_nodes(s, [{'kind': '观点', 'text': 'x', 'author': '林远', 'ch': 1, 'p': 1, 'topic': '决策'},
                                   {'kind': '观点', 'text': 'y', 'author': '林远', 'ch': 1, 'p': 2, 'topic': '决策'}])
        for rel in ('支持', '说明', '依赖'):
            graph.add_edge(a, b, rel)
        self.assertEqual(experts.compute_dims(graph.live_nodes())[0]['quote_count'], 2)

    def test_merged_nodes_not_double_counted(self):
        s = graph.add_source(book('甲', '林远', 5), 'a')[0]
        a, b = graph.add_nodes(s, [{'kind': '观点', 'text': 'x', 'author': '林远', 'ch': 1, 'p': 1, 'topic': '决策'},
                                   {'kind': '观点', 'text': 'x', 'author': '林远', 'ch': 1, 'p': 2, 'topic': '决策'}])
        graph.merge_nodes(a, b)
        self.assertEqual(experts.compute_dims(graph.live_nodes())[0]['quote_count'], 1, '被合并掉的不再单独计数')


class TestSuggest(Base):
    def test_only_topics_with_enough_nodes_and_not_twice(self):
        s = graph.add_source(book('甲', '林远', 30), 'a')[0]
        self.fill(s, '决策', 8); self.fill(s, '风险', 2, start=9)
        made = experts.suggest()
        self.assertEqual(len(made), 1)
        self.assertEqual(experts.get(made[0])['name'], '决策专家')
        self.assertEqual(experts.suggest(), [], '已经有的不重复建议')

    def test_single_author_marked_limited(self):
        s = graph.add_source(book('甲', '林远', 30), 'a')[0]
        self.fill(s, '决策', 8)
        e = experts.get(experts.suggest()[0])
        self.assertTrue(e['limited']); self.assertEqual(e['author_count'], 1)

    def test_deleted_source_nodes_not_suggested(self):
        s = graph.add_source(book('甲', '林远', 30), 'a')[0]
        self.fill(s, '决策', 8)
        graph.delete_source(s)
        self.assertEqual(experts.suggest(), [])

    def test_default_avatar_is_first_char_and_follows_rename(self):
        s = graph.add_source(book('甲', '林远', 30), 'a')[0]
        self.fill(s, '决策', 8)
        eid = experts.suggest()[0]
        self.assertEqual(experts.get(eid)['avatar_char'], '决')
        experts.rename(eid, '产品顾问')
        self.assertEqual(experts.get(eid)['avatar_char'], '产')


class TestGenerate(Base):
    def make(self):
        s = graph.add_source(book('甲', '林远', 30), 'a')[0]
        self.fill(s, '决策', 8)
        return s, experts.suggest()[0]

    def test_generate_cleans_profile_of_invented_refs(self):
        s, eid = self.make()
        e = experts.generate(eid, cfg=self.cfg)
        self.assertEqual(e['status'], 'ready')
        texts = [i['text'] for i in e['profile']['framework']]
        self.assertEqual(texts, ['关心信息不足时如何行动'], '引用了不存在节点的、没有引用的，都被丢掉')
        valid = {n['id'] for n in graph.live_nodes()}
        for i in e['profile']['framework'] + e['profile']['thinking']:
            self.assertTrue(set(i['refs']) <= valid)
        self.assertEqual(e['tagline'], '在不确定中做可复盘的判断')
        self.assertEqual(len(e['dims']), 1)

    def test_usage_logged_with_expert_name(self):
        s, eid = self.make()
        experts.generate(eid, cfg=self.cfg)
        r = db.rows("select task,obj from model_calls")
        self.assertEqual((r[0]['task'], r[0]['obj']), ('生成专家', '决策专家'))

    def test_model_failure_restores_status(self):
        s, eid = self.make()
        Fake.handler = staticmethod(lambda p: '不是 JSON')
        with self.assertRaises(Exception):
            experts.generate(eid, cfg=self.cfg)
        self.assertEqual(experts.get(eid)['status'], 'suggested', '失败后回到可生成，不卡在"生成中"')

    def test_generate_when_all_sources_deleted_says_so(self):
        s, eid = self.make()
        graph.delete_source(s)
        with self.assertRaises(ValueError) as cm:
            experts.generate(eid, cfg=self.cfg)
        self.assertIn('已被删除', str(cm.exception))
        self.assertEqual(experts.get(eid)['status'], 'suggested')

    def test_cannot_generate_a_deleted_expert(self):
        s, eid = self.make()
        experts.soft_delete(eid)
        with self.assertRaises(ValueError):
            experts.generate(eid, cfg=self.cfg)


class TestEvolveAndDelete(Base):
    def ready(self):
        s = graph.add_source(book('甲', '林远', 40), 'a')[0]
        self.fill(s, '决策', 8)
        eid = experts.suggest()[0]
        experts.generate(eid, cfg=self.cfg)
        return s, eid

    def test_new_material_makes_evolvable_and_evolve_recomputes(self):
        s, eid = self.ready()
        self.assertEqual(experts.mark_evolvable(), 0)
        s2 = graph.add_source(book('乙', '周岚', 40), 'b')[0]
        self.fill(s2, '决策', 5, '周岚')
        self.assertEqual(experts.mark_evolvable(), 1)
        self.assertEqual(experts.get(eid)['status'], 'evolvable')
        self.assertEqual(experts.evolve_preview(eid), {'before': 8, 'after': 13, 'delta': 5})
        e = experts.generate(eid, cfg=self.cfg, evolve=True)
        self.assertEqual((e['status'], e['node_count'], e['author_count']), ('ready', 13, 2))
        self.assertEqual(e['dims'][0]['quote_count'], 13)
        self.assertEqual(db.one('select count(*) n from expert_log where expert=?', (eid,))['n'], 2)

    def test_soft_deleted_source_makes_expert_evolvable(self):
        s, eid = self.ready()
        s2 = graph.add_source(book('乙', '周岚', 40), 'b')[0]
        self.fill(s2, '决策', 5, '周岚'); experts.mark_evolvable(); experts.generate(eid, cfg=self.cfg, evolve=True)
        graph.delete_source(s2)
        self.assertEqual(experts.mark_evolvable(), 1)
        self.assertEqual(experts.evolve_preview(eid)['delta'], -5)

    def test_soft_delete_and_restore_keep_data(self):
        s, eid = self.ready()
        experts.soft_delete(eid)
        self.assertEqual(experts.get(eid)['status'], 'deleted')
        experts.restore(eid)
        e = experts.get(eid)
        self.assertEqual(e['status'], 'ready'); self.assertTrue(e['profile']['framework'])

    def test_deleted_expert_not_suggested_again_and_not_evolvable(self):
        s, eid = self.ready()
        experts.soft_delete(eid)
        self.assertEqual(experts.suggest(), [], '删除期间不再建议')
        s2 = graph.add_source(book('乙', '周岚', 40), 'b')[0]
        self.fill(s2, '决策', 5, '周岚')
        self.assertEqual(experts.mark_evolvable(), 0, '删除期间不提示进化')

    def test_rename_validation(self):
        s, eid = self.ready()
        for bad in ('', '   ', 'x' * 40):
            with self.assertRaises(ValueError):
                experts.rename(eid, bad)

    def test_export_skill_marks_basis_and_not_a_real_person(self):
        s, eid = self.ready()
        t = experts.export_skill(eid)
        self.assertIn('非任何一位本人', t); self.assertIn('原文明说', t); self.assertIn('据此推断', t)

    def test_export_unready_expert_refused(self):
        s = graph.add_source(book('甲', '林远', 40), 'a')[0]
        self.fill(s, '决策', 8)
        with self.assertRaises(ValueError):
            experts.export_skill(experts.suggest()[0])


if __name__ == '__main__':
    unittest.main()
