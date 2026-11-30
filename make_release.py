#!/usr/bin/env python3
"""生成可以放到 GitHub Releases 的下载包。
用法：python3 make_release.py        → 在 dist/ 里得到 个人智库-<版本>.zip
包里只有运行需要的文件（不含测试、设计稿、demo），并带一份“使用说明”。"""
import os, re, sys, zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, 'server'))
import config                                                      # noqa: E402

INCLUDE = ['server', 'web/index.html', 'start.sh', 'start.bat', '启动.command', 'requirements.txt', 'README.md', 'LICENSE']   # index.html 是完整的，不带界面源码和设计稿
SKIP_DIR = {'__pycache__', '.git', 'node_modules'}
EXEC = {'start.sh', '启动.command'}

GUIDE = '''个人智库 %(v)s 使用说明

一、先决条件
需要电脑里装有 Python 3.9 或更高版本（免费）。
- Mac：打开“终端”，输入 python3 --version 看有没有版本号。没有的话系统会提示安装“命令行开发者工具”，点安装即可；也可以到 python.org/downloads 下载。
- Windows：到 python.org/downloads 下载安装。安装第一个界面一定要勾选 “Add Python to PATH”。

二、启动
- Mac：解压后双击“启动.command”。第一次被系统拦住时，右键点它 → 打开 → 再点“打开”。
  （也可以在终端里进入这个文件夹，执行 bash start.sh）
- Windows：解压后双击 start.bat。

启动后浏览器会自动打开 http://127.0.0.1:8765/ 。用完关掉那个黑色（或白色）的窗口，程序就退出了。

三、第一次使用
1. 点左下角“设置” → “模型服务”，添加你自己的模型接口和密钥，点“测试连接”。
2. 到“资料库”点“导入”，选一本 txt、epub、pdf（有文字层的）、docx 文件。
3. 等状态变成“已完成”，到“专家库”点“从图谱列出可生成的专家”，再点“生成”。
4. 回到“专家圆桌”，选专家提问。

四、数据在哪里
默认在你的用户文件夹下的“个人智库数据”。软件只在本机运行，不上传你的资料；提问时，相关原文会发送给你自己选的模型接口。

五、这是早期版本
流程能走通，但只用模拟模型测试过，蒸馏质量以你自己的资料为准。遇到问题请到项目主页的 Issues 反馈。
没做的功能：播客转写、网页链接自动抓取、网页和电子书产物、对话里附整份资料。

项目主页：https://github.com/dlshangwen-maker/personal-zhiku
许可：MIT
'''


def files():
    for item in INCLUDE:
        p = os.path.join(ROOT, item)
        if os.path.isfile(p):
            yield item
        elif os.path.isdir(p):
            for d, dirs, fs in os.walk(p):
                dirs[:] = [x for x in dirs if x not in SKIP_DIR]
                for f in sorted(fs):
                    if f.endswith(('.pyc', '.DS_Store')) or f == '.DS_Store':
                        continue
                    yield os.path.relpath(os.path.join(d, f), ROOT)
        else:
            raise SystemExit('缺少要打包的文件：' + item)


def main():
    v = config.VERSION
    out_dir = os.path.join(ROOT, 'dist'); os.makedirs(out_dir, exist_ok=True)
    top = '个人智库-' + v
    path = os.path.join(out_dir, top + '.zip')
    if os.path.exists(path):
        os.remove(path)
    # 打包前确认：没有数据库、密钥这类东西混进来
    names = list(files())
    bad = [n for n in names if re.search(r'(\.db$|secret\.key|settings\.json|\.env$)', n)]
    if bad:
        raise SystemExit('包里不该有这些文件：' + str(bad))
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for n in names:
            info = zipfile.ZipInfo(top + '/' + n.replace(os.sep, '/'), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = ((0o755 if n in EXEC else 0o644) | 0o100000) << 16      # 保留“可执行”标记，Mac 才能双击启动
            with open(os.path.join(ROOT, n), 'rb') as f:
                z.writestr(info, f.read())
        gi = zipfile.ZipInfo(top + '/使用说明.txt', date_time=(2026, 1, 1, 0, 0, 0)); gi.external_attr = (0o644 | 0o100000) << 16
        z.writestr(gi, GUIDE % {'v': v})
    print('已生成', path, '%d 个文件，%.1f MB' % (len(names) + 1, os.path.getsize(path) / 1048576))


if __name__ == '__main__':
    main()
