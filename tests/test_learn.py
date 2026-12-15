"""自学习规则：兜底成功 → 固化正则 → 下次规则直接命中。"""
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "collector"))
import rules  # noqa: E402

spec = importlib.util.spec_from_file_location("collect", ROOT / "tools/collector" / "collect.py")
collect = importlib.util.module_from_spec(spec)
sys.modules["collect"] = collect
spec.loader.exec_module(collect)

ACCOUNT = {"id": "listenhub", "name": "ListenHub", "unit": "积分"}
QUOTE = "积分 100 积分 · 0 免费生图额度"
PAGE = "积分 100 积分 · 0 免费生图额度\n积分详情\n"


class LearnTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        # 规则文件是运行期状态，住在数据目录；单测注入临时路径，
        # 绝不能让 setUp 去 unlink 真实账本旁边的 learned_rules.json。
        self.learned = self.tmp / "learned_rules.json"
        rules.LEARNED_PATH = self.learned
        self.outdir = self.tmp / "run"
        self.outdir.mkdir()
        (self.outdir / "listenhub.agent.txt").write_text(PAGE)
        (self.outdir / "listenhub.txt").write_text(PAGE)
        rules._learned_cache = None

    def tearDown(self):
        rules.LEARNED_PATH = None
        rules._learned_cache = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_derive_pattern_matches_page(self):
        cand = collect._derive_pattern(QUOTE, 100.0)
        self.assertIsNotNone(cand)
        self.assertIn("100", PAGE)
        import re
        m = re.search(cand["pattern"], PAGE)
        self.assertIsNotNone(m)
        self.assertEqual(rules._to_float(m.group(1)), 100.0)

    def test_learn_then_rule_hits(self):
        accounts = {"web": [ACCOUNT], "desktop": []}
        llm = [{"id": "listenhub", "status": "已核验", "value": 100, "quote": QUOTE}]
        self.assertEqual(collect.learn_from_agent(accounts, llm, self.outdir), ["listenhub"])
        saved = json.loads(rules.LEARNED_PATH.read_text())
        self.assertIn("listenhub", saved)
        rules._learned_cache = None
        got = rules.apply_learned(ACCOUNT, PAGE)
        self.assertIsNotNone(got)
        self.assertEqual(got["value"], 100.0)

    def test_no_quote_no_rule(self):
        accounts = {"web": [ACCOUNT], "desktop": []}
        llm = [{"id": "listenhub", "status": "已核验", "value": 100, "quote": "积分"}]
        self.assertEqual(collect.learn_from_agent(accounts, llm, self.outdir), [])

    def test_disabled_after_three_misses(self):
        rules.save_learned({"listenhub": {"pattern": "积分\\s*(\\d+)\\s*积分",
                                          "unit": "积分", "hits": 0, "misses": 0}})
        for _ in range(3):
            rules.mark_result("listenhub", False)
        self.assertTrue(rules.load_learned()["listenhub"]["disabled"])
        self.assertIsNone(rules.apply_learned(ACCOUNT, PAGE))


if __name__ == "__main__":
    unittest.main()
