# -*- coding: utf-8 -*-
"""AtomFlow Web UI 启动器。

  双击 start.bat / 桌面快捷方式后：
    1) 仅监听 127.0.0.1:8765（回环地址，不接受外部连接）；
    2) 若端口已被本服务占用，直接打开浏览器；
    3) 否则启动 FastAPI(uvicorn) 并在约 1.5s 后自动打开默认浏览器。

用法：
  python run_webui.py             # 正常启动并打开浏览器
  python run_webui.py --no-browser
  set HF_WEB_MOCK=1 & python run_webui.py   # 模拟数据模式（不访问超算）
"""
import os
import socket
import sys
import threading
import time
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(HERE, 'backend')
sys.path.insert(0, BACKEND)

HOST = '127.0.0.1'
PORT = int(os.environ.get('HF_WEB_PORT', '8765'))
URL = 'http://%s:%d/' % (HOST, PORT)


def _port_in_use():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.4)
    try:
        return s.connect_ex((HOST, PORT)) == 0
    finally:
        s.close()


def _open_browser(delay=1.2):
    def go():
        time.sleep(delay)
        try:
            webbrowser.open(URL)
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()


def main():
    no_browser = '--no-browser' in sys.argv
    if _port_in_use():
        print('[webui] 端口 %d 已被占用（服务可能已在运行），直接打开 %s' % (PORT, URL))
        if not no_browser:
            webbrowser.open(URL)
        return 0
    import uvicorn
    # 延迟加载 app，保证 import 阶段异常能在日志里看到
    from app import app  # noqa: E402
    print('[webui] starting on %s (mock=%s)' % (URL, os.environ.get('HF_WEB_MOCK', '')))
    if not no_browser:
        _open_browser()
    try:
        uvicorn.run(app, host=HOST, port=PORT, log_level='info', access_log=False)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
