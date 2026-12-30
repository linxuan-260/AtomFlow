# -*- coding: utf-8 -*-
"""AtomFlow（AtomFlow）Web UI — FastAPI 后端。

安全约束：
  * 仅监听 127.0.0.1:8765（由 start_webui.py 启动参数强制），并校验 Host / 来源地址；
  * 所有远端操作走 hf_web.ps1 白名单动作，后端不接受任意命令；
  * 不向浏览器返回密码、凭据、Token；仅返回主机指纹掩码；
  * 不提供任何终止任务的接口。
"""
import sys
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

import auth
import profiles
import ps_bridge
import service
import workspace
import uploads
import task_spec as ts

def _webui_dir():
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


BACKEND = Path(__file__).resolve().parent
WEBUI = _webui_dir()
FRONTEND = WEBUI / 'frontend'

app = FastAPI(title='AtomFlow', version='1.0.0', docs_url=None, redoc_url=None, openapi_url=None)

ALLOWED_HOSTS = {'127.0.0.1', 'localhost', '[::1]'}


@app.middleware('http')
async def loopback_guard(request: Request, call_next):
    host = (request.headers.get('host') or '').lower()
    hostname = host.rsplit(':', 1)[0] if not host.endswith(']') else host
    if host.startswith('['):
        hostname = host.split(']')[0] + ']'
    if hostname not in ALLOWED_HOSTS:
        return JSONResponse({'detail': '仅允许通过 127.0.0.1 / localhost 访问'}, status_code=403)
    client = request.client.host if request.client else ''
    if client not in ('127.0.0.1', '::1', 'localhost'):
        return JSONResponse({'detail': '仅允许本机回环地址访问'}, status_code=403)
    path = request.url.path or ''
    if path.startswith('/api/'):
        am = auth.get_auth()
        public = (path == '/api/health' or path.startswith('/api/auth/') or path.startswith('/api/servers')
                  or path == '/api/meta' or (path == '/api/settings' and request.method == 'GET'))
        if not public:
            if am.offline:
                offline_ok = (path.startswith('/api/history') or path.startswith('/api/results')
                              or path.startswith('/api/logs/recent'))
                if not offline_ok:
                    return JSONResponse({'detail': '当前为离线模式，仅可查看本地历史任务与计算结果', 'code': 'OFFLINE'}, status_code=403)
            elif not am.logged_in:
                return JSONResponse({'detail': '未登录，请先连接服务器', 'code': 'UNAUTHENTICATED'}, status_code=401)
    if request.method != 'GET' and path.startswith(('/api/auth/', '/api/servers')):
        await run_in_threadpool(ps_bridge.browser.close)
    resp = await call_next(request)
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['X-Frame-Options'] = 'DENY'
    return resp


@app.exception_handler(ps_bridge.PsError)
async def _ps_err(request: Request, exc: ps_bridge.PsError):
    return JSONResponse({'detail': str(exc)}, status_code=502)


_UPGRADE_BACKUP = {'done': False}


def _svc():
    try:
        profiles.ensure_initialized()
    except Exception:
        pass
    if not _UPGRADE_BACKUP['done']:
        _UPGRADE_BACKUP['done'] = True
        try:
            # 升级到多用户工作空间版本前自动备份本地配置（不含任何凭据文件，幂等）
            workspace.ensure_upgrade_backup(data_dir=service.DATA_DIR, root_dir=(service.os.environ.get('HF_ASSISTANT_HOME') or str(ps_bridge.ROOT)))
        except Exception:
            pass
    return service.get_service()


# --------------------------------------------------------------------------
# 登录 / 服务器配置管理
# --------------------------------------------------------------------------

@app.get('/api/auth/state')
def api_auth_state():
    return auth.get_auth().state()


@app.post('/api/auth/connect')
def api_auth_connect(body: dict):
    return auth.get_auth().connect(body or {})


@app.post('/api/auth/auto')
def api_auth_auto():
    return auth.get_auth().auto_login()


@app.post('/api/auth/offline')
def api_auth_offline():
    return auth.get_auth().enter_offline()


@app.post('/api/auth/logout')
def api_auth_logout(body: dict):
    clear = bool((body or {}).get('clearCredential'))
    return auth.get_auth().logout(clear)


