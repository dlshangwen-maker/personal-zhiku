"""用量、后台任务、备份与恢复、资料生产的测试。"""
import os, sys, json, csv, io, zipfile, tempfile, shutil, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
os.environ['ZHIKU_NO_KEYRING'] = '1'
import config, db, graph, experts, ops, secrets_store


def book(title='书', author='林远', n=10):
    return {'title': title, 'author': author, 'chapters': [{'n': 1, 'title': '章', 'paras': ['第 %d 段的内容足够长一些。' % i for i in range(1, n + 1)]}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['ZHIKU_DATA'] = os.path.join(self.tmp, '数据 文件夹')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, task, obj='', ok=1, known=1, tin=100, tout=20, tc=60, day='2026-11-30'):
        db.run('insert into model_calls(t,day,task,obj,provider,model,ok,ms,tokens_in,tokens_out,tokens_cached,usage_known) values(?,?,?,?,?,?,?,?,?,?,?,?)',
               (1.0, day, task, obj, 'openai', 'm', ok, 1500, tin if known else 0, tout if known else 0, tc if known else 0, known))


class TestUsage(Base):
    def test_unknown_not_counted_as_zero_and_flagged(self):
        self.call('对话', tin=100, tc=60); self.call('对话', known=0)
        r = ops.usage_summary()['by_task']['对话']
        self.assertEqual((r['count'], r['in'], r['cached'], r['unknown']), (2, 100, 60, 1))
        self.assertEqual(r['hit_rate'], 60, '命中率只按"接口返回了用量"的算')

    def test_hit_rate_none_when_no_known_input(self):
        self.call('转写', known=0)
        self.assertIsNone(ops.usage_summary()['by_task']['转写']['hit_rate'])

    def test_filters(self):
        self.call('对话', day='2026-11-20'); self.call('蒸馏', day='2026-11-30')
        s = ops.usage_summary(since_day='2026-11-25')
        self.assertEqual(list(s['by_task']), ['蒸馏'])
        self.assertEqual(len(ops.usage_summary(task='对话')['detail']), 1)

    def test_failed_call_counted_in_total_not_in_ok(self):
        self.call('蒸馏', ok=0); self.call('蒸馏', ok=1)
        r = ops.usage_summary()['by_task']['蒸馏']
        self.assertEqual((r['count'], r['ok']), (2, 1))

    def test_csv_has_unknown_text_and_bom(self):
        self.call('对话', known=0); self.call('对话')
        text = ops.usage_csv(ops.usage_summary()['detail'])
        self.assertTrue(text.startswith('﻿'))
        rows = list(csv.reader(io.StringIO(text.lstrip('﻿'))))
        self.assertIn('未知', [c for r in rows[1:] for c in r])
        self.assertEqual(rows[0][0], '时间')

    def test_no_money_anywhere(self):
        self.call('对话')
        t = ops.usage_csv(ops.usage_summary()['detail'])
        for w in ('元', '¥', '$', '费用', '价格'):
            self.assertNotIn(w, t)


class TestTasks(Base):
    def test_lists_running_and_failed_only(self):
        a = graph.add_source(book('甲'), 'a')[0]; b = graph.add_source(book('乙'), 'b')[0]; c = graph.add_source(book('丙'), 'c')[0]
        graph.set_source(a, status='processing', step='提炼', progress=40)
        graph.set_source(b, status='failed', err='接口不可用')
        graph.set_source(c, status='done')
        t = ops.task_list()
        self.assertEqual(sorted((x['state'], x['label']) for x in t), [('failed', '处理资料 · 乙'), ('running', '处理资料 · 甲')])

    def test_deleted_source_not_listed(self):
        a = graph.add_source(book('甲'), 'a')[0]
        graph.set_source(a, status='processing'); graph.delete_source(a)
        self.assertEqual(ops.task_list(), [])

    def test_experts_generating_listed(self):
        db.run("insert into experts(name,kind,status,progress,created,updated) values('决策专家','领域','generating',58,1,1)")
        db.run("insert into experts(name,kind,status,progress,created,updated) values('历史专家','领域','evolving',20,1,1)")
        labels = sorted(x['label'] for x in ops.task_list())
        self.assertEqual(labels, ['生成专家 · 决策专家', '进化专家 · 历史专家'])


class TestBackup(Base):
    def seed(self):
        sid = graph.add_source(book(), 'a')[0]
        graph.add_nodes(sid, [{'kind': '观点', 'text': '节点', 'ch': 1, 'p': 1, 'topic': '决策'}])
        db.run("insert into marks(source,ch,p,kind,quote,note,t) values(?,?,?,?,?,?,?)", (sid, 1, 1, '想法', '句', '我的想法', 1))
        secrets_store.set_key('sk-TOP-SECRET-1234567890')
        return sid

    def test_backup_contains_no_secrets(self):
        self.seed()
        out = os.path.join(self.tmp, '备份.zip')
        ops.make_backup(out)
        z = zipfile.ZipFile(out)
        self.assertNotIn('secret.key', ' '.join(z.namelist()))
        secret = secrets_store.get_key().encode()
        self.assertTrue(secret, '测试前提：密钥确实已经存进去了')
        for n in z.namelist():
            self.assertNotIn(secret, z.read(n), n)      # 备份里任何一个文件都不能出现密钥
        self.assertIn('zhiku.db', z.namelist())

    def test_restore_roundtrip_keeps_old_data_aside(self):
        sid = self.seed()
        out = os.path.join(self.tmp, '备份.zip')
        ops.make_backup(out)
        graph.delete_source(sid, hard=True)
        self.assertEqual(len(graph.list_sources()), 0)
        keep = ops.restore_backup(out)
        self.assertEqual(len(graph.list_sources()), 1)
        self.assertEqual(db.one('select note from marks')['note'], '我的想法')
        self.assertTrue(os.path.isdir(keep) and os.path.exists(os.path.join(keep, 'zhiku.db')), '旧数据没有删，改名保留')

    def test_backup_contains_no_provider_keys_either(self):
        self.seed()
        pk = 'sk-TOP-SECRET-1234567890-provider'
        secrets_store.set_named('p1', pk)
        self.assertEqual(secrets_store.get_named('p1'), pk, '测试前提：提供商密钥确实存进去了')
        out = os.path.join(self.tmp, 'b.zip'); ops.make_backup(out)
        z = zipfile.ZipFile(out)
        self.assertFalse(any('secret' in n for n in z.namelist()))
        for n in z.namelist():
            self.assertNotIn(pk.encode(), z.read(n), n)      # 备份里任何文件都不能出现提供商密钥
        p2 = os.path.join(self.tmp, 'withkeys.zip')
        with zipfile.ZipFile(p2, 'w') as zz: zz.writestr('zhiku.db', b'x'); zz.writestr('secret.keys', '{}')
        with self.assertRaises(ValueError) as cm: ops.verify_backup(p2)
        self.assertIn('密钥', str(cm.exception))

    def test_restore_does_not_touch_secret(self):
        self.seed()
        out = os.path.join(self.tmp, '备份.zip'); ops.make_backup(out)
        ops.restore_backup(out)
        self.assertEqual(secrets_store.get_key(), 'sk-TOP-SECRET-1234567890')

    def test_bad_backups_rejected_without_changing_anything(self):
        self.seed()
        before = len(graph.list_sources())
        for name, content in (('a.zip', b'not a zip'),):
            p = os.path.join(self.tmp, name)
            with open(p, 'wb') as f:
                f.write(content)
            with self.assertRaises(ValueError): ops.restore_backup(p)
        p = os.path.join(self.tmp, 'nodb.zip')
        with zipfile.ZipFile(p, 'w') as z: z.writestr('x.txt', 'hi')
        with self.assertRaises(ValueError) as cm: ops.restore_backup(p)
        self.assertIn('没有数据库', str(cm.exception))
        p2 = os.path.join(self.tmp, 'baddb.zip')
        with zipfile.ZipFile(p2, 'w') as z: z.writestr('zhiku.db', 'garbage')
        with self.assertRaises(ValueError): ops.restore_backup(p2)
        p3 = os.path.join(self.tmp, 'withkey.zip')
        with zipfile.ZipFile(p3, 'w') as z: z.writestr('zhiku.db', b'x'); z.writestr('secret.key', 'sk-x')
        with self.assertRaises(ValueError) as cm3: ops.restore_backup(p3)
        self.assertIn('密钥', str(cm3.exception))
        self.assertEqual(len(graph.list_sources()), before, '验证失败时数据原样不动')

    def test_backup_with_no_data_dir_says_so(self):
        os.environ['ZHIKU_DATA'] = os.path.join(self.tmp, '不存在的文件夹')
        with self.assertRaises(ValueError):
            ops.make_backup(os.path.join(self.tmp, 'x.zip'))


class TestOutputs(Base):
    def prep(self):
        sid = graph.add_source(book('取舍'), 'a')[0]
        graph.add_nodes(sid, [{'kind': '原话', 'text': '第 2 段的内容足够长一些。', 'author': '周岚', 'ch': 1, 'p': 2, 'topic': '取舍'},
                              {'kind': '观点', 'text': '得到一样必须放弃另一样', 'author': '周岚', 'ch': 1, 'p': 3, 'topic': '取舍'},
                              {'kind': '概念', 'text': '机会成本', 'author': '周岚', 'ch': 1, 'p': 4, 'topic': '取舍'}])
        graph.set_source(sid, status='done')
        return sid

    def test_skill_every_item_has_source_and_verbatim_quote(self):
        sid = self.prep()
        oid = ops.create_output('skill', '决策复盘', [sid])
        body = ops.build_output(oid)
        self.assertIn('第 1 章 · 第 3 段', body)
        self.assertIn('> 第 3 段的内容足够长一些。', body, '摘录是原文逐字，不是模型改写')
        self.assertIn('概括（观点）', body)
        self.assertEqual(db.one('select status from outputs where id=?', (oid,))['status'], 'done')

    def test_cards_all_have_source(self):
        sid = self.prep()
        oid = ops.create_output('cards', '记忆卡', [sid])
        cards = json.loads(ops.build_output(oid))
        self.assertTrue(cards)
        for c in cards:
            self.assertTrue(c['source'] and c['quote'])

    def test_unprocessed_or_deleted_source_rejected(self):
        sid = graph.add_source(book(), 'x')[0]          # 还没处理完
        with self.assertRaises(ValueError): ops.create_output('skill', '名', [sid])
        s2 = self.prep(); graph.delete_source(s2)
        with self.assertRaises(ValueError): ops.create_output('skill', '名', [s2])

    def test_no_nodes_fails_honestly_instead_of_inventing(self):
        sid = graph.add_source(book(), 'e')[0]; graph.set_source(sid, status='done')
        oid = ops.create_output('skill', '空', [sid])
        self.assertIsNone(ops.build_output(oid))
        o = db.one('select * from outputs where id=?', (oid,))
        self.assertEqual(o['status'], 'failed'); self.assertIn('没有生成任何内容', o['err'])

    def test_validation_and_unsupported_kinds(self):
        sid = self.prep()
        with self.assertRaises(ValueError): ops.create_output('skill', '  ', [sid])
        with self.assertRaises(ValueError): ops.create_output('海报', '名', [sid])
        oid = ops.create_output('web', '网页', [sid])
        self.assertIsNone(ops.build_output(oid))
        self.assertEqual(db.one('select status from outputs where id=?', (oid,))['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
