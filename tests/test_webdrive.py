"""网页驱动的纯逻辑测试：登录判定、站点归属、浏览器定位。

不启动浏览器——真正的抓取在采集轮里跑，这里只锁住那些「判错了就会
把要登录读成已登录」的分支。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "collector"))

import webdrive  # noqa: E402


class LoginDetectTest(unittest.TestCase):
    def test_login_route_in_url(self):
        self.assertTrue(webdrive._is_login_url("https://openrouter.ai/sign-in?redirect_url=x"))
        self.assertTrue(webdrive._is_login_url("https://auth.openai.com/u/login"))
        self.assertFalse(webdrive._is_login_url("https://openrouter.ai/settings/credits"))

    def test_strong_marker_beats_balance_hint(self):
        # 中转站掉登录会退回官网首页，首页价目表里全是 $，hint 一问就命中。
        # 这种不能被 hint 否决，否则面板只会说「余额没读到」，没人知道要重新登录。
        url = "https://example.com/"
        body = 'text "登录以继续"\ntext "$9 / 月"'
        need, via = webdrive._needs_login(url, body, ["$", "balance"])
        self.assertTrue(need)
        self.assertEqual(via, "strong")

    def test_weak_marker_only_when_hint_missing(self):
        body = 'text "登录 / 注册"'
        self.assertTrue(webdrive._needs_login("https://x.test/", body, ["积分"])[0])
        # 页面上读到了余额文案，说明登录态还在，页脚的「登录/注册」不算数
        with_balance = body + '\ntext "剩余 100 积分"'
        self.assertFalse(webdrive._needs_login("https://x.test/", with_balance, ["积分"])[0])

    def test_no_hint_means_any_text_counts(self):
        # 没配 hint 的产品，不该因为页面里出现「登录」两个字就被判成要登录
        self.assertFalse(webdrive._needs_login("https://x.test/", 'text "退出登录"', [])[0])


class SameSiteTest(unittest.TestCase):
    def test_alias_domains(self):
        self.assertTrue(webdrive._same_site("https://chatgpt.com/x", "https://chat.openai.com/y"))
        self.assertTrue(webdrive._same_site("https://x.ai/", "https://grok.com/"))
        self.assertFalse(webdrive._same_site("https://evil.test/", "https://openrouter.ai/"))

    def test_unknown_host_is_not_a_verdict(self):
        # 拿不到 host 时不判「跑错站点」，那是采集失败之外的另一类问题
        self.assertTrue(webdrive._same_site("about:blank", "https://openrouter.ai/"))


class ChromeLookupTest(unittest.TestCase):
    def test_explicit_override_wins(self):
        with tempfile.NamedTemporaryFile() as f:
            old = os.environ.get("TOKENBOOK_CHROME")
            os.environ["TOKENBOOK_CHROME"] = f.name
            try:
                self.assertEqual(webdrive.find_chrome(), f.name)
            finally:
                if old is None:
                    os.environ.pop("TOKENBOOK_CHROME", None)
                else:
                    os.environ["TOKENBOOK_CHROME"] = old

    def test_missing_override_falls_through(self):
        old = os.environ.get("TOKENBOOK_CHROME")
        os.environ["TOKENBOOK_CHROME"] = "/nope/definitely-not-here"
        try:
            found = webdrive.find_chrome()
            self.assertTrue(found is None or Path(found).exists())
        finally:
            if old is None:
                os.environ.pop("TOKENBOOK_CHROME", None)
            else:
                os.environ["TOKENBOOK_CHROME"] = old


class ProfileDirTest(unittest.TestCase):
    def test_profile_is_private_and_under_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("TOKENBOOK_CONFIG_DIR")
            os.environ["TOKENBOOK_CONFIG_DIR"] = tmp
            try:
                d = webdrive.profile_dir()
                self.assertEqual(d, Path(tmp) / "chrome-profile")
                self.assertTrue(d.is_dir())
                self.assertEqual(d.stat().st_mode & 0o777, 0o700)
            finally:
                if old is None:
                    os.environ.pop("TOKENBOOK_CONFIG_DIR", None)
                else:
                    os.environ["TOKENBOOK_CONFIG_DIR"] = old


if __name__ == "__main__":
    unittest.main()
