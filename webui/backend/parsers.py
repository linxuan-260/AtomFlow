# -*- coding: utf-8 -*-
"""解析远端只读探测输出：节点资源、任务目录探测、GPUMD thermo.out / VASP OSZICAR。

所有解析函数均为纯函数，输入为 remote_task.py / nodes bash 的原始文本或 JSON。
"""
import csv
import io
import json
import os
import math
import re

PBEGIN = '@@PBEGIN'
PEND = '@@PEND'


# --------------------------------------------------------------------------
# 通用
# --------------------------------------------------------------------------

def extract_pblock(raw):
    """从 PS 返回的 raw 文本中取出 @@PBEGIN ... @@PEND 之间的 JSON。"""
    if not raw:
        return None
    i = raw.find(PBEGIN)
    j = raw.find(PEND, i + len(PBEGIN))
    if i < 0 or j < 0:
        return None
    try:
        return json.loads(raw[i + len(PBEGIN):j])
    except Exception:
        return None


def fmt_hms(seconds):
    if seconds is None:
        return '未知'
    seconds = int(max(0, round(seconds)))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return '%02d:%02d:%02d' % (h, m, s)


# --------------------------------------------------------------------------
# 节点探测输出解析
# --------------------------------------------------------------------------

def _parse_ps_line(line):
    """ps -eo pid,comm,etimes,pcpu,pmem,rss,args --no-headers 的输出行。"""
    t = line.split(None, 6)
    if len(t) < 6:
        return None
    try:
        return {
            'pid': int(t[0]), 'comm': t[1], 'etimes': int(t[2]),
            'pcpu': float(t[3]), 'pmem': float(t[4]), 'rss_kb': int(t[5]),
            'args': (t[6] if len(t) > 6 else t[1]).strip(),
        }
    except ValueError:
        return None


