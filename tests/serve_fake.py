"""给前端测试用：启动「真实后端 + 假模型」，把端口打印出来，然后一直运行到被结束。
用法：python3 tests/serve_fake.py   → 第一行输出 READY <后端端口> <假模型端口>"""
import os, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import test_api                       # 复用里面的假模型和样例文本（同时会设好环境变量、搜索路径）
import app, distill

tmp = tempfile.mkdtemp()
os.environ['ZHIKU_DATA'] = os.path.join(tmp, '数据 文件夹')
distill.CHUNK_CHARS = 300
fake = ThreadingHTTPServer(('127.0.0.1', 0), test_api.Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
srv = app.make_server(0)
threading.Thread(target=srv.serve_forever, daemon=True).start()
print('READY %d %d' % (srv.server_address[1], fake.server_address[1]), flush=True)
while True:
    time.sleep(1)
