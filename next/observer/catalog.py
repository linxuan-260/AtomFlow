"""Read-only projection of local Beta 4 files. No legacy initializers or secrets."""
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import re


def read_json(path: Path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('配置文件缺失、过大或为链接')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def valid(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError('配置字段格式异常')
    return value


def absolute(value):
    if not isinstance(value, str) or not value.startswith('/') or '..' in value.split('/') or any(
            ord(ch) < 32 for ch in value):
        raise ValueError('需要远端绝对目录')
    return str(PurePosixPath(value))


@dataclass(frozen=True)
class Host:
    host: str
    user: str
    port: int

    @classmethod
    def parse(cls, data):
        port = data.get('port', 22)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('端口无效')
        return cls(valid(data['host'], r'[a-zA-Z0-9:.][a-zA-Z0-9.:-]{0,254}'),
                   valid(data['user'], r'[a-zA-Z0-9_.@-]{1,128}'), port)


@dataclass(frozen=True)
class Profile:
    id: str
    endpoint: Host
    jump: Host | None
    nodes: tuple[str, ...]
    remember: bool
    auto: bool

    @classmethod
    def parse(cls, data):
        pid = valid(data['id'], r'[a-zA-Z0-9][a-zA-Z0-9_-]{1,31}')
        endpoint = Host.parse(data)
        jump = data.get('jump') or {}
        if type(jump.get('enabled', False)) is not bool:
            raise ValueError('跳板配置异常')
        relay = Host.parse(jump) if jump.get('enabled') else None
        nodes = data.get('nodes', [])
        if not isinstance(nodes, list) or len(nodes) > 128:
            raise ValueError('节点列表异常')
        blocked = {'admin', endpoint.host.lower(), 'localhost'}
        if relay:
            blocked.add(relay.host.lower())
        safe = tuple(dict.fromkeys(valid(n, r'[A-Za-z0-9][A-Za-z0-9._-]{0,31}') for n in nodes))
        return cls(pid, endpoint, relay, tuple(n for n in safe if n.lower() not in blocked),
                   data.get('rememberPassword') is True, data.get('autoLogin') is True)


@dataclass(frozen=True)
class Binding:
    uuid: str
    identifier: str
    root: str


def profiles(home):
    raw = read_json(home / 'servers.json')
    result = [Profile.parse(item) for item in raw['servers']]
    if len({p.id.lower() for p in result}) != len(result):
        raise ValueError('重复服务器 ID')
    return result


def binding(home, profile):
    path = home / 'servers' / profile.id / 'workspaces.json'
    if not path.exists():
        return None
    raw = read_json(path)
    uid = raw.get('activeUuid')
    if not uid:
        return None
    matches = [w for w in raw['workspaces'] if w.get('uuid') == uid]
    if len(matches) != 1:
        raise ValueError('工作空间绑定不唯一')
    item = matches[0]
    return Binding(valid(uid, r'[0-9a-fA-F-]{16,64}'),
                   valid(item['identifier'], r'[A-Za-z][A-Za-z0-9_.-]{1,31}'),
                   absolute(item['remoteDir']))


def legacy(path):
    """Local tasks.json has no reliable owner. Do not assign it to a profile."""
    data = read_json(path)
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValueError('旧任务格式不支持')
    rows = []
    skipped = 0
    for record in data:
        try:
            rows.append((valid(record['name'], r'[^\x00-\x1f]{1,256}'),
                         valid(record['node'], r'[A-Za-z0-9_.-]+'),
                         absolute(record['dir']), str(record.get('time', '')),
                         str(record.get('pid', ''))))
        except (ValueError, TypeError, KeyError):
            skipped += 1
    return rows, skipped
