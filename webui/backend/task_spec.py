# -*- coding: utf-8 -*-
"""通用计算任务描述规范（atomflow.json）、软件识别、压缩包安全、GitHub 同步白名单。

本模块只做纯数据/文件校验与归档处理，绝不执行任何上传包内的脚本。
"""
import fnmatch
import io
import json
import os
import re
import shutil
import tarfile
import time
import zipfile
import zlib

SPEC_SCHEMA = 'atomflow.task.v1'
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_FILES = 4000

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')

# 受限制文件：本地下载可以下载给用户，但绝不自动/自动打包上传到 GitHub
RESTRICTED_PATTERNS = [
    r'^POTCAR(\..*)?$', r'^POTCAR$', r'^.*\.potcar$', r'^cred\.xml$', r'^jump_cred\.xml$',
    r'^hostfingerprint\.txt$', r'^jump_fingerprint\.txt$', r'^.*\.pem$', r'^id_(rsa|dsa|ecdsa|ed25519)(\..*)?$',
    r'^\.env(\..*)?$', r'^.*credential.*$', r'^.*password.*$', r'^.*secret.*$', r'^.*token.*$',
    r'^.*\.key$', r'^\.git(/|$)', r'^\.ssh(/|$)', r'^authorized_keys$', r'^known_hosts$',
]
RESTRICTED_RE = [re.compile(p, re.I) for p in RESTRICTED_PATTERNS]

TEMPLATES = {
    'vasp': {
        'label': 'VASP', 'program': 'VASP', 'command': 'mpirun -np 20 vasp_std',
        'defaultName': 'vasp_task', 'cpu': 20, 'gpu': 0,
        'expected_outputs': ['OUTCAR', 'OSZICAR', 'CONTCAR', 'vasprun.xml', 'report.tar.gz'],
        'hints': ['INCAR', 'POSCAR', 'KPOINTS', 'POTCAR'],
    },
    'gpumd': {
        'label': 'GPUMD', 'program': 'GPUMD', 'command': 'gpumd',
        'defaultName': 'gpumd_task', 'cpu': 1, 'gpu': 1,
        'expected_outputs': ['thermo.out', 'dump.xyz', 'restart.xyz', 'report.tar.gz'],
        'hints': ['run.in', '*.in', '*.xyz'],
    },
    'nep': {
        'label': 'NEP', 'program': 'NEP', 'command': 'nep',
        'defaultName': 'nep_task', 'cpu': 1, 'gpu': 1,
        'expected_outputs': ['nep.txt', 'loss.out', 'train.log'],
        'hints': ['nep.in', 'train.xyz', 'test.xyz'],
    },
    'shengbte': {
        'label': 'ShengBTE', 'program': 'ShengBTE', 'command': 'ShengBTE',
        'defaultName': 'shengbte_task', 'cpu': 20, 'gpu': 0,
        'expected_outputs': ['BTE.kappa_tensor', 'BTE.omega', 'BTE.gamma', 'report.tar.gz'],
        'hints': ['CONTROL', 'FORCE_CONSTANTS_2ND', 'FORCE_CONSTANTS_3RD', 'POSCAR'],
    },
    'python': {
        'label': 'Python', 'program': 'python3', 'command': 'python3 main.py',
        'defaultName': 'python_task', 'cpu': 1, 'gpu': 0,
        'expected_outputs': ['result.json', 'report.tar.gz'],
        'hints': ['*.py'],
    },
    'custom': {
        'label': '自定义程序 / Shell', 'program': 'custom', 'command': 'bash run.sh',
        'defaultName': 'custom_task', 'cpu': 1, 'gpu': 0,
        'expected_outputs': ['report.tar.gz'],
        'hints': ['*.sh'],
    },
}


class SpecError(Exception):
    pass


def safe_rel_path(rel):
    """校验并规范化任务内相对路径；拒绝绝对路径、盘符、..、控制字符。"""
    if not isinstance(rel, str):
        raise SpecError('路径必须是字符串')
    if '\x00' in rel or '\n' in rel or '\r' in rel:
        raise SpecError('路径包含非法控制字符')
    s = rel.strip().replace('\\', '/')
    if not s:
        raise SpecError('路径为空')
    if s.startswith('/') or re.match(r'^[A-Za-z]:', s):
        raise SpecError('不允许绝对路径或盘符路径: ' + rel)
    parts = [p for p in s.split('/') if p not in ('', '.')]
    if any(p == '..' for p in parts):
        raise SpecError('路径不允许包含 ..: ' + rel)
    if not parts:
        raise SpecError('路径为空')
    return '/'.join(parts)


