# -*- coding: utf-8 -*-
"""运维判定规则：归因、四桶、契约合并、体检解析。

样例尽量用本机真实出现过的报错原文：规则改动时，最先坏的就是这些。
"""
import sys
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import ops_checks  # noqa: E402
import ops_rules  # noqa: E402

NOW = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)


def timer(state="ok", **stats):
    base = {"last_status": "ok", "last_code": 0, "runs_24h": 2, "last_duration_ms": 4000, "max_duration_24h": 5000}
    base.update(stats)
    return {"label": "com.x.t", "job_kind": "timer", "state": state, "project": "p", "stats": base}


def service(state="running", **stats):
    base = {"runs_24h": 0}
    base.update(stats)
    return {"label": "com.x.s", "job_kind": "service", "state": state, "project": "p", "stats": base}


class ClassifyTest(unittest.TestCase):
    def test_real_samples(self):
        cases = {
            "PermissionError: [Errno 13] Permission denied: '/Users/YOU/.config/example/app.py'": "permission",
            "/bin/sh: /Users/YOU/Documents/example/scripts/watch.sh: No such file or directory": "missing_path",
            "cp: /Volumes/example-disk/store/x: No such file or directory": "volume",
            "requests.exceptions.ConnectionError: HTTPSConnectionPool(host='api.x.com', port=443)": "network",
            "HTTP Error 429: Too Many Requests": "rate_limit",
            "socket.timeout: timed out": "timeout",
            "error: 401 Unauthorized — please log in again": "auth",
            "OSError: [Errno 48] Address already in use": "port",
            "KeyError: 'balance'": "code",
            "": "silent",
            "something odd happened": "unknown",
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(ops_rules.classify(text), want)

    def test_hard_cause_beats_retryable(self):
        # 权限错误后面跟着超时：病因是权限，不能被当成网络抖动去重试
        self.assertEqual(ops_rules.classify("Permission denied\nthen timed out"), "permission")


class ContractTest(unittest.TestCase):
    def test_desktop_monitor_preserves_http_and_isolates_settings(self):
        import ops_config
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / 'ops.json'
            local = Path(temp) / 'local.json'
            p.write_text(json.dumps({'heal':{'enabled':True},'checks':[{'type':'http'},{'type':'channels'}]}))
            with mock.patch.dict('os.environ', TOKENBOOK_READ_ONLY='1'):
                cfg = ops_config.load(p, local)
                self.assertFalse(cfg['heal']['enabled'])
                self.assertEqual([x['type'] for x in cfg['checks']], ['http'])
            with mock.patch.dict('os.environ', TOKENBOOK_READ_ONLY='0'):
                self.assertTrue(ops_config.load(p, local)['heal']['enabled'])

    def test_defaults_and_overrides(self):
        c = ops_rules.merge_contract(None)
        self.assertFalse(c["defined"])
        self.assertEqual(c["exit_codes"], [0])
        c = ops_rules.merge_contract({"success": {"alert_exit_codes": [1], "min_duration_ms": 500,
                                                  "freshness": {"path": "~/x", "max_age_minutes": 60}},
                                      "on_failure": {"retry": False, "catch_up": True}})
        self.assertTrue(c["defined"])
        self.assertEqual(c["alert_exit_codes"], [1])
        self.assertEqual(c["min_duration_ms"], 500)
        self.assertEqual(c["freshness"]["max_age_minutes"], 60)
        self.assertEqual(c["retry"]["max"], 0)
        self.assertTrue(c["catch_up"])

    def test_bad_types_ignored(self):
        c = ops_rules.merge_contract({"success": {"exit_codes": "0", "min_duration_ms": True}})
        self.assertEqual(c["exit_codes"], [0])
        self.assertIsNone(c["min_duration_ms"])


class JudgeTimerTest(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(ops_rules.judge(timer(), now=NOW)["triage"], "ok")

    def test_alert_exit_code_is_not_failure(self):
        # 事件层已经把这次改写成「成功 + 告警」：状态是 ok，退出码仍是 1
        job = timer("ok", last_status="ok", last_code=1, alerts_24h=2)
        c = ops_rules.merge_contract({"success": {"alert_exit_codes": [1]}})
        v = ops_rules.judge(job, c, now=NOW)
        self.assertEqual((v["health"], v["triage"], v["category"]), ("alert", "watch", "alert"))
        self.assertIn("不算失败", v["reason"])

    def test_alert_shows_what_it_said(self):
        # 只写「有告警」，人还得去翻日志才知道差多少——把最后那条告警带进详情。
        job = timer("ok", last_status="ok", last_code=1, alerts_24h=2)
        c = ops_rules.merge_contract({"success": {"alert_exit_codes": [1]}})
        v = ops_rules.judge(job, c, now=NOW, alert_note="持仓与账本资产端对不上｜差 65,741")
        self.assertIn("差 65,741", v["hint"])
        v = ops_rules.judge(job, c, now=NOW)
        self.assertIn("去它自己的告警渠道", v["hint"])

    def test_silent_failure_goes_to_human_with_hint(self):
        v = ops_rules.judge(timer("failing", last_status="fail", last_code=1), reason=None, now=NOW)
        self.assertEqual((v["triage"], v["category"]), ("human", "silent"))
        self.assertIn("contract.log", v["hint"])
        self.assertIn("退出码 1", v["reason"])

    def test_detached_skips_are_scoped_to_one_completed_sync(self):
        import ops_sentinel
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'latest.log'
            summary = '结束：成功 16，提交 2，推送 2，跳过 3，失败 0\n'
            text = '跳过（detached HEAD） /private/foo\n' + summary
            log.write_text(text)
            self.assertEqual(ops_sentinel._skipped_detached_repos(log), 1)
            log.write_text(text + summary)
            self.assertEqual(ops_sentinel._skipped_detached_repos(log), 0)

    def test_git_conflict_needs_review(self):
        for reason in ['变基冲突，已回滚', 'CONFLICT (content)', 'error: could not apply 28882c2']:
            v = ops_rules.judge(timer('failing', last_code=1), reason=reason, now=NOW)
            self.assertEqual((v['triage'], v['category']), ('human', 'git_conflict'))

    def test_network_failure_retries_within_budget(self):
        job = timer("failing", last_status="fail", last_code=1)
        v = ops_rules.judge(job, reason="ConnectionError: x", heal={"used": 0, "limit": 3, "tries": 0}, now=NOW)
        self.assertEqual((v["triage"], v["category"]), ("auto", "network"))

    def test_network_failure_escalates_when_budget_spent(self):
        job = timer("failing", last_status="fail", last_code=1)
        v = ops_rules.judge(job, reason="ConnectionError: x", heal={"used": 3, "limit": 3, "tries": 1}, now=NOW)
        self.assertEqual(v["triage"], "human")
        v = ops_rules.judge(job, reason="ConnectionError: x", heal={"used": 1, "limit": 3, "tries": 2}, now=NOW)
        self.assertEqual(v["triage"], "human")  # 默认最多重试 2 次

    def test_permission_never_retried(self):
        job = timer("failing", last_status="fail", last_code=1)
        v = ops_rules.judge(job, reason="Permission denied", heal={"used": 0, "limit": 3, "tries": 0}, now=NOW)
        self.assertEqual((v["triage"], v["category"]), ("human", "permission"))

    def test_macos_privacy_block_is_not_a_crash(self):
        log = ("shell-init: error retrieving current directory: getcwd: cannot access parent directories: "
               "Operation not permitted\n/bin/bash: /Users/YOU/Documents/demo/scripts/daemon.sh: Operation not permitted")
        self.assertEqual(ops_rules.classify(log), "privacy")
        # 别的目录下的权限错误仍然算普通权限问题
        self.assertEqual(ops_rules.classify("/bin/bash: /opt/demo/run.sh: Operation not permitted"), "permission")
        job = service("crashloop", last_code=126, fails_24h=300, runs_24h=300)
        job["command"] = "/bin/bash /Users/YOU/Documents/demo/scripts/daemon.sh"
        for reason in (None, log):
            v = ops_rules.judge(job, reason=reason, now=NOW)
            self.assertEqual((v["triage"], v["category"], v["category_label"]), ("human", "privacy", "缺少文件访问权限"))
            self.assertIn("重启不会解决", v["hint"])
        job["command"] = "/bin/bash /Users/YOU/Library/Application Support/demo/daemon.sh"
        self.assertEqual(ops_rules.judge(job, now=NOW)["category"], "crash")

    def test_privacy_block_hides_restart(self):
        import schedule_monitor
        job = {"kind": "launchd", "project": "p", "label": "cn.demo.serve", "job_kind": "service", "state": "crashloop",
               "status": {"loaded": True}, "stats": {"last_code": 126},
               "command": "/bin/bash /Users/YOU/Desktop/demo/daemon.sh"}
        with mock.patch.object(schedule_monitor, "_port_of", return_value=None):
            self.assertEqual(schedule_monitor.job_actions(job), [])
            job["command"] = "/bin/bash /Users/YOU/Library/Application Support/demo/daemon.sh"
            self.assertEqual(schedule_monitor.job_actions(job), ["restart"])

    def test_overdue_catch_up_only_when_contract_says_so(self):
        job = timer("overdue")
        self.assertEqual(ops_rules.judge(job, heal={"used": 0, "limit": 3}, now=NOW)["triage"], "human")
        c = ops_rules.merge_contract({"on_failure": {"catch_up": True}})
        self.assertEqual(ops_rules.judge(job, c, heal={"used": 0, "limit": 3}, now=NOW)["triage"], "auto")

    def test_stale_output(self):
        c = ops_rules.merge_contract({"success": {"freshness": {"path": "/x", "max_age_minutes": 60}}})
        v = ops_rules.judge(timer(), c, freshness_age_min=180, now=NOW)
        self.assertEqual((v["health"], v["triage"]), ("stale", "human"))
        v = ops_rules.judge(timer(), c, freshness_age_min=30, now=NOW)
        self.assertEqual(v["triage"], "ok")

    def test_hollow_guess_without_contract(self):
        job = timer(runs_24h=92, last_duration_ms=61, max_duration_24h=120)
        v = ops_rules.judge(job, now=NOW)
        self.assertEqual((v["health"], v["triage"]), ("hollow", "watch"))
        # 偶尔跑一两次的快任务不猜
        self.assertEqual(ops_rules.judge(timer(runs_24h=1, last_duration_ms=50, max_duration_24h=50), now=NOW)["triage"], "ok")

    def test_hollow_by_contract(self):
        c = ops_rules.merge_contract({"success": {"min_duration_ms": 1000}})
        v = ops_rules.judge(timer(last_duration_ms=200), c, now=NOW)
        self.assertEqual(v["health"], "hollow")

    def test_window_skip_is_not_hollow(self):
        """到点了但窗口内已经跑过，186ms 退出是设计里的跳过，不是空跑。

        每小时一条「只跑了 186ms」就是这么来的——判据缺一份证据，
        就会把正常的跳过报成故障。
        """
        c = ops_rules.merge_contract({"success": {"min_duration_ms": 1000}})
        v = ops_rules.judge(timer(last_duration_ms=186, last_was_skip=True), c, now=NOW)
        self.assertEqual((v["health"], v["triage"]), ("skipped", "ok"))
        self.assertIn("让路", v["reason"])
        # 同样的时长，没有便条就还是空跑——别把这条豁免扩大到真的空跑
        self.assertEqual(ops_rules.judge(timer(last_duration_ms=186), c, now=NOW)["health"], "hollow")

    def test_hidden_and_vendor_are_ok(self):
        job = timer("failing", last_status="fail")
        job["hidden"] = True
        self.assertEqual(ops_rules.judge(job, now=NOW)["triage"], "ok")
        job = timer("failing", last_status="fail")
        job["project"] = "vendor"
        self.assertEqual(ops_rules.judge(job, now=NOW)["triage"], "ok")


class JudgeServiceTest(unittest.TestCase):
    def test_unloaded_is_not_a_missing_file(self):
        job = {'state': 'unloaded', 'job_kind': 'service'}
        for probe in (None, {'verdict': 'ok'}, {'verdict': 'dead', 'streak': 1}):
            v = ops_rules.judge(job, probe=probe)
            self.assertEqual(v['triage'], 'watch')
            self.assertIsNone(v['category'])
        for state in ('dead', 'foreign'):
            v = ops_rules.judge(job, probe={'verdict': state, 'streak': 2})
            self.assertEqual(v['triage'], 'human')
        self.assertEqual(ops_rules.judge(job, {'defined': True})['triage'], 'human')

    def test_unloaded_schedule_keeps_confirmed_failures_visible(self):
        timer = {'state': 'unloaded', 'job_kind': 'timer'}
        self.assertEqual(ops_rules.judge(timer)['triage'], 'watch')
        self.assertEqual(ops_rules.judge(dict(timer, stats={'runs_24h': 1}))['triage'], 'human')
        self.assertEqual(ops_rules.judge(timer, {'defined': True})['triage'], 'human')

    def test_running_and_probe_ok(self):
        v = ops_rules.judge(service(), probe={"verdict": "ok"}, now=NOW)
        self.assertEqual(v["triage"], "ok")

    def test_crashloop_is_human(self):
        self.assertEqual(ops_rules.judge(service("crashloop", fails_24h=5), now=NOW)["triage"], "human")

    def test_rapid_restarts_without_crashes_are_not_a_crashloop(self):
        job = service("crashloop", fails_24h=0)
        job["diagnose"] = {"holder": {"pid": 1}, "own": True}
        v = ops_rules.judge(job, probe={"verdict": "ok", "streak": 3}, now=NOW)
        self.assertEqual((v["triage"], v["category"]), ("watch", "restarted"))

    def test_dead_port_is_auto_until_guard_gives_up(self):
        self.assertEqual(ops_rules.judge(service(), probe={"verdict": "dead", "note": "8765 没有监听"}, now=NOW)["triage"], "auto")
        v = ops_rules.judge(service(), probe={"verdict": "dead"}, heal={"gave_up": True}, now=NOW)
        self.assertEqual(v["triage"], "human")

    def test_single_bad_probe_is_rechecked_not_alarmed(self):
        v = ops_rules.judge(service(), probe={"verdict": "foreign", "note": "门牌不对", "streak": 1}, now=NOW)
        self.assertEqual((v["health"], v["triage"]), ("rechecking", "watch"))
        v = ops_rules.judge(service(), probe={"verdict": "foreign", "note": "门牌不对", "streak": 2}, now=NOW)
        self.assertEqual(v["triage"], "human")

    def test_foreign_port_is_human(self):
        v = ops_rules.judge(service(), probe={"verdict": "foreign", "note": "门牌不对"}, now=NOW)
        self.assertEqual((v["triage"], v["category"]), ("human", "port"))

    def test_flapping_running_service_is_watch(self):
        v = ops_rules.judge(service(runs_24h=17, fails_24h=3), probe={"verdict": "ok"}, now=NOW)
        self.assertEqual((v["health"], v["triage"], v["category"]), ("flapping", "watch", "crash"))

    def test_restarted_by_signal_is_not_called_a_crash(self):
        v = ops_rules.judge(service(runs_24h=34, fails_24h=0), probe={"verdict": "ok"}, now=NOW)
        self.assertEqual((v["category"], v["category_label"]), ("restarted", "频繁被重启"))
        self.assertIn("没有一次是崩溃", v["reason"])

    def test_workbench_autoreload_is_not_a_crashloop(self):
        # 改自己的代码会一行行换进程，探活正常、十分钟内没启动失败过 → 不算故障
        job = service("crashloop", runs_24h=31, fails_24h=2,
                      last_fail_at="2026-12-09T11:00:00+00:00")
        job["is_self"] = True
        v = ops_rules.judge(job, probe={"verdict": "ok"}, now=NOW)
        self.assertEqual(v["triage"], "ok")
        self.assertIn("自动重载", v["reason"])

    def test_workbench_broken_code_is_still_human(self):
        job = service("crashloop", runs_24h=31, fails_24h=2,
                      last_fail_at="2026-12-09T13:55:00+00:00")
        job["is_self"] = True
        v = ops_rules.judge(job, probe={"verdict": "ok"}, reason="SyntaxError: invalid syntax", now=NOW)
        self.assertEqual(v["triage"], "human")

    def test_restarts_stop_and_the_item_settles(self):
        # 43 次重启都发生在改代码的那几个小时，停手了就不该继续占待确认位。
        job = service(runs_24h=43, fails_24h=0, last_at="2026-12-09T11:00:00+00:00")
        v = ops_rules.judge(job, probe={"verdict": "ok"}, now=NOW)
        self.assertEqual(v["triage"], "ok")
        self.assertIn("此后没再动", v["reason"])
        self.assertIn("3 小时", v["reason"])

    def test_recent_restart_still_watch(self):
        job = service(runs_24h=43, fails_24h=0, last_at="2026-12-09T13:50:00+00:00")
        self.assertEqual(ops_rules.judge(job, probe={"verdict": "ok"}, now=NOW)["triage"], "watch")


class ChecksTest(unittest.TestCase):
    def test_lsof_parse_and_loopback(self):
        text = (
            "COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n"
            "Python  6741 user    3u  IPv4 0x1      0t0  TCP 127.0.0.1:8770 (LISTEN)\n"
            "node    7001 user   20u  IPv6 0x2      0t0  TCP *:5174 (LISTEN)\n"
            "ControlCe 512 user  9u  IPv4 0x3      0t0  TCP *:7000 (LISTEN)\n"
        )
        rows = ops_checks.parse_lsof_listen(text)
        self.assertEqual([(r["cmd"], r["port"], r["addr"]) for r in rows],
                         [("Python", 8770, "127.0.0.1"), ("node", 5174, "*"), ("ControlCe", 7000, "*")])

    def test_allowed_ports_accept_number_and_reason(self):
        self.assertEqual(ops_checks.allowed_ports([4970, {"port": 8790, "why": "健康接收"}]),
                         {4970: "", 8790: "健康接收"})
        self.assertEqual(ops_checks.allowed_ports([{"port": "8790"}, {"why": "x"}]), {})

    def test_whitelisted_port_is_quiet_but_still_named(self):
        text = (
            "COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n"
            "Python  6741 user    3u  IPv4 0x1      0t0  TCP 127.0.0.1:8770 (LISTEN)\n"
            "node    7001 user   20u  IPv6 0x2      0t0  TCP *:5174 (LISTEN)\n"
        )
        check = {"type": "ports", "name": "监听端口",
                 "allow_ports": [{"port": 5174, "why": "陪跑看板，手机也要看"}]}
        with mock.patch.object(ops_checks, "_run", return_value=(0, text)):
            row = ops_checks.check_ports(check)
        self.assertEqual(row["status"], "ok")
        self.assertIn("陪跑看板，手机也要看", row["detail"])

        check["allow_ports"] = []
        with mock.patch.object(ops_checks, "_run", return_value=(0, text)):
            row = ops_checks.check_ports(check)
        self.assertEqual(row["status"], "warn")

    def test_pmset_sleep_spans(self):
        log = (
            "2026-12-09 01:00:00 +0800 Sleep               	Entering Sleep state due to 'Idle Sleep'\n"
            "2026-12-09 02:00:00 +0800 DarkWake            	DarkWake from Deep Idle\n"
            "2026-12-09 06:30:00 +0800 Wake                	Wake from Deep Idle\n"
        )
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        spans = ops_checks.parse_pmset_log(log, now=now)
        self.assertEqual(len(spans), 1)
        self.assertAlmostEqual((spans[0][1] - spans[0][0]).total_seconds() / 3600, 5.5)

    def test_burn_spike(self):
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        pts, v = [], 10000.0
        for h in range(24 * 8, 24, -6):          # 之前 7 天：每 6 小时掉 25（日均 100）
            pts.append([(now - timedelta(hours=h)).isoformat(), v])
            v -= 25
        for h in range(24, -1, -6):              # 近 24 小时：每 6 小时掉 200
            pts.append([(now - timedelta(hours=h)).isoformat(), v])
            v -= 200
        spikes = ops_checks.burn_spikes([{"id": "a", "name": "A", "points": pts}], ratio=1.5, now=now)
        self.assertEqual(len(spikes), 1)
        self.assertGreater(spikes[0]["times"], 5)
        # 充值（上升）不算消耗
        flat = [[(now - timedelta(hours=h)).isoformat(), 100 + (0 if h > 24 else 500)] for h in range(200, -1, -12)]
        self.assertEqual(ops_checks.burn_spikes([{"id": "b", "points": flat}], now=now), [])

    def test_gap_drop_is_not_today_consumption(self):
        """采集断档几天后回来一看掉了 57 个百分点，那不是「近 24 小时消耗」。

        落差两端隔了四天，它没有归属日。把它算进最近一天，就是
        「Grok Bot Ultra ×20.9 消耗异常」这种假警报——查半天也没有脚本失控。
        """
        now = datetime(2026, 12, 11, 17, 0, tzinfo=timezone.utc)
        pts = [
            ["2026-12-04T00:00+00:00", 95], ["2026-12-05T00:00+00:00", 92],
            ["2026-12-06T00:00+00:00", 89], ["2026-12-07T19:45+00:00", 88],
            # 断档四天
            ["2026-12-11T16:00+00:00", 31], ["2026-12-11T16:55+00:00", 30],
        ]
        self.assertEqual(ops_checks.burn_spikes([{"id": "grok", "name": "Grok", "points": pts}], now=now), [])

    def test_login_coverage_without_scheduled_runs(self):
        source = {'collector': lambda: {'ok': False, 'reason': '还没有采集记录'}}
        with mock.patch.object(ops_checks, '_latest_status_rows', return_value=[]), mock.patch.object(ops_checks, '_configured_account_ids', return_value=None):
            self.assertEqual(ops_checks.check_logins({'type':'logins'}, source)['triage'], 'watch')
        with mock.patch.object(ops_checks, '_latest_status_rows', return_value=[{'id':'cli','value':0}]), mock.patch.object(ops_checks, '_configured_account_ids', return_value={'cli','web'}):
            row = ops_checks.check_logins({'type':'logins'}, source)
            self.assertEqual(row['triage'], 'watch')
            self.assertIn('1 个账户', row['summary'])
            self.assertIn('web', row['detail'])

    def test_logins_reads_the_run_not_the_ledger(self):
        # 账本保留旧余额、状态仍是「已核验」，not_logged = 0；真相在这一轮的逐账户结果里
        rows = [{"id": f"a{i}", "status": "未登录" if i < 2 else None} for i in range(15)]
        orig_rows, orig_since = ops_checks._latest_status_rows, ops_checks._lost_since
        orig_ids = ops_checks._configured_account_ids
        ops_checks._latest_status_rows = lambda max_runs=40: rows
        ops_checks._lost_since = lambda ids: None
        # 这几条用例里账户 id 是造的（a0…），不能拿真实采集清单来筛
        ops_checks._configured_account_ids = lambda: None
        try:
            src = {"collector": lambda: {"accounts": 15, "not_logged": 0, "run_dir": "20261211-061257"}}
            row = ops_checks.check_logins({"type": "logins", "name": "采集登录态"}, src)
            self.assertEqual((row["status"], row["triage"], row["accounts"]), ("fail", "human", ["a0", "a1"]))
            self.assertEqual(row["action"], "open_logins")
            ops_checks._latest_status_rows = lambda max_runs=40: [{"id": f"a{i}", "value": 1} for i in range(15)]
            self.assertEqual(ops_checks.check_logins({"type": "logins"}, src)["status"], "ok")
            missing = {"collector": lambda: {"coverage": {"pending": [{"id": "web", "name": "Web"}]}}}
            row = ops_checks.check_logins({"type": "logins"}, missing)
            self.assertEqual(row["status"], "warn")
            self.assertIn("Web", row["detail"])
        finally:
            ops_checks._latest_status_rows, ops_checks._lost_since = orig_rows, orig_since
            ops_checks._configured_account_ids = orig_ids

    def test_logins_ignores_products_already_removed(self):
        """产品从采集清单里删掉之后，它的旧「未登录」证据不能再催人去登录。

        ListenHub 2026-12-12 从账本和清单里摘掉，但 scratch 里那条「未登录」
        永远不会有更新的一轮——不筛的话面板会一直挂着它，用户删了个寂寞。
        """
        rows = [
            {"id": "listenhub", "name": "ListenHub", "status": "未登录"},
            {"id": "workbuddy", "name": "WorkBuddy", "status": "未登录"},
        ]
        orig_rows, orig_since = ops_checks._latest_status_rows, ops_checks._lost_since
        orig_ids = ops_checks._configured_account_ids
        ops_checks._latest_status_rows = lambda max_runs=40: rows
        ops_checks._lost_since = lambda ids: None
        ops_checks._configured_account_ids = lambda: {"workbuddy"}
        try:
            src = {"collector": lambda: {"accounts": 1}}
            row = ops_checks.check_logins({"type": "logins", "name": "采集登录态"}, src)
            self.assertEqual(row["accounts"], ["workbuddy"])
            self.assertNotIn("ListenHub", row["summary"])
            # 旧账户已摘掉，不应再报掉登录。现有账户缺少证据时仍要标为待确认。
            ops_checks._configured_account_ids = lambda: {"workbuddy", "others"}
            ops_checks._latest_status_rows = lambda max_runs=40: [rows[0]]
            row = ops_checks.check_logins({"type": "logins", "name": "采集登录态"}, src)
            self.assertEqual((row['status'], row['triage']), ('warn', 'watch'))
            self.assertNotIn('ListenHub', row['detail'])
            self.assertIn('2 个账户', row['summary'])
        finally:
            ops_checks._latest_status_rows, ops_checks._lost_since = orig_rows, orig_since
            ops_checks._configured_account_ids = orig_ids

    def test_logins_stale_says_which_stage(self):
        """「超期」有三个阶段。混成一句「采集过期」，用户点完跑一轮回来看到同样的字，
        只会认为点了没用——真实原因是那一轮没算成完整采集。"""
        rows = [{"id": f"a{i}", "value": 1.0} for i in range(4)]
        orig = ops_checks._latest_status_rows
        orig_ids = ops_checks._configured_account_ids
        ops_checks._latest_status_rows = lambda max_runs=40: rows
        ops_checks._configured_account_ids = lambda: None
        try:
            base = {
                "accounts": 4,
                "last_complete_label_bj": "12-10 05:00",
                "attempted": 5,
                "configured": 16,
                "freshness": {"stale": True, "age_hours": 44.0},
            }

            def run(**patch):
                return ops_checks.check_logins({"type": "logins", "name": "采集登录态"},
                                               {"collector": lambda: {**base, **patch}})

            row = run(in_progress=True)
            self.assertEqual(row["status"], "warn")
            self.assertIn("正在补跑", row["summary"])
            self.assertIn("12-10 05:00", row["detail"])

            row = run(tier="daily", complete=False, finished_at="2026-12-11T08:01:10-08:00")
            self.assertIn("没算成完整采集", row["summary"])
            self.assertIn("5/16", row["detail"])

            row = run(tier="hourly")
            self.assertEqual(row["summary"], "采集过期")
            self.assertIn("12-10 05:00", row["detail"])
        finally:
            ops_checks._latest_status_rows = orig
            ops_checks._configured_account_ids = orig_ids

    def test_definite_row_clears_stale_login_alert(self):
        """登录好了、页面也打开了但规则没认出字段 → 必须算定论，否则一直在催登录。"""
        self.assertTrue(ops_checks._is_definite_row({"id": "a", "status": "未核验", "value": None,
                                                     "login_required": False}))
        self.assertTrue(ops_checks._is_definite_row({"id": "a", "status": "未登录"}))
        self.assertTrue(ops_checks._is_definite_row({"id": "a", "value": 12.0}))
        # 半途而废的轮次里那行「没抓到页面」不能冒充「没事」
        self.assertFalse(ops_checks._is_definite_row({"id": "a", "status": "未核验", "value": None}))

    def _scratch(self, tmp, runs):
        """按 {相对路径: 行} 造一撮证据目录，目录名就是排序用的时间戳。"""
        for rel, rows in runs.items():
            d = Path(tmp) / rel
            d.mkdir(parents=True)
            (d / "extracted.json").write_text(json.dumps(rows, ensure_ascii=False), "utf-8")

    def test_manual_probe_clears_stale_login_alert(self):
        """登录完点的那次试读，必须能盖掉之前那条「未登录」。

        这是用户的真实动作：被提示要登录 → 手动登好 → 点「试读」。
        试读结果以前落在 tempfile 里，运维面板看不见，卡片就一直催他登一个已经登好的账户。
        """
        with tempfile.TemporaryDirectory() as tmp:
            self._scratch(tmp, {
                "collect/20261210-061200": [{"id": "a", "name": "A", "status": "未登录", "value": None}],
                "probe/20261211-083000": [{"id": "a", "name": "A", "status": "未核验", "value": None,
                                           "login_required": False}],
            })
            rows = ops_checks._latest_status_rows(base=tmp)
            self.assertEqual(len(rows), 1)
            self.assertNotEqual(rows[0].get("status"), "未登录")
            self.assertIs(rows[0].get("login_required"), False)

    def test_newer_collect_beats_older_probe(self):
        """旧试读不能盖掉新采集：证据按时间算，不按来自哪个目录。"""
        with tempfile.TemporaryDirectory() as tmp:
            self._scratch(tmp, {
                "probe/20261211-070000": [{"id": "a", "status": "未核验", "value": None, "login_required": False}],
                "collect/20261211-080000": [{"id": "a", "status": "未登录", "value": None}],
            })
            rows = ops_checks._latest_status_rows(base=tmp)
            self.assertEqual(rows[0].get("status"), "未登录")

    def test_probe_without_verdict_does_not_clear(self):
        """试读没抓到页面（半途而废）时不能冒充「没事」，否则点一次试读就算洗白了。"""
        with tempfile.TemporaryDirectory() as tmp:
            self._scratch(tmp, {
                "collect/20261210-061200": [{"id": "a", "status": "未登录", "value": None}],
                "probe/20261211-083000": [{"id": "a", "status": "未核验", "value": None}],
            })
            rows = ops_checks._latest_status_rows(base=tmp)
            self.assertEqual(rows[0].get("status"), "未登录")

    def test_volume_missing(self):
        row = ops_checks.check_volume({"type": "volume", "name": "盘", "path": "/Volumes/example-nope"})
        self.assertEqual((row["status"], row["triage"]), ("fail", "human"))
    def test_expires(self):
        soon = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        self.assertEqual(ops_checks.check_expires({"type": "expires", "expires_at": soon})["status"], "warn")


if __name__ == "__main__":
    unittest.main()


class AlertCodeRemapTest(unittest.TestCase):
    """按约定的告警退出码：事件层就改成「成功 + 告警」，失败面板和成功率都不再算它。"""

    def test_remap(self):
        import schedule_monitor
        orig = schedule_monitor._alert_codes
        schedule_monitor._alert_codes = lambda: {"com.x.alert": {1}}
        try:
            rows = schedule_monitor._apply_alert_codes([
                {"label": "com.x.alert", "status": "fail", "code": 1},
                {"label": "com.x.alert", "status": "fail", "code": 2},
                {"label": "com.x.other", "status": "fail", "code": 1},
            ])
        finally:
            schedule_monitor._alert_codes = orig
        self.assertEqual([(r["status"], r.get("alert", False)) for r in rows],
                         [("ok", True), ("fail", False), ("fail", False)])


class EscalateTest(unittest.TestCase):
    """事故：到点才推、只推一次、恢复再推一次；没配 webhook 时不推但照样记。"""

    def setUp(self):
        import ops_sentinel
        self.s = ops_sentinel
        self.sent = []
        self._orig_send = ops_sentinel.send_feishu
        self._orig_record = ops_sentinel.record_action
        ops_sentinel.send_feishu = lambda text, cfg=None: (self.sent.append(text) or {"ok": True})
        ops_sentinel.record_action = lambda *a, **k: {}
        self.cfg = {"notify": {"channel": "feishu", "feishu_webhook": "x", "escalate_after_minutes": 60, "quiet": []}}

    def tearDown(self):
        self.s.send_feishu = self._orig_send
        self.s.record_action = self._orig_record

    def test_lifecycle(self):
        item = {"id": "job:a", "name": "A", "triage": "human", "category_label": "权限", "reason": "denied"}
        state = {}
        self.s.escalate([item], self.cfg, state)
        self.assertEqual(self.sent, [])                      # 刚出现，不推
        state["incidents"]["job:a"]["first_seen"] = "2000-01-01T00:00:00+00:00"
        self.s.escalate([item], self.cfg, state)
        self.assertEqual(len(self.sent), 1)                  # 超过 60 分钟，推
        self.s.escalate([item], self.cfg, state)
        self.assertEqual(len(self.sent), 1)                  # 不重复推
        self.s.escalate([], self.cfg, state)
        self.assertEqual(len(self.sent), 2)                  # 恢复推一次
        self.assertIn("已恢复", self.sent[-1])
        self.assertEqual(state["incidents"], {})

    def test_page_channel_never_pushes(self):
        cfg = {"notify": {"channel": "page", "feishu_webhook": "x", "escalate_after_minutes": 0}}
        state = {}
        self.s.escalate([{"id": "job:c", "name": "C", "triage": "human"}], cfg, state)
        self.assertEqual(self.sent, [])
        self.assertIn("job:c", state["incidents"])          # 事故照样记，只是不推

    def test_recovered_before_notify_is_silent(self):
        item = {"id": "job:b", "name": "B", "triage": "human"}
        state = {}
        self.s.escalate([item], self.cfg, state)
        self.s.escalate([], self.cfg, state)
        self.assertEqual(self.sent, [])
