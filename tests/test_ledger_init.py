"""空账本第一次采集：不许崩，也不许白跑。

开源之后，新人配好清单、点「跑一轮」，数据目录里通常还没有 billing.json。
原来这里直接 read_text 抛 FileNotFoundError，用户见到的第一样东西是堆栈；
就算不崩，writeback 也只更新「已存在的条目」，空账本永远是空的——
清单配好了、采集也跑了、页面还是什么都没有。
"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "collector"))

spec = importlib.util.spec_from_file_location("collect_init", ROOT / "tools" / "collector" / "collect.py")
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)


class LedgerInitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._saved = collect.BILLING
        collect.BILLING = self.tmp / "store" / "billing.json"

    def tearDown(self):
        collect.BILLING = self._saved

    def test_missing_ledger_is_created_with_items(self):
        results = [
            {"id": "openrouter", "name": "OpenRouter", "value": 12.5,
             "unit": "美元", "status": "已核验", "note": "读到了"},
            {"id": "workbuddy", "name": "WorkBuddy", "value": 760,
             "unit": "积分", "status": "已核验"},
        ]
        changed = collect.writeback(results, {"web": [{"id": "openrouter", "name": "OpenRouter"}]})
        self.assertEqual(changed, 2)
        self.assertTrue(collect.BILLING.is_file())

        data = json.loads(collect.BILLING.read_text(encoding="utf-8"))
        ids = [i["id"] for i in data["items"]]
        self.assertEqual(ids, ["openrouter", "workbuddy"])
        self.assertEqual(data["items"][0]["balance"]["value"], 12.5)
        # 顶层字段必须齐：服务端缺字段会当成损坏的账本，而不是空账本。
        for key in ("schema", "verified_at", "display_timezone", "honesty", "items"):
            self.assertIn(key, data)
        self.assertIsNotNone(data["verified_at"])

    def test_existing_ledger_is_not_reseeded(self):
        collect.BILLING.parent.mkdir(parents=True)
        collect.BILLING.write_text(json.dumps({
            "schema": "model-billing/1", "verified_at": None,
            "display_timezone": "Asia/Shanghai", "honesty": "x",
            "items": [{"id": "openrouter", "name": "OpenRouter",
                       "balance": {"status": "已核验", "value": 1, "unit": "美元", "as_of": "2026-01-01T00:00:00+08:00"}}],
        }), encoding="utf-8")

        collect.writeback([{"id": "openrouter", "value": 9, "unit": "美元", "status": "已核验"}],
                          {"web": [{"id": "openrouter"}]})
        data = json.loads(collect.BILLING.read_text(encoding="utf-8"))
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["balance"]["value"], 9)

    def test_first_write_leaves_no_broken_backup(self):
        collect.writeback([{"id": "x", "value": 1, "unit": "元", "status": "已核验"}], {})
        backups = list(self.tmp.glob("store/billing.json.bak-*"))
        self.assertEqual(backups, [])


if __name__ == "__main__":
    unittest.main()
