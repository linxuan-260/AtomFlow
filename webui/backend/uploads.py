# -*- coding: utf-8 -*-
"""本地上传草稿（本地文件夹 / ZIP / Shell 脚本）管理。

草稿位于 %USERPROFILE%\\.hf_assistant\\uploads\\<draftId>\\（与服务器配置隔离），
仅保存文件与 atomflow.json 描述，不上传、不执行任何脚本。
"""
import hashlib
import io
import json
import os
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path

import profiles
import task_spec as ts

DRAFT_RE = re.compile(r'^[0-9a-f]{16,32}$')
MAX_TOTAL_BYTES = ts.MAX_TOTAL_BYTES
MAX_FILES = ts.MAX_FILES


class UploadError(Exception):
    pass


def _root():
    return profiles.DATA_HOME / 'uploads'


def _draft_dir(did):
    if not DRAFT_RE.match(str(did or '')):
        raise UploadError('草稿 ID 不合法')
    d = _root() / did
    if not d.is_dir():
        raise UploadError('草稿不存在或已被清理')
    return d


def _files_dir(did):
    return _draft_dir(did) / 'files'


def _load_meta(did):
    p = _draft_dir(did) / 'draft.json'
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception as e:
        raise UploadError('草稿元数据损坏: %s' % e)


def _save_meta(did, meta):
    p = _draft_dir(did) / 'draft.json'
    tmp = p.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(str(tmp), str(p))


def _files_info(did):
    fd = _files_dir(did)
    if not fd.is_dir():
        return [], 0
    lst = ts.list_files(fd, skip_special=True)
    total = 0
    for x in lst:
        x['restricted'] = ts.is_restricted_any(x['path'])
        total += x.get('size') or 0
    return lst, total


def init_draft(kind, name=''):
    if kind not in ('folder', 'zip', 'script'):
        raise UploadError('上传类型需为 folder / zip / script')
    _root().mkdir(parents=True, exist_ok=True)
    did = uuid.uuid4().hex[:24]
    d = _root() / did
    d.mkdir(parents=True, exist_ok=False)
    (d / 'files').mkdir()
    nm = ts.default_name_from(name or ('task_' + time.strftime('%H%M%S')))
    meta = {'id': did, 'kind': kind, 'name': nm, 'createdAt': time.strftime('%Y-%m-%d %H:%M:%S'),
            'spec': None, 'originalFilename': '', 'updatedAt': time.time()}
    _save_meta(did, meta)
    return state(did)


