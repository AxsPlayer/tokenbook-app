#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""claim_driver 的纯逻辑测试：不联网、不碰真实的 App、不点任何东西。

这里守两条线：
1. 不按坐标点——路径只能写角色/名称，写坐标就等于蒙。
2. 不写领取记录——推送到「按钮前面」到此为止，领没领由人确认。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import claim_driver as cd  # noqa: E402


class FakeRun:
    """按命令内容回放预设输出，同时把调用过的命令记下来。"""

    def __init__(self, status="Cua Driver daemon is running", apps=None, steps=None, blocked=False):
        self.status = status
        self.apps = apps if apps is not None else []
        self.steps = steps
        self.blocked = blocked
        self.calls: list[list[str]] = []

    def __call__(self, cmd, timeout):
        self.calls.append(list(cmd))
        joined = " ".join(cmd)
        if cmd[-1] == "status" or " status" in joined:
            return subprocess.CompletedProcess(cmd, 0, self.status, "")
        if "list_apps" in joined:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"apps": self.apps}), "")
        if "list_windows" in joined:
            windows = {"windows": [{"layer": 0, "window_id": 7, "bounds": {"width": 900, "height": 700}}]}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(windows), "")
        if "get_window_state" in joined:
            tree = "" if self.blocked else '- AXPopUpButton "发现应用"\n- AXButton "成长计划"'
            state = {"total_element_count": 15 if self.blocked else 400, "tree_markdown": tree}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(state), "")
        if "run_steps" in joined:
            payload = self.steps if self.steps is not None else {"ok": True, "failed_step": None, "steps": []}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(payload), "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def used(self, needle: str) -> bool:
        return any(needle in " ".join(c) for c in self.calls)


APP = [{"name": "WorkBuddy", "running": True, "pid": 1234}]


class PresetTest(unittest.TestCase):
    def test_preset_only_names_roles_never_coordinates(self):
        """写坐标就等于蒙：换分辨率或改版那天会点到旁边那颗按钮。"""
        for key, preset in cd.PRESETS.items():
            self.assertIn("app", preset, key)
            self.assertTrue(preset["steps"], key)
            for step in preset["steps"]:
                for tool, args in step.items():
                    self.assertIn(tool, ("click", "press_key", "wait_for", "expect"), key)
                    for banned in ("x", "y", "point", "coordinate", "element_token"):
                        self.assertNotIn(banned, args, f"{key} 的 {tool} 写了 {banned}")

    def test_workbuddy_preset_is_the_menu_path(self):
        steps = cd.PRESETS["WorkBuddy"]["steps"]
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]["click"]["role"], "popupbutton")
        self.assertIn("成长计划", steps[1]["click"]["name"])


class SummonTest(unittest.TestCase):
    def setUp(self):
        self._orig_bin = cd.default_bin
        self.addCleanup(setattr, cd, "default_bin", self._orig_bin)
        # driver_state 会看这个路径在不在，所以假的 cua-driver 得是个真文件
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        fake = Path(self.tmp.name) / "cua-driver"
        fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake.chmod(0o755)
        self.fake_bin = str(fake)

    def test_missing_driver_says_so(self):
        cd.default_bin = lambda name: str(Path(self.tmp.name) / "nope" / "cua-driver")
        with self.assertRaises(cd.ClaimDriverError) as ctx:
            cd.summon("WorkBuddy", run=FakeRun())
        self.assertEqual(ctx.exception.reason, "no-driver")
        self.assertIn("没装", cd.describe_error(ctx.exception))

    def test_daemon_down_is_not_reported_as_app_missing(self):
        """守护进程没起时，App 明明开着——报「App 没开」会让人白折腾。"""
        cd.default_bin = lambda name: self.fake_bin
        run = FakeRun(status="Cua Driver daemon is not running")
        with self.assertRaises(cd.ClaimDriverError) as ctx:
            cd.summon("WorkBuddy", run=run)
        self.assertEqual(ctx.exception.reason, "no-daemon")
        self.assertIn("cua-driver serve", cd.describe_error(ctx.exception))
        self.assertFalse(run.used("run_steps"))

    def test_app_not_running(self):
        cd.default_bin = lambda name: self.fake_bin
        orig_wait = cd.LAUNCH_WAIT
        cd.LAUNCH_WAIT = 0
        self.addCleanup(setattr, cd, "LAUNCH_WAIT", orig_wait)
        with self.assertRaises(cd.ClaimDriverError) as ctx:
            cd.summon("WorkBuddy", run=FakeRun(apps=[]))
        self.assertEqual(ctx.exception.reason, "app-not-running")
        self.assertIn("WorkBuddy", cd.describe_error(ctx.exception))

    def test_step_failure_names_the_step(self):
        cd.default_bin = lambda name: self.fake_bin
        steps = {"ok": False, "failed_step": 1,
                 "steps": [{"ok": True, "target": {"element": "AXPopUpButton"}},
                           {"ok": False, "target": {"element": "AXButton 成长计划"}}]}
        with self.assertRaises(cd.ClaimDriverError) as ctx:
            cd.summon("WorkBuddy", run=FakeRun(apps=APP, steps=steps))
        self.assertEqual(ctx.exception.reason, "step-failed")
        message = cd.describe_error(ctx.exception)
        self.assertIn("第 2 步", message)
        self.assertIn("成长计划", message)

    def test_second_click_says_panel_is_already_there(self):
        """面板已经开着时找不到账号菜单：要说「有个弹窗挡着」，别说「界面改版了」。"""
        cd.default_bin = lambda name: self.fake_bin
        steps = {"ok": False, "failed_step": 0, "steps": [{"ok": False, "target": {}}]}
        with self.assertRaises(cd.ClaimDriverError) as ctx:
            cd.summon("WorkBuddy", run=FakeRun(apps=APP, steps=steps, blocked=True))
        self.assertEqual(ctx.exception.reason, "blocked")
        self.assertIn("弹窗", cd.describe_error(ctx.exception))

    def test_success_claims_nothing(self):
        """走通了也只说「面板在前台」：不返回任何「已领」字样，也不碰领取记录。"""
        cd.default_bin = lambda name: self.fake_bin
        run = FakeRun(apps=APP)
        result = cd.summon("WorkBuddy", run=run)
        self.assertTrue(result["ok"])
        self.assertEqual(result["verified"], "panel-opened")
        self.assertEqual(result["panel"], "成长计划")
        self.assertIn("领取礼物", result["then"])
        self.assertNotIn("claimed", json.dumps(result))
        self.assertFalse(run.used("--screenshot-out-file"))

    def test_unknown_preset(self):
        with self.assertRaises(cd.ClaimDriverError) as ctx:
            cd.summon("Nope", run=FakeRun())
        self.assertEqual(ctx.exception.reason, "bad-preset")


if __name__ == "__main__":
    unittest.main()
