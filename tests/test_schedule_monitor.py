# -*- coding: utf-8 -*-
"""定时任务监控的解析与汇总：日志一行、计划一句、曲线一格，都不能靠猜。

这里测的都是纯函数：解析统一日志、翻译 plist 计划、按事件算状态，以及
「配置里写了什么 → 页面上叫什么名字」。不启动 launchd，也不读本机日志——
那些在测试机上必然不一样。

任务名/项目/仓库位置来自 ~/.config/tokenbook/schedule-meta.json（不属于代码），
所以涉及元数据的用例一律把配置目录指到临时目录，绝不读开发机上的那份。
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import schedule_meta as meta_mod  # noqa: E402
import schedule_monitor as sm  # noqa: E402

SH = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=SH)


def line(ts, label, rest):
    return f"{ts} Df launchd[1:9b5a9d] [gui/501/{label} [12345]:] {rest}"


class PlistIsolation(unittest.TestCase):
    def test_malformed_or_non_mapping_job_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "third-party.plist"
            for content in (b'<plist><string>A & B</string></plist>', b'<plist><array/></plist>'):
                path.write_bytes(content)
                self.assertIsNone(sm._load_plist_job(path, "agent"))


class ConfigSandbox(unittest.TestCase):
    """把配置目录指到临时目录，并且每次换一份配置就清掉缓存。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.config_dir = Path(self._tmp.name)
        self.env = mock.patch.dict(os.environ, {"TOKENBOOK_CONFIG_DIR": str(self.config_dir)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(sm._repo_cache.clear)
        sm._meta_cache["meta"] = None
        sm._meta_cache["stamp"] = None
        self.addCleanup(self._reset_meta)

    def _reset_meta(self):
        sm._meta_cache["meta"] = None
        sm._meta_cache["stamp"] = None

    def write_config(self, data) -> Path:
        target = self.config_dir / meta_mod.FILE_NAME
        target.write_text(
            data if isinstance(data, str) else json.dumps(data, ensure_ascii=False),
            encoding="utf-8",
        )
        sm._meta_cache["meta"] = None
        sm._meta_cache["stamp"] = None
        return target


class ParseLogTest(unittest.TestCase):
    def test_exit_zero_is_ok_and_duration_parsed(self):
        ev = sm.parse_log_lines([line("2026-12-03 08:37:13.584", "com.example.job",
                                      "exited due to exit(0), ran for 297234ms")], tz=SH)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["status"], "ok")
        self.assertEqual(ev[0]["code"], 0)
        self.assertEqual(ev[0]["dur_ms"], 297234)
        self.assertEqual(ev[0]["t"], "2026-12-03T08:37:13+08:00")

    def test_nonzero_exit_is_failure(self):
        ev = sm.parse_log_lines([line("2026-12-03 08:37:13.000", "com.example.job",
                                      "exited due to exit(1), ran for 1.9s")], tz=SH)
        self.assertEqual(ev[0]["status"], "fail")
        self.assertEqual(ev[0]["code"], 1)
        self.assertEqual(ev[0]["dur_ms"], 1900)

    def test_sigterm_is_aborted_not_failed(self):
        """改配置重启会留一条 SIGTERM。把它算失败，失败面板永远清不空。"""
        ev = sm.parse_log_lines([line("2026-12-03 06:49:05.000", "com.example.svc",
                                      "exited due to SIGTERM | sent by launchd[1], ran for 243849ms")], tz=SH)
        self.assertEqual(ev[0]["status"], "aborted")
        self.assertEqual(ev[0]["signal"], "SIGTERM")

    def test_crash_signal_is_failure(self):
        ev = sm.parse_log_lines([line("2026-12-03 06:49:05.000", "com.example.svc",
                                      "exited due to SIGSEGV | ran for 12ms")], tz=SH)
        self.assertEqual(ev[0]["status"], "fail")

    def test_label_filter_and_unknown_lines(self):
        rows = [
            line("2026-12-03 08:00:00.000", "com.a", "exited due to exit(0), ran for 1ms"),
            line("2026-12-03 08:00:01.000", "com.b", "exited due to exit(0), ran for 1ms"),
            "2026-12-03 08:00:02.000 Df launchd[1:aa] [gui/501/com.c [1]:] service state: exited",
            "",
        ]
        ev = sm.parse_log_lines(rows, labels={"com.b"}, tz=SH)
        self.assertEqual([e["label"] for e in ev], ["com.b"])

    def test_timezone_conversion(self):
        pst = ZoneInfo("America/Los_Angeles")
        ev = sm.parse_log_lines([line("2026-12-03 08:37:13.000", "com.a",
                                      "exited due to exit(0), ran for 1ms")], tz=pst)
        # 08:37 太平洋时间 = 次日 00:37 北京（冬令时 -8）
        self.assertEqual(ev[0]["t"], "2026-12-04T00:37:13+08:00")


class ScheduleTextTest(unittest.TestCase):
    def test_daily_and_weekday_and_hourly(self):
        daily = sm._calendar_text([sm._expand_spec({"Hour": 13, "Minute": 0})], SH)
        # 单个钟点必须带「每天」：光写 13:00，看不出是每天跑还是只跑一次。
        self.assertEqual(daily["text"], "每天 13:00")
        weekly = sm._calendar_text([sm._expand_spec({"Weekday": 0, "Hour": 8, "Minute": 10})], SH)
        self.assertEqual(weekly["text"], "每周日 08:10")
        hourly = sm._calendar_text([sm._expand_spec({"Minute": 40})], SH)
        self.assertIn("每小时第 40 分", hourly["text"])

    def test_multiple_times_collapse_to_the_first(self):
        """一天多个钟点 ≠ 一天干四遍活：后者是「正点 + 补跑槽位」。

        01:30 跑，失败不落戳，于是 02:30/03:30/06:30 天然成了三次重试。
        主行全列出来会让人以为在跑四轮。
        """
        specs = [sm._expand_spec({"Hour": h, "Minute": 30}) for h in (1, 2, 3, 6)]
        info = sm._calendar_text(specs, SH)
        self.assertEqual(info["text"], "每天 01:30")
        # 其余时点不能丢：副行要用「共 N 个时点」交代，抽屉里还要列全。
        self.assertEqual(len(info["clocks"]), 4)

    def test_weekday_with_two_times_keeps_both(self):
        # 有星期条件时两个钟点是真的跑两次（周几 × 几点），不折叠。
        specs = [sm._expand_spec({"Weekday": 0, "Hour": h, "Minute": 0}) for h in (8, 20)]
        self.assertEqual(sm._calendar_text(specs, SH)["text"], "每周日 08:00 / 20:00")

    def test_builtin_names_do_not_repeat_the_frequency(self):
        """名字说「抓什么」，频率归计划列。名字里再挂一个「· 每小时」是噪音。

        只拦「· 每 X」「每 N 分钟/小时」这类拼接，不误伤「每日简报」这种产品名。
        """
        import re
        pattern = re.compile(r"[·・]\s*每|每\s*\d+\s*(分钟|小时|秒)")
        for label, name in meta_mod.BUILTIN_JOB_NAMES.items():
            self.assertIsNone(pattern.search(name), f"{label} 的名字里还带着频率：{name}")

    def test_beijing_clock_is_carried_alongside_local(self):
        text = sm._calendar_text([sm._expand_spec({"Hour": 13, "Minute": 0})], ZoneInfo("America/Los_Angeles"))
        clock = text["clocks"][0]
        self.assertEqual(clock["local"], "13:00")
        self.assertNotEqual(clock["local"], clock["beijing"])

    def test_next_occurrence_skips_today_when_passed(self):
        nxt = sm._calendar_next([sm._expand_spec({"Hour": 9, "Minute": 0})], NOW.astimezone(SH))
        self.assertIsNotNone(nxt)
        self.assertGreater(nxt, NOW.astimezone(SH))

    def test_cron_text(self):
        self.assertEqual(sm._cron_text("*/15", "*", "*", "*", "*"), "每 15 分钟")
        self.assertEqual(sm._cron_text("0", "*", "*", "*", "*"), "每小时第 00 分")


class StatsTest(unittest.TestCase):
    def _job(self, **kw):
        job = {
            "label": "com.test.job", "kind": "launchd", "job_kind": "timer",
            "status": {"loaded": True, "state": "not running", "pid": None, "runs": 12, "last_exit": 0},
            "schedule": {"type": "interval", "interval_seconds": 3600, "specs": []},
        }
        job.update(kw)
        return job

    def _event(self, minutes_ago, status="ok", dur=1000, code=0):
        t = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        return {"t": t.astimezone(SH).isoformat(timespec="seconds"),
                "ms_at": int(t.timestamp() * 1000), "label": "com.test.job",
                "status": status, "code": code, "signal": None, "dur_ms": dur}

    def test_counts_and_streak(self):
        rows = [self._event(200), self._event(120, "fail", 500, 1), self._event(30, "fail", 700, 2)]
        stats = sm._job_stats("com.test.job", rows, self._job())
        self.assertEqual(stats["runs_24h"], 3)
        self.assertEqual(stats["fails_24h"], 2)
        self.assertEqual(stats["streak_fail"], 2)
        self.assertEqual(stats["last_status"], "fail")
        self.assertEqual(stats["runs_total"], 12)
        self.assertEqual(stats["last_duration_text"], "700ms")

    def test_aborted_is_not_counted_as_failure(self):
        rows = [self._event(200), self._event(30, "aborted", 100, None)]
        stats = sm._job_stats("com.test.job", rows, self._job())
        self.assertEqual(stats["fails_24h"], 0)
        self.assertEqual(stats["streak_fail"], 0)
        self.assertEqual(stats["success_rate_7d"], 1.0)

    def test_launchd_last_exit_covers_jobs_without_events(self):
        job = self._job(status={"loaded": True, "state": "not running", "pid": None, "runs": 3, "last_exit": 2})
        stats = sm._job_stats(job["label"], [], job)
        self.assertEqual(stats["last_status"], "fail")
        self.assertEqual(stats["last_basis"], "launchd")
        self.assertIsNone(stats["last_at"])

    def test_overdue_when_interval_missed(self):
        rows = [self._event(600)]
        stats = sm._job_stats("com.test.job", rows, self._job())
        self.assertTrue(stats["overdue"])

    def test_short_aborts_count_as_churn(self):
        """70 秒就被 SIGTERM 一次：失败计数是 0，但这就是循环。"""
        rows = [self._event(8, "aborted", 72_000), self._event(6, "aborted", 77_000),
                self._event(4, "aborted", 81_000), self._event(20, "ok", 600_000)]
        stats = sm._job_stats("com.test.job", rows, self._job())
        self.assertEqual(stats["churn_10m"], 3)

    def test_long_lived_aborts_are_not_churn(self):
        # 正常开发里改完代码手动重启一次，进程活了几分钟才被换掉：不算循环。
        rows = [self._event(9, "aborted", 480_000), self._event(3, "aborted", 900_000)]
        stats = sm._job_stats("com.test.job", rows, self._job())
        self.assertEqual(stats["churn_10m"], 0)

    def test_churn_ignores_restarts_outside_the_ten_minute_window(self):
        # 一天里改八次代码、每次都重启：分散在几小时里，不该攒成一个「循环」。
        rows = [self._event(m, "aborted", 40_000) for m in (15, 40, 90, 150, 200)]
        stats = sm._job_stats("com.test.job", rows, self._job())
        self.assertEqual(stats["churn_10m"], 0)

    def test_relay_skip_is_not_a_run(self):
        """186ms 的退出如果日志里写着「[skip] … 本次不重复采集」，就不是空跑。

        判据只看时长时，每小时一次的正常让路会被当成「什么都没干」。
        两种写法都要认：带时刻的窗口跳过，和不带时刻的撞锁让路。
        """
        now = datetime.now(timezone.utc)
        stamp = now.astimezone(SH).strftime("%Y-%m-%d %H:%M:%S")
        rows = [self._event(1, dur=186)]
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "collector.log"
            log.write_text(
                f"[run] {stamp} 上次完整采集 12-09 13:07 → 开始采集\n"
                f"[skip] {stamp} 小时档上一轮 08:00 → 本次不重复采集\n"
                f"[run] {stamp} 上次完整采集 12-09 13:07 → 开始采集\n"
                "[skip] 已有采集在跑（pid=33234 始于 2026-12-10T12:58:51-08:00），本次退出，不动账本\n",
                encoding="utf-8")
            with mock.patch.object(sm, "SYSTEM_TZ", SH):
                stats = sm._job_stats("com.test.job", rows, self._job(out_path=str(log)))
            self.assertTrue(stats["last_was_skip"])
            self.assertIn("让路", stats["last_skip_reason"])
            # 时刻对不上的旧 [skip] 不能拿来豁免这一次
            old = (now - timedelta(hours=5)).astimezone(SH).strftime("%Y-%m-%d %H:%M:%S")
            log.write_text(f"[skip] {old} 上次完整采集 12-09 13:07 → 本次不重复采集\n", encoding="utf-8")
            with mock.patch.object(sm, "SYSTEM_TZ", SH):
                self.assertFalse(sm._job_stats("com.test.job", rows, self._job(out_path=str(log)))["last_was_skip"])

    def _calendar_job(self, plist_mtime=None):
        """一天一次、计划时点定在「半小时前」的任务，好让 prev 一定落在今天。"""
        local = datetime.now(timezone.utc).astimezone(sm.SYSTEM_TZ) - timedelta(minutes=30)
        job = self._job(
            job_kind="timer",
            status={"loaded": True, "state": "not running", "pid": None, "runs": 9, "last_exit": 0},
            schedule={"type": "calendar", "interval_seconds": None,
                      "specs": [{"Hour": local.hour, "Minute": local.minute}]},
        )
        if plist_mtime is None:
            return job, None
        tmp = tempfile.NamedTemporaryFile("w", suffix=".plist", delete=False)
        tmp.write("<plist/>")
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        os.utime(tmp.name, (plist_mtime.timestamp(), plist_mtime.timestamp()))
        job["plist"] = tmp.name
        return job, tmp.name

    def test_calendar_miss_is_overdue(self):
        job, _ = self._calendar_job()
        rows = [self._event(600)]
        self.assertTrue(sm._job_stats(job["label"], rows, job)["overdue"])

    def test_calendar_miss_repaired_by_rewritten_plist(self):
        """改计划之后那个「过去的时点」是旧时刻表的格子，不是漏跑。

        12-06 把三个任务的 plist 从本机 07:10 挪到 15:10 对齐北京 07:10，
        改完比北京 07:10 还晚五个小时，三个任务当天一起被误标成逾期。
        """
        job, _ = self._calendar_job(plist_mtime=datetime.now(timezone.utc))
        rows = [self._event(600)]
        self.assertFalse(sm._job_stats(job["label"], rows, job)["overdue"])

    def test_calendar_miss_still_overdue_when_plist_is_old(self):
        # 计划是三天前定的，今天的时点确实该跑没跑——免责只对「刚改完」那一格生效。
        old = datetime.now(timezone.utc) - timedelta(days=3)
        job, _ = self._calendar_job(plist_mtime=old)
        rows = [self._event(600)]
        self.assertTrue(sm._job_stats(job["label"], rows, job)["overdue"])

    def test_state_word_prioritises_failure(self):
        job = self._job()
        stats = {"streak_fail": 2, "overdue": True, "last_status": "fail"}
        self.assertEqual(sm._status_word(job, stats), "failing")


class SeriesTest(unittest.TestCase):
    def test_partial_first_bucket_is_dropped(self):
        now = datetime.now(timezone.utc)
        earliest = now - timedelta(hours=5, minutes=20)
        events = [{
            "t": earliest.astimezone(SH).isoformat(timespec="seconds"),
            "ms_at": int(earliest.timestamp() * 1000),
            "label": "com.a", "status": "ok",
        }]
        series = sm._bucket_series(events, {"com.a"}, "24h", now)
        self.assertEqual(len(series), 23, "第一格只覆盖了 40 分钟，应当被丢掉")
        total = sum(p["total"] for p in series)
        self.assertEqual(total, 1)

    def test_high_frequency_jobs_can_be_excluded(self):
        now = datetime.now(timezone.utc)
        events = [{
            "t": now.astimezone(SH).isoformat(timespec="seconds"),
            "ms_at": int(now.timestamp() * 1000),
            "label": "com.a", "status": "ok",
        }]
        self.assertEqual(sum(p["total"] for p in sm._bucket_series(events, {"com.b"}, "24h", now)), 0)


class BuiltinMetadataTest(ConfigSandbox):
    """没有任何配置时也要能用：本工作台与第三方软件自带识别，其余归「未归类」。"""

    def test_self_jobs_are_grouped_by_kind(self):
        self.assertEqual(sm._module_of("com.tokenbook.collect", "timer"), "workbench.collect")
        self.assertEqual(sm._module_of("com.tokenbook.serve", "service"), "workbench.runtime")
        self.assertEqual(sm._project_of("workbench.collect"), "workbench")

    def test_third_party_is_recognised_without_config(self):
        self.assertEqual(sm._module_of("com.google.GoogleUpdater.wake", "timer"), "vendor.update")
        self.assertEqual(sm._module_of("io.github.clash-verge.helper", "service"), "vendor.proxy")
        self.assertEqual(sm._module_of("com.sogou.inputmethod.assist", "service"), "vendor.input")
        self.assertEqual(sm._project_of("vendor.other"), "vendor")

    def test_unknown_third_party_does_not_pretend_to_be_yours(self):
        # 没配过、也不认识的任务：进「其他后台服务」，不能说是「你的未归类任务」。
        self.assertEqual(sm._module_of("com.unknownvendor.helper", "service"), "vendor.other")
        self.assertEqual(
            sm._module_of("com.unknownvendor.helper", "service",
                          ["/Library/PrivilegedHelperTools/com.unknownvendor.helper"]),
            "vendor.other",
        )

    def test_script_under_home_reads_as_yours(self):
        # 没配置时唯一能用的线索：跑的是主目录里的脚本，基本就是自己写的任务。
        home = str(Path.home())
        self.assertEqual(
            sm._module_of("com.acme.sync", "timer", ["/bin/bash", f"{home}/code/acme/sync.sh"]),
            "other.custom",
        )

    def test_app_helper_under_library_stays_third_party(self):
        # ~/Library 是 App 辅助进程的地盘，不能因为「在主目录里」就认成自己的脚本。
        home = str(Path.home())
        self.assertEqual(
            sm._module_of("com.vendor.helper", "service",
                          [f"{home}/Library/Application Support/VendorApp/helper"]),
            "vendor.other",
        )

    def test_looks_own_ignores_relative_and_system_paths(self):
        self.assertFalse(sm._looks_own(["python3", "-m", "app"]))
        self.assertFalse(sm._looks_own(["/usr/local/bin/thing"]))
        self.assertFalse(sm._looks_own(None))

    def test_empty_config_is_not_an_error(self):
        loaded = meta_mod.load()
        self.assertFalse(loaded.configured)
        self.assertEqual(loaded.error, "")
        self.assertEqual([p["key"] for p in loaded.projects][-1], "other")

    def test_auto_name_strips_prefix_and_splits(self):
        # 没配名字时按 label 拆：不编意思，只把点分段摊开。
        self.assertEqual(sm._short_name("com.example.backup.daily"), "example · backup · daily")
        self.assertEqual(sm._short_name("agent-autoloop"), "agent-autoloop")

    def test_builtin_name_wins_for_self_jobs(self):
        self.assertEqual(sm._short_name("com.tokenbook.serve"), "工作台服务（当前页面）")


class CustomMetadataTest(ConfigSandbox):
    """配置能覆盖到什么程度：项目、子模块、任务名、前缀规则、单条覆盖。"""

    def setUp(self):
        super().setUp()
        self.write_config({
            "schema": "tokenbook-schedule/v1",
            "prefixes": ["com.acme."],
            "projects": [
                {"key": "shop", "label": "小店", "note": "订单与库存"},
                {"key": "ops", "label": "运维", "note": ""},
            ],
            "modules": [
                {"key": "shop.order", "project": "shop", "label": "订单同步", "note": "每小时一次"},
                {"key": "ops.clean", "project": "ops", "label": "清理", "note": ""},
            ],
            "module_prefixes": {"com.acme.order.": "shop.order"},
            "jobs": {
                "com.acme.order.daily": {"name": "订单日更", "note": "拉昨天的订单", "order": 10},
                "com.acme.cleanup": {"name": "磁盘清理", "module": "ops.clean", "order": 5},
            },
        })
        sm._meta_cache["meta"] = None
        sm._meta_cache["stamp"] = None

    def test_prefix_rule_assigns_module(self):
        self.assertEqual(sm._module_of("com.acme.order.hourly", "timer"), "shop.order")

    def test_explicit_module_beats_prefix_rule(self):
        self.assertEqual(sm._module_of("com.acme.cleanup", "timer"), "ops.clean")

    def test_job_name_and_note_come_from_config(self):
        self.assertEqual(sm._short_name("com.acme.order.daily"), "订单日更")
        self.assertEqual(sm._module_of("com.acme.order.daily", "timer"), "shop.order")

    def test_own_unmatched_job_lands_in_unclassified(self):
        # 有自己的前缀、但没配模块：进「未归类」，而不是混进第三方软件里。
        self.assertEqual(sm._module_of("com.acme.mystery", "timer"), "other.custom")

    def test_projects_order_follows_config_and_other_stays_last(self):
        keys = [p["key"] for p in sm.meta().projects]
        self.assertEqual(keys[:2], ["shop", "ops"])
        self.assertEqual(keys[-1], "other")
        # 没在配置里点名的内置项目也不能丢。
        self.assertIn("workbench", keys)
        self.assertIn("vendor", keys)

    def test_builtin_projects_survive_a_partial_config(self):
        # 只写两个项目，不等于把「本工作台」删掉——抄漏一次不该少一块。
        self.assertIsNotNone(sm.meta().project_of("workbench"))

    def test_longest_prefix_wins(self):
        self.write_config({
            "module_prefixes": {
                "com.acme.": "other.custom",
                "com.acme.order.": "other.custom",
            },
            "modules": [{"key": "other.custom", "project": "other", "label": "未归类"}],
        })
        loaded = sm.meta()
        self.assertEqual(loaded.module_prefixes[0][0], "com.acme.order.")

    def test_job_order_is_applied(self):
        meta = sm.meta()
        self.assertEqual(meta.job("com.acme.cleanup")["order"], 5)
        self.assertEqual(meta.job("com.acme.order.daily")["order"], 10)


class BrokenConfigTest(ConfigSandbox):
    """配置写坏了：页面还能用，但要如实说「读不了」，不能装作没配过。"""

    def test_invalid_json_is_reported_and_falls_back(self):
        self.write_config("{ 这不是 json")
        loaded = meta_mod.load()
        self.assertTrue(loaded.error)
        self.assertFalse(loaded.configured)
        # 退回内置：本工作台的任务照样能分对组。
        self.assertEqual(sm._module_of("com.tokenbook.collect", "timer"), "workbench.collect")

    def test_non_object_root_is_reported(self):
        self.write_config("[1, 2, 3]")
        self.assertTrue(meta_mod.load().error)

    def test_dangling_module_does_not_lose_tasks(self):
        # 子模块指向一个没定义的项目：任务不能消失，项目要补出来。
        self.write_config({
            "modules": [{"key": "ghost.block", "project": "ghost", "label": "幽灵"}],
        })
        loaded = meta_mod.load()
        self.assertIsNotNone(loaded.module_of("ghost.block"))
        self.assertIsNotNone(loaded.project_of("ghost"))


class TemplateTest(ConfigSandbox):
    """--init 生成的模板：列全本机任务、名字留空、不覆盖已有配置。"""

    ROWS = [
        {"label": "com.acme.order.daily"},
        {"label": "com.google.GoogleUpdater.wake"},
        {"label": "cron #1"},
    ]

    def test_template_lists_labels_and_leaves_names_empty(self):
        data = meta_mod.template(self.ROWS)
        self.assertIn("com.acme.order.daily", data["jobs"])
        self.assertNotIn("cron #1", data["jobs"])
        # 名字留空，别替用户编一个像事实的名字。
        self.assertEqual(data["jobs"]["com.acme.order.daily"]["name"], "")
        # module 也留空：填了就把所有任务钉进「未归类」，内置识别失效。
        self.assertEqual(data["jobs"]["com.acme.order.daily"]["module"], "")

    def test_template_does_not_overwrite_by_default(self):
        target = self.config_dir / meta_mod.FILE_NAME
        meta_mod.write_template(target, self.ROWS)
        with self.assertRaises(FileExistsError):
            meta_mod.write_template(target, self.ROWS)

    def test_template_file_is_private(self):
        target = meta_mod.write_template(self.config_dir / meta_mod.FILE_NAME, self.ROWS)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)


