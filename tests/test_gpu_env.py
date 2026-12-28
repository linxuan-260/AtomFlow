import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

BACK = Path(__file__).resolve().parents[1] / 'webui/backend'
sys.path.insert(0, str(BACK))
import parsers


class GpuEnvironment(unittest.TestCase):
    def test_diagnostic(self):
        err = parsers.detect_fatal('gpumd: error while loading shared libraries: libcusolver.so.10: '
                                   'cannot open shared object file: No such file or directory')
        self.assertEqual(err['category'], 'missing_library')
        self.assertIn('libcusolver.so.10', err['reason'])

    @unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('gcc'), 'Linux loader test')
    def test_external_library(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            lib = root / 'libs with spaces'
            lib.mkdir()
            env = dict(os.environ, LD_LIBRARY_PATH='/original')
            subprocess.run(['gcc', '-shared', '-fPIC', '-x', 'c', '-', '-o', lib/'libaf_test.so'],
                           input=b'int af_test(void){return 0;}', check=True)
            subprocess.run(['gcc', '-x', 'c', '-', '-L', lib, '-laf_test', '-o', root/'app'],
                           input=b'int af_test(void); int main(){return af_test();}', check=True)
            raw = subprocess.run(['./app'], cwd=root, env=env, capture_output=True)
            self.assertIn(b'libaf_test.so', raw.stderr)
            script = (BACK/'ps/gpu_env.sh').read_text().replace('/etc/profile', './profile')
            def run(cmd):
                return subprocess.check_output(['bash', '-s'], input=script + '\n' + cmd,
                                               cwd=root, text=True, env=env, timeout=10)
            profile = root/'profile'
            self.assertEqual(run('echo "$LD_LIBRARY_PATH"'), '/original\n')
            profile.write_text('echo banner; read ignored; cd /; export LD_LIBRARY_PATH="' +
                               str(lib) + '::.:/original:' + str(lib) + '"\n')
            self.assertEqual(run('echo "$LD_LIBRARY_PATH"; ./app'), '/original:' + str(lib) + '\n')
            profile.write_text('exit 1\n')
            self.assertEqual(run('echo "$LD_LIBRARY_PATH"'), '/original\n')