@app.post('/api/auth/clear-credential')
def api_auth_clear_credential(body: dict):
    return auth.get_auth().clear_credential((body or {}).get('profile_id'))


@app.post('/api/auth/clear-fingerprint')
def api_auth_clear_fingerprint(body: dict):
    return auth.get_auth().clear_fingerprint((body or {}).get('profile_id'))


@app.get('/api/servers')
def api_servers():
    profiles.ensure_initialized()
    return profiles.list_public()


@app.post('/api/servers')
def api_servers_create(body: dict):
    return profiles.save_profile_api(body or {}, None)


@app.put('/api/servers/{sid}')
def api_servers_update(sid: str, body: dict):
    return profiles.save_profile_api(body or {}, sid)


@app.delete('/api/servers/{sid}')
def api_servers_delete(sid: str):
    res = profiles.delete_profile(sid)
    if res.get('ok'):
        am = auth.get_auth()
        if am.profile_id == sid or (profiles.active_profile() or {}).get('id') != sid:
            if am.profile_id == sid and not profiles.get_profile(sid):
                am.logged_in = False
                am.offline = False
                am.host_info = {}
                am.session_pwd.pop(sid, None)
                am.session_jump_pwd.pop(sid, None)
        res['state'] = am.state()
    return res


# --------------------------------------------------------------------------
# 通用计算任务：本地文件夹/ZIP/Shell 上传草稿、atomflow.json、自定义提交
# --------------------------------------------------------------------------
@app.post('/api/packages/draft')
def api_git_draft(body: dict):
    try:
        return _svc().git_draft(str(body.get('path') or ''), str(body.get('commit') or ''))
    except Exception as exc:
        return {'ok': False, 'error': '读取计算包失败：' + str(exc)}


@app.post('/api/uploads/init')
def api_upload_init(body: dict):
    try:
        return uploads.init_draft(str((body or {}).get('kind') or ''), str((body or {}).get('name') or ''))
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/uploads/{draft_id}/file')
async def api_upload_file(draft_id: str, request: Request, path: str = Query('')):
    try:
        data = await request.body()
        return uploads.add_file(draft_id, path, data)
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/uploads/{draft_id}/zip')
async def api_upload_zip(draft_id: str, request: Request):
    try:
        data = await request.body()
        return uploads.add_zip(draft_id, data)
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/uploads/{draft_id}/script')
def api_upload_script(draft_id: str, body: dict):
    try:
        return uploads.add_script(draft_id, str((body or {}).get('filename') or 'run.sh'), str((body or {}).get('content') or ''))
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.get('/api/uploads/{draft_id}')
def api_upload_state(draft_id: str):
    try:
        return uploads.state(draft_id)
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/uploads/{draft_id}/detect')
def api_upload_detect(draft_id: str, body: dict):
    try:
        b = body or {}
        return uploads.detect(draft_id, template_type=(b.get('template') or None), command=(b.get('command') or None),
                              resources=(b.get('resources') if isinstance(b.get('resources'), dict) else None),
                              description=(b.get('description') if 'description' in b else None))
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.put('/api/uploads/{draft_id}/spec')
def api_upload_spec(draft_id: str, body: dict):
    try:
        return uploads.update_spec(draft_id, (body or {}).get('spec') or body)
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/uploads/{draft_id}/discard')
def api_upload_discard(draft_id: str):
    try:
        return uploads.discard(draft_id)
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/tasks/custom/precheck')
def api_custom_precheck(body: dict):
    b = body or {}
    return _svc().custom_precheck(str(b.get('draftId') or ''), str(b.get('node') or ''))


@app.post('/api/tasks/custom/submit')
def api_custom_submit(body: dict):
    settings = service.load_settings()
    if not settings.get('allow_submit', True):
        raise HTTPException(403, '系统设置已禁用任务提交（allow_submit=false）')
    b = body or {}
    return _svc().submit_custom(str(b.get('draftId') or ''), str(b.get('node') or ''), str(b.get('token') or ''),
                                bool(b.get('confirm')), str(b.get('runCommand') or ''), bool(b.get('gpu_ack')))


