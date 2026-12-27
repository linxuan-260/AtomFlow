import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'webui/backend'))
import service
import uploads


def package(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
    return data.getvalue()


class GitDraft(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        home = patch('profiles.DATA_HOME', self.root)
        home.start()
        self.addCleanup(home.stop)

    def test_manifest_overrides_legacy(self):
        cfg = dict(name='example', type='gpumd', resources=dict(cpu=6, gpu=1),
                   command='bash start.sh special')
        st = uploads.import_git_zip(package({'atomflow.json': json.dumps(cfg),
                                            'start.sh': 'exit 1'}), 'RAnew.zip')
        self.assertEqual(st['spec']['resources']['cpu'], 6)
        self.assertEqual(st['spec']['command'], cfg['command'])
        with zipfile.ZipFile(uploads.build_bundle(st['id'])['zipPath']) as z:
            self.assertEqual(z.namelist().count('atomflow.json'), 1)

    def test_legacy_folder_and_manual(self):
        st = uploads.import_git_zip(package({'SAzero1/start.sh': ''}), 'SAzero1.zip')
        self.assertEqual(st['spec']['command'], 'bash start.sh full')
        self.assertEqual(st['spec']['resources']['gpu'], 1)
        self.assertEqual(st['files'][0]['path'], 'start.sh')
        st = uploads.import_git_zip(package({'model.dat': 'data'}), 'new.zip')
        self.assertFalse(st['spec']['command'])
        st['spec'].update(command='my_solver model.dat', resources=dict(cpu=7, gpu=0))
        saved = uploads.update_spec(st['id'], st['spec'])
        self.assertEqual(saved['spec']['resources']['cpu'], 7)

    def test_bad_package(self):
        for files in ({'../out': ''}, {'start.sh': '', 'atomflow.json': '{'}):
            with self.assertRaises((ValueError, uploads.UploadError)):
                uploads.import_git_zip(package(files), 'bad.zip')
            self.assertFalse(list(uploads._root().iterdir()))

    def test_selected_git_snapshot(self):
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.root), *args]).decode().strip()
        git('init', '-q')
        paths = ['scripts/a/demo.zip', 'scripts/b/demo.zip']
        for name in paths:
            file = self.root / name
            file.parent.mkdir(parents=True)
            file.write_bytes(package({'run.sh': name, 'sub/a b.py': ''}))
        git('add', 'scripts')
        git('-c', 'user.name=test', '-c', 'user.email=test@example.invalid',
            '-c', 'commit.gpgsign=false', 'commit', '-qm', 'test')
        sha = git('rev-parse', 'HEAD')
        git('update-ref', 'refs/remotes/origin/main', sha)
        svc = service.LiveService()
        svc._git_config = lambda: dict(repoDir=str(self.root), branch='main')
        svc.packages = lambda: dict(commit=sha, pkgs=[dict(path=x) for x in paths])
        (self.root / paths[1]).write_bytes(b'local change')
        draft = svc.git_draft(paths[1], sha)
        self.assertEqual(draft['commands'], ['bash run.sh', "cd -- sub && python3 'a b.py'"])
        self.assertEqual((uploads._files_dir(draft['id']) / 'run.sh').read_text(), paths[1])
        with self.assertRaises(ValueError):
            svc.git_draft(paths[1], '0' * 40)
