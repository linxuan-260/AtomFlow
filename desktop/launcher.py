# -*- coding: utf-8 -*-
"""AtomFlow — AtomFlow Windows 桌面端入口。

技术栈：PyWebView（Edge WebView2 / WinForms）+ 本地 FastAPI 后端（复用 webui/backend）+ 系统托盘（pystray）。
特性：
  * 独立窗口（无地址栏/标签栏），默认 1440x900 并按屏幕缩放，支持最大化/最小化/缩放/高 DPI
  * 双击 EXE 自动启动本地回环服务（127.0.0.1:8765，被占用时自动换空闲端口）并显示窗口
  * 全程无 CMD / PowerShell 黑窗（子进程 CREATE_NO_WINDOW）
  * 系统托盘：打开主界面 / 刷新任务 / 退出程序；关闭窗口时可选择最小化到托盘
  * 计算完成 / 任务异常桌面通知（后台只读轮询 /api/tasks）
  * 单实例（命名互斥量 + 激活已有窗口）
  * 记忆窗口大小与位置（%USERPROFILE%\\.hf_assistant\\desktop_state.json）
  * 退出只关闭自己启动的 uvicorn，不影响超算任务；无任何 kill / 提交动作
  * 自动检测 WebView2 Runtime，缺失时可回退到系统浏览器模式
  * 保留原有 Web UI（start.bat）与命令行（hf.cmd）作为备用

调试参数：
  --smoke N     启动窗口 N 秒后采集一次页面状态并自动退出（用于打包后自检）
  --self-test   只启动本地服务并请求 /api/health、/api/meta 后退出（无窗口）
  --browser     强制使用系统浏览器模式（不创建 WebView 窗口）
  --no-tray     不创建托盘图标
"""
import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = 'AtomFlow Beta 5.0'
APP_ID = 'AtomFlowBeta5'
MUTEX_NAME = 'Local\\AtomFlow_Beta5_Desktop'
APP_USER_MODEL_ID = 'AtomFlow.Desktop.7'
DEFAULT_W = 1440
DEFAULT_H = 900
MIN_W, MIN_H = 1024, 640
POLL_SECONDS = 30
WEBVIEW2_URL = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703'
WEBVIEW2_GUID = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'

FROZEN = bool(getattr(sys, 'frozen', False))
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
MEI = Path(getattr(sys, '_MEIPASS', '')) if FROZEN else None

USER_DIR = Path(os.environ.get('HF_ASSISTANT_DIR') or (Path(os.environ.get('USERPROFILE', str(Path.home()))) / '.hf_assistant'))
DATA_DIR = USER_DIR / 'webui-m7'
STATE_FILE = USER_DIR / 'desktop_m7.json'
LOG_DIR = DATA_DIR / 'logs'
LOG_FILE = LOG_DIR / 'desktop.log'

log = logging.getLogger('hf_desktop')


# ==========================================================================
# 基础工具
# ==========================================================================

def setup_logging():
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(str(LOG_FILE), encoding='utf-8')
        fh.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
        log.addHandler(fh)
    except Exception:
        pass
    log.setLevel(logging.INFO)


def asset_path(name):
    """assets 目录（dev: desktop/assets；frozen: _MEIPASS/assets）。"""
    if FROZEN and MEI is not None:
        return MEI / 'assets' / name
    return HERE / 'assets' / name


def find_root():
    """定位 科研助手 根目录（含 config.json / _hfssh.cs / hf.ps1 / tasks.json）。"""
    if FROZEN:
        return HERE if all((HERE / f).is_file() for f in ('hf.ps1','_hfssh.cs','config.json')) else None
    env = os.environ.get('HF_ASSISTANT_HOME')
    if env and (Path(env) / 'config.json').exists():
        return Path(env)
    try:
        ptr = USER_DIR / 'home.txt'
        if ptr.exists():
            pth = Path(ptr.read_text(encoding='utf-8').strip())
            if (pth / 'config.json').exists() and (pth / '_hfssh.cs').exists() and (pth / 'hf.ps1').exists():
                return pth
    except Exception:
        pass
    cands = []
    if FROZEN:
        cands += [HERE, HERE.parent, HERE.parent.parent, HERE.parent.parent.parent, HERE.parent.parent.parent.parent]
    else:
        cands += [HERE.parent, HERE.parent.parent]
    cands.append(Path.home() / 'AtomFlow')
    best = None
    for c in cands:
        try:
            c = c.resolve()
        except Exception:
            continue
        if (c / 'config.json').exists() and (c / '_hfssh.cs').exists() and (c / 'hf.ps1').exists():
            if (c / 'tasks.json').exists():
                return c
            if best is None:
                best = c
    return best