# --------------------------------------------------------------------------
# SFTP 远程文件浏览器 / 本地下载 / GitHub 发布（分离）
# --------------------------------------------------------------------------
@app.post('/api/results/remote-list')
def api_results_remote_list(body: dict):
    b = body or {}
    try:
        return _svc().remote_list_files(str(b.get('name') or ''), b.get('taskUuid') or None,
                                        str(b.get('path') or ''), b.get('rules') or [])
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/results/download')
def api_results_download(body: dict):
    b = body or {}
    try:
        return _svc().download_task_files(str(b.get('name') or ''), b.get('taskUuid') or None,
                                          b.get('paths') or [], b.get('rules') or [])
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/results/github-preview')
def api_results_gh_preview(body: dict):
    b = body or {}
    try:
        return _svc().github_preview(str(b.get('name') or ''), b.get('taskUuid') or None,
                                     b.get('paths') or [], b.get('rules') or [])
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/results/github-publish')
def api_results_gh_publish(body: dict):
    b = body or {}
    try:
        return _svc().github_publish(str(b.get('name') or ''), str(b.get('taskUuid') or ''),
                                     b.get('paths') or [], b.get('rules') or [],
                                     token=str(b.get('token') or ''), confirm=bool(b.get('confirm')))
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# --------------------------------------------------------------------------
# 基础
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# 个人工作空间（多用户共享账户适配）
# --------------------------------------------------------------------------
@app.get('/api/workspace/state')
def api_workspace_state():
    return workspace.state(_svc())


def _file_action(action, **payload):
    return ps_bridge.run_ps(action, timeout=1800 if action == 'ws_download' else 150,
                            extra_env={'HF_WS_PAYLOAD_B64': workspace._b64_json(payload)})


def _valid_remote_file_name(name):
    """远程条目名校验；同时拒绝 Windows 无法安全保存的名字、保留设备名与控制字符。"""
    if not isinstance(name, str) or not name or len(name) > 255 or name in ('.', '..'):
        return False
    if any(ord(c) < 32 or c in '/\\:*?"<>|' for c in name):
        return False
    if name.endswith(' ') or name.endswith('.'):
        return False
    stem = name.split('.')[0].upper()
    if stem in ('CON', 'PRN', 'AUX', 'NUL') or (len(stem) == 4 and stem[:3] in ('COM', 'LPT') and stem[3] in '123456789'):
        return False
    return True


# One-use previews bind the exact invocation to the current server profile.
import secrets
import shlex
import threading

_script_previews = {}
_script_lock = threading.Lock()


def _script_request(svc, operation, path, name, body):
    import re
    node = body.get('node')
    info = svc.info()
    if (not isinstance(node, str) or not re.fullmatch(r'node\d{2,3}', node)
            or node == info.get('auth', {}).get('host')
            or node not in info.get('config', {}).get('allowedNodes', [])):
        raise HTTPException(400, '请选择白名单内的计算节点')
    cwd = 'cd -- ' + shlex.quote(path) + ' || exit 1\n'
    if operation == 'log':
        if not re.fullmatch(r'atomflow-[a-f0-9]{24}\.log', name):
            raise HTTPException(400, '请选择脚本运行日志')
        script = cwd + f'test -f {name} && test ! -L {name} && tail -c 8192 -- {name}'
    else:
        args = body.get('args', [])
        if (not name.endswith('.py') or not isinstance(args, list) or len(args) > 64
                or any(not isinstance(a, str) or not a or any(ord(c) < 32 for c in a) for a in args)
                or len(str(args).encode()) + len(path.encode()) > 4096):
            raise HTTPException(400, '仅支持 .py 文件和每行一个的普通参数')
        command = shlex.join(['python3', '-u', './' + name, *args])
        key = (auth.get_auth().profile_id, node, path, command)
        now = time.monotonic()
        with _script_lock:
            for token in list(_script_previews):
                if _script_previews[token][0] <= now:
                    del _script_previews[token]
            if operation == 'preview':
                if len(_script_previews) >= 64:
                    raise HTTPException(429, '请稍后重试')
                token = secrets.token_hex(16)
                log = 'atomflow-' + secrets.token_hex(12) + '.log'
                _script_previews[token] = (now + 120, key, log)
                return dict(token=token, command=command, log=log)
            entry = _script_previews.pop(str(body.get('token')), None)
            if not entry or entry[1] != key or body.get('confirm') is not True:
                raise HTTPException(409, '确认已失效，请重新预览')
            log = entry[2]
        target = shlex.quote('./' + name)
        worker = command + '\nrc=$?\nprintf "\\n[AtomFlow] exit=%s\\n" "$rc"\nexit "$rc"'
        script = cwd + f"""umask 077
set -C
test -f {target} && test ! -L {target} && test -r {target} || exit 2
command -v python3 >/dev/null && command -v nohup >/dev/null || exit 3
exec 3>{log} || exit 4
CUDA_VISIBLE_DEVICES='' nohup bash -c {shlex.quote(worker)} </dev/null >&3 2>&1 3>&- &
echo PID=$!
"""
    return ps_bridge.run_ps('files_python', node=node, timeout=60,
                            extra_env={'HF_WS_PAYLOAD_B64': workspace._b64_json({'script': script})})


