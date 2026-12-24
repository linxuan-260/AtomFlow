# -*- coding: utf-8 -*-
r"""AtomFlow 服务器配置管理（多套服务器 profile）。

存储位置（绝不写入仓库/工作区源码）：
  %USERPROFILE%\\.hf_assistant\servers.json            —— 服务器配置元数据（无密码）
  %USERPROFILE%\\.hf_assistant\active_config.json      —— 当前生效配置（hf_web.ps1 / hf.ps1 读取，无密码）
  %USERPROFILE%\\.hf_assistant\servers\\<id>\\cred.xml   —— DPAPI 加密凭据（Export-Clixml）
  %USERPROFILE%\\.hf_assistant\\servers\\<id>\\hostfingerprint.txt —— 该服务器独立主机指纹
  %USERPROFILE%\\.hf_assistant\\servers\\<id>\\jump_cred.xml / jump_fingerprint.txt —— 跳板机独立凭据/指纹
测试可用环境变量 HF_ASSISTANT_DIR 覆盖用户目录。
"""
import base64
import json
import archive_git
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

DATA_HOME = Path(os.environ.get('HF_ASSISTANT_DIR')
                 or (Path(os.environ.get('USERPROFILE') or str(Path.home())) / '.hf_assistant'))
SERVERS_FILE = DATA_HOME / 'servers.json'
ACTIVE_CONFIG = DATA_HOME / 'active_config.json'
SERVERS_DIR = DATA_HOME / 'servers'
LEGACY_CRED = DATA_HOME / 'cred.xml'
LEGACY_FP = DATA_HOME / 'hostfingerprint.txt'

ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{1,31}$')
NODE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$')
HOST_RE = re.compile(r'^[^\s/\\\\]+$')
FP_RE = re.compile(r'^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){31}$')

_LOCK = threading.RLock()


class ProfileError(Exception):
    pass


def _root():
    env = os.environ.get('HF_ASSISTANT_HOME')
    if env and (Path(env) / 'config.json').exists():
        return Path(env)
    p = Path(__file__).resolve().parent.parent.parent
    if (p / 'config.json').exists():
        return p
    return Path(env) if env else p


def _is_mock():
    return os.environ.get('HF_WEB_MOCK', '') in ('1', 'true', 'True')


def _atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp-%d' % os.getpid())
    tmp.write_text(text, encoding='utf-8')
    try:
        os.replace(str(tmp), str(path))
    except Exception:
        try:
            tmp.unlink()
        except Exception:
            pass
        raise


def _legacy_config():
    try:
        cfg = json.loads((_root() / 'config.json').read_text(encoding='utf-8'))
        if isinstance(cfg, dict):
            return cfg
    except Exception:
        pass
    return {}


def _default_local_root():
    cfg = _legacy_config()
    return str(cfg.get('localRoot') or '')


def profile_dir(pid):
    if not ID_RE.match(str(pid or '')):
        raise ProfileError('服务器 ID 不合法')
    return SERVERS_DIR / pid


def _b64(s):
    if not s:
        return ''
    return base64.b64encode(str(s).encode('utf-8')).decode('ascii')


# ---------------------------------------------------------------------------
# 存储读写
# ---------------------------------------------------------------------------

def _load_store():
    try:
        if SERVERS_FILE.exists():
            j = json.loads(SERVERS_FILE.read_text(encoding='utf-8'))
            if isinstance(j, dict) and isinstance(j.get('servers'), list):
                return j
    except Exception:
        pass
    return {'version': 1, 'activeId': '', 'servers': []}


def _save_store(store):
    _atomic_write(SERVERS_FILE, json.dumps(store, ensure_ascii=False, indent=2))


def _normalize_jump(j):
    j = j if isinstance(j, dict) else {}
    jp = j.get('port', 22)
    try:
        jp = int(jp)
    except Exception:
        jp = 22
    return {
        'enabled': bool(j.get('enabled')),
        'host': str(j.get('host') or '').strip(),
        'port': max(1, min(65535, jp)),
        'user': str(j.get('user') or '').strip(),
    }


