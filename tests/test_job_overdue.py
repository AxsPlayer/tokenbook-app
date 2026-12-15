# -*- coding: utf-8 -*-
"""「计划时点过了没跑」不能刚过点就喊。

2026-12-12 01:30，invest-mirror 的 A 股日更到点触发，74ms 就跑完了；
可面板在那一分钟里挂着「漏跑 · 计划时点过了没跑」，一分钟后自己消失。
原因是判定只比「上次运行时刻」和「最近的已过计划时刻」，没有任何宽限：
launchd 触发到这一笔写进日志之间，last 还是上一轮，必然被判成没跑。

这类红点最坏的地方不是误报一次，是让人开始不信整块面板。
"""
import importlib.util
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

spec = importlib.util.spec_from_file_location("schedule_monitor_job", ROOT / "tools" / "schedule_monitor.py")
sm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sm)

JOB = {
    "job_kind": "timer",
    "schedule": {
        "type": "calendar",
        "specs": [{"Hour": 1, "Minute": 30}, {"Hour": 2, "Minute": 30},
                  {"Hour": 3, "Minute": 30}, {"Hour": 6, "Minute": 30}],
    },
    "status": {},
}


def local(*args):
    """按本机时区造时刻，跟 _calendar_prev 用同一个钟。"""
    return datetime(*args).astimezone()


class OverdueGraceTest(unittest.TestCase):
    def test_just_after_slot_is_not_missed(self):
        now = local(2026, 12, 12, 1, 31, 0)
        rows = [{"t": local(2026, 12, 11, 22, 30, 3).isoformat(), "status": "ok", "code": 0}]
        got = sm._job_stats("com.example.app.daily", rows, JOB, now)
        self.assertFalse(got["overdue"])
        self.assertIsNotNone(got["due_at"])

    def test_running_job_is_not_missed(self):
        now = local(2026, 12, 12, 1, 45, 0)
        rows = [{"t": local(2026, 12, 11, 22, 30, 3).isoformat(), "status": "ok", "code": 0}]
        job = {**JOB, "status": {"state": "running", "pid": 1234}}
        self.assertFalse(sm._job_stats("x", rows, job, now)["overdue"])

    def test_later_slot_still_covers(self):
        """17:30 没跑、18:30 还在前面时不能报漏——后一槽就是为它准备的兜底。"""
        now = local(2026, 12, 12, 1, 55, 0)
        rows = [{"t": local(2026, 12, 11, 22, 30, 3).isoformat(), "status": "ok", "code": 0}]
        self.assertFalse(sm._job_stats("x", rows, JOB, now)["overdue"])

    def test_really_missed_after_last_slot(self):
        """当天最后一个槽位（06:30）过了还没跑，才是真漏。"""
        now = local(2026, 12, 12, 6, 45, 0)
        rows = [{"t": local(2026, 12, 11, 22, 30, 3).isoformat(), "status": "ok", "code": 0}]
        self.assertTrue(sm._job_stats("x", rows, JOB, now)["overdue"])

    def test_single_slot_job_reports_right_away(self):
        """只有一个槽位的任务没有兜底，过了宽限期就该报。"""
        job = {**JOB, "schedule": {"type": "calendar", "specs": [{"Hour": 6, "Minute": 30}]}}
        now = local(2026, 12, 12, 6, 45, 0)
        rows = [{"t": local(2026, 12, 11, 6, 30, 3).isoformat(), "status": "ok", "code": 0}]
        self.assertTrue(sm._job_stats("x", rows, job, now)["overdue"])

    def test_ran_on_time_is_not_missed(self):
        now = local(2026, 12, 12, 1, 40, 0)
        rows = [{"t": local(2026, 12, 12, 1, 30, 3).isoformat(), "status": "ok", "code": 0}]
        self.assertFalse(sm._job_stats("x", rows, JOB, now)["overdue"])


if __name__ == "__main__":
    unittest.main()
