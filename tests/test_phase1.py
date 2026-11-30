"""阶段一的后端测试。运行：在项目根目录执行 python3 -m unittest discover -s tests -v
全部用假服务器和临时文件夹，不联网、不碰读者的真实数据文件夹。
"""
import os, sys, json, socket, tempfile, threading, unittest, urllib.request, urllib.error, shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
os.environ['ZHIKU_NO_KEYRING'] = '1'      # 测试固定走"本地文件"这条路，结果不依赖本机有没有钥匙串
os.environ['ZHIKU_RETRY_WAIT'] = '0'
import config, db, model, secrets_store, app

SECRET = 'sk-test-SECRET-123456'


class Fake(BaseHTTPRequestHandler):
    """假的模型接口。replies 是一个列表，每次请求弹出一项：('ok', 响应字典) 或 ('http', 状态码)"""
    replies = []
    seen = []

    def log_message(self, *a): pass

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        Fake.seen.append({'path': self.path, 'auth': self.headers.get('Authorization'), 'x': self.headers.get('x-api-key'),
                          'body': json.loads(self.rfile.read(n))})
        kind, val = Fake.replies.pop(0)
        data = json.dumps(val if kind == 'ok' else {'error': 'x'}).encode()
        self.send_response(200 if kind == 'ok' else val)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def oai(text, usage=None):
    r = {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}]}
    if usage is not None:
        r['usage'] = usage
    return ('ok', r)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['ZHIKU_DATA'] = os.path.join(self.tmp, '数据 文件夹')   # 故意带中文和空格
        Fake.replies, Fake.seen = [], []
        self.fake = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.fake.server_address[1]}'

    def tearDown(self):
        self.fake.shutdown()
        self.fake.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, provider='openai'):
        return {'provider': provider, 'base_url': self.base, 'model': 'm', 'api_key': SECRET,
                'timeout': 10, 'max_tokens': 1000, 'thinking': ''}


