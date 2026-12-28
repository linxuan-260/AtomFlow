# -*- coding: utf-8 -*-
"""业务服务层：live（PS 桥 + 只读 SSH 探测）与 mock 两套实现，统一 schema。"""
import hashlib
import json
import os
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import parsers
import ps_bridge
import workspace
import workspace_fs
import uploads
import task_spec as ts
import profiles
from mock import MockService
from package_plan import plan
import shutil
import tempfile
import archive_git
import fnmatch
import re
import posixpath

def _webui_dir():
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


BACKEND = Path(__file__).resolve().parent
WEBUI = _webui_dir()
DATA_DIR = Path(os.environ.get('HF_WEB_DATA') or str(WEBUI / 'data'))
SETTINGS_FILE = DATA_DIR / 'settings.json'
ANOMALY_FILE = DATA_DIR / 'anomalies.json'

DEFAULT_SETTINGS = {
    'refresh_seconds': 10,
    'default_dark': True,
    'mock': False,
    'allow_submit': True,
    'stall_gpumd_seconds': 300,
    'stall_vasp_seconds': 1800,
}

_LOCK = threading.Lock()


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        if SETTINGS_FILE.exists():
            j = json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
            if isinstance(j, dict):
                for k in DEFAULT_SETTINGS:
                    if k in j:
                        s[k] = j[k]
    except Exception:
        pass
    if os.environ.get('HF_WEB_MOCK', '') in ('1', 'true', 'True'):
        s['mock'] = True
    return s


def save_settings(patch):
    s = load_settings()
    for k in ('refresh_seconds', 'default_dark', 'mock', 'allow_submit',
              'stall_gpumd_seconds', 'stall_vasp_seconds'):
        if k in patch:
            s[k] = patch[k]
    try:
        s['refresh_seconds'] = int(min(120, max(3, int(s['refresh_seconds']))))
    except Exception:
        s['refresh_seconds'] = 10
    try:
        s['stall_gpumd_seconds'] = int(min(86400, max(30, int(s['stall_gpumd_seconds']))))
    except Exception:
        s['stall_gpumd_seconds'] = 300
    try:
        s['stall_vasp_seconds'] = int(min(86400, max(60, int(s['stall_vasp_seconds']))))
    except Exception:
        s['stall_vasp_seconds'] = 1800
    s['default_dark'] = bool(s['default_dark'])
    s['mock'] = bool(s['mock'])
    s['allow_submit'] = bool(s['allow_submit'])
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception:
        pass
    return s


def fmt_hms(sec):
    return parsers.fmt_hms(sec)


def _parse_local_time(s):
    """tasks.json 的 time 字段（本机时间 'YYYY-MM-DD HH:MM:SS'）→ epoch."""
    if not s:
        return None
    try:
        return time.mktime(time.strptime(s.strip()[:19], '%Y-%m-%d %H:%M:%S'))
    except Exception:
        return None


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