def parse_nodes_raw(raw, now_ts=None):
    """解析 hf_web.ps1 nodes 动作返回的原始文本。"""
    out = {'nodes': [], 'disks': [], 'admin': {}, 'generated_at': now_ts}
    blocks = {}
    cur = None
    for ln in raw.split('\n'):
        if ln.startswith('###NODE '):
            cur = ln.split()[1].strip()
            blocks[cur] = []
        elif ln.startswith('###ENDNODE'):
            cur = None
        elif ln.startswith('###'):
            cur = '_' + ln[3:].strip().split()[0]
            blocks[cur] = []
        elif cur is not None:
            blocks[cur].append(ln)

    for ln in blocks.get('_DISK', []):
        if ln.startswith('DISK='):
            p = ln[5:].split('|')
            if len(p) >= 5:
                try:
                    tot = int(p[1]); used = int(p[2]); avail = int(p[3])
                    pct = float(p[4].replace('%', ''))
                    out['disks'].append({
                        'mount': p[0], 'total': tot, 'used': used, 'avail': avail, 'pct': pct,
                        'total_gb': round(tot / 1073741824, 1), 'used_gb': round(used / 1073741824, 1),
                        'avail_gb': round(avail / 1073741824, 1),
                    })
                except ValueError:
                    pass
    adm = blocks.get('_ADMIN', [])
    if len(adm) >= 1:
        out['admin'] = {'host': adm[0].strip(), 'date': (adm[1].strip() if len(adm) > 1 else '')}

    for name in blocks:
        if name.startswith('_'):
            continue
        ls = blocks[name]
        h = {}
        gpus = []
        gpu_apps = []
        procs = []
        cwd = {}
        starttime = {}
        stat_ok = False
        inps = in_cwd = in_st = False
        for ln in ls:
            if ln == 'STAT_OK':
                stat_ok = True; continue
            if ln == 'PSBEGIN':
                inps = True; continue
            if ln == 'PSEND':
                inps = False; continue
            if ln == 'CWDBEGIN':
                in_cwd = True; continue
            if ln == 'CWDEND':
                in_cwd = False; continue
            if ln == 'STBEGIN':
                in_st = True; continue
            if ln == 'STEND':
                in_st = False; continue
            if inps:
                p = _parse_ps_line(ln)
                if p:
                    procs.append(p)
                continue
            if in_cwd:
                if ln.startswith('CWD='):
                    m = re.match(r'CWD=(\d+)\|(.*)$', ln)
                    if m and m.group(2).strip():
                        cwd[int(m.group(1))] = m.group(2).strip()
                continue
            if in_st:
                if ln.startswith('ST='):
                    m = re.match(r'ST=(\d+)\|(\d+)$', ln)
                    if m:
                        starttime[int(m.group(1))] = m.group(2)
                continue
            if ln.startswith('GPU='):
                parts = [x.strip() for x in ln[4:].split(',')]
                if len(parts) >= 6:
                    try:
                        gpus.append({
                            'index': int(parts[0]), 'name': parts[1],
                            'util': int(float(parts[2])), 'mem_used': int(float(parts[3])),
                            'mem_total': int(float(parts[4])), 'temp': int(float(parts[5])),
                        })
                    except ValueError:
                        pass
                continue
            if ln.startswith('GPUAPP='):
                parts = [x.strip() for x in ln[7:].split(',')]
                if len(parts) >= 3:
                    try:
                        gpu_apps.append({'pid': int(parts[0]), 'name': parts[1], 'mem': int(float(parts[2]))})
                    except ValueError:
                        pass
                continue
            if '=' in ln:
                k, v = ln.split('=', 1)
                h[k.strip()] = v.strip()

        def _num(k, default=0):
            try:
                return float(h.get(k, default))
            except ValueError:
                return default

        phys = int(_num('PHYS'))
        logical = int(_num('LOG'))
        vis = int(_num('VIS'))
        load = []
        for x in (h.get('LOAD', '') or '').split():
            try:
                load.append(float(x))
            except ValueError:
                pass
        memt_kb = _num('MEMT_KB')
        mema_kb = _num('MEMA_KB')
        mem_total_gb = round(memt_kb / 1048576.0, 1)
        mem_avail_gb = round(mema_kb / 1048576.0, 1)
        mem_used_gb = round(max(0.0, (memt_kb - mema_kb)) / 1048576.0, 1)
        mem_pct = round(100.0 * (memt_kb - mema_kb) / memt_kb, 1) if memt_kb > 0 else 0.0
        load1 = load[0] if load else 0.0
        cpu_pct = round(min(100.0, 100.0 * load1 / phys), 1) if phys > 0 else 0.0
        online = bool(stat_ok and h.get('HOST'))

        # 计算进程统计（vasp*/gpumd/nep）
        comp = [p for p in procs if re.match(r'^(vasp_std|vasp_gam|vasp_ncl|vasp|gpumd|nep)$', p['comm'])]
        gpumd = [p for p in comp if p['comm'] in ('gpumd', 'nep')]
        vasp = [p for p in comp if p['comm'].startswith('vasp')]
        other_cpu = 0.0
        for p in procs:
            if p['comm'] in ('mpirun', 'mpiexec', 'srun') or p in comp:
                continue
            if p['pcpu'] >= 20:
                other_cpu += p['pcpu']
        cores_busy = round(len(comp) + other_cpu / 100.0, 1)

        out['nodes'].append({
            'node': name, 'online': online,
            'host': h.get('HOST', ''), 'model': h.get('MODEL', ''),
            'phys': phys, 'logical': logical, 'vis': vis,
            'load': load, 'load1': load1,
            'cpu_pct': cpu_pct, 'cores_busy': cores_busy,
            'mem_total_gb': mem_total_gb, 'mem_avail_gb': mem_avail_gb,
            'mem_used_gb': mem_used_gb, 'mem_pct': mem_pct,
            'sampleTs': _num('SAMPLE_TS'), 'uptime_s': int(_num('UPTIME_S')), 'date': h.get('DATE', ''),
            'gpus': gpus, 'gpu_apps': gpu_apps,
            'has_gpu': len(gpus) > 0,
            'gpu_name': gpus[0]['name'] if gpus else '',
            'procs': procs, 'proc_count': len(procs),
            'cwd': {str(k): v for k, v in cwd.items()},
            'starttime': {str(k): v for k, v in starttime.items()},
            'compute': {'total': len(comp), 'gpumd': len(gpumd), 'vasp': len(vasp),
                        'vasp_pids': [p['pid'] for p in vasp], 'gpumd_pids': [p['pid'] for p in gpumd]},
        })
    return out


