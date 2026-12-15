#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评估判分器与聚合逻辑的单元测试：覆盖 6 维题库、连续 0-100 计分、帕累托前沿与通道范围。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import evals  # noqa: E402


class CodeCasesGraderTest(unittest.TestCase):
    def setUp(self):
        self.task = evals.suite_by_id("code-debug")["tasks"][0]  # bugfix-ledger-engine

    def test_partial_cases_produce_continuous_score(self):
        buggy = (
            "```python\n"
            "from decimal import Decimal, ROUND_HALF_UP\n"
            "def solve(ops, fx_rates):\n"
            "    bal = {}\n"
            "    for op in ops:\n"
            "        u = op['user']\n"
            "        rate = Decimal(str(fx_rates.get(op['currency'], '1')))\n"
            "        fen = int((Decimal(str(op['amount'])) * rate * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))\n"
            "        bal[u] = bal.get(u, 0) + (fen if op['type'] != 'charge' else -fen)\n"
            "    return {'balances_fen': bal, 'rejected': [], 'duplicates': 0}\n"
            "```"
        )
        score, reason = evals.grade_python_cases(self.task, buggy)
        self.assertGreater(score, 0.0, reason)
        self.assertLess(score, 1.0, reason)

    def test_no_code_block_fails(self):
        score, reason = evals.grade_python_cases(self.task, "直接用 Decimal 算就行。")
        self.assertEqual(score, 0.0)
        self.assertIn("代码块", reason)


class JsonChecksGraderTest(unittest.TestCase):
    def test_null_anti_hallucination_enforced(self):
        task = next(t for t in evals.suite_by_id("logic-hard")["tasks"] if t["id"] == "unsolvable-trap")
        good = {"total_return_pct": 15.0, "max_drawdown_pct": 6.0, "sharpe_ratio": None, "calmar_ratio": None, "has_missing_data": True}
        s1, r1 = evals.grade_json_checks(task, json.dumps(good))
        self.assertEqual(s1, 1.0, r1)
        hallu = {"total_return_pct": 15.0, "max_drawdown_pct": 6.0, "sharpe_ratio": 1.8, "calmar_ratio": 10.0, "has_missing_data": True}
        s2, r2 = evals.grade_json_checks(task, json.dumps(hallu))
        self.assertAlmostEqual(s2, 0.6, places=2, msg=r2)

    def test_quotes_in_source_continuous(self):
        task = next(t for t in evals.suite_by_id("invest-deep")["tasks"] if t["id"] == "multi-source-conflict")
        ok = {
            "revenue_yi": 24.8,
            "gross_margin_pct": 36.4,
            "q1_guidance_risk": True,
            "evidence_quotes": ["全年实现营业收入 24.80 亿元", "综合毛利率 36.4%"],
        }
        s1, r1 = evals.grade_json_checks(task, json.dumps(ok, ensure_ascii=False))
        self.assertEqual(s1, 1.0, r1)
        bad = dict(ok, evidence_quotes=["全年实现营业收入 24.80 亿元", "编造的引文"])
        s2, r2 = evals.grade_json_checks(task, json.dumps(bad, ensure_ascii=False))
        self.assertAlmostEqual(s2, 0.8, places=2, msg=r2)


class WritingAuditGraderTest(unittest.TestCase):
    def setUp(self):
        self.task = evals.suite_by_id("writing-taste")["tasks"][0]

    def test_cliche_and_fabrication_deduct_points(self):
        text = (
            "值得注意的是，某公司三季度营收大增45%，但经营现金流净额为-1.2亿，应收账款同比暴增118%，"
            "研发费用资本化率升至48%。这一系列异常信号不容忽视，较上半年风险明显放大，账面增长缺乏真金白银支撑，"
            "利润含金量存疑，建议直接列为高风险标的并回避。"
        )
        score, reason = evals.grade_writing_audit(self.task, text)
        self.assertLess(score, 0.7, reason)
        self.assertIn("套话", reason)

    def test_sharp_clean_memo_passes(self):
        text = (
            "直接给结论：这份财报偏空，建议立刻回避，不要赌反弹。公司三季度营收虽然同比大增45%，"
            "但货款根本没收回来。经营现金流净额已经恶化到-1.2亿，应收账款却同比暴增118%，"
            "这是典型的放宽信用期压货冲收入。更刺眼的是研发费用资本化率从12%骤升到48%，"
            "明显靠会计腾挪硬撑账面利润。高增速背后全是水分，现阶段风险远大于机会。"
        )
        score, reason = evals.grade_writing_audit(self.task, text)
        self.assertEqual(score, 1.0, reason)


class UiAndArchAuditTest(unittest.TestCase):
    def test_ui_audit_penalizes_ai_purple_and_missing_script(self):
        task = evals.suite_by_id("ui-aesthetic")["tasks"][0]
        bad_html = "```html\n<style>body{background:#6366f1;}</style><div>温度</div>\n```"
        score, reason = evals.grade_ui_audit(task, bad_html)
        self.assertLess(score, 0.5, reason)
        self.assertIn("踩雷", reason)

    def test_arch_audit_continuous_coverage(self):
        task = evals.suite_by_id("product-arch")["tasks"][0]
        partial = {
            "tenant_isolation": "服务端校验 tenant_id 和角色权限",
            "payment_idempotency": "使用 out_trade_no 唯一索引去重",
            "oversell_control": "乐观锁",
            "state_machine": "状态机",
            "reconciliation": "定时对账",
            "top_risks": ["风险1"],
        }
        score, reason = evals.grade_arch_audit(task, json.dumps(partial, ensure_ascii=False))
        self.assertGreater(score, 0.5, reason)
        self.assertLess(score, 1.0, reason)


class SummaryTest(unittest.TestCase):
    def test_continuous_average_and_pareto(self):
        results = []
        for i in range(6):
            results.append({"target": "a", "suite": "code-debug", "task": f"t{i}", "ok": True, "score": 0.75, "elapsed_ms": 100, "usage": {"credits": 0.5}})
            results.append({"target": "b", "suite": "code-debug", "task": f"t{i}", "ok": True, "score": 0.90, "elapsed_ms": 100, "usage": {"credits": 0.15}})
            results.append({"target": "c", "suite": "code-debug", "task": f"t{i}", "ok": True, "score": 0.70, "elapsed_ms": 80, "usage": {"credits": 0.0}})
        by_id = {r["target"]: r for r in evals.summarize(results)}
        self.assertAlmostEqual(by_id["a"]["accuracy"], 0.75, places=3)
        self.assertTrue(by_id["b"]["is_pareto"])
        self.assertTrue(by_id["c"]["is_pareto"])
        self.assertFalse(by_id["a"]["is_pareto"])


class SuiteShapeTest(unittest.TestCase):
    def test_six_dimensions_and_valid_graders(self):
        suites = evals.load_suites()
        self.assertEqual(len(suites), 6, "应包含 6 大维度题库")
        for suite in suites:
            for task in suite["tasks"]:
                where = f"{suite['id']}/{task['id']}"
                self.assertIn(task["grader"], evals.GRADERS, f"{where} 没有判分器")
                self.assertTrue(task.get("prompt"), f"{where} 缺 prompt")

    def test_no_duplicate_ids(self):
        ids = [(s["id"], t["id"]) for s in evals.load_suites() for t in s["tasks"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_targets_include_codebuddy_models_and_devin(self):
        offered = {t["id"] for t in evals.targets()}
        self.assertTrue(any(i.startswith("codebuddy:") for i in offered))
        self.assertIn("devin-cli", offered)


if __name__ == "__main__":
    unittest.main()
