# -*- coding: utf-8 -*-
"""模拟数据提供者（HF_WEB_MOCK=1 或 data/settings.json mock=true 时启用）。

结构字段与 live 模式完全一致，便于前端只对接一套 schema。
用于离线开发、UI 演示与自动化测试；不会发起任何 SSH 或真实提交。
"""
import math
import os
import json
from pathlib import Path
import random
import time
import uuid as _uuid
import workspace
import workspace_fs
import uploads
import task_spec as ts


def _ts():
    return time.time()


NODES_BASE = [
    # node, online, load1, mem_total_gb, mem_avail_gb, gpus, vasp, gpumd
    ('node04', True, 24.0, 502.4, 370.1, None, 24, 0),
    ('node05', True, 22.0, 251.4, 231.3, ('NVIDIA GeForce RTX 4090', 92, 2905, 24564, 58), 20, 1),
    ('node06', True, 21.0, 251.4, 231.5, None, 20, 0),
    ('node07', True, 17.9, 251.4, 222.0, None, 28, 0),
    ('node08', True, 20.2, 502.4, 482.2, ('NVIDIA GeForce RTX 4090', 100, 2872, 24564, 61), 28, 1),
    ('node09', True, 18.3, 251.4, 239.4, None, 28, 0),
    ('node10', True, 20.0, 219.9, 192.6, None, 20, 0),
    ('node11', True, 1.01, 251.4, 223.7, None, 0, 0),
    *[('node%02d' % n, True, 0.5, 251.4, 220.0, None, 0, 0) for n in range(12, 20)],
    ('node20', False, 0, 0, 0, None, 0, 0),
]


def _mk_nodes():
    out = []
    now = time.time()
    for node, online, load1, memt, mema, gpu, nvasp, ngpumd in NODES_BASE:
        d = {
            'node': node, 'online': online,
            'host': node if online else '', 'model': 'Intel(R) Xeon(R) Gold 6133 CPU @ 2.50GHz' if online else '',
            'phys': 40 if online else 0, 'logical': 80 if online else 0, 'vis': 80 if online else 0,
            'load': [load1, load1 * 0.98, load1 * 1.05] if online else [],
            'load1': load1, 'cpu_pct': round(min(100.0, load1 / 40.0 * 100), 1) if online else 0.0,
            'cores_busy': round(nvasp + ngpumd + 0.5, 1) if online else 0.0,
            'mem_total_gb': memt, 'mem_avail_gb': mema, 'mem_used_gb': round(memt - mema, 1),
            'mem_pct': round(100.0 * (memt - mema) / memt, 1) if memt else 0.0,
            'uptime_s': 1275587 + hash(node) % 5000, 'date': time.strftime('%Y-%m-%d %H:%M:%S'),
            'gpus': [], 'gpu_apps': [], 'has_gpu': False, 'gpu_name': '',
            'procs': [], 'proc_count': 0, 'cwd': {},
            'compute': {'total': nvasp + ngpumd, 'gpumd': ngpumd, 'vasp': nvasp, 'vasp_pids': [], 'gpumd_pids': []},
        }
        if gpu:
            d['has_gpu'] = True
            d['gpu_name'] = gpu[0]
            d['gpus'] = [{'index': 0, 'name': gpu[0], 'util': gpu[1], 'mem_used': gpu[2],
                          'mem_total': gpu[3], 'temp': gpu[4]}]
            gpumd_name = {'node05': 'task_gpu_a', 'node08': 'task_gpu_b'}.get(node, 'gpumd')
            d['gpu_apps'] = [
                {'pid': 140000 + (hash(node) % 9000), 'name': '/opt/gpumd/bin/gpumd', 'mem': 1364},
                {'pid': 147035, 'name': 'otherapp/ld-linux-x86-64.so.2', 'mem': 1496},
            ]
            d['cwd'] = {'140000': '/srv/shared/project/runs/%s/run_full_demo' % gpumd_name}
        if online:
            procs = []
            base = 100000 + (hash(node) % 50000)
            for i in range(nvasp):
                procs.append({'pid': base + i, 'comm': 'vasp_std', 'etimes': 1833 + i, 'pcpu': 99.9,
                              'pmem': 0.3, 'rss_kb': 700000, 'args': 'vasp_std'})
            if ngpumd:
                procs.append({'pid': base + 900 + (1 if node == 'node08' else 0), 'comm': 'gpumd',
                              'etimes': 584 + (1 if node == 'node08' else 0), 'pcpu': 100.0, 'pmem': 0.0,
                              'rss_kb': 131764, 'args': '/opt/gpumd/bin/gpumd'})
            d['procs'] = procs
            d['proc_count'] = len(procs)
        out.append(d)
    return out


def _gen_gpumd_curve(seed, n=600, t_center=1500.0, t_amp=120.0, vpa=16.5):
    rnd = random.Random(seed)
    time_ps = []; T = []; P = []; V = []; U = []; E = []
    t = 0.0
    u0 = -7510.0
    for i in range(n):
        t += 1.6
        ti = t_center + t_amp * math.sin(i / 37.0) + rnd.uniform(-25, 25)
        pi = 0.25 * math.sin(i / 23.0) + rnd.uniform(-0.35, 0.35)
        vi = 736 * (vpa + 0.08 * math.sin(i / 41.0) + rnd.uniform(-0.02, 0.02))
        ui = u0 + 0.02 * i + 4.0 * math.sin(i / 19.0)
        ki = 365.0 + 6.0 * math.sin(i / 31.0) + rnd.uniform(-3, 3)
        time_ps.append(round(t, 1)); T.append(round(ti, 1)); P.append(round(pi, 3))
        V.append(round(vi, 2)); U.append(round(ui, 3)); E.append(round(ui + ki, 3))
    return {'kind': 'gpumd', 'path': 'run_full_demo/thermo.out', 'n': n, 'time_ps': time_ps,
            'T': T, 'P': P, 'V': V, 'U': U, 'E': E, 'updatedAt': time.time(), 'lines_total': n}


def _gen_vasp_curves():
    ionic = []
    rnd = random.Random(7)
    for i in range(1, 121):
        ionic.append({'step': i, 'T': round(300 + 1200 * (1 - math.exp(-i / 30.0)) + rnd.uniform(-8, 8), 1),
                      'E': round(-946.5 + 0.05 * math.sin(i / 9.0) - 0.0004 * i, 4),
                      'F': round(-946.6 + 0.04 * math.sin(i / 9.0) - 0.0004 * i, 4),
                      'E0': round(-946.55 + 0.05 * math.sin(i / 9.0) - 0.0004 * i, 4)})
    scf = [{'i': k, 'e': round(-946.5 * (1 - 0.0001 * k), 6), 'dE': float('%.3e' % (0.2 * (0.45 ** k)))}
           for k in range(1, 15)]
    return {'kind': 'vasp', 'path': 'run_vasp/OSZICAR', 'updatedAt': time.time(),
            'ionic': ionic, 'scf_last': scf, 'n': len(ionic)}