@app.post('/api/files/{operation}')
def manage_files(operation: str, body: dict, request: Request):
    import base64
    import posixpath
    import shutil
    import tempfile

    if request.headers.get('x-atomflow-files') != '1':
        raise HTTPException(403, '请从远程文件窗口操作')
    svc = _svc()
    if auth.get_auth().offline or getattr(svc, 'mock', False):
        raise HTTPException(403, '请连接真实服务器后操作')
    token = body.get('browser')
    if token is not None and (not isinstance(token, str) or len(token) != 32 or not token.isalnum()):
        raise HTTPException(400, '文件窗口标识无效')
    if operation == 'close' and token:
        ps_bridge.browser.close(token)
        return {'ok': True}
    path = body.get('path')
    if not path and operation == 'list' and not token:
        try:
            path = workspace.browse_remote(svc).get('path')
        except Exception:
            # 未配置工作空间或工作空间路径不可用时，独立文件管理器仍可从根目录开始。
            path = '/'
    home = operation == 'list' and token and path == ''
    if home:
        path = '/'
    if (not isinstance(path, str) or not path.startswith('/') or '..' in path.split('/')
            or any(ord(c) < 32 for c in path)):
        raise HTTPException(400, '请输入远程绝对目录')
    path = posixpath.normpath('/' + path.lstrip('/'))
    if operation == 'list':
        if token:
            result = ps_bridge.browser.listing(auth.get_auth().profile_id, token, '' if home else path)
            path = result['path']
        else:
            result = _file_action('ws_list', taskDir=path, relPath='')
        entries = result.get('entries') or []
        if any(e.get('single') for e in entries):
            raise HTTPException(400, '请输入目录路径')
        return {'path': path, 'parent': posixpath.dirname(path),
                'entries': sorted(entries, key=lambda e: (e['type'] != 'dir', e['name'].casefold()))}

    name = body.get('name')
    if not _valid_remote_file_name(name):
        raise HTTPException(400, '文件名无效（不支持路径分隔符、Windows 非法字符或保留设备名）')
    if operation in ('preview', 'run', 'log'):
        return _script_request(svc, operation, path, name, body)
    if operation == 'download':
        root = Path.home() / 'Downloads' / 'AtomFlow'
        root.mkdir(parents=True, exist_ok=True)
        dest = tempfile.mkdtemp(dir=str(root), prefix='transfer-')
        try:
            return _file_action('ws_download', taskDir=path, files=[name], destDir=dest)
        except Exception:
            try:
                shutil.rmtree(dest)
            except Exception:
                pass
            raise
    if operation != 'upload':
        raise HTTPException(404, '未知操作')
    try:
        data = base64.b64decode(body.get('data'), validate=True)
    except (TypeError, ValueError):
        raise HTTPException(400, '文件内容无效')
    if len(data) > 16 * 1024 * 1024:
        raise HTTPException(413, '单文件上传上限为 16 MiB')
    with tempfile.TemporaryDirectory() as temp:
        local = Path(temp) / 'payload.bin'
        local.write_bytes(data)
        try:
            return _file_action('files_put', local=str(local), remote=posixpath.join(path, name))
        except ps_bridge.PsError as exc:
            raise HTTPException(409, '上传未确认，请刷新检查同名文件、目录权限和连接。' + str(exc)) from exc


