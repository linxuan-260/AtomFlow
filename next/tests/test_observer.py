import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from observer.bridge import ReadSession
from observer.catalog import profiles, legacy, Profile
from observer.scan import scan
from observer.view import View, table

FIX = json.loads((Path(__file__).parent/'fixtures/beta4.json').read_text(encoding='utf8'))


class ObserverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = h = Path(tmp.name)
        (h/'servers.json').write_text(json.dumps(FIX['servers']))
        folder = h/'servers/srv-demo'
        folder.mkdir(parents=True)
        (folder/'cred.xml').write_text('never-pass-this')
        self.pin = folder/'hostfingerprint.txt'
        self.pin.write_text(':'.join(['AA']*32))
        dll = h/'runtime/ssh/Posh-SSH/4.0.0/Assembly/Renci.SshNet.dll'
        dll.parent.mkdir(parents=True)
        dll.touch()
        self.r = ReadSession(profiles(h)[0],h,h)

    def test_denied_before_network(self):
        with patch('observer.bridge.invoke') as mock:
            for op, path in [('list','/../a'),('list','a'),('upload','/'),('history','')]:
                with self.assertRaises(ValueError):
                    self.r.query(op,path)
            with self.assertRaises(ValueError):
                ReadSession(profiles(self.home)[1],self.home,self.home).query('monitor')
            self.pin.unlink()
            with self.assertRaises(ValueError):
                self.r.query('monitor')
            mock.assert_not_called()

    def test_list(self):
        with patch('observer.bridge.invoke', return_value='D|0|utc|目录\nF|20|utc|a.py\n') as mock:
            self.assertEqual(self.r.query('list','/')[0][1], '目录')
            self.assertNotIn('never-pass-this', str(mock.call_args))

    def test_pin_changed(self):
        def change(req):
            self.pin.write_text(':'.join(['BB']*32))
            return ''
        with patch('observer.bridge.invoke', change), self.assertRaises(ValueError):
            self.r.query('list','/')

    def test_stale(self):
        view = View()
        view.switch(self.r.profile)
        ticket = view.begin()
        view.switch(None)
        self.assertFalse(view.accepts(ticket))

    def test_node_validation(self):
        with self.assertRaises(ValueError):
            Profile.parse(dict(FIX['servers']['servers'][0],nodes=['x;echo']))

    def test_modes(self):
        for raw in ['MODE|slurm\nJOB|1|RUNNING|0|2|node05|1|task',
                    'WARN|slurm\nMODE|ssh\nSSH|node05|PROC|12|11|32|program|dir']:
            with patch('observer.bridge.invoke',return_value='ACCOUNT|demo\n'+raw):
                _, rows, message = table('jobs', self.r.query('monitor'))
                self.assertEqual(len(rows),1)
                self.assertIn('共享账号',message)

    def test_local(self):
        path = self.home/'tasks.json'
        for data, count in [(FIX['legacy'],2),(FIX['legacy'][0],1)]:
            path.write_text(json.dumps(data),encoding='utf-8-sig')
            self.assertEqual(len(legacy(path)[0]),count)

    @unittest.skipUnless(sys.platform.startswith('linux'),'Linux workspace')
    def test_workspace(self):
        base = self.home/'AtomFlow'
        meta = base/'.atomflow'
        meta.mkdir(parents=True)
        (meta/'profile.json').write_text(json.dumps(FIX['workspace']))
        runs = base/'runs'
        folder = runs/'a'
        folder.mkdir(parents=True)
        task = folder/'.atomflow-task.json'
        original = json.dumps(FIX['run'])
        task.write_text(original)
        (folder/'.atomflow-exit').write_text('2')
        (runs/'link').symlink_to(folder)
        (runs/'other').mkdir()
        (runs/'other/.atomflow-task.json').write_text(json.dumps(dict(FIX['run'],ownerUuid='foreign')))
        uid = FIX['workspace']['uuid']
        with self.assertRaises(ValueError):
            scan(str(self.home),uid,'wrong')
        result = scan(str(self.home),uid,'demo')
        self.assertEqual(result['skipped'],2)
        self.assertEqual(table('history',result)[1][0][5:7],(0,2))
        self.assertEqual(task.read_text(),original)