def _mk_tasks():
    now = time.time()
    tasks = [
        {'name': 'task_gpu_b', 'node': 'node08', 'dir': '/srv/shared/project/runs/task_gpu_b/20261224_105254/task_gpu_b/',
         'startTime': '2026-12-24 10:54:14', 'status': 'running', 'kind': 'gpumd',
         'stageText': '1500 K → 873 K', 'stageName': 'cool873',
         'progress': 42.6, 'elapsedSec': 18756, 'etaSec': 25080, 'elapsedText': '05:12:36', 'etaText': '06:58:20',
         'stepsDone': 11129160, 'stepsTotal': 26124000, 'gpu': 'NVIDIA GeForce RTX 4090', 'report': False,
         'updatedAt': now - 4},
        {'name': 'task_gpu_a', 'node': 'node05', 'dir': '/srv/shared/project/runs/task_gpu_a/20261224_105242/task_gpu_a/',
         'startTime': '2026-12-24 10:53:37', 'status': 'running', 'kind': 'gpumd',
         'stageText': '873 K', 'stageName': 'hold873',
         'progress': 78.4, 'elapsedSec': 34872, 'etaSec': 9610, 'elapsedText': '09:41:12', 'etaText': '02:40:10',
         'stepsDone': 22362816, 'stepsTotal': 28524000, 'gpu': 'NVIDIA GeForce RTX 4090', 'report': False,
         'updatedAt': now - 6},
        {'name': 'task_vasp_a', 'node': 'node11', 'dir': '/srv/shared/project/runs/task_vasp_a/20261223_195415/task_vasp_a/',
         'startTime': '2026-12-23 20:06:44', 'status': 'completed', 'kind': 'gpumd',
         'stageText': '3800 K → 1500 K', 'stageName': 'quench',
         'progress': 100.0, 'elapsedSec': 10240, 'etaSec': 0, 'elapsedText': '02:50:40', 'etaText': '00:00:00',
         'stepsDone': 1500000, 'stepsTotal': 1500000, 'gpu': 'NVIDIA GeForce RTX 4090', 'report': True,
         'updatedAt': now - 86400},
        {'name': 'task_vasp_b', 'node': 'node07', 'dir': '/srv/shared/project/runs/task_vasp_b/20261223_222959/task_vasp_b/',
         'startTime': '2026-12-23 22:30:39', 'status': 'completed', 'kind': 'gpumd',
         'stageText': '1500 K', 'stageName': 'hot',
         'progress': 100.0, 'elapsedSec': 7210, 'etaSec': 0, 'elapsedText': '02:00:10', 'etaText': '00:00:00',
         'stepsDone': 800000, 'stepsTotal': 800000, 'gpu': '', 'report': True, 'updatedAt': now - 86000},
        {'name': 'task_vasp_c', 'node': 'node04', 'dir': '/srv/shared/project/runs/task_vasp_c/20261222_091500/task_vasp_c/',
         'startTime': '2026-12-22 09:15:00', 'status': 'completed', 'kind': 'vasp',
         'stageText': '离子步 120/120', 'stageName': '',
         'progress': 100.0, 'elapsedSec': 52000, 'etaSec': 0, 'elapsedText': '14:26:40', 'etaText': '00:00:00',
         'stepsDone': 120, 'stepsTotal': 120, 'gpu': '', 'report': True, 'updatedAt': now - 170000},
    ]

    def _mk_tail(n, last_lines):
        rows = []
        for i in range(n):
            if i < n - len(last_lines):
                rows.append('[%02d:%02d:%02d] %d steps completed.' % (2 + i // 60, i % 60, 0, 20000 + i * 1600))
            else:
                rows.append(last_lines[i - (n - len(last_lines))])
        return rows

    for nm, node, st, reason, cat, el_txt, el_sec, tail_lines, elapsed_base in [
        ('demo_fail', 'node08', 'failed', 'CUDA out of memory', 'fatal_log', '02:36:18', 9378,
         ['Dump thermo every 1600 steps.',
          'RuntimeError: CUDA out of memory. Tried to allocate 512.00 MiB (GPU 0; 23.99 GiB total capacity)',
          'FAILED. Inspect status.log, log and pilot/log'], '2026-12-24 09:10:02'),
        ('demo_stall', 'node05', 'stalled', 'GPUMD 超过 300 秒无计算进展（数据文件最后更新于 00:05:00，距今 00:06:12）', 'stalled',
         '03:25:00', 12300, ['Dump thermo every 1600 steps.', '    ...no new thermo lines for 372 s...'], '2026-12-24 08:20:11'),
        ('demo_unreach', 'node20', 'unreachable', '节点 node20 离线或 SSH 无法连接，无法确认任务状态（不判定为异常）', 'unreachable',
         '01:23:20', 5000, [], '2026-12-24 07:00:00'),
    ]:
        t = {'name': nm, 'node': node, 'dir': '/srv/shared/project/runs/%s/20261224_demo/%s/' % (nm, nm),
             'startTime': elapsed_base, 'status': st, 'kind': 'gpumd' if st != 'unreachable' else None,
             'stageText': {'failed': '1500 K → 873 K', 'stalled': '873 K', 'unreachable': '未知'}.get(st, '未知'),
             'stageName': '', 'progress': None if st == 'unreachable' else (42.0 if st == 'failed' else 61.3),
             'progressKnown': st != 'unreachable', 'elapsedSec': el_sec, 'elapsedText': el_txt,
             'etaSec': None, 'etaText': '未知', 'done': None, 'total': None, 'stepsDone': 0, 'stepsTotal': 0,
             'gpu': 'NVIDIA GeForce RTX 4090' if node in ('node05', 'node08') else '',
             'report': False, 'updatedAt': now - (120 if st == 'failed' else 372), 'note': '' if st != 'unreachable' else reason,
             'reason': reason, 'reasonCategory': cat, 'anomaly': None}
        if st in ('failed', 'stalled'):
            tail = _mk_tail(100, tail_lines)
            t['anomaly'] = {'id': '%s-%d-mock' % (nm, int(now)), 'name': nm, 'status': st, 'sig': st + '|' + reason,
                            'reason': reason, 'category': cat, 'node': node, 'elapsedSec': el_sec,
                            'elapsedText': el_txt, 'detectedAt': now - 60, 'detectedText': time.strftime('%Y-%m-%d %H:%M:%S'),
                            'logPath': 'run_full_demo/log', 'logTail': tail, 'lineCount': len(tail), 'active': True}
        tasks.append(t)
    return tasks


# ---- shared local helpers (copied from service module-level helpers) ----
def _local_list_entries(task_dir, rel, expected_outputs=None, rules=None):
    """mock/本地：在任务目录内列目录（不跟随越界符号链接）。"""
    root = os.path.realpath(task_dir)
    rel = '' if not rel else ts.safe_rel_path(rel)
    cur = root if not rel else ts.safe_join(root, rel)
    if not os.path.exists(cur):
        raise ts.SpecError('路径不存在: ' + (rel or '/'))
    if os.path.isfile(cur) and not os.path.isdir(cur):
        if os.path.islink(cur) and not os.path.realpath(cur).startswith(root + os.sep):
            raise ts.SpecError('符号链接越界')
        st = os.stat(cur)
        e = {'name': os.path.basename(cur), 'type': 'file', 'size': st.st_size,
             'mtime': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime)), 'path': rel}
        e.update(ts.result_recommendations(rel, expected_outputs, rules))
        return [e]
    if not os.path.isdir(cur):
        raise ts.SpecError('路径不可浏览')
    entries = []
    for ent in sorted(os.scandir(cur), key=lambda x: (not x.is_dir(), x.name.lower())):
        p = ent.path
        if os.path.islink(p) and not os.path.realpath(p).startswith(root + os.sep):
            continue
        relf = (rel + '/' + ent.name) if rel else ent.name
        try:
            st = ent.stat(follow_symlinks=False)
        except OSError:
            continue
        if ent.is_dir(follow_symlinks=False):
            total = 0; cnt = 0
            for dp, dns, fns in os.walk(p, followlinks=False):
                dns[:] = [d for d in dns if not os.path.islink(os.path.join(dp, d))]
                for fn in fns:
                    fp = os.path.join(dp, fn)
                    try:
                        if os.path.islink(fp) and not os.path.realpath(fp).startswith(root + os.sep):
                            continue
                        total += os.path.getsize(fp); cnt += 1
                    except OSError:
                        pass
            e = {'name': ent.name, 'type': 'dir', 'size': total, 'fileCount': cnt,
                 'mtime': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime)), 'path': relf}
        else:
            e = {'name': ent.name, 'type': 'file', 'size': st.st_size,
                 'mtime': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime)), 'path': relf}
            e.update(ts.result_recommendations(relf, expected_outputs, rules))
        entries.append(e)
    return entries