# --------------------------------------------------------------------------
# 任务探测：阶段表 / 进度 / ETA
# --------------------------------------------------------------------------

def parse_stages_csv(text):
    stages = []
    if not text:
        return stages
    rd = csv.DictReader(io.StringIO(text))
    for row in rd:
        try:
            stages.append({
                'stage': (row.get('stage') or '').strip(),
                't_start': float(row.get('T_start') or 0),
                't_end': float(row.get('T_end') or 0),
                'steps': int(float(row.get('steps') or 0)),
                'stride': int(float(row.get('stride') or 0)) or 0,
            })
        except Exception:
            continue
    return [s for s in stages if s['steps'] > 0]


def parse_stages_from_runin(runin_text):
    """没有 stages.csv 时，从 run.in 推断阶段（ensemble ... T_start T_end, dump_thermo, run）。"""
    if not runin_text:
        return []
    stages = []
    cur = None
    for ln in runin_text.splitlines():
        s = ln.strip()
        if s.startswith('ensemble '):
            p = s.split()
            if cur:
                stages.append(cur)
            t0 = t1 = 0.0
            if len(p) >= 4:
                try:
                    t0 = float(p[2]); t1 = float(p[3])
                except ValueError:
                    pass
            cur = {'stage': p[1] if len(p) > 1 else 'stage', 't_start': t0, 't_end': t1,
                   'steps': 0, 'stride': 0}
        elif s.startswith('dump_thermo ') and cur:
            try:
                cur['stride'] = int(float(s.split()[1]))
            except ValueError:
                pass
        elif s.startswith('run ') and cur:
            try:
                cur['steps'] = int(float(s.split()[1]))
            except ValueError:
                pass
            stages.append(cur); cur = None
    if cur and cur['steps'] > 0:
        stages.append(cur)
    return [s for s in stages if s['steps'] > 0]


def stage_label(st):
    t0 = int(round(st['t_start'])); t1 = int(round(st['t_end']))
    if t0 == t1:
        return '%d K' % t0
    return '%d K → %d K' % (t0, t1)


def _stage_rows(st):
    stride = st['stride'] or 0
    if stride <= 0:
        return 0
    return st['steps'] // stride


def gpumd_stage_state(stages, rows):
    """根据已完成 thermo 行数推算当前阶段、完成步数、总进度。"""
    total_steps = sum(s['steps'] for s in stages)
    total_rows = sum(_stage_rows(s) for s in stages)
    if rows >= total_rows and total_rows > 0:
        last = stages[-1]
        return {
            'index': len(stages) - 1, 'stage': last, 'done_in': last['steps'],
            'done': total_steps, 'total': total_steps, 'total_rows': total_rows,
            'progress': 100.0, 'finished': True, 'label': stage_label(last),
        }
    cum_rows = 0
    cum_steps = 0
    for i, s in enumerate(stages):
        r = _stage_rows(s)
        if rows < cum_rows + r or i == len(stages) - 1:
            done_in = min(max(rows - cum_rows, 0) * (s['stride'] or 0), s['steps'])
            done = cum_steps + done_in
            return {
                'index': i, 'stage': s, 'done_in': done_in,
                'done': done, 'total': total_steps, 'total_rows': total_rows,
                'progress': (100.0 * done / total_steps) if total_steps else None,
                'finished': False, 'label': stage_label(s),
            }
        cum_rows += r
        cum_steps += s['steps']
    return None


def row_times_ps(stages, n_rows_total):
    """给 thermo 行（0-based 全局序号）生成时间轴（ps），time_step 默认 1 fs。"""
    times = []
    cum = 0
    for s in stages:
        stride = s['stride'] or 0
        if stride <= 0:
            continue
        r = _stage_rows(s)
        for j in range(r):
            times.append((cum + (j + 1) * stride) / 1000.0)
        cum += s['steps']
    return times


