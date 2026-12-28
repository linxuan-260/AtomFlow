# -*- coding: utf-8 -*-
"""AtomFlow 个人工作空间 —— 远程/本地文件系统核心操作（纯标准库）。

该模块既在超算管理节点上通过 remote_workspace.py 运行，也在本机测试中直接
针对临时目录运行，保证同一套路径规范化、真实路径校验与防覆盖逻辑。

目录结构（位于个人目录下，不移动/覆盖/删除任何已有文件）：
    个人目录/AtomFlow/.atomflow/profile.json
    个人目录/AtomFlow/runs/<任务名>_<时间戳>_<UUID8>/.atomflow-task.json
    个人目录/AtomFlow/archive/

安全约束：
  * 个人目录必须位于共享账户家目录（home）内部，且不能等于 home / 共享根目录；
  * 规范化 + realpath 校验，拒绝 ../ 与符号链接越界；
  * 任务目录排他创建（mkdir 不覆盖）；元数据排他写入（open 'x'）；
  * 所有任务级操作都校验 taskDir 真实路径位于工作空间 runs 内且 ownerUuid 匹配。
"""
import io
import json
import os
import re
import shutil
import time
import uuid as _uuid
import zipfile

IDENT_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_.-]{1,31}$')
UUID_RE = re.compile(r'^[0-9a-fA-F-]{16,64}$')
DIRNAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')
PROFILE_REL = os.path.join('AtomFlow', '.atomflow', 'profile.json')
SCHEMA_PROFILE = 'atomflow.workspace.v1'
SCHEMA_TASK = 'atomflow.task.v1'


class WsError(Exception):
    pass


def _now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S%z')


def _norm(p):
    if not isinstance(p, str):
        raise WsError('路径必须是字符串')
    if '\x00' in p or '\n' in p or '\r' in p:
        raise WsError('路径包含非法字符')
    p = p.strip()
    if not p:
        raise WsError('路径为空')
    return p


def _reject_dotdot(p):
    parts = re.split(r'[\\/]+', p)
    if any(x == '..' for x in parts):
        raise WsError('路径不允许包含 .. 上级目录片段')


def _is_under(root_real, path_real, strict=True):
    r = root_real.rstrip(os.sep) or os.sep
    p = path_real.rstrip(os.sep) or os.sep
    if os.path.normcase(r) == os.path.normcase(p):
        return not strict
    rp = r + (os.sep if not r.endswith(os.sep) else '')
    return os.path.normcase(p).startswith(os.path.normcase(rp))


def _allowed_roots(allowed):
    """允许的根目录列表（可传单个字符串或列表）：账户家目录 + 由服务器配置派生的共享数据根目录。"""
    arr = list(allowed) if isinstance(allowed, (list, tuple)) else [allowed]
    out = []
    for a in arr:
        if not a:
            continue
        a = _norm(a)
        if not os.path.isabs(a):
            raise WsError('允许根目录不是绝对路径: ' + a)
        _reject_dotdot(a)
        if not os.path.isdir(a):
            continue
        r = os.path.realpath(a)
        if r not in out:
            out.append(r)
    if not out:
        raise WsError('共享账户家目录不存在')
    return out


def canon_home(home):
    """兼容旧调用：返回第一个允许根目录的真实路径。"""
    return _allowed_roots(home)[0]