class TestModel(Base):
    def test_openai_usage_recorded(self):
        Fake.replies = [oai('你好', {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 60}})]
        r = model.call('测试', 's', 'u', cfg=self.cfg())
        self.assertEqual(r['usage'], {'known': True, 'in': 100, 'out': 20, 'cached': 60})
        row = db.rows('select * from model_calls')[0]
        self.assertEqual((row['tokens_in'], row['tokens_out'], row['tokens_cached'], row['usage_known'], row['ok']), (100, 20, 60, 1, 1))
        self.assertEqual(Fake.seen[0]['auth'], 'Bearer ' + SECRET)
        self.assertTrue(Fake.seen[0]['path'].endswith('/chat/completions'))

    def test_deepseek_cache_field(self):
        Fake.replies = [oai('好', {'prompt_tokens': 50, 'completion_tokens': 5, 'prompt_cache_hit_tokens': 40})]
        self.assertEqual(model.call('t', 's', 'u', cfg=self.cfg())['usage']['cached'], 40)

    def test_usage_missing_is_unknown_not_zero(self):
        Fake.replies = [oai('好')]
        model.call('t', 's', 'u', cfg=self.cfg())
        self.assertEqual(db.rows('select usage_known from model_calls')[0]['usage_known'], 0)

    def test_anthropic_usage(self):
        Fake.replies = [('ok', {'content': [{'type': 'text', 'text': '好'}], 'stop_reason': 'end_turn',
                                'usage': {'input_tokens': 10, 'output_tokens': 7, 'cache_read_input_tokens': 30, 'cache_creation_input_tokens': 5}})]
        r = model.call('t', 's', 'u', cfg=self.cfg('anthropic'))
        self.assertEqual(r['usage'], {'known': True, 'in': 45, 'out': 7, 'cached': 30})
        self.assertEqual(Fake.seen[0]['x'], SECRET)

    def test_stray_symbol_retries_with_reason(self):
        Fake.replies = [oai('坏<|endoftext|>了'), oai('好了')]
        r = model.call('t', 's', 'u', cfg=self.cfg())
        self.assertEqual(r['text'], '好了')
        self.assertIn('内部特殊符号', Fake.seen[1]['body']['messages'][1]['content'])
        self.assertEqual([x['ok'] for x in db.rows('select ok from model_calls order by id')], [0, 1])

    def test_stray_symbol_twice_fails(self):
        Fake.replies = [oai('a<|x|>'), oai('b<|x|>')]
        with self.assertRaises(model.BadOutput):
            model.call('t', 's', 'u', cfg=self.cfg())

    def test_bad_json_retries(self):
        Fake.replies = [oai('不是json'), oai('{"ok": true}')]
        r = model.call('t', 's', 'u', json_mode=True, cfg=self.cfg())
        self.assertEqual(model.parse_json(r['text']), {'ok': True})

    def test_transient_retried_once(self):
        Fake.replies = [('http', 429), oai('好')]
        self.assertEqual(model.call('t', 's', 'u', cfg=self.cfg())['text'], '好')

    def test_truncated_not_retried(self):
        Fake.replies = [('ok', {'choices': [{'message': {'content': '半截'}, 'finish_reason': 'length'}]})]
        with self.assertRaises(model.TruncatedOutput):
            model.call('t', 's', 'u', cfg=self.cfg())
        self.assertEqual(len(Fake.seen), 1)

    def test_no_call_limit(self):
        Fake.replies = [oai('好', {'prompt_tokens': 1, 'completion_tokens': 1}) for _ in range(30)]
        for _ in range(30):
            model.call('t', 's', 'u', cfg=self.cfg())
        self.assertEqual(db.rows('select count(*) n from model_calls')[0]['n'], 30)

    def test_missing_key_or_model_gives_clear_error(self):
        c = self.cfg(); c['api_key'] = ''
        with self.assertRaises(model.ModelError) as cm:
            model.call('t', 's', 'u', cfg=c)
        self.assertIn('请先在设置中', str(cm.exception))

    def test_mock_provider_needs_no_network(self):
        r = model.call('t', 's', 'u', json_mode=True, cfg={'provider': 'mock', 'model': '', 'api_key': ''})
        self.assertEqual(model.parse_json(r['text']), {'ok': True})

    def test_error_log_never_contains_key(self):
        Fake.replies = [('http', 400)]
        c = self.cfg(); c['base_url'] = self.base + '/' + SECRET   # 假设报错信息里带了密钥
        try:
            model.call('t', 's', 'u', cfg=c)
        except model.ModelError:
            pass
        self.assertNotIn(SECRET, json.dumps(db.rows('select * from model_calls')))


class TestSettingsAndSecrets(Base):
    def test_settings_validation(self):
        with self.assertRaises(config.SettingsError):
            config.save_settings({'base_url': 'ftp://x'})
        with self.assertRaises(config.SettingsError):
            config.save_settings({'provider': 'evil'})
        with self.assertRaises(config.SettingsError):
            config.save_settings({'timeout': 'abc'})
        self.assertEqual(config.save_settings({'model': ' m1 '})['model'], 'm1')

    def test_broken_settings_file_falls_back_to_defaults(self):
        with open(config.path('settings.json'), 'w') as f:
            f.write('{坏了')
        self.assertEqual(config.load_settings(), config.DEFAULTS)

    def test_key_stored_outside_settings_and_not_in_views(self):
        self.assertEqual(secrets_store.set_key(SECRET), 'file')
        config.save_settings({'model': 'm'})
        with open(os.path.join(config.data_dir(), 'settings.json'), encoding='utf-8') as f:
            self.assertNotIn(SECRET, f.read())
        import providers
        self.assertNotIn(SECRET, json.dumps(providers.list_public()))
        self.assertEqual(secrets_store.get_key(), SECRET)
        if os.name == 'posix':
            self.assertEqual(os.stat(os.path.join(config.data_dir(), 'secret.key')).st_mode & 0o777, 0o600)
        secrets_store.clear_key()
        self.assertEqual(secrets_store.get_key(), '')

    def test_chinese_and_space_in_data_path(self):
        config.save_settings({'model': 'm'})
        db.run("insert into model_calls(t) values(1)")
        self.assertTrue(os.path.exists(os.path.join(config.data_dir(), 'zhiku.db')))


