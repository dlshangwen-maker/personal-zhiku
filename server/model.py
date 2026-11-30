"""模型调用层：所有用到大模型的地方，都只走这里的 call()。

    call(任务名, system, user, json_mode=False) -> {'text': 回答, 'usage': {...}}

- 提供方由设置决定：openai（OpenAI 兼容接口）、anthropic、mock（假模型，测试用，不联网）。
- 读者自己的 API，所以没有任何调用次数上限：花多少由读者在厂商那边管。
- 每次调用都记账（model_calls 表）：任务、模型、耗时、输入/输出/缓存命中的 token、成败。
  token 取接口返回的真实用量；接口没返回时 usage_known=0，界面要如实显示"未知"，不能当成 0。
- 遇到限流、服务端临时错误、超时：等一下重试一次。
- 模型偶尔把内部特殊符号（形如 <|endoftext|>）漏进回答：检测到就带着原因重试一次，再有就报错。

关于各家返回的用量字段（写这段时凭记忆，没有对着官方文档核实，接真实接口时要核对）：
  OpenAI 兼容：usage.prompt_tokens / completion_tokens；缓存命中 usage.prompt_tokens_details.cached_tokens，
              DeepSeek 另有 usage.prompt_cache_hit_tokens。
  Anthropic：usage.input_tokens / output_tokens / cache_read_input_tokens / cache_creation_input_tokens；
              input_tokens 不含缓存部分，所以这里把三者加起来当"输入"，cache_read 当"缓存命中"。
流式输出（对话逐字出现）在阶段五加，这里先做整段返回。
"""
import os, re, json, time, ssl, urllib.request, urllib.error
import config, db, secrets_store


class ModelError(Exception): pass
class Transient(ModelError): pass          # 限流、服务端临时错误：可以稍后重试
class TruncatedOutput(ModelError): pass    # 回答被输出上限截断：原样重试没用，要拆小任务或调大上限
class BadOutput(ModelError): pass


STRAY = re.compile(r'<\|[^|<>\n]{1,40}\|>')


def find_stray(text):
    return STRAY.findall(text or '')[:3]


def parse_json(text):
    """模型常在 JSON 外面包 ```json …```，或前后多说一两句；取最外层的 { … } 或 [ … ]"""
    t = text.strip()
    m = re.search(r'```(?:json)?\s*(.*?)```', t, re.S)
    if m:
        t = m.group(1).strip()
    for a, b in (('{', '}'), ('[', ']')):
        i, j = t.find(a), t.rfind(b)
        if i >= 0 and j > i:
            try:
                return json.loads(t[i:j + 1])
            except json.JSONDecodeError:
                pass
    return json.loads(t)


