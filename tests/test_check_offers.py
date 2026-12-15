"""落点体检的判定：什么样的页面算「点开能领」。

这个判定的难处在于「文档页页头也挂着登录按钮」——只数按钮的话，一篇新闻稿
也能骗过检查，而它正是最该被拦下来的那种。所以先看路径与域名，再看控件。

真跑网络的那部分（probe）不进单测：它慢、还依赖外网。这里只守分类这一层。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_offers as CHECK  # noqa: E402


def rec(**kw):
    base = {"id": "x", "url": "https://example.com/", "final": "https://example.com/",
            "title": "Example", "claim": [], "auth": [], "console": [],
            "body_len": 800, "body_head": ""}
    base.update(kw)
    return base


class ClassifyTest(unittest.TestCase):
    def test_claim_button_is_ok(self):
        level, why = CHECK.classify(rec(claim=["立即领取"]))
        self.assertEqual(level, "ok")
        self.assertIn("立即领取", why)

    def test_doc_path_loses_even_with_login_button(self):
        """新闻稿页头也有「登录 / 注册」，但它不是领取页。"""
        level, why = CHECK.classify(rec(
            url="https://www.modelscope.cn/posts/435591",
            final="https://www.modelscope.cn/posts/435591",
            title="魔搭社区「魔粒体系」正式上线！",
            auth=["登录 / 注册"],
        ))
        self.assertEqual(level, "warn")
        self.assertIn("文档", why)

    def test_docs_subdomain_is_doc(self):
        level, _ = CHECK.classify(rec(
            url="https://monkeycode.docs.baizhi.cloud/node/019d",
            title="MonkeyCode 积分说明",
        ))
        self.assertEqual(level, "warn")

    def test_login_redirect_is_ok(self):
        level, why = CHECK.classify(rec(
            url="https://console.nace.ai/",
            final="https://console.nace.ai/login",
            title="Sign in | Console",
        ))
        self.assertEqual(level, "ok")
        self.assertIn("登录", why)

    def test_404_is_fail(self):
        level, why = CHECK.classify(rec(title="出错了-404"))
        self.assertEqual(level, "fail")

    def test_empty_page_is_fail(self):
        level, _ = CHECK.classify(rec(body_len=12))
        self.assertEqual(level, "fail")

    def test_page_without_any_control_warns(self):
        level, why = CHECK.classify(rec(title="某活动介绍", body_head="这是一段介绍文字。"))
        self.assertEqual(level, "warn")

    def test_console_entry_is_ok(self):
        level, _ = CHECK.classify(rec(console=["Dashboard"]))
        self.assertEqual(level, "ok")


class OffersParseTest(unittest.TestCase):
    def test_every_offer_has_a_url_and_a_mode(self):
        items = CHECK.read_offers()
        self.assertGreaterEqual(len(items), 20)
        for item in items:
            self.assertTrue(item["url"].startswith("http"), item["id"])
            self.assertIn(item["mode"], ("signin", "auto", "passive", "link"), item["id"])

    def test_ids_unique_and_client_names_launchable(self):
        items = CHECK.read_offers()
        ids = [i["id"] for i in items]
        self.assertEqual(len(ids), len(set(ids)), "id 重复会让领取记录串味")
        # app 会直接进 `open -a`，名字里不能有路径或分号。
        for item in items:
            if item["app"]:
                self.assertRegex(item["app"], r"^[\w\u4e00-\u9fa5][\w\u4e00-\u9fa5 .+-]{0,39}$", item["id"])


if __name__ == "__main__":
    unittest.main()