def gpumd_series_from_rows(lines, stages, first_index=0):
    """把 thermo 行文本解析成曲线数组。first_index = 文本第一行对应的全局行号。"""
    T = []; P = []; V = []; U = []; E = []
    idx = first_index
    for ln in lines:
        p = ln.split()
        if len(p) != 18:
            idx += 1
            continue
        try:
            v = [float(x) for x in p]
        except ValueError:
            idx += 1
            continue
        if not all(math.isfinite(x) for x in v):
            idx += 1
            continue
        a, b, h, e, j, k, l, m, n = v[9:18]
        vol = abs(a * (j * n - k * m) - b * (e * n - k * l) + h * (e * m - j * l))
        T.append(round(v[0], 3))
        P.append(round((v[3] + v[4] + v[5]) / 3.0, 4))
        V.append(round(vol, 3))
        U.append(round(v[2], 4))
        E.append(round(v[1] + v[2], 4))
        idx += 1
    return T, P, V, U, E


# --------------------------------------------------------------------------
# VASP OSZICAR 解析
# --------------------------------------------------------------------------

_IONIC_RE = re.compile(r'^\s*(\d+)\s+T=\s*([-\d.Ee+]+).*?E=\s*([-\d.Ee+]+).*?F=\s*([-\d.Ee+]+).*?E0=\s*([-\d.Ee+]+)')
_STATIC_RE = re.compile(r'^\s*(\d+)\s+F=\s*([-\d.Ee+]+)\s+E0=\s*([-\d.Ee+]+)')
_ELEC_RE = re.compile(r'^\s*(DAV|RMM|CG|SDA|DMP|CG ):\s*(\d+)\s+([-\d.Ee+]+)\s+([-\d.Ee+]+)')


def parse_oszicar(text):
    """返回 {ionic: [{step,T,E,F,E0,static?}], scf_last: [{i, dE, e}]}。

    兼容 AIMD/离子步（T= ... E= ... F= ... E0=）与静态单点（NSW=1, IBRION=-1）的
    末行 '1 F= ... E0= ...'；scf_last 为最后一个离子/电子块内最后的电子迭代序列。
    """
    ionic = []
    scf = []
    scf_last = []
    for ln in text.splitlines():
        m = _IONIC_RE.match(ln)
        if m:
            try:
                ionic.append({'step': int(m.group(1)), 'T': float(m.group(2)),
                              'E': float(m.group(3)), 'F': float(m.group(4)),
                              'E0': float(m.group(5))})
            except ValueError:
                pass
            if scf:
                scf_last = scf
            scf = []
            continue
        ms = _STATIC_RE.match(ln)
        if ms:
            try:
                ionic.append({'step': int(ms.group(1)), 'T': None, 'E': float(ms.group(2)),
                              'F': float(ms.group(2)), 'E0': float(ms.group(3)), 'static': True})
            except ValueError:
                pass
            if scf:
                scf_last = scf
            scf = []
            continue
        m2 = _ELEC_RE.match(ln)
        if m2:
            try:
                scf.append({'i': int(m2.group(2)), 'e': float(m2.group(3)),
                            'dE': abs(float(m2.group(4)))})
            except ValueError:
                pass
    if scf:
        scf_last = scf
    return {'ionic': ionic, 'scf_last': scf_last}


# --------------------------------------------------------------------------
# 时间工具
# --------------------------------------------------------------------------

def parse_iso_ts(s):
    """'2026-12-24T10:53:43+0800' → epoch 秒。"""
    if not s:
        return None
    s = s.strip()
    for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S'):
        try:
            import datetime
            dt = datetime.datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                return dt.timestamp() + 8 * 3600  # 假设本地 +0800
            return dt.timestamp()
        except Exception:
            continue
    return None


def find_full_start(status_log):
    """从 status.log 找 'Starting run_xxx (full) <ISO>' 的时间。"""
    if not status_log:
        return None
    m = None
    for mm in re.finditer(r'Starting\s+run_\S+\s+\(full\)\s+(\S+)', status_log):
        m = mm
    if not m:
        return None
    return parse_iso_ts(m.group(1))


# --------------------------------------------------------------------------
# 异常监视 / GPU 占用检测辅助
# --------------------------------------------------------------------------

_FATAL_RULES = [
    (re.compile(r'CUDA\s+out\s+of\s+memory', re.I), 'CUDA out of memory'),
    (re.compile(r'\bcudaError\w*\b'), 'CUDA Error'),
    (re.compile(r'\bCUDA\s+[Ee]rror\b'), 'CUDA Error'),
    (re.compile(r'\bout\s+of\s+memory\b', re.I), 'Out of memory'),
    (re.compile(r'\bSegmentation\s+fault\b', re.I), 'Segmentation fault'),
]