class GroupSummaryTest(unittest.TestCase):
    """项目头 / 子模块头的数字：只算定时，常驻的「重启次数」不是工作量。"""

    def _job(self, label, kind, runs, fails=0, repo=None, state="ok", **kw):
        job = {
            "label": label, "job_kind": kind, "state": state, "repo": repo,
            "stats": {"runs_24h": runs, "fails_24h": fails},
        }
        job.update(kw)
        return job

    def test_service_restarts_do_not_inflate_runs(self):
        members = [self._job("a", "timer", 10, 1), self._job("b", "service", 99)]
        info = sm._group_summary(members)
        self.assertEqual((info["jobs"], info["timers"], info["services"]), (2, 1, 1))
        self.assertEqual(info["runs_24h"], 10)
        self.assertEqual(info["fails_24h"], 1)

    def test_high_frequency_jobs_are_not_counted(self):
        members = [
            self._job("a", "timer", 0),
            self._job("b", "timer", 500, high_freq=True),
        ]
        self.assertEqual(sm._group_summary(members)["runs_24h"], 0)

    def test_failing_counts_every_bad_state(self):
        members = [self._job("a", "timer", 1, state="failing"), self._job("b", "service", 0, state="ok")]
        self.assertEqual(sm._group_summary(members)["failing"], 1)

    def test_repos_are_deduped_and_put_the_majority_first(self):
        main = {"name": "app", "url": "https://github.com/example/app", "local": False}
        local = {"name": "本机脚本", "url": None, "local": True}
        members = [self._job(str(i), "timer", 0, repo=main) for i in range(3)]
        members.append(self._job("script", "timer", 0, repo=local))
        repos = sm._repos_of(members)
        self.assertEqual([r["name"] for r in repos], ["app", "本机脚本"])