def resolve_personal_dir(home, target, allow_missing=True):
    """校验个人目录：位于允许根目录（家目录或共享数据根目录）内部（严格子目录）、
    无 ..、真实路径不逃逸；不允许等于任何共享根目录。"""
    roots = _allowed_roots(home)
    target = _norm(target)
    if not os.path.isabs(target):
        raise WsError('个人目录必须是绝对路径')
    _reject_dotdot(target)
    norm = os.path.normpath(target)
    for r in roots:
        if os.path.normcase(norm) == os.path.normcase(r):
            raise WsError('不允许将共享根目录直接设置为个人工作空间（家目录与共享数据根目录可浏览，请选择或新建其子目录作为个人目录）')
    if os.path.lexists(norm):
        real = os.path.realpath(norm)
        if not os.path.isdir(real):
            raise WsError('所选路径不是目录')
    else:
        if not allow_missing:
            raise WsError('个人目录不存在')
        probe = os.path.dirname(norm)
        remain = [os.path.basename(norm)]
        while probe and not os.path.lexists(probe):
            remain.insert(0, os.path.basename(probe))
            nxt = os.path.dirname(probe)
            if nxt == probe:
                break
            probe = nxt
        if not probe or not os.path.isdir(probe):
            raise WsError('个人目录的上级目录不存在')
        ancestor_real = os.path.realpath(probe)
        real = os.path.join(ancestor_real, *remain)
        if not any(_is_under(r, ancestor_real, strict=False) for r in roots):
            raise WsError('个人目录必须位于允许路径内部（共享账户家目录或共享数据目录）')
    if any(os.path.normcase(real) == os.path.normcase(r) for r in roots):
        raise WsError('不允许将共享根目录直接设置为个人工作空间（家目录与共享数据根目录可浏览，请选择或新建其子目录作为个人目录）')
    if not any(_is_under(r, real, strict=True) for r in roots):
        raise WsError('不允许将共享根目录或其外部路径设置为个人工作空间')
    return real


def _assert_inside(root_real, target_real, strict=True, what='路径'):
    if not _is_under(root_real, target_real, strict=strict):
        raise WsError('%s 越出允许目录（疑似 ../ 或符号链接逃逸）' % what)


def browse(home, path=None):
    """只列目录（不读取科研文件/日志）；返回允许根目录内可浏览目录。"""
    roots = _allowed_roots(home)
    home_real = roots[0]
    cur_in = (path if path else home_real)
    cur_in = _norm(cur_in)
    if not os.path.isabs(cur_in):
        raise WsError('路径必须是绝对路径')
    _reject_dotdot(cur_in)
    cur = os.path.realpath(os.path.normpath(cur_in))
    is_root = any(os.path.normcase(cur) == os.path.normcase(r) for r in roots)
    if not (is_root or any(_is_under(r, cur, strict=True) for r in roots)):
        raise WsError('浏览路径越出允许目录（共享账户家目录或共享数据目录）')
    if not os.path.isdir(cur):
        raise WsError('目录不存在')
    entries = []
    try:
        names = sorted(os.listdir(cur), key=lambda s: s.lower())
    except Exception as e:
        raise WsError('无法读取目录: %s' % e)
    for nm in names:
        p = os.path.join(cur, nm)
        if not os.path.isdir(p):
            continue
        is_link = os.path.islink(p)
        real = os.path.realpath(p)
        inside = any(_is_under(r, real, strict=True) for r in roots)
        if not inside:
            entries.append({'name': nm, 'path': p, 'isSymlink': True, 'escape': True,
                            'allowed': False, 'isWorkspace': False})
            continue
        prof_rel = os.path.join(p, 'AtomFlow', '.atomflow', 'profile.json')
        has_prof = os.path.isfile(prof_rel) and _is_under(os.path.realpath(os.path.join(p, 'AtomFlow')), os.path.realpath(prof_rel), strict=True)
        ident = ''
        if has_prof:
            try:
                pr = read_profile(p)
                ident = pr.get('identifier', '') if pr else ''
            except Exception:
                ident = ''
        entries.append({'name': nm, 'path': real, 'isSymlink': is_link, 'escape': False,
                        'allowed': True, 'isWorkspace': bool(has_prof), 'identifier': ident})
    parent = os.path.dirname(cur)
    if not any(_is_under(r, parent, strict=False) for r in roots):
        parent = ''
    return {'ok': True, 'home': home_real, 'roots': roots, 'path': cur, 'parent': parent,
            'entries': entries, 'isHome': os.path.normcase(cur) == os.path.normcase(home_real)}


def read_profile(personal_dir):
    """读取 <个人目录>/AtomFlow/.atomflow/profile.json（只读，不修改）。"""
    prof_path = os.path.join(personal_dir, PROFILE_REL)
    if not os.path.isfile(prof_path):
        return None
    try:
        with io.open(prof_path, 'r', encoding='utf-8') as f:
            j = json.load(f)
    except Exception as e:
        raise WsError('工作空间 profile.json 解析失败: %s' % e)
    if not isinstance(j, dict) or j.get('schema') != SCHEMA_PROFILE or not j.get('uuid'):
        raise WsError('工作空间 profile.json 内容无效')
    if not UUID_RE.match(str(j.get('uuid'))) or not IDENT_RE.match(str(j.get('identifier') or '')):
        raise WsError('工作空间 profile.json 的 UUID 或标识无效')
    return j