def add_file(did, rel, data):
    """写入一个本地文件夹成员（相对路径）。拒绝越界路径、重复文件与超限。"""
    meta = _load_meta(did)
    if meta.get('kind') != 'folder':
        raise UploadError('当前草稿不是本地文件夹上传类型')
    if not isinstance(data, (bytes, bytearray)):
        data = bytes(data or b'')
    if len(data) > ts.MAX_FILE_BYTES:
        raise UploadError('单个文件过大 (>%d MB): %s' % (ts.MAX_FILE_BYTES // 1048576, rel))
    try:
        r = ts.safe_rel_path(rel)
    except ts.SpecError as e:
        raise UploadError(str(e))
    fd = _files_dir(did).resolve()
    dest = (fd / r).resolve()
    if not str(dest).startswith(str(fd) + os.sep):
        raise UploadError('路径越出上传草稿目录: ' + rel)
    if os.path.lexists(str(dest)):
        raise UploadError('重复的文件路径: ' + r)
    lst, total = _files_info(did)
    if len(lst) + 1 > MAX_FILES:
        raise UploadError('文件数量超过上限 (%d)' % MAX_FILES)
    if total + len(data) > MAX_TOTAL_BYTES:
        raise UploadError('上传总大小超过上限 (%d MB)' % (MAX_TOTAL_BYTES // 1048576))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(str(dest), 'xb') as f:
        f.write(data)
    meta['updatedAt'] = time.time()
    _save_meta(did, meta)
    return state(did)


def add_zip(did, data):
    meta = _load_meta(did)
    if meta.get('kind') != 'zip':
        raise UploadError('当前草稿不是 ZIP 上传类型')
    data = bytes(data or b'')
    if not data:
        raise UploadError('ZIP 文件为空')
    if len(data) > MAX_TOTAL_BYTES:
        raise UploadError('ZIP 文件过大')
    dd = _draft_dir(did)
    tmp = dd / '_upload.zip'
    tmp.write_bytes(data)
    fd = _files_dir(did)
    try:
        # 清空重试（仅本草稿 files 目录）
        if fd.exists():
            shutil.rmtree(fd)
        fd.mkdir()
        names = ts.extract_zip_safe(str(tmp), str(fd))
        if not names:
            raise UploadError('ZIP 压缩包内没有文件')
        meta['originalFilename'] = str(meta.get('originalFilename') or '')
        meta['updatedAt'] = time.time()
        _save_meta(did, meta)
    except ts.SpecError as e:
        raise UploadError(str(e))
    finally:
        try:
            tmp.unlink()
        except Exception:
            pass
    return state(did)


def add_script(did, filename, content):
    meta = _load_meta(did)
    if meta.get('kind') != 'script':
        raise UploadError('当前草稿不是 Shell 脚本类型')
    base = os.path.basename(str(filename or 'run.sh').replace('\\', '/')).strip()
    if not re.match(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$', base):
        raise UploadError('脚本文件名不合法')
    if not re.search(r'\.(sh|bash|py)$', base, re.I):
        base = base + '.sh'
    txt = str(content or '')
    if len(txt.encode('utf-8')) > 2 * 1024 * 1024:
        raise UploadError('脚本内容过大')
    if '\x00' in txt:
        raise UploadError('脚本包含非法 NUL 字符')
    fd = _files_dir(did)
    # 仅允许一个脚本文件：替换本草稿内已有脚本
    for f in fd.glob('*'):
        if f.is_file():
            f.unlink()
    (fd / base).write_text(txt, encoding='utf-8')
    meta['scriptName'] = base
    meta['originalFilename'] = base
    meta['updatedAt'] = time.time()
    _save_meta(did, meta)
    # 默认模板 custom，命令使用脚本名
    st = detect(did, template_type='custom', command='bash ' + base)
    return st


def _candidates(files):
    return ts.detect_software([x['path'] for x in files])


def _ensure_spec(did, meta, files):
    if not files:
        return None
    spec = meta.get('spec')
    if isinstance(spec, dict) and spec.get('command'):
        try:
            return ts.validate_spec(spec, [x['path'] for x in files])
        except ts.SpecError:
            pass
    if meta.get('kind') == 'script':
        script = meta.get('scriptName') or 'run.sh'
        cmd = ('python3 ' if script.lower().endswith('.py') else 'bash ') + script
        spec = ts.generate_spec(meta.get('name') or 'task', [x['path'] for x in files], template_type='custom', command=cmd)
    else:
        spec = ts.generate_spec(meta.get('name') or 'task', [x['path'] for x in files])
    meta['spec'] = spec
    meta['template'] = spec['type']
    _save_meta(did, meta)
    return spec


def state(did):
    meta = _load_meta(did)
    files, total = _files_info(did)
    cands = _candidates(files)
    try:
        spec = _ensure_spec(did, meta, files)
    except Exception as e:
        spec = meta.get('spec')
        meta['_specError'] = str(e)
    return {
        'ok': True, 'id': did, 'kind': meta.get('kind'), 'name': meta.get('name'),
        'createdAt': meta.get('createdAt'), 'originalFilename': meta.get('originalFilename') or '',
        'files': files, 'fileCount': len(files), 'totalSize': total,
        'detection': {'candidates': cands, 'selectedType': (spec or {}).get('type') or '',
                      'method': ((spec or {}).get('detection') or {}).get('method') or 'auto',
                      'reasons': ((spec or {}).get('detection') or {}).get('reasons') or []},
        'spec': spec, 'templates': [{'type': k, 'label': v['label'], 'program': v['program'], 'command': v['command'],
                                     'cpu': v['cpu'], 'gpu': v['gpu'], 'expected_outputs': v['expected_outputs']}
                                    for k, v in ts.TEMPLATES.items()],
        'note': '已生成 atomflow.json（可在界面修改）。确认提交前不会执行上传包内任何脚本（包括预检查脚本）。',
    }


def detect(did, template_type=None, command=None, resources=None, description=None):
    meta = _load_meta(did)
    files, _ = _files_info(did)
    if not files:
        raise UploadError('草稿中还没有文件，请先上传本地文件夹 / ZIP / 脚本')
    spec = meta.get('spec') if isinstance(meta.get('spec'), dict) else None
    typ = template_type if template_type else None
    if typ and typ not in ts.TEMPLATES:
        raise UploadError('未知模板类型: ' + str(typ))
    if typ:
        if not command and spec and spec.get('type') == typ and spec.get('command'):
            command = spec.get('command')
        if not command and typ == 'custom' and meta.get('kind') == 'script':
            script = meta.get('scriptName') or 'run.sh'
            command = ('python3 ' if script.lower().endswith('.py') else 'bash ') + script
        spec = ts.generate_spec(meta.get('name') or 'task', [x['path'] for x in files],
                                template_type=typ, command=command, resources=resources,
                                description=(description if description is not None else (spec or {}).get('description', '')), manual=True)
    elif command or resources or description is not None:
        base = spec or ts.generate_spec(meta.get('name') or 'task', [x['path'] for x in files])
        base = dict(base)
        if command:
            base['command'] = command
        if resources:
            r = dict(base.get('resources') or {}); r.update(resources); base['resources'] = r
        if description is not None:
            base['description'] = description
        if spec and (spec.get('detection') or {}).get('method') == 'manual':
            base['detection'] = dict(spec.get('detection') or {})
            base['detection']['method'] = 'manual'
        spec = ts.validate_spec(base, [x['path'] for x in files])
    else:
        spec = ts.generate_spec(meta.get('name') or 'task', [x['path'] for x in files])
    # 名称保持草稿名称（若用户未另行指定）
    if not meta.get('name'):
        meta['name'] = spec['name']
    meta['spec'] = spec
    meta['template'] = spec['type']
    _save_meta(did, meta)
    return state(did)


def update_spec(did, spec):
    meta = _load_meta(did)
    files, _ = _files_info(did)
    if not files:
        raise UploadError('草稿中还没有文件')
    try:
        ns = ts.validate_spec(spec, [x['path'] for x in files])
    except ts.SpecError as e:
        raise UploadError(str(e))
    meta['spec'] = ns
    meta['name'] = ns['name']
    meta['template'] = ns['type']
    meta['updatedAt'] = time.time()
    _save_meta(did, meta)
    return state(did)


def build_bundle(did):
    """将草稿文件 + atomflow.json 打成 zip，返回路径/大小/SHA256（不执行任何脚本）。"""
    meta = _load_meta(did)
    files, total = _files_info(did)
    if not files:
        raise UploadError('草稿中还没有文件')
    spec = _ensure_spec(did, meta, files)
    spec = ts.validate_spec(spec, [x['path'] for x in files])
    fd = _files_dir(did)
    out = _draft_dir(did) / 'package.zip'
    tmp = _draft_dir(did) / 'package.zip.tmp'
    with zipfile.ZipFile(str(tmp), 'w', zipfile.ZIP_DEFLATED) as zf:
        for x in files:
            rel = x['path']
            src = ts.safe_join(str(fd), rel)
            if not os.path.isfile(src) or os.path.islink(src):
                continue
            zf.write(src, arcname=rel)
        zf.writestr('atomflow.json', json.dumps(spec, ensure_ascii=False, indent=2))
    os.replace(str(tmp), str(out))
    h = hashlib.sha256()
    with open(str(out), 'rb') as f:
        for b in iter(lambda: f.read(65536), b''):
            h.update(b)
    return {'zipPath': str(out.resolve()), 'size': os.path.getsize(str(out)), 'sha256': h.hexdigest(),
            'spec': spec, 'files': [x['path'] for x in files], 'name': spec['name']}


def discard(did):
    d = _draft_dir(did)
    shutil.rmtree(str(d), ignore_errors=True)
    return {'ok': True}


def import_git_zip(data, filename):
    """Create a private, disposable draft from the selected Git blob."""
    import shlex
    from package_plan import plan
    stem = Path(filename).stem
    did = init_draft('zip', stem)['id']
    try:
        add_zip(did, data)
        root = _files_dir(did)
        # Match legacy archives such as sample.zip containing sample/start.sh.
        children = list(root.iterdir())
        if len(children) == 1 and children[0].is_dir() and (
                children[0].name == stem or (children[0] / 'atomflow.json').is_file()):
            outer = root.parent / 'unwrapped'
            children[0].rename(outer)
            root.rmdir()
            outer.rename(root)
        files = [f['path'] for f in _files_info(did)[0]]
        if not files:
            raise UploadError('计算包中没有可提交的文件')
        candidates = []
        for rel in sorted(files, key=lambda x: (x not in ('start.sh', 'run.sh'), x != 'start.sh', x)):
            if not rel.lower().endswith(('.py', '.sh')):
                continue
            folder, script = os.path.split(rel)
            cmd = ('python3 ' if script.lower().endswith('.py') else 'bash ') + shlex.quote(
                './' + script if script.startswith('-') else script)
            if folder:
                cmd = 'cd -- ' + shlex.quote(folder) + ' && ' + cmd
            candidates.append(cmd)
        manifest = root / 'atomflow.json'
        legacy = plan(stem)
        manual = False
        if manifest.is_file():
            if manifest.stat().st_size > 256 * 1024:
                raise UploadError('atomflow.json 超过 256 KiB')
            raw = json.loads(manifest.read_text(encoding='utf-8-sig'))
            if not isinstance(raw, dict) or not isinstance(raw.get('command'), str) or not raw['command'].strip():
                raise UploadError('atomflow.json 必须包含运行命令 command')
            if raw.get('schema', ts.SPEC_SCHEMA) != ts.SPEC_SCHEMA:
                raise UploadError('atomflow.json 版本不支持')
            raw.setdefault('name', ts.default_name_from(stem))
            raw.setdefault('resources', {k: raw[k] for k in ('cpu', 'gpu') if k in raw})
            if not isinstance(raw['resources'], dict) or any(
                    type(raw['resources'][k]) is not int for k in ('cpu', 'gpu') if k in raw['resources']):
                raise UploadError('atomflow.json 中 CPU、GPU 数量必须为整数')
            spec = ts.validate_spec(raw, files)
            source = '包内 atomflow.json'
        elif legacy and legacy['script'] in files:
            cmd = 'bash ' + legacy['script'] + ' ' + legacy['arg']
            spec = ts.generate_spec(stem, files, command=cmd, resources={
                'cpu': legacy['cpu'], 'gpu': legacy['gpu']})
            source = '旧版计算包配置'
        else:
            manual = not candidates
            spec = ts.generate_spec(stem, files, command=candidates[0] if candidates else None)
            source = '候选脚本，请核对参数和资源' if candidates else '手动配置，请填写运行命令'
        if spec['workdir'] != '.':
            raise UploadError('请将 workdir 设为 .，在命令中指定子目录')
        st = update_spec(did, spec)
        if manual:
            st['spec']['command'] = ''
        st.update(source=source, commands=candidates, digest=hashlib.sha256(data).hexdigest())
        return st
    except Exception:
        discard(did)
        raise
