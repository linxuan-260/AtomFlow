import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'webui' / 'backend'))
import app


class PythonRun(unittest.TestCase):
    def setUp(self):
        self.svc = Mock()
        self.svc.info.return_value = dict(config=dict(allowedNodes=['node01', 'node02']),
                                          auth=dict(host='node02'))
        self.body = dict(node='node01', args=['dump.xyz'])
        self.path = '/data/test'
        stub = patch('app.ps_bridge.run_ps')
        self.bridge = stub.start()
        self.addCleanup(stub.stop)

    def invoke(self, op):
        return app._script_request(self.svc, op, self.path, 'example.py', self.body)

    def test_reject_manager_and_unknown_nodes(self):
        for node in ['admin', 'node02', 'node99', 'node01;false']:
            self.body['node'] = node
            with self.assertRaises(app.HTTPException):
                self.invoke('preview')
        self.bridge.assert_not_called()

    def test_confirmation_bound_to_args(self):
        self.body.update(token=self.invoke('preview')['token'], confirm=True, args=['different'])
        with self.assertRaises(app.HTTPException):
            self.invoke('run')
        self.bridge.assert_not_called()

    def test_confirm_once(self):
        self.body.update(token=self.invoke('preview')['token'], confirm=True)
        self.invoke('run')
        with self.assertRaises(app.HTTPException):
            self.invoke('run')
        self.bridge.assert_called_once()

    @unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('nohup'), 'Linux shell')
    def test_local_background_log(self):
        def local(action, node, timeout, extra_env):
            script = json.loads(base64.b64decode(extra_env['HF_WS_PAYLOAD_B64']))['script']
            return subprocess.check_output(['bash', '-s'], input=script, text=True, timeout=5)
        self.bridge.side_effect = local
        with tempfile.TemporaryDirectory(prefix="af ' ") as root:
            self.path = root
            Path(root, 'example.py').write_text('import sys; print(sys.argv[1]); sys.exit(17)')
            self.body['args'] = ["a ' $(echo unexpected)"]
            preview = self.invoke('preview')
            self.body.update(token=preview['token'], confirm=True)
            self.assertIn('PID=', self.invoke('run'))
            for _ in range(50):
                out = app._script_request(self.svc, 'log', root, preview['log'], self.body)
                if 'exit=17' in out:
                    break
                time.sleep(.05)
            self.assertIn('exit=17', out)
            self.assertIn(self.body['args'][0], out)
