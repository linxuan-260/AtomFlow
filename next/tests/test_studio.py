"""Service adapter contracts. No connections, app initialization or real credentials."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'webui/backend'))
import studio_api as api
from atomflow.core import Scope,Observation


class Studio(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        fake = SimpleNamespace(scope=Scope('scope','uuid'),workspace={'identifier':'demo'},
            reader=SimpleNamespace(profile=SimpleNamespace(nodes=['node11'])),
            start=lambda run,snap:Observation('running'))
        for m in (patch.object(api.profiles,'DATA_HOME',Path(temp.name)),patch.object(api,'connect',return_value=fake)):
            m.start()
            self.addCleanup(m.stop)
        self.body=dict(profile='demo',scope='scope',recipe='manual',command='python main.py',
            name='test',node='node11',cpu=1,gpu=0,files=[dict(name='main.py',data='YQ==')])

    def test_once(self):
        self.assertEqual(len(api.execute('home',self.body)['recipes']),3)
        preview=api.execute('preview',self.body)
        body=dict(self.body,token=preview['token'],confirm=True)
        self.assertEqual(api.execute('submit',body)['state'],'running')
        with self.assertRaises(api.HTTPException):
            api.execute('submit',body)
        self.assertEqual(len(api.execute('home',self.body)['rows']),1)

    def test_stale(self):
        preview=api.execute('preview',self.body)
        self.body['files'][0]['data']='Yg=='
        with self.assertRaises(api.HTTPException):
            api.execute('submit',dict(self.body,token=preview['token'],confirm=True))
        with self.assertRaises(api.HTTPException):
            api.execute('preview',dict(self.body,scope='another'))

    def test_reject(self):
        for name in ['../x','.env','private.key']:
            with self.assertRaises(ValueError):
                api.package([dict(name=name,data='YQ==')])
        with self.assertRaises(ValueError):
            api.execute('preview',dict(self.body,recipe='GPUMD'))
        with self.assertRaises(api.HTTPException):
            api.studio('home',self.body,SimpleNamespace(headers={'host':'localhost','origin':'https://foreign.invalid','x-atomflow-studio':'1'}))