class LiveService:
    mock = False

    def __init__(self):
        self._info = (0.0, None)
        self._nodes = (0.0, None)
        self._probe_cache = {}
        self._finished = {}
        self._tasks = (0.0, None)
        self._pkgs = (0.0, None)
        self._results = (0.0, None)
        self._history = (0.0, None)
        self._rates = {}
        self._tokens = {}
        self._lock = threading.Lock()
        self._anomalies = self._load_anomalies()
        self._ws_cache = (0.0, '', [])
        self._ws_error = ''

    # ---------------- 个人工作空间 ----------------
    def _workspace(self):
        try:
            return workspace.active_for_profile()
        except Exception:
            return None

    def _ws_tasks(self, ws, force=False):
        now = time.time()
        key = str(ws.get('uuid') or '')
        if not force and self._ws_cache[1] == key and now - self._ws_cache[0] < 8:
            return self._ws_cache[2]
        try:
            d = workspace._remote_ws({'mode': 'list_tasks', 'wsRoot': ws.get('remoteDir'),
                                      'ownerUuid': key}, timeout=60)
            tasks = d.get('tasks') or []
            self._ws_error = ''
        except Exception as e:
            tasks = []
            self._ws_error = str(e)
            raise
        finally:
            self._ws_cache = (now, key, tasks)
        return tasks

    def _annotate_node_ownership(self, parsed, quick=False):
        """全局资源视图：仅按进程 cwd 路径前缀与当前工作空间任务目录匹配判定归属；
        不读取其他成员的文件/日志。无法确认归属的统一标记为未识别任务。"""
        ws = self._workspace()
        wstasks = []
        if ws:
            try:
                if quick:
                    if self._ws_cache[1] == str(ws.get('uuid') or ''):
                        wstasks = self._ws_cache[2]
                else:
                    wstasks = self._ws_tasks(ws)
            except Exception:
                wstasks = []
        def pnorm(p):
            p = str(p or '')
            if not p:
                return ''
            return posixpath.normpath(p) if p.startswith('/') else os.path.normpath(p)
        mine_dirs = {}
        for m in wstasks:
            td = pnorm(m.get('taskDir'))
            if td:
                mine_dirs[td] = m
        for n in parsed.get('nodes', []):
            cwdmap = n.get('cwd') or {}
            stmap = n.get('starttime') or {}
            for pr in n.get('procs') or []:
                pid = str(pr.get('pid'))
                c = pnorm(cwdmap.get(pid, ''))
                owner = {'ownerType': 'unknown', 'ownerLabel': '未识别任务', 'ownerTask': '', 'ownerUuid': ''}
                if ws and c:
                    matched = None
                    for td, m in mine_dirs.items():
                        if c == td or c.startswith(td + '/'):
                            matched = m
                            break
                    if matched:
                        owner = {'ownerType': 'mine', 'ownerLabel': '我的任务',
                                 'ownerTask': matched.get('taskName') or matched.get('name') or '',
                                 'ownerUuid': ws.get('uuid') or ''}
                    elif '/AtomFlow/runs/' in c:
                        owner = {'ownerType': 'other', 'ownerLabel': '其他任务', 'ownerTask': '', 'ownerUuid': ''}
                pr.update(owner)
                pr['starttime'] = stmap.get(pid, '')

    # ---------------- 异常记录持久化 ----------------
    def _load_anomalies(self):
        try:
            if ANOMALY_FILE.exists():
                j = json.loads(ANOMALY_FILE.read_text(encoding='utf-8'))
                if isinstance(j, dict):
                    return j
        except Exception:
            pass
        return {}

    def _save_anomalies(self):
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            ANOMALY_FILE.write_text(json.dumps(self._anomalies, ensure_ascii=False, indent=2), encoding='utf-8')
        except Exception:
            pass

    def anomalies(self):
        with self._lock:
            items = list(self._anomalies.values())
        items.sort(key=lambda r: -(r.get('detectedAt') or 0))
        return items

    def _finalize_anomaly(self, t, now, snapshot=None):
        """异常（failed/stalled）时保存最后 100 行日志与异常记录（同一异常复用同一 id）；
        工作空间任务按 taskUuid 区分同名任务；连接失败（unreachable）不清除已有异常；恢复/完成则解除 active。"""
        name = t.get('name') or ''
        akey = str(t.get('taskUuid') or name)
        status = t.get('status')
        if status in ('unreachable', 'unknown'):
            with self._lock:
                rec = self._anomalies.get(akey)
                t['anomaly'] = dict(rec) if (rec and rec.get('active')) else None
            return
        if status in ('failed', 'stalled'):
            reason = t.get('reason') or ''
            sig = status + '|' + reason
            with self._lock:
                rec = self._anomalies.get(akey)
                if rec and rec.get('active') and (rec.get('sig') == sig or
                        (status == 'stalled' and rec.get('status') == 'stalled' and
                         rec.get('category') == t.get('reasonCategory') == 'stalled')):
                    if status == 'stalled':
                        rec.update(reason=reason, sig=sig)
                    if t.get('exitCode') is not None:
                        rec.update(elapsedSec=t['elapsedSec'], elapsedText=t['elapsedText'])
                    t['anomaly'] = dict(rec)
                    return
            # Never re-enter tasks() while building its snapshot.
            pb = snapshot or {}
            log_lines, log_path = [], ''
            for key, path in [('log_tail', 'log_path'), ('vasp_log_tail', 'vasp_log_path'),
                              ('status_log', 'status_path')]:
                if pb.get(key):
                    log_lines = pb[key].splitlines()[-100:]
                    log_path = pb.get(path) or ''
                    if t.get('fatalLine') in log_lines or not t.get('fatalLine'):
                        break
            rec = {
                'id': '%s-%d-%s' % (akey, int(now), secrets.token_hex(2)),
                'name': name, 'taskUuid': t.get('taskUuid') or '', 'status': status, 'sig': sig, 'reason': reason,
                'category': t.get('reasonCategory') or '', 'node': t.get('node') or '',
                'elapsedSec': t.get('elapsedSec'), 'elapsedText': t.get('elapsedText') or '未知',
                'detectedAt': now, 'detectedText': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now)),
                'logPath': log_path, 'logTail': log_lines, 'lineCount': len(log_lines), 'active': True,
            }
            with self._lock:
                self._anomalies[akey] = rec
                self._save_anomalies()
            t['anomaly'] = dict(rec)
        else:
            with self._lock:
                rec = self._anomalies.get(akey)
                if rec and rec.get('active'):
                    rec['active'] = False
                    rec['resolvedAt'] = now
                    rec['resolvedText'] = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))
                    self._save_anomalies()
            t['anomaly'] = None

    # ---------------- info / nodes ----------------
    def info(self, force=False):
        now = time.time()
        if not force and self._info[1] is not None and now - self._info[0] < 30:
            return self._info[1]
        d = ps_bridge.get_info()
        d['mock'] = False
        self._info = (now, d)
        return d

    def _allowed(self):
        return list(self.info().get('config', {}).get('allowedNodes') or [])

    def nodes(self, force=False, quick=False):
        now = time.time()
        if not force and self._nodes[1] is not None and now - self._nodes[0] < 10:
            return self._nodes[1]
        data = ps_bridge.run_ps('nodes', timeout=90)
        parsed = parsers.parse_nodes_raw(data.get('raw') or '', now)
        try:
            self._annotate_node_ownership(parsed, quick)
        except Exception:
            pass
        self._nodes = (time.time(), parsed)
        return parsed

    def node_top(self, node):
        if node not in self._allowed():
            raise ps_bridge.PsError('节点不在 allowedNodes')
        data = ps_bridge.run_ps('node_top', node=node, timeout=60)
        return data.get('out') or ''

    # ---------------- task probe ----------------
    def _probe(self, name, force=False, task_dir=None):
        now = time.time()
        key = task_dir or ('legacy:' + name)
        with self._lock:
            c = self._probe_cache.get(key)
        if not force and c and now - c[0] < 8:
            return c[1]
        extra = {'HF_TASK_DIR': task_dir} if task_dir else None
        data = ps_bridge.run_ps('task_probe', name=name, timeout=90, extra_env=extra)
        pb = parsers.extract_pblock(data.get('raw') or '') or {'ok': False, 'error': 'probe 无输出'}
        with self._lock:
            self._probe_cache[key] = (now, pb)
        return pb

    def _safe_probe(self, name, task_dir=None, force=False):
        try:
            return self._probe(name, force=force, task_dir=task_dir)
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def tasks(self, force=False):
        now = time.time()
        if not force and self._tasks[1] is not None and now - self._tasks[0] < 10:
            return self._tasks[1]
        try:
            info = self.info(force=True)
        except Exception as e:
            cached = self._tasks[1]
            if cached:
                out = []
                for t in cached:
                    c = dict(t)
                    c['status'] = 'unreachable'
                    c['reason'] = '无法连接超算管理节点（SSH/校园网异常）：%s' % str(e)[:160]
                    c['note'] = 'SSH 连接失败，无法确认任务状态（不判定为任务失败）'
                    c['anomaly'] = None
                    out.append(c)
                return out
            raise
        recs = info.get('tasks') or []
        ws = self._workspace()
        ws_meta = []
        if ws:
            try:
                ws_meta = self._ws_tasks(ws, force=force)
            except Exception:
                ws_meta = []
        by = {}
        for r in recs:
            if r.get('name'):
                by[r['name']] = r
        try:
            nd = self.nodes()
            if ws_meta:
                self._annotate_node_ownership(nd, quick=True)
            nmap = {n['node']: n for n in nd.get('nodes', [])}
        except Exception:
            nmap = {}
        probes = {}
        finished = {}
        signatures = {}
        jobs = []
        for nm in by.keys():
            jobs.append(('legacy:' + nm, nm, None))
        for m in ws_meta:
            tu = str(m.get('taskUuid') or '')
            nm = str(m.get('taskName') or m.get('name') or '')
            if tu and nm and ps_bridge.valid_name(nm):
                td = str(m.get('taskDir') or m.get('dir') or '')
                node = nmap.get(m.get('node')) or {}
                if td and node.get('online') and m.get('exitCode') is not None:
                    sig = (ws.get('uuid'), tu, td, m.get('exitCode'), m.get('exitTs'))
                    signatures[tu] = sig
                    cached = self._finished.get(sig)
                    if cached and not force and now - cached[0] < 300 and not any(
                            c == td or c.startswith(td.rstrip('/') + '/') for c in (node.get('cwd') or {}).values() if c):
                        finished[sig] = cached
                        probes['ws:' + tu] = cached[1]
                        continue
                jobs.append(('ws:' + tu, nm, td))
        if jobs:
            with ThreadPoolExecutor(max_workers=min(6, len(jobs))) as ex:
                futs = {ex.submit(self._safe_probe, nm, td, force): key for key, nm, td in jobs}
                for f in as_completed(futs):
                    probes[futs[f]] = f.result()
        out = []
        # ---- 旧版 tasks.json 记录：只读展示，通过已有工作目录与新工作空间关联 ----
        for nm, rec in by.items():
            try:
                t = self._build_task(rec, probes.get('legacy:' + nm), nmap.get(rec.get('node')), now)
                assoc = workspace.legacy_association(rec.get('dir'), ws)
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
            except Exception as e:
                out.append({'name': nm, 'node': rec.get('node', ''), 'dir': rec.get('dir', ''),
                            'startTime': rec.get('time', ''), 'status': 'unreachable', 'kind': None,
                            'progress': None, 'progressKnown': False, 'stageText': '未知',
                            'elapsedText': '未知', 'etaText': '未知', 'reason': '探测异常: %s' % e,
                            'reasonCategory': 'probe_error', 'anomaly': None, 'note': '探测异常: %s' % e,
                            'legacy': True, 'isLegacy': True, 'workspace': False, 'taskUuid': '',
                            'ownerType': 'legacy_unknown', 'ownerLabel': '未识别任务（旧记录只读）',
                            'readOnly': True, 'canLog': False, 'canCurves': False, 'canDownload': False,
                            'deleteEnabled': False, 'terminateEnabled': False})
        # ---- 当前个人工作空间任务（仅归属本工作空间 UUID 的任务） ----
        for m in ws_meta:
            tu = str(m.get('taskUuid') or '')
            nm = str(m.get('taskName') or m.get('name') or '')
            tdir = str(m.get('taskDir') or m.get('dir') or '')
            if not tu or not nm:
                continue
            rec = {'name': nm, 'node': m.get('node') or '', 'dir': tdir,
                   'time': m.get('submitTime') or '', 'submitTs': m.get('submitTs'),
                   'pid': m.get('pid') or '', 'taskUuid': tu,
                   'processStartTime': m.get('processStartTime') or '',
                   'exitCode': m.get('exitCode'), 'exitTs': m.get('exitTs'), 'metaStatus': m.get('status') or '',
                   'spec': m.get('spec'), 'command': m.get('command') or ''}
            try:
                node = nmap.get(rec['node'])
                t = self._build_task(rec, probes.get('ws:' + tu), node, now, is_workspace=True)
                sig = signatures.get(tu)
                if sig and t['status'] in ('completed', 'failed'):
                    finished.setdefault(sig, (now, probes['ws:' + tu]))
                t.update({
                    'taskUuid': tu, 'ownerUuid': ws.get('uuid'), 'ownerIdentifier': ws.get('identifier'),
                    'ownerNickname': ws.get('nickname'), 'ownerType': 'mine', 'ownerLabel': '我的任务',
                    'legacy': False, 'isLegacy': False, 'readOnly': False, 'workspace': True,
                    'canLog': True, 'canCurves': True, 'canDownload': bool(t.get('report')),
                    'deleteEnabled': False, 'terminateEnabled': False,
                    'exitCode': m.get('exitCode'), 'processStartTime': m.get('processStartTime') or '',
                    'pid': m.get('pid') or '', 'submitTime': m.get('submitTime') or '',
                    'ownerIdentifierLabel': m.get('ownerIdentifier') or ws.get('identifier'),
                    'cpuCores': m.get('cpuCores'), 'gpuIds': m.get('gpuIds') or [],
                    'spec': m.get('spec'), 'command': m.get('command') or ((m.get('spec') or {}).get('command') if isinstance(m.get('spec'), dict) else ''),
                    'template': (m.get('spec') or {}).get('type') if isinstance(m.get('spec'), dict) else (m.get('template') or ''),
                    'program': m.get('program') or '', 'taskSource': m.get('taskSource') or ('workspace' if not m.get('spec') else 'custom'),
                })
                out.append(t)
            except Exception as e:
                out.append({'name': nm, 'node': rec['node'], 'dir': tdir, 'taskUuid': tu,
                            'startTime': rec['time'], 'status': 'unreachable', 'kind': None,
                            'progress': None, 'progressKnown': False, 'stageText': '未知',
                            'elapsedText': '未知', 'etaText': '未知', 'reason': '探测异常: %s' % e,
                            'reasonCategory': 'probe_error', 'anomaly': None, 'note': '探测异常: %s' % e,
                            'legacy': False, 'isLegacy': False, 'workspace': True, 'readOnly': False,
                            'ownerType': 'mine', 'ownerLabel': '我的任务', 'ownerUuid': ws.get('uuid'),
                            'ownerIdentifier': ws.get('identifier'), 'ownerNickname': ws.get('nickname'),
                            'canLog': False, 'canCurves': False, 'canDownload': False,
                            'deleteEnabled': False, 'terminateEnabled': False})
        prio = {'running': 0, 'failed': 1, 'stalled': 2, 'unreachable': 3}
        out.sort(key=lambda x: (prio.get(x.get('status'), 4), -(x.get('startTs') or 0)))
        self._finished = finished
        self._tasks = (time.time(), out)
        return out

    def _build_task(self, rec, pb, node, now, is_workspace=False):
        name = rec.get('name', '')
        node_name = rec.get('node', '')
        tdir = rec.get('dir', '')
        start_ts = _parse_local_time(rec.get('time'))
        if rec.get('submitTs'):
            try:
                start_ts = float(rec.get('submitTs'))
            except Exception:
                start_ts = None
        t = {
            'name': name, 'node': node_name, 'dir': tdir, 'startTime': rec.get('time', ''),
            'startTs': start_ts, 'pid': rec.get('pid', ''),
            'taskUuid': rec.get('taskUuid') or '',
            'processStartTime': rec.get('processStartTime') or '',
            'exitCode': rec.get('exitCode'),
            'nodeOnline': bool(node and node.get('online')),
            'gpu': (node.get('gpu_name') if node and node.get('has_gpu') else ''),
            'kind': None, 'status': 'unreachable', 'progress': None, 'progressKnown': False,
            'stageText': '未知', 'stageName': '', 'stageIndex': None, 'stageCount': None,
            'stageProgress': None, 'done': None, 'total': None,
            'elapsedSec': None, 'etaSec': None, 'elapsedText': '未知', 'etaText': '未知',
            'updatedAt': None, 'report': False, 'files': [], 'note': '',
            'reason': '', 'reasonCategory': '', 'anomaly': None, 'reportList': [],
            'workerRunning': False, 'fatalLine': '',
        }
        # ---- 无法连接 / 无法确认：绝不能误判为任务失败 ----
        if not node or not node.get('online'):
            t['status'] = 'unreachable'
            t['reason'] = '节点 %s 离线或 SSH 无法连接，无法确认任务状态（不判定为异常）' % (node_name or '?')
            t['note'] = t['reason']
            if start_ts:
                el = max(0.0, now - start_ts)
                t['elapsedSec'] = round(el, 1); t['elapsedText'] = fmt_hms(el)
            self._finalize_anomaly(t, now)
            return t
        if not pb or not pb.get('ok'):
            err = str((pb or {}).get('error') or '未能读取任务目录（目录尚未创建或共享盘暂不可读）')
            low = err.lower()
            conn = any(k in low for k in ('ssh', 'hostkey', 'conn', 'timeout', '超时', 'powershell',
                                          '无输出', 'network', 'unreachable', 'timed out'))
            t['status'] = 'unreachable'
            t['reason'] = ('SSH/共享盘连接失败：' if conn else '无法确认任务状态：') + err[:200]
            t['note'] = t['reason'] + '（不判定为异常）'
            if start_ts:
                el = max(0.0, now - start_ts)
                t['elapsedSec'] = round(el, 1); t['elapsedText'] = fmt_hms(el)
            self._finalize_anomaly(t, now)
            return t

        files = pb.get('files') or []
        t['files'] = [f for f in files[:40]]
        reports = [f.get('path') for f in files if str(f.get('path', '')).lower().endswith('.tar.gz')]
        if not reports:
            reports = pb.get('reports') or []
        reports = [r for r in reports if re.fullmatch(
            r'(?:[\w.-]+_)?report\.tar\.gz', posixpath.basename(r), re.I)
            and not any(part.startswith(('smoke', 'run_smoke', 'result_smoke'))
                        for part in r.split('/'))]
        report = bool(reports)
        t['report'] = report
        t['reportList'] = reports[:6]
        now_remote = pb.get('now') or now

        kind = 'gpumd' if pb.get('thermo') else ('vasp' if pb.get('oszicar') else None)
        t['kind'] = kind

        stages = []
        state = None
        if kind == 'gpumd':
            stages = parsers.parse_stages_csv(pb.get('stages_csv'))
            if not stages:
                runins = pb.get('runins') or {}
                cand = [(k, v) for k, v in runins.items() if '/pilot/' not in k]
                if not cand:
                    cand = list(runins.items())
                if cand:
                    stages = parsers.parse_stages_from_runin(cand[0][1])
            rows = (pb.get('thermo') or {}).get('lines') or 0
            if stages:
                state = parsers.gpumd_stage_state(stages, rows)
                if state:
                    t['stageText'] = state['label']
                    t['stageName'] = state['stage']['stage']
                    t['stageIndex'] = state['index']
                    t['stageCount'] = len(stages)
                    t['done'] = state['done']
                    t['total'] = state['total']
                    st_steps = state['stage']['steps'] or 0
                    t['stageProgress'] = round(100.0 * state['done_in'] / st_steps, 1) if st_steps else None
                    t['progress'] = round(state['progress'], 1) if state['progress'] is not None else None
                    t['progressKnown'] = t['progress'] is not None
            else:
                t['note'] = '未找到阶段表（stages.csv / run.in），进度未知'
            t['updatedAt'] = (pb.get('thermo') or {}).get('mtime')
        elif kind == 'vasp':
            oz = parsers.parse_oszicar((pb.get('oszicar') or {}).get('tail') or '')
            ionic = oz.get('ionic') or []
            nsw = (pb.get('outcar') or {}).get('nsw') or 0
            if ionic:
                last = ionic[-1]
                total = nsw if nsw and nsw > 0 else last['step']
                t['done'] = last['step']
                t['total'] = total
                if total and total > 1:
                    t['stageText'] = '离子步 %d/%d' % (last['step'], total)
                else:
                    t['stageText'] = '静态单点'
                if total:
                    t['progress'] = round(min(100.0, 100.0 * last['step'] / total), 1)
                    t['progressKnown'] = True
                    t['stageProgress'] = t['progress']
            t['updatedAt'] = (pb.get('oszicar') or {}).get('mtime')
        else:
            if is_workspace and isinstance(rec.get('spec'), dict):
                t['stageText'] = rec['spec'].get('program') or '自定义任务'
            else:
                t['note'] = '未发现 thermo.out 或 OSZICAR，进度未知'

        # ---- 运行判定 ----
        # 工作空间任务：必须 PID + 进程启动时间(/proc/pid/stat starttime) + 工作目录三者同时匹配，
        # 防止 PID 被复用后误认任务；无 PID 元数据时才回退到 pid 文件/cwd 或短期文件新鲜度。
        # 旧版任务保持原有 cwd 前缀逻辑。
        running = False
        dnorm = (tdir or '').rstrip('/')
        cwdmap = (node or {}).get('cwd') or {}
        procs = (node or {}).get('procs') or []
        stmap = (node or {}).get('starttime') or {}
        if node and node.get('online') and dnorm:
            if is_workspace:
                mpid = str(rec.get('pid') or '').strip()
                exp_st = str(rec.get('processStartTime') or '').strip()
                if mpid:
                    for p in procs:
                        if str(p.get('pid')) != mpid:
                            continue
                        c = cwdmap.get(mpid) or ''
                        if not (c == dnorm or c.startswith(dnorm + '/')):
                            continue
                        act_st = str(stmap.get(mpid) or p.get('starttime') or '')
                        if exp_st:
                            if not act_st or act_st != exp_st:
                                continue  # PID 被复用/启动时间不符：不认作本任务
                        running = True
                        args = str(p.get('args') or '')
                        comm = str(p.get('comm') or '')
                        if ('start.sh' in args) and ('worker' in args or 'start.sh' in comm):
                            t['workerRunning'] = True
                        break
                else:
                    wpid = str(pb.get('worker_pid') or '')
                    if wpid:
                        for p in procs:
                            if str(p.get('pid')) != wpid:
                                continue
                            c = cwdmap.get(wpid) or ''
                            if c == dnorm or c.startswith(dnorm + '/'):
                                running = True
                                break
            else:
                for p in procs:
                    comm = p.get('comm', '')
                    args = str(p.get('args') or '')
                    c = cwdmap.get(str(p.get('pid')))
                    if not (c and (c == dnorm or c.startswith(dnorm + '/'))):
                        continue
                    is_worker = ('start.sh' in args) and ('worker' in args or 'start.sh' in comm)
                    if comm in ('gpumd', 'nep') or comm.startswith('vasp') or is_worker:
                        running = True
                        if is_worker:
                            t['workerRunning'] = True
                if not running:
                    wpid = str(pb.get('worker_pid') or rec.get('pid') or '')
                    if wpid:
                        for p in procs:
                            if str(p.get('pid')) == wpid:
                                c = cwdmap.get(wpid)
                                args = str(p.get('args') or '')
                                if (c and (c == dnorm or c.startswith(dnorm + '/'))) or 'start.sh' in args:
                                    running = True
                                    break
                if not running and t['updatedAt'] and (now_remote - t['updatedAt']) < 90 and kind:
                    running = True

        # ---- 异常证据：致命日志 / ERR trap / 正常结束标志 / 产物 ----
        status_log = pb.get('status_log') or ''
        log_tail = pb.get('log_tail') or ''
        vasp_tail = pb.get('vasp_log_tail') or ''
        fatal = (parsers.detect_fatal(pb.get('log_fatal') or '') or parsers.detect_fatal(log_tail)
                 or parsers.detect_fatal(vasp_tail) or parsers.detect_fatal(status_log))
        trap = parsers.detect_trap(status_log)
        returned = parsers.status_log_returned(status_log)
        log_finished = bool(pb.get('log_finished')) or ('Finished running GPUMD' in log_tail)
        vasp_finished = bool(pb.get('vasp_finished')) or ('General timing and accounting' in vasp_tail)

        settings = load_settings()
        th_gpumd = int(settings.get('stall_gpumd_seconds') or 300)
        th_vasp = int(settings.get('stall_vasp_seconds') or 1800)

        exit_code = rec.get('exitCode') if is_workspace else None
        has_exit = exit_code is not None
        if is_workspace and has_exit:
            running = False
        # A launcher may have exited while its worker continues in the unique run directory.
        if is_workspace and not running and exit_code in (None, 0) and dnorm.startswith('/') and start_ts:
            for proc in procs:
                pid = str(proc.get('pid') or '')
                cwd = cwdmap.get(pid) or ''
                if not stmap.get(pid) or pid == str(rec.get('pid')) or not (cwd == dnorm or cwd.startswith(dnorm + '/')):
                    continue
                comm = proc.get('comm', '')
                worker = comm in ('bash', 'sh', 'start.sh') and re.search(r'start[.]sh\s+worker\b', proc.get('args') or '')
                if not worker and comm not in ('gpumd', 'nep', 'vasp', 'vasp_std', 'vasp_gam', 'vasp_ncl'):
                    continue
                age = proc.get('etimes')
                sample = node.get('sampleTs') or now_remote
                if age is None or sample - age < start_ts - 60:
                    continue
                if rec.get('exitTs') and sample - age > rec['exitTs'] + 120:
                    continue
                running = t['workerRunning'] = True
                t['activePid'] = pid
                t['note'] = ('启动脚本退出码 0，' if has_exit else '') + '任务目录内仍有 %s 运行（PID %s）' % (comm, pid)
                break
        if running:
            if fatal:
                t['status'] = 'failed'
                t['reason'] = fatal['reason']
                t['reasonCategory'] = fatal['category']
                t['fatalLine'] = fatal.get('line', '')
            elif has_exit and exit_code != 0:
                t['status'] = 'failed'
                t['reason'] = '计算进程退出码 %s（非零退出）' % exit_code
                t['reasonCategory'] = 'exit_code'
            else:
                kind_txt = {'gpumd': 'GPUMD', 'vasp': 'VASP'}.get(kind, '任务')
                th = th_gpumd if kind == 'gpumd' else (th_vasp if kind == 'vasp' else th_gpumd)
                stalled = False
                if kind and t['updatedAt'] and now_remote:
                    quiet = now_remote - t['updatedAt']
                    if quiet > th:
                        stalled = True
                        t['status'] = 'stalled'
                        t['reasonCategory'] = 'stalled'
                        t['reason'] = '%s 超过 %d 秒无计算进展（数据文件最后更新于 %s，距今 %s）' % (
                            kind_txt, th, fmt_hms(quiet), fmt_hms(quiet))
                if not stalled:
                    t['status'] = 'running'
        else:
            if fatal:
                t['status'] = 'failed'
                t['reason'] = fatal['reason']
                t['reasonCategory'] = fatal['category']
                t['fatalLine'] = fatal.get('line', '')
            elif trap:
                t['status'] = 'failed'
                t['reason'] = trap['reason']
                t['reasonCategory'] = trap['category']
                t['fatalLine'] = trap.get('line', '')
            elif has_exit and exit_code != 0:
                t['status'] = 'failed'
                t['reasonCategory'] = 'exit_code'
                t['reason'] = '计算进程退出码 %s（非零退出）' % exit_code
            elif rec.get('metaStatus') == 'submit_failed':
                t.update(status='unknown', submitFailed=True, reason='提交未确认，请核对节点进程和日志后再试')
            elif isinstance(rec.get('spec'), dict):
                # expected_outputs are recommendations. Shell commands may have no output.
                if not has_exit:
                    t.update(status='unknown', reason='进程未确认且缺少退出码，请检查日志')
                else:
                    t['status'] = 'completed'
                    expected = rec['spec'].get('expected_outputs') or []
                    if expected and not any(f.get('path') in expected for f in files):
                        t['note'] = '命令退出码为 0，快照未见推荐产物，请核对结果'
            elif report:
                t['status'] = 'completed'
            elif returned or log_finished or vasp_finished or has_exit:
                t.update(status='failed', reasonCategory='missing_artifact',
                         reason='计算结束但缺少标准包的报告归档')
            elif is_workspace and (not rec.get('pid') or not rec.get('processStartTime')
                                   or (start_ts and now_remote - start_ts < 90)):
                t.update(status='unknown', reason='缺少可靠的进程记录，请核对日志')
            else:
                t.update(status='failed', reasonCategory='vanished',
                         reason='进程已消失且未发现正常结束标志')

        # ---- 已运行 / ETA ----
        full_start = parsers.find_full_start(status_log)
        base_start = full_start or start_ts
        if has_exit and not running and rec.get('exitTs'):
            t['updatedAt'] = rec['exitTs']
            elapsed = max(0.0, rec['exitTs'] - base_start) if base_start else None
        elif t['status'] == 'running':
            elapsed = max(0.0, now_remote - base_start) if base_start else None
        elif t['status'] == 'completed':
            if base_start and t['updatedAt'] and t['updatedAt'] > base_start:
                elapsed = max(0.0, t['updatedAt'] - base_start)
            elif base_start:
                elapsed = max(0.0, now_remote - base_start)
            else:
                elapsed = None
        else:
            # failed / stalled：以最后进展时间（数据文件 mtime）截止
            end_ts = t['updatedAt'] or (start_ts if t['status'] == 'stalled' else None)
            if base_start and end_ts and end_ts > base_start:
                elapsed = max(0.0, end_ts - base_start)
            elif base_start:
                elapsed = max(0.0, (t['updatedAt'] or now_remote) - base_start)
            else:
                elapsed = None
        t['elapsedSec'] = round(elapsed, 1) if elapsed is not None else None
        t['elapsedText'] = fmt_hms(elapsed) if elapsed is not None else '未知'

        eta = None
        if t['status'] == 'completed':
            eta = 0.0
        elif t['status'] == 'running' and t['done'] is not None and t['total']:
            rate = self._rate(rec.get('taskUuid') or name, now_remote, t['done'], elapsed)
            if rate and rate > 0:
                eta = max(0.0, (t['total'] - t['done']) / rate)
        t['etaSec'] = round(eta, 1) if eta is not None else None
        t['etaText'] = fmt_hms(eta) if eta is not None else '未知'

        # 异常记录（含最后 100 行日志）与恢复解除
        self._finalize_anomaly(t, now, pb)
        return t

    def _rate(self, name, ts, done, elapsed):
        """基于后端快照历史估算步进速率（步/秒）；历史不足时回退为 done/elapsed。"""
        hist = self._rates.setdefault(name, [])
        with self._lock:
            hist.append((ts, done))
            hist[:] = [(a, b) for (a, b) in hist if ts - a <= 900][-80:]
        rate = None
        cand = [(a, b) for (a, b) in hist if ts - a >= 8]
        if cand:
            t0, d0 = cand[0]
            if ts > t0 and done > d0:
                rate = (done - d0) / float(ts - t0)
        if rate is None and elapsed and elapsed > 5 and done and done > 0:
            rate = done / float(elapsed)
        return rate

    def task(self, name, task_uuid=None):
        cands = []
        for t in self.tasks():
            if task_uuid:
                if t.get('taskUuid') == task_uuid:
                    return t
            elif t['name'] == name:
                cands.append(t)
        if cands:
            cands.sort(key=lambda x: (0 if x.get('workspace') and not x.get('legacy') else 1,
                                      -(x.get('startTs') or 0)))
            return cands[0]
        return None

    # ---------------- curves / log ----------------
    def task_curves(self, name, lines=1500, task_uuid=None):
        if not ps_bridge.valid_name(name):
            raise ps_bridge.PsError('任务名不合法')
        lines = int(max(50, min(4000, lines)))
        t = self.task(name, task_uuid)
        if task_uuid and not t:
            return {'kind': None, 'error': '任务不存在或不属于当前工作空间'}
        td = t.get('dir') if (t and t.get('taskUuid') and not t.get('legacy')) else None
        extra = {'HF_TASK_DIR': td} if td else None
        probe = self._probe(name, task_dir=td)
        data = ps_bridge.run_ps('task_curves', name=name, lines=lines, timeout=90, extra_env=extra)
        pb = parsers.extract_pblock(data.get('raw') or '')
        if not pb or not pb.get('ok'):
            return {'kind': None, 'error': '未找到曲线数据（thermo.out / OSZICAR）'}
        kind = pb.get('kind')
        text = pb.get('text') or ''
        lines_total = pb.get('lines_total') or 0
        if kind == 'gpumd':
            stages = parsers.parse_stages_csv((probe or {}).get('stages_csv')) if probe else []
            if not stages and probe:
                runins = probe.get('runins') or {}
                cand = [(k, v) for k, v in runins.items() if '/pilot/' not in k] or list(runins.items())
                if cand:
                    stages = parsers.parse_stages_from_runin(cand[0][1])
            raw_lines = text.splitlines()
            first_index = max(0, lines_total - len(raw_lines))
            T, P, V, U, E = parsers.gpumd_series_from_rows(raw_lines, stages, first_index)
            times = parsers.row_times_ps(stages, lines_total) if stages else []
            n = len(T)
            if len(times) >= first_index + n and n:
                tt = times[first_index:first_index + n]
            else:
                tt = [round((first_index + i + 1) * 1.6, 1) for i in range(n)]
            return {'kind': 'gpumd', 'path': pb.get('path'), 'n': n, 'time_ps': tt,
                    'T': T, 'P': P, 'V': V, 'U': U, 'E': E,
                    'updatedAt': pb.get('mtime'), 'linesTotal': lines_total}
        elif kind == 'vasp':
            oz = parsers.parse_oszicar(text)
            ionic = oz.get('ionic') or []
            return {'kind': 'vasp', 'path': pb.get('path'), 'n': len(ionic),
                    'ionic': ionic, 'scf_last': oz.get('scf_last') or [],
                    'time_ps': [round(x['step'] * 0.001, 4) for x in ionic],
                    'T': [x['T'] for x in ionic], 'E0': [x['E0'] for x in ionic],
                    'F': [x['F'] for x in ionic], 'updatedAt': pb.get('mtime')}
        return {'kind': None, 'error': '不支持的输出类型'}

    def task_log(self, name, lines=200, task_uuid=None):
        if not ps_bridge.valid_name(name):
            raise ps_bridge.PsError('任务名不合法')
        lines = int(max(20, min(2000, lines)))
        t = self.task(name, task_uuid)
        if task_uuid and not t:
            return {'path': None, 'text': '', 'error': '任务不存在或不属于当前工作空间'}
        td = t.get('dir') if (t and t.get('taskUuid') and not t.get('legacy')) else None
        extra = {'HF_TASK_DIR': td} if td else None
        data = ps_bridge.run_ps('task_log', name=name, lines=lines, timeout=90, extra_env=extra)
        pb = parsers.extract_pblock(data.get('raw') or '')
        if not pb or not pb.get('ok'):
            return {'path': None, 'text': '', 'error': '未找到日志文件'}
        return {'path': pb.get('path'), 'size': pb.get('size'), 'mtime': pb.get('mtime'),
                'lines_total': pb.get('lines_total'), 'text': pb.get('text') or ''}

    # ---------------- packages / results / history ----------------
    def packages(self, force=False):
        now = time.time()
        if not force and self._pkgs[1] is not None and now - self._pkgs[0] < 60:
            return self._pkgs[1]
        d = ps_bridge.run_ps('packages', timeout=90)
        for p in d.get('pkgs') or []:
            p['need'] = plan(p.get('name')) or {'cpu': '?', 'gpu': '?'}
        self._pkgs = (now, d)
        return d

    def git_draft(self, path, commit):
        import subprocess
        cfg = self._git_config()
        packages = self.packages()
        if (not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', commit)
                or packages.get('commit') != commit
                or not any(p['path'] == path for p in packages.get('pkgs', []))
                or not path.startswith('scripts/') or not path.endswith('.zip')
                or ts.safe_rel_path(path) != path):
            raise ValueError('计算包列表已改变，请刷新后重新选择')
        # Read the listed revision from the local Git object store, never a working tree file.
        def git(*args):
            return subprocess.run(['git', '-C', cfg['repoDir'], *args], check=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                  env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1')).stdout
        ref = 'refs/remotes/origin/' + cfg['branch']
        if git('rev-parse', '--verify', ref).decode().strip() != commit:
            raise ValueError('仓库版本已更新，请刷新计算包列表')
        obj = commit + ':' + path
        if int(git('cat-file', '-s', obj)) > ts.MAX_TOTAL_BYTES:
            raise ValueError('ZIP 文件过大')
        data = git('cat-file', 'blob', obj)
        st = uploads.import_git_zip(data, path)
        st.update(repo=cfg.get('repo'), branch=cfg['branch'], path=path, commit=commit,
                  cached=not packages.get('fetchOk'))
        return st

    def results(self, force=False):
        now = time.time()
        if not force and self._results[1] is not None and now - self._results[0] < 8:
            return self._results[1]
        d = ps_bridge.run_ps('results', timeout=120)
        self._results = (now, d)
        return d

    def history(self, force=False):
        now = time.time()
        if not force and self._history[1] is not None and now - self._history[0] < 12:
            return self._history[1]
        d = ps_bridge.run_ps('history', timeout=90)
        self._history = (now, d)
        return d

    def fetch_result(self, package, offline=False):
        if not ps_bridge.valid_name(package):
            raise ps_bridge.PsError('包名不合法')
        d = ps_bridge.run_ps('fetch', name=package, offline=offline, timeout=900)
        self.invalidate_all()
        return {'code': d.get('code'), 'out': d.get('out') or ''}

    def sync(self):
        try:
            out = archive_git.batch(self._git_config())
        except Exception as exc:
            return {'ok': False, 'code': 1, 'out': str(exc)}
        self.invalidate_all()
        return {'ok': True, 'code': 0, 'out': out}

    @staticmethod
    def _git_config():
        path = profiles.runtime_env()['HF_ACTIVE_CONFIG']
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))

    def invalidate_all(self):
        self._tasks = (0.0, None)
        self._results = (0.0, None)
        self._history = (0.0, None)
        self._pkgs = (0.0, None)
        self._ws_cache = (0.0, '', [])
        with self._lock:
            self._probe_cache.clear()
            self._finished.clear()

    # ---------------- 通用任务上传 / 结果 SFTP 浏览 / GitHub 发布 ----------------
    def _local_result_root(self):
        ws = self._workspace()
        root = (ws or {}).get('localResultDir') or str(workspace._root() / 'downloads')
        os.makedirs(root, exist_ok=True)
        return root

    def _task_for_files(self, name, task_uuid=None):
        t = self.task(name, task_uuid)
        if not t or t['name'] != name or t.get('legacy') or not t.get('taskUuid') or t.get('ownerType') != 'mine':
            raise ps_bridge.PsError('仅支持浏览当前个人工作空间内的任务目录')
        return t

    def _spec_for_task(self, t):
        spec = t.get('spec')
        if isinstance(spec, dict):
            return spec
        try:
            p = ts.safe_join(t.get('dir') or '', 'atomflow.json')
            if os.path.isfile(p):
                return ts.spec_from_file(Path(p).read_text(encoding='utf-8'))
        except Exception:
            pass
        return {'expected_outputs': [], 'files': {'restricted': []}}

    @staticmethod
    def _approval(check):
        gpu = check.get('gpu_check') or {}
        # validate_spec regenerates updatedAt on every read.
        spec = dict(check.get('spec') or {})
        spec.pop('updatedAt', None)
        return (check.get('workspace'), spec, check.get('files'),
                sorted(p['pid'] for p in gpu.get('processes', [])))

    def _gpu_recheck(self, key, ent, chk, node, gpu_ack):
        if ent[2][:3] != self._approval(chk)[:3]:
            return {'ok': False, 'error': '工作空间或任务配置已改变，请重新检查'}
        if not chk['need'].get('gpu'):
            return {'ok': True, 'approved': []}
        gc = self._gpu_check(node)
        if not gc.get('ok'):
            return {'ok': False, 'code': -2, 'gpu_check': gc,
                    'error': '无法确认目标 GPU 是否空闲：' + (gc.get('error') or '检测失败')}
        pids = sorted(p['pid'] for p in gc['processes'])
        if gc.get('busy') and (not gpu_ack or pids != ent[2][3]):
            with self._lock:
                if self._tokens.get(key) == ent:
                    self._tokens[key] = (ent[0], ent[1], (*ent[2][:3], pids))
            return {'ok': False, 'code': -3, 'needs_gpu_ack': True, 'gpu_check': gc,
                    'error': 'GPU 仍有计算进程，请核对后确认是否共享'}
        return {'ok': True, 'approved': pids}

    def _resource_node(self, node):
        # A targeted snapshot must never replace the cluster-wide cache.
        data = ps_bridge.run_ps('nodes', node=node, timeout=25)
        rows = parsers.parse_nodes_raw(data.get('raw') or '', time.time())['nodes']
        return next((n for n in rows if n['node'] == node), None)

    def _matching_runs(self, ws, name):
        if not ws:
            return []
        result = workspace._remote_ws(dict(mode='list_tasks', wsRoot=ws['remoteDir'],
                                         ownerUuid=ws['uuid'], taskName=name), timeout=30)
        if not isinstance(result.get('tasks'), list):
            raise ValueError('未取得工作空间任务列表')
        return [m for m in result['tasks'] if (m.get('taskName') or m.get('name')) == name]

    def _check_resources(self, name, node, need, allowed):
        ws = self._workspace()
        with ThreadPoolExecutor(max_workers=4) as pool:
            snapshots = {node: pool.submit(self._resource_node, node)}
            gpu = pool.submit(self._gpu_check, node) if need.get('gpu') else None
            matches = self._matching_runs(ws, name)
            for m in matches:
                host = m.get('node')
                if host in allowed and host not in snapshots and m.get('exitCode') in (None, 0):
                    snapshots[host] = pool.submit(self._resource_node, host)
            target = snapshots[node].result()
            duplicate = False
            for m in matches:
                if m.get('exitCode') not in (None, 0):
                    continue
                future = snapshots.get(m.get('node'))
                current = future.result() if future else None
                if not current or not current.get('online'):
                    if m.get('exitCode') is None:
                        raise ValueError('无法确认同名任务所在节点的状态')
                    continue
                directory = str(m.get('taskDir') or m.get('dir') or '').rstrip('/')
                if not directory.startswith('/'):
                    raise ValueError('同名任务目录缺失')
                # Even after launcher exit, a process in the exact run tree may still be active.
                if any(c == directory or c.startswith(directory + '/')
                       for c in (current.get('cwd') or {}).values() if c):
                    duplicate = True
                    break
                if m.get('exitCode') is None:
                    pid = str(m.get('pid') or '')
                    if not pid and m.get('status') == 'submit_failed':
                        continue
                    if not pid or any(str(p['pid']) == pid and
                            (not m.get('processStartTime') or
                             str((current.get('starttime') or {}).get(pid, '')) == str(m['processStartTime']))
                            for p in current.get('procs') or []):
                        duplicate = True
                        break
            return target, ws, duplicate, gpu.result() if gpu else None

    def custom_precheck(self, draft_id, node, issue_token=True):
        try:
            st = uploads.state(draft_id)
        except Exception as e:
            return {'ok': False, 'error': str(e)}
        spec = st.get('spec')
        if not spec:
            return {'ok': False, 'error': 'atomflow.json 无效或缺失'}
        name = spec.get('name') or st.get('name')
        if not ps_bridge.valid_name(name):
            return {'ok': False, 'error': '任务名称不合法'}
        info = self.info()
        allowed = info.get('config', {}).get('allowedNodes') or []
        if node == 'admin' or node == info.get('auth', {}).get('host'):
            return {'ok': False, 'error': '禁止在 admin 管理节点上运行计算'}
        if node not in allowed:
            return {'ok': False, 'error': '节点 %s 不在 allowedNodes 白名单中' % node}
        if spec.get('workdir', '.') != '.':
            return {'ok': False, 'error': '当前仅支持任务根目录，请在确认命令中显式切换子目录'}
        need = {'cpu': int(spec['resources'].get('cpu') or 0), 'gpu': int(spec['resources'].get('gpu') or 0)}
        if need['gpu'] > 1:
            return {'ok': False, 'error': '当前版本仅支持单卡任务'}
        try:
            nobj, ws, dup, gpu_check = self._check_resources(name, node, need, allowed)
        except Exception as exc:
            return {'ok': False, 'error': '无法完成节点或重复任务检查：' + str(exc)[:160]}
        if not nobj:
            return {'ok': False, 'error': '节点状态缺失'}
        free_cpu = max(0.0, (nobj.get('phys') or 0) - (nobj.get('cores_busy') or 0))
        checks = [
            {'name': '节点在线', 'ok': bool(nobj.get('online')), 'detail': '在线' if nobj.get('online') else '连接失败/无响应'},
            {'name': 'CPU 资源', 'ok': free_cpu >= need['cpu'], 'detail': '需 %d 核 / 估算空闲 %.1f 核' % (need['cpu'], free_cpu)},
            {'name': 'GPU 资源', 'ok': (not need['gpu']) or bool(nobj.get('has_gpu')), 'detail': '需 %d 块 / %s' % (need['gpu'], nobj.get('gpu_name') or '无 GPU')},
            {'name': '禁止 admin 计算', 'ok': True, 'detail': '已禁止 admin / 控制节点'},
            {'name': '重复提交检查', 'ok': not dup, 'detail': '当前工作空间已有同名任务在运行' if dup else '未发现同名任务在运行'},
            {'name': '个人工作空间', 'ok': bool(ws),
             'detail': ('个人标识 %s · UUID %s…' % (ws.get('identifier'), str(ws.get('uuid'))[:8])) if ws else '尚未配置个人工作空间'},
            {'name': '上传文件安全检查', 'ok': True, 'detail': '%d 个文件 · %s · 尚未执行任何脚本' % (st.get('fileCount', 0), ts.TEMPLATES.get(spec.get('type'), {}).get('label', spec.get('type')))},
        ]
        requires_ack = False
        if need.get('gpu', 0) > 0:
            if not gpu_check.get('ok'):
                checks.append({'name': 'GPU 占用检测', 'ok': False, 'detail': '无法确认 GPU 是否空闲：' + (gpu_check.get('error') or '检测失败')})
            elif gpu_check.get('busy'):
                procs = gpu_check.get('processes') or []
                desc = '、'.join('%s/%s(%s, %s MiB)' % (p.get('user'), p.get('program'), p.get('pid'), p.get('mem_mib')) for p in procs[:4])
                checks.append({'name': 'GPU 占用检测', 'ok': True, 'warn': True, 'detail': '检测到 GPU 计算进程：' + desc})
                requires_ack = True
            else:
                checks.append({'name': 'GPU 占用检测', 'ok': True, 'detail': '未发现 GPU 计算进程（GPU 空闲）'})
        res = {'ok': True, 'draftId': draft_id, 'package': name, 'node': node, 'need': need,
               'nodeOnline': bool(nobj.get('online')), 'free_cpu': round(free_cpu, 1),
               'has_gpu': bool(nobj.get('has_gpu')), 'gpu_name': nobj.get('gpu_name') or '',
               'checks': checks, 'can_submit': all(c['ok'] for c in checks),
               'gpu_check': gpu_check, 'requires_gpu_ack': requires_ack,
               'workspace': ({'uuid': ws.get('uuid'), 'identifier': ws.get('identifier'), 'nickname': ws.get('nickname'), 'remoteDir': ws.get('remoteDir')} if ws else None),
               'spec': spec, 'runCommand': spec.get('command'), 'template': spec.get('type'),
               'files': [f['path'] for f in st.get('files', [])],
               'scriptExecution': 'none-before-confirm',
               'warning': '用户确认前不会执行上传包内任何脚本（包括预检查脚本）。点击确认提交后才会在目标节点执行上方运行命令。'}
        if issue_token and res['can_submit']:
            token = secrets.token_hex(8)
            self._tokens[('custom', draft_id, node)] = (token, time.time() + 180, self._approval(res))
            res['token'] = token
        return res

    def submit_custom(self, draft_id, node, token, confirm, run_command, gpu_ack=False):
        if not confirm:
            return {'ok': False, 'error': '缺少用户确认标记'}
        ent = self._tokens.get(('custom', draft_id, node))
        if not ent or ent[0] != token:
            return {'ok': False, 'error': '确认令牌无效，请重新预检查'}
        if time.time() > ent[1]:
            self._tokens.pop(('custom', draft_id, node), None)
            return {'ok': False, 'error': '确认令牌已过期（180 秒），请重新预检查'}
        chk = self.custom_precheck(draft_id, node, issue_token=False)
        if not chk.get('ok'):
            return chk
        if not chk.get('can_submit'):
            return {'ok': False, 'error': '资源检查未通过，拒绝提交', 'checks': chk.get('checks')}
        spec = chk['spec']
        if str(run_command or '').strip() != str(spec.get('command') or '').strip():
            return {'ok': False, 'error': '确认的运行命令与 atomflow.json 不一致，请重新检查'}
        need = chk['need']
        guard = self._gpu_recheck(('custom', draft_id, node), ent, chk, node, gpu_ack)
        if not guard['ok']:
            return guard
        ws = self._workspace()
        if not ws:
            return {'ok': False, 'error': '请先配置个人工作空间'}
        with self._lock:
            if not ws or ws['uuid'] != chk['workspace']['uuid'] or self._tokens.get(('custom', draft_id, node)) != ent:
                return {'ok': False, 'error': '提交确认已使用或更新，请重新检查'}
            del self._tokens[('custom', draft_id, node)]
        bundle = uploads.build_bundle(draft_id)
        if self._approval(bundle)[1:3] != ent[2][1:3]:
            return {'ok': False, 'error': '草稿已更新，请重新确认'}
        payload = {'localZipPath': bundle['zipPath'], 'name': spec['name'], 'node': node,
                   'workspace': {'uuid': ws.get('uuid'), 'identifier': ws.get('identifier'), 'nickname': ws.get('nickname'), 'remoteDir': ws.get('remoteDir')},
                   'cpuCores': need.get('cpu') or 0, 'gpuIds': [0] if need.get('gpu') else [],
                   'approvedPids': guard['approved'],
                   'command': spec['command'], 'spec': spec}
        try:
            d = ps_bridge.run_ps('ws_submit_custom', timeout=360, extra_env={'HF_WS_PAYLOAD_B64': workspace._b64_json(payload)})
        except Exception as e:
            self.invalidate_all()
            return {'ok': False, 'error': '自定义任务提交失败：' + str(e)[:300]}
        self.invalidate_all()
        return {'ok': True, 'mock': False, 'code': 0, 'taskUuid': d.get('taskUuid'), 'taskDir': d.get('taskDir'),
                'pid': d.get('pid'), 'runCommand': spec['command'], 'out': d.get('out') or '',
                'message': '任务已提交到个人工作空间并执行已确认的运行命令'}

    def remote_list_files(self, name, task_uuid=None, rel_path='', rules=None):
        t = self._task_for_files(name, task_uuid)
        rel = '' if not rel_path else ts.safe_rel_path(rel_path)
        rules = [str(r)[:200] for r in (rules or [])][:30]
        spec = self._spec_for_task(t)
        exp = spec.get('expected_outputs') or []
        d = ps_bridge.run_ps('ws_list', timeout=60, extra_env={'HF_WS_PAYLOAD_B64': workspace._b64_json({'taskDir': t['dir'], 'relPath': rel})})
        entries = []
        for e in d.get('entries') or []:
            nm = str(e.get('name') or '')
            if nm.startswith('.atomflow') or nm == 'atomflow.json':
                continue
            relf = rel if d.get('isFile') else posixpath.join(rel, e['name'])
            e = dict(e); e['path'] = relf
            if e.get('type') == 'file':
                e.update(ts.result_recommendations(relf, exp, rules))
            entries.append(e)
        return {'ok': True, 'task': name, 'taskUuid': t['taskUuid'], 'path': rel, 'entries': entries,
                'expected_outputs': exp, 'rules': rules, 'entryCount': len(entries),
                'totalSize': sum((e.get('size') or 0) for e in entries)}

    def _expand_remote_files(self, t, rels):
        spec = self._spec_for_task(t)
        exp = spec.get('expected_outputs') or []
        out = []
        seen = set()
        for rel in rels:
            r = ts.safe_rel_path(rel)
            entries = self.remote_list_files(t['name'], t['taskUuid'], r)['entries']
            if len(entries) == 1 and entries[0].get('type') == 'file' and entries[0].get('path') == r:
                if r not in seen:
                    seen.add(r); out.append({'path': r, 'size': entries[0].get('size') or 0})
                continue
            for e in entries:
                ep = e['path']
                if e.get('type') == 'dir':
                    for sub in self._expand_remote_files(t, [ep]):
                        if sub['path'] not in seen:
                            seen.add(sub['path']); out.append(sub)
                else:
                    if ep not in seen:
                        seen.add(ep); out.append({'path': ep, 'size': e.get('size') or 0})
        return out

    def _download_flat(self, t, flat_files, dest_dir):
        ws = self._workspace()
        files = [f['path'] for f in flat_files]
        if not files:
            raise ps_bridge.PsError('没有选择要下载的文件')
        dest = os.path.abspath(str(dest_dir))
        os.makedirs(dest, exist_ok=True)
        payload = {'taskDir': t['dir'], 'ownerUuid': ws.get('uuid') if ws else '', 'files': files, 'destDir': dest}
        d = ps_bridge.run_ps('ws_download', timeout=600, extra_env={'HF_WS_PAYLOAD_B64': workspace._b64_json(payload)})
        return {'files': d.get('files') or [], 'totalSize': d.get('totalSize') or 0, 'destDir': dest}

    def download_task_files(self, name, task_uuid=None, paths=None, rules=None):
        t = self._task_for_files(name, task_uuid)
        rels = [ts.safe_rel_path(x) for x in (paths or [])][:200]
        if not rels:
            raise ps_bridge.PsError('请选择要下载的文件或目录')
        root = self._local_result_root()
        dest = _stamp_dir(root, name)
        files = self._expand_remote_files(t, rels)
        d = self._download_flat(t, files, dest)
        return {'ok': True, 'task': name, 'taskUuid': t['taskUuid'], 'paths': rels,
                'destDir': d['destDir'], 'files': d['files'], 'fileCount': len(d['files']),
                'totalSize': d['totalSize'], 'mode': 'local'}

    def github_preview(self, name, task_uuid=None, paths=None, rules=None, issue=True, snapshot=None):
        t = self._task_for_files(name, task_uuid)
        rels = [ts.safe_rel_path(x) for x in (paths or [])][:200]
        if not rels:
            raise ps_bridge.PsError('请选择要发布的文件或目录')
        spec = self._spec_for_task(t)
        extra = (spec.get('files') or {}).get('restricted') or []
        flat = self._expand_remote_files(t, rels)
        size_map = {f['path']: f.get('size') or 0 for f in flat}
        flt = ts.sync_filter([f['path'] for f in flat], extra)
        excluded = (spec.get('files') or {}).get('sync_exclude') or []
        inc = []
        for path in flt['included']:
            item = {'path': path, 'size': size_map[path]}
            reason = ''
            if any(fnmatch.fnmatchcase(path, pat) for pat in excluded):
                reason = '任务配置已排除此文件'
            elif path.lower().endswith(('.tar.gz', '.tgz')):
                if rels != [path]:
                    reason = '请单独勾选此报告，避免重复打包'
                elif item['size'] > 5 * 1024**2:
                    reason = '报告超过 5 MiB'
                else:
                    with tempfile.TemporaryDirectory() as tmp:
                        self._download_flat(t, [item], Path(tmp))
                        report = Path(ts.safe_join(tmp, path))
                        if report.stat().st_size != item['size']:
                            raise ValueError('报告大小已改变，请重新预览')
                        bad = ts.scan_tar_restricted(report, extra, excluded)
                        if bad:
                            reason = '报告校验未通过（受限路径、链接、嵌套压缩包或格式异常）：' + bad[0]
                        else:
                            data = report.read_bytes()
                            item['sha256'] = hashlib.sha256(data).hexdigest()
                            if snapshot is not None:
                                snapshot.write_bytes(data)
            elif path.lower().endswith(('.zip', '.tar', '.7z', '.rar')):
                reason = '暂不支持此压缩格式，请选择解压后的文件'
            if reason:
                flt['excluded'].append({'path': path, 'reason': reason})
            else:
                inc.append(item)
        exc = [{'path': e['path'], 'size': size_map.get(e['path'], 0), 'reason': e['reason']} for e in flt['excluded']]
        token = secrets.token_hex(8)
        dest = archive_git.destination(self._git_config())
        repo_path = dest[3] if len(dest) > 3 else '计算结果'
        if issue:
            self._tokens[('ghpub', t['taskUuid'])] = (token, time.time() + 300, dest, inc)
        target_text = dest[0] + ' @ ' + dest[1] + ' · 仓库目录 /' + (repo_path + '/' if repo_path else '') + '<任务名>/<时间>/report.tar.gz'
        return {'ok': True, 'task': name, 'taskUuid': t['taskUuid'], 'paths': rels,
                'included': inc, 'excluded': exc,
                'includedCount': len(inc), 'excludedCount': len(exc),
                'includedSize': sum(x['size'] for x in inc), 'excludedSize': sum(x['size'] for x in exc),
                'gitAvailable': bool(dest[0] and dest[1] and dest[2] and shutil.which('git')),
                'target': target_text, 'repoPath': repo_path, 'token': token,
                'note': ('报告已检查，将保留原始内容，以 report.tar.gz 上传。请自行核对文件正文。'
                         if inc and 'sha256' in inc[0] else '仅上传允许列表内的文件，请核对文件内容。')}

    def github_publish(self, name, task_uuid, paths, rules, token=None, confirm=False):
        if not confirm:
            return {'ok': False, 'error': '需要显式确认后才能上传 GitHub'}
        ent = self._tokens.get(('ghpub', task_uuid))
        if not ent or ent[0] != token:
            return {'ok': False, 'error': '发布确认令牌无效，请重新预览'}
        if time.time() > ent[1]:
            return {'ok': False, 'error': '发布确认令牌已过期，请重新预览'}
        t = self._task_for_files(name, task_uuid)
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / 'report.tar.gz'
            prev = self.github_preview(name, task_uuid, paths, rules, issue=False, snapshot=report)
            return self._publish_preview(t, task_uuid, ent, prev, report)

    def _publish_preview(self, t, task_uuid, ent, prev, report):
        config = self._git_config()
        if not prev['included'] or ent[2:] != (archive_git.destination(config), prev['included']):
            return {'ok': False, 'error': '文件列表、报告内容或仓库已改变，请重新预览'}
        if not prev['gitAvailable']:
            return {'ok': False, 'error': '请先安装 Git 并配置仓库'}
        with self._lock:
            if self._tokens.get(('ghpub', task_uuid)) != ent:
                return {'ok': False, 'error': '确认已失效，请重新预览'}
            del self._tokens[('ghpub', task_uuid)]
        extra = (self._spec_for_task(t).get('files') or {}).get('restricted') or []
        dest = None
        try:
            paths = [x['path'] for x in prev['included']]
            if 'sha256' not in prev['included'][0]:
                stage = report.parent / 'files'
                self._download_flat(t, prev['included'], stage)
                for item in prev['included']:
                    if os.stat(ts.safe_join(stage, item['path'])).st_size != item['size']:
                        raise ValueError('下载大小与预览不一致，请重新预览')
                flt = ts.make_sanitized_report_tar(str(stage), str(report), paths, extra)
                if sorted(flt['included']) != sorted(paths):
                    raise ValueError('归档内容与预览不符')
            dest = _stamp_dir(self._local_result_root(), t['name'])
            local = dest / 'report.tar.gz'
            shutil.copy2(report, local)
            out = archive_git.publish(config, [local])
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'out': str(dest or '')}
        self.invalidate_all()
        return {'ok': True, 'out': out, 'resultDir': str(dest), 'included': paths,
                'excluded': [x['path'] for x in prev['excluded']], 'reportSize': local.stat().st_size,
                'task': t['name'], 'taskUuid': task_uuid}

    def sync_preflight(self):
        root = ''
        try:
            root = str(profiles.active_profile().get('resultDir') or '')
        except Exception:
            root = ''
        if not root:
            ws = self._workspace()
            root = (ws or {}).get('localResultDir') or ''
        bad = ts.scan_results_restricted(root)
        return {'root': root, 'restricted': bad}

    # ---------------- submit（真实路径，严格校验） ----------------
    def _gpu_check(self, node):
        """只读检查目标节点 GPU 计算进程；任何失败都返回 ok=False（禁止静默放行）。"""
        try:
            d = ps_bridge.run_ps('gpu_check', node=node, timeout=45)
            g = parsers.parse_gpu_check(d.get('raw') or '')
            g['node'] = node
            g['checkedAt'] = time.time()
            if not g.get('ok') and not g.get('error'):
                g['error'] = 'GPU 占用检测失败'
            return g
        except Exception as e:
            return {'ok': False, 'error': 'GPU 占用检测失败：%s' % str(e)[:200], 'node': node,
                    'busy': False, 'gpus': [], 'processes': [], 'ignored': [], 'checkedAt': time.time()}

    def _submit_checks(self, package, node):
        if not ps_bridge.valid_name(package):
            return {'ok': False, 'error': '包名不合法'}
        info = self.info()
        allowed = info.get('config', {}).get('allowedNodes') or []
        if node == 'admin' or node == info.get('auth', {}).get('host'):
            return {'ok': False, 'error': '禁止在 admin 管理节点上运行计算'}
        if node not in allowed:
            return {'ok': False, 'error': '节点 %s 不在 allowedNodes 白名单中' % node}
        pkgs = self.packages()
        names = [p.get('name') for p in (pkgs.get('pkgs') or [])]
        if package not in names:
            return {'ok': False, 'error': 'GitHub scripts/ 下没有该计算包: %s' % package}
        need = plan(package)
        if not need:
            return {'ok': False, 'error': '未知计算包，请用自定义任务导入 ZIP，确认命令和 CPU/GPU 需求后再提交'}
        try:
            nobj, ws, dup, gpu_check = self._check_resources(package, node, need, allowed)
        except Exception as exc:
            return {'ok': False, 'error': '无法完成节点或重复任务检查：' + str(exc)[:160]}
        if not nobj:
            return {'ok': False, 'error': '节点状态缺失'}
        free_cpu = max(0.0, (nobj.get('phys') or 0) - (nobj.get('cores_busy') or 0))
        checks = [
            {'name': '节点在线', 'ok': bool(nobj.get('online')),
             'detail': '在线' if nobj.get('online') else '连接失败/无响应'},
            {'name': 'CPU 资源', 'ok': free_cpu >= need['cpu'],
             'detail': '需 %d 核 / 估算空闲 %.1f 核' % (need['cpu'], free_cpu)},
            {'name': 'GPU 资源', 'ok': (not need['gpu']) or bool(nobj.get('has_gpu')),
             'detail': '需 %d 块 / %s' % (need['gpu'], nobj.get('gpu_name') or '无 GPU')},
            {'name': '禁止 admin 计算', 'ok': True, 'detail': '已禁止 admin / 控制节点'},
            {'name': '重复提交检查', 'ok': not dup, 'detail': '当前工作空间已有同名任务在运行，拒绝重复提交' if dup else '未发现同名任务在运行'},
            {'name': '个人工作空间', 'ok': bool(ws),
             'detail': ('个人标识 %s · UUID %s… · %s' % (ws.get('identifier'), str(ws.get('uuid'))[:8], ws.get('remoteDir'))) if ws else '尚未配置个人工作空间，请先完成配置向导'},
        ]
        requires_ack = False
        if need.get('gpu', 0) > 0:
            # 提交前 GPU 占用检测（只读；检测失败禁止静默放行）
            if not gpu_check.get('ok'):
                checks.append({'name': 'GPU 占用检测', 'ok': False,
                               'detail': '无法确认 GPU 是否空闲：' + (gpu_check.get('error') or '检测失败')})
            elif gpu_check.get('busy'):
                procs = gpu_check.get('processes') or []
                desc = '、'.join('%s/%s(%s, %s MiB)' % (p.get('user'), p.get('program'), p.get('pid'), p.get('mem_mib'))
                                for p in procs[:4])
                checks.append({'name': 'GPU 占用检测', 'ok': True, 'warn': True,
                               'detail': '检测到 GPU 计算进程（提交前会要求确认）：' + desc})
                requires_ack = True
            else:
                checks.append({'name': 'GPU 占用检测', 'ok': True, 'detail': '未发现 GPU 计算进程（GPU 空闲）'})
        ws_pub = ({'uuid': ws.get('uuid'), 'identifier': ws.get('identifier'), 'nickname': ws.get('nickname'),
                   'remoteDir': ws.get('remoteDir')} if ws else None)
        return {'ok': True, 'package': package, 'node': node, 'need': need,
                'nodeOnline': bool(nobj.get('online')), 'free_cpu': round(free_cpu, 1),
                'has_gpu': bool(nobj.get('has_gpu')), 'gpu_name': nobj.get('gpu_name') or '',
                'checks': checks, 'can_submit': all(c['ok'] for c in checks),
                'gpu_check': gpu_check, 'requires_gpu_ack': requires_ack, 'workspace': ws_pub}

    def submit_precheck(self, package, node):
        res = self._submit_checks(package, node)
        if not res.get('ok'):
            return res
        token = secrets.token_hex(8)
        self._tokens[(package, node)] = (token, time.time() + 180, self._approval(res))
        res['token'] = token
        return res

    def submit(self, package, node, token, confirm, gpu_ack=False):
        if not confirm:
            return {'ok': False, 'error': '缺少确认标记'}
        ent = self._tokens.get((package, node))
        if not ent or ent[0] != token:
            return {'ok': False, 'error': '确认令牌无效，请重新执行资源检查'}
        if time.time() > ent[1]:
            self._tokens.pop((package, node), None)
            return {'ok': False, 'error': '确认令牌已过期（180 秒），请重新检查资源'}
        chk = self._submit_checks(package, node)
        if not chk.get('ok'):
            return chk
        if not chk.get('can_submit'):
            return {'ok': False, 'error': '资源检查未通过，拒绝提交', 'checks': chk.get('checks')}
        need = chk.get('need') or {}
        guard = self._gpu_recheck((package, node), ent, chk, node, gpu_ack)
        if not guard['ok']:
            return guard
        ws = self._workspace()
        if not ws:
            return {'ok': False, 'error': '请先完成个人工作空间配置，再提交任务'}
        with self._lock:
            if not ws or ws['uuid'] != chk['workspace']['uuid'] or self._tokens.get((package, node)) != ent:
                return {'ok': False, 'error': '提交确认已使用或更新，请重新检查'}
            del self._tokens[(package, node)]
        payload = {
            'name': package, 'node': node,
            'workspace': {'uuid': ws.get('uuid'), 'identifier': ws.get('identifier'),
                          'nickname': ws.get('nickname'), 'remoteDir': ws.get('remoteDir')},
            'cpuCores': need.get('cpu') or 0,
            'gpuIds': [0] if need.get('gpu') else [],
            'approvedPids': guard['approved'],
            'startArg': need['arg'],
            'preArg': '',
        }
        env = {'HF_WS_PAYLOAD_B64': workspace._b64_json(payload)}
        try:
            d = ps_bridge.run_ps('ws_submit', timeout=360, extra_env=env)
        except Exception as e:
            self.invalidate_all()
            return {'ok': False, 'error': '工作空间任务提交失败：' + str(e)[:300]}
        self.invalidate_all()
        return {'ok': True, 'mock': False, 'code': 0, 'taskUuid': d.get('taskUuid'),
                'taskDir': d.get('taskDir'), 'pid': d.get('pid'), 'out': d.get('out') or '',
                'message': '任务已提交到个人工作空间（元数据 .atomflow-task.json 已写入）'}


# --------------------------------------------------------------------------
# 工厂（按 settings mock 开关切换单例）
# --------------------------------------------------------------------------

_services = {}


def get_service():
    s = load_settings()
    mock = bool(s.get('mock'))
    with _LOCK:
        if mock:
            if 'mock' not in _services:
                _services['mock'] = MockService()
            return _services['mock']
        if 'live' not in _services:
            _services['live'] = LiveService()
        return _services['live']
