"""从零起步的账本目录。

开源之后，新人手上只有代码：数据目录是空的，工作台要六个文件才渲染，
仓库里那份是**标明为示例**的账本，拷过来就是对着别人的余额做决定。
这里守住初始化脚本的几条底线：结构要全、校验要过、已有数字一个都不许动。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import init_ledger as LEDGER  # noqa: E402
import validate_data  # noqa: E402

CATALOG = {
    "products": [
        {"id": "billing-a", "name": "Billing A", "kind": "wallet", "unit": "美元"},
        {"id": "quota-b", "name": "Quota B", "kind": "quota", "unit": "积分"},
        {"id": "expiry-c", "name": "Expiry C", "kind": "expiry", "unit": "到期日"},
    ]
}
ACCOUNTS = {
    "web": [{"id": "billing-a", "name": "Billing A（额度页）", "unit": "美元"}],
    "cli": [{"id": "quota-b", "name": "Quota B"}],
    "subscriptions": [{"id": "shared-page", "name": "Shared Page", "items": ["quota-b"]}],
    "bills": [{"id": "billing-a", "name": "Billing A 账单"}],
}


class InitLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data = self.tmp / "ledger"
        self.catalog = self.tmp / "catalog.json"
        self.accounts = self.tmp / "accounts.json"
        self.catalog.write_text(json.dumps(CATALOG, ensure_ascii=False), encoding="utf-8")
        self.accounts.write_text(json.dumps(ACCOUNTS, ensure_ascii=False), encoding="utf-8")

    def init(self, **kw):
        return LEDGER.init_ledger(
            self.data,
            accounts_path=self.accounts,
            catalog_path=self.catalog,
            **kw,
        )

    def read(self, name):
        return json.loads((self.data / name).read_text(encoding="utf-8"))

    def test_fresh_dir_becomes_a_valid_ledger(self):
        report = self.init()
        self.assertTrue(report["ok"], report["errors"])
        for name in LEDGER.LEDGER_FILES:
            self.assertTrue((self.data / name).is_file(), name)
        # 空目录起步的账本必须过校验器，否则页面开着、校验一直红着。
        self.assertEqual([str(i) for i in validate_data.validate_all(self.data)], [])

    def test_items_follow_the_account_list_not_the_page_list(self):
        self.init()
        ids = [i["id"] for i in self.read("billing.json")["items"]]
        # 同一个产品在 web/bills 两个入口里，账本只登记一条；
        # subscriptions 那一段是「这几个产品的订阅时间在这一页」，不是账户。
        self.assertEqual(ids, ["billing-a", "quota-b"])
        self.assertNotIn("shared-page", ids)

    def test_unread_account_claims_nothing(self):
        self.init()
        item = self.read("billing.json")["items"][0]
        self.assertEqual(item["balance"]["status"], "未核验")
        self.assertIsNone(item["balance"]["value"])
        # 没读过套餐页就说免费，是替用户下结论；null 在页面显示「付费待核验」。
        self.assertIsNone(item["paying"])
        # 只有到期日的产品没有余额可读，写成「未核验」会永远黄着。
        self.assertEqual(self.read("billing.json")["items"][1]["balance"]["status"], "未核验")

    def test_expiry_products_are_not_marked_unverified(self):
        catalog = json.loads(self.catalog.read_text(encoding="utf-8"))
        catalog["products"].append({"id": "expiry-c", "name": "Expiry C", "kind": "expiry", "unit": "到期日"})
        self.catalog.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
        accounts = json.loads(self.accounts.read_text(encoding="utf-8"))
        accounts["web"].append({"id": "expiry-c", "name": "Expiry C"})
        self.accounts.write_text(json.dumps(accounts, ensure_ascii=False), encoding="utf-8")

        self.init()
        item = {i["id"]: i for i in self.read("billing.json")["items"]}["expiry-c"]
        self.assertEqual(item["balance"]["status"], "不适用")

    def test_second_run_changes_nothing(self):
        self.init()
        before = {n: (self.data / n).read_bytes() for n in LEDGER.LEDGER_FILES}
        report = self.init()
        self.assertEqual(report["created"], [])
        self.assertEqual(report["items_added"], 0)
        for name, blob in before.items():
            self.assertEqual((self.data / name).read_bytes(), blob, name)

    def test_missing_account_is_appended_and_verified_numbers_survive(self):
        self.init()
        billing = self.read("billing.json")
        billing["items"][0]["balance"] = {
            "status": "已核验", "value": 42.5, "unit": "美元", "as_of": "2026-12-01T09:00:00+08:00",
        }
        billing["items"] = billing["items"][:1]  # 只留 billing-a，模拟「先建账本、后勾产品」
        (self.data / "billing.json").write_text(json.dumps(billing, ensure_ascii=False), encoding="utf-8")

        report = self.init()
        self.assertEqual(report["items_added"], 1)
        items = {i["id"]: i for i in self.read("billing.json")["items"]}
        self.assertIn("quota-b", items)
        # 追加不能动已有的核验值。
        self.assertEqual(items["billing-a"]["balance"]["value"], 42.5)

    def test_broken_billing_file_is_left_alone(self):
        self.data.mkdir(parents=True)
        (self.data / "billing.json").write_text("{ broken", encoding="utf-8")
        report = self.init()
        self.assertFalse(report["ok"])
        self.assertEqual((self.data / "billing.json").read_text(encoding="utf-8"), "{ broken")
        self.assertTrue(any("billing.json" in e for e in report["errors"]))

    def test_no_accounts_still_produces_structure(self):
        self.accounts.write_text("{}", encoding="utf-8")
        report = self.init()
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["items_total"], 0)
        self.assertEqual([str(i) for i in validate_data.validate_all(self.data)], [])

    def test_empty_flag_skips_accounts(self):
        report = self.init(empty=True)
        self.assertEqual(report["items_total"], 0)
        self.assertEqual([str(i) for i in validate_data.validate_all(self.data)], [])


if __name__ == "__main__":
    unittest.main()
