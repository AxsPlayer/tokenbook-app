"""并发锁与原子写：两轮重叠时不许静默回滚账本。

为什么值得一测：writeback 是「整份读 → 改 → 整份写」，重叠的两轮里
后写的一方会把先写的一方的更新盖回旧值，as_of 还看着正常，事后查不出来。
所以这里测的是「第二轮根本进不去」，不是「冲突后谁赢」。
"""
import fcntl
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "collector"))

spec = importlib.util.spec_from_file_location("collect_lock", ROOT / "tools/collector" / "collect.py")
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)


class LockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.lockfile = self.tmp / "collector.lock"

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_first_holder_gets_it(self):
        fh = collect.try_lock(self.lockfile)
        self.assertIsNotNone(fh)
        try:
            text = self.lockfile.read_text()
            self.assertTrue(text.startswith(str(os.getpid())))
            self.assertIn("T", text)  # ISO 时间戳
        finally:
            fh.close()

    def test_second_holder_is_refused(self):
        fh = collect.try_lock(self.lockfile)
        self.assertIsNotNone(fh)
        try:
            # 同一个进程再开一次也是另一个 open file description，flock 照样互斥
            self.assertIsNone(collect.try_lock(self.lockfile))
            # 另一个进程同理，且不该覆盖持有者的 pid
            out = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import fcntl,sys;"
                    f"fh=open({str(self.lockfile)!r},'a+');"
                    "\ntry:\n fcntl.flock(fh.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB);print('GOT')\n"
                    "except OSError:\n print('BUSY')",
                ],
                capture_output=True,
                text=True,
            )
            self.assertIn("BUSY", out.stdout)
            self.assertTrue(self.lockfile.read_text().startswith(str(os.getpid())))
        finally:
            fh.close()

    def test_lock_released_after_close(self):
        fh = collect.try_lock(self.lockfile)
        fh.close()
        again = collect.try_lock(self.lockfile)
        self.assertIsNotNone(again)
        again.close()

    def test_holder_line_is_human_readable(self):
        fh = collect.try_lock(self.lockfile)
        try:
            desc = collect.lock_holder(self.lockfile)
            self.assertIn(f"pid={os.getpid()}", desc)
            self.assertIn("始于", desc)
        finally:
            fh.close()

    def test_missing_lockfile_does_not_raise(self):
        self.assertIn("pid=未知", collect.lock_holder(self.tmp / "nope.lock"))

    def test_blocked_run_exits_without_touching_billing(self):
        """真的跑一次 collect.py：锁被占时必须 [skip] 退出，且不生成采集目录。"""
        fh = collect.try_lock(self.lockfile)
        self.assertIsNotNone(fh)
        try:
            env = dict(os.environ)
            env["MODEL_DATA_DIR"] = str(self.tmp)  # 让锁落在临时目录
            (self.tmp / "billing.json").write_text('{"items": []}\n')
            before = (self.tmp / "billing.json").read_text()
            out = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "tools" / "collector" / "collect.py"),
                    "--only",
                    "definitely-not-an-account",
                    "--rules-only",
                ],
                capture_output=True,
                text=True,
                env=env,
                timeout=120,
            )
            self.assertEqual(out.returncode, 0)
            self.assertIn("[skip] 已有采集在跑", out.stdout)
            self.assertEqual(before, (self.tmp / "billing.json").read_text())
        finally:
            fh.close()


class AtomicWriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "billing.json"
        self.path.write_text('{"items": [{"id": "old"}]}\n')

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_replaces_content(self):
        collect.write_json_atomic(self.path, {"items": [{"id": "new"}]})
        self.assertEqual(json.loads(self.path.read_text()), {"items": [{"id": "new"}]})

    def test_leaves_no_tmp_file(self):
        collect.write_json_atomic(self.path, {"items": []})
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["billing.json"])

    def test_readers_never_see_half_file(self):
        """os.replace 是原子的：读者要么拿到旧内容，要么拿到新内容，不会是截断的。"""
        collect.write_json_atomic(self.path, {"items": [{"id": "x", "pad": "y" * 200000}]})
        self.assertEqual(len(json.loads(self.path.read_text())["items"]), 1)


if __name__ == "__main__":
    unittest.main()