def make_profile_obj(nickname, identifier, uid, created=None):
    now = _now_iso()
    return {
        'schema': SCHEMA_PROFILE,
        'name': nickname,
        'identifier': identifier,
        'uuid': uid,
        'createdAt': created or now,
        'updatedAt': now,
        'runsDir': 'AtomFlow/runs',
        'archiveDir': 'AtomFlow/archive',
    }


def _validate_identity(nickname, identifier):
    nickname = (nickname or '').strip() if isinstance(nickname, str) else ''
    identifier = (identifier or '').strip() if isinstance(identifier, str) else ''
    if not nickname or len(nickname) > 40 or any(ord(c) < 32 for c in nickname):
        raise WsError('个人昵称长度需为 1-40 个字符')
    if not IDENT_RE.match(identifier):
        raise WsError('个人标识需为 2-32 位字母数字（以字母开头，可含 _ . -）')
    return nickname, identifier


def _write_json_exclusive(path, obj):
    data = json.dumps(obj, ensure_ascii=False, indent=2)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _write_json_atomic(path, obj):
    tmp = path + '.tmp.%d' % os.getpid()
    with io.open(tmp, 'w', encoding='utf-8') as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def init_workspace(home, personal_dir, nickname, identifier, relink=False, uid=None):
    """创建或关联个人工作空间。已有 profile.json 时默认返回 needsRelink，不修改原文件。"""
    real = resolve_personal_dir(home, personal_dir, allow_missing=True)
    if os.path.lexists(real) and not os.path.isdir(real):
        raise WsError('所选路径不是目录')
    ws_root = os.path.join(real, 'AtomFlow')
    prof_path = os.path.join(ws_root, '.atomflow', 'profile.json')
    runs_dir = os.path.join(ws_root, 'runs')
    archive_dir = os.path.join(ws_root, 'archive')
    created = {'personalDir': False, 'profile': False, 'runs': False, 'archive': False}

    if os.path.isfile(prof_path):
        # 真实路径校验：profile.json 不能通过符号链接逃出个人目录
        _assert_inside(real, os.path.realpath(prof_path), strict=True, what='profile.json')
        existing = read_profile(real)
        if not relink:
            return {'ok': True, 'needsRelink': True, 'existing': existing,
                    'resolvedDir': real, 'relinked': False}
        # 换电脑重新关联：沿用已有 UUID / 标识，不重写 profile.json 的归属信息
        for d, k in ((runs_dir, 'runs'), (archive_dir, 'archive')):
            if not os.path.isdir(d):
                os.makedirs(d, exist_ok=True); created[k] = True
        return {'ok': True, 'needsRelink': False, 'existing': existing, 'relinked': True,
                'profile': existing, 'resolvedDir': real, 'created': created}

    # 新工作空间：校验后创建目录；不触碰个人目录内任何既有科研文件
    if not os.path.isdir(real):
        os.makedirs(real, exist_ok=True)
        created['personalDir'] = True
    if os.path.lexists(ws_root):
        if not os.path.isdir(ws_root) or os.path.islink(ws_root):
            raise WsError('个人目录下的 AtomFlow 不是普通目录，停止创建')
    else:
        os.mkdir(ws_root)
    atom_dir = os.path.join(ws_root, '.atomflow')
    if os.path.lexists(atom_dir):
        if not os.path.isdir(atom_dir) or os.path.islink(atom_dir):
            raise WsError('AtomFlow/.atomflow 不是普通目录，停止创建')
    else:
        os.mkdir(atom_dir)
    nickname, identifier = _validate_identity(nickname, identifier)
    if uid is None:
        uid = str(_uuid.uuid4())
    if not UUID_RE.match(str(uid)):
        raise WsError('个人 UUID 格式无效')
    prof = make_profile_obj(nickname, identifier, str(uid))
    try:
        _write_json_exclusive(prof_path, prof)
        created['profile'] = True
    except FileExistsError:
        existing = read_profile(real)
        return {'ok': True, 'needsRelink': True, 'existing': existing, 'resolvedDir': real}
    for d, k in ((runs_dir, 'runs'), (archive_dir, 'archive')):
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True); created[k] = True
    out = dict(prof)
    out['remoteDir'] = real
    out['profilePath'] = PROFILE_REL
    out['runsRel'] = 'AtomFlow/runs'
    out['archiveRel'] = 'AtomFlow/archive'
    return {'ok': True, 'needsRelink': False, 'profile': out, 'resolvedDir': real, 'created': created}