class ServeEndpointTest(ConfigSandbox):
    """端口写进页面：这一页唯一的身份就是它，写错了人会照着关掉的地址去连。"""

    def tearDown(self):
        sm._serve_endpoint = None

    def test_only_the_serve_job_gets_the_listen_address(self):
        label = sm.meta().serve_label
        jobs = [
            {"label": label, "name": "工作台服务（当前页面）"},
            {"label": "com.tokenbook.collect", "name": "额度账单全量"},
        ]
        sm.set_serve_endpoint("127.0.0.1", 8770)
        serve = sm._stamp_serve(jobs)
        self.assertEqual(serve["url"], "http://127.0.0.1:8770/")
        self.assertEqual(jobs[0]["listen"], "127.0.0.1:8770")
        # 别的任务不该多出一行地址。
        self.assertNotIn("listen", jobs[1])

    def test_no_endpoint_means_no_field(self):
        # 命令行单独跑监控（没经过 server.py）时没有端口可言，字段就该缺席，
        # 前端会退回 location.port，而不是显示一个 0。
        jobs = [{"label": sm.meta().serve_label}]
        self.assertIsNone(sm._stamp_serve(jobs))
        self.assertNotIn("listen", jobs[0])
        self.assertIsNone(sm.serve_endpoint())

    def test_serve_label_is_configurable(self):
        # 换了进程名（launchd label）之后，端口还得贴在正确那一行上。
        self.write_config({"serve_label": "com.example.app.serve"})
        jobs = [{"label": "com.example.app.serve"}]
        sm.set_serve_endpoint("127.0.0.1", 9001)
        self.assertIsNotNone(sm._stamp_serve(jobs))
        self.assertEqual(jobs[0]["url"], "http://127.0.0.1:9001/")


