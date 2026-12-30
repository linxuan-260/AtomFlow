"""Offline adapters. No user commands are executed."""
import json
from pathlib import Path
import sqlite3
from stat import S_ISREG, S_ISDIR

from .core import Observation, PackageSnapshot, RunRecord, TaskSpec, UNKNOWN


def snapshot_folder(root: Path, limit=16 * 1024 * 1024) -> PackageSnapshot:
    """Bounded snapshot of a trusted local folder, excluding no files silently."""
    files = []
    stack = [root]
    count = 0
    while stack:
        path = stack.pop()
        info = path.lstat()
        if path.is_symlink() or getattr(info,'st_file_attributes',0) & 1024:
            raise ValueError("Links not supported")
        if S_ISDIR(info.st_mode):
            for child in path.iterdir():
                count += 1
                if count > 1000:
                    raise ValueError("Too many entries")
                stack.append(child)
            continue
        if path == root or not S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Unsupported entry or too large")
        with path.open('rb') as src:
            data = src.read(limit + 1)
        limit -= len(data)
        if limit < 0:
            raise ValueError("Demo snapshot too large")
        files.append((path.relative_to(root).as_posix(), data))
    files.sort()
    return PackageSnapshot(tuple(files))


class SqliteJournal:
    """Use :memory: or a dedicated new database. Never opens Beta 4 files."""
    def __init__(self, path=':memory:'):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS runs_v1 (
            request_id TEXT PRIMARY KEY, profile TEXT, workspace TEXT, task_id TEXT UNIQUE,
            target TEXT, spec TEXT, digest TEXT, state TEXT, exit_code INTEGER)""")

    def ids(self, scope):
        rows = self.db.execute("""SELECT request_id FROM runs_v1
            WHERE profile=? AND workspace=? ORDER BY rowid""", (scope.profile, scope.workspace))
        return [row[0] for row in rows]

    def claim(self, run):
        spec = json.dumps(dict(name=run.spec.name, argv=run.spec.argv,
                               cpu=run.spec.cpu, gpu=run.spec.gpu))
        with self.db:
            self.db.execute('INSERT INTO runs_v1 VALUES(?,?,?,?,?,?,?,?,?)',
                            (run.request_id, run.scope.profile, run.scope.workspace, run.task_id,
                             run.target, spec, run.digest, UNKNOWN.state, None))

    def read(self, scope, request_id):
        row = self.db.execute("""SELECT task_id,target,spec,digest,state,exit_code FROM runs_v1
            WHERE request_id=? AND profile=? AND workspace=?""",
            (request_id, scope.profile, scope.workspace)).fetchone()
        if row is None:
            raise KeyError(request_id)
        task_id, target, spec, digest, state, code = row
        fields = json.loads(spec)
        fields['argv'] = tuple(fields['argv'])
        run = RunRecord(scope, request_id, task_id, target, TaskSpec(**fields), digest)
        return run, Observation(state, code)

    def record(self, run, observation):
        with self.db:
            self.db.execute("""UPDATE runs_v1 SET state=?, exit_code=?
                WHERE request_id=? AND profile=? AND workspace=? AND task_id=?
                AND state NOT IN ('completed','failed','rejected')""",
                (observation.state, observation.exit_code, run.request_id,
                 run.scope.profile, run.scope.workspace, run.task_id))
        return self.read(run.scope, run.request_id)[1]

    def close(self):
        self.db.close()


class FakeExecutor:
    """Represents a separate server that outlives client sessions."""
    def __init__(self):
        self.jobs = {}
        self.starts = 0
        self.lose_reply = False

    def start(self, run, snapshot):
        if run.digest != snapshot.digest:
            raise ValueError("Unexpected content")
        if run not in self.jobs:
            self.starts += 1
            self.jobs[run] = (Observation('running'), b'')
        if self.lose_reply:
            raise TimeoutError()
        return self.inspect(run)

    def inspect(self, run):
        return self.jobs.get(run, (UNKNOWN, b''))[0]

    def finish(self, run, output: bytes, code=0):
        if self.inspect(run).state != 'running':
            raise ValueError("No running task")
        self.jobs[run] = (Observation('failed' if code else 'completed', code), output)

    def result(self, run):
        return self.jobs[run][1]