# ---------------- 提供方 ----------------
def _post(url, headers, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'),
                                 headers={'Content-Type': 'application/json', **headers}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        msg = e.read().decode('utf-8', 'replace')[:300]
        if e.code in (429, 500, 502, 503, 504):
            raise Transient(f'模型服务暂时不可用（{e.code}）：{msg}')
        raise ModelError(f'模型接口报错（{e.code}）：{msg}')
    except urllib.error.URLError as e:
        raise Transient(f'连不上模型接口：{e.reason}')
    except (TimeoutError, ConnectionError) as e:
        raise Transient(f'模型接口超时或中断：{type(e).__name__}')
    except json.JSONDecodeError:
        raise ModelError('模型接口返回的不是 JSON，请检查接口地址是否正确')


def _int(x):
    return x if isinstance(x, int) else 0


def _openai(system, user, cfg, json_mode):
    if not cfg['base_url']:
        raise ModelError('还没有填写接口地址')
    url = cfg['base_url'].rstrip('/') + '/chat/completions'
    body = {'model': cfg['model'], 'temperature': 0.3, 'max_tokens': cfg['max_tokens'],
            'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]}
    if cfg.get('thinking') in ('enabled', 'disabled'):
        body['thinking'] = {'type': cfg['thinking']}      # DeepSeek 的思考模式开关；不配置就不发
    if json_mode:
        body['response_format'] = {'type': 'json_object'}
    r = _post(url, {'Authorization': 'Bearer ' + cfg['api_key']}, body, cfg['timeout'])
    try:
        ch = r['choices'][0]
        text = ch['message']['content']
    except (KeyError, IndexError, TypeError):
        raise ModelError('模型返回的格式看不懂：' + json.dumps(r, ensure_ascii=False)[:200])
    if ch.get('finish_reason') == 'length':
        raise TruncatedOutput('模型的回答被截断了（超过输出上限 %d）' % body['max_tokens'])
    if not text:
        raise ModelError('模型返回了空内容')
    u = r.get('usage')
    usage = {'known': False, 'in': 0, 'out': 0, 'cached': 0}
    if isinstance(u, dict):
        cached = u.get('prompt_cache_hit_tokens')
        if cached is None:
            cached = (u.get('prompt_tokens_details') or {}).get('cached_tokens', 0)
        usage = {'known': True, 'in': _int(u.get('prompt_tokens')), 'out': _int(u.get('completion_tokens')),
                 'cached': _int(cached)}
    return text, usage


def _anthropic(system, user, cfg, json_mode):
    url = (cfg['base_url'] or 'https://api.anthropic.com').rstrip('/') + '/v1/messages'
    body = {'model': cfg['model'], 'max_tokens': min(cfg['max_tokens'], 64000), 'temperature': 0.3,
            'system': system, 'messages': [{'role': 'user', 'content': user}]}
    r = _post(url, {'x-api-key': cfg['api_key'], 'anthropic-version': '2023-06-01'}, body, cfg['timeout'])
    try:
        text = ''.join(b.get('text', '') for b in r['content'] if b.get('type') == 'text')
    except (KeyError, TypeError):
        raise ModelError('模型返回的格式看不懂：' + json.dumps(r, ensure_ascii=False)[:200])
    if r.get('stop_reason') == 'max_tokens':
        raise TruncatedOutput('模型的回答被截断了（超过输出上限 %d）' % body['max_tokens'])
    if not text:
        raise ModelError('模型返回了空内容')
    u = r.get('usage')
    usage = {'known': False, 'in': 0, 'out': 0, 'cached': 0}
    if isinstance(u, dict):
        read = _int(u.get('cache_read_input_tokens'))
        usage = {'known': True, 'out': _int(u.get('output_tokens')), 'cached': read,
                 'in': _int(u.get('input_tokens')) + read + _int(u.get('cache_creation_input_tokens'))}
    return text, usage


def _mock(system, user, cfg, json_mode):
    text = '{"ok": true}' if json_mode else '（假模型的回答）'
    return text, {'known': True, 'in': len(system) + len(user), 'out': len(text), 'cached': 0}


PROVIDERS = {'openai': _openai, 'anthropic': _anthropic, 'mock': _mock}


def _with_retry(fn, *a):
    try:
        return fn(*a)
    except Transient:
        time.sleep(float(os.environ.get('ZHIKU_RETRY_WAIT', '2')))
        return fn(*a)


def _cfg():
    c = config.load_settings()
    c['api_key'] = secrets_store.get_key()
    return c


def _log(task, cfg, ok, ms, usage, err='', obj=''):
    db.run('insert into model_calls(t,day,task,obj,provider,model,ok,ms,tokens_in,tokens_out,tokens_cached,usage_known,err)'
           ' values(?,?,?,?,?,?,?,?,?,?,?,?,?)',
           (time.time(), time.strftime('%Y-%m-%d'), task, obj[:120], cfg['provider'], cfg['model'] or cfg['provider'],
            1 if ok else 0, ms, usage['in'], usage['out'], usage['cached'], 1 if usage['known'] else 0,
            err[:300].replace(cfg.get('api_key') or '\0', '***')))   # 万一报错信息里带了密钥，记账前抹掉


def call(task, system, user, json_mode=False, cfg=None, obj=''):
    cfg = cfg or _cfg()
    fn = PROVIDERS.get(cfg['provider'])
    if not fn:
        raise ModelError('不认识的接口类型：' + str(cfg['provider']))
    if cfg['provider'] != 'mock' and (not cfg['api_key'] or not cfg['model']):
        raise ModelError('请先在设置中填写密钥和模型名')
    prompt = user
    last = ''
    for attempt in range(2):
        t0 = time.time()
        try:
            text, usage = _with_retry(fn, system, prompt, cfg, json_mode)
        except ModelError as e:
            _log(task, cfg, False, int((time.time() - t0) * 1000), {'known': False, 'in': 0, 'out': 0, 'cached': 0}, str(e), obj)
            raise
        ms = int((time.time() - t0) * 1000)
        stray = find_stray(text)
        if stray:
            last = '回答里混进了内部符号 ' + '、'.join(stray)
            _log(task, cfg, False, ms, usage, last, obj)
            prompt = user + '\n\n（上一次回答里混进了内部特殊符号 %s，请重新回答，不要输出这类符号。）' % stray[0]
            continue
        if json_mode:
            try:
                parse_json(text)
            except json.JSONDecodeError as e:
                last = '回答不是合法的 JSON：' + str(e)
                _log(task, cfg, False, ms, usage, last, obj)
                prompt = user + '\n\n（上一次回答不是合法的 JSON：%s。请只输出 JSON。）' % e
                continue
        _log(task, cfg, True, ms, usage, '', obj)
        return {'text': text, 'usage': usage}
    raise BadOutput('连续 2 次回答都有问题：' + last)


def health():
    """设置页的"测试连接"：让模型回一个最小的 JSON。返回 {'ok': bool, 'message': str}"""
    try:
        r = call('测试连接', '你是一个测试程序，只输出 JSON。', '请只输出 {"ok": true}', json_mode=True)
        u = r['usage']
        used = '用量 输入 %d、输出 %d' % (u['in'], u['out']) if u['known'] else '接口没有返回用量'
        return {'ok': True, 'message': '连接成功（' + used + '）'}
    except ModelError as e:
        return {'ok': False, 'message': str(e)}