def is_restricted(rel, extra_patterns=None):
    s = str(rel or '').replace('\\', '/').strip('/')
    base = s.split('/')[-1]
    if any(part.lower() in ('.ssh', '.git') for part in s.split('/')):
        return True
    for r in RESTRICTED_RE:
        if r.search(base) or r.search(s):
            # 排除 conftest 占位规则的误伤通过精确匹配已含无意义；保留其他
            return True
    for pat in (extra_patterns or []):
        try:
            if re.search(pat, base, re.I) or re.search(pat, s, re.I):
                return True
        except re.error:
            if pat.lower() in s.lower():
                return True
    return False


def is_restricted_any(rel):
    s = str(rel or '').replace('\\', '/').strip('/')
    base = s.split('/')[-1]
    if any(part.lower() in ('.ssh', '.git') for part in s.split('/')):
        return True
    for r in RESTRICTED_RE:
        if r.search(base) or r.search(s):
            return True
    return False


def safe_join(root, rel):
    r = safe_rel_path(rel)
    root_real = os.path.realpath(root)
    target = os.path.realpath(os.path.join(root_real, *r.split('/')))
    if not (target == root_real or target.startswith(root_real + os.sep)):
        raise SpecError('路径越出工作目录: ' + rel)
    return target


def list_files(root, skip_special=True):
    """列出目录下相对文件路径（不跟随越界符号链接）。"""
    out = []
    root_real = os.path.realpath(root)
    for dp, dns, fns in os.walk(root_real, followlinks=False):
        rel_dir = os.path.relpath(dp, root_real).replace('\\', '/')
        if rel_dir == '.':
            rel_dir = ''
        # 不进入符号链接目录
        dns[:] = [d for d in dns if not os.path.islink(os.path.join(dp, d))]
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            if skip_special and fn in ('atomflow.json', '.atomflow-task.json'):
                continue
            if os.path.islink(p) and not os.path.realpath(p).startswith(root_real + os.sep):
                continue
            rel = (rel_dir + '/' + fn) if rel_dir else fn
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({'path': rel, 'size': st.st_size})
    out.sort(key=lambda x: x['path'])
    return out


# --------------------------------------------------------------------------
# 软件自动识别 & 模板规范
# --------------------------------------------------------------------------
def _names(files):
    return set(os.path.basename(str(f).replace('\\', '/')).lower() for f in files or [])


def detect_software(files):
    names = _names(files)
    low = [str(f).replace('\\', '/').lower() for f in (files or [])]
    exts = set(os.path.splitext(x)[1] for x in low)
    cands = []

    def add(t, conf, reasons):
        tpl = TEMPLATES[t]
        cands.append({'type': t, 'program': tpl['program'], 'label': tpl['label'], 'confidence': conf,
                      'reasons': reasons, 'command': tpl['command'], 'cpu': tpl['cpu'], 'gpu': tpl['gpu']})

    vh = [n for n in ('incar', 'poscar', 'kpoints', 'potcar', 'contcar') if n in names]
    if vh or any(n.startswith('vasprun') for n in names):
        add('vasp', min(99, 50 + 12 * len(vh)), ['检测到 VASP 文件: ' + ', '.join(vh or ['vasprun.*'])])
    gh = []
    if 'run.in' in names:
        gh.append('run.in')
    if any(n.endswith('.xyz') for n in names):
        gh.append('*.xyz')
    if any(n.startswith('thermo') for n in names) or any(n.startswith('dump') for n in names):
        gh.append('热力学/轨迹输出')
    if 'run.in' in names or ('gpumd' in ' '.join(low) and gh):
        add('gpumd', 60 + 12 * min(3, len(gh)), ['检测到 GPUMD 文件: ' + ', '.join(gh or ['run.in'])])
    nh = [n for n in ('nep.in', 'train.xyz', 'test.xyz', 'nep.txt') if n in names]
    if ('nep.in' in names) or ('nep.txt' in names and any(n.endswith('.xyz') for n in names)):
        add('nep', 65 + 10 * min(3, len(nh)), ['检测到 NEP 文件: ' + ', '.join(nh or ['nep.in'])])
    sh = [n for n in ('control', 'force_constants_2nd', 'force_constants_3rd') if n in names]
    if 'control' in names or len(sh) >= 2:
        add('shengbte', 55 + 15 * min(2, len(sh)), ['检测到 ShengBTE 文件: ' + ', '.join(sh or ['CONTROL'])])
    py = [x for x in low if x.endswith('.py')]
    if py:
        add('python', 50 + min(30, 10 * len(py)), ['检测到 Python 脚本: ' + ', '.join(py[:4])])
    shf = [x for x in low if x.endswith('.sh')]
    if shf:
        add('custom', 45 + min(25, 10 * len(shf)), ['检测到 Shell 脚本: ' + ', '.join(shf[:4])])
    cands.sort(key=lambda c: -c['confidence'])
    if not cands:
        cands.append({'type': 'custom', 'program': 'custom', 'label': '自定义程序 / Shell', 'confidence': 10,
                      'reasons': ['未匹配到已知软件文件组合，使用自定义程序模板'], 'command': 'bash run.sh',
                      'cpu': 1, 'gpu': 0})
    return cands


