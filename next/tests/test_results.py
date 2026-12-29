from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from progress import progress
from transfers import download,select,safe


class Progress(TestCase):
    def test_gpumd(self):
        d = dict(signals={'run.in':'run 500'},log='Time step 100')
        self.assertIn('20.0%',progress(d))
        d['signals']['run.in'] += '\nrun 100'
        self.assertNotIn('%',progress(d))

    def test_vasp(self):
        d = dict(signals={'INCAR':'#NSW=6\nNSW = 100','OSZICAR':'DAV: 1\n  2 F= -30.0'},log='')
        self.assertIn('2.0%',progress(d))

    def test_nep(self):
        d = dict(signals={'nep.in':'generation 10000','loss.out':'100 0.2\n200 0.1'},log='')
        self.assertIn('2.0%',progress(d))
        d['signals']['OSZICAR'] = '2 F= -30'
        self.assertNotIn('%',progress(d))


class Download(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name)
        self.items = [['work','D',0],['work/中文','F',3],['work/link','skip',0],['output.log','F',1]]
        remote = SimpleNamespace(bound={},scope='s',reader=SimpleNamespace(request=lambda op:{}),
                                 call=lambda *a:dict(items=self.items))
        self.args = remote,SimpleNamespace(task_id='a'*32,scope='s'),self.items

    def test_names(self):
        for name in ('../a','/a','a/COM1.txt','a/b.','a\\b','D:foo','a//b','NUL','ab?c'):
            with self.assertRaises(ValueError):
                safe(name)
        with self.assertRaises(ValueError):
            select([['A','F',1],['a','F',1]],'')

    def test_selection(self):
        self.assertEqual(len(select(self.items,'work')),2)
        self.assertEqual(len(select(self.items,'work/中文')),1)
        self.assertEqual(len(select(self.items,'')),3)

    def test_download(self):
        def fake(req):
            Path(req['local']).write_bytes(b'abc')
            return 'downloaded'
        with patch('transfers.invoke',fake):
            d = download(*self.args,'work',self.parent,lambda msg:None)
            self.assertEqual((d/'work/中文').read_bytes(),b'abc')
            with self.assertRaises(ValueError):
                download(*self.args,'',self.parent,lambda msg:None)
            self.assertEqual(list(self.parent.iterdir()),[d])


class GpuCheck(TestCase):
    def test_login_paths(self):
        import os
        from observer import results
        with TemporaryDirectory() as tmp:
            lib = Path(tmp)/'libcusolver.so.10'
            lib.touch()
            with patch.dict(os.environ,LD_LIBRARY_PATH=tmp), patch(
                    'subprocess.check_output',return_value=b'GPU, driver, 2%, 10 MiB, 200 MiB'):
                self.assertEqual(results.gpu_report()['libs'],[str(lib)])
