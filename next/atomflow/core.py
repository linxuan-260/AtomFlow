"""Generic submission use cases. All external effects go through two ports."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Protocol
from uuid import uuid4


@dataclass(frozen=True)
class Scope:
    profile: str
    workspace: str

    def __post_init__(self):
        if not self.profile or not self.workspace:
            raise ValueError("Missing identity")


@dataclass(frozen=True)
class TaskSpec:
    name: str
    argv: tuple[str, ...]
    cpu: int = 1
    gpu: int = 0

    def __post_init__(self):
        if not self.name or type(self.argv) is not tuple or not self.argv:
            raise ValueError("Missing command")
        if not all(type(a) is str and a and '\0' not in a for a in self.argv):
            raise ValueError("Invalid argument")
        if type(self.cpu) is not int or type(self.gpu) is not int or self.cpu < 1 or self.gpu < 0:
            raise ValueError("Invalid resources")


@dataclass(frozen=True)
class PackageSnapshot:
    files: tuple[tuple[str, bytes], ...]

    def __post_init__(self):
        if type(self.files) is not tuple or not self.files:
            raise ValueError("Empty snapshot")
        seen = set()
        for item in self.files:
            if type(item) is not tuple:
                raise ValueError("Mutable entry")
            name, data = item
            path = PurePosixPath(name)
            if (type(data) is not bytes or not path.parts or path.is_absolute()
                    or '..' in path.parts or str(path) != name or name in seen
                    or any(c in name for c in ('\\', ':', '\0', '\r', '\n'))):
                raise ValueError("Invalid file entry")
            seen.add(name)

    @property
    def digest(self):
        h = sha256()
        for name, data in sorted(self.files):
            for part in (name.encode(), data):
                h.update(len(part).to_bytes(8, 'big'))
                h.update(part)
        return h.hexdigest()


@dataclass(frozen=True)
class SubmitIntent:
    request_id: str
    scope: Scope
    target: str
    spec: TaskSpec
    digest: str
    session: str
    expires: float


@dataclass(frozen=True)
class RunRecord:
    scope: Scope
    request_id: str
    task_id: str
    target: str
    spec: TaskSpec
    digest: str


@dataclass(frozen=True)
class Observation:
    state: str
    exit_code: int | None = None

    def __post_init__(self):
        if self.state in ('running', 'unconfirmed', 'rejected'):
            valid = self.exit_code is None
        else:
            valid = type(self.exit_code) is int and self.state == (
                'completed' if self.exit_code == 0 else 'failed')
        if not valid:
            raise ValueError("Inconsistent execution evidence")

    @property
    def terminal(self):
        return self.state in ('completed', 'failed', 'rejected')


UNKNOWN = Observation('unconfirmed')


class Journal(Protocol):
    def ids(self, scope: Scope) -> list[str]: ...
    def claim(self, run: RunRecord) -> None:
        """Atomically persist before dispatch. Reject duplicate request IDs."""

    def read(self, scope: Scope, request_id: str) -> tuple[RunRecord, Observation]: ...
    def record(self, run: RunRecord, observation: Observation) -> Observation: ...


class Executor(Protocol):
    def start(self, run: RunRecord, snapshot: PackageSnapshot) -> Observation: ...
    def inspect(self, run: RunRecord) -> Observation: ...
    def result(self, run: RunRecord) -> bytes: ...


class Session:
    """One instance per authenticated workspace. Reopening never restores approvals."""
    def __init__(self, scope: Scope, journal: Journal, executor: Executor, clock):
        self.scope, self.journal, self.executor = scope, journal, executor
        self.clock = clock
        self._session = uuid4().hex
        self._pending = {}

    def prepare(self, target: str, spec: TaskSpec, snapshot: PackageSnapshot) -> SubmitIntent:
        if not self._session or not target:
            raise ValueError("Inactive session or missing target")
        now = self.clock()
        self._pending = {k: v for k, v in self._pending.items() if v.expires > now}
        intent = SubmitIntent(uuid4().hex, self.scope, target, spec, snapshot.digest,
                              self._session, now + 180)
        self._pending[intent.request_id] = intent
        return intent

    def confirm(self, intent: SubmitIntent, snapshot: PackageSnapshot) -> Observation:
        expected = self._pending.pop(intent.request_id, None)
        if (not self._session or expected != intent or intent.scope != self.scope
                or self.clock() >= intent.expires or snapshot.digest != intent.digest):
            raise ValueError("Approval invalid. Prepare again.")
        run = RunRecord(self.scope, intent.request_id, uuid4().hex, intent.target,
                        intent.spec, intent.digest)
        self.journal.claim(run)
        try:
            obs = self.executor.start(run, snapshot)
        except (TimeoutError, ConnectionError):
            return UNKNOWN
        return self.journal.record(run, obs)

    def history(self):
        if not self._session:
            raise ValueError("Closed session")
        return [self._read(key) for key in self.journal.ids(self.scope)]

    def _read(self, request_id):
        if not self._session:
            raise ValueError("Closed session")
        return self.journal.read(self.scope, request_id)

    def reconcile(self, request_id: str) -> Observation:
        run, old = self._read(request_id)
        if old.terminal:
            return old
        try:
            obs = self.executor.inspect(run)
        except (TimeoutError, ConnectionError):
            obs = UNKNOWN
        return self.journal.record(run, obs)

    def collect(self, request_id: str) -> bytes:
        run, obs = self._read(request_id)
        if obs.state != 'completed':
            raise ValueError("Result not ready")
        return self.executor.result(run)

    def close(self):
        self._session = None
        self._pending.clear()
