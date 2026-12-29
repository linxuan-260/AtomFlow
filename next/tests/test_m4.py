import tempfile
import unittest
from pathlib import Path
from rehearsal import Rehearsal
from atomflow.core import TaskSpec
from observer.bridge import parse_monitor
from observer.meters import bars
from observer.view import table


class M4(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.file = self.folder/'main.py'
        self.file.write_text('raise AssertionError')
        self.demo = Rehearsal()
        self.addCleanup(self.demo.close)
        self.args = self.folder,TaskSpec('test',('python','main.py')),['main.py']

    def test_once(self):
        self.demo.prepare(*self.args)
        self.demo.confirm()
        with self.assertRaises(ValueError):
            self.demo.confirm()
        self.assertEqual(self.demo.executor.starts,1)

    def test_change(self):
        self.demo.prepare(*self.args)
        self.file.write_text('changed')
        with self.assertRaises(ValueError):
            self.demo.confirm()
        self.assertEqual(self.demo.executor.starts,0)

    def test_cards(self):
        data = parse_monitor('ACCOUNT|demo\nMODE|ssh\nSSH|n|STAT|2|8|20/100|10,1,2;40,3,4\nSSH|n|BUSY|34')
        row = table('nodes',data)[1][0]
        self.assertEqual([m[2] for m in bars(row,False)],[.34,.8,.1,.5,.4,.75])

    def test_slurm(self):
        row = ('n','mixed','2/6/0/8','4096','gpu:2')
        self.assertEqual([m[2] for m in bars(row,True)],[.25,None,None])
