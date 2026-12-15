"""agy 账号守卫：本机可能登着不止一个 Google 账号。

CLI 读的是哪个账号，决定了账本上的百分比是谁的。账号被换掉时不能「照抄」——
订阅页那半还是老账号的档位，拼起来就是两个账号的数字混在一张表上。
"""
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "collector"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import collect  # noqa: E402


class OptionalDriversTest(unittest.TestCase):
    @mock.patch.object(collect.shutil, 'which', return_value=None)
    def test_no_desktop_driver(self, which):
        self.assertEqual(collect.snapshot_app_states(['ego lite']), {})
        self.assertFalse(collect.capture_desktop([{'id': 'app'}], Path('.'))[0]['ok'])

    @mock.patch.object(collect.shutil, 'which', return_value='/bin/dreamina')
    @mock.patch.object(collect.subprocess, 'run')
    def test_credit_zero_and_no_personal_fields(self, run, which):
        run.return_value = collect.subprocess.CompletedProcess([], 0, b'{"total_credit":0,"user_id":"private"}')
        with tempfile.TemporaryDirectory() as tmp:
            result = collect._capture_dreamina({'id':'test'}, Path(tmp))
            self.assertTrue(result['ok'])
            self.assertEqual(run.call_args.args[0], ['/bin/dreamina', 'user_credit'])
            self.assertEqual((Path(tmp) / 'test.txt').read_text(), '可用积分: 0\n')

    @mock.patch.object(collect.shutil, 'which', return_value='/bin/dreamina-canvas')
    @mock.patch.object(collect.subprocess, 'run')
    def test_existing_canvas_and_failed_response(self, run, which):
        with tempfile.TemporaryDirectory() as tmp:
            run.return_value = collect.subprocess.CompletedProcess([], 0, b'{"ok":true,"data":{"availableCredits":0}}')
            self.assertTrue(collect._capture_dreamina({'id':'test'}, Path(tmp))['ok'])
            self.assertEqual(run.call_args.args[0][1:3], ['auth', 'account'])
            run.return_value = collect.subprocess.CompletedProcess([], 1, b'{"ok":true,"data":{"availableCredits":10}}')
            self.assertFalse(collect._capture_dreamina({'id':'failed'}, Path(tmp))['ok'])
            self.assertFalse((Path(tmp) / 'failed.txt').exists())


class AgyAccountGuardTest(unittest.TestCase):
    def test_verified_quota_is_pinned_and_redacted(self):
        import hashlib
        pin = {'account_sha256':hashlib.sha256(b'me@example.com').hexdigest()}
        entry = {'remaining_fraction':0.81,'reset_time':'2099-01-01T00:00:00Z'}
        raw = {'email':'Me@example.com', 'session_id':'private', 'quota':{'gemini-weekly':entry}}
        self.assertEqual(collect.agy_quota_evidence(pin,raw), {'quota':{'gemini-weekly':entry}})
        for email in (None,'other@example.com'):
            self.assertIsNone(collect.agy_quota_evidence(pin,dict(raw,email=email)))
        for bad in (dict(entry,remaining_fraction=True),dict(entry,remaining_fraction=1.2),dict(entry,reset_time='2001-01-01T00:00:00Z')):
            self.assertIsNone(collect.agy_quota_evidence(pin,dict(raw,quota={'gemini-weekly':bad})))
        self.assertIsNone(collect.agy_quota_evidence(pin,dict(raw,quota={'gemini-5h':entry})))

    def test_same_account_passes(self):
        self.assertIsNone(collect.agy_account_guard("me@example.com", {"email": "me@example.com"}))

    def test_case_and_space_tolerated(self):
        self.assertIsNone(collect.agy_account_guard("  Me@Example.com ", {"email": "me@example.com"}))

    def test_switched_account_rejected(self):
        err = collect.agy_account_guard("me@example.com", {"email": "other@example.com"})
        self.assertIsNotNone(err)
        # 报错要把两个邮箱都写出来，否则用户不知道被换成了谁
        self.assertIn("other@example.com", err)
        self.assertIn("me@example.com", err)

    def test_missing_email_does_not_block(self):
        # 老版本 statusLine 不带 email：读不到就不拦，否则一升级 CLI 就全采不到
        self.assertIsNone(collect.agy_account_guard("me@example.com", {"quota": {}}))
        self.assertIsNone(collect.agy_account_guard("me@example.com", None))

    def test_no_pin_no_guard(self):
        self.assertIsNone(collect.agy_account_guard("", {"email": "anyone@example.com"}))
        self.assertIsNone(collect.agy_account_guard(None, {"email": "anyone@example.com"}))


if __name__ == "__main__":
    unittest.main()