@app.post('/api/workspace/browse')
def api_workspace_browse(body: dict):
    try:
        return workspace.browse_remote(_svc(), (body or {}).get('path'))
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/workspace/local_browse')
def api_workspace_local_browse(body: dict):
    try:
        return workspace.local_browse((body or {}).get('path'))
    except Exception as e:
        return {'ok': False, 'error': str(e)}


@app.post('/api/workspace/setup')
def api_workspace_setup(body: dict):
    return workspace.setup(_svc(), body or {})


@app.post('/api/workspace/activate')
def api_workspace_activate(body: dict):
    return workspace.activate(_svc(), str((body or {}).get('uuid') or ''))


@app.get('/api/health')
def health():
    return {'ok': True, 'time': time.time()}


@app.get('/api/meta')
def meta():
    profiles.ensure_initialized()
    svc = _svc()
    settings = service.load_settings()
    info = svc.info()
    return {
        'app': 'AtomFlow', 'version': info.get('version', '1.0.0'),
        'mock': bool(getattr(svc, 'mock', False)),
        'auth': info.get('auth') or {},
        'config': info.get('config') or {},
        'taskCount': info.get('taskCount', 0),
        'settings': settings,
        'serverTime': time.time(),
    }


@app.get('/api/settings')
def get_settings():
    s = service.load_settings()
    s['mockEnv'] = bool(service.os.environ.get('HF_WEB_MOCK'))
    return s


@app.post('/api/settings')
def set_settings(patch: dict):
    if service.os.environ.get('HF_WEB_MOCK', '') in ('1', 'true', 'True'):
        raise HTTPException(400, '当前由环境变量 HF_WEB_MOCK 强制模拟模式，设置不可更改')
    new = service.save_settings(patch or {})
    return new


# --------------------------------------------------------------------------
# 节点 / GPU
# --------------------------------------------------------------------------

@app.get('/api/nodes')
def api_nodes(force: int = 0):
    return _svc().nodes(force=bool(force))


@app.get('/api/nodes/{node}/top')
def api_node_top(node: str):
    svc = _svc()
    try:
        out = svc.node_top(node)
    except ps_bridge.PsError:
        raise
    return {'node': node, 'out': out or ''}


@app.get('/api/gpu')
def api_gpu():
    nd = _svc().nodes()
    items = []
    for n in nd.get('nodes', []):
        if not n.get('online'):
            continue
        for g in n.get('gpus', []):
            items.append({
                'node': n['node'], 'model': n.get('model', ''), 'index': g['index'],
                'name': g['name'], 'util': g['util'], 'mem_used': g['mem_used'],
                'mem_total': g['mem_total'], 'temp': g['temp'],
                'mem_pct': round(100.0 * g['mem_used'] / g['mem_total'], 1) if g['mem_total'] else 0.0,
                'apps': n.get('gpu_apps', []),
            })
    return {'gpus': items, 'generated_at': nd.get('generated_at')}


@app.get('/api/monitor')
def api_monitor(mode: str = 'auto'):
    if mode not in ('auto', 'ssh'):
        raise HTTPException(400, '未知监控模式')
    if getattr(_svc(), 'mock', False):
        from mock import NODES_BASE
        lines = ['ACCOUNT|demo', 'MODE|' + ('ssh' if mode == 'ssh' else 'slurm')]
        for host, online, load, mem, free, gpu, vasp, gpumd in NODES_BASE:
            if not online:
                lines.append('DOWN|' + host)
            elif mode == 'ssh':
                lines.append(f'SSH|{host}|STAT|{load}|80|{int(free*1024)}|{gpu[1] if gpu else ""}')
            else:
                busy = vasp + gpumd
                lines.append(f'NODE|{host}|{"mixed" if busy else "idle"}|{busy}/{40-busy}/0/40|{int(mem*1024)}|{"gpu:1" if gpu else ""}')
        lines.append('SSH|node05|PROC|12|10|3600|gpumd|sample' if mode == 'ssh' else
                     'JOB|10|RUNNING|1:00:00|3:00:00|node05|2|sample')
        raw = '\n'.join(lines)
    else:
        raw = ps_bridge.run_ps('monitor', name=mode, timeout=40).get('raw') or ''
    try:
        return service.parsers.parse_monitor(raw)
    except ValueError as exc:
        raise HTTPException(502, str(exc))


