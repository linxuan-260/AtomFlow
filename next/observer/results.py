"""Read-only M6 actions appended to the isolated Linux worker."""
import os
import shutil
import stat
import subprocess


def sample(fd, name, tail=True):
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(handle,'rb') as stream:
            meta = os.fstat(handle)
            if not stat.S_ISREG(meta.st_mode):
                return ''
            if tail and meta.st_size > 32768:
                stream.seek(meta.st_size - 32768)
            return stream.read(32768).decode('utf8','replace')
    except OSError:
        return ''


def details(fd):
    result = observe(fd)
    result['log'] = sample(fd,'output.log')
    with directory(fd,'work') as work:
        result['signals'] = {name:sample(work,name,tail) for name,tail in (
            ('run.in',False),('INCAR',False),('OSZICAR',True),('nep.in',False),('loss.out',True))
            if regular_at(work,name)}
    return result


def regular_at(fd,name):
    try:
        return stat.S_ISREG(os.stat(name,dir_fd=fd,follow_symlinks=False).st_mode)
    except OSError:
        return False


def listing(fd, prefix='', depth=0, items=None):
    if items is None:
        items = []
    if depth > 24:
        raise ValueError('depth')
    for name in sorted(os.listdir(fd)):
        if len(items) >= 4096:
            raise ValueError('too many entries')
        entry = os.stat(name, dir_fd=fd,follow_symlinks=False)
        path = prefix+name
        if stat.S_ISDIR(entry.st_mode):
            items.append([path,'D',0])
            with directory(fd,name) as sub:
                listing(sub,path+'/',depth+1,items)
        elif stat.S_ISREG(entry.st_mode):
            items.append([path,'F',entry.st_size])
        else:
            items.append([path,'skip',0])
    return {'items':items}


def gpu_report():
    """Only inspect driver output, PATH and library locations. No CUDA workload."""
    def query(argv):
        try:
            return subprocess.check_output(argv,stderr=subprocess.DEVNULL,timeout=5).decode(
                'utf8','replace').strip()[:1048576]
        except (OSError,subprocess.SubprocessError):
            return ''
    cards = query(['nvidia-smi','--query-gpu=name,driver_version,utilization.gpu,memory.used,memory.total',
                   '--format=csv,noheader'])
    cache = query(['ldconfig','-p']) if shutil.which('ldconfig') else ''
    paths = [p for p in os.getenv('LD_LIBRARY_PATH','').split(os.pathsep) if os.path.isabs(p)]
    libs = []
    for p in paths:
        f = os.path.join(p,'libcusolver.so.10')
        if os.path.isfile(f) and os.access(f,os.R_OK):
            libs.append(f)
    libs.extend(line.split('=>')[-1].strip() for line in cache.splitlines()
                if line.strip().startswith('libcusolver.so.10 '))
    return dict(cards=cards[:8192],libs=libs,programs={k:shutil.which(k) for k in ('gpumd','nep','vasp_std')})
