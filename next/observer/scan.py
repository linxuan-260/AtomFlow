"""Runs under python3 -I -B on Linux. No project imports and no metadata writes."""
import json
import os
import re
import stat
import sys
from contextlib import ExitStack, contextmanager


@contextmanager
def directory(parent, name):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def read(parent, name, limit=262144):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('not regular')
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('too large')
        return data.decode('utf-8-sig')


def scan(root, uid, identifier):
    if not root.startswith('/') or '..' in root.split('/') or not uid or not identifier:
        raise ValueError('invalid binding')
    rows, seen = [], set()
    skipped = 0
    with ExitStack() as stack:
        parent = stack.enter_context(directory(None, '/'))
        for part in root.split('/') + ['AtomFlow']:
            if part:
                parent = stack.enter_context(directory(parent, part))
        with directory(parent, '.atomflow') as meta:
            profile = json.loads(read(meta, 'profile.json'))
        if (profile.get('schema') != 'atomflow.workspace.v1' or profile.get('uuid') != uid
                or profile.get('identifier') != identifier):
            raise ValueError('workspace mismatch')
        with directory(parent, 'runs') as runs:
            for name in sorted(os.listdir(runs)):
                try:
                    with directory(runs, name) as folder:
                        item = json.loads(read(folder, '.atomflow-task.json'))
                        if (item['schema'] != 'atomflow.task.v1' or item['ownerUuid'] != uid
                                or not re.fullmatch(r'[0-9A-Fa-f-]{16,64}', item['taskUuid'])
                                or item['taskUuid'] in seen):
                            raise ValueError('unrecognized record')
                        for key in ('taskName', 'node'):
                            if not isinstance(item[key], str) or not item[key]:
                                raise ValueError('invalid field')
                        try:
                            code = int(read(folder, '.atomflow-exit', 128).split()[0])
                        except FileNotFoundError:
                            code = None
                        row = {k: item.get(k) for k in ('taskName', 'node', 'taskUuid', 'pid',
                               'processStartTime', 'submitTime', 'exitCode')}
                        row.update(directory=name, observedExit=code)
                        rows.append(row)
                        seen.add(item['taskUuid'])
                except (ValueError, TypeError, OSError, IndexError, KeyError, RecursionError):
                    skipped += 1
    return dict(owner=uid, rows=rows, skipped=skipped)


if __name__ == '__main__':
    print(json.dumps(scan(*sys.argv[1:]), ensure_ascii=True))
