# -*- coding: utf-8 -*-
"""个人工作空间：本机配置绑定、升级前备份、远程工作空间操作与归属规则。

本机存储（与服务器配置绑定，不含任何凭据/密码）：
    %USERPROFILE%\\.hf_assistant\\servers\\<profileId>\\workspaces.json
       { version, activeUuid, workspaces: [{uuid, identifier, nickname, remoteDir,
         profilePath, runsRel, archiveRel, localResultDir, createdAt, linkedAt}] }
远程存储：见 workspace_fs.py。

升级备份：仅备份配置 JSON（servers.json / active_config.json / config.json /
settings.json / tasks.json），显式排除 cred.xml、jump_cred.xml 等任何凭据文件。
"""
import base64
import io
import json
import os
import shutil
import threading
import time
from pathlib import Path

import posixpath

import profiles
import workspace_fs

SHARED_ACCOUNT_WARNING = '共享 Linux 账户模式仅提供应用层防误操作，无法保证成员之间的安全隔离；请勿通过本工具访问或修改他人文件。'
_LOCK = threading.RLock()


def _root():
    return Path(profiles.DATA_HOME)


def _atomic_write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(str(tmp), str(path))


# --------------------------------------------------------------------------
# 升级前备份（一次性；不含凭据）
# --------------------------------------------------------------------------
def ensure_upgrade_backup(data_dir=None, root_dir=None):
    """首次升级到多用户版本前，自动备份本地配置（排除凭据文件）。幂等。"""
    base = _root()
    marker = base / 'upgrade_backup_multiuser_v1.json'
    with _LOCK:
        try:
            if marker.exists():
                return json.loads(marker.read_text(encoding='utf-8'))
        except Exception:
            pass
        stamp = time.strftime('%Y%m%d_%H%M%S')
        dest = base / 'backups' / ('pre_multiuser_' + stamp)
        i = 1
        while dest.exists():
            dest = base / 'backups' / ('pre_multiuser_%s_%d' % (stamp, i)); i += 1
        created = []
        skipped_creds = []
        sources = [
            ('servers.json', base / 'servers.json'),
            ('active_config.json', base / 'active_config.json'),
            ('config.json', base / 'config.json'),
        ]
        extra = []
        if data_dir:
            extra.append(('webui_settings.json', Path(data_dir) / 'settings.json'))
        if root_dir:
            extra.append(('tasks.json', Path(root_dir) / 'tasks.json'))
            extra.append(('config_legacy.json', Path(root_dir) / 'config.json'))
        sources += extra
        try:
            for name, src in sources:
                if not src.is_file():
                    continue
                # 显式排除凭据：只允许白名单 JSON 配置文件，且绝不复制 *.xml
                if src.suffix.lower() != '.json' or src.name.lower().endswith('cred.xml'):
                    skipped_creds.append(src.name)
                    continue
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(src), str(dest / name))
                created.append(name)
            # 记录本机存在但刻意未纳入普通备份的凭据文件（仅文件名，不读内容）
            for cand in (base / 'cred.xml', base / 'jump_cred.xml'):
                if cand.exists():
                    skipped_creds.append(cand.name)
            dest.mkdir(parents=True, exist_ok=True)
            manifest = {
                'version': 1, 'createdAt': time.strftime('%Y-%m-%d %H:%M:%S'),
                'reason': '多用户共享账户适配升级前自动备份本地配置',
                'backupDir': str(dest), 'files': created,
                'excludedCredentials': sorted(set(skipped_creds)),
                'note': '普通备份不包含任何密码/DPAPI 凭据文件；服务器配置与指纹保持原样未修改。',
            }
            (dest / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
            _atomic_write(marker, manifest)
            return manifest
        except Exception as e:
            # 备份失败不阻塞启动，但记录状态供排查
            return {'version': 1, 'error': str(e), 'files': created}


# --------------------------------------------------------------------------
# 本机工作空间绑定存储
# --------------------------------------------------------------------------
class BindingStore:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            if self.path.is_file():
                j = json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(j, dict) and isinstance(j.get('workspaces'), list):
                    return {'version': 1, 'activeUuid': str(j.get('activeUuid') or ''), 'workspaces': j['workspaces']}
        except Exception:
            pass
        return {'version': 1, 'activeUuid': '', 'workspaces': []}

    def save(self, data):
        _atomic_write(self.path, data)

    def public(self, item):
        if not item:
            return None
        return {
            'uuid': item.get('uuid'), 'identifier': item.get('identifier'),
            'nickname': item.get('nickname'), 'remoteDir': item.get('remoteDir'),
            'profilePath': item.get('profilePath') or 'AtomFlow/.atomflow/profile.json',
            'runsRel': item.get('runsRel') or 'AtomFlow/runs',
            'archiveRel': item.get('archiveRel') or 'AtomFlow/archive',
            'localResultDir': item.get('localResultDir') or '',
            'createdAt': item.get('createdAt') or item.get('linkedAt') or '',
            'linkedAt': item.get('linkedAt') or '',
            'active': str(item.get('uuid')) == str(self.load().get('activeUuid') or ''),
        }

    def list_public(self):
        d = self.load()
        act = d.get('activeUuid') or ''
        out = []
        for w in d.get('workspaces') or []:
            p = self.public(w)
            p['active'] = str(w.get('uuid')) == str(act)
            out.append(p)
        return out

    def active(self):
        d = self.load()
        for w in d.get('workspaces') or []:
            if str(w.get('uuid')) == str(d.get('activeUuid') or ''):
                return dict(w)
        return None

    def get(self, uid):
        for w in self.load().get('workspaces') or []:
            if str(w.get('uuid')) == str(uid):
                return dict(w)
        return None

    def upsert(self, item, activate=True):
        d = self.load()
        ws = [w for w in d.get('workspaces') or [] if str(w.get('uuid')) != str(item.get('uuid'))]
        ws.append(item)
        d['workspaces'] = ws
        if activate or not d.get('activeUuid'):
            d['activeUuid'] = str(item.get('uuid'))
        self.save(d)
        return item

    def activate(self, uid):
        d = self.load()
        found = [w for w in d.get('workspaces') or [] if str(w.get('uuid')) == str(uid)]
        if not found:
            return False
        d['activeUuid'] = str(uid)
        for w in d['workspaces']:
            if str(w.get('uuid')) == str(uid):
                w['lastUsedAt'] = time.strftime('%Y-%m-%d %H:%M:%S')
        self.save(d)
        return True


def store_for_profile(pid=None):
    if pid is None:
        pid = profiles.active_profile().get('id')
    return BindingStore(profiles.profile_dir(pid) / 'workspaces.json')


def active_for_profile(pid=None):
    try:
        return store_for_profile(pid).active()
    except Exception:
        return None


# --------------------------------------------------------------------------
# Mock 模式（本地临时目录模拟共享盘，仅用于演示与自动化测试）
# --------------------------------------------------------------------------
def mock_home():
    base = _root() / 'mock_remote' / 'home'
    for sub in ('workspaceA', 'workspaceB', 'existing_workspace', 'shared_project'):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return str(base)


def mock_store():
    return BindingStore(_root() / 'mock_remote' / 'workspaces.json')


# --------------------------------------------------------------------------
# 远程调用（live：hf_web.ps1 ws 动作；mock：直接调用 workspace_fs）
# --------------------------------------------------------------------------
def _b64_json(obj):
    return base64.b64encode(json.dumps(obj, ensure_ascii=False).encode('utf-8')).decode('ascii')


def _remote_ws(payload, timeout=60):
    import ps_bridge
    env = {'HF_WS_PAYLOAD_B64': _b64_json(payload)}
    d = ps_bridge.run_ps('ws', timeout=timeout, extra_env=env)
    return d


def _live_base(svc):
    try:
        if svc is not None:
            return str((svc.info() or {}).get('config', {}).get('base') or '')
    except Exception:
        pass
    return ''


def _remote_home_info(svc=None):
    if svc is not None and getattr(svc, 'mock', False):
        return {'home': mock_home(), 'roots': [mock_home()]}
    d = _remote_ws({'mode': 'home', 'configuredBase': _live_base(svc)}, timeout=45)
    home = str(d.get('home') or '').strip()
    if not home:
        raise workspace_fs.WsError('无法确定共享账户家目录')
    roots = [str(x) for x in (d.get('roots') or [home]) if x]
    return {'home': home, 'roots': roots}


def remote_home(svc=None):
    return _remote_home_info(svc)['home']


def browse_remote(svc, path=None):
    if svc is not None and getattr(svc, 'mock', False):
        return workspace_fs.browse(mock_home(), path)
    d = _remote_ws({'mode': 'browse', 'path': path or '', 'configuredBase': _live_base(svc)}, timeout=45)
    return d


def local_browse(path=None):
    """本机目录浏览（仅目录名；用于选择本地结果目录）。"""
    home = Path.home()
    if not path:
        cur = home
    else:
        p = str(path).strip()
        if not p or not os.path.isabs(p):
            raise workspace_fs.WsError('本机路径必须是绝对路径')
        cur = Path(os.path.normpath(p))
    if not cur.is_dir():
        raise workspace_fs.WsError('本机目录不存在')
    entries = []
    try:
        for ent in sorted(os.scandir(str(cur)), key=lambda e: e.name.lower()):
            try:
                if ent.is_dir(follow_symlinks=False):
                    entries.append({'name': ent.name, 'path': ent.path})
            except Exception:
                continue
    except Exception as e:
        raise workspace_fs.WsError('无法读取本机目录: %s' % e)
    parent = str(cur.parent) if cur.parent != cur else ''
    roots = []
    if os.name == 'nt':
        for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
            d = letter + ':\\'
            if os.path.isdir(d):
                roots.append(d)
    else:
        roots = ['/']
    return {'ok': True, 'path': str(cur), 'parent': parent, 'entries': entries, 'roots': roots}


def _check_local_result_dir(p):
    if not p:
        return ''
    p = os.path.expanduser(str(p).strip())
    if not os.path.isabs(p):
        raise workspace_fs.WsError('本地结果目录必须是绝对路径')
    try:
        os.makedirs(p, exist_ok=True)
    except Exception as e:
        raise workspace_fs.WsError('无法创建/访问本地结果目录: %s' % e)
    return os.path.normpath(p)


def state(svc):
    mock = bool(getattr(svc, 'mock', False))
    store = mock_store() if mock else store_for_profile()
    act = store.active()
    home = ''
    roots = []
    home_err = ''
    try:
        hi = _remote_home_info(svc)
        home = hi.get('home') or ''
        roots = hi.get('roots') or []
    except Exception as e:
        home_err = str(e)[:200]
    return {
        'ok': True, 'mock': mock, 'configured': bool(act),
        'active': store.public(act) if act else None,
        'workspaces': store.list_public(),
        'home': home, 'roots': roots, 'homeError': home_err,
        'sharedAccountWarning': SHARED_ACCOUNT_WARNING,
        'deleteEnabled': False, 'terminateEnabled': False,
        'note': '内测版本已关闭远程删除与共享账户远程终止任务功能；仅提供应用层防误操作。',
    }


def setup(svc, body):
    body = body or {}
    mock = bool(getattr(svc, 'mock', False))
    nickname = str(body.get('nickname') or '').strip()
    identifier = str(body.get('identifier') or '').strip()
    personal_dir = str(body.get('personalDir') or '').strip()
    local_result_dir = str(body.get('localResultDir') or '').strip()
    relink = bool(body.get('relink'))
    if not personal_dir:
        return {'ok': False, 'error': '请填写个人目录'}
    store = mock_store() if mock else store_for_profile()
    try:
        if mock:
            home = mock_home()
            res = workspace_fs.init_workspace(home, personal_dir, nickname, identifier, relink=relink)
        else:
            res = _remote_ws({'mode': 'init', 'personalDir': personal_dir, 'nickname': nickname,
                              'identifier': identifier, 'relink': relink,
                              'configuredBase': _live_base(svc)}, timeout=90)
        if not res.get('ok'):
            return {'ok': False, 'error': res.get('error') or '工作空间初始化失败'}
        if res.get('needsRelink') and not relink:
            existing = res.get('existing') or {}
            return {'ok': True, 'needsRelink': True, 'existing': {
                'uuid': existing.get('uuid'), 'identifier': existing.get('identifier'),
                'nickname': existing.get('name') or existing.get('nickname'),
                'createdAt': existing.get('createdAt'),
            }, 'resolvedDir': res.get('resolvedDir') or personal_dir,
                'state': state(svc)}
        prof = res.get('profile') or res.get('existing') or {}
        resolved = res.get('resolvedDir') or prof.get('remoteDir') or personal_dir
        uid = str(prof.get('uuid') or '')
        if not uid or not workspace_fs.UUID_RE.match(uid):
            return {'ok': False, 'error': '工作空间缺少有效 UUID'}
        ident = str(prof.get('identifier') or identifier)
        nick = str(prof.get('name') or nickname)
        # 本地结果目录：用户选择优先；否则使用现有 profile 的本地结果目录或本机默认目录
        existing_local = store.get(uid)
        lrd = local_result_dir or (existing_local or {}).get('localResultDir') or ''
        if not lrd:
            base_local = Path(os.environ.get('USERPROFILE') or Path.home())
            lrd = str(base_local / 'AtomFlowResults' / ident)
        lrd = _check_local_result_dir(lrd)
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        item = {
            'uuid': uid, 'identifier': ident, 'nickname': nick,
            'remoteDir': resolved,
            'profilePath': 'AtomFlow/.atomflow/profile.json',
            'runsRel': 'AtomFlow/runs', 'archiveRel': 'AtomFlow/archive',
            'localResultDir': lrd,
            'createdAt': prof.get('createdAt') or now,
            'linkedAt': now,
            'relinked': bool(res.get('relinked')),
        }
        store.upsert(item, activate=True)
        try:
            svc.invalidate_all()
        except Exception:
            pass
        st = state(svc)
        st['ok'] = True
        st['needsRelink'] = False
        st['relinked'] = bool(res.get('relinked'))
        st['created'] = res.get('created') or {}
        return st
    except workspace_fs.WsError as e:
        return {'ok': False, 'error': str(e)}
    except Exception as e:
        return {'ok': False, 'error': '配置个人工作空间失败: %s' % str(e)[:200]}


def activate(svc, uid):
    mock = bool(getattr(svc, 'mock', False))
    store = mock_store() if mock else store_for_profile()
    if not uid or not store.activate(uid):
        return {'ok': False, 'error': '未找到本机关联的工作空间配置'}
    try:
        svc.invalidate_all()
    except Exception:
        pass
    st = state(svc); st['ok'] = True
    return st


# --------------------------------------------------------------------------
# 归属判定辅助
# --------------------------------------------------------------------------
def legacy_association(task_dir, ws):
    """旧版 tasks.json 任务与当前工作空间关联：仅通过已有记录的工作目录判断。"""
    if not ws:
        return {'ownerType': 'legacy_unknown', 'ownerLabel': '旧记录（未配置工作空间）', 'readOnly': True, 'linked': False}
    td = (task_dir or '').strip()
    rd = str(ws.get('remoteDir') or '').strip()
    if not td or not rd:
        return {'ownerType': 'legacy_unknown', 'ownerLabel': '未识别任务（旧记录只读）', 'readOnly': True, 'linked': False}
    if td.startswith('/') and rd.startswith('/'):
        tdn = posixpath.normpath(td).rstrip('/')
        rdn = posixpath.normpath(rd).rstrip('/')
        sep = '/'
    else:
        BS = chr(92)
        tdn = os.path.normpath(td).rstrip('/' + BS)
        rdn = os.path.normpath(rd).rstrip('/' + BS)
        sep = os.sep
    if tdn == rdn or tdn.startswith(rdn + sep):
        return {'ownerType': 'legacy_mine', 'ownerLabel': '我的旧记录（只读）', 'readOnly': True, 'linked': True}
    return {'ownerType': 'legacy_unknown', 'ownerLabel': '未识别任务（旧记录只读）', 'readOnly': True, 'linked': False}
