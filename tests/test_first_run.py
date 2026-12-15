import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))
import server
import local_usage
import start_macos as launcher


class FirstRun(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.balance = {'status': '已核验', 'value': 7079}

    def test_detection_does_not_read_messages(self):
        (self.root / '.codex/sessions').mkdir(parents=True)
        with mock.patch.object(Path, 'open', side_effect=AssertionError):
            self.assertEqual(local_usage.detect(self.root), ['Codex'])

    def test_no_old_balance_on_failed_capture(self):
        (self.root / 'run-complete.json').write_text('{}')
        (self.root / 'capture-summary.json').write_text(json.dumps({
            'web': [{'id': 'w', 'ok': False, 'error': '浏览器连接已断开'}]}))
        answer = server.probe_balance(self.root, 'w', self.balance, True, False)
        self.assertIsNone(answer['value'])
        self.assertIn('中断', answer['note'])

    def test_zero_and_missing_writeback(self):
        (self.root / 'extracted.json').write_text('[{"id":"c","value":"0"}]')
        balance = {'status': '已核验', 'value': 0}
        answer = server.probe_balance(self.root, 'c', balance, False, False)
        self.assertIsNone(answer['value'])
        self.assertIn('写入', answer['note'])
        (self.root / 'run-complete.json').write_text('{}')
        self.assertEqual(server.probe_balance(self.root, 'c', balance, True, False), balance)
        self.assertIsNone(server.probe_balance(self.root, 'c', balance, True, True)['value'])
        self.assertIsNone(server.probe_balance(self.root, 'c', self.balance, True, False)['value'])

    def test_browser_not_started(self):
        (self.root / '_web-error.txt').touch()
        for driver, note in [('chrome', '浏览器未启动'), ('ego', 'EgoLite 连接失败')]:
            with self.subTest(driver=driver), mock.patch.object(server, '_web_driver', return_value=driver):
                answer = server.probe_balance(self.root, 'w', self.balance, False, False)
                self.assertIn(note, answer['note'])
                self.assertIsNone(answer['value'])

    def test_unknown_listener_is_not_reused(self):
        with mock.patch.object(launcher.http.client, 'HTTPConnection') as factory:
            response = factory.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"ok":true}'
            with self.assertRaisesRegex(RuntimeError, '8770'):
                launcher.probe()
            factory.return_value.connect.side_effect = ConnectionRefusedError()
            self.assertIsNone(launcher.probe())

    def test_routes_and_reuse(self):
        for external, ok, route in [(False, True, 'welcome'), (True, True, 'overview'), (True, False, 'settings')]:
            meta = {'data_source': {'external': external}, 'validation': {'ok': ok}}
            with mock.patch.object(launcher, 'probe', return_value=meta), mock.patch.object(sys, 'argv', ['start']), \
                    mock.patch.object(launcher, 'activate') as activate, mock.patch.object(subprocess, 'run') as run, \
                    mock.patch.object(os, 'umask'):
                launcher.main()
                activate.assert_not_called()
                self.assertTrue(run.call_args.args[0][1].endswith('#/' + route))

    def test_status_checks_actual_pid(self):
        if not hasattr(os, 'getuid'):
            self.skipTest('Unix only')
        with mock.patch.object(sys, 'platform', 'darwin'), mock.patch.object(subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '  pid = ' + str(os.getpid())
            self.assertTrue(launcher.service_info('test')['current'])
            run.return_value.stdout = 'last exit code = 1'
            self.assertEqual(launcher.service_info('test')['state'], 'failed')
            run.return_value.stdout = 'last exit code = 0'
            self.assertEqual(launcher.service_info('test')['state'], 'waiting')

    def test_stage_preserves_legacy_login_item(self):
        import stage_macos
        agents = self.root / 'Library/LaunchAgents'
        agents.mkdir(parents=True)
        legacy = agents / (launcher.labels.legacy_label('serve') + '.plist')
        legacy.write_bytes(b'custom')
        base = self.root / 'releases'
        source = self.root.resolve() / 'source'
        for item in ('server.py', 'LICENSE', 'web/index.html', 'tools/start_macos.py', 'tools/local_usage.py'):
            (source / item).parent.mkdir(parents=True, exist_ok=True)
            (source / item).touch()
        template = Path('tools/launchd/com.tokenbook.serve.example.plist')
        (source / template).parent.mkdir()
        (source / template).write_bytes((ROOT / template).read_bytes())
        (source / 'data').mkdir()
        for name in ('billing', 'canonical', 'comparisons', 'monthly-costs', 'requests', 'snapshot', 'software', 'spend-history'):
            (source / 'data' / (name + '.json')).touch()
        with mock.patch.object(stage_macos, 'HOME', self.root), mock.patch.object(stage_macos, 'BASE', base), \
                mock.patch.object(stage_macos, 'ROOT', source), mock.patch.object(os, 'umask'):
            stage_macos.main()
        self.assertEqual(list(agents.iterdir()), [legacy])
        self.assertEqual(legacy.read_bytes(), b'custom')
        self.assertEqual(len(list(base.glob('release-*/com.tokenbook.serve.plist'))), 1)

    def test_repair_keeps_temporary_server_and_never_spawns(self):
        with mock.patch.object(launcher, 'service_info', return_value={'state': 'inactive'}), \
                mock.patch.object(launcher, 'activate', return_value=False) as activate, \
                mock.patch.object(subprocess, 'Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError, '部分登录项'):
                launcher.repair_login({'data_source': {}})
            activate.assert_called_once_with(launcher.COLLECT)
            spawn.assert_not_called()

    def test_repair_only_bootstraps_existing_interval_once(self):
        label = launcher.COLLECT
        file = self.root / (label + '.plist')
        script = self.root.resolve() / 'collect.py'
        script.touch()
        config = {'Label': label, 'StartInterval': 3600, 'RunAtLoad': False,
                  'ProgramArguments': [sys.executable, str(script), '--tier', 'hourly'],
                  'EnvironmentVariables': {'CUSTOM': 'keep'}}
        original = launcher.plistlib.dumps(config)
        file.write_bytes(original)
        file.chmod(0o600)
        states = {label: 'inactive'}
        def run(cmd, **kwargs):
            if cmd[1] == 'bootstrap':
                states[label] = 'waiting'
            return subprocess.CompletedProcess(cmd, 0, 'disabled services = {}', '')
        with mock.patch.object(launcher, 'agent_file', return_value=file), \
                mock.patch.object(launcher, 'service_info', side_effect=lambda name: {'state': states.get(name, 'absent')}), \
                mock.patch.object(subprocess, 'run', side_effect=run) as called:
            self.assertTrue(launcher.activate(label))
            self.assertTrue(launcher.activate(label))
            self.assertEqual([c.args[0][1] for c in called.call_args_list], ['print-disabled', 'bootstrap'])
            self.assertEqual(file.read_bytes(), original)
            called.reset_mock()
            for patch in ({'RunAtLoad': True}, {'KeepAlive': True}, {'ProgramArguments': []}):
                states[label] = 'inactive'
                file.write_bytes(launcher.plistlib.dumps({**config, **patch}))
                with self.assertRaises(RuntimeError):
                    launcher.activate(label)
            file.write_bytes(original)
            states[launcher.labels.legacy_label('collect')] = 'waiting'
            with self.assertRaisesRegex(RuntimeError, '重复注册'):
                launcher.activate(label)
            called.assert_not_called()
            states.clear()
            states[label] = 'inactive'
            called.side_effect = None
            called.return_value = subprocess.CompletedProcess([], 0, f'"{label}" => disabled', '')
            with self.assertRaisesRegex(RuntimeError, '已禁用'):
                launcher.activate(label)
            called.assert_called_once()
            self.assertEqual(file.read_bytes(), original)

    def test_disabled_legacy_file_only_allowed_when_unloaded(self):
        label = launcher.SERVER
        old = launcher.labels.legacy_label('serve')
        file = self.root / (label + '.plist')
        file.write_bytes(launcher.plistlib.dumps({'Label':label, 'ProgramArguments':[sys.executable, str(Path(__file__).resolve())]}))
        file.chmod(0o600)
        states = {label:'inactive', old:'inactive'}
        disabled = []
        def run(cmd, **kwargs):
            if cmd[1] == 'bootstrap':
                states[label] = 'running'
            return subprocess.CompletedProcess(cmd, 0, 'disabled services = {\n' + '\n'.join(disabled) + '\n}', '')
        with mock.patch.object(launcher, 'agent_file', return_value=file), \
                mock.patch.object(launcher, 'service_info', side_effect=lambda name: {'state':states.get(name,'absent')}), \
                mock.patch.object(launcher, 'probe', return_value=None), \
                mock.patch.object(subprocess, 'run', side_effect=run) as calls:
            with self.assertRaisesRegex(RuntimeError, '重复注册'):
                launcher.activate(label)
            disabled.append(f'"{old}" => disabled')
            states[old] = 'running'
            with self.assertRaisesRegex(RuntimeError, '重复注册'):
                launcher.activate(label)
            states[old] = 'inactive'
            self.assertTrue(launcher.activate(label))
            self.assertEqual(sum(call.args[0][1] == 'bootstrap' for call in calls.call_args_list), 1)

    def test_launch_failure_keeps_foreground_server(self):
        meta = {'data_source': {'external': False}, 'validation': {'ok': True}}
        with mock.patch.object(sys, 'platform', 'darwin'), mock.patch.object(sys, 'argv', ['start', '--no-open']), \
                mock.patch.object(launcher, 'probe', return_value=None), mock.patch.object(launcher, 'activate', return_value=False), \
                mock.patch.object(launcher, 'agent_file', return_value=Path(__file__)), mock.patch.object(os, 'umask'), \
                mock.patch.object(launcher, 'service_info', return_value={'state': 'inactive'}), \
                mock.patch.object(launcher, 'wait_ready', return_value=meta), mock.patch.object(subprocess, 'Popen') as spawn:
            spawn.return_value.wait.return_value = 0
            with self.assertRaises(SystemExit) as exit_code:
                launcher.main()
            self.assertEqual(exit_code.exception.code, 0)
            spawn.assert_called_once()
            spawn.return_value.wait.assert_called_once()
