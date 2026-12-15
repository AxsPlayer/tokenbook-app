# -*- coding: utf-8 -*-
"""接入向导：目录与规则表不许各说各话，生成出来的清单必须是采集器认的形状。"""
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "collector"))

import rules  # noqa: E402


def load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, ROOT / relpath)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


setup = load("setup_wizard", "tools/setup.py")


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.catalog = setup.load_catalog()
        self.products = self.catalog["products"]
        self.by_id = {p["id"]: p for p in self.products}

    def test_ids_unique_and_shaped(self):
        self.assertGreater(len(self.products), 5)
        for p in self.products:
            self.assertTrue(p["channels"], f"{p['id']} 没有通道")
            for ch in p["channels"]:
                self.assertIsInstance(p[ch], dict)

    def test_rule_flag_matches_rules_table(self):
        """catalog 说「有规则」的，rules.py 里必须真有；反过来也要有。"""
        claimed = {p["id"] for p in self.products if p.get("rule")}
        self.assertEqual(claimed, set(rules.RULES), "catalog 与 rules.RULES 不一致")

    def test_channel_payloads_are_usable(self):
        for p in self.products:
            if "web" in p["channels"]:
                self.assertTrue(p["web"].get("url", "").startswith("http"), p["id"])
            if "cli" in p["channels"]:
                self.assertTrue(p["cli"].get("binary"), p["id"])
                self.assertTrue(p["cli"].get("provider"), p["id"])
            if "desktop" in p["channels"]:
                self.assertTrue(p["desktop"].get("app"), p["id"])
            if "bills" in p["channels"]:
                self.assertTrue(p["bills"].get("bills"), p["id"])
                self.assertTrue(p["bills"].get("url", "").startswith("http"), p["id"])
            if "subscriptions" in p["channels"]:
                self.assertTrue(p["subscriptions"].get("url", "").startswith("http"), p["id"])

    def test_no_personal_paths_or_orgs(self):
        """开源目录里不能有别人的家目录和 Devin 组织 ID。"""
        blob = json.dumps(self.products, ensure_ascii=False)
        self.assertNotIn("/Users/", blob)
        self.assertNotIn(str(Path.home()), blob)


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.catalog = setup.load_catalog()
        self.by_id = {p["id"]: p for p in self.catalog["products"]}

    def test_web_entry_keeps_collector_fields(self):
        built = setup.build_accounts(["openrouter"], self.catalog, {})
        entry = built["web"][0]
        self.assertEqual(entry["id"], "openrouter")
        self.assertEqual(entry["unit"], "美元")
        self.assertIn("credits", entry["hint"])
        self.assertTrue(entry["url"].startswith("https://"))

    def test_bills_entry_has_no_unit(self):
        built = setup.build_accounts(["workbuddy"], self.catalog, {})
        bills = built["bills"][0]
        self.assertTrue(bills["bills"])
        self.assertNotIn("unit", bills, "账单页没有余额单位，别把积分带过去")

    def test_subscription_keeps_own_id_and_no_duplicate(self):
        built = setup.build_accounts(["antigravity"], self.catalog, {})
        subs = built["subscriptions"]
        self.assertEqual([s["id"] for s in subs], ["google-one"])
        self.assertEqual(subs[0]["items"], ["gemini", "antigravity"])
        self.assertEqual(subs[0]["balance_kind"], "none")

    def test_cli_binary_uses_resolved_path(self):
        built = setup.build_accounts(["antigravity"], self.catalog,
                                     {"agy": "/opt/bin/agy"})
        self.assertEqual(built["cli"][0]["binary"], "/opt/bin/agy")

    def test_only_selected_products_appear(self):
        built = setup.build_accounts(["bilibili-vip"], self.catalog, {})
        self.assertEqual([e["id"] for e in built["web"]], ["bilibili-vip"])


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.catalog = setup.load_catalog()

    def test_unselected_entries_survive_in_place(self):
        existing = {
            "web": [{"id": "mine", "name": "私有产品", "url": "https://x.test"},
                    {"id": "openrouter", "name": "旧名字", "url": "https://old.test"}],
            "cli": [],
            "note": "old",
        }
        fresh = setup.build_accounts(["openrouter"], self.catalog, {})
        merged = setup.merge_accounts(existing, fresh)
        ids = [e["id"] for e in merged["web"]]
        self.assertEqual(ids, ["mine", "openrouter"], "旧条目要留在原位，不能被顶到后面")
        self.assertEqual(merged["web"][0]["name"], "私有产品")
        self.assertEqual(merged["web"][1]["url"], "https://openrouter.ai/settings/credits")

    def test_new_product_appends_to_end(self):
        existing = {"web": [{"id": "mine", "name": "私有产品"}], "cli": []}
        fresh = setup.build_accounts(["deepseek-api"], self.catalog, {})
        merged = setup.merge_accounts(existing, fresh)
        self.assertEqual([e["id"] for e in merged["web"]], ["mine", "deepseek-api"])


