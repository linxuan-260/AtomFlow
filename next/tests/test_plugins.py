import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from plugins import builtins, candidates, inspect_folder, load, plan


class PluginTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.all = builtins()
        self.r = {r.id:r for r in self.all}

    def test_plain_directories(self):
        for key, files in [('GPUMD',{'run.in','model.xyz'}), ('VASP',{'INCAR','POSCAR','POTCAR'}),
                           ('NEP',{'nep.in','train.xyz'})]:
            self.assertEqual(candidates(files,self.all),[self.r[key]])
            self.assertFalse(candidates(set(),self.all))
            with self.assertRaises(ValueError):
                plan(self.r[key],set(),'a','cmd',1,0)

    def test_conflict(self):
        self.assertEqual(len(candidates({'run.in','model.xyz','train.xyz','nep.in'},self.all)),2)

    def test_only_names(self):
        (self.base/'POTCAR').touch()
        (self.base/'INCAR').mkdir()
        with patch.object(Path,'open',side_effect=AssertionError):
            self.assertEqual(inspect_folder(self.base),{'POTCAR'})

    def test_add(self):
        p = self.base/'local.json'
        template = dict(version=1,id='Example',argv=['python','main.py'],required=['main.py'],
                        cpu=1,gpu=0,note='demo')
        p.write_text(json.dumps(template))
        r = load(p)
        spec = plan(r,{'main.py'},'test','python "two words.py"', '4', '1')
        self.assertEqual((spec.argv,spec.cpu,spec.gpu),(('python','two words.py'),4,1))
        for change in [dict(version=2),dict(required=['../outside']),dict(code='run'),
                       dict(cpu=True),dict(argv=[]),dict(argv=['a\nb'])]:
            p.write_text(json.dumps(dict(template,**change)))
            with self.assertRaises(ValueError):
                load(p)

    def test_invalid_form(self):
        for args in [('cmd',0,0),('cmd',1,-1),('cmd',1,'x'),('"',1,0),('',1,0)]:
            with self.assertRaises(ValueError):
                plan(self.r['NEP'],{'train.xyz','nep.in'},'job',*args)