class RepoAndPortTest(ConfigSandbox):
    """分类标题上的仓库链接、服务行上的端口——都得来自机器上的事实，不能靠猜。"""

    def setUp(self):
        super().setUp()
        self.repo = self.config_dir / "code"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "run.sh").write_text("#!/bin/sh\n")

    def test_walks_up_to_the_git_root(self):
        self.assertEqual(sm._repo_root(self.repo / "scripts" / "run.sh"), self.repo)
        self.assertIsNone(sm._repo_root("/bin/bash"))

    def test_repo_without_remote_reports_path_only(self):
        info = sm._repo_info(self.repo)
        self.assertEqual(info["name"], self.repo.name)
        self.assertIsNone(info["url"])

    def test_port_flag(self):
        args = ["/x/python", "-m", "app.server", "--port", "8765", "--db", "data/app.db"]
        self.assertEqual(sm._port_flag(args), 8765)
        self.assertEqual(sm._port_flag(["--port=9000"]), 9000)
        self.assertIsNone(sm._port_flag(["python", "-m", "app.server"]))
        # 参数写坏了不该抛异常，只当没读到。
        self.assertIsNone(sm._port_flag(["--port", "abc"]))

    def test_port_from_env(self):
        # 端口写在 plist 的 EnvironmentVariables 里，参数里没有 --port。
        # 只看参数会退回默认值，页面上那个地址点开就是死链。
        data = {"EnvironmentVariables": {"PORT": "8788", "PATH": "/usr/bin"}}
        self.assertEqual(sm._port_env(data), 8788)
        self.assertIsNone(sm._port_env({}))
        self.assertIsNone(sm._port_env({"EnvironmentVariables": {"PORT": "auto"}}))
        # 越界或 0 不当端口，否则页面上会印出 0.0.0.0:0 这种东西。
        self.assertIsNone(sm._port_env({"EnvironmentVariables": {"PORT": "0"}}))
        self.assertIsNone(sm._port_env({"EnvironmentVariables": {"PORT": "70000"}}))


