#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""产品页面安装脚本的测试。

装服务这件事本身要跑 launchctl、要动别人的进程，没法在单测里全跑一遍。
能钉住的是三件最容易出错的事：

1. 生成的包装脚本在**带空格和中文的路径**下仍然能用；
2. plist 该有的键一个不少（少了 RunAtLoad 就等于没自启，少了 KeepAlive 就等于是个定时炸弹）；
3. --dry-run 绝不碰进程——预演把人家正在跑的东西杀掉，是最不可原谅的一种 bug。
"""
from __future__ import annotations

import json
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import install_product_services as ips  # noqa: E402


SAMPLE = ips.Product(
    key="demo",
    label="com.example.demo.web",
    name="示例服务",
    port=18780,
    cwd=Path("/Users/YOU/Documents/example/demo"),
    command=("/usr/bin/python3", "server.py"),
    signature=("server.py",),
)


class WrapperTest(unittest.TestCase):
    def test_quotes_paths_with_spaces_and_chinese(self):
        p = ips.Product(
            key="t", label="com.example.t", name="测试", port=9999,
            cwd=Path("/Users/YOU/Documents/example/有 空格"),
            command=("/usr/bin/python3", "server.py"),
            signature=("server.py",),
        )
        text = ips.wrapper_text(p)
        self.assertIn("cd '/Users/YOU/Documents/example/有 空格'", text)
        self.assertIn("exec /usr/bin/python3 server.py", text)

    def test_wrapper_cds_before_exec(self):
        text = ips.wrapper_text(SAMPLE)
        self.assertLess(text.index("cd "), text.index("exec "))


class PlistTest(unittest.TestCase):
    def test_required_keys(self):
        payload = ips.plist_payload(SAMPLE)
        self.assertTrue(payload["RunAtLoad"])
        self.assertTrue(payload["KeepAlive"])
        self.assertEqual(payload["ProgramArguments"][0], "/bin/bash")
        self.assertIn("PATH", payload["EnvironmentVariables"])
        self.assertTrue(payload["ProgramArguments"][1].endswith(".sh"))

    def test_roundtrips_through_plistlib(self):
        payload = ips.plist_payload(SAMPLE)
        back = plistlib.loads(plistlib.dumps(payload))
        self.assertEqual(back["Label"], payload["Label"])


class ConfigLoadTest(unittest.TestCase):
    def test_load_products_from_user_config(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "product-services.json"
            cfg.write_text(json.dumps({
                "products": [{
                    "key": "app",
                    "label": "com.example.app.web",
                    "name": "示例应用",
                    "port": 8080,
                    "cwd": td,
                    "command": ["/usr/bin/python3", "server.py"],
                    "signature": ["server.py"],
                }]
            }), encoding="utf-8")
            got = ips.load_products(cfg)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].key, "app")
        self.assertEqual(got[0].label, "com.example.app.web")
        self.assertEqual(got[0].port, 8080)


class DryRunTest(unittest.TestCase):
    def test_dry_run_never_kills_anything(self):
        with tempfile.TemporaryDirectory() as td:
            p = ips.Product(
                key="demo", label="com.example.demo.web", name="示例", port=18780,
                cwd=Path(td), command=("/usr/bin/python3", "server.py"), signature=("server.py",),
            )
            with mock.patch.object(ips, "port_holder", return_value=(1234, "some command")), \
                 mock.patch.object(ips.os, "kill") as kill, \
                 mock.patch.object(ips, "render", return_value=[]):
                ok, note = ips.install(p, dry=True)
        kill.assert_not_called()
        self.assertTrue(ok)
        self.assertIn("占着", note)

    def test_foreign_holder_blocks_install(self):
        with tempfile.TemporaryDirectory() as td:
            p = ips.Product(
                key="demo", label="com.example.demo.web", name="示例", port=18780,
                cwd=Path(td), command=("/usr/bin/python3", "server.py"), signature=("server.py",),
            )
            with mock.patch.object(ips, "port_holder", return_value=(1234, "nginx")), \
                 mock.patch.object(ips, "_cwd_of", return_value="/opt/homebrew"), \
                 mock.patch.object(ips.os, "kill") as kill:
                ok, note = ips.install(p, dry=False)
        kill.assert_not_called()
        self.assertFalse(ok)
        self.assertIn("被别的程序占着", note)


if __name__ == "__main__":
    unittest.main()
