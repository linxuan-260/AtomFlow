import base64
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
    @patch('app._file_action')
    def test_requires_files_header_and_live_connection(self, bridge):
        with self.assertRaises(app.HTTPException) as cm:
            app.manage_files('list', {'path': '/old'}, Mock(headers={}))
        self.assertEqual(cm.exception.status_code, 403)
        with patch('app.auth.get_auth', return_value=Mock(offline=True)):
            with self.assertRaises(app.HTTPException) as cm:
                app.manage_files('list', {'path': '/old'}, self.request)
            self.assertEqual(cm.exception.status_code, 403)
        with patch('app._svc', return_value=Mock(mock=True)):
            with self.assertRaises(app.HTTPException) as cm:
                app.manage_files('list', {'path': '/old'}, self.request)
            self.assertEqual(cm.exception.status_code, 403)
        bridge.assert_not_called()

    @patch('app._file_action')
    def test_history_directory_independent_of_task_uuid(self, bridge):
        bridge.return_value = {'entries': [{'name': 'OUTCAR', 'type': 'file', 'size': 12}]}
        old_dir = '/home/example/AtomFlow/runs/sample_20260101_120000_abcdef12'
        data = app.manage_files('list', {'path': old_dir}, self.request)
        self.assertEqual(data['path'], old_dir)
        self.assertEqual(data['entries'][0]['name'], 'OUTCAR')
        bridge.assert_called_once_with('ws_list', taskDir=old_dir, relPath='')

    @patch('app._file_action')
    def test_default_start_directory_falls_back_to_root(self, bridge):
        bridge.return_value = {'entries': []}
        with patch('app.workspace.browse_remote', side_effect=RuntimeError('no workspace')):
            data = app.manage_files('list', {'path': ''}, self.request)
        self.assertEqual(data['path'], '/')
        self.assertEqual(data['parent'], '/')
        bridge.assert_called_once_with('ws_list', taskDir='/', relPath='')

    @patch('app._file_action')
    def test_windows_unsafe_names_rejected(self, bridge):
        for name in ('CON', 'NUL.txt', 'COM1.log', 'a?b', 'a|b', 'trail.', 'trail '):
            with self.assertRaises(app.HTTPException) as cm:
                app.manage_files('download', {'path': '/old', 'name': name}, self.request)
            self.assertEqual(cm.exception.status_code, 400)
        bridge.assert_not_called()

    @patch('app._file_action')
    def test_upload_validation_and_remote_path(self, bridge):
        bridge.return_value = {'ok': True}
        with self.assertRaises(app.HTTPException) as cm:
            app.manage_files('upload', {'path': '/old', 'name': 'a.bin', 'data': '@@'}, self.request)
        self.assertEqual(cm.exception.status_code, 400)
        huge = base64.b64encode(b'x' * (16 * 1024 * 1024 + 1)).decode('ascii')  # decodes to > 16 MiB
        with self.assertRaises(app.HTTPException) as cm:
            app.manage_files('upload', {'path': '/old', 'name': 'a.bin', 'data': huge}, self.request)
        self.assertEqual(cm.exception.status_code, 413)
        app.manage_files('upload', {'path': '/old', 'name': 'extract.py', 'data': 'cGFzcw=='}, self.request)
        self.assertEqual(bridge.call_args.args, ('files_put',))
        self.assertEqual(bridge.call_args.kwargs['remote'], '/old/extract.py')
        self.assertEqual(Path(bridge.call_args.kwargs['local']).name, 'payload.bin')

    @patch('app._file_action')
    def test_download_failure_cleans_temp_directory(self, bridge):
        bridge.side_effect = app.ps_bridge.PsError('download failed')
        with tempfile.TemporaryDirectory() as root, patch.object(Path, 'home', return_value=Path(root)):
            with self.assertRaises(app.ps_bridge.PsError):
                app.manage_files('download', {'path': '/old', 'name': 'file.txt'}, self.request)
            out = Path(root) / 'Downloads' / 'AtomFlow'
            self.assertEqual(list(out.iterdir()), [])


    def test_browser_home_and_close(self):
        token = 'a' * 32
        with patch.object(app.ps_bridge, 'browser') as browser, patch('app.workspace.browse_remote') as old:
            browser.listing.return_value = {'path':'/home/demo', 'entries':[]}
            res = app.manage_files('list', dict(path='', browser=token), self.request)
            self.assertEqual(res['parent'], '/home')
            old.assert_not_called()
            app.manage_files('close', dict(browser=token), self.request)
            browser.close.assert_called_once_with(token)
            with self.assertRaises(app.HTTPException):
                app.manage_files('list', dict(path='/a/../b', browser=token), self.request)
            browser.listing.assert_called_once()

    def test_browser_session(self):
        bridge = app.ps_bridge
        session = bridge.BrowseSession()
        self.addCleanup(session.close)
        app.auth.get_auth().profile_id = 'one'
        def response(raw):
            return b'@@LIST@@Lw==:' + base64.b64encode(raw.encode()) + b'\n'
        proc, other = Mock(), Mock()
        proc.stdout.readline.side_effect = [response('D|0||目录\nL|0||link\n'), response(''), b'']
        other.stdout.readline.return_value = response('F|3||ok')
        with patch.object(bridge, '_options', return_value={}), patch.object(
                bridge.subprocess, 'Popen', side_effect=[proc, other]) as popen:
            listing = session.listing('one','w','/')
            self.assertEqual([e['name'] for e in listing['entries']], ['目录'])
            self.assertEqual(session.listing('one','w','/')['entries'], [])
            popen.assert_called_once()
            self.assertEqual(session.listing('one','w','/')['entries'][0]['name'], 'ok')
            self.assertEqual(popen.call_count, 2)
            proc.stdin.close.assert_called_once()
            session.close('stale')
            other.stdin.close.assert_not_called()
            app.auth.get_auth().profile_id = 'two'
            with self.assertRaises(bridge.PsError):
                session.listing('one','w','/')
            other.stdin.close.assert_called_once()
