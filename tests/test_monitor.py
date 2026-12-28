import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

BACK = Path(__file__).resolve().parents[1] / 'webui/backend'
sys.path.insert(0, str(BACK))
import app
import parsers
import service


class Monitor(unittest.TestCase):
    def setUp(self):
        self.s = service.LiveService()
        self.s._save_anomalies = Mock()
        self.node = dict(online=True, node='node01', procs=[dict(pid=12, comm='gpumd', etimes=980)],
                         cwd={'12': '/runs/sample/run'}, starttime={'12': '12345'})
        self.rec = dict(name='sample', node='node01', dir='/runs/sample', taskUuid='t', pid=11,
                        exitCode=0, submitTs=1000, exitTs=1010, spec={})

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux cluster script')
    def test_cluster_script(self):
        template = (BACK / 'ps/monitor.sh').read_text().replace('{{NODES}}', 'node01 node02')
        with tempfile.TemporaryDirectory() as d:
            def fake(name, code):
                path = Path(d) / name
                path.write_text('#!/bin/bash\n' + code)
                path.chmod(0o700)

            def run(mode):
                raw = subprocess.check_output(['/bin/bash', '-s'], text=True, timeout=8,
                    input=template.replace('{{MODE}}', mode), env={'PATH': d + ':/usr/bin:/bin'})
                return parsers.parse_monitor(raw)

            fake('ssh', """cat >/dev/null
[[ "$*" == *node02* ]] && exit 1
echo 'STAT|1|32|2048|20,10'
echo 'PROC|11|10|61|gpumd|sample'
echo 'PROC|12|10|80|gpumd|sample'""")
            fake('sinfo', "echo 'node01|mixed|4/28/0/32|2048|gpu:2'")
            fake('squeue', "echo '23|RUNNING|03:00|01:00|node01|4|a|b'")
            data = run('auto')
            self.assertEqual(data['mode'], 'slurm')
            self.assertEqual(data['jobs'][0]['name'], 'a|b')
            self.assertEqual(data['jobs'][0]['remaining'], '01:00')
            data = run('ssh')
            self.assertEqual(data['nodes'][1]['state'], '未响应')
            self.assertEqual(data['jobs'][0]['count'], 2)
            self.assertEqual(data['jobs'][0]['pids'], ['11','12'])
            self.assertEqual(data['jobs'][0]['elapsed'], '0:01:20')
            fake('squeue', 'exit 0')
            self.assertEqual(run('auto')['mode'], 'slurm')
            fake('squeue', "echo 'malformed'")
            self.assertTrue(run('auto')['fallback'])
            fake('squeue', 'exit 1')
            self.assertTrue(run('auto')['fallback'])

    def test_mock(self):
        with patch.object(app, '_svc', return_value=Mock(mock=True)), patch.object(app.ps_bridge, 'run_ps') as ps:
            self.assertEqual(app.api_monitor()['mode'], 'slurm')
            self.assertEqual(app.api_monitor('ssh')['mode'], 'ssh')
            with self.assertRaises(app.HTTPException):
                app.api_monitor('bad')
            ps.assert_not_called()

    def test_quick(self):
        with patch.object(app, '_svc', return_value=self.s), patch.object(service.ps_bridge, 'run_ps', return_value={'raw':''}) as ps:
            self.s._workspace = Mock(return_value={'uuid':'w'})
            self.s._ws_tasks = Mock()
            self.s.tasks = Mock()
            app.api_overview(resources_only=1)
            self.s.tasks.assert_not_called()
            self.s._ws_tasks.assert_not_called()
            ps.assert_called_once_with('nodes', timeout=90)

    def state(self):
        return self.s._build_task(self.rec, dict(ok=True, now=2000), self.node, 2000, True)

    def test_worker(self):
        t = self.state()
        self.assertEqual((t['status'], t['exitCode'], t['activePid'], t['elapsedSec']), ('running', 0, '12', 1000))
        self.rec['exitCode'] = 2
        self.assertEqual(self.state()['status'], 'failed')

    def test_unrelated(self):
        self.node['cwd']['12'] = '/runs/sample2/run'
        self.assertEqual(self.state()['status'], 'completed')
        self.node['cwd']['12'] = '/runs/sample'
        self.node['procs'][0]['etimes'] = 10
        self.assertEqual(self.state()['status'], 'completed')
        self.node['procs'][0]['etimes'] = 980
        self.node['starttime'].clear()
        self.assertEqual(self.state()['status'], 'completed')

    def test_terminal_cache(self):
        self.s.info = Mock(return_value={})
        self.s._workspace = Mock(return_value={'uuid':'w'})
        self.s._ws_tasks = Mock(return_value=[self.rec])
        self.s.nodes = Mock(return_value={'nodes':[dict(node='node01', online=True)]})
        self.s._probe = Mock(return_value=dict(ok=True, now=2000))
        for force, count in [(False, 1), (False, 1), (True, 2)]:
            self.s._tasks = (0, None)
            self.assertEqual(self.s.tasks(force=force)[0]['status'], 'completed')
            self.assertEqual(self.s._probe.call_count, count)
        self.s._tasks = (0, None)
        self.s.nodes.return_value = {'nodes':[self.node]}
        self.assertEqual(self.s.tasks()[0]['status'], 'running')
        self.assertEqual(self.s._probe.call_count, 3)

    def test_selected_node_only(self):
        self.s._workspace = Mock(return_value=dict(uuid='u', remoteDir='/ws'))
        self.s.tasks = self.s.nodes = Mock(side_effect=AssertionError('full scan'))
        raw = '###NODE node20\nHOST=node20\nPHYS=32\nSTAT_OK\n###ENDNODE node20'
        with patch.object(service.ps_bridge, 'run_ps', return_value={'raw':raw}) as ps, \
             patch.object(service.workspace, '_remote_ws', return_value={'tasks':[]}) as ws:
            result = self.s._check_resources('sample', 'node20', {}, ['node04', 'node20'])
            self.assertTrue(result[0]['online'])
            self.assertFalse(result[2])
            ps.assert_called_once_with('nodes', node='node20', timeout=25)
            self.assertEqual(ws.call_args.args[0]['taskName'], 'sample')
            self.assertIsNone(self.s._nodes[1])

    def test_duplicate_on_other_node(self):
        self.s._workspace = Mock(return_value=dict(uuid='u', remoteDir='/ws'))
        self.s._matching_runs = Mock(return_value=[self.rec, self.rec])
        self.s._resource_node = Mock(side_effect=lambda n: self.node if n == 'node01' else dict(online=True))
        self.s._gpu_check = Mock(return_value={'ok':True})
        check = self.s._check_resources('sample', 'node04', {'gpu':1}, ['node01','node04'])
        self.assertTrue(check[2])
        self.assertEqual(self.s._resource_node.call_count, 2)
        self.s._gpu_check.assert_called_once_with('node04')
        self.rec['exitCode'] = None
        self.node['online'] = False
        with self.assertRaises(ValueError):
            self.s._check_resources('sample', 'node04', {}, ['node01','node04'])

    def test_lab_nodes(self):
        import json
        expected = ['node%02d' % i for i in range(4, 21)]
        cfg = json.loads((BACK.parents[1]/'config.example.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(cfg['allowedNodes'], expected)
        with patch.object(app, '_svc', return_value=Mock(mock=True)):
            for mode in ['auto','ssh']:
                self.assertEqual([r['node'] for r in app.api_monitor(mode)['nodes']], expected)
