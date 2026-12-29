import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import closing
import os
import subprocess
import sys
import tempfile
import time
import unittest

from atomflow.core import TaskSpec, Session, PackageSnapshot, UNKNOWN
from atomflow.adapters import SqliteJournal
from dispatch import Dispatch, validate, confirm_once
from observer.bridge import HERE


class Direct(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = dict(uuid='test-id',identifier='demo',root=str(self.root))
        self.bound = dict(workspace=self.ws)
        self.reader = SimpleNamespace(profile=SimpleNamespace(nodes=['demo']),
                                      request=lambda op:self.bound)
        self.remote = Dispatch(self.reader)
        self.package = PackageSnapshot((('中文/a.txt',b'hello'),))
        self.spec = TaskSpec('trial',('python3','-c',
            "import time;print(open('中文/a.txt').read());time.sleep(0.3);raise SystemExit(7)"))
        self.db = self.root/'history.db'

    def test_duplicate_across_sessions(self):
        with closing(SqliteJournal(self.db)) as db, patch('dispatch.invoke',side_effect=[
                'AF5|{"ready":true}', 'AF5|{"running":true}']) as mock:
            for repeat in (False,True):
                session = Session(self.remote.scope,db,self.remote,time.monotonic)
                intent = session.prepare('demo',self.spec,self.package)
                obs = confirm_once(session,db,intent,self.package)
                self.assertEqual(obs is None,repeat)
                self.assertFalse(db.db.in_transaction)
            self.assertEqual(mock.call_count,2)

    def test_failed_preflight(self):
        with closing(SqliteJournal(self.db)) as db, patch('dispatch.invoke',side_effect=TimeoutError) as mock:
            session = Session(self.remote.scope,db,self.remote,time.monotonic)
            intent = session.prepare('demo',self.spec,self.package)
            obs = confirm_once(session,db,intent,self.package)
            self.assertEqual(obs.state,'rejected')
            self.assertTrue(obs.terminal)
            self.assertEqual(mock.call_count,1)

    def test_sensitive(self):
        for name in ('x/.ssh/key','test.key','a/cred.xml','.env','id_rsa'):
            with self.assertRaises(ValueError):
                validate(PackageSnapshot(((name,b'a'),)))

    def test_pin_or_workspace_change(self):
        self.bound = dict(workspace=dict(self.ws,uuid='other'))
        with patch('dispatch.invoke') as mock, self.assertRaises(ValueError):
            self.remote.call(SimpleNamespace(scope=self.remote.scope,target='demo'),'status')
        mock.assert_not_called()

    def test_target(self):
        with patch('dispatch.invoke') as mock, self.assertRaises(ValueError):
            self.remote.call(SimpleNamespace(scope=self.remote.scope,target='unlisted'),'status')
        mock.assert_not_called()

    def local(self,req):
        job = req['job']
        if job['action']=='launch':
            dest = self.root/'AtomFlow'/('m5-'+job['key'])/'input.json'
            with dest.open('xb') as f:
                f.write(Path(req['local']).read_bytes())
        script = '\n'.join((HERE/name).read_text(encoding='utf8') for name in ('scan.py','worker.py','results.py'))
        # Isolate the CPU fixture from unrelated CI workloads.
        script += '\nos.getloadavg = lambda: (0.0, 0.0, 0.0)\n'
        script += "\nprint('AF5|' + json.dumps(operate("+repr(job)+")))"
        return subprocess.check_output([sys.executable,'-I','-B','-'],input=script,text=True,
                                       timeout=8,env=dict(os.environ,PATH='/usr/bin:/bin'))

    @unittest.skipUnless(sys.platform.startswith('linux'),'Linux worker')
    def test_restart(self):
        meta = self.root/'AtomFlow/.atomflow'
        meta.mkdir(parents=True)
        (meta/'profile.json').write_text(json.dumps(dict(self.ws,schema='atomflow.workspace.v1')))
        def lose(req):
            raw = self.local(req)
            if req['job']['action']=='launch':
                raise TimeoutError()
            return raw
        with closing(SqliteJournal(self.db)) as db, patch('dispatch.invoke',lose):
            s = Session(self.remote.scope,db,self.remote,time.monotonic)
            intent = s.prepare('demo',self.spec,self.package)
            self.assertEqual(s.confirm(intent,self.package),UNKNOWN)
            s.close()
        with closing(SqliteJournal(self.db)) as db, patch('dispatch.invoke',self.local):
            s = Session(self.remote.scope,db,self.remote,time.monotonic)
            [(run,_)] = s.history()
            for _ in range(20):
                obs = s.reconcile(run.request_id)
                if obs.terminal:
                    break
                time.sleep(.1)
            self.assertEqual(obs.exit_code,7)
            folder = self.root/'AtomFlow'/('m5-'+run.task_id)
            self.assertEqual((folder/'output.log').read_text().strip(),'hello')
            self.assertEqual(len(list(folder.parent.glob('m5-*'))),1)
            (folder/'link').symlink_to(self.root)
            self.assertEqual(self.remote.call(run,'details')['log'].strip(),'hello')
            listing = self.remote.call(run,'files')['items']
            self.assertIn(['work/中文/a.txt','F',5],listing)
            self.assertIn(['link','skip',0],listing)