def detect_fatal(text):
    """在日志文本中查找明确致命错误；返回 {category, reason, line} 或 None。"""
    if not text:
        return None
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        missing = re.search(r'error while loading shared libraries:\s*([^:\s]+):.*No such file or directory', s, re.I)
        if missing:
            return {'category': 'missing_library', 'line': s[:240],
                    'reason': '无法加载动态库 %s，请检查计算节点的 LD_LIBRARY_PATH 和库版本' % missing.group(1)[:96]}
        for pat, label in _FATAL_RULES:
            if pat.search(s):
                return {'category': 'fatal_log', 'reason': label, 'line': s[:240]}
    return None


def detect_trap(status_log):
    """检测 start.sh ERR trap 输出的失败标记（启动脚本非零退出）。"""
    if not status_log:
        return None
    for ln in status_log.splitlines():
        s = ln.strip()
        if s.startswith('FAILED.') or s.startswith('Failed.'):
            return {'category': 'exit_code',
                    'reason': '启动脚本返回非零退出码（status.log：%s）' % s[:160],
                    'line': s[:240]}
    return None


def status_log_returned(status_log):
    """status.log 末尾是否包含正常结束的 'Return <report>' 行。"""
    if not status_log:
        return None
    for ln in reversed(status_log.splitlines()):
        s = ln.strip()
        if s.startswith('Return '):
            return s[:240]
    return None


_GRAPHICAL_RE = re.compile(
    r'^(x|xorg|xwayland|gnome-shell|gnome-shell-.*|kwin.*|mutter|weston|compiz|sddm.*|gdm.*|gdm-x-session|'
    r'lightdm|xfwm4|plasmashell|mate-shell|cinnamon|openbox|fluxbox|i3|sway|wayland-.*)$', re.I)


def _display_program(path, info):
    """由 nvidia-smi 进程路径 + ps 信息推导易读的程序名（如 ld-linux → otherapp）。"""
    import os
    base = os.path.basename(path or '')
    if base and not re.match(r'^(ld-linux.*\.so.*|libc\.so.*|python3?(\.\d+)?)$', base):
        return base
    args = ((info or {}).get('args') or '').split()
    cand = ''
    for t in args:
        if t.startswith('-') or ':' in t or not t.startswith('/'):
            continue
        bn = os.path.basename(t)
        if re.search(r'\.so(\.|$)', bn):
            continue
        if '/bin/' in t:
            cand = bn
            break
        if not cand and re.match(r'^[A-Za-z0-9_.+-]+$', bn):
            cand = bn
    if not cand and path and '/lib/' in path:
        d = os.path.basename(path.split('/lib/')[0])
        cand = re.sub(r'[0-9].*$', '', d) or d
    return cand or base or '进程'