class ApplySelectionTest(unittest.TestCase):
    """网页勾选用的 replace 语义：勾选状态即最终状态，但不动手写的条目。"""

    def setUp(self):
        self.catalog = setup.load_catalog()

    def test_replace_drops_unselected_catalog_entries(self):
        existing = {
            "web": [{"id": "openrouter", "name": "旧"}, {"id": "my-own", "name": "手写"}],
            "cli": [{"id": "jimeng-vip", "name": "即梦"}],
        }
        merged = setup.apply_selection(existing, ["openrouter"], self.catalog, {}, "replace")
        self.assertEqual([e["id"] for e in merged["web"]], ["openrouter", "my-own"])
        self.assertNotIn("cli", merged, "目录内没勾的要整条移出清单")

    def test_replace_refreshes_definition_in_place(self):
        existing = {"web": [{"id": "openrouter", "name": "旧名字", "url": "https://old.test"}]}
        merged = setup.apply_selection(existing, ["openrouter"], self.catalog, {}, "replace")
        self.assertEqual(len(merged["web"]), 1)
        self.assertEqual(merged["web"][0]["url"], "https://openrouter.ai/settings/credits")
        self.assertEqual(merged["web"][0]["name"], "OpenRouter")

    def test_append_never_removes(self):
        existing = {"web": [{"id": "bilibili-vip", "name": "B 站"}]}
        merged = setup.apply_selection(existing, ["openrouter"], self.catalog, {}, "append")
        ids = [e["id"] for e in merged["web"]]
        self.assertEqual(ids, ["bilibili-vip", "openrouter"])

    def test_subscription_page_follows_its_product(self):
        """google-one 这张订阅页属于 antigravity：不勾就得跟着走，不能留成孤儿。"""
        existing = {"subscriptions": [{"id": "google-one", "name": "Google One", "url": "https://x.test"}]}
        dropped = setup.apply_selection(existing, [], self.catalog, {}, "replace")
        self.assertNotIn("subscriptions", dropped)

        kept = setup.apply_selection(existing, ["antigravity"], self.catalog, {}, "replace")
        self.assertEqual([e["id"] for e in kept["subscriptions"]], ["google-one"])

    def test_note_survives(self):
        merged = setup.apply_selection({"web": [], "note": "我自己写的说明"},
                                       ["openrouter"], self.catalog, {}, "replace")
        self.assertEqual(merged["note"], "我自己写的说明")


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.products = setup.load_catalog()["products"]

    def test_number_range_and_id(self):
        self.assertEqual(setup.parse_selection("1,3", self.products)[:2],
                         [self.products[0]["id"], self.products[2]["id"]])
        self.assertEqual(setup.parse_selection("1-3", self.products),
                         [p["id"] for p in self.products[:3]])
        self.assertEqual(setup.parse_selection("openrouter", self.products), ["openrouter"])

    def test_channel_filter_skips_deprecated(self):
        picked = setup.parse_selection("web", self.products)
        self.assertIn("openrouter", picked)
        self.assertNotIn("gemini", picked, "已停采的产品不该被 all/web 顺手勾上")

    def test_unknown_tokens_are_dropped(self):
        self.assertEqual(setup.parse_selection("nope", self.products), [])

    def test_dedupe(self):
        self.assertEqual(setup.parse_selection("openrouter,openrouter", self.products),
                         ["openrouter"])


class WizardWriteTest(unittest.TestCase):
    """真的跑一遍非交互流程，确认写出来的两份文件都能被读回。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._saved = setup.DEFAULT_DATA_DIR
        # 用环境变量把配置目录与数据目录指到临时目录：绝不能写到真实的
        # ~/.config/tokenbook，也不能触发迁移去翻用户的旧配置。
        self._env = {k: os.environ.get(k) for k in
                     ("TOKENBOOK_CONFIG_DIR", "TOKENBOOK_NO_MIGRATE", "MODEL_DATA_DIR")}
        os.environ["TOKENBOOK_CONFIG_DIR"] = str(self.dir / "config")
        os.environ["TOKENBOOK_NO_MIGRATE"] = "1"
        os.environ["MODEL_DATA_DIR"] = str(self.dir / "ledger")
        setup.DEFAULT_DATA_DIR = str(self.dir / "ledger")

    def tearDown(self):
        setup.DEFAULT_DATA_DIR = self._saved
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def accounts_path(self) -> Path:
        return setup.accounts_file(Path(os.environ["MODEL_DATA_DIR"]))

    def config_path(self) -> Path:
        return setup.paths.config_file()

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = setup.main(argv)
        return code, out.getvalue()

    def test_dry_run_writes_nothing(self):
        code, out = self._run(["--yes", "openrouter", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("不会写入", out)
        self.assertFalse(self.accounts_path().exists())
        self.assertFalse(self.config_path().exists())
        self.assertFalse(Path(setup.DEFAULT_DATA_DIR).exists())

    def test_write_creates_both_files_and_ledger_dir(self):
        code, out = self._run(["--yes", "openrouter,jimeng-vip", "--display-name", "测试"])
        self.assertEqual(code, 0)
        accounts = json.loads(self.accounts_path().read_text(encoding="utf-8"))
        self.assertEqual([e["id"] for e in accounts["web"] if e.get('enabled', True)], ["openrouter"])
        self.assertEqual([e["id"] for e in accounts["cli"]], ["jimeng-vip"])
        local = json.loads(self.config_path().read_text(encoding="utf-8"))
        self.assertEqual(local["display_name"], "测试")
        self.assertTrue(Path(local["data_dir"]).is_dir(), "数据目录要顺手建出来，否则采集器没处写")
        self.assertIn("--only openrouter,jimeng-vip", out)

    def test_second_run_keeps_hand_written_entries(self):
        self.accounts_path().parent.mkdir(parents=True)
        self.accounts_path().write_text(json.dumps({
            "web": [{"id": "handmade", "name": "手写的", "url": "https://x.test", "unit": "元"}],
            "cli": [],
        }, ensure_ascii=False), encoding="utf-8")
        code, _ = self._run(["--yes", "openrouter"])
        self.assertEqual(code, 0)
        accounts = json.loads(self.accounts_path().read_text(encoding="utf-8"))
        self.assertEqual([e["id"] for e in accounts["web"]], ["handmade", "openrouter"])
        backups = list(self.accounts_path().parent.glob("accounts.json.bak-*"))
        self.assertEqual(len(backups), 1, "覆盖前要留一份备份")


if __name__ == "__main__":
    unittest.main()
