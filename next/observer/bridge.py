"""Fixed read operations over a short-lived, profile-bound Beta 4 bridge."""
import base64
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import subprocess
import sys

from .catalog import Profile, absolute, binding, profiles, valid

HERE = Path(__file__).resolve().parent
PACKED = getattr(sys, 'frozen', False)
if not PACKED:
    sys.path.insert(0, str(HERE.parents[1] / 'webui/backend'))
from .meters import parse as parse_monitor


def endpoint(home, pid, host, prefix):
    directory = home / 'servers' / pid
    fp = directory / ('jump_fingerprint.txt' if prefix else 'hostfingerprint.txt')
    cred = directory / (prefix + 'cred.xml')
    if not cred.is_file() or cred.is_symlink() or not fp.is_file() or fp.is_symlink():
        raise ValueError('缺少已保存凭据或指纹，请在服务器管理中核对并保存')
    fingerprint = valid(fp.read_text(encoding='utf-8-sig').strip(), r'(?:[0-9a-fA-F]{2}:){31}[0-9a-fA-F]{2}')
    return dict(asdict(host), fingerprint=fingerprint)


@dataclass(frozen=True)
class ReadSession:
    profile: Profile
    home: Path
    install: Path

    def request(self, op, path=''):
        if op not in ('list', 'monitor', 'ssh', 'history'):
            raise ValueError('只允许只读查询')
        p = self.profile
        if p not in profiles(self.home) or not p.remember:
            raise ValueError('配置已变化或未保存密码，请重新选择服务器')
        directory = self.home / 'servers' / p.id
        if directory.resolve() != self.home.resolve() / 'servers' / p.id:
            raise ValueError('不支持重定向的凭据目录')
        assembly = self.install / 'runtime/ssh/Posh-SSH/4.0.0/Assembly'
        if not (assembly / 'Renci.SshNet.dll').is_file():
            raise ValueError('缺少随附的 SSH 组件，请完整解压程序目录')
        req = dict(op=op, credDir=str(directory),
                   endpoint=endpoint(self.home, p.id, p.endpoint, ''),
                   jump=endpoint(self.home, p.id, p.jump, 'jump_') if p.jump else None)
        if op == 'history':
            workspace = binding(self.home, p)
            if workspace is None:
                raise ValueError('该服务器没有已绑定的个人工作空间')
            req['workspace'] = asdict(workspace)
        elif op == 'list':
            req['path'] = absolute(path)
        else:
            req['nodes'] = p.nodes
        return req

    def query(self, op, path=''):
        req = self.request(op, path)
        raw = invoke(req)
        if req != self.request(op, path):
            raise ValueError('查询期间配置已变化，已丢弃响应')
        if op == 'history':
            data = json.loads(raw)
            if data.get('owner') != req['workspace']['uuid']:
                raise ValueError('工作空间不匹配')
            return data
        if op == 'list':
            entries = []
            for line in raw.split('\n'):
                if not line:
                    continue
                kind, size, timestamp, name = line.split('|', 3)
                if kind == 'S':
                    raise ValueError('请选择目录')
                if kind in ('F', 'D'):
                    entries.append((kind, name, int(size), timestamp))
            return sorted(entries)
        return parse_monitor(raw)


def invoke(request):
    if os.name != 'nt' or not PACKED:
        raise RuntimeError('真实查询仅在独立 Windows 测试包内启用')
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    args = [str(shell), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned', '-File', str(HERE / 'query.ps1')]
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("HF_") and k.upper() != "PSMODULEPATH"}
    env['ATOMFLOW_RUNTIME'] = str(Path(sys.executable).resolve().parent)
    try:
        result = subprocess.run(args, input=(json.dumps(request) + '\n').encode('ascii'),
                                capture_output=True, timeout=1800 if request['op']=='download' else 65, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError('读取超时，没有提交任务') from None
    if result.returncode or not result.stdout.startswith(b'M2|'):
        raise RuntimeError('读取失败。请核对 Windows 脚本策略、指纹、凭据、目录和网络')
    return base64.b64decode(result.stdout[3:].strip(), validate=True).decode('utf-8')