@app.get('/api/overview')
def api_overview(force: int = 0, resources_only: int = 0):
    svc = _svc()
    if resources_only and isinstance(svc, service.LiveService):
        nd = svc.nodes(force=bool(force), quick=True)
        info = svc._info[1] or {}
    else:
        nd = svc.nodes(force=bool(force))
        info = svc.info()
    tasks = [] if resources_only else svc.tasks(force=bool(force))
    nodes = nd.get('nodes', [])
    online = [n for n in nodes if n.get('online')]
    cpu_vals = [n.get('cpu_pct') or 0 for n in online]
    cores_total = sum(n.get('phys') or 0 for n in online)
    cores_busy = sum(n.get('cores_busy') or 0 for n in online)
    gpus = []
    for n in online:
        for g in n.get('gpus', []):
            gpus.append({'node': n['node'], 'name': g['name'], 'util': g['util'],
                         'mem_used': g['mem_used'], 'mem_total': g['mem_total'], 'temp': g['temp']})
    gpu_util = round(sum(g['util'] for g in gpus) / len(gpus), 1) if gpus else None
    gpu_mem_used = sum(g['mem_used'] for g in gpus)
    gpu_mem_total = sum(g['mem_total'] for g in gpus)
    running = [t for t in tasks if t.get('status') == 'running']
    completed = [t for t in tasks if t.get('status') == 'completed']
    failed = [t for t in tasks if t.get('status') == 'failed']
    stalled = [t for t in tasks if t.get('status') == 'stalled']
    unreachable = [t for t in tasks if t.get('status') == 'unreachable']
    # 共享盘：匹配 server.base 的挂载点
    disks = nd.get('disks', [])
    base = (info.get('config') or {}).get('base') or ''
    shared = None
    for d in disks:
        if base and base.startswith(d['mount']):
            shared = d
            break
    if not shared and disks:
        shared = disks[0]
    procs_total = sum((n.get('compute') or {}).get('total') or 0 for n in online)
    return {
        'generatedAt': time.time(),
        'nodes': {
            'total': len(nodes), 'online': len(online), 'offline': [n['node'] for n in nodes if not n.get('online')],
            'cpuAvgPct': round(sum(cpu_vals) / len(cpu_vals), 1) if cpu_vals else 0.0,
            'coresTotal': cores_total, 'coresBusy': round(cores_busy, 1),
            'computeProcs': procs_total,
            'list': [{'node': n['node'], 'online': n.get('online'), 'cpuPct': n.get('cpu_pct'),
                      'memPct': n.get('mem_pct'), 'memUsedGb': n.get('mem_used_gb'), 'memTotalGb': n.get('mem_total_gb'),
                      'phys': n.get('phys'), 'load1': n.get('load1'),
                      'gpu': (n['gpus'][0] if n.get('gpus') else None),
                      'computeTotal': (n.get('compute') or {}).get('total', 0)}
                     for n in nodes],
        },
        'gpu': {
            'count': len(gpus), 'utilAvg': gpu_util,
            'memUsed': gpu_mem_used, 'memTotal': gpu_mem_total,
            'memPct': round(100.0 * gpu_mem_used / gpu_mem_total, 1) if gpu_mem_total else 0.0,
            'list': gpus,
        },
        'tasks': {
            'total': len(tasks), 'running': len(running), 'completed': len(completed),
            'failed': len(failed), 'stalled': len(stalled), 'unreachable': len(unreachable),
            'runningList': running, 'recent': tasks[:8],
        },
        'disk': shared,
        'disks': disks,
    }


# --------------------------------------------------------------------------
# 任务
# --------------------------------------------------------------------------

@app.get('/api/tasks')
def api_tasks(force: int = 0):
    return {'tasks': _svc().tasks(force=bool(force)), 'time': time.time()}