def default_name_from(text):
    s = re.sub(r'[^A-Za-z0-9_.-]', '_', str(text or '').strip())
    s = s.strip('._-')[:48]
    if not s or not re.match(r'^[A-Za-z0-9]', s):
        s = 'task_' + (s or time.strftime('%H%M%S'))
    return s


def validate_spec(spec, files=None):
    if not isinstance(spec, dict):
        raise SpecError('atomflow.json 必须是 JSON 对象')
    name = str(spec.get('name') or '').strip()
    if not NAME_RE.match(name):
        raise SpecError('任务名称需为 1-64 位字母数字（以字母数字开头，可含 _ . -）')
    typ = str(spec.get('type') or spec.get('template') or 'custom').lower()
    if typ not in TEMPLATES:
        raise SpecError('未知任务模板类型: ' + typ)
    tpl = TEMPLATES[typ]
    command = str(spec.get('command') or tpl['command']).strip()
    if not command or len(command) > 2000 or '\x00' in command or '\n' in command or '\r' in command:
        raise SpecError('运行命令不能为空、不能包含换行/NUL，且长度不超过 2000')
    program = str(spec.get('program') or tpl['program']).strip()[:80]
    workdir = str(spec.get('workdir') or '.').strip()
    if workdir in ('', '.'):
        workdir = '.'
    else:
        workdir = safe_rel_path(workdir)
    res = spec.get('resources') if isinstance(spec.get('resources'), dict) else {}
    try:
        cpu = int(res.get('cpu', tpl['cpu']))
        gpu = int(res.get('gpu', tpl['gpu']))
        memory_gb = int(res.get('memory_gb', 0) or 0)
    except Exception:
        raise SpecError('资源需求 cpu/gpu/memory_gb 必须是非负整数')
    if cpu < 0 or cpu > 1024 or gpu < 0 or gpu > 16 or memory_gb < 0:
        raise SpecError('资源需求数值超出范围')
    exp = spec.get('expected_outputs')
    if exp is None:
        exp = list(tpl['expected_outputs'])
    if not isinstance(exp, list):
        raise SpecError('expected_outputs 必须是字符串数组')
    expected = []
    for x in exp[:50]:
        try:
            expected.append(safe_rel_path(str(x)))
        except SpecError:
            raise SpecError('expected_outputs 包含非法路径: ' + str(x))
    files_cfg = spec.get('files') if isinstance(spec.get('files'), dict) else {}
    restricted = []
    for x in (files_cfg.get('restricted') or []):
        s = str(x)[:120]
        if s:
            restricted.append(s)
    sync_exclude = []
    for x in (files_cfg.get('sync_exclude') or []):
        s = str(x)[:120]
        if s:
            sync_exclude.append(s)
    # 自动把默认受限制文件加入 sync_exclude 便于 UI 展示
    for f in (files or []):
        if is_restricted_any(f) and f not in sync_exclude:
            sync_exclude.append(f)
    det = spec.get('detection') if isinstance(spec.get('detection'), dict) else {}
    out = {
        'schema': SPEC_SCHEMA,
        'name': name,
        'description': str(spec.get('description') or '')[:500],
        'type': typ,
        'program': program,
        'command': command,
        'workdir': workdir,
        'resources': {'cpu': cpu, 'gpu': gpu, 'memory_gb': memory_gb},
        'expected_outputs': expected,
        'files': {'restricted': restricted, 'sync_exclude': sorted(set(sync_exclude))},
        'detection': {
            'method': 'manual' if det.get('method') == 'manual' else 'auto',
            'selectedType': typ,
            'reasons': [str(x)[:200] for x in (det.get('reasons') or [])][:10],
        },
        'createdBy': 'AtomFlow',
        'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
    }
    for k in ('template', 'shell'):
        if k in spec and isinstance(spec[k], (str, dict)):
            out[k] = spec[k]
    return out


