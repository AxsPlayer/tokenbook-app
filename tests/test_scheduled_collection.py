import hashlib
import json
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'tools/collector')]
import collect
import start_macos as launcher


class ScheduledTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.page = {'id': 'one', 'url': 'https://example.org/account'}
        self.config = self.dir / 'accounts.json'
        self.ledger = self.dir / 'billing.json'
        self.ledger.write_text(json.dumps({'items': [{'id': 'one'}, {'id': 'two'}]}))

    def test_disabled_and_example(self):
        cfg = {k: [dict(self.page, enabled=False)] for k in collect.ALL_CHANNELS}
        self.assertFalse(any(collect.select(cfg, {'one'}).values()))
        self.assertFalse(any(collect.select(cfg, None).values()))
        with patch.object(collect, 'read_accounts_path', return_value=None):
            self.assertEqual(collect.load_accounts(), {})
        self.config.write_text('{')
        with patch.object(collect, 'read_accounts_path', return_value=self.config):
            with self.assertRaises(ValueError):
                collect.load_accounts()

    def test_schedule_waits_before_loading_latest_scopes(self):
        with patch.object(sys, 'argv', ['collect.py', '--scheduled']), \
             patch.object(collect, 'migrate_local_data', return_value=[]), \
             patch.object(collect, 'try_lock', side_effect=[None, object()]) as lock, \
             patch.object(collect, 'lock_holder', return_value='probe'), \
             patch.object(collect.time, 'sleep') as wait, \
             patch.object(collect, 'load_accounts', side_effect=RuntimeError('load after lock')):
            with self.assertRaisesRegex(RuntimeError, 'load after lock'):
                collect.main()
            self.assertEqual(lock.call_count, 2)
            wait.assert_called_once()

    def test_scoped_bills_never_use_unfiltered_chrome(self):
        with patch.object(collect, 'web_driver', return_value='chrome'), \
             patch.object(collect, '_capture_web_chrome') as chrome:
            result = collect.capture_web([dict(self.page, bills=True, scope='google-ai')], self.dir)
            chrome.assert_not_called()
            self.assertFalse(result[0]['ok'])

    def test_refund_only_writeback_is_not_an_extra_charge(self):
        source = 'https://www.codebuddy.cn/profile/billing'
        ref = dict(source=source, order='ORD_TEST_REFUND')
        purchase = dict(ref, type='purchase', currency='CNY', amount=120, paid_at='2026-04-08')
        item = dict(id='workbuddy', payments=[purchase], last_payment=purchase)
        self.ledger.write_text(json.dumps({'items':[item]}))
        evidence = {}
        r = dict(id='workbuddy', payments_only=True, bill_page=True, payments=[], refunds=[ref,ref])
        with patch.object(collect, 'BILLING', self.ledger):
            collect.writeback([r], {}, evidence)
        self.assertEqual(evidence, {'workbuddy': {'bills': 1}})
        result = json.loads(self.ledger.read_text())['items'][0]
        self.assertNotIn('last_payment', result)
        self.assertEqual([p['type'] for p in result['payments']], ['refund'])

    def test_scheduled_retries_only_failed_daily_channels(self):
        rows = []
        cfg = {k: [self.page] for k in ('web', 'subscriptions', 'bills', 'desktop')}
        cfg['cli'] = [{'id': 'two'}]
        self.config.write_text(json.dumps(cfg))

        def web(pages, folder, shots):
            self.assertFalse(shots)
            if not folder.is_dir():
                folder.mkdir()
            (folder / 'one.txt').write_text('anchor "Google One Google AI Pro (5 TB) 续订日期：2026年12月25日"')
            if folder.name == 'bills':
                (folder / 'one.rows.json').write_text(json.dumps(rows))
            return [dict(self.page, ok=True)]

        def cli(accounts, folder):
            (folder / 'two.txt').write_text('余额 42')
            return [{'id': 'two', 'ok': True}]

        def run(n):
            folder = self.dir / str(n)
            with patch.object(sys, 'argv', ['collect.py', '--scheduled', '--run-dir', str(folder), '--no-prune']), \
                 patch.multiple(collect, BILLING=self.ledger, read_accounts_path=lambda: self.config,
                                migrate_local_data=lambda: [], capture_web=web, capture_cli=cli), \
                 patch.object(collect.RULES_MOD, 'extract', side_effect=lambda *a: {'value': 42}), \
                 patch.object(collect.RULES_MOD, 'load_learned', return_value={}), \
                 patch.object(collect, 'agent_extract') as model, patch.object(collect, 'request_login') as login:
                collect.main()
                model.assert_not_called()
                login.assert_not_called()
            return json.loads((folder / 'channel-results.json').read_text())

        self.assertEqual(run(1), {'one': {'web': True, 'subscriptions': True}, 'two': {'cli': True}})
        rows.append(['高级版订阅', '购买', '30.00 CNY', '2025-05-12 12:00:00', '已完成'])
        self.assertEqual(run(2)['one'], {'web': True, 'bills': 1})
        self.assertEqual(run(3)['one'], {'web': True})
        cfg['web'] = [dict(self.page, enabled=False)]
        self.config.write_text(json.dumps(cfg))
        self.assertEqual(run(4), {'two': {'cli': True}})
        (self.dir / '.collector-daily.json').write_text('{"day":"2000-01-01"}')
        self.assertEqual(run(5)['one'], {'bills': 1, 'subscriptions': True})
        item = json.loads(self.ledger.read_text())['items'][0]
        self.assertEqual(len(item['payments']), 1)
        self.assertEqual(item['membership']['renews_at'][:10], '2026-12-25')

    def test_missing_ego_still_writes_cli_and_scopes_run_marker(self):
        cfg = {'web': [self.page], 'cli': [{'id': 'two'}]}
        self.config.write_text(json.dumps(cfg))

        def cli(accounts, folder):
            (folder / 'two.txt').write_text('余额 42')
            return [{'id': 'two', 'ok': True}]

        for scheduled in (True, False):
            folder = self.dir / str(scheduled)
            args = ['collect.py', '--run-dir', str(folder), '--no-prune', '--rules-only', '--no-shot']
            if scheduled:
                args.append('--scheduled')
            with patch.object(sys, 'argv', args), \
                 patch.multiple(collect, BILLING=self.ledger, read_accounts_path=lambda: self.config,
                                web_driver=lambda: 'ego', migrate_local_data=lambda: [], capture_cli=cli), \
                 patch.object(collect, 'run', side_effect=FileNotFoundError('ego-browser')), \
                 patch.object(collect.RULES_MOD, 'extract', return_value={'value': 42}), \
                 patch.object(collect.RULES_MOD, 'load_learned', return_value={}):
                collect.main()
            marker = json.loads((folder / 'run-complete.json').read_text())
            self.assertIs(marker['scheduled'], scheduled)
            self.assertEqual(marker['ledger_id'], hashlib.sha256(str(self.dir.resolve()).encode()).hexdigest())
            self.assertEqual(json.loads((folder / 'channel-results.json').read_text()), {'two': {'cli': True}})
            self.assertEqual(json.loads(self.ledger.read_text())['items'][1]['balance']['value'], 42)

    def test_login_marks_omissions_and_exceptions(self):
        logins = [(dict(self.page, id=i), self.page['url']) for i in ('one', 'two')]
        partial = subprocess.CompletedProcess([], 0, '{"opened":["one","other"]}', '')
        with patch.object(collect, 'web_driver', return_value='ego'), patch.object(collect, 'notify'), \
             patch.object(collect, 'run', side_effect=[partial, FileNotFoundError()]), \
             patch.object(collect.subprocess, 'run'):
            for failed in (['two'], ['one', 'two']):
                collect.request_login(logins, self.dir)
                self.assertEqual(json.loads((self.dir / 'login-failed.json').read_text()), failed)

    def test_jimeng_new_snapshot_replaces_old_gifts(self):
        aid = 'jimeng-vip'
        self.ledger.write_text(json.dumps({'items':[{'id':aid}]}))
        sub = dict(bucket='订阅积分', value=3250, expires_at='2099-03-07T08:30:00+08:00', expires_label='订阅积分')
        gift = dict(bucket='赠送积分', value=40, expires_at='2099-02-20T23:59:00+08:00', expires_label='赠送积分')
        row = dict(id=aid, channel='cli', web_confirmed=True, source='rule:builtin', unit='积分')
        with patch.object(collect, 'BILLING', self.ledger):
            for value, batches in [(3290,[gift,sub]), (3250,[sub]), (0,[])]:
                collect.writeback([dict(row, value=value, credit_batches=batches)], {})
                item = json.loads(self.ledger.read_text())['items'][0]
                self.assertEqual([b['bucket'] for b in item.get('credit_batches',[])], [b['bucket'] for b in batches])

    def test_verified_workbuddy_total(self):
        self.ledger.write_text(json.dumps({'items': [{'id': 'workbuddy', 'quota_denominator': 10}]}))
        with patch.object(collect, 'BILLING', self.ledger):
            for total, expected in ((None, None), (True, None), (19, None), (20, 20), (None, 20), (50, 50)):
                row = {'id': 'workbuddy', 'value': 20, 'paid': True, 'plan': 'VIP', 'quota_denominator': total}
                collect.writeback([row], {})
                item = json.loads(self.ledger.read_text())['items'][0]
                self.assertEqual(item.get('quota_denominator'), expected)
                self.assertEqual(item['payment_status'], 'VIP，订阅已识别，实付以账单为准')

    def test_wrong_site_or_login_is_never_parsed(self):
        for bad in ({'url': 'https://example.org.evil.test/'}, {'login_required': True}, {'ok': False}):
            row = {**self.page, 'ok': True, **bad}
            self.assertEqual(collect.confirmed_pages([self.page], [row]), [])

    def test_ego_wrong_site_before_dom(self):
        template = (ROOT / 'tools/collector/capture_web.mjs').read_text()
        script = template.replace('__ACCOUNTS__', json.dumps([dict(self.page, bills=True, clicks=['购买'])]))
        script = script.replace('__OUTDIR__', str(self.dir)).replace('__SHOTS__', 'false')
        fake = '''
        const listTaskSpaces = async () => [{name: 'Tokenbook 登录', ownership: 'user'}];
        const taskSpace = async name => {
          if (name !== 'Tokenbook 额度采集') throw Error('空间错误');
          return {finish: async ({keep}) => {if (!Array.isArray(keep) || keep.length) process.exit(7)}, newPage: async () => ({
            goto: async () => {}, waitForTimeout: async () => {}, close: async () => {},
            url: async () => 'https://wrong.example.org/', evaluate: () => process.exit(5),
            snapshot: () => process.exit(6)
          })};
        };
        '''
        subprocess.run(['node', '--input-type=module'], input=fake + script, text=True, check=True, capture_output=True)
        self.assertFalse(json.loads((self.dir / '_manifest.jsonl').read_text())['ok'])
        self.assertFalse((self.dir / 'one.rows.json').exists())

    def test_refresh_refuses_running_and_rolls_back_failed_reload(self):
        path = self.dir / 'test.plist'
        args = [sys.executable, str(ROOT / 'tools/collector/collect.py'), '--tier', 'hourly', '--channels', 'cli']
        before = plistlib.dumps({'Label': launcher.COLLECT, 'ProgramArguments': args, 'StartInterval': 3600})
        path.write_bytes(before)
        current = 'running'
        attempts = []

        def state(name):
            return {'state': current if name == launcher.COLLECT else 'absent'}

        def ctl(command, **kwargs):
            nonlocal current
            if command[1] == 'bootout':
                current = 'inactive'
            elif command[1] == 'bootstrap':
                attempts.append(plistlib.loads(path.read_bytes())['ProgramArguments'])
                if len(attempts) == 2:
                    current = 'waiting'
            else:
                self.assertEqual(command[1], 'print-disabled')
            return subprocess.CompletedProcess(command, 0, '{}')

        with patch.object(launcher, 'agent_file', return_value=path), patch.object(launcher, 'service_info', state), \
             patch.object(launcher.subprocess, 'run', side_effect=ctl) as calls:
            with self.assertRaises(RuntimeError):
                launcher.refresh_hourly()
            calls.assert_not_called()
            current = 'waiting'
            with self.assertRaises(RuntimeError):
                launcher.refresh_hourly()
        self.assertEqual(attempts, [args[:2] + launcher.HOURLY_ARGS, args])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(current, 'waiting')

    def test_refresh_inactive_only_changes_arguments(self):
        path = self.dir / 'test.plist'
        args = [sys.executable, str(ROOT / 'tools/collector/collect.py'), '--tier', 'hourly', '--channels', 'cli', '--only', 'two']
        config = {'Label': launcher.COLLECT, 'ProgramArguments': args, 'StartInterval': 3600}
        path.write_bytes(plistlib.dumps(config))
        def state(name):
            return {'state': 'inactive' if name == launcher.COLLECT else 'absent'}
        with patch.object(launcher, 'agent_file', return_value=path), patch.object(launcher, 'service_info', state), \
             patch.object(launcher.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '{}')) as ctl:
            launcher.refresh_hourly()
            self.assertEqual([call.args[0][1] for call in ctl.call_args_list], ['print-disabled'])
        config['ProgramArguments'] = args[:2] + launcher.HOURLY_ARGS
        self.assertEqual(plistlib.loads(path.read_bytes()), config)
