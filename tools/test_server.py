#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""server.py 的接口回归测试：安全守卫、申请写入与去重、元数据端点。"""
from __future__ import annotations

import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock  # noqa: E402
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import server  # noqa: E402
from data_path import resolve_data_dir  # noqa: E402

DATA_FILES = ("snapshot.json", "software.json", "billing.json", "comparisons.json", "canonical.json")
SOURCE_DATA = resolve_data_dir()
HAS_LEDGER = (SOURCE_DATA / "snapshot.json").is_file()
requires_ledger = unittest.skipUnless(
    HAS_LEDGER, f"没有真实账本（{SOURCE_DATA}），跳过数据相关断言"
)


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._log_message = server.Handler.log_message
        server.Handler.log_message = lambda *args, **kwargs: None

    @classmethod
    def tearDownClass(cls) -> None:
        server.Handler.log_message = cls._log_message

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        data = (Path(self.tmp.name) / "data").resolve()
        data.mkdir()
        if HAS_LEDGER:
            for name in DATA_FILES:
                shutil.copyfile(SOURCE_DATA / name, data / name)
        else:
            # 没有账本时用最小合成数据，让安全类测试（host/origin/方法/穿越）照常可跑。
            (data / "snapshot.json").write_text('{"models": [], "channels": []}\n', encoding="utf-8")
            (data / "software.json").write_text('{"items": []}\n', encoding="utf-8")
            (data / "billing.json").write_text('{"items": []}\n', encoding="utf-8")
            (data / "comparisons.json").write_text('{"capabilities": []}\n', encoding="utf-8")
            (data / "canonical.json").write_text('{"models": [], "references": [], "record_mapping": {}}\n', encoding="utf-8")
        (data / "requests.json").write_text('{"requests": []}\n', encoding="utf-8")

        self._orig = {
            "DATA": server.DATA,
            "SNAPSHOT": server.SNAPSHOT,
            "SOFTWARE": server.SOFTWARE,
            "BILLING": server.BILLING,
            "COMPARISONS": server.COMPARISONS,
            "REQUESTS": server.REQUESTS,
            "COSTS_FILE": server.COSTS_FILE,
            "CLAIMS_FILE": server.CLAIMS_FILE,
        }
        server.COSTS_FILE = Path(self.tmp.name) / "monthly-costs.json"
        # 领取记录默认写到 ~/.config：测试不隔离的话，跑一次回归就把真人的
        # 「今天领过哪些」改掉了。
        server.CLAIMS_FILE = Path(self.tmp.name) / "claims.json"
        server.DATA = data
        server.SNAPSHOT = data / "snapshot.json"
        server.SOFTWARE = data / "software.json"
        server.BILLING = data / "billing.json"
        server.COMPARISONS = data / "comparisons.json"
        server.REQUESTS = data / "requests.json"
        for key, value in self._orig.items():
            self.addCleanup(setattr, server, key, value)
        self.addCleanup(self.tmp.cleanup)

        self.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        if host is not None:
            conn.putrequest(method, path, skip_host=True)
            conn.putheader("Host", host)
            for key, value in (headers or {}).items():
                conn.putheader(key, value)
            conn.endheaders()
        else:
            conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        payload = resp.read()
        status = resp.status
        conn.close()
        return status, payload

    def post_json(self, payload, headers=None, host=None):
        merged = {"Content-Type": "application/json"}
        merged.update(headers or {})
        return self.call("POST", "/api/requests", json.dumps(payload), merged, host=host)

    @requires_ledger
    def test_snapshot_ok(self):
        # 不写死模型数量：本机读的是真实账本，投稿者 clone 下来读到的是仓库自带的示例，
        # 两边数量本来就不同。这里只断言「接口吐出的模型与源文件逐项一致」。
        source = json.loads((SOURCE_DATA / "snapshot.json").read_text(encoding="utf-8"))
        status, body = self.call("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        served = json.loads(body)["models"]
        self.assertEqual([m.get("id") for m in served], [m.get("id") for m in source["models"]])

    @requires_ledger
    def test_meta_reports_validation(self):
        status, body = self.call("GET", "/api/meta")
        self.assertEqual(status, 200)
        meta = json.loads(body)
        self.assertTrue(meta["validation"]["ok"], meta["validation"]["issues"])
        self.assertEqual(len(meta["files"]), 6)
        self.assertTrue(meta["canonical"]["matches"])

    def test_schedule_endpoint_exposes_jobs_and_series(self):
        status, body = self.call("GET", "/api/schedule")
        self.assertEqual(status, 200, body)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        for key in ("summary", "jobs", "series", "failures", "sync", "tz"):
            self.assertIn(key, data)
        self.assertIn("24h", data["series"])
        # 第一格可能只覆盖了回溯窗口的一部分，会被丢掉；23 或 24 都算正常。
        self.assertIn(len(data["series"]["24h"]), (23, 24))
        # 每一行都要能回答「谁 / 什么时候 / 跑成没有」，缺一个字段界面就得猜。
        for job in data["jobs"][:3]:
            for key in ("id", "name", "schedule", "stats", "state", "job_kind"):
                self.assertIn(key, job)
            self.assertIn("runs_24h", job["stats"])

    def test_schedule_detail_rejects_unknown_job(self):
        status, body = self.call("GET", "/api/schedule/job?id=launchd:nope")
        self.assertEqual(status, 404, body)

    def test_bad_host_rejected(self):
        status, _ = self.call("GET", "/api/snapshot", host="evil.example")
        self.assertEqual(status, 403)

    def test_requests_empty(self):
        status, body = self.call("GET", "/api/requests")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["requests"], [])

    def test_post_then_dedupe(self):
        payload = {"type": "access", "model_id": "m-1", "model_name": "测试型号"}
        status, body = self.post_json(payload)
        self.assertEqual(status, 201, body)
        self.assertFalse(json.loads(body).get("duplicate"))
        status, body = self.post_json(payload)
        self.assertEqual(status, 200, body)
        self.assertTrue(json.loads(body).get("duplicate"))
        status, body = self.call("GET", "/api/requests")
        self.assertEqual(len(json.loads(body)["requests"]), 1)

    def test_post_requires_json_content_type(self):
        status, _ = self.call(
            "POST", "/api/requests", json.dumps({"type": "access", "model_name": "x"}),
            {"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)

    def test_post_cross_origin_rejected(self):
        status, _ = self.post_json(
            {"type": "access", "model_name": "x"},
            {"Origin": "http://evil.example"},
        )
        self.assertEqual(status, 403)

    def test_post_invalid_type(self):
        status, _ = self.post_json({"type": "delete", "model_name": "x"})
        self.assertEqual(status, 400)

    def test_unknown_api_and_traversal(self):
        status, _ = self.call("GET", "/api/nope")
        self.assertEqual(status, 404)
        status, _ = self.call("GET", "/../server.py")
        self.assertEqual(status, 404)

    # ---------------------------------------------------------------- 领额度
    def post_claim(self, payload):
        return self.call("POST", "/api/claims", json.dumps(payload),
                         {"Content-Type": "application/json"})

    def test_claim_roundtrip_and_undo(self):
        status, body = self.post_claim({"id": "workbuddy-daily", "by": "manual"})
        self.assertEqual(status, 200)
        item = json.loads(body)["items"]["workbuddy-daily"]
        self.assertEqual(item["by"], "manual")
        self.assertTrue(item["at"])

        status, body = self.post_claim({"id": "workbuddy-daily", "clear": True})
        self.assertEqual(status, 200)
        self.assertNotIn("workbuddy-daily", json.loads(body)["items"])

    def test_open_app_reports_not_installed_instead_of_launching(self):
        """客户端类条目只能唤起，不能代领。

        用一个必然没装的名字走一遍：要么如实说「本机没装」，要么报错，
        绝不能悄悄去 `open` 一个不存在的东西然后在页面上说「已打开」。
        """
        status, body = self.call("POST", "/api/claims/open-app", json.dumps({"app": "NoSuchAppForTest"}),
                                 {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertFalse(data["ok"])
        self.assertFalse(data["installed"])
        self.assertIn("没装", data["note"])

    def test_open_app_rejects_path_like_name(self):
        for bad in ("../Applications/Calculator", "a;rm -rf /", "a/b", ""):
            status, _ = self.call("POST", "/api/claims/open-app", json.dumps({"app": bad}),
                                  {"Content-Type": "application/json"})
            self.assertEqual(status, 400, bad)

    def test_summon_unknown_offer_is_404(self):
        """只有实测过的条目能走签到路径：别家还没验证，不能默认给个按钮。"""
        status, body = self.call("POST", "/api/claims/summon", json.dumps({"id": "doubao-daily"}),
                                 {"Content-Type": "application/json"})
        self.assertEqual(status, 404)
        self.assertIn("签到路径", body.decode() if isinstance(body, bytes) else body)

    def test_summon_does_not_record_a_claim(self):
        """把面板推到前台不等于领到了：接口不能顺手写一条领取记录。"""
        payload = {"ok": True, "app": "WorkBuddy", "panel": "成长计划", "steps": 2,
                   "then": "点「领取礼物」", "verified": "panel-opened"}
        with mock.patch.object(server.claim_driver, "summon", return_value=payload):
            status, body = self.call("POST", "/api/claims/summon", json.dumps({"id": "workbuddy-daily"}),
                                     {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertEqual(data["verified"], "panel-opened")
        self.assertNotIn("items", data)
        _, claims_body = self.call("GET", "/api/claims")
        self.assertEqual(json.loads(claims_body)["items"], {})

    def test_summon_failure_is_a_reason_not_a_stub(self):
        """驱动没装/守护进程没起/界面改版，都要给出能照着做的下一句。"""
        with mock.patch.object(server.claim_driver, "summon",
                               side_effect=server.claim_driver.ClaimDriverError("no-daemon", app="WorkBuddy")):
            status, body = self.call("POST", "/api/claims/summon", json.dumps({"id": "workbuddy-daily"}),
                                     {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertFalse(data["ok"])
        self.assertEqual(data["reason"], "no-daemon")
        self.assertIn("cua-driver serve", data["note"])

    def test_claim_rejects_bad_id(self):
        status, body = self.post_claim({"id": "../etc/passwd"})
        self.assertEqual(status, 400)
        # 路径穿越不能因为它带了个 clear 就绕过去。
        status, _ = self.post_claim({"id": "x/../../y", "clear": True})
        self.assertEqual(status, 400)

    def test_claim_batch_marks_and_clears(self):
        """「本组全部已领」：一次请求写一组，不走 N 个并发请求。"""
        ids = ["workbuddy-daily", "doubao-daily", "trae-daily"]
        status, body = self.post_claim({"ids": ids, "by": "manual"})
        self.assertEqual(status, 200)
        self.assertEqual(sorted(json.loads(body)["items"]), sorted(ids))

        status, body = self.post_claim({"ids": ids[:2], "clear": True})
        self.assertEqual(status, 200)
        self.assertEqual(sorted(json.loads(body)["items"]), ["trae-daily"])

    def test_claim_batch_is_all_or_nothing(self):
        """组里有一条不合法：整组都不写，不能出现「点了一次只领到一半」。"""
        status, body = self.post_claim({"ids": ["good-daily", "../bad"], "by": "manual"})
        self.assertEqual(status, 400)
        status, body = self.call("GET", "/api/claims")
        self.assertEqual(json.loads(body)["items"], {})

        status, _ = self.post_claim({"ids": []})
        self.assertEqual(status, 400)

    def test_concurrent_claims_all_land(self):
        """12 个请求同时写：原来共用 claims.tmp 又没锁，会 500 且互相覆盖。

        症状在界面上是「点了已领、刷新又变回待领」，在日志里是一串
        「领取记录写不进本机：[Errno 2] No such file」。
        """
        ids = [f"race-{i}" for i in range(12)]
        results = {}

        def worker(cid):
            results[cid] = self.post_claim({"id": cid, "by": "manual"})[0]

        threads = [threading.Thread(target=worker, args=(cid,)) for cid in ids]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual({code for code in results.values()}, {200})
        status, body = self.call("GET", "/api/claims")
        self.assertEqual(status, 200)
        items = json.loads(body)["items"]
        self.assertEqual(sorted(items), sorted(ids))
        # 临时文件用独立名字，写完就得干净：留下 claims.json.*.tmp 说明并发还在打架。
        self.assertEqual(list(Path(self.tmp.name).glob("claims.json.*.tmp")), [])

    # ---------------------------------------------------------------- 接入接口
    def _patch_accounts(self, path=None):
        """把 accounts.json 指到临时目录：这几个用例会真的写清单。"""
        target = path or (Path(self.tmp.name) / "accounts.json")
        orig = server.setup_wizard.accounts_file
        server.setup_wizard.accounts_file = lambda data_dir=None: target
        self.addCleanup(setattr, server.setup_wizard, "accounts_file", orig)
        return target

    def test_setup_state_matches_catalog(self):
        self._patch_accounts()
        status, body = self.call("GET", "/api/setup")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        catalog = server.setup_wizard.load_catalog()
        self.assertEqual([p["id"] for p in payload["products"]], [p["id"] for p in catalog["products"]])
        self.assertEqual(payload["configured_count"], 0, "临时目录里不该有已配产品")
        self.assertTrue(payload["accounts_file"].endswith("accounts.json"))
        first = payload["products"][0]
        for key in ("id", "name", "channels", "configured", "ready", "missing", "login"):
            self.assertIn(key, first)
        self.assertIsInstance(payload["deps"], list)
        # 网页通道只要求本机有一个 Chromium 内核浏览器；具体是哪个不写进接口，
        # 免得把「用哪个浏览器」变成一份需要跟着维护的清单。
        self.assertEqual([d["key"] for d in payload["deps"]], ["browser"])
        # 导引第一步要能逐项说「目录里缺哪个文件」，不然新人只看到「读不到账本」。
        names = [f["name"] for f in payload["ledger_files"]]
        # requests.json 也在里面：校验器会读它，缺了一样报「文件不存在」。
        self.assertEqual(names, ["billing.json", "snapshot.json", "software.json",
                                 "comparisons.json", "canonical.json", "requests.json"])
        self.assertTrue(all(isinstance(f["present"], bool) for f in payload["ledger_files"]))
        # 「账本里有几条」和「清单里该有几条」要分开给，页面才知道要不要提示补齐。
        self.assertIn("ledger_items", payload)
        self.assertIn("ledger_expected", payload)

    def test_setup_probe_reports_unsaved_products(self):
        """勾了但还没保存的产品：直说「先保存接入」，不去跑采集器的空清单。

        采集器读的是数据目录下的 accounts.json，不是这里打桩的那份；
        不一起打桩的话，这个用例会真的开浏览器采一轮，还会写进本机真实账本。
        """
        self._patch_accounts()
        orig = server.load_accounts_config
        server.load_accounts_config = lambda: {"web": [], "desktop": [], "cli": [],
                                               "bills": [], "subscriptions": []}
        self.addCleanup(setattr, server, "load_accounts_config", orig)
        status, body = self.call(
            "POST", "/api/setup/probe", json.dumps({"products": ["openrouter"]}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, body)
        payload = json.loads(body)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["results"][0]["id"], "openrouter")
        self.assertIn("先点保存接入", payload["results"][0]["note"])
        self.assertEqual(payload["log"], "", "没跑采集，不该回一段堆栈")

    def test_quick_start_opt_in_and_disable(self):
        import os
        import local_usage
        headers = {'Content-Type': 'application/json'}
        home = Path(self.tmp.name).resolve()
        target = home / 'private'
        with mock.patch.dict(os.environ, {'MODEL_DATA_DIR': '', 'TOKENBOOK_CONFIG_DIR': str(home / 'cfg')}), \
                mock.patch.object(server.paths, 'SUGGESTED_DATA_DIR', target), \
                mock.patch.object(local_usage, 'snapshot', return_value={'enabled': True, 'rows': []}) as read:
            server.set_data_dir(ROOT / 'data')
            self.assertEqual(self.call('POST', '/api/settings', '{"local_token_usage":true}', headers)[0], 400)
            self.assertEqual(json.loads(self.call('GET', '/api/local-usage')[1])['enabled'], False)
            status, body = self.call('POST', '/api/setup/ledger', '{"quick_start":true}', headers)
            self.assertEqual(status, 200, body)
            self.assertTrue(json.loads(body)['ledger']['ok'])
            self.assertEqual(json.loads((target / 'billing.json').read_text())['items'], [])
            self.assertEqual(self.call('POST', '/api/settings', '{"local_token_usage":"false"}', headers)[0], 400)
            read.assert_not_called()
            for flag in (True, False):
                status, body = self.call('POST', '/api/settings', json.dumps({'local_token_usage': flag}), headers)
                self.assertEqual(status, 200, body)
                self.assertEqual(json.loads(self.call('GET', '/api/local-usage')[1])['enabled'], flag)
                self.assertEqual(server.load_local_config()['data_dir'], str(target))
            read.assert_called_once()
            server.set_data_dir(ROOT / 'data')
            self.assertEqual(self.call('POST', '/api/setup/ledger', '{"quick_start":true}', headers)[0], 400)
            self.assertTrue(server.is_repo_data())

    def test_setup_ledger_bootstraps_an_empty_dir(self):
        """空目录点「生成账本骨架」：六个文件齐、条目按清单建、不写任何余额。"""
        target = self._patch_accounts()
        target.write_text(json.dumps({"web": [{"id": "openrouter", "name": "OpenRouter", "unit": "美元"}]}),
                          encoding="utf-8")

        fresh = (Path(self.tmp.name) / "fresh").resolve()
        fresh.mkdir()
        # 清单跟账本放同一个目录：初始化工具读的是这里，不是仓库里那份旧路径。
        (fresh / "accounts.json").write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
        orig_data = server.DATA
        server.DATA = fresh
        self.addCleanup(setattr, server, "DATA", orig_data)

        status, body = self.call("POST", "/api/setup/ledger", "{}", {"Content-Type": "application/json"})
        self.assertEqual(status, 200, body)
        payload = json.loads(body)
        self.assertTrue(payload["ok"], payload["ledger"])
        self.assertTrue(all(f["present"] for f in payload["ledger_files"]))
        self.assertEqual(payload["ledger_items"], 1)
        billing = json.loads((fresh / "billing.json").read_text(encoding="utf-8"))
        self.assertEqual([i["id"] for i in billing["items"]], ["openrouter"])
        self.assertIsNone(billing["items"][0]["balance"]["value"])
        self.assertIsNone(billing["items"][0]["paying"])

    def test_setup_ledger_creates_and_switches_to_a_new_dir(self):
        """新用户的一步：给个目录就建库、记住归属、当场切换读取。"""
        self._patch_accounts()
        recorded = {}
        orig_save = server.save_local_config
        server.save_local_config = lambda updates: recorded.update(updates)
        self.addCleanup(setattr, server, "save_local_config", orig_save)

        target = (Path(self.tmp.name) / "my-ledger").resolve()
        status, body = self.call(
            "POST", "/api/setup/ledger", json.dumps({"data_dir": str(target)}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, body)
        payload = json.loads(body)
        self.assertTrue(payload["ok"], payload["ledger"])
        # 目录、六个文件、归属标记一次建好
        self.assertTrue(all(f["present"] for f in payload["ledger_files"]))
        marker = json.loads((target / ".tokenbook.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["schema"], "tokenbook-ledger/v1")
        self.assertTrue(marker["owner"]["user"])
        # 配置写下了新位置，且响应已经指向它——不需要重启服务
        self.assertEqual(recorded.get("data_dir"), str(target))
        self.assertEqual(payload["data_dir"], str(target))
        self.assertEqual(payload["data_source"]["dir"], str(target))
        self.assertTrue(payload["data_source"]["owned_by_me"])

    def test_setup_ledger_refuses_repo_dir_and_relative_paths(self):
        """仓库 data/ 是示例账本，不能拿来建库；相对路径也不接。"""
        for bad in (str(ROOT / "data"), "relative/ledger"):
            status, body = self.call(
                "POST", "/api/setup/ledger", json.dumps({"data_dir": bad}),
                {"Content-Type": "application/json"},
            )
            self.assertEqual(status, 400, (bad, body))

    def test_setup_save_writes_accounts_then_backs_up(self):
        target = self._patch_accounts()
        status, body = self.call(
            "POST", "/api/setup", json.dumps({"products": ["openrouter", "jimeng-vip"]}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, body)
        payload = json.loads(body)
        self.assertEqual(payload["saved"]["selected"], ["openrouter", "jimeng-vip"])
        self.assertEqual(payload["backup"], "", "第一次写入没有旧文件可备份")
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual([e["id"] for e in written["web"] if e.get('enabled', True)], ["openrouter"])
        self.assertEqual([e["id"] for e in written["web"] if not e.get('enabled', True)], ["jimeng-vip"])
        self.assertEqual([e["id"] for e in written["cli"]], ["jimeng-vip"])

        status, body = self.call(
            "POST", "/api/setup", json.dumps({"products": ["openrouter"]}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(json.loads(body)["backup"].startswith("accounts.json.bak-"))
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual([e["id"] for e in written["web"]], ["openrouter"])
        self.assertNotIn("cli", written, "没勾的目录内条目要从清单里移除")

    def test_setup_keeps_handwritten_entries(self):
        """目录外的条目是用户自己加的，页面勾选不该把它删掉。"""
        target = self._patch_accounts()
        target.write_text(json.dumps({
            "web": [
                {"id": "handmade", "name": "手写的", "url": "https://x.test", "unit": "元"},
                {"id": "openrouter", "name": "旧", "url": "https://old.test", "unit": "美元"},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        status, body = self.call(
            "POST", "/api/setup", json.dumps({"products": ["openrouter"]}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, body)
        written = json.loads(target.read_text(encoding="utf-8"))
        ids = [e["id"] for e in written["web"]]
        self.assertEqual(ids, ["handmade", "openrouter"])
        self.assertEqual(written["web"][1]["url"], "https://openrouter.ai/settings/credits")
        self.assertEqual(json.loads(body)["custom"][0]["id"], "handmade")

    def test_setup_rejects_unknown_product(self):
        target = self._patch_accounts()
        target.write_text('{"web": []}\n', encoding="utf-8")
        status, body = self.call(
            "POST", "/api/setup", json.dumps({"products": ["nope"]}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)
        self.assertIn("不认识的产品", json.loads(body)["error"])
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"web": []},
                         "校验失败不能动原文件")

        status, _ = self.call(
            "POST", "/api/setup", json.dumps({"products": "openrouter"}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400, "products 必须是数组")

    def test_data_unavailable_degrades_instead_of_showing_stale(self):
        """配置的数据目录不存在时：文件接口 503 并给原因，meta 明确说「未校验」。"""
        missing = Path(self.tmp.name) / "unmounted"
        for key in ("DATA", "SNAPSHOT", "SOFTWARE", "BILLING", "COMPARISONS", "REQUESTS"):
            self.addCleanup(setattr, server, key, getattr(server, key))
        server.set_data_dir(missing)

        status, body = self.call("GET", "/api/snapshot")
        self.assertEqual(status, 503)
        payload = json.loads(body)
        self.assertEqual(payload["error"], "data unavailable")
        self.assertTrue(payload["reason"])
        self.assertFalse(payload["data_source"]["ok"])

        status, body = self.call("GET", "/api/meta")
        self.assertEqual(status, 200)
        meta = json.loads(body)
        self.assertFalse(meta["data_source"]["ok"])
        self.assertFalse(meta["validation"]["ok"], "数据缺失时不能报告校验通过")
        self.assertTrue(meta["validation"]["skipped"])


    def test_bill_only_status_requires_matching_receipts(self):
        root = Path(self.tmp.name)
        folder = root / 'scratch' / 'collect' / '20260503-095900'
        folder.mkdir(parents=True)
        marker = {'tier':'hourly','complete':False,'finished_at':'2026-05-03T10:00:00+08:00',
                  'ledger_id':server.hashlib.sha256(str(server.DATA.resolve()).encode()).hexdigest()}
        entries = [{'id':'a','payments_only':True}, {'id':'b','subscription_only':True,'bill_page':True},
                   {'id':'c','payments_only':True}, {'id':'d','subscription_only':True}]
        server.BILLING.write_text(json.dumps({'items':[{'id':r['id'],'balance':{'status':'已核验' if r['id']=='c' else '未核验'}} for r in entries]}))
        (folder/'extracted.json').write_text(json.dumps(entries))
        (folder/'channel-results.json').write_text(json.dumps({'a':{'bills':1}, 'b':{'subscriptions':True}, 'c':{'bills':0}, 'd':{'subscriptions':True}}))
        with mock.patch.object(server,'ROOT',root), mock.patch.object(server,'collector_running',return_value=False):
            (folder/'run-complete.json').write_text(json.dumps(marker))
            report = server.build_collector_status()
            self.assertEqual(report['verified_ids'],['a','d'])
            self.assertEqual(report['unverified_ids'],['b','c'])
            (folder/'run-complete.json').write_text(json.dumps(dict(marker,ledger_id='foreign')))
            self.assertEqual(server.build_collector_status()['verified'],0)

    def test_collector_freshness_flags_missed_schedule(self):
        """采集是否超期：必须按「最近一次应触发时间」判断，不能按固定小时数。

        这是「定时任务到底有没有按点跑」的可见证据——不能只看 launchd 报
        loaded，也不能拿几天前的余额冒充今天的。

        固定 26 小时的写法有个致命漏判：每天 09:00 跑，若今天 09:00 没跑，
        上午十点只过了 25 小时，阈值不会响，界面照样显示昨天的余额。
        """
        import datetime as _dt
        from zoneinfo import ZoneInfo

        la = ZoneInfo("America/Los_Angeles")   # 测试注入的例子时区（不是产品默认）；09:00 当地 = 北京次日 01:00
        interval = {"Hour": 9, "Minute": 0}

        def stamp(local_dt):
            """本机某时刻 → 采集目录名。

            目录名是 collect.py 用 datetime.now() 生成的，本质是**本机时区**，
            不带时区信息。这里必须照原样格式化，不能先转成北京时间——
            否则测试会把「本机 09:00」写成「北京 01:00」，跟真实目录对不上。
            """
            return local_dt.strftime("%Y%m%d-%H%M%S")

        def run(local_now, ran_at):
            # 显式注入例子时区：CI 跑在 UTC，靠 /etc/localtime 猜时区会让
            # 同一份用例在某一时区过、在 UTC 必挂。America/Los_Angeles 只是测试夹具，不是产品默认。
            return server.collector_freshness(stamp(ran_at), interval, now=local_now, local_tz=la)

        yesterday = _dt.datetime(2026, 11, 20, 9, 0, tzinfo=la)

        # 今天 10:00，昨天那轮跑过 —— 今天这轮漏了，必须报超期
        f = run(_dt.datetime(2026, 11, 21, 10, 0, tzinfo=la), yesterday)
        self.assertTrue(f["stale"], "今天该跑没跑，即使只过了 25 小时也要报超期")
        self.assertEqual(f["basis"], "schedule")

        # 今天 08:00，还没到点 —— 昨天的数据是正常的
        f = run(_dt.datetime(2026, 11, 21, 8, 0, tzinfo=la), yesterday)
        self.assertFalse(f["stale"], "没到点时不能把昨天的数据报成故障")

        # 刚过点 40 分钟，仍在宽限内 —— 不误报
        f = run(_dt.datetime(2026, 11, 21, 9, 40, tzinfo=la), yesterday)
        self.assertFalse(f["stale"], "宽限期内的迟到不该报警")

        # 过了宽限还没有新数据 —— 报超期
        f = run(_dt.datetime(2026, 11, 21, 9, 50, tzinfo=la), yesterday)
        self.assertTrue(f["stale"], "超过宽限期仍无新数据必须报出来")

        # 今天这轮已跑完 —— 正常
        f = run(_dt.datetime(2026, 11, 21, 9, 50, tzinfo=la),
                _dt.datetime(2026, 11, 21, 9, 2, tzinfo=la))
        self.assertFalse(f["stale"])

        # 机器睡过头，10:02 才补跑 —— 不该因为迟到就被判成故障
        f = run(_dt.datetime(2026, 11, 21, 10, 30, tzinfo=la),
                _dt.datetime(2026, 11, 21, 10, 2, tzinfo=la))
        self.assertFalse(f["stale"], "launchd 唤醒后补跑是正常行为")

        # 目录名按本机时区解析：刚跑完的一轮不能显示成「16 小时前」。
        # 下面用 America/Los_Angeles 做例子（与北京差 16 小时），不是产品默认时区。
        just_ran = run(_dt.datetime(2026, 11, 21, 8, 39, tzinfo=la),
                       _dt.datetime(2026, 11, 21, 8, 33, tzinfo=la))
        self.assertLess(just_ran["age_hours"], 1.0,
                        "本机时区的目录名被当成北京时间解析，会把 6 分钟算成 16 小时")

        # 读不到调度表时才退回固定阈值，并且要如实标注依据
        legacy = server.collector_freshness("20261115-090000",
                                            now=_dt.datetime(2026, 11, 21, 12, 0, tzinfo=server.SHANGHAI),
                                            local_tz=la)
        self.assertEqual(legacy["basis"], "age")
        self.assertTrue(legacy["stale"])

        broken = server.collector_freshness("not-a-timestamp", interval,
                                            now=_dt.datetime(2026, 11, 21, 12, 0, tzinfo=server.SHANGHAI))
        self.assertIsNone(broken["stale"])
        self.assertIsNone(broken["age_hours"])


    def test_power_policy_tells_desktop_from_laptop(self):
        """常开的台式机不该被告知「睡眠时不会准点跑」。

        只看有没有唤醒计划是错的判断：有些机器的 sleep=0，本来就不睡，
        那条提示就是假警报。真正剩下的失败模式是断电后不自启。
        """
        desktop = server.parse_power_policy(
            "AC Power:\n"
            " Sleep On Power Button 1\n"
            " autorestartatconnect 0\n"
            " displaysleep           0\n"
            " disksleep              10\n"
            " sleep                  0\n"
            " autorestart            0\n"
            " womp                   1\n"
        )
        self.assertEqual(desktop["system_sleep_minutes"], 0)
        self.assertIs(desktop["sleeps"], False, "sleep=0 的机器不该被当成会休眠")
        self.assertEqual(desktop["autorestart"], 0)
        self.assertEqual(desktop["disk_sleep_minutes"], 10)

        laptop = server.parse_power_policy(
            "Battery Power:\n sleep 2\n\n"
            "AC Power:\n sleep 15\n autorestart 1\n disksleep 0\n"
        )
        self.assertEqual(laptop["system_sleep_minutes"], 15, "只认 AC 段，别被电池段覆盖")
        self.assertIs(laptop["sleeps"], True)
        self.assertEqual(laptop["autorestart"], 1)

        unknown = server.parse_power_policy("")
        self.assertIsNone(unknown["sleeps"], "读不到就该是未知，不能默认成「不会睡」")
        self.assertIsNone(unknown["autorestart"])

    def test_pick_latest_run_only_trusts_completion_marker(self):
        """「最近一次」只认 run-complete.json，不按条目数猜。

        真实踩过的坑：一轮只采到 2/16 个账户的残缺采集，被旧逻辑
        （extracted.json 条目数 >= 5）静默跳过，界面于是把更早的 5 账户
        测试轮当成了「最近一次」——满屏绿色，实际那天没采全。
        """
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)

        def mk(name, marker=None, entries=0):
            d = tmp / name
            d.mkdir()
            (d / "extracted.json").write_text(
                json.dumps([{"id": f"a{i}"} for i in range(entries)]), encoding="utf-8"
            )
            if marker is not None:
                (d / "run-complete.json").write_text(json.dumps(marker), encoding="utf-8")
            return d

        full = mk("20261121-090005", {"complete": True, "attempted": 16, "configured": 16}, 12)

        # 场景一：09:00 跑完，10:16 那轮中途断掉、没留下标记。
        # 最近一次必须还是 09:00 那轮，断掉的轮次要被点名，不能静默吞掉。
        mk("20261121-101632", None, 5)
        latest, unfinished, last_complete = server.pick_latest_run(sorted(p for p in tmp.iterdir() if p.is_dir()))
        self.assertEqual(latest.name, "20261121-090005")
        self.assertEqual([d.name for d in unfinished], ["20261121-101632"])
        self.assertEqual(last_complete.name, "20261121-090005")

        # 场景二：20:45 又来一轮，采到 2/16 就结束了（有标记但 complete=false）。
        # 它才是最近一次——不能因为账户少就被跳过，那是旧逻辑的错。
        # 但「最近一次完整采集」必须仍然是 09:00：否则新鲜度会被这轮洗白。
        partial = mk("20261121-204517", {"complete": False, "attempted": 2, "configured": 16}, 2)
        latest, unfinished, last_complete = server.pick_latest_run(sorted(p for p in tmp.iterdir() if p.is_dir()))
        self.assertEqual(latest.name, "20261121-204517", "有标记的新一轮才是最近一次")
        self.assertEqual(unfinished, [], "被更新的轮次盖掉的断轮不必再报")
        self.assertEqual(last_complete.name, "20261121-090005", "残缺轮不能当完整采集")
        marker = json.loads((partial / "run-complete.json").read_text(encoding="utf-8"))
        self.assertFalse(marker["complete"])

        # 全都没有标记时退回最新目录，至少不要返回空
        tmp2 = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp2, True)
        (tmp2 / "20261121-235900").mkdir()
        only, rest, done = server.pick_latest_run(sorted(tmp2.iterdir()))
        self.assertEqual(only.name, "20261121-235900")
        self.assertEqual(rest, [])
        self.assertIsNone(done, "没有完整采集过就要如实返回 None")
        self.assertTrue(full.is_dir())

    def test_run_scope_tells_smoke_from_failure(self):
        """「只跑了一个账户」不等于「采集中断」。

        踩过的坑：一次 `--only workbuddy` 的冒烟轮占了「最近一次」的位置，
        总览于是报「最近一轮采集没采全 1/15」，看起来像额度只采到一个。
        其实 15 个账户的余额都在上一次完整采集里，冒烟轮既没让余额失效，
        也不影响守门补采。四种口径必须分开，否则页面天天报一个不存在的故障。
        """
        self.assertEqual(
            server.run_scope({"complete": True, "attempted": 16, "configured": 15}), "complete"
        )
        self.assertEqual(
            server.run_scope({"complete": False, "attempted": 1, "configured": 15, "only": ["workbuddy"]}),
            "partial", "记了 --only 就是定向采集，不是故障",
        )
        self.assertEqual(
            server.run_scope({"complete": False, "attempted": 1, "configured": 15, "only": None}),
            "single", "只有一个账户的证据、又没记 --only：不报警，交给 freshness 兜底",
        )
        self.assertEqual(
            server.run_scope({"complete": False, "attempted": 5, "configured": 15}),
            "short", "试过多个却没试全，才是断在半路",
        )
        self.assertEqual(server.run_scope({}), "short")
        self.assertEqual(server.run_scope({"complete": None, "attempted": None}), "short")

    def test_run_scope_knows_interval_tiers(self):
        """分档轮不是残缺轮。

        踩过的坑：complete 只给每日档（只有它读账单和桌面 App），于是每小时
        那轮恒为 complete=false。界面拿 complete 判「断在半路」，就出现
        「只试了 15/15 个账户就结束了」——数字自己都在说没少试。
        """
        self.assertEqual(
            server.run_scope({"complete": False, "tier": "hourly", "attempted": 15, "configured": 15}),
            "tiered",
        )
        self.assertEqual(
            server.run_scope({"complete": False, "tier": "slow", "attempted": 5, "configured": 0}),
            "tiered",
            "账单档的 configured 只数额度账户，0 不等于残缺",
        )
        self.assertEqual(
            server.run_scope({"complete": False, "tier": "hourly", "attempted": None}),
            "tiered",
            "分档轮没记数就不猜故障",
        )
        self.assertEqual(
            server.run_scope({"complete": False, "tier": "hourly", "attempted": 3, "configured": 15}),
            "short",
            "分档轮真断在半路也得报",
        )
        self.assertEqual(
            server.run_scope({"complete": False, "attempted": 5, "configured": 15}),
            "short",
            "没有 tier 的老标记仍按每日档判",
        )

    def test_lock_tells_running_from_finished(self):
        """「正在跑」只能问锁，不能问 launchd。

        launchd 的 state 只看得到每日那个任务；小时档跑在另一个 plist 下，
        它正跑的时候每日任务照样显示「空闲」。于是刚开跑那轮（还没有
        run-complete.json）会被列进「上一轮没跑完、未计入」，每小时一次假警报。
        锁是采集器自己抢的：文件残留但没人握锁 = 上一轮早就跑完了。
        """
        import fcntl

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        old = server.BILLING
        server.BILLING = tmp / "billing.json"
        self.addCleanup(lambda: setattr(server, "BILLING", old))

        self.assertFalse(server.collector_running(), "没有锁文件就是没在跑")

        lock = tmp / "collector.lock"
        lock.write_text("12345 2026-12-03T06:13:30\n", encoding="utf-8")
        self.assertFalse(server.collector_running(), "锁文件残留但没人握锁，说明已经跑完")

        fh = open(lock, "a+", encoding="utf-8")
        self.addCleanup(fh.close)
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertTrue(server.collector_running(), "锁被另一个句柄握着，就是正在跑")

    def test_spend_includes_confirmed_first_sync_only(self):
        import hashlib
        root = Path(self.tmp.name)
        ledger_id = hashlib.sha256(str(server.DATA.resolve()).encode()).hexdigest()
        def add(kind, minute, value, ch='web', owner=ledger_id, done=True):
            folder = root / 'scratch' / kind / f'20261214-19{minute:02d}00'
            folder.mkdir(parents=True)
            marker = {'ledger_id':owner, 'finished_at':f'2026-12-14T19:{minute:02d}:20+08:00' if done else None}
            (folder / 'run-complete.json').write_text(json.dumps(marker))
            (folder / 'channel-results.json').write_text(json.dumps({'a':{ch:True}}))
            (folder / 'extracted.json').write_text(json.dumps([{'id':'a','value':value,'unit':'百分比'}]))
        add('probe', 10, 80)
        add('probe', 12, 79, owner='other')
        add('probe', 13, 78, ch='subscriptions')
        add('probe', 14, 77, done=False)
        add('collect', 15, 76, owner='other')
        add('collect', 20, 75)
        with mock.patch.object(server, 'ROOT', root):
            data = server.build_spend_series({'a':{'id':'a'}})
        self.assertEqual(data['runs'],2)
        self.assertEqual([pt[1] for pt in data['series'][0]['points']], [80,75])
        self.assertEqual(data['series'][0]['delta'], -5)

    def test_spend_series_cuts_at_jumps_outside_scale(self):
        """余额曲线只在「同一口径的连续段」里算变化。

        踩过的坑：WorkBuddy 的余额从 734 跳到 9,398（抓错字段），首尾相减得到
        +8664，会被当成「额度涨了」或「消耗为负」。更常见的是月中充值、订阅
        回满——那不是消耗。所以口径一变就切断，只认最后一段，前面几段只用来
        数断点次数；并且账本里没有价格字段时必须明说算不出花销。
        """
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        collect = tmp / "scratch" / "collect"
        collect.mkdir(parents=True)

        def run(name, rows):
            d = collect / name
            d.mkdir()
            (d / "extracted.json").write_text(json.dumps(rows), encoding="utf-8")

        # 09:00 → 10:00 同一口径缓慢下降；11:00 抓到错误字段暴涨；12:00 起新口径
        run("20261121-090000", [{"id": "wb", "value": 734, "unit": "积分"}])
        run("20261121-100000", [{"id": "wb", "value": 700, "unit": "积分"}])
        run("20261121-110000", [{"id": "wb", "value": 9398, "unit": "积分"}])
        run("20261121-120000", [{"id": "wb", "value": 9300, "unit": "积分"},
                                {"id": "gm", "value": 100, "unit": "次"}])
        run("20261121-130000", [{"id": "wb", "value": 9250, "unit": "积分"},
                                {"id": "gm", "value": 100, "unit": "次"}])
        # 同一分钟内重复的条目（同一轮重跑）只算一个点，取后值
        run("20261121-140000", [{"id": "wb", "value": 9260, "unit": "积分"},
                                {"id": "wb", "value": 9240, "unit": "积分"},
                                {"id": "gm", "value": 100, "unit": "次"}])

        orig_root = server.ROOT
        server.ROOT = tmp
        self.addCleanup(setattr, server, "ROOT", orig_root)

        result = server.build_spend_series(
            {"wb": {"id": "wb", "name": "WorkBuddy", "paying": True},
             "gm": {"id": "gm", "name": "集梦", "paying": False}}
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["runs"], 6)

        by_id = {s["id"]: s for s in result["series"]}
        wb = by_id["wb"]
        self.assertEqual(wb["jumps"], 1, "110000 那次暴涨必须被判成断点")
        self.assertEqual(
            wb["delta"], -158.0,
            "断点前那段（734→700）丢掉；从新口径的 9398 起算到 9240",
        )
        self.assertEqual(wb["hours"], 3.0, "最后一段是 11:00 到 14:00")
        self.assertEqual(wb["per_day"], -1264.0)
        self.assertTrue(wb["comparable"])
        # points 只给最近一段：断点前的 734→700 不画。否则图上是一根从 700 直冲 9398
        # 的陡升线，而底部「窗口 -158」只算最近一段，图和数字互相打脸。
        self.assertEqual(
            [p[1] for p in wb["points"]], [9398.0, 9300.0, 9250.0, 9240.0],
            "只返回断点之后那一整段（同一分钟内的重复已去重）",
        )
        self.assertEqual(wb["name"], "WorkBuddy")

        # 余额一直不动的账户：可比但变化为 0，不能报成「见底」也不能丢
        gm = by_id["gm"]
        self.assertEqual(gm["delta"], 0.0)
        self.assertEqual(gm["per_day"], 0.0)

        # 账本没有价格 → 不画花销曲线，并点名缺哪些数据
        self.assertFalse(result["cost"]["available"])
        self.assertEqual(result["cost"]["unpriced_accounts"], ["WorkBuddy"])
        self.assertTrue(result["cost"]["needs"])
        self.assertTrue(result["window"]["from"].startswith("2026-11-21T09:00"))
        self.assertTrue(result["window"]["to"].startswith("2026-11-21T14:00"))

    def test_spend_series_reads_the_quota_window_that_matters(self):
        """百分比账户要取「有意义的那个额度窗口」，而且不同量纲不能混在一条线上。

        踩过的两个坑：
        1) Antigravity 的 value 一度写成「5 小时池」，但周池数字就在同一行的 quote 里。
           5 小时池刚重置就永远是 100%，画出来是一条贴着 100% 的平线，中间夹着 0.8%
           这种真消耗——看着像「额度突然又满了」。周额度才是要看的那个。
        2) 若前几轮抽到的是「按需钱包 -$2.50」（美元），后来才改成周额度百分比。
           两个量纲落在同一条曲线上，就是先贴底再跳到 50% 的假折线。
        """
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        collect = tmp / "scratch" / "collect"
        collect.mkdir(parents=True)

        def run(name, rows):
            d = collect / name
            d.mkdir()
            (d / "extracted.json").write_text(json.dumps(rows), encoding="utf-8")

        def agy(five_hour, weekly):
            # value 故意写成 5 小时池，模拟修规则之前落进账本的那些轮次
            return {"id": "agy", "value": five_hour, "unit": "百分比",
                    "quote": f"gemini-5h={five_hour}% gemini-weekly={weekly}% 3p-5h=100% 3p-weekly=0%"}

        run("20261125-090000", [agy(56.6, 89), {"id": "dv", "value": -2.50, "unit": "美元"}])
        run("20261126-090000", [agy(0.8, 48.7), {"id": "dv", "value": 50, "unit": "百分比"}])
        run("20261127-090000", [agy(100, 25), {"id": "dv", "value": 28, "unit": "百分比"}])

        orig_root = server.ROOT
        server.ROOT = tmp
        self.addCleanup(setattr, server, "ROOT", orig_root)

        result = server.build_spend_series({})
        by_id = {s["id"]: s for s in result["series"]}

        ag = by_id["agy"]
        self.assertEqual([p[1] for p in ag["points"]], [89.0, 48.7, 25.0],
                         "要按 quote 里的 gemini-weekly 重算，而不是沿用当时的 5 小时池")
        self.assertEqual(ag["delta"], -64.0)
        self.assertEqual(ag["jumps"], 0, "周额度一路下降是消耗，不是断点")

        dv = by_id["dv"]
        self.assertEqual(dv["unit"], "百分比")
        self.assertEqual([p[1] for p in dv["points"]], [50.0, 28.0],
                         "美元钱包那些点属于另一个量纲，必须丢掉")

    def test_spend_series_keeps_real_drops_in_credits(self):
        """积分往下掉是消耗，不是换口径。

        踩过的坑：WorkBuddy 一天从 7,290 掉到 4,438 再掉到 2,158（-39%、-44%），
        旧规则对「变动超过 25%」不分方向一律切断，于是每次采样都成了新的一段，
        最后只剩一个点，趋势图永远显示「等待第 2 次有效采集」——一个每天都在
        大量消耗的主力账户，在额度趋势里等于不存在。
        向上跳（充值 / 套餐回满）才是真的换口径，仍然要切断。
        """
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        collect = tmp / "scratch" / "collect"
        collect.mkdir(parents=True)

        def run(name, value):
            d = collect / name
            d.mkdir()
            (d / "extracted.json").write_text(
                json.dumps([{"id": "wb", "value": value, "unit": "积分"}]), encoding="utf-8"
            )

        run("20261124-090000", 9000)
        run("20261125-090000", 7290)
        run("20261126-090000", 4438)
        run("20261127-090000", 2158)

        orig_root = server.ROOT
        server.ROOT = tmp
        self.addCleanup(setattr, server, "ROOT", orig_root)

        wb = {s["id"]: s for s in server.build_spend_series({})["series"]}["wb"]
        self.assertEqual(wb["jumps"], 0, "一路下降是消耗，不能判成断点")
        self.assertEqual([p[1] for p in wb["points"]], [9000.0, 7290.0, 4438.0, 2158.0])
        self.assertEqual(wb["delta"], -6842.0)
        self.assertEqual(wb["hours"], 72.0)

        # 再充一笔：向上跳必须切断，之前的消耗不能再算进最近一段
        run("20261128-090000", 7158)
        wb = {s["id"]: s for s in server.build_spend_series({})["series"]}["wb"]
        self.assertEqual(wb["jumps"], 1, "充值向上跳必须判成断点")
        self.assertEqual([p[1] for p in wb["points"]], [7158.0], "断点之后只有最新一个点")
        self.assertFalse(wb["comparable"])

    def test_spend_series_appends_live_weekly_reset(self):
        # Ledger already has the new week, but no collect has run yet.
        # Grok old-week samples 76, 25, 9 (last 21:32); verified balance 99.9 at 22:01.
        # 9 -> 99.9 is a weekly refill: cut the series, last segment is only the live point.
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        collect = tmp / "scratch" / "collect"
        collect.mkdir(parents=True)

        def run(name, value):
            d = collect / name
            d.mkdir()
            (d / "extracted.json").write_text(
                json.dumps([{"id": "grok-bot-ultra", "value": value, "unit": "百分比"}]),
                encoding="utf-8",
            )

        run("20261128-210000", 76)
        run("20261128-211500", 25)
        run("20261128-213200", 9)

        orig_root = server.ROOT
        server.ROOT = tmp
        self.addCleanup(setattr, server, "ROOT", orig_root)

        ledger = {
            "grok-bot-ultra": {
                "id": "grok-bot-ultra",
                "name": "Grok Bot Ultra",
                "balance": {
                    "status": "已核验",
                    "value": 99.9,
                    "unit": "百分比",
                    "as_of": datetime(2026, 11, 28, 22, 1, 13).astimezone().isoformat(),
                },
            }
        }
        grok = {s["id"]: s for s in server.build_spend_series(ledger)["series"]}["grok-bot-ultra"]
        self.assertEqual(grok["jumps"], 1)
        self.assertEqual([p[1] for p in grok["points"]], [99.9])
        self.assertFalse(grok["comparable"])
        self.assertEqual(grok["delta"], 0.0)
        self.assertIsNone(grok["per_day"])

        stale = {
            "grok-bot-ultra": {
                "id": "grok-bot-ultra",
                "name": "Grok Bot Ultra",
                "balance": {
                    "status": "已核验",
                    "value": 9.0,
                    "unit": "百分比",
                    "as_of": datetime(2026, 11, 28, 21, 32, 0).astimezone().isoformat(),
                },
            }
        }
        still = {s["id"]: s for s in server.build_spend_series(stale)["series"]}["grok-bot-ultra"]
        self.assertEqual(still["jumps"], 0)
        self.assertEqual([p[1] for p in still["points"]], [76.0, 25.0, 9.0])

    def test_spend_endpoint_shape(self):
        """接口即使没有采集数据也要 200 + ok=false，不能让前端拿到 404。"""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "scratch" / "collect").mkdir(parents=True)
        orig_root = server.ROOT
        server.ROOT = tmp
        self.addCleanup(setattr, server, "ROOT", orig_root)

        status, body = self.call("GET", "/api/spend")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["series"], [])
        self.assertFalse(payload["cost"]["available"])

    def test_example_spend_history_fills_empty_scratch(self):
        """第一次打开示例账本时，允许用仓库自带的演示采集序列画出趋势。

        本机 scratch 一旦有真实采集，绝不能把这份演示序列混进去。
        """
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "scratch" / "collect").mkdir(parents=True)
        data = tmp / "data"
        data.mkdir()
        shutil.copyfile(ROOT / "data" / "spend-history.json", data / "spend-history.json")

        orig_root, orig_data = server.ROOT, server.DATA
        server.ROOT = tmp
        server.DATA = data
        self.addCleanup(setattr, server, "ROOT", orig_root)
        self.addCleanup(setattr, server, "DATA", orig_data)

        empty = server.build_spend_series({})
        self.assertTrue(empty["ok"], empty)
        self.assertEqual(empty["runs"], 4)
        self.assertTrue(empty["example"])
        ids = {s["id"] for s in empty["series"]}
        self.assertTrue({"example-buddy", "example-devin", "example-grok", "example-router"} <= ids)

        # 有真实采集时走 scratch，不读示例序列。
        run = tmp / "scratch" / "collect" / "20261128-100000"
        run.mkdir()
        (run / "extracted.json").write_text(
            '[{"id": "wb", "value": 10, "unit": "积分"}]', encoding="utf-8"
        )
        run2 = tmp / "scratch" / "collect" / "20261128-110000"
        run2.mkdir()
        (run2 / "extracted.json").write_text(
            '[{"id": "wb", "value": 8, "unit": "积分"}]', encoding="utf-8"
        )
        real = server.build_spend_series({"wb": {"id": "wb", "name": "WB"}})
        self.assertEqual(real["runs"], 2)
        self.assertFalse(real["example"])
        self.assertEqual([s["id"] for s in real["series"]], ["wb"])


    def test_example_due_tokens_resolve_at_serve_time(self):
        """示例账本的 example:+3h 在读取时变成绝对时间；真实 ISO 不动。

        换一个更晚的 now 再解析，仍然是「从那时起 3 小时」，不会变成已过期。
        """
        from zoneinfo import ZoneInfo
        shanghai = ZoneInfo("Asia/Shanghai")
        frozen = datetime(2026, 11, 29, 10, 0, tzinfo=shanghai)
        raw = {
            "verified_at": "example:-90m",
            "items": [
                {"id": "demo", "usage_windows": [{"name": "w", "used_percent": 10, "reset_label": "example:+3h"}]},
                {"id": "keep", "membership": {"expires_at": "2027-12-31T00:00:00+08:00"}},
            ],
        }
        got = server.materialize_example_dues(raw, frozen)
        self.assertEqual(got["verified_at"], "2026-11-29T08:30:00+08:00")
        window = got["items"][0]["usage_windows"][0]
        self.assertEqual(window["reset_at"], "2026-11-29T13:00:00+08:00")
        self.assertIn("13:00", window["reset_label"])
        self.assertIn("北京时间", window["reset_label"])
        self.assertEqual(got["items"][1]["membership"]["expires_at"], "2027-12-31T00:00:00+08:00")

        later = datetime(2026, 12, 10, 15, 0, tzinfo=shanghai)
        again = server.materialize_example_dues(raw, later)
        self.assertEqual(again["items"][0]["usage_windows"][0]["reset_at"], "2026-12-10T18:00:00+08:00")
        self.assertEqual(again["items"][1]["membership"]["expires_at"], "2027-12-31T00:00:00+08:00")

    def test_example_billing_api_rewrites_due_tokens(self):
        """/api/billing 对示例记号改写后返回；响应里不应再出现 example:+3h。"""
        import json as _json
        src = ROOT / "data" / "billing.json"
        self.assertTrue(src.is_file())
        shutil.copyfile(src, server.BILLING)
        before = datetime.now().astimezone()
        status, body = self.call("GET", "/api/billing")
        self.assertEqual(status, 200, body)
        payload = _json.loads(body)
        dumped = _json.dumps(payload.get("items") or [], ensure_ascii=False)
        self.assertNotIn("example:+3h", dumped)
        self.assertNotIn("example:+24h", dumped)
        items = {row["id"]: row for row in payload.get("items") or []}
        self.assertIn("example-grok", items)
        reset_at = items["example-grok"]["usage_windows"][0].get("reset_at")
        self.assertTrue(reset_at, "3 小时窗口应被写成绝对时间")
        at = datetime.fromisoformat(reset_at)
        delta_h = (at - before).total_seconds() / 3600
        self.assertGreater(delta_h, 2.5)
        self.assertLess(delta_h, 3.5)
        expires_at = items["example-buddy"]["credit_batches"][0]["expires_at"]
        exp = datetime.fromisoformat(expires_at)
        delta_h = (exp - before).total_seconds() / 3600
        self.assertGreater(delta_h, 23.5)
        self.assertLess(delta_h, 24.5)

    def test_default_fx_rate_is_in_a_sane_band(self):

        """兜底汇率只在没手填时生效，但一个明显不对的默认值会直接算错月度总额。

        这条不锁具体数字（汇率本来就该动），只挡住「7.25 那种上一个时代的价」
        或者写反了（CNY→USD）的情况。
        """
        self.assertTrue(5.5 <= server.USD_CNY_DEFAULT <= 8.5,
                        f"USD→CNY 默认汇率看起来不对：{server.USD_CNY_DEFAULT}")

    def test_costs_reports_whether_server_code_is_stale(self):
        """改完 server.py 忘了重启时，接口必须自己说出来。

        否则症状是「界面明明改了却没变」：前端拿到的还是旧进程里的旧常量
        （汇率 7.25 就是这么残留的），排查会一路跑到浏览器缓存上去。
        """
        status, body = self.call("GET", "/api/costs")
        self.assertEqual(status, 200)
        server = json.loads(body).get("server")
        self.assertIsInstance(server, dict)
        self.assertIn("stale", server)
        self.assertFalse(server["stale"], "刚启动的进程不应被判为落后于代码")
        self.assertIn("booted_at", server)
        self.assertIn("code_mtime", server)

    def test_monthly_costs_persist_and_snapshot_history(self):
        """月费是用户录入的真实金额；保存时留当月快照，不从额度余额反推花销。"""
        status, body = self.call("GET", "/api/costs")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["items"], {})
        payload = {
            "usd_to_cny": 7.25,
            "items": {
                "devin-pro": {"amount": 20, "currency": "USD"},
                "jimeng-vip": {"amount": 30, "currency": "CNY"},
            },
        }
        status, body = self.call(
            "POST", "/api/costs", json.dumps(payload), {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, body)
        saved = json.loads(body)
        month = saved["current_month"]
        self.assertEqual(saved["history"][month]["total_cny"], 175.0)
        self.assertEqual(saved["history"][month]["items"]["devin-pro"]["currency"], "USD")
        # 留空/0 的语义是未定价；用 None 删除，历史月份不被后续修改覆盖。
        status, body = self.call(
            "POST", "/api/costs", json.dumps({"items": {"jimeng-vip": None}}),
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        updated = json.loads(body)
        self.assertNotIn("jimeng-vip", updated["items"])
        self.assertEqual(updated["history"][month]["total_cny"], 145.0)
        status, body = self.call("GET", "/api/costs")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["history"][month]["total_cny"], 145.0)

    def test_repo_ledger_uses_demo_costs_and_refuses_writes(self):
        """示例账本必须连「实付价」一起换成演示值，且拒绝写入。

        12-06 的事故：页面挂着「数字均为演示」的横幅，本月消费却是本机
        `~/.config/tokenbook/monthly-costs.json` 算出来的真钱，README 截图把
        全年支出拍了进去。横幅盖不住数字，所以数据和只读都要在服务端兜住。
        """
        orig = server.DATA
        self.addCleanup(server.set_data_dir, orig)
        server.set_data_dir(server.ROOT / "data")

        costs = server.load_monthly_costs()
        self.assertTrue(costs["items"], "示例账本应带演示录入价，不能回落到本机配置")
        self.assertEqual(costs["usd_to_cny"], 7.10, "演示汇率与真实汇率要能区分开")
        self.assertTrue(costs["history"], "演示历史缺失，趋势图会变成一条平线")

        with self.assertRaises(ValueError):
            server.save_monthly_costs(
                {"items": {"example-buddy": {"amount": 1, "currency": "CNY", "cycle": "monthly"}}}
            )

    def test_subscription_effective_month(self):
        current = datetime.now(server.SHANGHAI).strftime('%Y-%m')
        item = {'amount': 1200, 'currency':'CNY', 'cycle':'yearly', 'start_month':'2020-01'}
        server.save_monthly_costs({'items':{'sample':item}})
        result = server.load_monthly_costs()
        self.assertEqual(result['items']['sample']['start_month'],'2020-01')
        self.assertEqual(list(result['history']),[current])
        self.assertEqual(result['history'][current]['total_cny'],100)
        server.save_monthly_costs({'items':{'sample':{'amount':1200,'cycle':'yearly'}}})
        self.assertEqual(server.load_monthly_costs()['items']['sample']['start_month'],'2020-01')
        for bad in ('2099-12','2024-14','2025-1'):
            with self.assertRaises(ValueError):
                server.save_monthly_costs({'items':{'sample':dict(item, start_month=bad)}})
        self.assertEqual(server.load_monthly_costs()['items']['sample'],item)

    def test_yearly_cost_items_amortize_in_snapshot_total(self):
        """年费按周期原价入库，快照总额必须按月摊，不能把全年写进当月。"""
        payload = {
            "usd_to_cny": 7.10,
            "items": {
                "example-devin": {"amount": 200, "currency": "USD"},
                "example-yearly": {"amount": 1200, "currency": "CNY", "cycle": "yearly"},
            },
        }
        status, body = self.call(
            "POST", "/api/costs", json.dumps(payload), {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, body)
        saved = json.loads(body)
        self.assertEqual(saved["items"]["example-yearly"]["cycle"], "yearly")
        self.assertEqual(saved["items"]["example-yearly"]["amount"], 1200)
        self.assertEqual(saved["items"]["example-devin"]["cycle"], "monthly")
        # 200 * 7.10 + 1200/12 = 1420 + 100
        self.assertEqual(saved["history"][saved["current_month"]]["total_cny"], 1520.0)

    def test_schedule_view_shows_beijing_equivalent(self):
        """launchd 的钟点是本机时区；界面全用北京时间，两个都要给。

        下面用 America/Los_Angeles 做例子（不是产品默认时区）：当地 09:00，
        冬天（PST, UTC-8）是北京次日 01:00，夏天（PDT, UTC-7）是北京 00:00。
        差一小时也要算对，否则夏令时切换后会对不上。
        """
        import datetime as _dt
        from zoneinfo import ZoneInfo

        la = ZoneInfo("America/Los_Angeles")
        interval = {"Hour": 9, "Minute": 0}

        winter_now = _dt.datetime(2026, 11, 21, 8, 0, tzinfo=la)
        winter = server.schedule_view(interval, now=winter_now, tz=la)
        self.assertEqual(winter["local"], "09:00")
        self.assertEqual(winter["local_tz"], "America/Los_Angeles")
        self.assertEqual(winter["beijing"], "01:00")
        self.assertTrue(winter["tz_differs"])
        self.assertEqual(winter["next_fire_label"], "11-22 01:00")

        summer_now = _dt.datetime(2026, 7, 15, 8, 0, tzinfo=la)
        summer = server.schedule_view(interval, now=summer_now, tz=la)
        self.assertEqual(summer["beijing"], "00:00", "夏令时下应比冬天早一小时")

        # 本机时区就是北京时，不该画蛇添足提示时差
        sh = ZoneInfo("Asia/Shanghai")
        same = server.schedule_view(interval, now=_dt.datetime(2026, 11, 21, 7, 0, tzinfo=sh), tz=sh)
        self.assertEqual(same["beijing"], "09:00")
        self.assertFalse(same["tz_differs"])

        self.assertIsNone(server.schedule_view(None, tz=la))

    def test_skills_endpoints(self):
        """Skills 列表、单文件下载、zip 打包以及白名单测试校验。"""
        status, body = self.call("GET", "/api/skills")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(payload["total"], 10)
        ids = {x["id"] for x in payload["items"]}
        self.assertIn("devin-cli", ids)
        self.assertIn("openrouter-api", ids)

        st_md, md_body = self.call("GET", "/api/skills/devin-cli/download")
        self.assertEqual(st_md, 200)
        self.assertIn("name: devin-cli", md_body.decode("utf-8"))

        st_zip, zip_body = self.call("GET", "/api/skills/bundle.zip")
        self.assertEqual(st_zip, 200)
        self.assertTrue(zip_body.startswith(b"PK"))

        # 非法 slug 必须返回 404，防止命令注入
        st_bad, _ = self.call(
            "POST",
            "/api/skills/test",
            body=json.dumps({"id": "rm -rf /", "mode": "probe"}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Origin": f"http://127.0.0.1:{self.port}",
            },
        )
        self.assertEqual(st_bad, 404)


class WorkBuddyRuleTest(unittest.TestCase):
    """WorkBuddy 套餐卡解析。

    这套断言是从真实故障里长出来的：账本上「体验版 / 未开通付费套餐」写了两个月，
    而页面上早就显示「高级版 · 连续包月 · 到期自动续费」。规则只读「剩余积分」，
    不读套餐名，于是 paying 永远停在手写的那一次。
    """

    # 与真实快照同构：顶部有账号等级「个人版」，营销长句里还藏着「标准版」，
    # 真正的套餐名在套餐卡里。
    PAGE = """\
        text "DemoBoom"
        text "个人版"
          text "欢迎体验"
            text "WorkBuddy"
            text "，首月赠送个人标准版基础积分权益，助您快速开启 AI 办公新体验"
              heading
                text "高级版"
              container
                paragraph
                  container
                    text "连续包月"
                    text "· 到期自动续费"
                  button [ref=92]
                    text "关闭自动续费"
                paragraph
                  text "到期时间"
                  text "2026/12/21 07:46:42"
              text "剩余积分"
              container
                text "1,250.75"
                container
                  text "/"
                  text "10,126"
"""

    def test_reads_plan_from_package_card_not_marketing_copy(self):
        from tools.collector.rules import rule_workbuddy

        r = rule_workbuddy(self.PAGE)
        self.assertEqual(r["plan"], "高级版 · 连续包月", "套餐名必须取套餐卡里的版本，不能取顶部账号等级或营销文案")
        self.assertIs(r["paid"], True, "读到「版本 + 续费方式」就是付费档，必须能推出 paying")
        self.assertIs(r["auto_renew"], True, "页面能点「关闭自动续费」，说明现在是开着的")
        self.assertEqual(r["value"], 1250.75)
        self.assertEqual(r["renewal"]["at"][:10], "2026-12-21")

    def test_trial_plan_is_not_paid(self):
        from tools.collector.rules import rule_workbuddy

        r = rule_workbuddy(self.PAGE.replace("高级版", "体验版").replace("连续包月", "月付"))
        self.assertEqual(r["plan"], "体验版 · 月付")
        self.assertIs(r["paid"], False, "体验版不能算付费账户")

    def test_same_expiry_keeps_two_buckets_apart(self):
        """基础积分和赠送积分常常同一时刻到期，只按时间做键会把一桶吃掉。"""
        from tools.collector.collect import _batch_key

        a = {"bucket": "基础积分", "expires_at": "2026-12-21T23:46:42+08:00"}
        b = {"bucket": "赠送积分", "expires_at": "2026-12-21T23:46:42+08:00"}
        self.assertNotEqual(_batch_key(a), _batch_key(b))




class SpendRunwayTest(unittest.TestCase):
    """「按现在的速度还能撑多久」：总账额度表的核心一列。"""

    def _pts(self, values, step_h=24):
        start = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        return [(start + timedelta(hours=i * step_h), v) for i, v in enumerate(values)]

    def test_linear_burn(self):
        r = server.spend_runway(self._pts([100, 90, 80, 70]))
        self.assertAlmostEqual(r["rate_per_day"], -10.0)
        self.assertAlmostEqual(r["days_left"], 7.0)
        self.assertTrue(r["empty_at"].startswith("2026-12-11"))

    def test_only_last_seven_days_count(self):
        # 前面一个月每天掉 1，最近 7 天每天掉 10：只认最近的
        old = [200 - i for i in range(30)]
        recent = [old[-1] - 10 * (i + 1) for i in range(7)]
        r = server.spend_runway(self._pts(old + recent))
        self.assertAlmostEqual(r["rate_per_day"], -10.0, places=0)

    def test_flat_balance_has_no_runway(self):
        r = server.spend_runway(self._pts([35.88] * 6))
        self.assertIsNone(r["days_left"])

    def test_rising_balance_has_no_runway(self):
        r = server.spend_runway(self._pts([7359, 7500, 8000]))
        self.assertIsNone(r["days_left"])

    def test_just_emptied_is_zero(self):
        r = server.spend_runway(self._pts([100, 50, 0]))
        self.assertEqual(r["days_left"], 0)
        self.assertFalse(r["empty"])

    def test_always_zero_is_not_used_up(self):
        """MiniMax 没开 Key、B 站大积分没攒：一直是 0 不等于刚用完，别进红色待办。"""
        r = server.spend_runway(self._pts([0, 0, 0, 0]))
        self.assertIsNone(r["days_left"])
        self.assertTrue(r["empty"])

    def test_too_short_sample_gives_no_rate(self):
        """跨度不到一小时：点太稀，说「还不知道」，不许直接说「不会用完」。"""
        pts = [(datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc), 100.0),
               (datetime(2026, 12, 1, 9, 25, tzinfo=timezone.utc), 99.0)]
        r = server.spend_runway(pts)
        self.assertIsNone(r["rate_per_day"])
        self.assertIsNone(r["days_left"])
        self.assertEqual(r["reason"], "short")

    def test_two_hour_sample_still_gives_an_estimate(self):
        """刚开的额度只采到两小时，也要给速度，并标成「仅供参考」。

        卡 6 小时门槛的结果是：devin-pro 采了一小时、明明在掉，页面却写「不会用完」。
        """
        r = server.spend_runway(self._pts([100, 99], step_h=2))
        self.assertAlmostEqual(r["rate_per_day"], -12.0, places=1)
        self.assertEqual(r["basis_hours"], 2.0)
        self.assertEqual(r["confidence"], "low")
        self.assertEqual(r["reason"], "ok")

    def test_solid_span_is_full_confidence(self):
        r = server.spend_runway(self._pts([100, 90, 80, 70]))
        self.assertEqual(r["confidence"], "ok")

    def test_flat_balance_says_flat_not_short(self):
        # 「真的没在用」和「还不知道」是两件事，界面要分开写。
        r = server.spend_runway(self._pts([35.88] * 6))
        self.assertEqual(r["reason"], "flat")


class AntigravitySkillTest(unittest.TestCase):
    """antigravity-cli 连通测试：只认官方 agy 直连。"""

    def test_cli_fail_markers_still_catch_eligibility(self):
        import skills_hub
        text = "Eligibility check failed: Your current account is not eligible for Antigravity, because it is not currently available in your location."
        self.assertEqual(skills_hub._reply_fail_marker(text), "eligibility check failed")

    def test_official_path_label(self):
        import skills_hub
        self.assertEqual(skills_hub.OFFICIAL_AGY_PATH, "official-agy")
        spec = skills_hub.SPEC_BY_ID["antigravity-cli"]
        joined = "\n".join(spec.get("notes") or [])
        self.assertNotIn("127.0.0.1", joined)


if __name__ == "__main__":
    unittest.main()
