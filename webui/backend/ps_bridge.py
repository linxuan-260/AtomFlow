# -*- coding: utf-8 -*-
"""后端 → PowerShell 桥：只调用 hf_web.ps1 白名单动作，参数在此做白名单校验。"""
import atexit
import base64
from datetime import datetime
import threading
import json
import os
import re
import subprocess
import sys
from pathlib import Path

def _dirs():
    """返回 (BACKEND, WEBUI)。源码模式为 webui/backend、webui；PyInstaller 冻结模式下
    模块的 __file__ 位于 _MEIPASS 根，数据文件解包在 _MEIPASS/backend 与 _MEIPASS/frontend。"""
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        mei = Path(sys._MEIPASS)
        backend = mei / 'backend' if (mei / 'backend' / 'ps').is_dir() else mei
        return backend, mei
    backend = Path(__file__).resolve().parent
    return backend, backend.parent


BACKEND, WEBUI = _dirs()
ROOT = WEBUI.parent
PS_SCRIPT = BACKEND / 'ps' / 'hf_web.ps1'

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')


class PsError(Exception):
    pass


def valid_name(name):
    return bool(name) and bool(NAME_RE.match(name))


def _session_env(strict=False):
    """当前登录服务器 profile 的运行时环境 + 会话内密码（env 传递，不落盘/不进命令行）。"""
    env = {}
    try:
        import profiles
        env.update(profiles.runtime_env())
        import auth
        env.update(auth.get_auth().session_env())
    except Exception:
        if strict:
            raise PsError('无法读取当前服务器会话，请重新登录')
    return env


def _options(use_session=True, extra_env=None, strict=False):
    kwargs = {}
    if os.name == 'nt':
        # 桌面 EXE（无控制台）模式下必须隐藏子进程控制台窗口
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs['startupinfo'] = si
        kwargs['creationflags'] = 0x08000000  # CREATE_NO_WINDOW
    envx = os.environ.copy()
    # 安装版自带 SSH.NET / Posh-SSH 模块（app/runtime/ssh），仅对本子进程优先注入模块路径，
    # 不修改用户或系统环境变量；找不到系统 Posh-SSH 时也能工作。
    try:
        roots = []
        for cand in (os.environ.get('HF_ASSISTANT_HOME'),
                     os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else '',
                     str(ROOT)):
            if not cand:
                continue
            p_ssh = Path(cand) / 'runtime' / 'ssh'
            if p_ssh.is_dir():
                sp = str(p_ssh)
                if sp not in roots:
                    roots.append(sp)
        if roots:
            old_mp = envx.get('PSModulePath') or ''
            envx['PSModulePath'] = ';'.join(roots + ([old_mp] if old_mp else []))
            envx['HF_BUNDLED_SSH'] = roots[0]
    except Exception:
        pass
    if use_session:
        envx.update(_session_env(strict=True) if strict else _session_env())
    if extra_env:
        for k, v in extra_env.items():
            if v is None:
                envx.pop(str(k), None)
            else:
                envx[str(k)] = str(v)
    kwargs['env'] = envx
    return kwargs


def run_ps(action, name='', node='', lines=0, offline=False, timeout=150, extra_env=None, use_session=True):
    """调用 hf_web.ps1，返回 data 字典；失败抛 PsError。"""
    if action not in ('info', 'ssh_test', 'nodes', 'node_top', 'task_probe', 'task_curves',
                      'task_log', 'packages', 'results', 'history', 'fetch', 'sync', 'submit', 'gpu_check',
                      'probe', 'verify', 'save_cred', 'clear_cred', 'ws', 'ws_submit', 'monitor', 'files_python', 'files_put', 'ws_list', 'ws_download', 'ws_submit_custom'):
        raise PsError('动作不在白名单: ' + str(action))
    if name and not valid_name(name):
        raise PsError('名称不合法')
    if node and not re.match(r'^node\d{2,3}$', node):
        raise PsError('节点名不合法')
    args = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
            '-File', str(PS_SCRIPT), '-Action', action]
    if name:
        args += ['-Name', name]
    if node:
        args += ['-Node', node]
    if lines:
        args += ['-Lines', str(int(lines))]
    if offline:
        args += ['-Offline']
    kwargs = _options(use_session, extra_env)
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout, cwd=str(WEBUI), **kwargs)
    except subprocess.TimeoutExpired:
        raise PsError('PowerShell 动作超时 (%ss)' % timeout)
    out = p.stdout.decode('utf-8', errors='replace')
    i = out.rfind('@@JSON@@')
    if i < 0:
        err = (out + p.stderr.decode('utf-8', errors='replace'))[-400:]
        raise PsError('PowerShell 无输出: ' + err)
    try:
        j = json.loads(out[i + 8:].strip().splitlines()[0])
    except Exception as e:
        raise PsError('PowerShell 输出解析失败: %s' % e)
    if not j.get('ok'):
        raise PsError(j.get('error') or 'PowerShell 动作失败')
    return j.get('data') or {}