def backend_dir(root):
    if FROZEN and MEI is not None:
        return MEI / 'backend'
    return root / 'webui' / 'backend'


def set_dpi_awareness():
    try:
        # PER_MONITOR_AWARE_V2 (-4)
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def msgbox(text, title=APP_NAME, flags=0x00000040 | 0x00040000):
    """flags 默认 MB_ICONINFORMATION|MB_TOPMOST；返回 MessageBoxW 结果。"""
    try:
        return ctypes.windll.user32.MessageBoxW(0, text, title, flags)
    except Exception:
        return 0


def work_area():
    r = wt.RECT()
    try:
        ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        return 0, 0, 1920, 1040


def is_webview2_installed():
    """检测 Microsoft Edge WebView2 Runtime（注册表 + 安装目录双重检测）。"""
    try:
        import winreg
    except Exception:
        winreg = None
    if winreg is not None:
        keys = [
            (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_GUID),
            (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_GUID),
            (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_GUID),
            (winreg.HKEY_CURRENT_USER, r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_GUID),
        ]
        for root, sub in keys:
            try:
                with winreg.OpenKey(root, sub) as k:
                    pv, _ = winreg.QueryValueEx(k, 'pv')
                    if pv and str(pv) not in ('0.0.0.0', ''):
                        return True
            except OSError:
                continue
    for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles'), os.environ.get('LOCALAPPDATA')):
        if not base:
            continue
        for cand in (Path(base) / 'Microsoft' / 'EdgeWebView' / 'Application',
                     Path(base) / 'Microsoft' / 'EdgeWebView2Runtime' / 'Application'):
            try:
                if cand.exists() and any(cand.glob('*/msedgewebview2.exe')):
                    return True
            except Exception:
                continue
    return False


def http_get_json(url, timeout=20):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def single_instance():
    """命名互斥量防多开；已存在时尝试激活已有窗口并返回 None（调用方应退出）。"""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = wt.HANDLE
    kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    h = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not h:
        return object()  # 无法创建互斥量时不阻止启动
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.FindWindowW(None, APP_NAME)
            if hwnd:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        return None
    return h


# ==========================================================================
# 窗口状态（大小 / 位置 / 最大化）
# ==========================================================================

def load_state():
    st = {'x': None, 'y': None, 'width': DEFAULT_W, 'height': DEFAULT_H, 'maximized': False}
    try:
        if STATE_FILE.exists():
            j = json.loads(STATE_FILE.read_text(encoding='utf-8'))
            if isinstance(j, dict):
                for k in st:
                    if k in j:
                        st[k] = j[k]
    except Exception:
        pass
    return st


def save_state(st):
    try:
        USER_DIR.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception:
        pass