def _local_collect_files(task_dir, rels):
    """展开选定文件/目录为文件列表 [(rel, src, size)]；严格限制在任务目录内。"""
    root = os.path.realpath(task_dir)
    out = []
    seen = set()
    for rel in rels:
        r = ts.safe_rel_path(rel)
        src = ts.safe_join(root, r)
        if not os.path.exists(src):
            raise ts.SpecError('路径不存在: ' + r)
        if os.path.islink(src) and not os.path.realpath(src).startswith(root + os.sep):
            raise ts.SpecError('符号链接越界: ' + r)
        if os.path.isdir(src):
            for f in ts.list_files(src):
                fr = r + '/' + f['path']
                fp = ts.safe_join(root, fr)
                if fr in seen:
                    continue
                if os.path.islink(fp) and not os.path.realpath(fp).startswith(root + os.sep):
                    raise ts.SpecError('符号链接越界: ' + fr)
                if os.path.isfile(fp):
                    seen.add(fr); out.append((fr, fp, os.path.getsize(fp)))
        else:
            if r in seen:
                continue
            seen.add(r); out.append((r, src, os.path.getsize(src)))
    return out


def _stamp_dir(base, task_name):
    base = Path(base)
    safe = ts.default_name_from(task_name)
    stamp = time.strftime('%Y%m%d_%H%M%S')
    d = base / safe / stamp
    i = 1
    while d.exists():
        d = base / safe / ('%s_%d' % (stamp, i)); i += 1
    d.mkdir(parents=True, exist_ok=True)
    return d