def get_info():
    return run_ps('info', timeout=60)


# Single local desktop session. The browser worker has no write or command verbs.


def _decode_listing(line):
    if line.startswith(b'@@JSON@@'):
        raise PsError(json.loads(line[8:]).get('error') or 'SFTP 连接失败')
    if not line.startswith(b'@@LIST@@'):
        raise ConnectionError('SFTP 浏览连接已断开')
    path, raw = (base64.b64decode(v, validate=True).decode('utf-8')
                 for v in line[8:].rstrip(b'\r\n').split(b':', 1))
    if raw.startswith('ERR|'):
        raise PsError('SFTP 列表失败: ' + raw[4:])
    entries = []
    for row in raw.split('\n'):
        if not row:
            continue
        kind, size, stamp, name = row.split('|', 3)
        if kind == 'L' or name in ('.', '..'):
            continue
        try:
            stamp = datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone().strftime('%Y-%m-%d %H:%M:%S')
        except (ValueError, OverflowError, OSError):
            pass
        entries.append(dict(single=kind == 'S', name=name, type='dir' if kind == 'D' else 'file',
                            size=int(size), mtime=stamp))
    return dict(path=path, entries=entries)


class BrowseSession:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = None
        self.proc = self.owner = self.idle = None

    def _stop(self):
        if self.idle:
            self.idle.cancel()
            self.idle = None
        proc, self.proc, self.owner = self.proc, None, None
        if proc:
            try:
                proc.stdin.close()  # EOF releases SFTP and any forwarded port.
                proc.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
            finally:
                proc.stdout.close()

    def close(self, token=None):
        # A pending read must not hold logout until the network timeout.
        active = self.pending
        if active and (token is None or active[0] == token):
            active[1].set()
            try:
                active[2].kill()
            except OSError:
                pass
        with self.lock:
            if token is None or (self.owner and self.owner[1] == token):
                self._stop()

    def _expire(self):
        with self.lock:
            if self.idle is threading.current_thread():
                self._stop()

    def _request(self, path):
        proc = self.proc
        cancelled = threading.Event()
        self.pending = (self.owner[1], cancelled, proc)
        watchdog = threading.Timer(45, proc.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            proc.stdin.write(base64.b64encode(path.encode()) + b'\n')
            proc.stdin.flush()
            return _decode_listing(proc.stdout.readline())
        finally:
            watchdog.cancel()
            self.pending = None
            if cancelled.is_set():
                raise PsError('文件窗口已关闭')

    def listing(self, profile, token, path):
        import auth
        with self.lock:
            owner = (profile, token)
            if self.owner != owner:
                self._stop()
            for attempt in range(2):
                am = auth.get_auth()
                if not profile or not am.logged_in or am.offline or am.profile_id != profile:
                    self._stop()
                    raise PsError('服务器会话已更换，请重新打开文件窗口')
                reused = self.proc is not None
                try:
                    if not reused:
                        args = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
                                'Bypass', '-File', str(PS_SCRIPT), '-Action', 'files_browse']
                        self.proc = subprocess.Popen(args, cwd=str(WEBUI), stdin=subprocess.PIPE,
                                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                     **_options(strict=True))
                        self.owner = owner
                    result = self._request(path)
                except PsError:
                    self._stop()
                    raise
                except (OSError, ValueError) as exc:
                    self._stop()
                    if reused and not attempt:
                        continue
                    raise PsError('SFTP 浏览连接中断或超时，请刷新重试') from exc
                if self.idle:
                    self.idle.cancel()
                self.idle = threading.Timer(120, self._expire)
                self.idle.daemon = True
                self.idle.start()
                return result


browser = BrowseSession()
atexit.register(browser.close)
