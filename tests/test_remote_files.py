import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'webui' / 'backend'))
import app


class RemoteFiles(unittest.TestCase):
    def setUp(self):
        self.request = Mock(headers={'x-atomflow-files': '1'})
        for key, value in [('auth.get_auth', Mock(offline=False)), ('_svc', Mock(mock=False))]:
            p = patch('app.' + key, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    @patch('app._file_action')
    def test_old_directory(self, bridge):
        bridge.return_value = {'entries': [{'name': 'dump.xyz', 'type': 'file'}]}
        data = app.manage_files('list', {'path': '/old/SAzero1'}, self.request)
        self.assertEqual(data['parent'], '/old')
        bridge.assert_called_once_with('ws_list', taskDir='/old/SAzero1', relPath='')

    @patch('app._file_action')
    def test_script(self, bridge):
        def put(action, local, remote):
            self.assertEqual(action, 'files_put')
            self.assertEqual(remote, '/old/extract873.py')
            self.assertEqual(Path(local).read_bytes(), b'pass')
        bridge.side_effect = put
        app.manage_files('upload', dict(path='/old', name='extract873.py', data='cGFzcw=='), self.request)
        bridge.assert_called_once()

    @patch('app._file_action')
    def test_invalid_names(self, bridge):
        for name in ('..', '/etc', '../a', 'a:b', 'a/b'):
            with self.assertRaises(app.HTTPException):
                app.manage_files('download', dict(path='/old', name=name), self.request)
        bridge.assert_not_called()

    @patch('app._file_action')
    def test_download(self, bridge):
        with tempfile.TemporaryDirectory() as root, patch.object(Path, 'home', return_value=Path(root)):
            app.manage_files('download', dict(path='/old', name='SAzero1'), self.request)
            self.assertEqual(bridge.call_args.kwargs['files'], ['SAzero1'])
            self.assertTrue(Path(bridge.call_args.kwargs['destDir']).is_dir())
