"""Remote Linux entry. Loaded on stdin after scan.py's directory helpers."""
import hashlib
import subprocess
import shutil
import base64


def identity(pid):
    with open('/proc/%d/stat' % pid) as f:
        fields = f.read().rsplit(')',1)[1].split()
    return None if fields[0] == 'Z' else fields[19]


def capacity(cpu, gpu):
    if shutil.which('sbatch') or shutil.which('squeue') or os.environ.get('SLURM_JOB_ID'):
        raise ValueError('scheduler')
    if cpu < 1 or cpu > len(os.sched_getaffinity(0)) or os.getloadavg()[0] + cpu > len(os.sched_getaffinity(0)) + 1:
        raise ValueError('cpu')
    if not gpu:
        return ''
    if gpu < 0 or 'CUDA_VISIBLE_DEVICES' in os.environ:
        raise ValueError('gpu')
    cards = subprocess.check_output(['nvidia-smi','--query-gpu=uuid,memory.used,utilization.gpu',
        '--format=csv,noheader,nounits'],timeout=5).decode().splitlines()
    active = subprocess.check_output(['nvidia-smi','--query-compute-apps=gpu_uuid',
        '--format=csv,noheader,nounits'],timeout=5).decode().splitlines()
    idle = []
    for card in cards:
        uid,used,busy = map(str.strip,card.split(','))
        if uid not in active and int(used) <= 128 and int(busy) == 0:
            idle.append(uid)
    if len(idle) < gpu:
        raise ValueError('gpu')
    return ','.join(idle[:gpu])


def unpack(payload):
    seen = set()
    for name,encoded in payload:
        if (not name or any(p in ('','.','..') for p in name.split('/'))
                or '\\' in name or name in seen):
            raise ValueError('path')
        seen.add(name)
        parent = os.path.dirname(name)
        if parent:
            os.makedirs(parent,exist_ok=True)
        with open(name,'xb') as f:
            f.write(base64.b64decode(encoded,validate=True))
    if not seen:
        raise ValueError('empty')


SUPERVISOR = """
import os,subprocess,sys
try:
    status=subprocess.call(sys.argv[1:])
except OSError as e:
    print(e,file=sys.stderr)
    status=127
with open('../exit.tmp','x') as f:
    f.write(str(status))
os.replace('../exit.tmp','../exit')
"""


def observe(fd):
    try:
        return {'exit':int(read(fd,'exit',128))}
    except FileNotFoundError:
        pass
    try:
        pid,start = json.loads(read(fd,'pid',256))
        if start and identity(pid) == start:
            return {'running':True}
    except (OSError,ValueError):
        pass
    return {}


def operate(req):
    w = req['workspace']
    key = req['key']
    action = req['action']
    if not re.fullmatch('[a-f0-9]{32}',key) or not w['root'].startswith('/') or '..' in w['root'].split('/'):
        raise ValueError('invalid')
    os.umask(0o077)
    with ExitStack() as stack:
        def descend(fd,part):
            return stack.enter_context(directory(fd,part))
        parent = descend(None,'/')
        for part in w['root'].split('/')+['AtomFlow']:
            if part:
                parent = descend(parent,part)
        profile = json.loads(read(descend(parent,'.atomflow'),'profile.json'))
        if (profile.get('schema')!='atomflow.workspace.v1' or profile.get('uuid')!=w['uuid']
                or profile.get('identifier')!=w['identifier']):
            raise ValueError('owner')
        name = 'm5-'+key
        if action == 'prepare':
            capacity(req['cpu'],req['gpu'])
            os.mkdir(name,0o700,dir_fd=parent)
            return {'ready':True}
        fd = descend(parent,name)
        if action == 'gpu':
            return gpu_report()
        if action == 'details':
            return details(fd)
        if action == 'files':
            return listing(fd)
        if action == 'status':
            return observe(fd)
        if action != 'launch':
            raise ValueError('action')
        raw = read(fd,'input.json',25*1024*1024)
        if hashlib.sha256(raw.encode()).hexdigest()!=req['hash']:
            raise ValueError('digest')
        data = json.loads(raw)
        os.fchdir(fd)
        os.mkdir('work',0o700)
        os.chdir('work')
        unpack(data['files'])
        env = dict(os.environ)
        try:
            env['CUDA_VISIBLE_DEVICES'] = capacity(data['cpu'],data['gpu'])
        except (ValueError,OSError,subprocess.SubprocessError):
            return {'rejected':True}
        env['OMP_NUM_THREADS'] = str(data['cpu'])
        with open('../output.log','xb') as log:
            process = subprocess.Popen([sys.executable,'-I','-B','-c',SUPERVISOR]+data['argv'],
                env=env, stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
        with open('../pid','x') as f:
            json.dump([process.pid,identity(process.pid)],f)
        return observe(fd)