@app.get('/api/tasks/{name}')
def api_task(name: str, taskUuid: str = ''):
    if not ps_bridge.valid_name(name):
        raise HTTPException(400, '任务名不合法')
    t = _svc().task(name, taskUuid or None)
    if not t:
        raise HTTPException(404, '未找到任务')
    return t


@app.get('/api/anomalies')
def api_anomalies():
    svc = _svc()
    fn = getattr(svc, 'anomalies', None)
    items = fn() if callable(fn) else []
    return {'anomalies': items, 'time': time.time()}


@app.get('/api/tasks/{name}/log')
def api_task_log(name: str, lines: int = Query(200, ge=20, le=2000), taskUuid: str = ''):
    if not ps_bridge.valid_name(name):
        raise HTTPException(400, '任务名不合法')
    try:
        return _svc().task_log(name, lines, task_uuid=taskUuid or None)
    except TypeError:
        return _svc().task_log(name, lines)


@app.get('/api/tasks/{name}/curves')
def api_task_curves(name: str, lines: int = Query(1500, ge=50, le=4000), taskUuid: str = ''):
    if not ps_bridge.valid_name(name):
        raise HTTPException(400, '任务名不合法')
    try:
        return _svc().task_curves(name, lines, task_uuid=taskUuid or None)
    except TypeError:
        return _svc().task_curves(name, lines)


@app.post('/api/tasks/submit/precheck')
def api_submit_precheck(body: dict):
    pkg = str(body.get('package') or '')
    node = str(body.get('node') or '')
    return _svc().submit_precheck(pkg, node)


@app.post('/api/tasks/submit')
def api_submit(body: dict):
    settings = service.load_settings()
    if not settings.get('allow_submit', True):
        raise HTTPException(403, '系统设置已禁用任务提交（allow_submit=false）')
    pkg = str(body.get('package') or '')
    node = str(body.get('node') or '')
    token = str(body.get('token') or '')
    confirm = bool(body.get('confirm'))
    gpu_ack = bool(body.get('gpu_ack'))
    return _svc().submit(pkg, node, token, confirm, gpu_ack)


# --------------------------------------------------------------------------
# 计算包 / 结果 / 历史 / 同步
# --------------------------------------------------------------------------

@app.get('/api/packages')
def api_packages(force: int = 0):
    return _svc().packages(force=bool(force))


@app.get('/api/results')
def api_results(force: int = 0):
    return _svc().results(force=bool(force))


@app.get('/api/history')
def api_history():
    svc = _svc()
    h = svc.history()
    am = auth.get_auth()
    if am.offline:
        tasks = []
        for r in (h.get('tasks') or []):
            tasks.append({
                'name': r.get('name', ''), 'node': r.get('node', ''), 'startTime': r.get('time', ''),
                'status': 'inactive', 'stageText': '离线模式 · 本地记录', 'elapsedText': '—',
                'progress': None, 'progressKnown': False, 'etaText': '—', 'reason': '',
                'offlineLocal': True,
            })
    else:
        try:
            tasks = svc.tasks()
        except Exception:
            tasks = []
    return {'tasks': tasks, 'results': h.get('results') or {}, 'logTail': h.get('logTail') or '',
            'offline': bool(am.offline)}


@app.post('/api/actions/fetch')
def api_fetch(body: dict):
    pkg = str(body.get('package') or '')
    offline = bool(body.get('offline'))
    if not ps_bridge.valid_name(pkg):
        raise HTTPException(400, '包名不合法')
    return _svc().fetch_result(pkg, offline)


@app.post('/api/actions/sync')
def api_sync():
    return _svc().sync()


@app.get('/api/logs/recent')
def api_logs_recent():
    h = _svc().history()
    return {'logTail': h.get('logTail') or ''}


# --------------------------------------------------------------------------
# 静态前端（必须在 API 路由之后挂载）
# --------------------------------------------------------------------------

if FRONTEND.exists():
    if not getattr(sys,'frozen',False):
        sys.path.insert(0,str(WEBUI.parent/'next'))
    import studio_api
    app.include_router(studio_api.router)
    app.mount('/', StaticFiles(directory=str(FRONTEND), html=True), name='frontend')
