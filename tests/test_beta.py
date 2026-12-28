import base64
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch, Mock
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BACK = ROOT / 'webui/backend'
sys.path.insert(0, str(BACK))
import archive_git
import package_plan
import parsers
import service
import workspace_fs as wf


class Beta(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.s = service.LiveService()
        self.s._save_anomalies = Mock()
        self.s.task_log = Mock(side_effect=AssertionError('recursive log query'))

    def state(self, code, paths, custom=True, online=True, **probe):
        rec = dict(name='sample', node='node05', dir='/sample', exitCode=code,
                   spec={'expected_outputs': ['result.csv']} if custom else None)
        pb = dict(ok=True, files=[dict(path=p) for p in paths], **probe)
        return self.s._build_task(rec, pb, dict(online=online), time.time(), True)

    def test_status(self):
        self.assertEqual(self.state(0, ['result.csv'])['status'], 'completed')
        self.assertEqual(self.state(None, ['input.tar.gz'])['status'], 'unknown')
        self.assertEqual(self.state(None, ['report.tar.gz'])['status'], 'unknown')
        self.assertEqual(self.state(None, ['full/SA_report.tar.gz'], False)['status'], 'completed')
        self.assertNotEqual(self.state(None, ['run_smoke_0/report.tar.gz'], False)['status'], 'completed')
        self.assertEqual(self.state(1, [], online=False)['status'], 'unreachable')
        t = self.state(3, ['report.tar.gz'], log_tail='test failure')
        self.assertEqual(t['status'], 'failed')
        self.assertEqual(t['anomaly']['logTail'], ['test failure'])
        self.s.task_log.assert_not_called()

    def test_submit_bridge(self):
        shell = shutil.which("powershell") or shutil.which("pwsh")
        if not shell:
            self.skipTest("PowerShell unavailable")
        subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File",
                        str(ROOT / "tests/submit_bridge.ps1")], check=True, timeout=30)

    def test_worker(self):
        tpl = (BACK / 'ps/worker.sh').read_text(encoding='utf-8-sig')
        for code in (0, 9):
            # Pass the native path via cwd. Bash only sees a quoted relative path.
            d = self.tmp / f"worker's run {code}"
            d.mkdir()
            cmd = base64.b64encode(f'echo ok; exit {code}'.encode()).decode()
            body = tpl.replace('{{DIR}}', shlex.quote(d.name)).replace('{{B64}}', cmd)
            # Binary stdin keeps LF line endings on Windows.
            result = subprocess.check_output(
                [shutil.which('bash') or 'bash', '-s'], cwd=self.tmp, input=body.encode('utf-8')
            ).decode('utf-8')
            self.assertRegex(result, r'^PID=\d+')
            flag = d / '.atomflow-exit'
            for _ in range(100):
                if flag.exists():
                    break
                time.sleep(.02)
            self.assertEqual(int(flag.read_text(encoding='utf-8-sig')), code)
            self.assertEqual((d / 'atomflow_run.log').read_text(encoding='utf-8-sig').strip(), 'ok')

    def test_busy(self):
        raw = 'GPU=0,RTX,99,100,24000\nAPP=77,gpumd,[N/A]'
        self.assertTrue(parsers.parse_gpu_check(raw)['busy'])
        self.assertFalse(parsers.parse_gpu_check(raw + '\nAPP=bad')['ok'])
        self.assertFalse(parsers.parse_gpu_check(raw + '\nAPPFAIL=')['ok'])
        s = self.s
        s.info = lambda: dict(config=dict(allowedNodes=['node05']))
        s._resource_node = lambda node: dict(node='node05', online=True, phys=40, has_gpu=True)
        s._workspace = lambda: dict(uuid='abc')
        s._matching_runs = lambda ws, name: []
        s.packages = lambda: dict(pkgs=[dict(name=n) for n in ['SAzero1', 'unlisted']])
        s._gpu_check = lambda node: parsers.parse_gpu_check(raw)
        self.assertFalse(s._submit_checks('unlisted', 'node05')['ok'])
        chk = s.submit_precheck('SAzero1', 'node05')
        self.assertTrue(chk['requires_gpu_ack'])
        self.assertTrue(s.submit('SAzero1', 'node05', chk['token'], True)['needs_gpu_ack'])

    def extract(self, path, spec=None):
        uid = uuid.uuid4().hex
        home = str(self.tmp)
        personal = str(self.tmp / uid)
        wf.init_workspace(home, personal, 'test', 'XX', uid=uid)
        payload = dict(ownerUuid=uid, identifier='XX', taskUuid=uuid.uuid4().hex, dirName='test',
                       name=path.stem, node='node05', spec=spec)
        td = wf.prepare_submit(personal, payload)['taskDir']
        shutil.copyfile(path, Path(td) / '.atomflow_pkg.zip')
        wf.extract_package(personal, uid, td)
        with self.assertRaises(wf.WsError):
            wf.list_tasks(personal, uuid.uuid4().hex)
        self.assertEqual(len(wf.list_tasks(personal, uid)), 1)
        return Path(td)

    def test_shell_exit_time(self):
        for code in (0, 17):
            td = self.extract(ROOT / 'examples/self-check/AFcheckOK.zip', dict(type='custom'))
            flag = td / '.atomflow-exit'
            flag.write_text(str(code), encoding='ascii')
            personal = td.parent.parent.parent
            item, = wf.list_tasks(str(personal), personal.name)
            self.assertEqual(item['exitTs'], flag.stat().st_mtime)
            rec = dict(name='sample', node='node03', taskUuid=item['taskUuid'],
                       submitTs=item['exitTs'] - 45, exitTs=item['exitTs'],
                       exitCode=item['exitCode'], spec=item['spec'])
            for delay in (1, 1500):
                t = self.s._build_task(rec, dict(ok=True, files=[]), dict(online=True),
                                       item['exitTs'] + delay, True)
                self.assertEqual(t['elapsedSec'], 45)
                self.assertEqual(t['status'], 'failed' if code else 'completed')
                self.assertNotIn('thermo.out', t['note'])

    def test_folder_layout(self):
        z = self.tmp / 'SAzero1.zip'
        with zipfile.ZipFile(z, 'w') as a:
            a.writestr('SAzero1/start.sh', 'echo test')
        self.assertTrue((self.extract(z) / 'start.sh').exists())
        self.assertTrue((self.extract(z, dict(type='custom')) / 'SAzero1/start.sh').exists())

    def test_real_packages_if_available(self):
        root = ROOT.parent / 'HfO2/scripts'
        if not root.is_dir():
            self.skipTest('no adjacent legacy repository')
        for z in root.rglob('*.zip'):
            with self.subTest(name=z.stem):
                plan = package_plan.plan(z.stem)
                self.assertIsNotNone(plan)
                script = self.extract(z) / plan['script']
                self.assertIn(plan['arg'], script.read_text(encoding='utf-8-sig'))
                subprocess.run([shutil.which('bash') or 'bash', '-n'], input=script.read_bytes(), check=True)

    @patch('archive_git.publish', return_value='ok')
    def test_publish_existing_report(self, publish):
        s = self.s
        path = 'run_full_123/sample_report.tar.gz'
        task = dict(name='sample', taskUuid='abc', dir='/sample',
                    spec={'type': 'custom', 'files': {'sync_exclude': ['internal/*']}})
        s._task_for_files = lambda *args: task
        s._git_config = lambda: dict(repo='test/project', branch='main', repoDir=str(self.tmp))
        s._local_result_root = lambda: str(self.tmp)
        source = self.tmp / 'original.tar.gz'
        s._expand_remote_files = lambda *_: [dict(path=path, size=source.stat().st_size)]

        def download(task, files, dest):
            (dest / path).parent.mkdir(parents=True)
            shutil.copyfile(source, dest / path)

        s._download_flat = download
        for filename in ('POTCAR', 'other.zip', 'internal/data', '../outside'):
            with tarfile.open(source, 'w:gz') as tar:
                tar.addfile(tarfile.TarInfo(filename))
            preview = s.github_preview('sample', 'abc', [path])
            self.assertEqual(preview['includedCount'], 0)
            self.assertTrue(preview['excluded'][0]['reason'])
        with tarfile.open(source, 'w:gz') as tar:
            tar.addfile(tarfile.TarInfo('results.csv'))
        original = source.read_bytes()
        source.write_bytes(original[:-4])
        self.assertFalse(s.github_preview('sample', 'abc', [path])['included'])
        source.write_bytes(original)
        self.assertFalse(s.github_preview('sample', 'abc', [path, 'other'])['included'])
        preview = s.github_preview('sample', 'abc', [path])
        self.assertEqual(preview['includedCount'], 1)
        # Alter only gzip mtime, keeping the same length and a valid archive.
        changed = bytearray(original)
        changed[4] ^= 1
        source.write_bytes(changed)
        self.assertFalse(s.github_publish('sample', 'abc', [path], None, preview['token'], True)['ok'])
        publish.assert_not_called()
        source.write_bytes(original)
        preview = s.github_preview('sample', 'abc', [path])
        result = s.github_publish('sample', 'abc', [path], None, preview['token'], True)
        self.assertTrue(result['ok'], result)
        publish.assert_called_once()
        self.assertEqual(publish.call_args.args[1][0].read_bytes(), original)

    def test_single_file_and_publish_scope(self):
        s = self.s
        task = dict(name='sample', taskUuid='abc', dir='/sample', spec={'type': 'custom'})
        s._task_for_files = lambda *args: task
        s._git_config = lambda: dict(repo='test/project', branch='main', repoDir=str(self.tmp))
        s._local_result_root = lambda: str(self.tmp)
        single = dict(isFile=True, entries=[dict(type='file', name='a.csv', size=3)])
        with patch('ps_bridge.run_ps', return_value=single):
            flat = s._expand_remote_files(task, ['out/a.csv'])
            self.assertEqual(flat, [{'path': 'out/a.csv', 'size': 3}])
            preview = s.github_preview('sample', 'abc', ['out/a.csv'])

            def download(task, files, dest):
                (dest / 'out').mkdir(parents=True)
                (dest / 'out/a.csv').write_bytes(b'123')

            s._download_flat = download
            with patch('archive_git.publish', return_value='ok') as publish:
                ret = s.github_publish('sample', 'abc', ['out/a.csv'], None, preview['token'], True)
                self.assertTrue(ret['ok'], ret)
                reports = publish.call_args.args[1]
                self.assertEqual(len(reports), 1)
                with tarfile.open(reports[0]) as tar:
                    self.assertEqual(tar.getnames(), ['out/a.csv'])
                ret = s.github_publish('sample', 'abc', ['out/a.csv'], None, preview['token'], True)
                self.assertFalse(ret['ok'])
                publish.assert_called_once()

    def test_pid_reuse(self):
        rec = dict(name='job', dir='/job', node='node05', pid='11', processStartTime='22',
                   spec={'type': 'python'})
        node = dict(online=True, procs=[dict(pid=11)], cwd={'11': '/job'}, starttime={'11': '22'})
        for tick, expected in [('22', 'running'), ('23', 'unknown')]:
            node['starttime']['11'] = tick
            t = self.s._build_task(rec, {'ok': True}, node, time.time(), True)
            self.assertEqual(t['status'], expected)

    def test_gpu_guard(self):
        script = (BACK / 'ps/hf_web.ps1').read_text(encoding='utf-8-sig')
        guard = script.split("$guard = @'", 1)[1].split("'@", 1)[0].replace('{{APPROVED}}', '12')
        for fake, code in [('echo 12', 0), ('echo 13', 1), ('return 1', 1)]:
            body = 'nvidia-smi() { ' + fake + '; }\n' + guard + '\nexit 0'
            r = subprocess.run([shutil.which('bash') or 'bash', '-s'], input=body.encode('utf-8'), capture_output=True)
            self.assertEqual(r.returncode, code, r.stderr)

    def test_custom_end_to_end_without_ssh(self):
        s = self.s
        s.info = lambda: dict(config=dict(allowedNodes=['node05']))
        s._resource_node = lambda node: dict(node='node05', online=True, phys=40)
        s._workspace = lambda: dict(uuid='abc')
        s._matching_runs = lambda ws, name: []
        with patch('profiles.DATA_HOME', self.tmp), patch('ps_bridge.run_ps', return_value={'pid': 11}) as ssh:
            did = service.uploads.init_draft('script', 'sample')['id']
            service.uploads.add_script(did, 'run.sh', 'echo hello')
            chk = s.custom_precheck(did, 'node05')
            args = did, 'node05', chk['token'], True, chk['runCommand']
            with patch('time.strftime', return_value='later'):
                ret = s.submit_custom(*args)
            self.assertTrue(ret['ok'], ret)
            self.assertFalse(s.submit_custom(*args)['ok'])
            ssh.assert_called_once()

    def test_git(self):
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=self.tmp, encoding='utf-8').strip()
        git('init', '-q', '-b', 'main')
        git('config', 'user.name', 'test')
        git('config', 'user.email', 'test@example.invalid')
        git('commit', '-qm', 'base', '--allow-empty')
        git('init', '-q', '--bare', 'origin.git')
        git('remote', 'add', 'origin', str(self.tmp / 'origin.git'))
        git('push', '-q', 'origin', 'main')
        config = dict(repo='test/sample', branch='main', repoDir=str(self.tmp))
        d = self.tmp / 'sample/20261224_111111'
        d.mkdir(parents=True)
        report = d / 'report.tar.gz'
        csv = d / 'result.csv'
        csv.write_bytes(b'123')
        git('add', str(csv))
        before = git('write-tree')
        with self.assertRaises(ValueError):
            archive_git.validate_remote('https://github.com/test/other.git', 'test/sample')
        with patch.object(archive_git, 'validate_remote'):
            for name in ('POTCAR', '.env', 'nested.tar.gz', 'result.csv'):
                with tarfile.open(report, 'w:gz') as tar:
                    tar.add(csv, arcname=name)
                if name != 'result.csv':
                    with self.assertRaises(ValueError):
                        archive_git.publish(config, [report])
            archive_git.publish(config, [report])
            self.assertIn('无需', archive_git.publish(config, [report]))
            self.assertEqual(before, git('write-tree'))
            files = git('--git-dir=origin.git', 'ls-tree', '-r', '--name-only', 'main')
            self.assertEqual(len(files.splitlines()), 2)
            self.assertNotIn('result.csv', files)
            hook = self.tmp / 'origin.git/hooks/pre-receive'
            hook.write_bytes(b'#!/bin/sh\nexit 1\n')
            hook.chmod(0o755)
            next_file = d.parent / '20261224_111112/report.tar.gz'
            next_file.parent.mkdir()
            shutil.copyfile(report, next_file)
            with self.assertRaisesRegex(ValueError, 'push'):
                archive_git.publish(config, [next_file])
            self.assertEqual(before, git('write-tree'))
            report.write_bytes(b'invalid')
            with self.assertRaises(ValueError):
                archive_git.publish(config, [report])
