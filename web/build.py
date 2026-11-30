#!/usr/bin/env python3
"""把 web/src 下的样式、脚本和两张图标合成一个 web/index.html（后端直接提供这个文件）。
用法：python3 web/build.py
注意：不嵌入专家人物图——第一版专家用默认头像（名称首字）。"""
from base64 import b64encode
from pathlib import Path

root = Path(__file__).resolve().parent
src = root / 'src'
ORDER = ['client', 'bridge', 'store', 'views_a', 'views_b', 'main']


def script(name):
    lines = (src / (name + '.js')).read_text(encoding='utf-8').splitlines()
    # 带 /*NODE*/ 标记的行只给 node 测试用（require），浏览器里所有文件在同一个作用域
    return '\n'.join(l for l in lines if '/*NODE*/' not in l)


def main():
    css = (src / 'style.css').read_text(encoding='utf-8') + '\n' + (src / 'extra.css').read_text(encoding='utf-8')
    sprite = b64encode((root / 'assets' / '生产类型图标.jpg').read_bytes()).decode()
    brand = b64encode((root / 'assets' / '品牌图标.png').read_bytes()).decode()
    js = '\n'.join(script(n) for n in ORDER)
    page = ('<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>个人智库</title>\n'
            '<style>%s\n:root{--art-types:url("data:image/jpeg;base64,%s");--art-brand:url("data:image/png;base64,%s")}</style>\n</head>\n<body>\n<div id="app"></div>\n<script>%s</script>\n</body>\n</html>\n'
            % (css, sprite, brand, js))
    (root / 'index.html').write_text(page, encoding='utf-8')
    print('已生成 web/index.html，%d KB' % (len(page.encode('utf-8')) // 1024))


if __name__ == '__main__':
    main()