def geometry_from_state(st):
    """默认 1440x900，按屏幕工作区自适应；记住的位置若越界则居中。"""
    wx, wy, ww, wh = work_area()
    w = int(st.get('width') or DEFAULT_W)
    h = int(st.get('height') or DEFAULT_H)
    w = max(MIN_W, min(w, max(MIN_W, ww)))
    h = max(MIN_H, min(h, max(MIN_H, wh)))
    x, y = st.get('x'), st.get('y')
    ok = False
    if isinstance(x, int) and isinstance(y, int):
        if (wx - 40) <= x and x <= (wx + ww - 160) and (wy - 10) <= y and y <= (wy + wh - 100):
            ok = True
    if not ok:
        x = wx + max(0, (ww - w) // 2)
        y = wy + max(0, (wh - h) // 2)
    return int(x), int(y), int(w), int(h)


# ==========================================================================
# 本地 FastAPI 服务（仅 127.0.0.1；退出只停自己）
# ==========================================================================

class LocalServer:
    def __init__(self, bdir):
        self.bdir = Path(bdir)
        self.port = None
        self.server = None
        self.thread = None
        self.uvicorn_mod = None

    def _pick_port(self, prefer=8765):
        for p in [prefer] + [0]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.bind(('127.0.0.1', p))
                port = s.getsockname()[1]
                s.close()
                return port
            except Exception:
                try:
                    s.close()
                except Exception:
                    pass
        raise RuntimeError('无法绑定本地端口')

    def start(self):
        bdir = str(self.bdir)
        if bdir not in sys.path:
            sys.path.insert(0, bdir)
        # 后端模块 app.py：源码模式从 webui/backend 导入；打包模式已作为模块 'app' 收入 PYZ
        import app as mod
        import uvicorn
        self.uvicorn_mod = uvicorn
        self.port = self._pick_port(8765)
        cfg = uvicorn.Config(mod.app, host='127.0.0.1', port=self.port, log_level='warning',
                             access_log=False, log_config=None)
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, name='hf-local-server', daemon=True)
        self.thread.start()
        url = 'http://127.0.0.1:%d/' % self.port
        for _ in range(120):
            if self.health(url + 'api/health'):
                return url
            time.sleep(0.25)
        raise RuntimeError('本地服务启动超时')

    @staticmethod
    def health(url, timeout=2):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return r.status == 200
        except Exception:
            return False

    def stop(self):
        try:
            if self.server is not None:
                self.server.should_exit = True
        except Exception:
            pass
        try:
            if self.thread is not None and self.thread.is_alive():
                self.thread.join(timeout=6)
        except Exception:
            pass


# ==========================================================================
# 桌面应用
# ==========================================================================

class DesktopApp:
    def __init__(self, opts=None):
        self.opts = opts or {}
        self.root = find_root()
        if not self.root:
            raise RuntimeError('未找到科研助手根目录（需要 config.json / _hfssh.cs / hf.ps1）')
        self.data_dir = DATA_DIR
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        os.environ['HF_ASSISTANT_HOME'] = str(self.root)
        os.environ.setdefault('HF_WEB_DATA', str(DATA_DIR))
        self.base_url = None
        self.server = LocalServer(backend_dir(self.root))
        self.window = None
        self.tray = None
        self.wv = None
        self.exiting = False
        self.browser_mode = False
        self.state = load_state()
        self.prev_tasks = None
        self.fail_count = 0
        self.notified_fail = False
        self.notified_anomalies = self._load_notified_anomalies()
        self._stop_evt = threading.Event()
        self._tray_image = None

    # ---------------- 异常通知去重持久化 ----------------
    def _notified_path(self):
        return self.data_dir / 'notified_anomalies.json'

    def _load_notified_anomalies(self):
        try:
            p = self._notified_path()
            if p.exists():
                j = json.loads(p.read_text(encoding='utf-8'))
                if isinstance(j, list):
                    return set(str(x) for x in j)
                if isinstance(j, dict):
                    return set(str(x) for x in j.keys())
        except Exception as e:
            log.info('load notified_anomalies failed: %s', e)
        return set()

    def _save_notified_anomalies(self):
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            items = sorted(self.notified_anomalies)[-300:]
            self._notified_path().write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
        except Exception as e:
            log.info('save notified_anomalies failed: %s', e)

    # ---------------- 服务 ----------------
    def start_backend(self):
        self.base_url = self.server.start()
        log.info('local server started: %s (root=%s)', self.base_url, self.root)

    # ---------------- 通知 ----------------
    def notify(self, message, title=APP_NAME):
        log.info('notify: %s | %s', title, message.replace('\n', ' / '))
        try:
            if self.tray is not None:
                self.tray.notify(message, title)
        except Exception as e:
            log.info('tray notify failed: %s', e)

    # ---------------- 托盘 ----------------
    def _make_tray_image(self):
        try:
            from PIL import Image
            p = asset_path('app.png')
            if p.exists():
                return Image.open(str(p)).convert('RGBA')
        except Exception:
            pass
        from PIL import Image, ImageDraw
        im = Image.new('RGBA', (64, 64), (8, 20, 42, 255))
        d = ImageDraw.Draw(im)
        d.ellipse([10, 10, 54, 54], fill=(56, 189, 248, 255))
        d.ellipse([22, 22, 42, 42], fill=(240, 250, 255, 255))
        return im

    def start_tray(self):
        if self.tray is not None or self.opts.get('no_tray'):
            return
        try:
            import pystray

            def _open(icon=None, item=None):
                self.show_main()

            def _refresh(icon=None, item=None):
                threading.Thread(target=self.refresh_tasks_action, daemon=True).start()

            def _exit(icon=None, item=None):
                self.exit_app()

            self._tray_image = self._make_tray_image()
            menu = pystray.Menu(
                pystray.MenuItem('打开主界面', _open, default=True),
                pystray.MenuItem('刷新任务', _refresh),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem('退出程序', _exit),
            )
            self.tray = pystray.Icon(APP_ID, self._tray_image, APP_NAME, menu)
            self.tray.run_detached()
            log.info('tray started')
        except Exception as e:
            log.info('tray start failed: %s', e)
            self.tray = None

    def show_main(self):
        if self.browser_mode or self.window is None:
            try:
                webbrowser.open(self.base_url)
            except Exception:
                pass
            return
        try:
            w = self.window
            w.show()
            try:
                w.restore()
            except Exception:
                pass
            try:
                hwnd = ctypes.windll.user32.FindWindowW(None, APP_NAME)
                if hwnd:
                    ctypes.windll.user32.ShowWindow(hwnd, 9)
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        except Exception as e:
            log.info('show_main failed: %s', e)

    def _is_logged_in(self):
        """查询本地后端登录状态（/api/auth/state 为公开只读接口）。"""
        st = http_get_json(self.base_url + 'api/auth/state', timeout=15)
        return bool(st and st.get('loggedIn'))

    def refresh_tasks_action(self):
        """托盘「刷新任务」：强制后端只读刷新任务状态，更新界面并发通知。"""
        try:
            if not self._is_logged_in():
                self.notify('当前未登录或处于离线模式，无法刷新远端任务。', APP_NAME)
                return
            data = http_get_json(self.base_url + 'api/tasks?force=1', timeout=120)
            tasks = data.get('tasks') or []
            running = [t.get('name') for t in tasks if t.get('status') == 'running']
            done = [t.get('name') for t in tasks if t.get('status') == 'completed']
            abn = [t.get('name') for t in tasks if t.get('status') in ('failed', 'stalled')]
            if running:
                msg = '任务已刷新：运行中 %d 个（%s）；已完成 %d 个' % (len(running), '、'.join(running[:4]), len(done))
            else:
                msg = '任务已刷新：当前没有运行中的任务；已完成 %d 个' % len(done)
            if abn:
                msg += '；异常/卡死 %d 个（%s）' % (len(abn), '、'.join(abn[:4]))
            self.notify(msg, APP_NAME)
            if self.window is not None:
                try:
                    self.window.evaluate_js("window.dispatchEvent(new Event('hf:refresh'))")
                except Exception:
                    pass
        except Exception as e:
            log.info('refresh_tasks_action failed: %s', e)
            self.notify('刷新任务失败：%s' % e, APP_NAME)

    # ---------------- 退出 ----------------
    def exit_app(self):
        """托盘退出：只关闭自己的窗口与本地服务。"""
        self.exiting = True
        self._stop_evt.set()
        try:
            self.capture_state()
        except Exception:
            pass
        try:
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception as e:
            log.info('destroy failed: %s', e)
        if self.window is None:
            self.shutdown()
            os._exit(0)
        else:
            def _later():
                time.sleep(3.0)
                try:
                    self.server.stop()
                except Exception:
                    pass
                os._exit(0)
            threading.Thread(target=_later, daemon=True).start()

    def shutdown(self):
        self.exiting = True
        self._stop_evt.set()
        try:
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.server.stop()
        except Exception:
            pass
        log.info('shutdown complete (local server stopped; remote tasks untouched)')

    # ---------------- 窗口事件 ----------------
    def capture_state(self):
        w = self.window
        if w is None:
            return
        st = self.state
        try:
            if not st.get('maximized'):
                ww, hh = int(w.width), int(w.height)
                if ww >= MIN_W and hh >= MIN_H:
                    st['width'], st['height'] = ww, hh
                    st['x'], st['y'] = int(w.x), int(w.y)
        except Exception:
            pass
        save_state(st)

    def on_closing(self):
        if self.exiting:
            return True
        self.capture_state()
        flags = 0x00000003 | 0x00000020 | 0x00040000 | 0x00010000  # YESNOCANCEL | QUESTION | TOPMOST | SETFOREGROUND
        res = msgbox('是否最小化到系统托盘继续在后台运行？\n\n“是”：最小化到托盘（后台继续监控任务）\n“否”：退出程序（仅关闭本地服务，不影响超算任务）\n“取消”：返回窗口', APP_NAME, flags)
        if res == 6:  # IDYES
            try:
                self.window.hide()
            except Exception as e:
                log.info('hide failed: %s', e)
            self.notify('已最小化到系统托盘；右键托盘图标可打开主界面、刷新任务或退出程序。', APP_NAME)
            return False
        if res == 7:  # IDNO
            self.exiting = True
            return True
        return False

    def on_closed(self):
        self.exiting = True
        self._stop_evt.set()

    def on_resized(self, *a):
        try:
            self.capture_state()
        except Exception:
            pass

    def on_moved(self, *a):
        try:
            self.capture_state()
        except Exception:
            pass

    def on_maximized(self, *a):
        self.state['maximized'] = True
        save_state(self.state)

    def on_restored(self, *a):
        self.state['maximized'] = False
        save_state(self.state)
        try:
            self.capture_state()
        except Exception:
            pass

    # ---------------- 后台任务监控（只读） ----------------
    def _anomaly_notify_text(self, t):
        an = t.get('anomaly') or {}
        name = t.get('name', '—')
        node = t.get('node', '—')
        elapsed = an.get('elapsedText') or t.get('elapsedText') or '未知'
        reason = an.get('reason') or t.get('reason') or '未知'
        if t.get('status') == 'failed':
            head = '🔴 计算任务异常退出'
        else:
            head = '🟠 计算任务疑似卡死'
        return ('%s\n任务名称：%s\n计算节点：%s\n运行时间：%s\n异常原因：%s\n（可在任务页面查看最后 100 行日志）'
                % (head, name, node, elapsed, reason))

    def _notify_anomaly_once(self, name, t):
        """同一异常（anomaly id 相同）只通知一次；已通知 id 持久化到 data 目录。"""
        an = t.get('anomaly') or {}
        st = t.get('status')
        reason = an.get('reason') or t.get('reason') or ''
        aid = an.get('id') or ('%s|%s|%s' % (t.get('taskUuid') or name, st, reason))
        if aid in self.notified_anomalies:
            return
        self.notified_anomalies.add(aid)
        self._save_notified_anomalies()
        title = '⚠ ' + APP_NAME + ' · ' + ('异常退出' if st == 'failed' else '疑似卡死')
        self.notify(self._anomaly_notify_text(t), title)

    def _diff_and_notify(self, cur):
        """比较上一次与本次任务状态快照，触发 异常退出/疑似卡死/完成/开始 通知。首次调用只建立基线。
        无法连接（unreachable）不判为异常；不自动重启、不终止任何任务。"""
        if self.prev_tasks is not None:
            for key, t in cur.items():
                st = t.get('status')
                nm = t.get('name') or key
                old = self.prev_tasks.get(key)
                ost = old.get('status') if old else None
                oid = ((old or {}).get('anomaly') or {}).get('id') if old else None
                nid = (t.get('anomaly') or {}).get('id')
                if st in ('failed', 'stalled'):
                    if ost != st or (nid and nid != oid):
                        self._notify_anomaly_once(key, t)
                elif st == 'completed' and ost == 'running':
                    self.notify('计算完成：%s' % nm + chr(10) + '节点 %s · 阶段 %s · 用时 %s' % (
                        t.get('node', '—'), t.get('stageText', '—'), t.get('elapsedText', '—')), '✓ ' + APP_NAME)
                elif st == 'running' and ost in ('completed', 'failed', 'stalled', 'inactive', 'unknown'):
                    self.notify('任务开始运行：%s @ %s' % (nm, t.get('node', '—')), APP_NAME)
            # Missing rows can mean a profile change or an incomplete SSH snapshot.
            # Report only positive evidence from the task status above.
        self.prev_tasks = cur

    def monitor_loop(self):
        first = True
        while not self._stop_evt.is_set() and not self.exiting:
            if first:
                self._stop_evt.wait(3.0)
            else:
                self._stop_evt.wait(POLL_SECONDS)
            if self._stop_evt.is_set() or self.exiting:
                break
            # 登录页 / 已注销 / 离线模式：不轮询远端任务，并重置基线防止重新登录后误报
            try:
                if not self._is_logged_in():
                    if self.prev_tasks is not None:
                        log.info('monitor: not logged in/offline, reset task baseline')
                    self.prev_tasks = None
                    self.fail_count = 0
                    self.notified_fail = False
                    continue
            except Exception as e:
                # 本地后端尚未就绪或正在切换会话：下一轮再试，不计入远端连接失败
                log.info('monitor auth state unavailable: %s', e)
                self.prev_tasks = None
                continue
            try:
                data = http_get_json(self.base_url + 'api/tasks', timeout=60)
                tasks = data.get('tasks') or []
                self.fail_count = 0
                self.notified_fail = False
            except Exception as e:
                self.fail_count += 1
                log.info('monitor fetch failed (%d): %s', self.fail_count, e)
                if self.fail_count >= 3 and not self.notified_fail:
                    self.notified_fail = True
                    self.notify('任务状态检测连续失败（本地服务或超算连接异常），请检查网络与登录状态。', '⚠ ' + APP_NAME)
                continue
            cur = {}
            for t in tasks:
                if t.get('name') or t.get('taskUuid'):
                    key = t.get('taskUuid') or ('legacy:' + str(t.get('name') or ''))
                    cur[key] = t
            self._diff_and_notify(cur)
            first = False

    # ---------------- 主流程 ----------------
    def run_browser_mode(self, note=''):
        """WebView2 不可用时的回退：本地服务 + 托盘 + 系统浏览器。"""
        self.browser_mode = True
        self.start_tray()
        threading.Thread(target=self.monitor_loop, daemon=True).start()
        if note:
            self.notify(note, APP_NAME)
        try:
            webbrowser.open(self.base_url)
        except Exception:
            pass
        while not self.exiting:
            time.sleep(0.4)
        self.shutdown()

    def run_window(self):
        import webview
        self.wv = webview
        x, y, w, h = geometry_from_state(self.state)
        ico = asset_path('app.ico')
        self.window = webview.create_window(
            APP_NAME, self.base_url, width=w, height=h, x=x, y=y,
            min_size=(MIN_W, MIN_H), resizable=True, background_color='#0a0e16',
            confirm_close=False, text_select=True,
        )
        ev = self.window.events
        ev.closing += self.on_closing
        ev.closed += self.on_closed
        ev.resized += self.on_resized
        ev.moved += self.on_moved
        ev.maximized += self.on_maximized
        ev.restored += self.on_restored
        self.start_tray()
        threading.Thread(target=self.monitor_loop, daemon=True).start()

        def on_shown():
            try:
                if self.state.get('maximized'):
                    self.window.maximize()
            except Exception:
                pass
            smoke = self.opts.get('smoke')
            if smoke:
                threading.Thread(target=self._smoke_probe, args=(float(smoke),), daemon=True).start()

        log.info('creating window %dx%d at (%d,%d), maximized=%s', w, h, x, y, self.state.get('maximized'))
        webview.start(func=on_shown, gui='edgechromium', private_mode=False,
                      storage_path=str(DATA_DIR / 'webview'), icon=str(ico) if ico.exists() else None,
                      debug=False)
        log.info('webview loop ended')

    def _smoke_probe(self, seconds):
        """--smoke：等待页面加载后采集页面状态写日志，然后自动退出。"""
        try:
            wait_before = max(1.5, float(seconds) - 2.0)
            time.sleep(wait_before)
            info = {}
            try:
                info['title'] = self.window.evaluate_js('document.title')
                info['navItems'] = self.window.evaluate_js("document.querySelectorAll('.nav-item').length")
                info['statCards'] = self.window.evaluate_js("document.querySelectorAll('.stat-card').length")
                info['hasSidebar'] = self.window.evaluate_js("!!document.querySelector('.sidebar')")
                info['errBanner'] = self.window.evaluate_js("(document.querySelector('.err-banner')||{}).textContent||''")
                info['bodyLen'] = self.window.evaluate_js('document.body.innerText.length')
                info['onlineText'] = self.window.evaluate_js("(document.querySelector('.stat-card .value')||{}).textContent||''")
                info['brandTitle'] = self.window.evaluate_js("(document.querySelector('.brand-title')||{}).textContent||''")
                info['brandSub'] = self.window.evaluate_js("document.querySelectorAll('.brand-sub').length")
                # ---- 登录界面/主界面状态（新增） ----
                info['loginShown'] = bool(self.window.evaluate_js("!!(document.querySelector('.login-page') && document.querySelector('.login-page').offsetWidth)"))
                info['shellShown'] = bool(self.window.evaluate_js("!!(document.querySelector('.shell') && document.querySelector('.shell').offsetWidth)"))
                info['loginBrand'] = self.window.evaluate_js("(document.querySelector('.login-title')||{}).textContent||''")
                info['loginSubtitle'] = self.window.evaluate_js("(document.querySelector('.login-subtitle')||{}).textContent||''")
                info['loginInputs'] = self.window.evaluate_js("document.querySelectorAll('.login-fields input').length")
                info['atomCanvas'] = bool(self.window.evaluate_js("!!document.querySelector('.atom-canvas')"))
                info['savedServersBtn'] = self.window.evaluate_js("(document.querySelector('.saved-toggle')||{}).textContent||''")
                info['loginError'] = self.window.evaluate_js("(document.querySelector('.login-error .err-text')||{}).textContent||''")
                info['loginHost'] = self.window.evaluate_js("(document.querySelector('.login-fields .lf-row:nth-child(1) input')||{}).value||''")
                info['accountEntry'] = self.window.evaluate_js("(document.querySelector('.account-entry')||{}).textContent||''")
                info['offlineBanner'] = bool(self.window.evaluate_js("!!document.querySelector('.offline-banner')"))
            except Exception as e:
                info['jsError'] = str(e)
            log.info('SMOKE %s', json.dumps(info, ensure_ascii=False))
        except Exception as e:
            log.info('SMOKE failed: %s', e)
        finally:
            self.exiting = True
            self._stop_evt.set()
            try:
                self.capture_state()
            except Exception:
                pass
            try:
                self.window.destroy()
            except Exception:
                pass

    def run(self):
        # 自检：无窗口启动服务并请求接口
        if self.opts.get('self_test'):
            self.start_backend()
            out = {}
            try:
                out['health'] = http_get_json(self.base_url + 'api/health', timeout=10)
                try:
                    m = http_get_json(self.base_url + 'api/meta', timeout=60)
                except urllib.error.HTTPError as he:
                    body = ''
                    try:
                        body = he.read().decode('utf-8', 'replace')[:800]
                    except Exception:
                        pass
                    out['httpError'] = '%s %s' % (he.code, body)
                    out['root'] = str(self.root)
                    out['port'] = self.server.port
                    out['meipass'] = str(MEI)
                    out['env_home'] = os.environ.get('HF_ASSISTANT_HOME')
                    out['env_data'] = os.environ.get('HF_WEB_DATA')
                    raise RuntimeError('meta failed: ' + out['httpError'])
                if FROZEN:
                    assert (HERE/'runtime/ssh/Posh-SSH/4.0.0/Assembly/Renci.SshNet.dll').is_file()
                    assert (MEI/'observer/worker.py').is_file() and (MEI/'frontend/studio.js').is_file()
                    import studio_api
                    assert len(studio_api.builtins()) == 3
                out['meta'] = {'mock': m.get('mock'), 'version': m.get('version'),
                               'user': (m.get('auth') or {}).get('user'),
                               'loggedIn': (m.get('auth') or {}).get('loggedIn'),
                               'hasFingerprint': (m.get('auth') or {}).get('hasFingerprint'),
                               'taskCount': m.get('taskCount'),
                               'allowedNodes': (m.get('config') or {}).get('allowedNodes')}
                out['root'] = str(self.root)
                out['port'] = self.server.port
            except Exception as e:
                out['error'] = str(e)
            log.info('SELF_TEST %s', json.dumps(out, ensure_ascii=False))
            self.shutdown()
            return 0 if 'error' not in out and out.get('meta', {}).get('user') else 1

        self.start_backend()
        force_browser = bool(self.opts.get('browser'))
        if not force_browser and not is_webview2_installed():
            log.info('WebView2 Runtime not found')
            res = msgbox('未检测到 Microsoft Edge WebView2 Runtime。\n\n'
                         '“确定”：使用系统浏览器打开界面（本地服务与托盘仍可用）\n'
                         '“取消”：退出\n\n'
                         '如需独立桌面窗口，请安装 WebView2 Runtime 后重新运行：\n' + WEBVIEW2_URL,
                         APP_NAME, 0x00000001 | 0x00000030 | 0x00040000)
            if res != 1:
                self.shutdown()
                return 1
            self.run_browser_mode('WebView2 未安装，已回退到系统浏览器模式。')
            return 0
        if force_browser:
            self.run_browser_mode()
            return 0
        try:
            self.run_window()
        except Exception as e:
            log.exception('webview failed: %s', e)
            self.window = None
            self.wv = None
            try:
                if self.tray is not None:
                    self.tray.stop()
                    self.tray = None
            except Exception:
                pass
            self.notify('独立窗口启动失败（%s），已回退到系统浏览器。' % e, APP_NAME)
            self.run_browser_mode()
            return 0
        # 窗口循环结束（正常退出/托盘退出）
        if not self.exiting:
            self.exiting = True
        self.shutdown()
        return 0


def parse_args(argv):
    opts = {'smoke': None, 'self_test': False, 'browser': False, 'no_tray': False}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--self-test':
            opts['self_test'] = True
        elif a == '--browser':
            opts['browser'] = True
        elif a == '--no-tray':
            opts['no_tray'] = True
        elif a == '--smoke' and i + 1 < len(argv):
            try:
                opts['smoke'] = float(argv[i + 1])
            except ValueError:
                pass
            i += 1
        i += 1
    return opts


def main():
    set_dpi_awareness()
    setup_logging()
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass
    opts = parse_args(sys.argv[1:])
    handle = single_instance()
    if handle is None:
        log.info('another instance is running, activated existing window')
        return 0
    try:
        app = DesktopApp(opts)
    except Exception as e:
        log.exception('init failed: %s', e)
        msgbox('启动失败：%s' % e, APP_NAME, 0x00000010 | 0x00040000)
        return 1
    try:
        return app.run()
    except Exception as e:
        log.exception('fatal: %s', e)
        try:
            app.shutdown()
        except Exception:
            pass
        return 1
    finally:
        try:
            if not opts.get('no_tray') and not app.exiting:
                app.shutdown()
        except Exception:
            pass


if __name__ == '__main__':
    sys.exit(main())
