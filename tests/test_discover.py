# -*- coding: utf-8 -*-
"""本机自动发现与零密钥配置导入/导出单测。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import discover  # noqa: E402
import ops_config  # noqa: E402
import schedule_meta  # noqa: E402


class DiscoverApplyAndProfileTest(unittest.TestCase):
    def test_apply_services_and_remove_preserves_existing_checks(self):
        with tempfile.TemporaryDirectory() as td:
            ops_file = Path(td) / "ops.json"
            with mock.patch.object(ops_config, "home_path", return_value=ops_file):
                added, removed = discover._apply_services([
                    {"name": "我的后端", "url": "http://127.0.0.1:8080/health"},
                    {"name": "重复项", "url": "http://127.0.0.1:8080/health"},
                    {"name": "非法协议", "url": "ftp://127.0.0.1:21/"},
                ])
                self.assertEqual((added, removed), (1, 0))
                saved = json.loads(ops_file.read_text(encoding="utf-8"))
                # 默认的系统盘/端口检查必须还在
                types = [c["type"] for c in saved["checks"]]
                self.assertIn("disk", types)
                self.assertIn("http", types)

                # 移除刚刚加的 HTTP 服务，保留 disk
                added2, removed2 = discover._apply_services([], ["http://127.0.0.1:8080/health"])
                self.assertEqual((added2, removed2), (0, 1))
                saved2 = json.loads(ops_file.read_text(encoding="utf-8"))
                http_urls = [c.get("url") for c in saved2["checks"] if c.get("type") == "http"]
                self.assertEqual(http_urls, [])
                self.assertTrue(any(c.get("type") == "disk" for c in saved2["checks"]))

    def test_apply_jobs_creates_mine_group_and_names(self):
        with tempfile.TemporaryDirectory() as td:
            meta_file = Path(td) / "schedule-meta.json"
            with mock.patch.object(schedule_meta, "config_path", return_value=meta_file):
                n = discover._apply_jobs([
                    {"label": "com.example.sync", "name": "每日数据同步"},
                ])
                self.assertEqual(n, 1)
                saved = json.loads(meta_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["jobs"]["com.example.sync"]["name"], "每日数据同步")
                self.assertEqual(saved["jobs"]["com.example.sync"]["module"], "mine.jobs")
                self.assertTrue(any(p["key"] == "mine" for p in saved["projects"]))

    def test_export_profile_never_contains_secrets(self):
        prof = discover.export_profile()
        self.assertEqual(prof["schema"], discover.PROFILE_SCHEMA)
        self.assertIs(prof["secrets_included"], False)
        sanitized = {k: v for k, v in prof.items() if k != "note"}
        blob = json.dumps(sanitized, ensure_ascii=False).lower()
        for forbidden in ("feishu_webhook", "feishu_secret", "api_key", "sk-"):
            self.assertNotIn(forbidden, blob)

    def test_import_profile_rejects_bad_schema(self):
        with self.assertRaises(ValueError):
            discover.import_profile({"schema": "unknown/v99"})

    def test_import_profile_merges_services_and_jobs(self):
        with tempfile.TemporaryDirectory() as td:
            ops_file = Path(td) / "ops.json"
            meta_file = Path(td) / "schedule-meta.json"
            with (
                mock.patch.object(ops_config, "home_path", return_value=ops_file),
                mock.patch.object(schedule_meta, "config_path", return_value=meta_file),
                mock.patch.object(discover, "_apply_products", return_value=2),
            ):
                res = discover.import_profile({
                    "schema": discover.PROFILE_SCHEMA,
                    "products": ["openrouter", "workbuddy"],
                    "services": [{"name": "API 服务", "url": "http://127.0.0.1:9000/"}],
                    "schedule": {
                        "projects": [{"key": "demo", "label": "演示项目", "note": ""}],
                        "modules": [{"key": "demo.etl", "project": "demo", "label": "同步", "note": ""}],
                        "jobs": {"com.demo.etl": {"name": "定时拉取", "module": "demo.etl"}},
                    },
                })
                self.assertTrue(res["ok"])
                self.assertEqual(res["imported"]["products_added"], 2)
                self.assertEqual(res["imported"]["services_added"], 1)
                self.assertEqual(res["imported"]["jobs_added"], 1)
                self.assertTrue(len(res["next_steps"]) >= 1)


if __name__ == "__main__":
    unittest.main()
