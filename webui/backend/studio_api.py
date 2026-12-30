"""Desktop adapter for the M5 journal and explicit plugin approvals."""
import base64
from contextlib import closing
from pathlib import Path
import shlex
import sys
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Request, HTTPException

import auth
import profiles
from atomflow.adapters import SqliteJournal
from atomflow.core import PackageSnapshot, Session
from dispatch import Dispatch, confirm_once, validate
from observer.bridge import ReadSession
from observer.catalog import Profile
from plugins import builtins, parse_recipe, plan
from progress import progress
from transfers import download, select

router = APIRouter()
approvals = {}
lock = Lock()


def recipe(r):
    return dict(id=r.id, required=r.required, command=shlex.join(r.defaults.argv),
                cpu=r.defaults.cpu,gpu=r.defaults.gpu,note=r.note)


def connect(pid):
    manager = auth.get_auth()
    active = profiles.active_profile()
    if (not manager.logged_in or manager.offline or manager.is_mock() or not active
            or pid != active['id'] or pid != manager.profile_id):
        raise HTTPException(403,'会话已变更，请重新进入任务中心')
    return Dispatch(ReadSession(Profile.parse(active),profiles.DATA_HOME,Path(sys.executable).parent))


def package(entries):
    if not isinstance(entries,list) or not 1 <= len(entries) <= 1000:
        raise ValueError()
    files = []
    limit = 16*1024*1024
    for entry in entries:
        data = base64.b64decode(entry['data'],validate=True)
        limit -= len(data)
        if limit < 0 or not all(x.isprintable() for x in entry['name']):
            raise ValueError()
        files.append((entry['name'],data))
    result = PackageSnapshot(tuple(files))
    validate(result)
    return result


def rows(session):
    return [dict(key=r.request_id,id=r.task_id,node=r.target,name=r.spec.name,
                 cpu=r.spec.cpu,gpu=r.spec.gpu,state=o.state,code=o.exit_code)
            for r,o in reversed(session.history())]


def execute(action,b):
    pid = b['profile']
    remote = connect(pid)
    if action != 'home' and b.get('scope')!=remote.scope.profile:
        raise HTTPException(409,'工作空间已切换，请重新进入任务中心')
    with closing(SqliteJournal(profiles.DATA_HOME/'m5-runs.sqlite')) as db:
        session = Session(remote.scope,db,remote,monotonic)
        if action=='home':
            return dict(scope=remote.scope.profile,rows=rows(session),nodes=remote.reader.profile.nodes,
                        workspace=remote.workspace['identifier'],recipes=list(map(recipe,builtins())))
        if action=='recipe':
            return recipe(parse_recipe(b['custom'].encode()))
        if action=='preview':
            snap = package(b['files'])
            custom = b.get('custom')
            available = {r.id:r for r in builtins()}
            if custom:
                item = parse_recipe(custom.encode())
                if item.id in available:
                    raise ValueError()
                available[item.id] = item
            r = available.get(b['recipe'])
            if r is None and b['recipe']!='manual':
                raise ValueError()
            if b['node'] not in remote.reader.profile.nodes:
                raise ValueError()
            if type(b['cpu']) is not int or type(b['gpu']) is not int:
                raise ValueError()
            spec = plan(r,dict(snap.files),
                        b['name'],b['command'],b['cpu'],b['gpu'])
            intent = session.prepare(b['node'],spec,snap)
            with lock:
                approvals.clear()
                approvals[intent.request_id] = (session,intent)
            return dict(token=intent.request_id,digest=intent.digest,command=shlex.join(spec.argv))
        if action=='submit':
            with lock:
                pending = approvals.pop(b['token'],None)
            if not pending or pending[1].scope!=remote.scope or b.get('confirm') is not True:
                raise HTTPException(409,'确认已失效，请重新预览')
            old,intent = pending
            snap = package(b['files'])
            if intent.digest!=snap.digest or monotonic()>=intent.expires:
                raise HTTPException(409,'输入已变化或确认超时，请重新预览')
            obs = confirm_once(old,db,intent,snap)
            if not obs:
                raise HTTPException(409,'已有相同任务正在运行或等待核实，已阻止重复提交')
            return dict(state=obs.state,rows=rows(session))
        run,_ = db.read(remote.scope,b['key'])
        if action=='details':
            info = remote.call(run,'details')
            db.record(run,remote.observation(info))
            return dict(log=info['log'],progress=progress(info),rows=rows(session))
        if action=='gpu':
            return remote.call(run,'gpu')
        if action=='files':
            return remote.call(run,'files')
        if action=='download':
            items = remote.call(run,'files')['items']
            chosen = b['choice']
            batch = select(items,chosen)
            if [list(x) for x in batch]!=b['expected']:
                raise HTTPException(409,'目录已变化，请刷新后再试')
            target = Path.home()/'Downloads/AtomFlow'
            target.mkdir(parents=True,exist_ok=True)
            path = download(remote,run,items,chosen,target,lambda msg:None)
            return dict(path=str(path))
        raise HTTPException(404,'不支持的操作')


@router.post('/api/studio/{action}')
def studio(action: str, body: dict, request: Request):
    origin = request.headers.get('origin')
    if (request.headers.get('x-atomflow-studio')!='1' or
            origin != 'http://'+request.headers.get('host','')):
        raise HTTPException(403,'请从本机 AtomFlow 窗口操作')
    if auth.get_auth().is_mock():
        if action=='home':
            return dict(scope='demo',rows=[],nodes=[],workspace='模拟模式',recipes=list(map(recipe,builtins())))
        raise HTTPException(403,'模拟模式不连接服务器')
    try:
        result = execute(action,body)
        if action not in ('submit','download') and connect(body['profile']).scope.profile!=body.get('scope',result.get('scope')):
            raise HTTPException(409,'工作空间已更改')
        return result
    except HTTPException:
        raise
    except Exception as exc:
        if type(exc) is ValueError and str(exc) and '\u4e00' <= str(exc)[0] <= '\u9fff':
            raise HTTPException(400,str(exc)) from None
        msg = '未确认，请核对任务记录，勿直接重提' if action=='submit' else '请核对输入、已保存的密码、指纹、工作空间和连接'
        raise HTTPException(400,msg) from None