def _runs_root(personal_dir):
    real = os.path.realpath(personal_dir)
    ws_root = os.path.join(real, 'AtomFlow')
    runs = os.path.join(ws_root, 'runs')
    if not os.path.isdir(runs):
        raise WsError('工作空间 runs 目录不存在')
    runs_real = os.path.realpath(runs)
    _assert_inside(real, runs_real, strict=True, what='runs 目录')
    return ws_root, runs_real


def _verify_profile_for_owner(personal_dir, owner_uuid, identifier=None):
    prof = read_profile(personal_dir)
    if not prof:
        raise WsError('未找到个人工作空间 profile.json，请先完成工作空间配置')
    if str(prof.get('uuid')) != str(owner_uuid):
        raise WsError('工作空间 UUID 不匹配：禁止操作其他成员的工作空间')
    if identifier and str(prof.get('identifier')) != str(identifier):
        raise WsError('个人标识与工作空间 profile.json 不一致')
    return prof


def build_dirname(name, ts, task_uuid):
    safe = re.sub(r'[^A-Za-z0-9_.-]', '_', name or 'task')[:48].strip('._-') or 'task'
    dn = '%s_%s_%s' % (safe, ts, str(task_uuid)[:8])
    if not DIRNAME_RE.match(dn):
        raise WsError('生成的任务目录名不合法')
    return dn


def prepare_submit(personal_dir, payload):
    """在个人工作空间内排他创建任务目录并写入任务元数据（不覆盖任何已有目录）。"""
    owner_uuid = str(payload.get('ownerUuid') or '')
    identifier = str(payload.get('identifier') or '')
    prof = _verify_profile_for_owner(personal_dir, owner_uuid, identifier)
    ws_root, runs_root = _runs_root(personal_dir)
    task_uuid = str(payload.get('taskUuid') or '')
    if not UUID_RE.match(task_uuid):
        raise WsError('任务 UUID 无效')
    dirname = str(payload.get('dirName') or '')
    if not DIRNAME_RE.match(dirname) or os.sep in dirname or (os.altsep and os.altsep in dirname):
        raise WsError('任务目录名不合法')
    name = str(payload.get('name') or '')
    node = str(payload.get('node') or '')
    if not re.match(r'^node\d{2,3}$', node):
        raise WsError('节点名不合法')
    task_dir = os.path.join(runs_root, dirname)
    try:
        os.mkdir(task_dir)  # 排他创建：同名/已存在直接失败，不覆盖
    except FileExistsError:
        raise WsError('任务目录已存在，拒绝覆盖: ' + dirname)
    now = time.time()
    meta = {
        'schema': SCHEMA_TASK,
        'ownerUuid': owner_uuid,
        'ownerIdentifier': prof.get('identifier'),
        'ownerNickname': payload.get('nickname') or prof.get('name') or '',
        'taskUuid': task_uuid,
        'taskName': name,
        'name': name,
        'node': node,
        'submitTime': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now)),
        'submitTs': now,
        'pid': '',
        'processStartTime': '',
        'cwd': task_dir,
        'program': payload.get('program') or name,
        'package': name,
        'cpuCores': payload.get('cpuCores'),
        'gpuIds': payload.get('gpuIds') if isinstance(payload.get('gpuIds'), list) else [],
        'status': 'submitted',
        'exitCode': None,
        'startArg': payload.get('startArg') or '',
        'workspaceRoot': ws_root,
        'dirName': dirname,
    }
    if isinstance(payload.get('spec'), dict):
        meta['spec'] = payload.get('spec')
        meta['command'] = str(payload.get('command') or payload.get('spec', {}).get('command') or '')
        meta['template'] = str(payload.get('spec', {}).get('type') or '')
        meta['taskSource'] = str(payload.get('taskSource') or 'custom')
    _write_json_exclusive(os.path.join(task_dir, '.atomflow-task.json'), meta)
    return {'ok': True, 'taskDir': task_dir, 'taskUuid': task_uuid, 'dirName': dirname,
            'meta': meta, 'workspaceRoot': ws_root}


