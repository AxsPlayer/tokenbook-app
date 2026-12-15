"""仅使用临时账本和模拟浏览器。"""
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools' / 'collector'))
import collect
import webdrive


class CollectorIOTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / 'billing.json'

    def test_initialization_refuses_collector_lock_even_with_force(self):
        self.path.write_text('{"items": []}')
        with collect.try_lock(self.root / 'collector.lock'):
            report = collect.LEDGER.init_ledger(self.root, empty=True, force=True)
        self.assertFalse(report['ok'])
        self.assertIn('稍后重试', report['errors'][0])
        self.assertEqual(self.path.read_text(), '{"items": []}')
        self.assertEqual(report['created'], [])

    def test_init_holds_lock_from_read_to_replace_and_releases_on_error(self):
        self.path.write_text('{"items": []}')
        accounts = self.root / 'accounts.json'
        accounts.write_text('{"web": [{"id": "workbuddy"}]}')
        lock = self.root / 'collector.lock'
        load = collect.LEDGER.load_json
        stages = []

        def read(path):
            if path == self.path:
                self.assertIsNone(collect.try_lock(lock))
                stages.append('read')
            return load(path)

        def replace(src, dst):
            self.assertEqual(dst, self.path)
            self.assertIsNone(collect.try_lock(lock))
            stages.append('replace')
            raise PermissionError('拒绝替换')

        with patch.object(collect.LEDGER, 'load_json', read), patch.object(os, 'replace', replace), \
                patch.object(collect.LEDGER.paths, 'write_marker', return_value={}):
            report = collect.LEDGER.init_ledger(self.root, accounts_path=accounts)
        self.assertFalse(report['ok'])
        self.assertEqual(stages, ['read', 'replace'])
        self.assertEqual(self.path.read_text(), '{"items": []}')
        self.assertFalse(list(self.root.glob('*.tmp')))
        with collect.try_lock(lock) as again:
            self.assertIsNotNone(again)

    def test_concurrent_replaces(self):
        replace = os.replace
        barrier = threading.Barrier(2, timeout=5)
        payloads = [{'积分': n} for n in (1, 2)]

        def simultaneous(src, dst):
            self.assertEqual(Path(src).parent, self.root)
            barrier.wait()
            replace(src, dst)

        with patch.object(os, 'replace', simultaneous), ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda data: collect.write_json_atomic(self.path, data), payloads))
        self.assertIn(json.loads(self.path.read_text()), payloads)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_failed_write_preserves_old_file(self):
        self.path.write_text('{}')
        with self.assertRaises(TypeError):
            collect.write_json_atomic(self.path, {'bad': object()})
        with patch.object(os, 'replace', side_effect=PermissionError), self.assertRaises(PermissionError):
            collect.write_json_atomic(self.path, {'new': True})
        self.assertEqual(self.path.read_text(), '{}')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_only_reuse_matching_browser(self):
        port = self.root / 'DevToolsActivePort'
        port.write_text('12345\n/devtools/browser/abc')
        endpoint = 'ws://127.0.0.1:12345/devtools/browser/abc'
        with patch.object(webdrive, '_http_json') as version, patch.object(webdrive.subprocess, 'Popen') as launch:
            version.return_value = {'webSocketDebuggerUrl': endpoint + 'other'}
            self.assertIsNone(webdrive._probe_endpoint(self.root))
            version.return_value = {'webSocketDebuggerUrl': endpoint}
            self.assertEqual(webdrive._launch_chrome('chrome', self.root), (None, endpoint))
            launch.assert_not_called()
            self.assertTrue(port.exists())

    def test_lock_diagnostic_preserves_symlink(self):
        lock = self.root / 'SingletonLock'
        lock.symlink_to('test-123')
        with patch.object(webdrive.subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = 1
            with self.assertRaisesRegex(webdrive.DriverError, 'chrome-profile.*锁'):
                webdrive._launch_chrome('chrome', self.root)
        self.assertTrue(lock.is_symlink())

    def test_timeout_only_stops_launched_child(self):
        with patch.object(webdrive.subprocess, 'Popen') as launch, patch.object(webdrive.time, 'monotonic', side_effect=[0, 31]):
            with self.assertRaisesRegex(webdrive.DriverError, '30 秒'):
                webdrive._launch_chrome('chrome', self.root)
            launch.return_value.terminate.assert_called_once_with()
            launch.return_value.wait.assert_called_once_with(timeout=5)