def generate_spec(name, files, template_type=None, command=None, resources=None, description='', manual=False, detection_reasons=None):
    cands = detect_software(files)
    if template_type and template_type in TEMPLATES:
        typ = template_type
        cand = next((c for c in cands if c['type'] == typ), None)
        reasons = list(detection_reasons or []) or ((cand or {}).get('reasons') or ['手动选择模板: ' + TEMPLATES[typ]['label']])
        method = 'manual'
    else:
        cand = cands[0]
        typ = cand['type']
        reasons = list(detection_reasons or []) or cand['reasons']
        method = 'auto'
    tpl = TEMPLATES[typ]
    nm = default_name_from(name) if name else tpl['defaultName']
    spec = {
        'name': nm,
        'description': description,
        'type': typ,
        'program': tpl['program'],
        'command': command or tpl['command'],
        'workdir': '.',
        'resources': {'cpu': tpl['cpu'], 'gpu': tpl['gpu'], 'memory_gb': 0},
        'expected_outputs': list(tpl['expected_outputs']),
        'detection': {'method': method, 'selectedType': typ, 'reasons': reasons},
        'template': typ,
    }
    if resources and isinstance(resources, dict):
        spec['resources'].update(resources)
    return validate_spec(spec, files)


def spec_from_file(text, files=None):
    try:
        j = json.loads(text)
    except Exception as e:
        raise SpecError('atomflow.json 解析失败: %s' % e)
    return validate_spec(j, files)


