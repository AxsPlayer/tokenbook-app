import hashlib
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import account_connect as ac
import rules


class ConnectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name).resolve()
        self.products = {p['id']: p for p in server.setup_wizard.load_catalog()['products']}
        self.p = self.products['workbuddy']
        self.env = {'ego-browser': '/fake/ego-browser', 'dreamina-canvas': '/fake/dreamina'}

    def config(self, channels, accounts=None, pid='workbuddy'):
        return ac.configure(self.products[pid], channels, accounts if accounts is not None else {},
                            server.setup_wizard, self.env)

    def test_discovery_never_conveys_login(self):
        self.assertEqual(ac.enabled(self.p, {}), [])
        self.assertTrue(ac.detected(self.p, ['CodeBuddy'], {}))
        self.assertTrue(ac.detected(self.products['jimeng-vip'], [], self.env))
        self.assertIn('确认', ac.detected(self.products['openai-pending'], ['Codex'], {})[0])

    def test_scopes_and_pause_preserve_other_products(self):
        old = {'id': 'custom', 'url': 'https://example.org'}
        accounts = self.config(['web'], {'web': [old]})
        self.assertEqual(ac.enabled(self.p, accounts), ['web'])
        self.assertFalse(accounts['bills'][0]['enabled'])
        self.config(['bills'], accounts)
        self.assertEqual(ac.enabled(self.p, accounts), ['bills'])
        self.config([], accounts)
        self.assertEqual(ac.enabled(self.p, accounts), [])
        self.assertEqual(accounts['web'][0], old)
        self.assertEqual(len(accounts['web']), 2)

    def test_rejects_confused_channel_and_placeholder(self):
        for channels in [None, ['cli'], 'web', ['https://example.org'], ['subscriptions']]:
            with self.assertRaises(ValueError):
                self.config(channels)
        with self.assertRaises(ValueError):
            self.config(['web'], pid='devin-pro')
        with self.assertRaises(ValueError):
            self.config(['subscriptions'], pid='jimeng-vip')
        accounts = self.config(['web','cli'], pid='jimeng-vip')
        self.assertEqual(accounts['web'][0]['scope'], 'jimeng-credits')
        self.assertFalse(accounts['bills'][0]['enabled'])

    def test_subscription_only(self):
        accounts = self.config(['subscriptions'], pid='antigravity')
        self.assertEqual(accounts['subscriptions'][0]['items'], ['antigravity'])
        self.assertFalse(accounts['cli'][0]['enabled'])
        self.assertEqual(ac.enabled(self.products['antigravity'], accounts), ['subscriptions'])

    def test_billing_is_opt_in_and_does_not_change_other_accounts(self):
        for pid, initial in [('openai-pending', 'web'), ('antigravity', 'subscriptions'), ('jimeng-vip', 'cli')]:
            p = self.products[pid]
            accounts = self.config([initial], pid=pid)
            self.assertEqual(ac.enabled(p, accounts), [initial])
            self.assertFalse(accounts['bills'][0]['enabled'])
            self.config([initial, 'bills'], accounts, pid)
            self.assertEqual(set(ac.enabled(p, accounts)), {initial, 'bills'})
            self.assertEqual(accounts['bills'][0]['id'], pid)
            self.assertNotIn('items', accounts['bills'][0])
            with patch.object(ac.subprocess, 'run', return_value=ac.subprocess.CompletedProcess([], 1, '', '')) as call:
                ac.open_login(p, [initial, 'bills'], 'ego')
                self.assertIn(p['bills']['url'], call.call_args.kwargs['input'])
            self.config([initial], accounts, pid)
            self.assertEqual(ac.enabled(p, accounts), [initial])

    def test_results_need_commit_and_independent_evidence(self):
        run = self.data
        (run / 'channel-results.json').write_text('{"workbuddy":{"web":true}}')
        self.assertEqual(ac.outcome(run, self.p, ['web'])[0], 'error')
        (run / 'run-complete.json').write_text('{"finished_at":"2026-12-13T11:00:00+08:00"}')
        self.assertEqual(ac.outcome(run, self.p, ['web', 'bills'])[0], 'partial')
        (run / 'capture-summary.json').write_text('{"web":[{"id":"workbuddy","login_required":true}]}')
        self.assertTrue(ac.outcome(run, self.p, ['web'])[2])
        self.assertEqual(ac.outcome(run, self.p, ['web'])[0], 'error')
        (run / 'channel-results.json').write_text('{"workbuddy":{"bills":2}}')
        self.assertEqual(ac.outcome(run, self.p, ['bills'])[0], 'ok')

    def test_ego_console_report_on_either_stream(self):
        report = '{"opened":["workbuddy"],"failed":[]}\n'
        for out, err, code, expected in [(report, '', 0, True), ('', report, 0, True), ('', report, 1, False), ('', '{}', 0, False)]:
            result = ac.subprocess.CompletedProcess([], code, out, err)
            with patch.object(ac.subprocess, 'run', return_value=result):
                self.assertEqual(ac.open_login(self.p, ['web'], 'ego-browser'), expected)

    def test_automatic_retry_after_login(self):
        (self.data / 'accounts.json').write_text(json.dumps(self.config(['web'])))
        done = threading.Event()
        with patch.object(ac, 'open_login', return_value=True) as open_page, \
                patch.object(ac, 'run_once', side_effect=[('error', '请登录', True), ('ok', '已同步', False)]) as run, \
                patch.object(ac, 'threading') as threads:
            threads.Event.return_value.is_set.return_value = False
            threads.Event.return_value.wait.return_value = False
            threads.Thread = threading.Thread
            ac.start(self.data, self.p, ['web'], 'ego-browser', lambda: self.data, done.set)
            self.assertTrue(done.wait(3))
            self.assertEqual(ac.state(self.data, 'workbuddy')['phase'], 'ok')
            self.assertEqual(run.call_count, 2)
            open_page.assert_called_once()

    def test_ledger_scoped_status(self):
        run = self.data / 'scratch/collect/20261214-110000'
        run.mkdir(parents=True)
        (run / 'run-complete.json').write_text(json.dumps({'finished_at': '2026-12-14T11:00:00+08:00',
            'ledger_id': hashlib.sha256(str(self.data).encode()).hexdigest()}))
        (run / 'capture-summary.json').write_text('{"web":[{"id":"workbuddy","ok":true}]}')
        (run / 'channel-results.json').write_text('{"workbuddy":{"web":true}}')
        with patch.object(ac, 'ROOT', self.data):
            self.assertFalse(ac.recent_runs(self.data / 'other'))
            recent = ac.recent_runs(self.data)
            self.assertEqual(ac.describe(self.data, self.p, ['web'], recent)['phase'], 'ok')
            self.assertEqual(ac.describe(self.data, self.p, [], recent)['phase'], 'idle')

    def test_first_membership_write_is_valid(self):
        import collect
        ts = '2026-12-14T17:00:00+08:00'
        item = {}
        collect.apply_expiry(item, {'auto_renew': True}, ts)
        self.assertIsNone(item['membership']['active'])
        self.assertFalse(item['membership']['verified'])
        collect.apply_expiry(item, {'renewal': {'at': '2027-01-01T09:00:00', 'label': '2027-01-01', 'semantics': 'renews'}}, ts)
        self.assertTrue(item['membership']['active'])
        self.assertTrue(item['membership']['verified'])
        item = {}
        collect.apply_subscription(item, {'at': '2026-10-01T09:00:00', 'label': '2026-10-01'}, ts)
        self.assertFalse(item['membership']['active'])
        self.assertTrue(item['membership']['verified'])

    def test_workbuddy_plan_and_cap_not_an_order(self):
        sample = '\n'.join('text "' + s + '"' for s in ['99,999', 'Buddy One VIP', '连续包月',
            '到期时间', '2027/01/02 03:04:05', '可用积分', '1,250.50', '/', '2,000', '剩余积分', '80'])
        info = rules.extract({'id': 'workbuddy'}, sample)
        self.assertEqual(info['value'], 1250.50)
        self.assertEqual(info['quota_denominator'], 2000)
        self.assertEqual(info['plan'], 'Buddy One VIP · 连续包月')
        self.assertNotIn('payments', info)
        self.assertNotIn('quota_denominator', rules.rule_workbuddy(sample.replace('"/"', '"其他"')))
