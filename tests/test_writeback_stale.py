"""读数与「为什么是这个数」的说明不能互相打架。

live_source_reason 有两种写法：一种是解释（「官方用量页核验了已用百分比」），
另一种是失败记录（「本轮规则未命中…保留 12-02 的值」）。后者是上一轮留下的，
这一轮真读到了就必须清掉，否则卡片上写着 95.1%、旁边还写着「抓取失败」，
看的人只会以为数字是旧的。

last_known_balance 同理：它只在「上次没读到」时才有意义。
"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "collector"))

spec = importlib.util.spec_from_file_location("collect_stale", ROOT / "tools" / "collector" / "collect.py")
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)


def ledger_item(**over):
    base = {
        "id": "antigravity",
        "name": "Google Antigravity",
        "balance": {"status": "已核验", "value": 99.1, "unit": "百分比",
                    "as_of": "2026-12-12T00:30:30-08:00", "note": "旧读数"},
    }
    base.update(over)
    return base


class StaleReasonTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._saved = collect.BILLING
        collect.BILLING = self.tmp / "store" / "billing.json"
        collect.BILLING.parent.mkdir(parents=True)

    def tearDown(self):
        collect.BILLING = self._saved

    def _write(self, item):
        collect.BILLING.write_text(json.dumps({
            "schema": "model-billing/1", "verified_at": None,
            "display_timezone": "Asia/Shanghai", "honesty": "x",
            "items": [item],
        }, ensure_ascii=False), encoding="utf-8")

    def _read(self):
        return json.loads(collect.BILLING.read_text(encoding="utf-8"))["items"][0]

    def test_success_clears_previous_failure_note(self):
        self._write(ledger_item(
            live_source_reason="本轮规则未命中且该档不调兜底，保留 2026-12-02 的核验余额。 抓取失败：agy statusLine 未返回 quota JSON",
            last_known_balance={"status": "历史记录", "value": 56.6, "unit": "百分比"},
        ))
        collect.writeback([{"id": "antigravity", "value": 95.1, "unit": "百分比", "status": "已核验"}],
                          {"cli": [{"id": "antigravity"}]})
        got = self._read()
        self.assertEqual(got["balance"]["value"], 95.1)
        self.assertNotIn("live_source_reason", got)
        self.assertNotIn("last_known_balance", got)

    def test_explanatory_reason_is_kept(self):
        """「官方用量页核验了…」是解释，不是失败记录，不能顺手删掉。"""
        reason = "官方用量页核验了已用百分比与重置标签；未见付费方案。"
        self._write(ledger_item(id="gemini", live_source_reason=reason))
        collect.writeback([{"id": "gemini", "value": 100, "unit": "百分比", "status": "已核验"}],
                          {"web": [{"id": "gemini"}]})
        self.assertEqual(self._read().get("live_source_reason"), reason)

    def test_verified_never_keeps_history_value(self):
        """已核验 + 历史值是自相矛盾的组合，收尾时要收敛掉（哪怕这条本轮没被读到）。"""
        self._write(ledger_item(
            last_known_balance={"status": "历史记录", "value": 56.6, "unit": "百分比"},
        ))
        collect.writeback([], {"cli": [{"id": "antigravity"}]})
        got = self._read()
        self.assertEqual(got["balance"]["value"], 99.1)
        self.assertNotIn("last_known_balance", got)

    def test_unread_round_still_records_reason(self):
        """没读到的这一轮要照旧写原因——别把清理逻辑做成「全都删」。"""
        self._write(ledger_item())
        collect.writeback([{"id": "antigravity", "keep_previous": True,
                            "note": "抓取失败：agy statusLine 未返回 quota JSON"}],
                          {"cli": [{"id": "antigravity"}]})
        got = self._read()
        self.assertEqual(got["balance"]["value"], 99.1)   # 保留上次核验值
        self.assertIn("保留", got.get("live_source_reason") or "")


if __name__ == "__main__":
    unittest.main()
