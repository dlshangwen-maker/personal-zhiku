"""模型提供商的测试：校验、多个模型、密钥只在后端、删除。"""
import os, sys, json, tempfile, shutil, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
os.environ['ZHIKU_NO_KEYRING'] = '1'
import config, providers, secrets_store

KEY = 'sk-TOP-SECRET-1234567890'


def form(**kw):
    f = {'name': 'DeepSeek', 'provider': 'openai', 'base_url': 'https://api.deepseek.com', 'api_key': KEY,
         'models_text': 'deepseek-flash | DeepSeek Flash\ndeepseek-v4-pro | DeepSeek Pro', 'timeout': 300, 'max_tokens': 32000, 'thinking': ''}
    f.update(kw)
    return f


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['ZHIKU_DATA'] = os.path.join(self.tmp, '数据')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestProviders(Base):
    def test_parse_models(self):
        self.assertEqual(providers.parse_models('a | 甲\n\n b\na|重复\n c |  '), [{'model': 'a', 'name': '甲'}, {'model': 'b', 'name': 'b'}, {'model': 'c', 'name': 'c'}])
        with self.assertRaises(ValueError): providers.parse_models('\n'.join('m%d' % i for i in range(30)))

    def test_save_one_provider_many_models_and_key_hidden(self):
        pub = providers.save(form())
        self.assertEqual([m['model'] for m in pub['models']], ['deepseek-flash', 'deepseek-v4-pro'])
        self.assertTrue(pub['key_set']); self.assertEqual(pub['key_store'], 'file')
        self.assertNotIn(KEY, json.dumps(providers.list_public()))
        with open(os.path.join(config.data_dir(), 'providers.json'), encoding='utf-8') as f:
            self.assertNotIn(KEY, f.read(), '密钥不进设置文件')

    def test_cfg_for_includes_key_only_for_backend_use(self):
        pid = providers.save(form())['id']
        c = providers.cfg_for(pid + ':deepseek-v4-pro')
        self.assertEqual((c['model'], c['api_key'], c['base_url']), ('deepseek-v4-pro', KEY, 'https://api.deepseek.com'))
        self.assertIsNone(providers.cfg_for(pid + ':不存在的模型'))
        self.assertIsNone(providers.cfg_for('nope:x'))

    def test_edit_keeps_key_when_blank_and_replaces_when_given(self):
        pid = providers.save(form())['id']
        providers.save(form(api_key='', models_text='deepseek-flash'), pid)
        self.assertEqual(providers.cfg_for(pid + ':deepseek-flash')['api_key'], KEY)
        providers.save(form(api_key='新密钥1234'), pid)
        self.assertEqual(providers.cfg_for(pid + ':deepseek-flash')['api_key'], '新密钥1234')
        self.assertEqual(len(providers.load()), 1, '编辑不会新增')

    def test_new_provider_requires_key(self):
        with self.assertRaises(ValueError) as cm: providers.save(form(api_key=''))
        self.assertIn('密钥', str(cm.exception))
        self.assertEqual(providers.load(), [], '校验失败不留半个提供商')

    def test_validation_messages(self):
        for kw, word in ((dict(name=' '), '名称'), (dict(provider='evil'), '接口类型'), (dict(base_url=''), '接口地址'), (dict(base_url='ftp://x'), 'HTTPS'),
                         (dict(base_url='http://evil.com'), 'HTTPS'), (dict(base_url='https://u:p@a.com'), '用户名'), (dict(base_url='https://a.com/x?y=1'), '问号'),
                         (dict(models_text=' \n '), '模型'), (dict(timeout='abc'), '整数'), (dict(timeout=1), '超时'), (dict(max_tokens=10), '最大输出'), (dict(thinking='x'), '思考')):
            with self.assertRaises(ValueError) as cm: providers.save(form(**kw))
            self.assertIn(word, str(cm.exception), kw)
        self.assertEqual(providers.load(), [])

    def test_local_http_allowed(self):
        providers.save(form(base_url='http://127.0.0.1:11434/v1'))
        providers.save(form(name='本机', base_url='http://localhost:8000'))

    def test_remove_deletes_key_too(self):
        pid = providers.save(form())['id']
        providers.remove(pid)
        self.assertEqual(providers.load(), [])
        self.assertEqual(secrets_store.get_named(pid), '')

    def test_all_models_and_default(self):
        self.assertEqual(providers.all_models(), []); self.assertIsNone(providers.default_cfg())
        pid = providers.save(form())['id']
        self.assertEqual([m['id'] for m in providers.all_models()], [pid + ':deepseek-flash', pid + ':deepseek-v4-pro'])
        self.assertEqual(providers.default_cfg()['model'], 'deepseek-flash')

    def test_two_providers_have_separate_keys(self):
        a = providers.save(form(api_key='AAAA1111'))['id']
        b = providers.save(form(name='另一家', api_key='BBBB2222'))['id']
        self.assertEqual(secrets_store.get_named(a), 'AAAA1111'); self.assertEqual(secrets_store.get_named(b), 'BBBB2222')

    def test_key_file_permissions(self):
        providers.save(form())
        if os.name == 'posix':
            self.assertEqual(os.stat(os.path.join(config.data_dir(), 'secret.keys')).st_mode & 0o777, 0o600)


    def test_edit_blank_key_but_stored_key_missing_says_so(self):
        pid = providers.save(form())['id']
        secrets_store.clear_named(pid)
        with self.assertRaises(ValueError) as cm: providers.save(form(api_key=''), pid)
        self.assertIn('密钥', str(cm.exception))
        self.assertEqual(providers.load()[0]['name'], 'DeepSeek', '失败时不改动已有配置')

    def test_failed_edit_does_not_change_anything(self):
        pid = providers.save(form())['id']
        with self.assertRaises(ValueError): providers.save(form(name='改了名', base_url='ftp://x'), pid)
        self.assertEqual(providers.load()[0]['name'], 'DeepSeek')

    def test_corrupt_providers_file_does_not_crash(self):
        with open(config.path('providers.json'), 'w') as f: f.write('{坏')
        self.assertEqual(providers.load(), [])


if __name__ == '__main__':
    unittest.main()