class RepoAttributionTest(ConfigSandbox):
    """仓库是「改哪份代码」，不是「在哪个分类」。配置说了才算，没配就不编。"""

    def setUp(self):
        super().setUp()
        self.repo = self.config_dir / "app"
        (self.repo / ".git").mkdir(parents=True)

    def test_pinned_repo_wins(self):
        self.write_config({
            "repos": {"app": {"path": str(self.repo), "title": "我的产品"}},
            "jobs": {"com.acme.etl": {"name": "同步", "repo": "app"}},
        })
        info = sm._repo_for("com.acme.etl", [])
        self.assertEqual(info["path"], str(self.repo))
        self.assertEqual(info["title"], "我的产品")

    def test_local_script_does_not_fake_a_repo(self):
        self.write_config({
            "jobs": {"com.acme.helper": {"local": "一台机器上的脚本，没进仓库"}},
        })
        info = sm._repo_for("com.acme.helper", [])
        self.assertTrue(info["local"])
        self.assertIsNone(info["url"])
        self.assertEqual(info["name"], "本机脚本")
        self.assertIn("没进仓库", info["note"])

    def test_missing_repo_path_falls_back_instead_of_lying(self):
        # 配置里写了路径，但那台机器上没有这个目录：不许编一个仓库出来。
        self.write_config({
            "repos": {"gone": {"path": str(self.config_dir / "missing")}},
            "jobs": {"com.acme.etl": {"repo": "gone"}},
        })
        self.assertIsNone(sm._repo_for("com.acme.etl", []))

    def test_repo_name_follows_remote_not_local_folder(self):
        """目录还叫旧名字，仓库早改名了：以远端为准。"""
        import subprocess
        old = self.config_dir / "old-folder-name"
        old.mkdir()
        (old / ".git").mkdir()
        subprocess.run(["git", "-C", str(old), "init", "-q"], check=False)
        subprocess.run(
            ["git", "-C", str(old), "remote", "add", "origin",
             "https://github.com/example/new-repo-name.git"],
            check=False,
        )
        sm._repo_cache.clear()
        info = sm._repo_info(old)
        self.assertEqual(info["name"], "new-repo-name")
        self.assertEqual(info["url"], "https://github.com/example/new-repo-name")
        sm._repo_cache.clear()


