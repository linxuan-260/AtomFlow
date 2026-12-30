"""Pinned, explicit direct-SSH execution. Never retry an ambiguous launch."""
import base64
import hashlib
import json
from pathlib import Path
import tempfile
from atomflow.core import Scope, Observation, UNKNOWN
from observer.bridge import invoke


def validate(package):
    for path,_ in package.files:
        for part in path.lower().split('/'):
            if (part.startswith('.') or part.endswith(('.pem','.key','.pfx','.p12','.ppk','.kdbx'))
                    or part in ('cred.xml','jump_cred.xml','servers.json','credentials','config.json',
                                'id_rsa','id_ed25519','id_dsa','id_ecdsa','passwords.txt')):
                raise ValueError('目录包含隐藏文件或敏感文件，请单独准备计算输入')


def encode(run,package):
    validate(package)
    if package.digest != run.digest:
        raise ValueError('输入已变化')
    return json.dumps(dict(cpu=run.spec.cpu,gpu=run.spec.gpu,argv=run.spec.argv,
        files=[(name,base64.b64encode(content).decode()) for name,content in package.files]),
        separators=(',',':')).encode()


class Dispatch:
    def __init__(self, reader):
        self.reader = reader
        self.bound = reader.request('history')
        self.workspace = self.bound['workspace']
        identity = hashlib.sha256(json.dumps(self.bound,sort_keys=True).encode()).hexdigest()
        self.scope = Scope(identity,self.workspace['uuid'])

    def call(self, run, action, **extra):
        if (run.scope != self.scope or run.target not in self.reader.profile.nodes
                or self.bound != self.reader.request('history')):
            raise ValueError('配置或目标已变化')
        req = dict(self.bound,op='dispatch',node=run.target)
        req['job'] = dict(workspace=self.workspace,action=action,key=run.task_id,
                          cpu=run.spec.cpu,gpu=run.spec.gpu)
        req['job'].update(extra)
        if action == 'launch':
            req['local'] = req['job'].pop('local')
        raw = invoke(req)
        lines = [line[4:] for line in raw.splitlines() if line.startswith('AF5|')]
        if len(lines)!=1:
            raise ConnectionError()
        return json.loads(lines[0])

    @staticmethod
    def observation(data):
        if data.get('rejected') is True:
            return Observation('rejected')
        if type(data.get('exit')) is int:
            code = data['exit']
            return Observation('failed' if code else 'completed',code)
        return Observation('running') if data.get('running') is True else UNKNOWN

    def start(self,run,package):
        data = encode(run,package)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'input.json'
            path.write_bytes(data)
            # A prepare call cannot launch a process. A lost launch reply is different.
            try:
                if not self.call(run,'prepare').get('ready'):
                    return Observation('rejected')
            except (ValueError,OSError,RuntimeError):
                return Observation('rejected')
            return self.observation(self.call(run,'launch',local=str(path),
                hash=hashlib.sha256(data).hexdigest()))

    def inspect(self,run):
        return self.observation(self.call(run,'status'))

    def result(self,run):
        raise NotImplementedError('通过远程目录查看 output.log')


def confirm_once(session, journal, intent, package):
    """Serialize duplicate checks until claim commits, before any network I/O."""
    session.journal = journal
    journal.db.execute('BEGIN IMMEDIATE')
    try:
        if any(r.digest == intent.digest and r.target == intent.target
               and r.spec.argv == intent.spec.argv and not o.terminal
               for r,o in session.history()):
            return None
        return session.confirm(intent,package)
    finally:
        if journal.db.in_transaction:
            journal.db.rollback()
