# -*- coding: utf-8 -*-
"""分档调度与临时产物清理：小时档不能被自己挡住，也不能顶掉每日完整轮。"""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "collector"))

spec = importlib.util.spec_from_file_location("should_run", ROOT / "tools/collector" / "should_run.py")
should_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(should_run)

import collect  # noqa: E402


def write_run(scratch: Path, when: datetime, *, tier="hourly", complete=False, png=True):
    d = scratch / when.strftime("%Y%m%d-%H%M%S")
    d.mkdir(parents=True)
    (d / "run-complete.json").write_text(json.dumps(
        {"finished_at": (when + timedelta(seconds=90)).isoformat(), "complete": complete, "tier": tier}
    ))
    (d / "workbuddy.txt").write_text("余额 1,234")
    if png:
        (d / "workbuddy.png").write_bytes(b"\x89PNG" + b"0" * 4096)
    return d


class GateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.scratch = self.tmp / "scratch" / "collect"
        self.scratch.mkdir(parents=True)
        self.now = datetime.now().astimezone().replace(microsecond=0)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_hourly_waits_for_window(self):
        """上一轮 30 分钟前 → 跳过；56 分钟前 → 跑（余量 5 分钟）。"""
        write_run(self.scratch, self.now - timedelta(minutes=30))
        run, reason = should_run.decide(self.tmp, self.now, None, "hourly", 60)
        self.assertFalse(run, reason)

        import shutil
        shutil.rmtree(self.scratch)
        self.scratch.mkdir(parents=True)
        write_run(self.scratch, self.now - timedelta(minutes=56))
        run, reason = should_run.decide(self.tmp, self.now, None, "hourly", 60)
        self.assertTrue(run, reason)

    def test_interval_counts_from_start_not_finish(self):
        """60 分钟窗口按开始时刻算：上一轮跑了 110 秒也不该把下一轮挡掉。"""
        d = self.now - timedelta(minutes=60)
        path = write_run(self.scratch, d)
        (path / "run-complete.json").write_text(json.dumps(
            {"finished_at": (d + timedelta(seconds=110)).isoformat(), "complete": False, "tier": "hourly"}
        ))
        run, reason = should_run.decide(self.tmp, self.now, None, "hourly", 60)
        self.assertTrue(run, reason)

    def test_slow_tier_independent_of_hourly(self):
        """小时档刚跑过，慢变档不该被它带偏。"""
        write_run(self.scratch, self.now - timedelta(minutes=5), tier="hourly")
        run, _ = should_run.decide(self.tmp, self.now, None, "slow", 360)
        self.assertTrue(run)
        run, _ = should_run.decide(self.tmp, self.now, None, "hourly", 60)
        self.assertFalse(run)

    def test_hourly_run_does_not_satisfy_daily(self):
        """小时轮是部分通道（complete=false），不能被当成当天例行已做。"""
        write_run(self.scratch, self.now.replace(hour=13, minute=4), tier="hourly", complete=False)
        after = self.now.replace(hour=14, minute=0)
        run, reason = should_run.decide(self.tmp, after, (13, 0), "daily", None)
        self.assertTrue(run, reason)

    def test_daily_complete_blocks_same_day(self):
        write_run(self.scratch, self.now.replace(hour=13, minute=4), tier="daily", complete=True)
        after = self.now.replace(hour=20, minute=0)
        run, reason = should_run.decide(self.tmp, after, (13, 0), "daily", None)
        self.assertFalse(run, reason)

    def test_old_marker_without_tier_is_daily(self):
        """升级前的老标记没有 tier，不能被当成小时档跑过。"""
        d = self.now - timedelta(minutes=10)
        path = write_run(self.scratch, d, tier="hourly")
        (path / "run-complete.json").write_text(json.dumps(
            {"finished_at": d.isoformat(), "complete": True}
        ))
        run, _ = should_run.decide(self.tmp, self.now, None, "hourly", 60)
        self.assertTrue(run)


class CompleteTest(unittest.TestCase):
    def test_only_daily_counts_as_complete(self):
        """小时档恰好试遍所选账户，也不能冒充「当天例行做完了」。"""
        self.assertFalse(collect.run_is_complete("hourly", {"web": [1] * 15}, 15, 15))
        self.assertFalse(collect.run_is_complete("slow", {"bills": [1]}, 15, 1))
        self.assertTrue(collect.run_is_complete("daily", {"web": [1] * 15}, 15, 15))
        self.assertFalse(collect.run_is_complete("daily", {"web": [1] * 2}, 15, 2))
        self.assertFalse(collect.run_is_complete("daily", {}, 15, 0))


class PruneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old_scratch = collect.SCRATCH
        collect.SCRATCH = self.tmp / "collect"
        collect.SCRATCH.mkdir(parents=True)
        self.now = time.time()

    def tearDown(self):
        import shutil

        collect.SCRATCH = self.old_scratch
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, days_old, png=True, tier="daily", sec=0):
        stamp = self.now - days_old * 86400 - sec
        d = collect.SCRATCH / datetime.fromtimestamp(stamp).strftime("%Y%m%d-%H%M%S")
        d.mkdir(parents=True, exist_ok=True)
        (d / "run-complete.json").write_text(json.dumps({"tier": tier}))
        (d / "a.txt").write_text("证据")
        if png:
            (d / "a.png").write_bytes(b"x" * 1000)
        os.utime(d, (stamp, stamp))
        if png:
            os.utime(d / "a.png", (stamp, stamp))
        return d

    def test_retention_differs_by_tier(self):
        """小时档一天 24 轮，7 天就够；每日档带桌面证据，留 90 天。"""
        hourly_old = self._run(days_old=8, tier="hourly")
        daily_old = self._run(days_old=8, tier="daily", sec=60)
        ancient = self._run(days_old=100, tier="daily")
        collect.prune_scratch(None, "daily")
        self.assertFalse(hourly_old.exists(), "小时档 8 天前的轮次应删掉")
        self.assertTrue((daily_old / "a.txt").exists(), "每日档 8 天前的文本证据要留（90 天）")
        self.assertFalse(ancient.exists(), "超过 90 天的每日轮次删掉")

    def test_old_run_removed_and_stale_png_dropped(self):
        old = self._run(days_old=8, tier="hourly")
        mid = self._run(days_old=3, tier="daily", sec=30)
        fresh = self._run(days_old=0, tier="daily")
        collect.prune_scratch(None, "daily")
        self.assertFalse(old.exists(), "8 天前的小时轮目录应删掉")
        self.assertTrue((mid / "a.txt").exists(), "文本证据保留")
        self.assertFalse((mid / "a.png").exists(), "48 小时前的截图应删掉")
        self.assertTrue((fresh / "a.png").exists(), "新截图保留 48 小时")

    def test_non_evidence_tier_drops_own_shots(self):
        """小时档即使误截了图，收尾也要删掉。"""
        d = self._run(days_old=0)
        collect.prune_scratch(d, "hourly")
        self.assertEqual(list(d.glob("*.png")), [])
        self.assertTrue((d / "a.txt").exists())

    def test_tool_dirs_untouched(self):
        tool = collect.SCRATCH / "_reparse"
        tool.mkdir()
        (tool / "weekly_usage.json").write_text("{}")
        stamp = self.now - 30 * 86400
        os.utime(tool, (stamp, stamp))
        collect.prune_scratch(None, "daily")
        self.assertTrue(tool.exists(), "下划线目录是工具产物，不按轮次删")


if __name__ == "__main__":
    unittest.main()