class MockService:
    mock = True

    def __init__(self):
        self._tasks = _mk_tasks()
        self._nodes = _mk_nodes()
        self._tokens = {}

    # ---------- 个人工作空间（mock） ----------
    def _ws(self):
        try:
            return workspace.mock_store().active()
        except Exception:
            return None

    def _ws_meta(self, ws):
        if not ws:
            return []
        try:
            return workspace_fs.list_tasks(ws.get('remoteDir'), ws.get('uuid'))
        except Exception:
            return []

    def _annotate_mock_nodes(self):
        ws = self._ws()
        metas = self._ws_meta(ws)
        mine = metas[0] if metas else None
        for nd in self._nodes:
            node = nd.get('node')
            for p in nd.get('procs') or []:
                cwd = ''
                if node == 'node05' and p.get('comm') == 'gpumd' and mine:
                    cwd = str(mine.get('taskDir') or '')
                    p.update({'ownerType': 'mine', 'ownerLabel': '我的任务',
                              'ownerTask': mine.get('taskName') or '', 'ownerUuid': ws.get('uuid') or ''})
                elif node == 'node08' and p.get('comm') == 'gpumd':
                    cwd = '/srv/shared/other/AtomFlow/runs/demo_task_1'
                    p.update({'ownerType': 'other', 'ownerLabel': '其他任务', 'ownerTask': '', 'ownerUuid': ''})
                else:
                    p.update({'ownerType': 'unknown', 'ownerLabel': '未识别任务', 'ownerTask': '', 'ownerUuid': ''})
                if cwd:
                    nd.setdefault('cwd', {})[str(p.get('pid'))] = cwd

    # ---------- info / nodes ----------
    def info(self):
        names = ['node%02d' % i for i in range(2, 11)]
        return {
            'version': '1.0.0-mock', 'mock': True,
            'auth': {'loggedIn': True, 'hasFingerprint': True, 'fingerprintMasked': 'MOCK:FP:00:00:00:00',
                     'user': 'mockuser', 'host': 'mock-server', 'port': 22},
            'config': {'allowedNodes': names, 'repo': 'mock-org/demo-project', 'branch': 'main',
                       'pkgDirName': '计算包', 'resultDirName': '计算结果', 'base': '/srv/shared/project'},
            'tasks': [{'name': t['name'], 'node': t['node'], 'dir': t['dir'], 'time': t['startTime']} for t in self._tasks],
            'taskCount': len(self._tasks),
        }

    def nodes(self, force=False):
        self._nodes = _mk_nodes()
        self._annotate_mock_nodes()
        now = time.time()
        disks = [
            {'mount': '/data/shared', 'total': 7938339770368, 'used': 5860679614464, 'avail': 1677565218816, 'pct': 78.0,
             'total_gb': 7393.2, 'used_gb': 5458.2, 'avail_gb': 1562.6},
            {'mount': '/home', 'total': 2146435072000, 'used': 1841153449984, 'avail': 305281622016, 'pct': 86.0,
             'total_gb': 1999.0, 'used_gb': 1714.7, 'avail_gb': 284.3},
        ]
        return {'nodes': self._nodes, 'disks': disks, 'admin': {'host': 'admin', 'date': time.strftime('%Y-%m-%d %H:%M:%S')},
                'generated_at': now}

    def node_top(self, node):
        return 'top - 11:00:00 up 14 days, load average: 20.22, 22.32, 24.21\n（模拟数据）'

    # ---------- tasks ----------
    def tasks(self, force=False):
        ws = self._ws()
        out = []
        # 旧记录：只读，按已有工作目录与当前工作空间关联
        for orig in self._tasks:
            t = dict(orig)
            assoc = workspace.legacy_association(t.get('dir'), ws)
            t.update(assoc)
            t['legacy'] = True
            t['isLegacy'] = True
            t['workspace'] = False
            t['taskUuid'] = ''
            t['canLog'] = True
            t['canCurves'] = True
            t['canDownload'] = bool(t.get('report'))
            t['deleteEnabled'] = False
            t['terminateEnabled'] = False
            t['ownerUuid'] = (ws.get('uuid') if assoc.get('linked') else '')
            t['ownerIdentifier'] = (ws.get('identifier') if assoc.get('linked') else '')
            t['ownerNickname'] = (ws.get('nickname') if assoc.get('linked') else '')
            out.append(t)
        # 当前个人工作空间任务（仅本工作空间 UUID）
        if ws:
            now = time.time()
            for m in self._ws_meta(ws):
                ex = m.get('exitCode')
                st = 'running'
                if ex is not None:
                    st = 'completed' if ex == 0 else 'failed'
                elif m.get('status') == 'submit_failed':
                    st = 'failed'
                elif m.get('status') == 'running':
                    st = 'running'
                else:
                    st = 'running'
                t = {
                    'name': m.get('taskName') or m.get('name'), 'node': m.get('node') or '',
                    'dir': m.get('taskDir'), 'taskUuid': m.get('taskUuid'),
                    'startTime': m.get('submitTime') or '', 'startTs': m.get('submitTs'),
                    'pid': m.get('pid') or '', 'processStartTime': m.get('processStartTime') or '',
                    'nodeOnline': True, 'kind': 'vasp' if str(m.get('taskName', '')).upper().startswith('VASP') else 'gpumd',
                    'status': st, 'progress': 100.0 if st == 'completed' else (0.0 if st == 'failed' else 35.0),
                    'progressKnown': True, 'stageText': ('已完成（模拟）' if st == 'completed' else ('个人工作空间任务（模拟）' if st == 'running' else '失败（模拟）')),
                    'stageName': '', 'stageIndex': None, 'stageCount': None, 'stageProgress': None,
                    'done': None, 'total': None, 'elapsedSec': max(0.0, now - (m.get('submitTs') or now)),
                    'etaSec': None, 'elapsedText': '00:00:10', 'etaText': '未知',
                    'updatedAt': now, 'report': st == 'completed',
                    'reportList': [], 'files': [], 'note': '', 'reason': ('' if st != 'failed' else ('计算进程退出码 %s（非零退出）' % ex if ex is not None else '提交失败')),
                    'reasonCategory': ('exit_code' if (st == 'failed' and ex is not None) else ('submit_failed' if st == 'failed' else '')),
                    'anomaly': None, 'workerRunning': False, 'fatalLine': '',
                    'legacy': False, 'isLegacy': False, 'workspace': True, 'readOnly': False,
                    'ownerType': 'mine', 'ownerLabel': '我的任务', 'ownerUuid': ws.get('uuid'),
                    'ownerIdentifier': ws.get('identifier'), 'ownerNickname': ws.get('nickname'),
                    'canLog': True, 'canCurves': True, 'canDownload': st == 'completed',
                    'deleteEnabled': False, 'terminateEnabled': False,
                    'exitCode': ex, 'submitTime': m.get('submitTime') or '',
                    'cpuCores': m.get('cpuCores'), 'gpuIds': m.get('gpuIds') or [],
                    'spec': m.get('spec'), 'command': m.get('command') or ((m.get('spec') or {}).get('command') if isinstance(m.get('spec'), dict) else ''),
                    'template': (m.get('spec') or {}).get('type') if isinstance(m.get('spec'), dict) else (m.get('template') or ''),
                    'program': m.get('program') or '', 'taskSource': m.get('taskSource') or ('workspace' if not m.get('spec') else 'custom'),
                }
                out.append(t)
        return out

    def task(self, name, task_uuid=None):
        cands = []
        for t in self.tasks():
            if task_uuid:
                if t.get('taskUuid') == task_uuid:
                    return t
            elif t['name'] == name:
                cands.append(t)
        for t in cands:
            if t.get('workspace'):
                return t
        return cands[0] if cands else None

    def task_curves(self, name, lines=1500, task_uuid=None):
        t = self.task(name, task_uuid)
        if not t:
            if task_uuid:
                return {'kind': None, 'error': '任务不存在或不属于当前工作空间'}
            return None
        if t.get('kind') == 'vasp':
            return _gen_vasp_curves()
        seed = abs(hash(t.get('taskUuid') or name)) % 100000
        if name == 'task_gpu_b':
            return _gen_gpumd_curve(seed, n=700, t_center=1180.0, t_amp=260.0, vpa=16.5)
        if name == 'task_gpu_a':
            return _gen_gpumd_curve(seed, n=700, t_center=880.0, t_amp=60.0, vpa=16.2)
        return _gen_gpumd_curve(seed, n=500, t_center=3800.0, t_amp=400.0, vpa=16.0)

    def task_log(self, name, lines=200, task_uuid=None):
        t = self.task(name, task_uuid)
        if not t:
            if task_uuid:
                return {'path': None, 'text': '', 'error': '任务不存在或不属于当前工作空间'}
            return None
        an = t.get('anomaly')
        if an and an.get('logTail'):
            rows = list(an.get('logTail'))
            return {'path': an.get('logPath') or 'run_full_demo/log', 'size': len(rows) * 60, 'mtime': time.time(),
                    'lines_total': len(rows), 'text': '\n'.join(rows[-int(lines):]) + '\n'}
        rows = []
        rows.append('（模拟日志）%s @ %s  阶段 %s' % (t['name'], t['node'], t['stageText']))
        base = int((t.get('stepsDone') or 0))
        k = base // 20000
        for i in range(max(0, k - 8), k + 1):
            rows.append('    %d steps completed.' % (i * 20000))
        return {'path': 'run_full_demo/log', 'size': 4394, 'mtime': time.time(), 'lines_total': len(rows),
                'text': '\n'.join(rows[-int(lines):]) + '\n'}

    # ---------- packages / results / history ----------
    # ---------------- 通用任务 / SFTP 结果浏览器（mock） ----------------
    def _task_for_files(self, name, task_uuid=None):
        t = self.task(name, task_uuid)
        if not t or t.get('legacy') or not t.get('taskUuid') or t.get('ownerType') != 'mine':
            raise ValueError('仅支持浏览当前个人工作空间内的任务目录')
        return t

    def _spec_for_task(self, t):
        spec = t.get('spec')
        if isinstance(spec, dict):
            return spec
        return {'expected_outputs': [], 'files': {'restricted': []}}

    def _local_result_root(self):
        ws = self._ws()
        root = (ws or {}).get('localResultDir') or str(workspace._root() / 'mock_results')
        os.makedirs(root, exist_ok=True)
        return root

    def custom_precheck(self, draft_id, node):
        try:
            st = uploads.state(draft_id)
        except Exception as e:
            return {'ok': False, 'error': str(e)}
        spec = st.get('spec')
        if not spec:
            return {'ok': False, 'error': 'atomflow.json 无效或缺失'}
        name = spec.get('name') or st.get('name')
        if not name:
            return {'ok': False, 'error': '任务名称不合法'}
        nd = next((n for n in self.nodes(force=True).get('nodes', []) if n.get('node') == node), None)
        if not nd or not nd.get('online'):
            return {'ok': False, 'error': '节点不存在或离线'}
        need = {'cpu': int(spec['resources'].get('cpu') or 0), 'gpu': int(spec['resources'].get('gpu') or 0)}
        free_cpu = max(0.0, (nd.get('phys') or 0) - (nd.get('cores_busy') or 0))
        ws = self._ws()
        dup = any(t.get('name') == name and t.get('status') == 'running' and t.get('ownerType') == 'mine' for t in self.tasks())
        checks = [
            {'name': '节点在线', 'ok': True, 'detail': '在线（模拟）'},
            {'name': 'CPU 资源', 'ok': free_cpu >= need['cpu'], 'detail': '需 %d 核 / 估算空闲 %.1f 核' % (need['cpu'], free_cpu)},
            {'name': 'GPU 资源', 'ok': (not need['gpu']) or nd.get('has_gpu'), 'detail': '需 %d 块 / %s' % (need['gpu'], nd.get('gpu_name') or '无 GPU')},
            {'name': '禁止 admin 计算', 'ok': True, 'detail': '已禁止 admin / 控制节点'},
            {'name': '重复提交检查', 'ok': not dup, 'detail': '当前工作空间已有同名任务在运行' if dup else '未发现同名任务在运行'},
            {'name': '个人工作空间', 'ok': bool(ws), 'detail': ('个人标识 %s' % ws.get('identifier')) if ws else '尚未配置个人工作空间'},
            {'name': '上传文件安全检查', 'ok': True, 'detail': '%d 个文件 · %s · 尚未执行任何脚本' % (st.get('fileCount', 0), ts.TEMPLATES.get(spec.get('type'), {}).get('label', spec.get('type')))},
        ]
        gpu_check = None; requires_ack = False
        if need.get('gpu', 0) > 0:
            gpu_check = self._gpu_check(node)
            if not gpu_check.get('ok'):
                checks.append({'name': 'GPU 占用检测', 'ok': False, 'detail': '无法确认 GPU 是否空闲：' + (gpu_check.get('error') or '检测失败')})
            elif gpu_check.get('busy'):
                checks.append({'name': 'GPU 占用检测', 'ok': True, 'warn': True, 'detail': '检测到 GPU 计算进程（提交前需要确认）'})
                requires_ack = True
            else:
                checks.append({'name': 'GPU 占用检测', 'ok': True, 'detail': '未发现 GPU 计算进程（GPU 空闲）'})
        res = {'ok': True, 'mock': True, 'draftId': draft_id, 'package': name, 'node': node, 'need': need,
               'nodeOnline': True, 'free_cpu': round(free_cpu, 1), 'has_gpu': nd.get('has_gpu'),
               'gpu_name': nd.get('gpu_name') or '', 'checks': checks, 'can_submit': all(c['ok'] for c in checks),
               'gpu_check': gpu_check, 'requires_gpu_ack': requires_ack,
               'workspace': ({'uuid': ws.get('uuid'), 'identifier': ws.get('identifier'), 'nickname': ws.get('nickname'), 'remoteDir': ws.get('remoteDir')} if ws else None),
               'spec': spec, 'runCommand': spec.get('command'), 'template': spec.get('type'),
               'files': [f['path'] for f in st.get('files', [])], 'scriptExecution': 'none-before-confirm',
               'warning': '用户确认前不会执行上传包内任何脚本（包括预检查脚本）。'}
        if res['can_submit']:
            tok = 'mock-custom-' + draft_id[:8]
            self._tokens[('custom', draft_id, node)] = (tok, time.time() + 180)
            res['token'] = tok
        return res

    def submit_custom(self, draft_id, node, token, confirm, run_command, gpu_ack=False):
        if not confirm:
            return {'ok': False, 'error': '缺少用户确认标记'}
        ent = self._tokens.get(('custom', draft_id, node))
        if not ent or ent[0] != token:
            return {'ok': False, 'error': '确认令牌无效，请重新预检查'}
        chk = self.custom_precheck(draft_id, node)
        if not chk.get('ok') or not chk.get('can_submit'):
            return {'ok': False, 'error': '资源检查未通过，拒绝提交', 'checks': chk.get('checks')}
        spec = chk['spec']
        if str(run_command or '').strip() != str(spec.get('command') or '').strip():
            return {'ok': False, 'error': '确认的运行命令与 atomflow.json 不一致，请重新检查'}
        if chk.get('requires_gpu_ack') and not gpu_ack:
            return {'ok': False, 'code': -3, 'needs_gpu_ack': True, 'gpu_check': chk.get('gpu_check'),
                    'error': '检测到目标 GPU 正在被其他任务使用，需要确认后才能提交'}
        ws = self._ws()
        if not ws:
            return {'ok': False, 'error': '请先配置个人工作空间'}
        try:
            bundle = uploads.build_bundle(draft_id)
            st = uploads.state(draft_id)
            tu = _uuid.uuid4().hex
            tsx = time.strftime('%Y%m%d_%H%M%S')
            dn = workspace_fs.build_dirname(spec['name'], tsx, tu)
            prep = workspace_fs.prepare_submit(ws.get('remoteDir'), {
                'ownerUuid': ws.get('uuid'), 'identifier': ws.get('identifier'), 'nickname': ws.get('nickname'),
                'taskUuid': tu, 'dirName': dn, 'name': spec['name'], 'node': node,
                'cpuCores': chk['need']['cpu'], 'gpuIds': [0] if chk['need']['gpu'] else [],
                'program': spec.get('program') or '', 'startArg': '', 'spec': spec, 'command': spec['command'], 'taskSource': 'custom',
            })
            tdir = prep['taskDir']; td = __import__('pathlib').Path(tdir)
            # 复制上传文件到 mock 任务目录（不执行任何脚本）
            import shutil as _sh
            src_files = os.path.join(str(uploads._files_dir(draft_id)))
            for f in st.get('files', []):
                sp = os.path.join(src_files, *f['path'].split('/'))
                if os.path.isfile(sp):
                    dp = os.path.join(tdir, *f['path'].split('/'))
                    os.makedirs(os.path.dirname(dp), exist_ok=True)
                    if not os.path.exists(dp):
                        _sh.copy2(sp, dp)
            (td / 'atomflow.json').write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding='utf-8')
            # 生成模拟结果文件（仅 mock 演示/测试，不执行脚本）
            (td / 'OUTCAR').write_text('mock OUTCAR output\n', encoding='utf-8')
            (td / 'nested').mkdir(exist_ok=True)
            (td / 'nested' / 'summary.txt').write_text('mock summary\n', encoding='utf-8')
            import tarfile
            with tarfile.open(str(td / 'report.tar.gz'), 'w:gz') as tf:
                tf.add(str(td / 'OUTCAR'), arcname='OUTCAR')
                tf.add(str(td / 'nested' / 'summary.txt'), arcname='nested/summary.txt')
            pid = str(450000 + len(self._ws_meta(ws)))
            workspace_fs.finalize_submit(ws.get('remoteDir'), ws.get('uuid'), tdir, pid, 'mock-starttime-' + pid, tdir, 'running')
        except Exception as e:
            return {'ok': False, 'error': '模拟自定义任务提交失败：%s' % e}
        return {'ok': True, 'mock': True, 'code': 0, 'taskUuid': tu, 'taskDir': tdir, 'pid': pid,
                'runCommand': spec['command'], 'out': '[模拟模式] 已创建自定义任务目录与元数据并复制上传文件；未执行任何脚本。',
                'message': '自定义任务已提交（模拟，未执行脚本）'}

    def remote_list_files(self, name, task_uuid=None, rel_path='', rules=None):
        t = self._task_for_files(name, task_uuid)
        rel = '' if not rel_path else ts.safe_rel_path(rel_path)
        rules = [str(r)[:200] for r in (rules or [])][:30]
        spec = self._spec_for_task(t)
        exp = spec.get('expected_outputs') or []
        entries = [e for e in _local_list_entries(t['dir'], rel, exp, rules)
                   if not str(e.get('name', '')).startswith('.atomflow') and e.get('name') != 'atomflow.json']
        return {'ok': True, 'mock': True, 'task': name, 'taskUuid': t['taskUuid'], 'path': rel,
                'entries': entries, 'expected_outputs': exp, 'rules': rules,
                'entryCount': len(entries), 'totalSize': sum((e.get('size') or 0) for e in entries)}

    def _expand_remote_files(self, t, rels):
        spec = self._spec_for_task(t)
        exp = spec.get('expected_outputs') or []
        out = []; seen = set()
        for r0 in rels:
            r = ts.safe_rel_path(r0)
            entries = _local_list_entries(t['dir'], r, exp, [])
            if len(entries) == 1 and entries[0].get('type') == 'file' and entries[0].get('path') == r:
                if r not in seen:
                    seen.add(r); out.append({'path': r, 'size': entries[0].get('size') or 0})
                continue
            for e in entries:
                if e.get('type') == 'dir':
                    for sub in self._expand_remote_files(t, [e['path']]):
                        if sub['path'] not in seen:
                            seen.add(sub['path']); out.append(sub)
                else:
                    if e['path'] not in seen:
                        seen.add(e['path']); out.append({'path': e['path'], 'size': e.get('size') or 0})
        return out

    def _copy_files_to(self, t, files, dest):
        root = os.path.realpath(t['dir'])
        copied = []; total = 0
        for rel in files:
            r = ts.safe_rel_path(rel)
            src = ts.safe_join(root, r)
            if os.path.islink(src) and not os.path.realpath(src).startswith(root + os.sep):
                raise ValueError('符号链接越界')
            if not os.path.isfile(src):
                continue
            dp = os.path.join(str(dest), *r.split('/'))
            os.makedirs(os.path.dirname(dp), exist_ok=True)
            import shutil as _sh
            _sh.copy2(src, dp)
            sz = os.path.getsize(dp)
            copied.append({'path': r, 'size': sz}); total += sz
        return {'files': copied, 'totalSize': total, 'destDir': str(dest)}

    def download_task_files(self, name, task_uuid=None, paths=None, rules=None):
        t = self._task_for_files(name, task_uuid)
        rels = [ts.safe_rel_path(x) for x in (paths or [])][:200]
        if not rels:
            raise ValueError('请选择要下载的文件或目录')
        flat = self._expand_remote_files(t, rels)
        root = self._local_result_root()
        dest = _stamp_dir(root, name)
        d = self._copy_files_to(t, [f['path'] for f in flat], dest)
        return {'ok': True, 'mock': True, 'task': name, 'taskUuid': t['taskUuid'], 'paths': rels,
                'destDir': d['destDir'], 'files': d['files'], 'fileCount': len(d['files']),
                'totalSize': d['totalSize'], 'mode': 'local'}

    def github_preview(self, name, task_uuid=None, paths=None, rules=None):
        t = self._task_for_files(name, task_uuid)
        rels = [ts.safe_rel_path(x) for x in (paths or [])][:200]
        if not rels:
            raise ValueError('请选择要发布的文件或目录')
        spec = self._spec_for_task(t)
        extra = (spec.get('files') or {}).get('restricted') or []
        flat = self._expand_remote_files(t, rels)
        size_map = {f['path']: f.get('size') or 0 for f in flat}
        flt = ts.sync_filter([f['path'] for f in flat], extra)
        inc = [{'path': p, 'size': size_map.get(p, 0)} for p in flt['included']]
        exc = [{'path': e['path'], 'size': size_map.get(e['path'], 0), 'reason': e['reason']} for e in flt['excluded']]
        tok = 'mock-gh-' + t['taskUuid'][:8]
        self._tokens[('ghpub', t['taskUuid'])] = (tok, time.time() + 300)
        return {'ok': True, 'mock': True, 'task': name, 'taskUuid': t['taskUuid'], 'paths': rels,
                'included': inc, 'excluded': exc, 'includedCount': len(inc), 'excludedCount': len(exc),
                'includedSize': sum(x['size'] for x in inc), 'excludedSize': sum(x['size'] for x in exc),
                'gitAvailable': True, 'target': 'mock-org/demo-project @ main · 仓库目录 /计算结果/<任务名>/<时间>/report.tar.gz', 'token': tok,
                'note': '本地下载与 GitHub 上传完全分离；POTCAR、凭据、密钥等受限制文件已自动排除，不会同步至 GitHub。'}

    def github_publish(self, name, task_uuid, paths, rules, token=None, confirm=False):
        if not confirm:
            return {'ok': False, 'error': '需要显式确认后才能上传 GitHub'}
        ent = self._tokens.get(('ghpub', task_uuid))
        if not ent or ent[0] != token:
            return {'ok': False, 'error': '发布确认令牌无效，请重新预览'}
        t = self._task_for_files(name, task_uuid)
        prev = self.github_preview(name, task_uuid, paths, rules)
        if not prev['included']:
            return {'ok': False, 'error': '所选文件中没有可上传的允许文件（受限制文件已全部排除）', 'excluded': prev['excluded']}
        spec = self._spec_for_task(t)
        extra = (spec.get('files') or {}).get('restricted') or []
        stage = workspace._root() / 'sync_staging' / t['taskUuid'] / time.strftime('%Y%m%d_%H%M%S')
        stage.mkdir(parents=True, exist_ok=True)
        flat = [x['path'] for x in prev['included']]
        self._copy_files_to(t, flat, stage)
        tar_path = str(stage / 'report.tar.gz')
        flt = ts.make_sanitized_report_tar(str(stage), tar_path, flat, extra)
        dest = _stamp_dir(self._local_result_root(), name)
        import shutil as _sh, hashlib
        _sh.copy2(tar_path, str(dest / 'report.tar.gz'))
        h = hashlib.sha256(open(tar_path, 'rb').read()).hexdigest()
        meta = {'task_name': name, 'task_uuid': t['taskUuid'], 'node': t.get('node'),
                'download_time': time.strftime('%Y-%m-%d %H:%M:%S'), 'report_sha256': h,
                'report_size': os.path.getsize(tar_path), 'source': 'sftp-results-browser-mock',
                'included_files': flt['included'], 'excluded_files': [e['path'] for e in prev['excluded']]}
        (dest / 'metadata.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        return {'ok': True, 'mock': True, 'resultDir': str(dest), 'included': flt['included'],
                'excluded': [e['path'] for e in prev['excluded']], 'reportSize': os.path.getsize(tar_path),
                'task': name, 'taskUuid': t['taskUuid'],
                'out': '[模拟模式] 已生成过滤后的 report.tar.gz 并写入本地结果目录（未执行 git push）；GitHub 为可选项。',
                'note': '已排除受限制文件；本地结果已保留'}

    def packages(self, force=False):
        pkgs = [
            ('task_gpu_a', 'scripts/task_gpu_a.zip', 2312920), ('task_gpu_b', 'scripts/task_gpu_b.zip', 2280112),
            ('task_vasp_b', 'scripts/task_vasp_b.zip', 2412000), ('task_gpu_c', 'scripts/task_gpu_c.zip', 2305000),
            ('task_vasp_a', 'scripts/task_vasp_a.zip', 2268000), ('task_cpu_b', 'scripts/task_cpu_b.zip', 2100000),
            ('task_gpu_d', 'scripts/task_gpu_d.zip', 2090000), ('task_cpu_a', 'scripts/task_cpu_a.zip', 2450000),
        ]
        return {'fetchOk': True, 'fetchMsg': '（模拟）git fetch 成功', 'branch': 'main',
                'commit': '90d5b8e7a1c2d3e4f5061728394a5b6c7d8e9f00',
                'date': '2026-12-24 09:30:00 +0800',
                'pkgs': [{'name': n, 'path': p, 'size': s, 'need': NEED.get(n, DEFAULT_NEED)} for n, p, s in pkgs],
                'localPkgs': [{'name': 'task_gpu_a', 'file': 'task_gpu_a.zip', 'size': 2312920, 'mtime': '2026-12-24 10:52:00'}],
                'remoteRaw': "[runs]\ntask_gpu_a\ntask_gpu_b\ntask_vasp_a\ntask_vasp_b\ntask_gpu_c\n[incoming]\ntask_gpu_a\ntask_gpu_b\n"}

    def results(self, force=False):
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        items = [
            {'package': 'task_vasp_a', 'stamp': '2026-12-23_195415',
             'path': 'results/task_vasp_a/2026-12-23_195415',
             'tars': [{'name': 'task_vasp_a_report.tar.gz', 'size': 1843200, 'mtime': '2026-12-23 23:10:02'}],
             'metadata': {'task_name': 'task_vasp_a', 'node': 'node11', 'report_sha256': 'ab12…f0',
                          'report_size': 1843200, 'report_archived': True, 'download_time': now}},
            {'package': 'task_vasp_c', 'stamp': '2026-12-22_091500',
             'path': 'results/task_vasp_c/2026-12-22_091500',
             'tars': [{'name': 'task_vasp_c_report.tar.gz', 'size': 4128000, 'mtime': '2026-12-22 23:50:00'}],
             'metadata': {'task_name': 'task_vasp_c', 'node': 'node04', 'report_sha256': 'cd34…a1',
                          'report_size': 4128000, 'report_archived': True, 'download_time': now}},
        ]
        return {'rootName': '计算结果', 'items': items, 'count': len(items)}

    def history(self, force=False):
        tasks = [{'name': t['name'], 'node': t['node'], 'dir': t['dir'], 'time': t['startTime'], 'pid': str(100000 + i)}
                 for i, t in enumerate(self._tasks)]
        res = {}
        for it in self.results()['items']:
            res[it['package']] = {'latest': it['stamp'], 'count': 1}
        return {'tasks': tasks, 'results': res,
                'logTail': '[10:53:37] 任务已记录: task_gpu_a @ node05 PID=148063\n[10:54:14] 任务已记录: task_gpu_b @ node08 PID=114944\n（模拟日志）'}

    # ---------- GPU 检测 / submit ----------
    def _gpu_check(self, node):
        nd = None
        for n in self._nodes:
            if n['node'] == node:
                nd = n
        now = time.time()
        base = {'ok': False, 'error': '', 'node': node, 'host': node, 'gpus': [], 'processes': [],
                'ignored': [], 'busy': False, 'checkedAt': now}
        if not nd:
            base['error'] = '节点不存在'
            return base
        if not nd.get('online'):
            base['error'] = 'SSH 连接失败：节点 %s 离线/无响应' % node
            return base
        gpus = [dict(g) for g in (nd.get('gpus') or [])]
        base['ok'] = True
        base['gpus'] = gpus
        procs = []
        if node == 'node05':
            procs = [
                {'user': 'otheruser', 'pid': 147035, 'program': 'lmp_otherapp', 'mem_mib': 1496,
                 'path': '/opt/other/bin/lmp_otherapp', 'comm': 'ld-linux-x86-64'},
                {'user': 'mockuser', 'pid': 148106, 'program': 'gpumd', 'mem_mib': 1364,
                 'path': '/opt/gpumd/bin/gpumd', 'comm': 'gpumd'},
            ]
        elif node == 'node08':
            procs = [
                {'user': 'otheruser', 'pid': 113797, 'program': 'lmp_otherapp', 'mem_mib': 1496,
                 'path': '/opt/other/bin/lmp_otherapp', 'comm': 'ld-linux-x86-64'},
                {'user': 'mockuser', 'pid': 114990, 'program': 'gpumd', 'mem_mib': 1364,
                 'path': '/opt/gpumd/bin/gpumd', 'comm': 'gpumd'},
            ]
        base['processes'] = procs
        base['ignored'] = [{'pid': 3045, 'program': 'X', 'mem_mib': 9}, {'pid': 3104, 'program': 'gnome-shell', 'mem_mib': 12}] if gpus else []
        base['busy'] = len(procs) > 0
        return base

    def submit_precheck(self, package, node):
        nd = None
        for n in self._nodes:
            if n['node'] == node:
                nd = n
        if not nd:
            return {'ok': False, 'error': '节点不存在'}
        need = NEED.get(package, {'cpu': 20, 'gpu': 0})
        free_cpu = max(0, nd['phys'] - nd['cores_busy']) if nd['online'] else 0
        running = any(t['name'] == package and t['status'] == 'running' and t.get('workspace') for t in self.tasks())
        ws = self._ws()
        checks = [
            {'name': '节点在线', 'ok': nd['online'], 'detail': '在线' if nd['online'] else '连接失败/无响应'},
            {'name': 'CPU 资源', 'ok': free_cpu >= need['cpu'], 'detail': '需 %d 核 / 估算空闲 %.1f 核' % (need['cpu'], free_cpu)},
            {'name': 'GPU 资源', 'ok': (not need['gpu']) or nd['has_gpu'],
             'detail': '需 %d 块 / %s' % (need['gpu'], nd['gpu_name'] or '无 GPU')},
            {'name': '重复提交检查', 'ok': not running, 'detail': '该包已在运行' if running else '未发现同名任务在运行'},
            {'name': '个人工作空间', 'ok': bool(ws),
             'detail': ('个人标识 %s · UUID %s… · %s' % (ws.get('identifier'), str(ws.get('uuid'))[:8], ws.get('remoteDir'))) if ws else '尚未配置个人工作空间，请先完成配置向导'},
        ]
        gpu_check = None
        requires_ack = False
        if need.get('gpu', 0) > 0:
            gpu_check = self._gpu_check(node)
            if not gpu_check.get('ok'):
                checks.append({'name': 'GPU 占用检测', 'ok': False,
                               'detail': '无法确认 GPU 是否空闲：' + (gpu_check.get('error') or '检测失败')})
            elif gpu_check.get('busy'):
                procs = gpu_check.get('processes') or []
                checks.append({'name': 'GPU 占用检测', 'ok': True, 'warn': True,
                               'detail': '检测到 GPU 计算进程（提交前会要求确认）：' + '、'.join(
                                   '%s/%s(%s, %s MiB)' % (p['user'], p['program'], p['pid'], p['mem_mib']) for p in procs[:4])})
                requires_ack = True
            else:
                checks.append({'name': 'GPU 占用检测', 'ok': True, 'detail': '未发现 GPU 计算进程（GPU 空闲）'})
        ws_pub = ({'uuid': ws.get('uuid'), 'identifier': ws.get('identifier'), 'nickname': ws.get('nickname'),
                   'remoteDir': ws.get('remoteDir')} if ws else None)
        return {'ok': True, 'mock': True, 'package': package, 'node': node, 'need': need,
                'free_cpu': round(free_cpu, 1), 'has_gpu': nd['has_gpu'], 'gpu_name': nd['gpu_name'],
                'nodeOnline': nd['online'], 'checks': checks,
                'can_submit': all(c['ok'] for c in checks),
                'gpu_check': gpu_check, 'requires_gpu_ack': requires_ack,
                'workspace': ws_pub, 'token': 'mock-token'}

    def submit(self, package, node, token, confirm, gpu_ack=False):
        if not confirm:
            return {'ok': False, 'error': '缺少确认标记'}
        if not token or token != 'mock-token':
            return {'ok': False, 'error': '确认令牌无效，请重新执行资源检查'}
        pre = self.submit_precheck(package, node)
        if not pre.get('ok'):
            return {'ok': False, 'error': pre.get('error') or '资源检查失败'}
        if not pre.get('can_submit'):
            return {'ok': False, 'error': '资源检查未通过，拒绝提交', 'checks': pre.get('checks')}
        need = pre.get('need') or {}
        if need.get('gpu', 0) > 0:
            gc = self._gpu_check(node)
            if not gc.get('ok'):
                return {'ok': False, 'code': -2, 'needs_gpu_ack': False, 'gpu_check': gc,
                        'error': '无法确认目标 GPU 是否空闲，已取消提交：' + (gc.get('error') or '检测失败')}
            if gc.get('busy') and not gpu_ack:
                return {'ok': False, 'code': -3, 'needs_gpu_ack': True, 'gpu_check': gc,
                        'error': '检测到目标 GPU 正在被其他任务使用，需要确认后才能提交'}
        ws = self._ws()
        if not ws:
            return {'ok': False, 'error': '请先完成个人工作空间配置，再提交任务'}
        try:
            tu = _uuid.uuid4().hex
            ts = time.strftime('%Y%m%d_%H%M%S')
            dn = workspace_fs.build_dirname(package, ts, tu)
            prep = workspace_fs.prepare_submit(ws.get('remoteDir'), {
                'ownerUuid': ws.get('uuid'), 'identifier': ws.get('identifier'), 'nickname': ws.get('nickname'),
                'taskUuid': tu, 'dirName': dn, 'name': package, 'node': node,
                'cpuCores': need.get('cpu') or 0, 'gpuIds': [0] if need.get('gpu') else [],
                'program': package, 'startArg': 'full',
            })
            pid = str(400000 + len(self._ws_meta(ws)))
            workspace_fs.finalize_submit(ws.get('remoteDir'), ws.get('uuid'), prep.get('taskDir'),
                                         pid, 'mock-starttime-' + pid, prep.get('taskDir'), 'running')
        except Exception as e:
            return {'ok': False, 'error': '模拟提交失败：%s' % e}
        return {'ok': True, 'mock': True, 'code': 0, 'taskUuid': tu, 'taskDir': prep.get('taskDir'),
                'pid': pid, 'out': '模拟模式：已在个人工作空间创建任务目录与 .atomflow-task.json（未启动真实计算）。%s' % (
                    '（已确认共享 GPU）' if need.get('gpu') else '')}

    def fetch_result(self, package, offline=False):
        return {'code': 0, 'out': '（模拟）已拉取 %s 最新报告并归档：无错误（未访问超算 / GitHub）' % package}

    def sync(self):
        root = self._local_result_root()
        bad = ts.scan_results_restricted(root)
        if bad:
            msg = ('已阻止 GitHub 同步：本地结果归档中发现受限制文件（POTCAR/凭据/密钥等），不得自动同步至 GitHub。' + chr(10)
                   + chr(10).join(' - %s :: %s' % (b['file'], b['restricted']) for b in bad[:10]))
            return {'ok': False, 'code': -1, 'out': msg, 'restricted': bad}
        return {'ok': True, 'code': 0, 'out': '（模拟）hf.ps1 sync：计算结果已是最新，nothing to commit（未访问 GitHub）'}


NEED = {
    'task_cpu_a': {'cpu': 20, 'gpu': 0}, 'task_cpu_b': {'cpu': 20, 'gpu': 0}, 'task_vasp_c': {'cpu': 20, 'gpu': 0},
    'task_vasp_a': {'cpu': 20, 'gpu': 0}, 'task_gpu_d': {'cpu': 1, 'gpu': 1}, 'task_check': {'cpu': 1, 'gpu': 1},
    'task_gpu_e': {'cpu': 1, 'gpu': 1}, 'task_gpu_f': {'cpu': 1, 'gpu': 1},
    'task_gpu_a': {'cpu': 1, 'gpu': 1}, 'task_gpu_b': {'cpu': 1, 'gpu': 1}, 'task_vasp_b': {'cpu': 1, 'gpu': 1},
    'task_gpu_c': {'cpu': 1, 'gpu': 1},
}
DEFAULT_NEED = {'cpu': 20, 'gpu': 0}