# --------------------------------------------------------------------------
# 压缩包安全校验 & 解压
# --------------------------------------------------------------------------
def inspect_zip(zip_path):
    """检查 zip 安全性（符号链接、越界、炸弹）；返回成员列表（相对路径）。"""
    try:
        zf = zipfile.ZipFile(zip_path, 'r')
    except Exception as e:
        raise SpecError('ZIP 压缩包无效: %s' % e)
    total = 0
    count = 0
    names = []
    try:
        info = zf.infolist()
        for zi in info:
            raw = zi.filename.replace('\\', '/')
            if zi.is_dir():
                continue
            # symlink 检查：unix mode 高 16 位
            mode = (zi.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise SpecError('ZIP 包含符号链接，已拒绝: ' + raw)
            rel = safe_rel_path(raw)
            if rel in names:
                raise SpecError('ZIP 包含重复条目: ' + rel)
            count += 1
            total += zi.file_size
            if count > MAX_FILES:
                raise SpecError('ZIP 文件数量超过上限 (%d)' % MAX_FILES)
            if zi.file_size > MAX_FILE_BYTES:
                raise SpecError('ZIP 单个文件过大 (>%d MB): %s' % (MAX_FILE_BYTES // 1048576, rel))
            if total > MAX_TOTAL_BYTES:
                raise SpecError('ZIP 解压总大小超过上限 (%d MB)' % (MAX_TOTAL_BYTES // 1048576))
            if zi.compress_size > 1024 * 1024 and zi.file_size / max(1, zi.compress_size) > 200:
                raise SpecError('ZIP 压缩比异常（疑似压缩炸弹），已拒绝: ' + rel)
            names.append(rel)
    finally:
        zf.close()
    return names


def extract_zip_safe(zip_path, dest):
    names = inspect_zip(zip_path)
    dest_real = os.path.realpath(dest)
    os.makedirs(dest_real, exist_ok=True)
    zf = zipfile.ZipFile(zip_path, 'r')
    try:
        for zi in zf.infolist():
            if zi.is_dir():
                continue
            rel = safe_rel_path(zi.filename)
            target = safe_join(dest_real, rel)
            if os.path.lexists(target) and os.path.islink(target):
                raise SpecError('目标为符号链接，拒绝解压: ' + rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(zi) as src, open(target, 'wb') as dst:
                shutil.copyfileobj(src, dst)
    finally:
        zf.close()
    return names


# --------------------------------------------------------------------------
# GitHub 同步过滤
# --------------------------------------------------------------------------
def sync_filter(paths, extra_patterns=None):
    included, excluded = [], []
    for p in paths or []:
        rel = str(p).replace(chr(92), '/')
        if is_restricted_any(rel) or is_restricted(rel, extra_patterns):
            excluded.append({'path': rel, 'reason': '受限制文件（POTCAR/凭据/密钥等），禁止同步至 GitHub'})
        else:
            included.append(rel)
    return {'included': included, 'excluded': excluded}


def scan_tar_restricted(tar_path, extra_patterns=None, excluded=()):
    bad = []
    try:
        with tarfile.open(tar_path, 'r:gz') as tf:
            for count, member in enumerate(tf, 1):
                if count > MAX_FILES or member.offset_data + member.size > MAX_TOTAL_BYTES:
                    return ['报告展开后超过安全上限']
                nm = safe_rel_path(member.name) if member.name not in ('.', './') else '.'
                if (not (member.isfile() or member.isdir()) or is_restricted(nm, extra_patterns)
                        or any(fnmatch.fnmatchcase(nm, pat) for pat in excluded)
                        or nm.lower().endswith(('.tar.gz', '.zip', '.tgz', '.tar', '.7z', '.rar'))):
                    bad.append(nm)
            # Tar iteration stops at the first end marker. Verify gzip integrity
            # and reject further payloads after the tar padding.
            while True:
                padding = tf.fileobj.read(65536)
                if not padding:
                    break
                if padding.strip(b'\0') or tf.fileobj.tell() > MAX_TOTAL_BYTES:
                    return ['报告末尾存在额外数据或展开后超过安全上限']
    except (OSError, EOFError, tarfile.TarError, SpecError, zlib.error):
        return ['无法验证报告']
    return bad


def scan_results_restricted(result_root, extra_patterns=None):
    """扫描本地计算结果目录中的 tar.gz 是否混入受限制文件（用于阻止自动同步 GitHub）。"""
    bad = []
    root = str(result_root or '')
    if not root or not os.path.isdir(root):
        return bad
    for dp, dns, fns in os.walk(root):
        for fn in fns:
            if fn.lower().endswith(('.tar.gz', '.tgz', '.tar')):
                p = os.path.join(dp, fn)
                for x in scan_tar_restricted(p, extra_patterns):
                    bad.append({'file': os.path.relpath(p, root).replace('\\', '/'), 'restricted': x})
    return bad


def make_sanitized_report_tar(staging_root, out_path, paths, extra_patterns=None):
    """把选定文件打包为 report.tar.gz，自动排除受限制文件。返回 (included, excluded)。"""
    flt = sync_allowed = {'included': [], 'excluded': []}
    chosen = []
    for rel in paths:
        try:
            r = safe_rel_path(rel)
        except SpecError:
            continue
        src = safe_join(staging_root, r)
        if os.path.isfile(src):
            if is_restricted(r, extra_patterns):
                sync_allowed['excluded'].append({'path': r, 'reason': '受限制文件（POTCAR/凭据/密钥等），禁止同步至 GitHub'})
            else:
                chosen.append(r)
        elif os.path.isdir(src):
            for f in list_files(src):
                sub = r + '/' + f['path']
                if is_restricted(sub, extra_patterns):
                    sync_allowed['excluded'].append({'path': sub, 'reason': '受限制文件（POTCAR/凭据/密钥等），禁止同步至 GitHub'})
                else:
                    chosen.append(sub)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with tarfile.open(out_path, 'w:gz') as tf:
        for r in sorted(set(chosen)):
            src = safe_join(staging_root, r)
            if os.path.isfile(src):
                tf.add(src, arcname=r)
                sync_allowed['included'].append(r)
    # 打包后再校验一次（防止规则遗漏）
    bad = scan_tar_restricted(out_path, extra_patterns)
    if bad:
        try:
            os.remove(out_path)
        except Exception:
            pass
        raise SpecError('打包校验失败：包含受限制文件 ' + ', '.join(bad[:5]))
    return sync_allowed


def result_recommendations(rel, expected_outputs=None, pattern_rules=None):
    """结果文件推荐/自定义匹配规则。规则支持 glob（*.xml, OUTCAR*）与 /regex/。"""
    rel = str(rel).replace('\\', '/')
    base = rel.split('/')[-1]
    reasons = []
    rec = False
    for ex in (expected_outputs or []):
        e = str(ex).replace('\\', '/')
        if rel == e or base == e or rel.endswith('/' + e) or base == os.path.basename(e):
            rec = True
            reasons.append('预期产物')
            break
    low = base.lower()
    if low in ('report.tar.gz', 'outcar', 'oszicar', 'thermo.out', 'contcar', 'vasprun.xml', 'result.json', 'bte.kappa_tensor', 'nep.txt'):
        rec = True
        if '推荐产物' not in reasons:
            reasons.append('常见关键结果')
    matched = False
    for rule in (pattern_rules or []):
        r = str(rule or '').strip()
        if not r:
            continue
        try:
            if r.startswith('/') and r.endswith('/') and len(r) > 2:
                if re.search(r[1:-1], rel):
                    matched = True
            else:
                import fnmatch
                if fnmatch.fnmatch(rel, r) or fnmatch.fnmatch(base, r):
                    matched = True
        except Exception:
            continue
    return {'recommended': bool(rec or matched), 'reasons': reasons + (['匹配自定义规则'] if matched else []),
            'matchedRule': matched}
