# -*- coding: utf-8 -*-
"""远端工作空间操作脚本（在 admin 上通过 python3 运行；与 workspace_fs.py 拼接后执行）。
用法: python3 - <mode> <payload_base64>
输出: @@WSBEGIN<json>@@WEND
模式: home | browse | init | list_tasks | prepare_submit | extract_package | finalize_submit
"""
import sys, os, json, base64, time

try:
    import workspace_fs as wf
except Exception:
    import types
    wf = types.SimpleNamespace(**globals())


def _main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    payload = {}
    if len(sys.argv) > 2 and sys.argv[2]:
        try:
            payload = json.loads(base64.b64decode(sys.argv[2]).decode('utf-8'))
        except Exception as e:
            return {'ok': False, 'error': '参数解析失败: %s' % e}
    raw_home = os.environ.get('HOME') or ''
    home = os.path.realpath(raw_home) if (raw_home and os.path.isdir(raw_home)) else ''
    if not home:
        return {'ok': False, 'error': '无法确定共享账户家目录'}
    roots = [home]
    # 由服务器配置的项目根目录派生共享数据根目录（例如 /data/shared/<account>/<member>/<project> → /data/shared/<account>），
    # 用于支持选择/新建 /data/shared/<account>/<member> 这类个人科研目录；共享根目录本身仍禁止设为个人工作空间。
    base = str(payload.get('configuredBase') or '')
    if base and os.path.isabs(base):
        bn = os.path.normpath(base)
        if not (bn == home or bn.startswith(home.rstrip('/') + '/')):
            cand = os.path.dirname(os.path.dirname(bn))
            parts = [x for x in cand.split('/') if x]
            bad = ('/', '/home', '/data/shared', '/mnt', '/media', '/opt', '/srv', '/data', '/tmp', '/var')
            if cand and cand not in bad and len(parts) >= 3 and os.path.isdir(cand) and bn.startswith(os.path.realpath(cand).rstrip('/') + '/'):
                cr = os.path.realpath(cand)
                if cr not in roots:
                    roots.append(cr)
    if mode == 'home':
        return {'ok': True, 'home': home, 'roots': roots}
    if mode == 'browse':
        r = wf.browse(roots, payload.get('path') or None)
        r['home'] = home
        return r
    if mode == 'init':
        return wf.init_workspace(roots, payload.get('personalDir') or '',
                                 payload.get('nickname') or '', payload.get('identifier') or '',
                                 relink=bool(payload.get('relink')), uid=payload.get('uuid') or None)
    if mode == 'list_tasks':
        ws_root = payload.get('wsRoot') or payload.get('personalDir') or ''
        owner = payload.get('ownerUuid') or ''
        tasks = wf.list_tasks(ws_root, owner or None, payload.get('taskName'))
        return {'ok': True, 'tasks': tasks, 'now': time.time()}
    if mode == 'prepare_submit':
        return wf.prepare_submit(payload.get('personalDir') or '', payload)
    if mode == 'extract_package':
        return wf.extract_package(payload.get('personalDir') or '', payload.get('ownerUuid') or '',
                                  payload.get('taskDir') or '')
    if mode == 'finalize_submit':
        return wf.finalize_submit(payload.get('personalDir') or '', payload.get('ownerUuid') or '',
                                  payload.get('taskDir') or '', payload.get('pid') or '',
                                  payload.get('processStartTime') or '', payload.get('cwd') or '',
                                  payload.get('status') or 'running')
    return {'ok': False, 'error': '未知工作空间操作: ' + str(mode)}


try:
    _out = _main()
except Exception as _e:
    _out = {'ok': False, 'error': str(_e)}
print('@@WSBEGIN' + json.dumps(_out, ensure_ascii=True) + '@@WEND')