class BeijingScheduleTest(unittest.TestCase):
    """计划列的大字号是北京时间，周任务跨午夜时星期必须一起挪。"""

    @unittest.skipUnless(
        sm.SYSTEM_TZ == ZoneInfo("America/Los_Angeles"), "本机时区不是太平洋时间"
    )
    def test_sunday_morning_runs_on_monday_in_beijing(self):
        spec = sm._expand_spec({"Weekday": 0, "Hour": 8, "Minute": 10})  # 本机周日 08:10
        text = sm._calendar_text(sm._beijing_specs([spec]), SH)["text"]
        self.assertEqual(text, "每周一 00:10")

    @unittest.skipUnless(
        sm.SYSTEM_TZ == ZoneInfo("America/Los_Angeles"), "本机时区不是太平洋时间"
    )
    def test_daily_early_morning_keeps_the_same_day(self):
        spec = sm._expand_spec({"Hour": 3, "Minute": 10})
        self.assertEqual(
            sm._calendar_text(sm._beijing_specs([spec]), SH)["text"], "每天 19:10"
        )


class ConfigHygieneTest(ConfigSandbox):
    """配置里的内容会被原样显示在页面上，脏数据不能把页面撑坏。"""

    def test_blank_fields_fall_back_to_key(self):
        self.write_config({"projects": [{"key": "app"}], "modules": [{"key": "app.etl"}]})
        loaded = sm.meta()
        self.assertEqual(loaded.project_of("app")["label"], "app")
        self.assertEqual(loaded.module_of("app.etl")["project"], "app")

    def test_non_dict_entries_are_ignored(self):
        self.write_config({"projects": ["oops", 3, None], "jobs": {"a": "oops"}})
        loaded = sm.meta()
        self.assertEqual(loaded.jobs, {})
        self.assertIsNotNone(loaded.project_of("workbench"))

    def test_wrong_order_type_is_ignored(self):
        self.write_config({"jobs": {"com.acme.a": {"order": "first"}}})
        self.assertNotIn("order", sm.meta().job("com.acme.a"))

    def test_config_is_reloaded_when_file_changes(self):
        # 改配置不该要求重启：mtime 变了，下一屏就换。
        self.write_config({"jobs": {"com.acme.a": {"name": "旧名字"}}})
        self.assertEqual(sm._short_name("com.acme.a"), "旧名字")
        target = self.config_dir / meta_mod.FILE_NAME
        target.write_text(json.dumps({"jobs": {"com.acme.a": {"name": "新名字"}}}), encoding="utf-8")
        os.utime(target, (1, 1))  # 拉开 mtime，避免同一秒内写入被判成没变
        self.assertEqual(sm._short_name("com.acme.a"), "新名字")


class HiddenDisabledTest(ConfigSandbox):
    """停用的任务默认不进清单：占着一行只会让人天天问「它是不是坏了」。"""

    def test_disabled_and_not_running_is_hidden(self):
        self.assertTrue(sm._is_hidden({"state": "disabled", "project": "upkeep"}))

    def test_still_running_is_not_hidden(self):
        # 停用只挡住下次自启，进程还在跑：藏起来就是藏住一个活着的东西。
        self.assertFalse(sm._is_hidden({"state": "running", "project": "upkeep"}))

    def test_vendor_services_stay_inside_their_fold(self):
        # 第三方软件整块收在脚注后面，「已停用」在里面是审计信息，不是噪音；
        # 跟着一起藏，脚注里的数量就和点开看到的对不上了。
        self.assertFalse(sm._is_hidden({"state": "disabled", "project": "vendor"}))