def _safe_task_dir(personal_dir, task_dir, owner_uuid):
    _verify_profile_for_owner(personal_dir, owner_uuid)
    ws_root, runs_root = _runs_root(personal_dir)
    td = _norm(task_dir)
    _reject_dotdot(td)
    real_td = os.path.realpath(td)
    _assert_inside(runs_root, real_td, strict=True, what='任务目录')
    if os.path.normpath(td) != os.path.normpath(real_td) and os.path.islink(td):
        raise WsError('任务目录不能是符号链接')
    if not os.path.isdir(real_td):
        raise WsError('任务目录不存在')
    mpath = os.path.join(real_td, '.atomflow-task.json')
    if not os.path.isfile(mpath) or os.path.islink(mpath):
        raise WsError('缺少任务元数据 .atomflow-task.json')
    try:
        with io.open(mpath, 'r', encoding='utf-8') as f:
            meta = json.load(f)
    except Exception as e:
        raise WsError('任务元数据解析失败: %s' % e)
    if str(meta.get('ownerUuid') or '') != str(owner_uuid):
        raise WsError('任务归属不匹配：禁止操作其他成员/工作空间的任务')
    return real_td, meta, mpath


def extract_package(personal_dir, owner_uuid, task_dir):
    td, meta, mpath = _safe_task_dir(personal_dir, task_dir, owner_uuid)
    zpath = os.path.join(td, '.atomflow_pkg.zip')
    if not os.path.isfile(zpath):
        raise WsError('未找到上传的计算包压缩文件')
    count = 0
    try:
        zf = zipfile.ZipFile(zpath, 'r')
    except Exception as e:
        raise WsError('计算包压缩文件无效: %s' % e)
    try:
        # Only strip the known outer directory for legacy packages.
        prefix = ''
        if not meta.get('spec'):
            names = [z.filename for z in zf.infolist() if not z.is_dir()]
            outer = meta['taskName'] + '/'
            if names and all(n.startswith(outer) for n in names):
                prefix = outer
        for zi in zf.infolist():
            nm = zi.filename[len(prefix):].replace('\\', '/')
            if zi.is_dir():
                continue
            if nm.startswith('/') or re.match(r'^[A-Za-z]:', nm) or any(p == '..' for p in nm.split('/')):
                raise WsError('计算包内包含越界路径: ' + nm)
            base = os.path.basename(nm)
            if base in ('.atomflow-task.json', '.atomflow-exit', '.atomflow_pkg.zip'):
                raise WsError('计算包内包含保留文件名: ' + nm)
            dest = os.path.join(td, *nm.split('/'))
            dest_real = os.path.realpath(dest)
            _assert_inside(td, dest_real, strict=True, what='计算包条目')
            if os.path.exists(dest):
                raise WsError('计算包条目与已有文件冲突: ' + nm)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with zf.open(zi) as src, open(dest, 'wb') as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    finally:
        zf.close()
    try:
        os.remove(zpath)
    except Exception:
        pass
    _update_meta_file(mpath, meta, {'status': 'extracted', 'updatedAt': _now_iso()}, owner_uuid)
    return {'ok': True, 'taskDir': td, 'extracted': count}


def _update_meta_file(mpath, meta, patch, owner_uuid):
    if str(meta.get('ownerUuid') or '') != str(owner_uuid):
        raise WsError('任务归属不匹配')
    for k, v in patch.items():
        if k in ('ownerUuid', 'ownerIdentifier', 'taskUuid', 'schema'):
            continue
        meta[k] = v
    meta['updatedAt'] = _now_iso()
    _write_json_atomic(mpath, meta)
    return meta