class TestServer(Base):
    def setUp(self):
        super().setUp()
        self.srv = app.make_server(0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        super().tearDown()

    def req(self, path, body=None, headers=None, method=None):
        h = {'Host': f'127.0.0.1:{self.port}'}
        data = None
        if body is not None:
            data = json.dumps(body).encode(); h['Content-Type'] = 'application/json'
        h.update(headers or {})
        r = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode() or 'null') if 'json' in resp.headers.get('Content-Type', '') else resp.read()
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_binds_loopback_only(self):
        self.assertEqual(self.srv.server_address[0], '127.0.0.1')

    def test_not_reachable_via_lan_address(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('10.255.255.255', 1)); lan = s.getsockname()[0]
        except OSError:
            lan = '127.0.0.1'
        finally:
            s.close()
        if lan.startswith('127.'):
            self.skipTest('这台机器没有局域网地址，无法验证')
        c = socket.socket(); c.settimeout(2)
        try:
            self.assertNotEqual(c.connect_ex((lan, self.port)), 0)
        finally:
            c.close()

    def test_health_and_index(self):
        self.assertEqual(self.req('/api/health')[0], 200)
        code, body = self.req('/')
        self.assertEqual(code, 200)
        self.assertIn('个人智库'.encode(), body)

    def test_foreign_host_rejected(self):
        self.assertEqual(self.req('/api/providers', headers={'Host': 'evil.example.com'})[0], 403)

    def test_foreign_origin_rejected_on_post(self):
        self.assertEqual(self.req('/api/providers', {}, {'Origin': 'http://evil.example.com'})[0], 403)

    def test_post_requires_json(self):
        r = urllib.request.Request(f'http://127.0.0.1:{self.port}/api/providers', data=b'a=1', method='POST',
                                   headers={'Host': f'127.0.0.1:{self.port}', 'Content-Type': 'application/x-www-form-urlencoded'})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(r)
        self.assertEqual(cm.exception.code, 415)

    def prov(self, **kw):
        f = {'name': '测试商', 'provider': 'openai', 'base_url': self.base, 'api_key': SECRET, 'models_text': 'm | 模型一', 'timeout': 10, 'max_tokens': 1000}
        f.update(kw)
        return f

    def test_save_provider_roundtrip_and_key_hidden(self):
        code, s = self.req('/api/providers', self.prov())
        self.assertEqual(code, 200)
        self.assertTrue(s['key_set'])
        self.assertNotIn(SECRET, json.dumps(s))
        self.assertNotIn(SECRET, json.dumps(self.req('/api/providers')[1]))
        self.assertNotIn(SECRET, json.dumps(self.req('/api/state')[1]), '启动时取全部状态的接口也不能带出密钥')

    def test_bad_provider_gives_400_with_message(self):
        code, j = self.req('/api/providers', self.prov(base_url='ftp://x'))
        self.assertEqual(code, 400)
        self.assertIn('HTTPS', j['error'])

    def test_connection_test_and_usage(self):
        pid = self.req('/api/providers', self.prov())[1]['id']
        Fake.replies = [oai('{"ok": true}', {'prompt_tokens': 12, 'completion_tokens': 4})]
        code, j = self.req('/api/providers/%s/test' % pid, {'model': 'm'})
        self.assertTrue(j['ok'], j)
        u = self.req('/api/usage')[1]
        self.assertEqual(u['by_task']['测试连接']['in'], 12)

    def test_connection_test_failure_is_reported(self):
        pid = self.req('/api/providers', self.prov())[1]['id']
        Fake.replies = [('http', 401)]
        j = self.req('/api/providers/%s/test' % pid, {'model': 'm'})[1]
        self.assertFalse(j['ok'])
        self.assertIn('401', j['message'])

    def test_no_model_selected_for_test_is_clear(self):
        pid = self.req('/api/providers', self.prov())[1]['id']
        code, j = self.req('/api/providers/%s/test' % pid, {})
        self.assertEqual(code, 400); self.assertIn('选择', j['error'])

    def test_unknown_route_404_and_wrong_method(self):
        self.assertEqual(self.req('/api/nope')[0], 404)
        self.assertEqual(self.req('/api/health', {}, method='POST')[0], 404)


if __name__ == '__main__':
    unittest.main()