class MachineProjectTest(ConfigSandbox):
    """本机维护是这台机器的事，不该挂着某一个产品的仓库。"""

    def test_machine_flag_survives_config(self):
        self.write_config({"projects": [{"key": "upkeep", "label": "本机维护", "machine": True}]})
        self.assertTrue(sm.meta().project_of("upkeep")["machine"])

    def test_absent_flag_is_false(self):
        self.write_config({"projects": [{"key": "app", "label": "我的产品"}]})
        self.assertFalse(sm.meta().project_of("app")["machine"])

    def _payload(self, jobs):
        facts = {"jobs": jobs, "scanned": len(jobs), "skipped": 0}
        with mock.patch.object(sm, "discover_jobs", return_value=facts), \
             mock.patch.object(sm, "attach_status",
                               side_effect=lambda rows: [dict(r) for r in rows]), \
             mock.patch.object(sm, "_load_events", return_value=[]), \
             mock.patch.object(sm, "_read_meta", return_value={}), \
             mock.patch.object(sm, "_next_run", return_value={}):
            return sm.payload()

    def _job(self, label, project, module, **kw):
        job = {
            "id": "launchd:" + label, "kind": "launchd", "job_kind": "timer",
            "label": label, "name": label, "scope": "user", "group": "mine",
            "project": project, "module": module, "category": module,
            "domain": "gui/501", "plist": None, "command": None,
            "run_at_load": False, "keep_alive": False, "disabled": False,
            "high_freq": False, "out_path": None, "err_path": None,
            "schedule": {}, "listen": None, "url": None, "repo": None,
        }
        job.update(kw)
        return job

    def test_machine_project_drops_the_repo_header(self):
        repo = {"name": "demo-app", "title": "示例产品 · Demo", "path": "/tmp/demo-app",
                "url": "https://github.com/example/demo-app", "local": False}
        self.write_config({
            "projects": [{"key": "upkeep", "label": "本机维护", "machine": True}],
            "modules": [{"key": "upkeep.git", "project": "upkeep", "label": "仓库同步"}],
            "jobs": {"com.acme.sync": {"module": "upkeep.git"}},
        })
        data = self._payload([self._job("com.acme.sync", "upkeep", "upkeep.git", repo=repo)])
        project = next(p for p in data["projects"] if p["key"] == "upkeep")
        self.assertEqual(project["repos"], [])
        self.assertIsNone(project["repo"])
        # 抽屉里那条「代码在哪」还在：整块不挂仓库，不等于把出处抹掉。
        self.assertEqual(data["jobs"][0]["repo"]["name"], "demo-app")

    def test_normal_project_keeps_the_repo_header(self):
        repo = {"name": "app", "title": "", "path": "/tmp/app",
                "url": "https://github.com/example/app", "local": False}
        self.write_config({
            "projects": [{"key": "app", "label": "我的产品"}],
            "modules": [{"key": "app.etl", "project": "app", "label": "同步"}],
            "jobs": {"com.acme.etl": {"module": "app.etl"}},
        })
        data = self._payload([self._job("com.acme.etl", "app", "app.etl", repo=repo)])
        project = next(p for p in data["projects"] if p["key"] == "app")
        self.assertEqual([r["name"] for r in project["repos"]], ["app"])
        self.assertFalse(project["machine"])

    def test_hidden_job_leaves_the_counts_but_not_the_payload(self):
        self.write_config({
            "projects": [{"key": "app", "label": "我的产品"}],
            "modules": [{"key": "app.etl", "project": "app", "label": "同步"}],
            "jobs": {"com.acme.a": {"module": "app.etl"}, "com.acme.b": {"module": "app.etl"}},
        })
        data = self._payload([
            self._job("com.acme.a", "app", "app.etl"),
            self._job("com.acme.b", "app", "app.etl", disabled=True,
                      status={"loaded": False}),
        ])
        # 在册任务只算还在用的；数据本身留着，页面点开脚注还得能列出来。
        self.assertEqual(data["summary"]["jobs"], 1)
        self.assertEqual(len(data["jobs"]), 2)
        self.assertTrue(next(j for j in data["jobs"] if j["label"] == "com.acme.b")["hidden"])
        project = next(p for p in data["projects"] if p["key"] == "app")
        self.assertEqual(project["jobs"], 1)
        # 子模块的名字留着：展开以后那一行得回到自己的块里，不能被塞进「其他任务」。
        self.assertEqual([m["key"] for m in project["modules"]], ["app.etl"])


class CrashloopTest(unittest.TestCase):
    """常驻服务起来就死、被 KeepAlive 反复拉：必须单独叫出来，不能写成「已停止」。"""

    def _svc(self, **status):
        base = {"loaded": True, "state": "spawn scheduled", "pid": None, "last_exit": 1}
        base.update(status)
        return {"job_kind": "service", "status": base}

    def test_many_fails_with_last_fail_is_crashloop(self):
        job = self._svc()
        stats = {"fails_24h": 2300, "last_status": "fail"}
        self.assertEqual(sm._status_word(job, stats), "crashloop")

    def test_pid_present_during_respawn_still_crashloop(self):
        # launchd 刚拉起那一瞬也有 pid；不能因此显示成「运行中」
        job = self._svc(state="running", pid=123, uptime=3)
        self.assertEqual(sm._status_word(job, {"fails_24h": 40, "last_status": "fail"}), "crashloop")

    def test_stable_process_after_kill_is_recovered(self):
        """修复时 kill 旧进程留下 -15，launchd 接管的新进程已稳定跑了 10 分钟：算恢复。"""
        job = self._svc(state="running", pid=123, last_exit=-15, uptime=600)
        self.assertEqual(sm._status_word(job, {"fails_24h": 2359, "last_status": "aborted"}), "running")

    def test_recovered_service_is_not_crashloop(self):
        job = self._svc(state="running", pid=123, last_exit=0)
        self.assertEqual(sm._status_word(job, {"fails_24h": 2300, "last_status": "ok"}), "running")

    def test_few_restarts_are_not_crashloop(self):
        job = self._svc(state="not running")
        self.assertEqual(sm._status_word(job, {"fails_24h": 3, "last_status": "fail"}), "stopped")

    def test_old_burst_is_history_not_crashloop(self):
        """最后一次失败是八小时前、计数还压在 24 小时窗口里：那是历史，不是现在。

        不留这条，24 小时内每重启一次服务，页面就亮两分钟红灯喊「2,359 次」——
        重启本身是正常的，被它的历史计数判成崩溃循环才是异常。
        """
        job = self._svc(state="running", pid=123, uptime=20, last_exit=-15)
        stats = {"fails_24h": 2359, "last_status": "aborted",
                 "last_fail_at": (datetime.now(timezone.utc) - timedelta(hours=8)).isoformat()}
        self.assertEqual(sm._status_word(job, stats), "running")

    def test_recent_fail_after_restart_is_still_crashloop(self):
        # 刚被拉起来、20 秒前才失败过一次：循环还在，不能因为「进程在」就当没事。
        job = self._svc(state="running", pid=123, uptime=20, last_exit=1)
        stats = {"fails_24h": 40, "last_status": "fail",
                 "last_fail_at": (datetime.now(timezone.utc) - timedelta(seconds=20)).isoformat()}
        self.assertEqual(sm._status_word(job, stats), "crashloop")

    def test_restart_churn_is_crashloop_without_any_failure(self):
        """被反复 SIGTERM 杀掉也是循环：30 分钟换三次，一次「失败」都没有。

        例如 launchd 每 72~81 秒发一次 Terminated: 15，退出码是
        -15 走 aborted，不计失败，于是页面说「运行中」——它确实一直在跑，只是
        每过一分钟换一个进程。
        """
        job = self._svc(state="running", pid=123, uptime=40, last_exit=-15)
        stats = {"fails_24h": 0, "last_status": "aborted", "churn_10m": 5}
        self.assertEqual(sm._status_word(job, stats), "crashloop")

    def test_a_few_manual_restarts_are_not_crashloop(self):
        # 改代码顺手重启两三次：进程被换掉了，但不是循环，别亮红灯。
        job = self._svc(state="running", pid=123, uptime=40, last_exit=-15)
        stats = {"fails_24h": 0, "last_status": "aborted", "churn_10m": 4}
        self.assertEqual(sm._status_word(job, stats), "running")

    def test_parse_macos_etime(self):
        self.assertEqual(sm._parse_etime("03:40"), 220)
        self.assertEqual(sm._parse_etime("01:02:03"), 3723)
        self.assertEqual(sm._parse_etime("2-01:00:00"), 2 * 86400 + 3600)
        self.assertIsNone(sm._parse_etime(""))

    def test_timers_never_crashloop(self):
        job = {"job_kind": "timer", "status": {"loaded": True, "last_exit": 1}}
        self.assertNotEqual(sm._status_word(job, {"fails_24h": 99, "streak_fail": 99,
                                                   "last_status": "fail"}), "crashloop")