def parse_gpu_check(raw):
    """解析 gpu_check 动作的远端输出（GPU= / APP= / PROC= / NVFAIL= / APPFAIL=）。"""
    res = {'ok': False, 'error': '', 'host': '', 'node': '',
           'gpus': [], 'processes': [], 'ignored': [], 'busy': False}
    if not raw:
        res['error'] = 'GPU 检测无输出'
        return res
    apps = []
    procs = {}
    nvfail = appfail = ''
    reports = False
    for ln in raw.replace('\r', '').splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith('HOST='):
            res['host'] = s[5:].strip(); continue
        if s.startswith('NODE='):
            res['node'] = s[5:].strip(); continue
        if s.startswith('NVFAIL='):
            nvfail = s[7:].strip(); continue
        if s.startswith('APPFAIL='):
            appfail = s[8:].strip() or '查询失败'; continue
        if s.startswith('GPU='):
            p = [x.strip() for x in s[4:].split(',')]
            if len(p) >= 5:
                try:
                    res['gpus'].append({'index': int(p[0]), 'name': ','.join(p[1:-3]),
                                        'util': int(float(p[-3])), 'mem_used': int(float(p[-2])),
                                        'mem_total': int(float(p[-1]))})
                except ValueError:
                    pass
            continue
        if s.startswith('APP='):
            p = [x.strip() for x in s[4:].split(',')]
            if len(p) < 3 or not p[0].isdigit():
                appfail = '无法解析 GPU 计算进程'
            else:
                apps.append({'pid': int(p[0]), 'name': ','.join(p[1:-1]),
                             'mem': int(p[-1]) if p[-1].isdigit() else None})
            continue
        if s.startswith('PROC='):
            t = s[5:].strip().split(None, 3)
            if len(t) >= 3:
                try:
                    procs[int(t[0])] = {'pid': int(t[0]), 'user': t[1], 'comm': t[2],
                                        'args': (t[3] if len(t) > 3 else t[2])}
                except ValueError:
                    pass
            continue
    if nvfail or not res['gpus']:
        res['error'] = 'nvidia-smi 查询 GPU 失败：' + (nvfail or '无 GPU 信息')
        return res
    if appfail:
        res['error'] = 'nvidia-smi 查询计算进程失败：' + appfail
        return res
    res['ok'] = True
    for a in apps:
        path = a.get('name') or ''
        info = procs.get(a['pid']) or {}
        base = os.path.basename(path)
        comm = (info.get('comm') or '').strip()
        if _GRAPHICAL_RE.match(base) or _GRAPHICAL_RE.match(comm):
            res['ignored'].append({'pid': a['pid'], 'program': base or comm, 'mem_mib': a.get('mem')})
            continue
        res['processes'].append({
            'pid': a['pid'], 'user': info.get('user') or '—',
            'program': _display_program(path, info), 'mem_mib': a.get('mem', 0),
            'path': path, 'comm': comm,
        })
    res['busy'] = len(res['processes']) > 0
    return res


def parse_monitor(raw):
    """Parse scheduler jobs or group same-account processes without assuming ownership."""
    nodes, jobs, groups = {}, [], {}
    result = {'mode': '', 'account': '', 'fallback': False}
    for line in raw.splitlines():
        parts = line.strip().split('|')
        tag = parts[0]
        if tag == 'MODE' and parts[1:] in (['ssh'], ['slurm']):
            result['mode'] = parts[1]
        elif tag == 'ACCOUNT' and len(parts) == 2:
            result['account'] = parts[1]
        elif tag == 'WARN':
            result['fallback'] = True
        elif tag == 'NODE' and len(parts) >= 6:
            _, node, state, cores, mem, gpu = parts[:6]
            nodes[node] = dict(node=node, state=state, cpu=cores, memory=mem, gpu=gpu)
        elif tag == 'JOB' and len(parts) >= 8:
            _, job, state, elapsed, limit, hosts, cpu, name = line.split('|', 7)
            jobs.append(dict(id=job, state=state, elapsed=elapsed, remaining=limit,
                             nodes=hosts or '—', cpu=cpu, name=name))
        elif tag == 'DOWN' and len(parts) == 2:
            nodes[parts[1]] = dict(node=parts[1], state='未响应')
        elif tag == 'SSH' and len(parts) >= 3:
            node = parts[1]
            if parts[2] == 'STAT' and len(parts) == 7:
                nodes[node] = dict(node=node, state='在线', cpu=parts[3] + ' / ' + parts[4],
                                   memory=parts[5], gpu=parts[6] or '—')
            elif parts[2] == 'PROC' and len(parts) == 8:
                pid, group, age, program, folder = parts[3:]
                if not all(v.isdigit() and len(v) <= 12 for v in (pid, group, age)):
                    continue
                key = (node, group, program, folder)
                row = groups.setdefault(key, dict(nodes=node, id=group, name=folder or '—',
                                                  program=program, count=0, age=0, pids=[]))
                row['pids'].append(pid)
                row['count'] += 1
                row['age'] = max(row['age'], int(age))
    if not result['mode']:
        raise ValueError('未取得监控数据')
    for row in groups.values():
        h, rest = divmod(row['age'], 3600)
        row['elapsed'] = '%d:%02d:%02d' % (h, rest // 60, rest % 60)
        jobs.append(row)
    result.update(nodes=[nodes[n] for n in sorted(nodes)], jobs=sorted(jobs, key=lambda j: (j['nodes'], j['id'])))
    return result
