#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""service_guard 的判定逻辑测试。

真正要守住的不是「端口通了就 ok」，而是三种例外别搞错：

1. 端口有人听、但不是 HTTP → 判 foreign，**不许动**（杀错别人的进程比服务停着更糟）；
2. 外接盘没挂 → 判 waiting，不算服务的错，也不该占用重试配额；
3. 同一个服务反复拉不起来 → 停止重试，别把日志刷爆。
"""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import service_guard as sg  # noqa: E402


class ProbeTest(unittest.TestCase):
    def test_closed_port_is_dead(self):
        # 59901 上什么都不监听：探出来必须是 dead，不是 foreign。
        verdict, _ = sg.probe(sg.Service("x", "测试", 59901))
        self.assertEqual(verdict, "dead")

    def test_missing_dependency_is_waiting_not_dead(self):
        svc = sg.Service("x", "测试", 59901, needs="/Volumes/不存在的盘")
        verdict, note = sg.probe(svc)
        self.assertEqual(verdict, "waiting")
        self.assertIn("还没挂载", note)

    def test_dependency_present_falls_back_to_dead(self):
        svc = sg.Service("x", "测试", 59901, needs=str(Path(__file__).parent))
        self.assertEqual(sg.probe(svc)[0], "dead")

    def test_non_http_listener_is_foreign(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve():
            try:
                conn, _ = srv.accept()
                conn.recv(1024)
                conn.sendall(b"SSH-2.0-OpenSSH\r\n")
                conn.close()
            except OSError:
                pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            verdict, note = sg.probe(sg.Service("x", "测试", port))
            self.assertEqual(verdict, "foreign")
            self.assertIn("不是 HTTP", note)
        finally:
            srv.close()

    def test_wrong_doorplate_is_foreign(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve():
            try:
                conn, _ = srv.accept()
                conn.recv(1024)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\nhello world")
                conn.close()
            except OSError:
                pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            # 端口通了、也真是 HTTP，但门牌不对：是别的程序，不能当自己的服务。
            svc = sg.Service("x", "测试", port, expect="generated_at")
            self.assertEqual(sg.probe(svc)[0], "foreign")
        finally:
            srv.close()


class ThrottleTest(unittest.TestCase):
    def test_counts_only_inside_window(self):
        now = time.time()
        entry = {"attempts": [now - 60, now - 600, now - 3600]}
        self.assertEqual(sg.attempts_within(entry, 30), 2)

    def test_record_keeps_last_24(self):
        state: dict = {}
        for i in range(30):
            sg.record_attempt(state, "x")
        self.assertEqual(len(state["x"]["attempts"]), 24)

    def test_clear_on_recovery(self):
        state = {"x": {"attempts": [time.time()]}}
        sg.clear_attempts(state, "x")
        self.assertNotIn("x", state)


class RunOnceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.state = root / "state.json"
        self.log = root / "guard.log"
        self.patches = [
            mock.patch.object(sg, "STATE_PATH", self.state),
            mock.patch.object(sg, "LOG_PATH", self.log),
            mock.patch.object(sg, "LOG_DIR", root),
            mock.patch.object(sg, "STATE_DIR", root),
            mock.patch.object(sg, "SERVICES", (
                sg.Service("com.test.a", "甲", 59901),
                sg.Service("com.test.foreign", "乙", 59902),
            )),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(self.tmp.cleanup)
        for p in self.patches:
            self.addCleanup(p.stop)
        self.addCleanup(mock.patch.stopall)

    def test_dry_run_never_touches_launchctl(self):
        with mock.patch.object(sg, "probe", return_value=("dead", "没监听")), \
             mock.patch.object(sg, "revive") as revive:
            report = sg.run_once(dry_run=True)
        revive.assert_not_called()
        self.assertEqual(report["services"][0]["action"], "would-revive")
        self.assertFalse(self.state.exists())

    def test_foreign_is_left_alone(self):
        with mock.patch.object(sg, "probe", return_value=("foreign", "别人占着")), \
             mock.patch.object(sg, "revive") as revive:
            report = sg.run_once(dry_run=False)
        revive.assert_not_called()
        self.assertEqual(report["services"][0]["action"], "none")

    def test_gives_up_after_limit(self):
        state = {"com.test.a": {"attempts": [time.time() - 60] * sg.RETRY_LIMIT}}
        self.state.write_text(json.dumps(state), "utf-8")
        with mock.patch.object(sg, "probe", return_value=("dead", "没监听")), \
             mock.patch.object(sg, "revive", return_value=(True, "已拉起")) as revive:
            report = sg.run_once(dry_run=False)
        # 甲到配额了不该再拉；乙是第一次，可以拉。
        self.assertEqual(revive.call_count, 1)
        self.assertEqual(report["services"][0]["action"], "give-up")

    def test_successful_revive_clears_counter(self):
        self.state.write_text(json.dumps({"com.test.a": {"attempts": [time.time()]}}), "utf-8")
        seen: dict[int, int] = {}

        def probe(svc):
            # 甲：第一次死，拉起后再探一次要变成 ok。乙：一直是 ok。
            if svc.port == 59902:
                return "ok", "正常"
            seen[svc.port] = seen.get(svc.port, 0) + 1
            return ("dead", "没监听") if seen[svc.port] == 1 else ("ok", "8770 正常")

        with mock.patch.object(sg, "probe", side_effect=probe), \
             mock.patch.object(sg, "revive", return_value=(True, "已从 not-loaded 拉起")), \
             mock.patch.object(sg, "time") as fake_time:
            fake_time.sleep = lambda *_: None
            fake_time.time = time.time
            report = sg.run_once(dry_run=False)
        self.assertEqual(report["services"][0]["action"], "revived")
        self.assertNotIn("com.test.a", json.loads(self.state.read_text("utf-8")))

    def test_revive_that_does_not_open_port_is_failure(self):
        with mock.patch.object(sg, "probe", return_value=("dead", "没监听")), \
             mock.patch.object(sg, "revive", return_value=(True, "已拉起")), \
             mock.patch.object(sg, "time") as fake_time:
            fake_time.sleep = lambda *_: None
            fake_time.time = time.time
            report = sg.run_once(dry_run=False)
        # launchctl 说成功不算成功：端口真开了才算。
        self.assertEqual(report["services"][0]["action"], "revive-failed")

    def test_ok_services_write_nothing(self):
        with mock.patch.object(sg, "probe", return_value=("ok", "正常")):
            sg.run_once(dry_run=False)
        self.assertFalse(self.log.exists())


class ExitCodeTest(unittest.TestCase):
    def _rows(self, *actions):
        return [{"action": a, "verdict": "ok"} for a in actions]

    def test_all_quiet(self):
        self.assertEqual(sg.exit_code(self._rows("none", "none")), 0)

    def test_revived_is_not_a_failure(self):
        # 刚被自动拉起、现在已经好了，不该在任务页上挂红：没人需要动手。
        self.assertEqual(sg.exit_code(self._rows("revived", "none")), 0)

    def test_foreign_blocks(self):
        rows = [{"action": "none", "verdict": "foreign"}]
        self.assertEqual(sg.exit_code(rows), 2)


class ListTest(unittest.TestCase):
    def test_builtin_service_has_port_and_label(self):
        self.assertGreaterEqual(len(sg.BUILTIN_SERVICES), 1)
        for svc in sg.BUILTIN_SERVICES:
            self.assertTrue(svc.port > 0)
            self.assertRegex(svc.label, r"^[a-z0-9][a-z0-9.-]*\.[a-z0-9-]+$")

    def test_load_services_merges_user_config_and_allows_non_com_labels(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "services.json"
            cfg.write_text(json.dumps({
                "services": [
                    {"label": "org.example.api", "name": "示例接口", "port": 9001, "path": "/health", "expect": '"ok":true'},
                    {"label": "com.tokenbook.serve", "name": "重复应忽略", "port": 8770},
                ]
            }), encoding="utf-8")
            svcs = sg.load_services(cfg)
        labels = [s.label for s in svcs]
        self.assertEqual(labels, ["com.tokenbook.serve", "org.example.api"])
        self.assertEqual(svcs[1].path, "/health")
        self.assertEqual(svcs[1].expect, '"ok":true')

    def test_no_duplicate_ports_in_builtin(self):
        ports = [s.port for s in sg.BUILTIN_SERVICES]
        self.assertEqual(len(ports), len(set(ports)))


if __name__ == "__main__":
    unittest.main()
