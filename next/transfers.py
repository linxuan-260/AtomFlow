import re
import shutil
import tempfile
from pathlib import Path
from observer.bridge import invoke


def safe(name):
    if not isinstance(name,str) or len(name)>2048:
        raise ValueError('文件名异常')
    for part in name.split('/'):
        if (not part or part.endswith((' ','.')) or len(part)>255
                or re.search(r'[<>:"\\|?*\x00-\x1f]',part)
                or re.fullmatch(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]',
                                part.split('.')[0].rstrip(),re.I)):
            raise ValueError('含 Windows 不支持的路径，请单独选择文件')
    return name


def select(items, choice):
    selected = []
    seen = set()
    for name,kind,size in items:
        if kind=='skip' or (choice and name!=choice and not name.startswith(choice+'/')):
            continue
        key = safe(name).casefold()
        if key in seen or kind not in ('D','F') or type(size)!=int or size<0:
            raise ValueError('文件清单存在冲突')
        seen.add(key)
        selected.append((name,kind,size))
    if not selected:
        raise ValueError('未选中可下载文件')
    return selected


def download(remote,run,items,choice,parent,notify):
    selected = select(items,choice)
    current = select(remote.call(run,'files')['items'],choice)
    if current!=selected:
        raise ValueError('目录或大小有变化，请刷新文件清单')
    if sum(i[2] for i in selected)>shutil.disk_usage(parent).free:
        raise ValueError('磁盘空间不足')
    dest = Path(tempfile.mkdtemp(prefix='AtomFlow-'+run.task_id[:8]+'-',dir=parent))
    try:
        for i,(name,kind,size) in enumerate(selected,1):
            notify(f'下载 {i}/{len(selected)} · {name}')
            path = dest/name
            if kind=='D':
                path.mkdir(parents=True,exist_ok=True)
                continue
            path.parent.mkdir(parents=True,exist_ok=True)
            req = remote.reader.request('history')
            if req!=remote.bound or run.scope!=remote.scope:
                raise ValueError('服务器配置发生变化')
            result = invoke(dict(req,op='download',relative=name,key=run.task_id,local=str(path)))
            if result!='downloaded' or path.stat().st_size!=size:
                raise ValueError('文件大小不一致，请刷新后重试')
        return dest
    except Exception:
        shutil.rmtree(dest,ignore_errors=True)
        raise
