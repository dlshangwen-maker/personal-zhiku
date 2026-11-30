"""配置：数据文件夹、设置文件。

数据文件夹：默认在读者的用户目录下，名为"个人智库数据"，第一次用到时自动创建；
可用环境变量 ZHIKU_DATA 指定别的位置。数据库、上传的资料、生成结果都放在里面。
设置文件（settings.json）只放不敏感的项；API 密钥不放这里，见 secrets_store.py。
"""
import os, json

VERSION = '0.0.1-dev'
HOST = '127.0.0.1'          # 只监听本机，不对局域网开放。不提供改成别的地址的开关。
DEFAULT_PORT = 8765

DEFAULTS = {
    'provider': 'openai',   # openai：OpenAI 兼容接口（OpenAI、DeepSeek、通义、Kimi、智谱……）；anthropic；mock：假模型，仅测试用
    'base_url': '',
    'model': '',
    'timeout': 300,         # 单次调用超时（秒）。不是流式输出时整段回答生成完才返回，长回答可能要一两分钟
    'max_tokens': 32000,    # 单次回答长度上限，按实际用量计费，设大不会多花钱
    'thinking': '',         # 思考模式：空=不发这个参数（用厂商默认）；enabled / disabled
}
PROVIDERS = ('openai', 'anthropic', 'mock')


def data_dir():
    p = os.environ.get('ZHIKU_DATA')
    return p if p else os.path.join(os.path.expanduser('~'), '个人智库数据')


def path(*a):
    """数据文件夹里的路径；父目录不存在就创建"""
    p = os.path.join(data_dir(), *a)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def port():
    try:
        return int(os.environ.get('ZHIKU_PORT', DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT


class SettingsError(ValueError):
    pass


def load_settings():
    s = dict(DEFAULTS)
    p = os.path.join(data_dir(), 'settings.json')
    if os.path.exists(p):
        try:
            with open(p, encoding='utf-8') as f:
                saved = json.load(f)
            for k in DEFAULTS:
                if k in saved:
                    s[k] = saved[k]
        except (OSError, json.JSONDecodeError):
            pass   # 设置文件坏了就按默认值，不让软件起不来
    return s


def validate(new):
    """检查并整理读者提交的设置，返回干净的字典；有问题抛 SettingsError（消息直接给读者看）"""
    out = {}
    if 'provider' in new:
        if new['provider'] not in PROVIDERS:
            raise SettingsError('接口类型不在可选范围内')
        out['provider'] = new['provider']
    if 'base_url' in new:
        u = str(new['base_url']).strip()
        if u and not (u.startswith('http://') or u.startswith('https://')):
            raise SettingsError('接口地址需要以 http:// 或 https:// 开头')
        out['base_url'] = u
    if 'model' in new:
        out['model'] = str(new['model']).strip()
    for k, lo, hi in (('timeout', 5, 3600), ('max_tokens', 256, 1000000)):
        if k in new:
            try:
                v = int(new[k])
            except (TypeError, ValueError):
                raise SettingsError('超时和最大输出长度需要是整数')
            if not lo <= v <= hi:
                raise SettingsError(f'{"超时" if k == "timeout" else "最大输出长度"}需要在 {lo} 到 {hi} 之间')
            out[k] = v
    if 'thinking' in new:
        if new['thinking'] not in ('', 'enabled', 'disabled'):
            raise SettingsError('思考模式只能是 空、enabled 或 disabled')
        out['thinking'] = new['thinking']
    return out


def save_settings(new):
    s = load_settings()
    s.update(validate(new))
    p = path('settings.json')
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)   # 先写临时文件再改名：写到一半断电也不会留下坏文件
    return s
