import ast
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from atomflow import core
from atomflow.adapters import FakeExecutor, SqliteJournal, snapshot_folder


class CoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / 'run.sh'
        self.file.write_bytes(b'echo 1')
        self.bundle = snapshot_folder(self.root)
        self.scope = core.Scope('profile', 'workspace')
        self.spec = core.TaskSpec('job', ('bash', 'run.sh'))
        self.server = FakeExecutor()
        self.db = SqliteJournal()
        self.addCleanup(self.db.close)
        self.now = 0
        self.ui = core.Session(self.scope, self.db, self.server, lambda: self.now)

    def prepare(self):
        return self.ui.prepare('compute-a', self.spec, self.bundle)

    def test_no_plugin_shell(self):
        request = self.prepare()
        self.assertEqual(self.ui.confirm(request, self.bundle).state, 'running')
        with self.assertRaises(ValueError):
            self.ui.collect(request.request_id)
        [(run, _)] = self.ui.history()
        self.server.finish(run, b'1')
        self.ui.reconcile(request.request_id)
        self.assertEqual(self.ui.collect(request.request_id), b'1')

    def test_equal_length_content_change(self):
        req = self.prepare()
        self.file.write_bytes(b'echo 2')
        with self.assertRaises(ValueError):
            self.ui.confirm(req, snapshot_folder(self.root))
        self.assertEqual(self.server.starts, 0)

    def test_reject_changed_approval(self):
        for changes in [dict(target='other'), dict(spec=replace(self.spec, gpu=1)),
                        dict(spec=replace(self.spec, argv=('bash','other.sh')))]:
            with self.assertRaises(ValueError):
                self.ui.confirm(replace(self.prepare(), **changes), self.bundle)
        self.assertEqual(self.server.starts, 0)

    def test_expiry_and_session(self):
        req = self.prepare()
        self.now = 180
        with self.assertRaises(ValueError):
            self.ui.confirm(req, self.bundle)
        pending = self.prepare()
        self.ui.close()
        other = core.Session(self.scope, self.db, self.server, lambda: self.now)
        for ui in (self.ui, other):
            with self.assertRaises(ValueError):
                ui.confirm(pending, self.bundle)
        self.assertEqual(self.server.starts, 0)

    def test_lost_response_and_restart(self):
        path = self.root / 'state.sqlite'
        self.server.lose_reply = True
        with closing(SqliteJournal(path)) as db:
            first = core.Session(self.scope, db, self.server, lambda: 0)
            req = first.prepare('one', self.spec, self.bundle)
            self.assertEqual(first.confirm(req, self.bundle), core.UNKNOWN)
            with self.assertRaises(ValueError):
                first.confirm(req, self.bundle)
            first.close()
        with closing(SqliteJournal(path)) as db:
            second = core.Session(self.scope, db, self.server, lambda: 1)
            [(run, observation)] = second.history()
            self.assertEqual(observation, core.UNKNOWN)
            self.assertEqual(second.reconcile(run.request_id).state, 'running')
            self.assertEqual(self.server.starts, 1)
            with self.assertRaises(sqlite3.IntegrityError):
                db.claim(run)

    def test_crash_before_dispatch(self):
        with patch.object(self.server,'start',side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.ui.confirm(self.prepare(), self.bundle)
        [(run, old)] = self.ui.history()
        self.assertEqual(old, core.UNKNOWN)
        self.assertEqual(self.ui.reconcile(run.request_id), core.UNKNOWN)
        self.assertEqual(self.server.starts, 0)

    def test_duplicate_names_and_isolation(self):
        for _ in range(2):
            self.ui.confirm(self.prepare(), self.bundle)
        history = self.ui.history()
        self.assertEqual(len({r.task_id for r, _ in history}), 2)
        for scope in (replace(self.scope, profile='other'), replace(self.scope, workspace='other')):
            ui = core.Session(scope, self.db, self.server, lambda: 0)
            self.assertEqual(ui.history(), [])
            with self.assertRaises(KeyError):
                ui.reconcile(history[0][0].request_id)

    def test_disconnect_failure_and_stale_observation(self):
        req = self.prepare()
        self.ui.confirm(req, self.bundle)
        with patch.object(self.server, 'inspect', side_effect=ConnectionError):
            self.assertEqual(self.ui.reconcile(req.request_id), core.UNKNOWN)
        [(run, _)] = self.ui.history()
        self.server.finish(run, b'', 7)
        outcome = self.ui.reconcile(req.request_id)
        self.assertEqual(outcome, core.Observation('failed', 7))
        self.assertEqual(self.db.record(run, core.Observation('running')), outcome)
        with self.assertRaises(ValueError):
            core.Observation('completed', 7)

    def test_input_boundary(self):
        for name in ['../run','/absolute','a/../b','a\\b','C:drive','./run']:
            with self.assertRaises(ValueError):
                core.PackageSnapshot(((name,b'x'),))
        with self.assertRaises(ValueError):
            snapshot_folder(self.root, limit=1)
        with self.assertRaises(ValueError):
            replace(self.spec, cpu=0)

    def test_core_dependency_boundary(self):
        tree = ast.parse(Path(core.__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                self.assertIn(node.module, {'dataclasses','hashlib','pathlib','typing','uuid'})
            self.assertNotIsInstance(node, ast.Import)