class FailureReasonTest(unittest.TestCase):
    """失败面板直接写一句原因：Traceback 只取最后那行异常。"""

    def _log(self, text):
        import tempfile
        fh = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8")
        fh.write(text); fh.close()
        self.addCleanup(lambda: Path(fh.name).unlink(missing_ok=True))
        return fh.name

    def test_python_traceback_picks_exception_line(self):
        path = self._log(
            "Traceback (most recent call last):\n"
            '  File "x.py", line 3, in <module>\n'
            "    sock.bind(addr)\n"
            "    ^^^^^^^^^^^^^^^\n"
            "OSError: [Errno 48] Address already in use\n")
        self.assertEqual(sm._failure_reason(path), "OSError: [Errno 48] Address already in use")

    def test_shell_error_line(self):
        path = self._log("starting\nfetch ok\nerror: token expired, re-auth needed\n")
        self.assertEqual(sm._failure_reason(path), "error: token expired, re-auth needed")

    def test_no_error_line_returns_none(self):
        path = self._log("starting\nall good\ndone\n")
        self.assertIsNone(sm._failure_reason(path))

    def test_git_conflict_beats_summary_and_hides_parent_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'latest.log'
            line = '变基冲突，已回滚，需人工处理 /private/example/project-a\n'
            summary = '结束：成功 16，提交 2，推送 2，跳过 3，失败 '
            path.write_text(line + summary + '1\n')
            reason = sm._failure_reason(path)
            self.assertIn('project-a 上次同步发生变基冲突', reason)
            self.assertNotIn('/private/', reason)
            path.write_text(line + summary + '0\n')
            self.assertIsNone(sm._failure_reason(path))

    def test_client_disconnect_is_not_a_failure_reason(self):
        """浏览器切页造成的 BrokenPipe 不是任务的错，不能当成失败原因。

        某些服务日志尾部长期被这类栈帧盖住，任务页就会把「一次正常翻页」读成
        服务崩了——真正的原因（端口被占）反而在 2 MB 前面。
        """
        path = self._log(
            "127.0.0.1 - - [05/Dec/2026 21:20:45] \"GET /api/system HTTP/1.1\" 200 -\n"
            "Traceback (most recent call last):\n"
            "  File \"server.py\", line 73, in _send\n"
            "BrokenPipeError: [Errno 32] Broken pipe\n")
        self.assertIsNone(sm._failure_reason(path))

    def test_missing_file_returns_none(self):
        self.assertIsNone(sm._failure_reason("/nonexistent/x.log"))
        self.assertIsNone(sm._failure_reason(None))


class ActionGuardTest(unittest.TestCase):
    """行内操作的边界：哪些任务能动、端口占用者什么时候能停。"""

    def _job(self, **kw):
        base = {"kind": "launchd", "label": "com.acme.etl", "project": "app", "job_kind": "timer",
                "status": {"loaded": True}, "state": "ok", "disabled": False}
        base.update(kw)
        return base

    def test_timer_can_run(self):
        self.assertEqual(sm.job_actions(self._job()), ["run"])

    def test_service_can_restart(self):
        self.assertEqual(sm.job_actions(self._job(job_kind="service", state="running")), ["restart"])

    def test_vendor_jobs_are_untouchable(self):
        self.assertEqual(sm.job_actions(self._job(project=sm.VENDOR_PROJECT)), [])

    def test_workbench_itself_is_untouchable(self):
        """重启工作台等于把正在点按钮的页面关掉。"""
        self.assertEqual(sm.job_actions(self._job(label=sm.meta().serve_label, job_kind="service")), [])

    def test_disabled_or_unloaded_jobs_have_no_actions(self):
        self.assertEqual(sm.job_actions(self._job(disabled=True)), [])
        self.assertEqual(sm.job_actions(self._job(status={"loaded": False})), [])

    def test_crashloop_with_port_offers_free_port(self):
        job = self._job(job_kind="service", state="crashloop", listen="127.0.0.1:8765")
        self.assertEqual(sm.job_actions(job), ["restart", "free_port"])

    def test_crashloop_without_port_does_not(self):
        job = self._job(job_kind="service", state="crashloop")
        self.assertEqual(sm.job_actions(job), ["restart"])

    def test_same_program_by_module(self):
        job = "/x/.venv/bin/python -m mirror.server --port 8765 --db data/app.db"
        dup = ".venv/bin/python -m mirror.server --port 8765 --db data/app.db --base none"
        other = "/usr/bin/python3 -m http.server 8765"
        self.assertTrue(sm._same_program(job, dup))
        self.assertFalse(sm._same_program(job, other))

    def test_same_program_by_script(self):
        self.assertTrue(sm._same_program("/bin/bash /a/b/run.sh", "bash ./run.sh"))
        self.assertFalse(sm._same_program("/bin/bash /a/run.sh", "/bin/bash /a/other.sh"))

    def test_bare_interpreter_never_matches(self):
        """机器上几十个 python 进程长一个样，只比解释器会误杀。"""
        self.assertFalse(sm._same_program("/usr/bin/python3", "/usr/bin/python3"))

    def test_unknown_action_rejected(self):
        self.assertFalse(sm.run_action("launchd:whatever", "rm_rf")["ok"])


if __name__ == "__main__":
    unittest.main()
