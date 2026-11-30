"""模型提供商：一个提供商共用接口地址和密钥，下面配多个模型（ID + 别名）。

密钥不放在设置文件里：每个提供商的密钥各存一份，键名是 api_key:<提供商 id>，存系统凭据库，退一步存仅本人可读的文件。
设置文件（providers.json）里只有不敏感的字段：名称、接口类型、地址、模型列表、高级设置。
接口永远不返回密钥，只返回"已设置"、末 4 位和存放位置。
"""
import os, json, re, uuid
import config, secrets_store

PROVIDER_TYPES = ('openai', 'anthropic')
FILE = 'providers.json'
MAX_MODELS = 20


def _path():
    return os.path.join(config.data_dir(), FILE)


def load():
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _save(items):
    p = config.path(FILE)
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(items, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def parse_models(text):
    """每行一个模型 ID，可在 ID 后用"|"加显示名。返回 [{id, model, name}]；重复的 ID 只留一个"""
    out, seen = [], set()
    for line in (text or '').splitlines():
        line = line.strip()
        if not line:
            continue
        mid, _, name = line.partition('|')
        mid, name = mid.strip(), name.strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        out.append({'model': mid, 'name': name or mid})
    if len(out) > MAX_MODELS:
        raise ValueError('一个提供商最多配置 %d 个模型' % MAX_MODELS)
    return out


def validate(form):
    name = (form.get('name') or '').strip()
    ptype = form.get('provider')
    url = (form.get('base_url') or '').strip()
    if ptype not in PROVIDER_TYPES:
        raise ValueError('接口类型不在可选范围内')
    if not name:
        raise ValueError('请填写提供商名称')
    if len(name) > 40:
        raise ValueError('提供商名称太长')
    if not url:
        raise ValueError('请填写接口地址')
    if not (url.startswith('https://') or url.startswith('http://127.0.0.1') or url.startswith('http://localhost')):
        raise ValueError('请输入 HTTPS 接口地址，本机接口可使用 HTTP')
    if re.search(r'[@\s]', url.split('://', 1)[1].split('/', 1)[0]) or '#' in url or '?' in url:
        raise ValueError('接口地址里不能带用户名、空格、问号或井号')
    models = parse_models(form.get('models_text', ''))
    if not models:
        raise ValueError('请至少填写一个模型 ID')
    try:
        timeout = int(form.get('timeout') or 300)
        max_tokens = int(form.get('max_tokens') or 32000)
    except (TypeError, ValueError):
        raise ValueError('超时和最大输出长度需要是整数')
    if not 5 <= timeout <= 3600:
        raise ValueError('超时需要在 5 到 3600 之间')
    if not 256 <= max_tokens <= 1000000:
        raise ValueError('最大输出长度需要在 256 到 1000000 之间')
    thinking = form.get('thinking') or ''
    if thinking not in ('', 'enabled', 'disabled'):
        raise ValueError('思考模式只能是 空、enabled 或 disabled')
    return {'name': name, 'provider': ptype, 'base_url': url.rstrip('/'), 'models': models, 'timeout': timeout, 'max_tokens': max_tokens, 'thinking': thinking}


def save(form, pid=None):
    """新增或修改一个提供商。api_key 为空表示不修改已有密钥。返回提供商的公开视图"""
    clean = validate(form)
    items = load()
    is_new = not pid
    if pid:
        cur = next((p for p in items if p['id'] == pid), None)
        if not cur:
            raise ValueError('找不到这个提供商')
        cur.update(clean)
    else:
        pid = uuid.uuid4().hex[:10]
        items.append(dict(clean, id=pid))
    key = (form.get('api_key') or '').strip()
    if key:
        secrets_store.set_named(pid, key)
    elif is_new or not secrets_store.get_named(pid):
        # 新增必须有密钥；编辑时留空表示"不修改"，但原来的密钥必须还在，否则要明说
        raise ValueError('请填写 API 密钥')
    _save(items)
    return public(next(p for p in load() if p['id'] == pid))


def remove(pid):
    items = [p for p in load() if p['id'] != pid]
    _save(items)
    secrets_store.clear_named(pid)


def public(p):
    key = secrets_store.get_named(p['id'])
    return dict(p, key_set=bool(key), key_tail=secrets_store.tail(key), key_store=secrets_store.where_named(p['id']))


def list_public():
    return [public(p) for p in load()]


def all_models():
    """对话里可选的模型：[{id: 'provider:model', provider_id, provider_name, model, name}]"""
    out = []
    for p in load():
        for m in p['models']:
            out.append({'id': '%s:%s' % (p['id'], m['model']), 'provider_id': p['id'], 'provider_name': p['name'], 'model': m['model'], 'name': m['name']})
    return out


def cfg_for(model_id):
    """给模型调用层用的完整配置（含密钥，只在后端内部使用，不返回浏览器）"""
    pid, _, mname = (model_id or '').partition(':')
    p = next((x for x in load() if x['id'] == pid), None)
    if not p or not any(m['model'] == mname for m in p['models']):
        return None
    return {'provider': p['provider'], 'base_url': p['base_url'], 'model': mname, 'api_key': secrets_store.get_named(pid),
            'timeout': p['timeout'], 'max_tokens': p['max_tokens'], 'thinking': p['thinking']}


def default_cfg():
    """没有指定模型时用第一个配置好的模型；一个都没有返回 None"""
    ms = all_models()
    return cfg_for(ms[0]['id']) if ms else None
