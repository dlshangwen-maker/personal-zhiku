"""API 密钥的存放。

优先放进系统自带的凭据库（Mac 的钥匙串、Windows 的凭据管理器、Linux 的密钥环），
通过可选的 Python 库 keyring 读写。没装 keyring、或系统凭据库用不了时，退一步存进
数据文件夹里的 secret.key，并把权限设成只有本人能读写（Windows 上权限设置有限，设置页会提示）。
密钥不写进日志、不写进 settings.json、不出现在任何接口的返回里。
"""
import os
import config

SERVICE = '个人智库'
USER = 'api_key'


def _keyring():
    if os.environ.get('ZHIKU_NO_KEYRING') == '1':
        return None
    try:
        import keyring
        return keyring
    except Exception:
        return None


def _file():
    return os.path.join(config.data_dir(), 'secret.key')


def set_key(key):
    """保存密钥，返回存放位置：'keyring' 或 'file'"""
    key = key.strip()
    kr = _keyring()
    if kr:
        try:
            kr.set_password(SERVICE, USER, key)
            if os.path.exists(_file()):
                os.remove(_file())
            return 'keyring'
        except Exception:
            pass
    p = config.path('secret.key')
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(key)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return 'file'


def get_key():
    kr = _keyring()
    if kr:
        try:
            v = kr.get_password(SERVICE, USER)
            if v:
                return v
        except Exception:
            pass
    try:
        with open(_file(), encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return ''


def where():
    """现在密钥在哪：'keyring' / 'file' / ''（没设置）"""
    kr = _keyring()
    if kr:
        try:
            if kr.get_password(SERVICE, USER):
                return 'keyring'
        except Exception:
            pass
    return 'file' if os.path.exists(_file()) and get_key() else ''


def clear_key():
    kr = _keyring()
    if kr:
        try:
            kr.delete_password(SERVICE, USER)
        except Exception:
            pass
    try:
        os.remove(_file())
    except OSError:
        pass


def tail(key):
    """只给读者看末 4 位"""
    return ('…' + key[-4:]) if len(key) >= 8 else ('已设置' if key else '')


# ---------------- 按名字存多份密钥（每个模型提供商一份） ----------------
def _named_file():
    return os.path.join(config.data_dir(), 'secret.keys')


def _read_named_file():
    import json
    try:
        with open(_named_file(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_named_file(d):
    import json
    p = config.path('secret.keys')
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(d, f)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def set_named(name, key):
    """保存名为 name 的密钥，返回存放位置：'keyring' 或 'file'"""
    key = key.strip()
    kr = _keyring()
    if kr:
        try:
            kr.set_password(SERVICE, 'api_key:' + name, key)
            d = _read_named_file()
            if name in d:
                d.pop(name); _write_named_file(d)
            return 'keyring'
        except Exception:
            pass
    d = _read_named_file(); d[name] = key; _write_named_file(d)
    return 'file'


def get_named(name):
    kr = _keyring()
    if kr:
        try:
            v = kr.get_password(SERVICE, 'api_key:' + name)
            if v:
                return v
        except Exception:
            pass
    return _read_named_file().get(name, '')


def where_named(name):
    kr = _keyring()
    if kr:
        try:
            if kr.get_password(SERVICE, 'api_key:' + name):
                return 'keyring'
        except Exception:
            pass
    return 'file' if _read_named_file().get(name) else ''


def clear_named(name):
    kr = _keyring()
    if kr:
        try:
            kr.delete_password(SERVICE, 'api_key:' + name)
        except Exception:
            pass
    d = _read_named_file()
    if name in d:
        d.pop(name); _write_named_file(d)