def normalize(raw, existing=None):
    """校验并补全一套服务器配置；不修改传入字典。"""
    raw = raw if isinstance(raw, dict) else {}
    base_legacy = _legacy_config()
    srv_legacy = base_legacy.get('server') or {}
    ex = existing or {}

    def pick(k, default=''):
        if k in raw and raw[k] is not None:
            return raw[k]
        if k in ex and ex[k] is not None:
            return ex[k]
        return default

    name = str(pick('name', '') or '').strip()[:64]
    if not name:
        name = str(raw.get('host') or ex.get('host') or '未命名服务器').strip()[:64]
    host = str(pick('host', '')).strip()
    if not host or not HOST_RE.match(host) or len(host) > 255:
        raise ProfileError('服务器地址不合法（不能为空、不能包含空白或斜杠）')
    try:
        port = int(pick('port', 22))
    except Exception:
        raise ProfileError('SSH 端口必须是 1-65535 的整数')
    if port < 1 or port > 65535:
        raise ProfileError('SSH 端口必须是 1-65535 的整数')
    user = str(pick('user', '')).strip()
    if not user or re.search(r'[\s\x00-\x1f]', user) or len(user) > 64:
        raise ProfileError('用户名不合法')
    auth = str(pick('authMethod', 'password') or 'password')
    if auth not in ('password',):
        raise ProfileError('当前仅支持密码认证（SSH.NET PasswordAuthentication）')

    jump = _normalize_jump(pick('jump', {}))
    if jump['enabled']:
        if not jump['host'] or not HOST_RE.match(jump['host']):
            raise ProfileError('跳板机地址不合法')
        if not jump['user']:
            raise ProfileError('跳板机用户名不能为空')

    nodes_in = pick('nodes', None)
    if isinstance(nodes_in, str):
        nodes_in = re.split(r'[\s,;，；]+', nodes_in)
    if nodes_in is None:
        nodes_in = []
    if not nodes_in and not existing and not raw.get('nodes'):
        # 新服务器未填节点：默认沿用旧 config.json 的 allowedNodes
        nodes_in = list(base_legacy.get('allowedNodes') or [])
    nodes = []
    for n in nodes_in:
        n = str(n or '').strip()
        if not n:
            continue
        if not NODE_RE.match(n) or n.lower() == 'admin':
            raise ProfileError('计算节点名不合法: ' + n[:40])
        if n not in nodes:
            nodes.append(n)
    if len(nodes) > 128:
        raise ProfileError('计算节点数量过多（最多 128 个）')

    remote_base = str(pick('remoteBase', srv_legacy.get('base', '')) or '').strip()
    if not remote_base.startswith('/') or re.search(r'[\x00-\x1f]', remote_base) or len(remote_base) > 512:
        raise ProfileError('远程工作目录必须是绝对路径（以 / 开头）')
    if len(remote_base) > 1:
        remote_base = remote_base.rstrip('/')

    incoming = str(pick('remoteIncoming', srv_legacy.get('incoming', 'incoming')) or 'incoming').strip()
    runs = str(pick('remoteRuns', srv_legacy.get('runs', 'runs')) or 'runs').strip()
    for nm, val in (('incoming', incoming), ('runs', runs)):
        if not val or '/' in val or val in ('.', '..'):
            raise ProfileError('远程子目录名不合法: ' + nm)

    def local_dir(key, legacy_key=None, default=''):
        v = pick(key, ex.get(key, base_legacy.get(legacy_key or key, default)) if not raw else raw.get(key, ex.get(key, '')))
        if key not in raw and key not in ex:
            v = base_legacy.get(legacy_key or key, default)
        v = str(v or '').strip()
        if re.search(r'[\x00-\x1f]', v) or len(v) > 512:
            raise ProfileError('本地目录不合法: ' + key)
        return v

    local_root = local_dir('localRoot')
    pkg_dir = local_dir('pkgDir')
    result_dir = local_dir('resultDir')
    backup_dir = local_dir('backupDir')

    repo = str(pick('repo', base_legacy.get('repo', '')) or '').strip()
    if repo and not re.match(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$', repo):
        raise ProfileError('GitHub 仓库格式应为 owner/repo（可留空）')
    branch = str(pick('branch', base_legacy.get('branch', 'main')) or 'main').strip()
    if not re.match(r'^[A-Za-z0-9_./-]{1,64}$', branch):
        raise ProfileError('GitHub 分支名不合法')
    repo_dir = local_dir('repoDir', 'repoDir', '')
    # 兼容旧配置：已有服务器配置缺少 repoPath 时保留旧上传目录「计算结果」；
    # 新建服务器配置默认使用通用目录 results（可按各自仓库结构修改，留空=仓库根目录）。
    if ex:
        repo_default = base_legacy.get('repoPath') if base_legacy.get('repoPath') is not None else (ex.get('repoPath') if ex.get('repoPath') is not None else '计算结果')
    else:
        repo_default = 'results'
    repo_path_raw = pick('repoPath', repo_default)
    try:
        repo_path = archive_git.normalize_repo_path(repo_path_raw)
    except ValueError as e:
        raise ProfileError('GitHub 上传目录不合法: %s' % e)

    def prog(key):
        v = pick(key, ex.get(key, ''))
        v = str(v or '').strip()
        if re.search(r'[\x00-\x1f]', v) or len(v) > 512:
            raise ProfileError('程序路径不合法: ' + key)
        return v

    gpumd_path = prog('gpumdPath')
    vasp_path = prog('vaspPath')

    now = time.time()
    out = {
        'id': str(pick('id', '') or ''),
        'name': name,
        'host': host,
        'port': port,
        'user': user,
        'authMethod': auth,
        'jump': jump,
        'nodes': nodes,
        'remoteBase': remote_base,
        'remoteIncoming': incoming,
        'remoteRuns': runs,
        'localRoot': local_root,
        'pkgDir': pkg_dir,
        'resultDir': result_dir,
        'backupDir': backup_dir,
        'repo': repo,
        'branch': branch,
        'repoDir': repo_dir,
        'repoPath': repo_path,
        'gpumdPath': gpumd_path,
        'vaspPath': vasp_path,
        'rememberPassword': bool(pick('rememberPassword', False)),
        'autoLogin': bool(pick('autoLogin', False)),
        'createdAt': float(ex.get('createdAt') or pick('createdAt', 0) or now),
        'updatedAt': now,
    }
    if ex.get('legacy'):
        out['legacy'] = True
    if ex.get('_mockCred'):
        out['_mockCred'] = True
    if ex.get('_mockJumpCred'):
        out['_mockJumpCred'] = True
    return out


def runtime_config(p):
    """把 profile 转成 hf_web.ps1 / hf.ps1 读取的 config.json 形状（不含密码）。"""
    return {
        'repo': p.get('repo', ''), 'branch': p.get('branch', 'main'),
        'repoDir': p.get('repoDir', ''), 'repoPath': p.get('repoPath', '计算结果'), 'localRoot': p.get('localRoot', ''),
        'pkgDir': p.get('pkgDir', ''), 'resultDir': p.get('resultDir', ''),
        'backupDir': p.get('backupDir', ''),
        'server': {
            'host': p.get('host', ''), 'port': int(p.get('port') or 22), 'user': p.get('user', ''),
            'base': p.get('remoteBase', ''), 'incoming': p.get('remoteIncoming', 'incoming'),
            'runs': p.get('remoteRuns', 'runs'),
            'jumpEnabled': bool((p.get('jump') or {}).get('enabled')),
            'jumpHost': (p.get('jump') or {}).get('host', ''),
            'jumpPort': int((p.get('jump') or {}).get('port') or 22),
            'jumpUser': (p.get('jump') or {}).get('user', ''),
        },
        'programs': {'gpumd': p.get('gpumdPath', ''), 'vasp': p.get('vaspPath', '')},
        'allowedNodes': list(p.get('nodes') or []),
        'profileId': p.get('id', ''), 'profileName': p.get('name', ''),
    }


def write_runtime_config(p):
    d = profile_dir(p['id'])
    d.mkdir(parents=True, exist_ok=True)
    f = d / 'runtime_config.json'
    _atomic_write(f, json.dumps(runtime_config(p), ensure_ascii=False, indent=2))
    return f


def write_active_config(p):
    f = profile_dir(p['id']) / 'runtime_config.json'
    if not f.exists():
        f = write_runtime_config(p)
    _atomic_write(ACTIVE_CONFIG, f.read_text(encoding='utf-8'))
    return ACTIVE_CONFIG


def active_profile():
    with _LOCK:
        store = _load_store()
        aid = store.get('activeId') or ''
        for p in store.get('servers', []):
            if p.get('id') == aid:
                return p
        return None


def get_profile(pid):
    with _LOCK:
        if not pid or not ID_RE.match(str(pid)):
            return None
        for p in _load_store().get('servers', []):
            if p.get('id') == pid:
                return p
        return None


def profile_env(p, pwd_b64='', jump_b64=''):
    """构造 PowerShell 子进程环境：使用该 profile 的运行时配置与独立凭据目录。"""
    cfg = write_runtime_config(p)
    env = {'HF_ACTIVE_CONFIG': str(cfg), 'HF_ACTIVE_CRED_DIR': str(profile_dir(p['id']))}
    if pwd_b64:
        env['HF_LOGIN_PWD_B64'] = pwd_b64
    if jump_b64:
        env['HF_JUMP_PWD_B64'] = jump_b64
    return env


def runtime_env():
    """当前生效 profile 的环境（供 ps_bridge 每次调用 hf_web.ps1 使用）。"""
    with _LOCK:
        p = active_profile()
        if p:
            write_active_config(p)
            return {'HF_ACTIVE_CONFIG': str(ACTIVE_CONFIG), 'HF_ACTIVE_CRED_DIR': str(profile_dir(p['id']))}
    # 无任何 profile 时退回旧版 config.json / 旧凭据目录（保持兼容）
    return {'HF_ACTIVE_CONFIG': str(_root() / 'config.json'), 'HF_ACTIVE_CRED_DIR': str(DATA_HOME)}


# ---------------------------------------------------------------------------
# 凭据/指纹文件（均位于用户目录，不进入源码）
# ---------------------------------------------------------------------------

def has_cred(pid, p=None):
    p = p or get_profile(pid)
    if p and p.get('_mockCred') and _is_mock():
        return True
    try:
        return (profile_dir(pid) / 'cred.xml').exists()
    except Exception:
        return False


def has_jump_cred(pid, p=None):
    p = p or get_profile(pid)
    if p and p.get('_mockJumpCred') and _is_mock():
        return True
    try:
        return (profile_dir(pid) / 'jump_cred.xml').exists()
    except Exception:
        return False


def _read_fp(path):
    try:
        if path.exists():
            v = path.read_text(encoding='ascii', errors='ignore').strip()
            if FP_RE.match(v):
                return v.upper()
    except Exception:
        pass
    return ''


def get_fingerprint(pid, p=None):
    p = p or get_profile(pid)
    if p and p.get('_mockFingerprint') and _is_mock():
        return str(p.get('_mockFingerprint')).upper()
    try:
        return _read_fp(profile_dir(pid) / 'hostfingerprint.txt')
    except Exception:
        return ''


def get_jump_fingerprint(pid, p=None):
    p = p or get_profile(pid)
    if p and p.get('_mockJumpFingerprint') and _is_mock():
        return str(p.get('_mockJumpFingerprint')).upper()
    try:
        return _read_fp(profile_dir(pid) / 'jump_fingerprint.txt')
    except Exception:
        return ''


def write_fingerprints(pid, fp, jump_fp=''):
    d = profile_dir(pid)
    d.mkdir(parents=True, exist_ok=True)
    if fp:
        if not FP_RE.match(fp):
            raise ProfileError('主机指纹格式不合法')
        _atomic_write(d / 'hostfingerprint.txt', fp.upper() + '\n')
    if jump_fp:
        if not FP_RE.match(jump_fp):
            raise ProfileError('跳板机指纹格式不合法')
        _atomic_write(d / 'jump_fingerprint.txt', jump_fp.upper() + '\n')


def clear_fingerprints(pid):
    with _LOCK:
        p = get_profile(pid)
        d = profile_dir(pid)
        for nm in ('hostfingerprint.txt', 'jump_fingerprint.txt'):
            try:
                (d / nm).unlink()
            except FileNotFoundError:
                pass
        if p:
            for k in ('_mockFingerprint', '_mockJumpFingerprint'):
                if k in p:
                    p.pop(k, None)
            _save_store(_load_store_updated(pid, p))


def clear_credentials(pid):
    """删除该服务器的 DPAPI 凭据与跳板机凭据，并关闭记住密码。"""
    with _LOCK:
        d = profile_dir(pid)
        for nm in ('cred.xml', 'jump_cred.xml'):
            try:
                (d / nm).unlink()
            except FileNotFoundError:
                pass
        p = get_profile(pid)
        if p:
            p['rememberPassword'] = False
            p['autoLogin'] = False
            p.pop('_mockCred', None)
            p.pop('_mockJumpCred', None)
            _save_store(_load_store_updated(pid, p))


def save_credentials(pid, password='', jump_password=''):
    """通过 PowerShell DPAPI（Export-Clixml）保存密码；禁止明文落盘。"""
    p = get_profile(pid)
    if not p:
        raise ProfileError('服务器配置不存在')
    if _is_mock():
        with _LOCK:
            p2 = get_profile(pid)
            if password:
                p2['_mockCred'] = True
            if jump_password:
                p2['_mockJumpCred'] = True
            _save_store(_load_store_updated(pid, p2))
        return True
    import ps_bridge
    env = profile_env(p, _b64(password) if password else '', _b64(jump_password) if jump_password else '')
    ps_bridge.run_ps('save_cred', extra_env=env, use_session=False, timeout=60)
    return True


# ---------------------------------------------------------------------------
# 初始化 / 旧版配置迁移（保留已有凭据与指纹，不删除旧文件）
# ---------------------------------------------------------------------------

def ensure_initialized():
    with _LOCK:
        store = _load_store()
        if not store.get('servers'):
            cfg = _legacy_config()
            srv = cfg.get('server') or {}
            pid = 'legacy'
            d = profile_dir(pid)
            d.mkdir(parents=True, exist_ok=True)
            copied_cred = False
            copied_jump = False
            if LEGACY_CRED.exists():
                try:
                    shutil.copy2(str(LEGACY_CRED), str(d / 'cred.xml'))
                    copied_cred = True
                except Exception:
                    copied_cred = False
            if (DATA_HOME / 'jump_cred.xml').exists():
                try:
                    shutil.copy2(str(DATA_HOME / 'jump_cred.xml'), str(d / 'jump_cred.xml'))
                    copied_jump = True
                except Exception:
                    copied_jump = False
            if LEGACY_FP.exists():
                try:
                    fp_txt = LEGACY_FP.read_text(encoding='ascii', errors='ignore').strip()
                    if FP_RE.match(fp_txt):
                        (d / 'hostfingerprint.txt').write_text(fp_txt.upper() + '\n', encoding='ascii')
                except Exception:
                    pass
            if (DATA_HOME / 'jump_fingerprint.txt').exists():
                try:
                    jf = (DATA_HOME / 'jump_fingerprint.txt').read_text(encoding='ascii', errors='ignore').strip()
                    if FP_RE.match(jf):
                        (d / 'jump_fingerprint.txt').write_text(jf.upper() + '\n', encoding='ascii')
                except Exception:
                    pass
            nod = list(cfg.get('allowedNodes') or [])
            try:
                p = normalize({
                    'id': pid,
                    'name': '默认服务器' if srv.get('host') else '服务器',
                    'host': srv.get('host') or 'localhost',
                    'port': srv.get('port') or 22,
                    'user': srv.get('user') or 'user',
                    'authMethod': 'password',
                    'jump': {'enabled': False, 'host': '', 'port': 22, 'user': ''},
                    'nodes': nod,
                    'remoteBase': srv.get('base') or '/srv/shared/project',
                    'remoteIncoming': srv.get('incoming') or 'incoming',
                    'remoteRuns': srv.get('runs') or 'runs',
                    'localRoot': cfg.get('localRoot', ''),
                    'pkgDir': cfg.get('pkgDir', ''),
                    'resultDir': cfg.get('resultDir', ''),
                    'backupDir': cfg.get('backupDir', ''),
                    'repo': cfg.get('repo', ''),
                    'branch': cfg.get('branch', 'main'),
                    'repoDir': cfg.get('repoDir', ''),
                    'repoPath': cfg.get('repoPath', '计算结果'),
                    'gpumdPath': cfg.get('gpumdPath', ''),
                    'vaspPath': cfg.get('vaspPath', ''),
                    'rememberPassword': bool(copied_cred),
                    'autoLogin': False,
                }, existing={'id': pid, 'legacy': True})
                if copied_jump:
                    p['_legacyJump'] = True
                store = {'version': 1, 'activeId': pid, 'servers': [p]}
                _save_store(store)
            except Exception:
                # 旧配置不完整时也保留记录，允许用户在界面里修改
                store = {'version': 1, 'activeId': pid, 'servers': [{
                    'id': pid, 'name': '默认服务器', 'host': srv.get('host') or 'localhost',
                    'port': int(srv.get('port') or 22), 'user': srv.get('user') or 'user',
                    'authMethod': 'password', 'jump': {'enabled': False, 'host': '', 'port': 22, 'user': ''},
                    'nodes': nod, 'remoteBase': srv.get('base') or '/srv/shared/project',
                    'remoteIncoming': srv.get('incoming') or 'incoming', 'remoteRuns': srv.get('runs') or 'runs',
                    'localRoot': cfg.get('localRoot', ''), 'pkgDir': cfg.get('pkgDir', ''),
                    'resultDir': cfg.get('resultDir', ''), 'backupDir': cfg.get('backupDir', ''),
                    'repo': cfg.get('repo', ''), 'branch': cfg.get('branch', 'main'), 'repoDir': cfg.get('repoDir', ''), 'repoPath': cfg.get('repoPath', '计算结果'),
                    'gpumdPath': '', 'vaspPath': '', 'rememberPassword': bool(copied_cred), 'autoLogin': False,
                    'legacy': True, 'createdAt': time.time(), 'updatedAt': time.time(),
                }]}
                _save_store(store)
        aid = store.get('activeId') or ''
        if not aid or not any(p.get('id') == aid for p in store.get('servers', [])):
            aid = store['servers'][0]['id'] if store.get('servers') else ''
            store['activeId'] = aid
            _save_store(store)
        p = None
        for x in store.get('servers', []):
            if x.get('id') == aid:
                p = x
                break
        if p:
            write_active_config(p)
        return store


def _load_store_updated(pid, newp):
    store = _load_store()
    for i, x in enumerate(store.get('servers', [])):
        if x.get('id') == pid:
            store['servers'][i] = newp
            break
    return store


def _mask_fp(fp):
    if not fp:
        return ''
    return fp[:23] + '…' if len(fp) > 23 else fp


def public_profile(p):
    if not p:
        return None
    pid = p.get('id')
    fp = get_fingerprint(pid, p)
    jfp = get_jump_fingerprint(pid, p)
    out = {k: p.get(k) for k in (
        'id', 'name', 'host', 'port', 'user', 'authMethod', 'jump', 'nodes', 'remoteBase',
        'remoteIncoming', 'remoteRuns', 'localRoot', 'pkgDir', 'resultDir', 'backupDir',
        'repo', 'branch', 'repoDir', 'gpumdPath', 'vaspPath', 'rememberPassword', 'autoLogin',
        'createdAt', 'updatedAt')}
    out['repoPath'] = p.get('repoPath') if p.get('repoPath') is not None else '计算结果'
    out['legacy'] = bool(p.get('legacy'))
    out['hasStoredPassword'] = has_cred(pid, p)
    out['hasStoredJumpPassword'] = has_jump_cred(pid, p)
    out['hasFingerprint'] = bool(fp)
    out['fingerprintMasked'] = _mask_fp(fp)
    out['hasJumpFingerprint'] = bool(jfp)
    out['jumpFingerprintMasked'] = _mask_fp(jfp)
    return out


def list_public():
    with _LOCK:
        store = ensure_initialized()
        aid = store.get('activeId') or ''
        servers = []
        for p in store.get('servers', []):
            pub = public_profile(p)
            pub['active'] = (p.get('id') == aid)
            servers.append(pub)
        return {'activeId': aid, 'servers': servers, 'count': len(servers)}


def save_profile_api(payload, pid=None):
    """新增/更新服务器配置（可附带密码，密码以 DPAPI 保存，绝不落明文）。"""
    payload = payload if isinstance(payload, dict) else {}
    with _LOCK:
        ensure_initialized()
        existing = get_profile(pid or payload.get('id') or '')
        if pid and not existing:
            return {'ok': False, 'error': '服务器配置不存在'}
        password = str(payload.get('password') or '')
        jump_password = str(payload.get('jump_password') or '')
        try:
            newp = normalize(payload, existing=existing or {})
        except ProfileError as e:
            return {'ok': False, 'error': str(e)}
        if existing:
            newp['id'] = existing['id']
        else:
            newp['id'] = 'srv-' + secrets.token_hex(4)
            if list(_load_store().get('servers', [])) and False:
                pass
        newp['createdAt'] = float((existing or {}).get('createdAt') or time.time())
        newp['updatedAt'] = time.time()
        if not newp.get('nodes'):
            return {'ok': False, 'error': '计算节点列表不能为空（至少填写一个节点名）'}
        store = _load_store()
        if existing:
            for i, x in enumerate(store['servers']):
                if x.get('id') == existing['id']:
                    store['servers'][i] = newp
                    break
        else:
            store['servers'].append(newp)
        if not store.get('activeId'):
            store['activeId'] = newp['id']
        _save_store(store)
        write_runtime_config(newp)
        if store.get('activeId') == newp['id']:
            write_active_config(newp)
        # 凭据：只有“记住密码”才保存；取消勾选时清除已保存密码
        if newp.get('rememberPassword'):
            if password or jump_password:
                try:
                    save_credentials(newp['id'], password if password else '', jump_password if jump_password else '')
                except Exception as e:
                    return {'ok': False, 'error': '凭据保存失败：%s' % e, 'profile': public_profile(newp)}
        else:
            clear_credentials(newp['id'])
        # 重新读取（保存凭据可能更新 mock 标志）
        cur = get_profile(newp['id'])
        if store.get('activeId') == newp['id'] and cur:
            write_active_config(cur)
        return {'ok': True, 'profile': public_profile(cur or newp), 'servers': list_public()}


def delete_profile(pid):
    with _LOCK:
        store = ensure_initialized()
        if not ID_RE.match(str(pid or '')):
            return {'ok': False, 'error': '服务器 ID 不合法'}
        found = None
        rest = []
        for p in store.get('servers', []):
            if p.get('id') == pid:
                found = p
            else:
                rest.append(p)
        if not found:
            return {'ok': False, 'error': '服务器配置不存在'}
        store['servers'] = rest
        if store.get('activeId') == pid:
            store['activeId'] = rest[0]['id'] if rest else ''
        _save_store(store)
        d = SERVERS_DIR / pid
        try:
            if d.exists() and str(d.resolve()).startswith(str(SERVERS_DIR.resolve())):
                shutil.rmtree(str(d), ignore_errors=True)
        except Exception:
            pass
        aid = store.get('activeId')
        ap = get_profile(aid) if aid else None
        if ap:
            write_active_config(ap)
        else:
            try:
                if ACTIVE_CONFIG.exists():
                    ACTIVE_CONFIG.unlink()
            except Exception:
                pass
        return {'ok': True, 'servers': list_public(), 'activeId': aid}


def set_active(pid):
    with _LOCK:
        store = ensure_initialized()
        p = None
        for x in store.get('servers', []):
            if x.get('id') == pid:
                p = x
                break
        if not p:
            return {'ok': False, 'error': '服务器配置不存在'}
        store['activeId'] = pid
        _save_store(store)
        write_active_config(p)
        return {'ok': True, 'profile': public_profile(p), 'servers': list_public()}


def update_profile_fields(pid, patch):
    """内部使用：只更新指定元数据字段（不重新校验未提供字段）。"""
    with _LOCK:
        p = get_profile(pid)
        if not p:
            return None
        for k in ('rememberPassword', 'autoLogin'):
            if k in patch:
                p[k] = bool(patch[k])
        for k in ('_mockCred', '_mockJumpCred', '_mockFingerprint', '_mockJumpFingerprint'):
            if k in patch:
                if patch[k] is None:
                    p.pop(k, None)
                else:
                    p[k] = patch[k]
        p['updatedAt'] = time.time()
        store = _load_store_updated(pid, p)
        _save_store(store)
        write_runtime_config(p)
        if _load_store().get('activeId') == pid:
            write_active_config(p)
        return p