def finalize_submit(personal_dir, owner_uuid, task_dir, pid, process_start_time, cwd, status='running'):
    td, meta, mpath = _safe_task_dir(personal_dir, task_dir, owner_uuid)
    pid_s = str(pid or '').strip()
    if pid_s and not pid_s.isdigit():
        raise WsError('PID 无效')
    cwd = str(cwd or '')
    if cwd:
        try:
            cwd_real = os.path.realpath(cwd)
        except Exception:
            cwd_real = cwd
        if not _is_under(td, cwd_real, strict=False):
            raise WsError('进程工作目录不在任务目录内，拒绝登记')
        cwd = cwd_real
    patch = {'pid': pid_s, 'processStartTime': str(process_start_time or ''), 'cwd': cwd or td,
             'status': status}
    new_meta = _update_meta_file(mpath, meta, patch, owner_uuid)
    return {'ok': True, 'meta': new_meta, 'taskDir': td}


def list_tasks(personal_dir, owner_uuid=None, task_name=None):
    """扫描当前工作空间 runs/*/.atomflow-task.json；校验真实路径不越界。"""
    ws_root, runs_root = _runs_root(personal_dir)
    if owner_uuid:
        _verify_profile_for_owner(personal_dir, owner_uuid)
    out = []
    try:
        names = sorted(os.listdir(runs_root))
    except Exception as e:
        raise WsError('无法列出 runs 目录: %s' % e)
    for nm in names:
        td = os.path.join(runs_root, nm)
        if os.path.islink(td) or not os.path.isdir(td):
            continue
        real_td = os.path.realpath(td)
        if not _is_under(runs_root, real_td, strict=True):
            continue
        mpath = os.path.join(real_td, '.atomflow-task.json')
        if not os.path.isfile(mpath) or os.path.islink(mpath):
            continue
        if not _is_under(real_td, os.path.realpath(mpath), strict=True):
            continue
        try:
            with io.open(mpath, 'r', encoding='utf-8') as f:
                meta = json.load(f)
        except Exception:
            continue
        if not isinstance(meta, dict) or meta.get('schema') != SCHEMA_TASK:
            continue
        if owner_uuid and str(meta.get('ownerUuid') or '') != str(owner_uuid):
            continue
        if task_name and (meta.get('taskName') or meta.get('name')) != task_name:
            continue
        exit_code = exit_ts = None
        ex_path = os.path.join(real_td, '.atomflow-exit')
        if os.path.isfile(ex_path) and not os.path.islink(ex_path) and _is_under(real_td, os.path.realpath(ex_path), strict=True):
            try:
                with io.open(ex_path, 'r', encoding='utf-8', errors='replace') as f:
                    exit_ts = os.fstat(f.fileno()).st_mtime
                    txt = f.read().strip().split()
                if txt and re.match(r'^-?\d+$', txt[0]):
                    exit_code = int(txt[0])
            except Exception:
                exit_code = None
        # 仅同步本工作空间任务元数据中的退出状态（不写其他成员文件）
        if not task_name and exit_code is not None:
            want = 'completed' if exit_code == 0 else 'failed'
            if meta.get('exitCode') != exit_code or meta.get('status') != want:
                try:
                    meta = _update_meta_file(mpath, meta, {'exitCode': exit_code, 'status': want}, meta.get('ownerUuid'))
                except Exception:
                    pass
        item = dict(meta)
        item['taskDir'] = real_td
        item['dirName'] = nm
        item['exitCode'] = exit_code
        item['exitTs'] = exit_ts if exit_code is not None else None
        out.append(item)
    return out


def find_task(personal_dir, owner_uuid, task_uuid=None, name=None):
    """在当前工作空间内按 taskUuid（优先）或 taskName 查找任务。"""
    _verify_profile_for_owner(personal_dir, owner_uuid)
    items = list_tasks(personal_dir, owner_uuid)
    cands = []
    if task_uuid:
        cands = [x for x in items if str(x.get('taskUuid')) == str(task_uuid)]
    elif name:
        cands = [x for x in items if x.get('taskName') == name or x.get('name') == name]
        cands.sort(key=lambda x: -(x.get('submitTs') or 0))
    if not cands:
        return None
    return cands[0]
