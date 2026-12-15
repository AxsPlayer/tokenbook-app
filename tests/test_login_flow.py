"""登录交接脚本的契约测试。

不启动浏览器：EgoLite 的页句柄行为在运行时才成立，但那次事故的原因在模板里——
`task.page("p2")` 只引用已存在的页、而且永远返回真值，新空间只有 p1 时后面几张
全是空引用，goto 静默失败，日志却照样写「已打开 8 个」。这里锁住模板必须按
pages/newPage 取页、必须回报实际结果。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "collector"))

import collect  # noqa: E402

TEMPLATE = (ROOT / "tools" / "collector" / "login_flow.mjs").read_text(encoding="utf-8")


class LoginFlowTemplateTest(unittest.TestCase):
    def test_never_indexes_pages_by_assumed_label(self):
        # task.page(`p${i+1}`) 是那次只开一页的直接原因：它不会建页。
        # 注释里提到了这个写法（说明为什么不能这么写），只看代码行。
        code = "\n".join(
            line for line in TEMPLATE.splitlines() if not line.strip().startswith("//")
        )
        self.assertNotIn("task.page(", code)
        self.assertIn("await task.pages()", code)
        self.assertIn("await task.newPage()", code)

    def test_reports_what_actually_opened(self):
        self.assertIn("failed", TEMPLATE)
        self.assertIn("landed", TEMPLATE)
        # 不能拿请求条数冒充结果：输出里的 asked 只是分母，opened 才是真开了的。
        self.assertIn("asked", TEMPLATE)

    def test_url_failure_is_not_swallowed(self):
        # 两次尝试都失败时必须进 failed，而不是只 catch(() => {}) 就算完。
        self.assertIn("failed.push", TEMPLATE)


class CaptureSpaceControlTest(unittest.TestCase):
    """采集空间必须能自己收回控制权。

    登录交接把空间交给用户之后，这个代理的浏览器控制就归用户了，`taskSpace()`
    句柄下所有命令都抛 `Control of this task space is with the user`。以前采集模板
    直接 `taskSpace("model-management 额度采集")` 开跑，于是登录完的下一轮整段退出，
    web 记 0 个账户，账本停在旧值——「登了但没生效」的真相其实是「根本没去读」。
    """

    SCRIPT = (ROOT / "tools" / "collector" / "capture_web.mjs").read_text(encoding="utf-8")

    def test_takes_back_user_owned_space(self):
        code = "\n".join(
            line for line in self.SCRIPT.splitlines() if not line.strip().startswith("//")
        )
        self.assertIn("takeOverTaskSpace", code)
        self.assertIn("agentDelegatedToUser", code)
        # 收回控制这件事必须在建页之前，否则照样在暂停的句柄上抛错。
        self.assertLess(code.index("takeOverTaskSpace"), code.index("task.newPage"))

    def test_still_never_indexes_pages_by_label(self):
        code = "\n".join(
            line for line in self.SCRIPT.splitlines() if not line.strip().startswith("//")
        )
        self.assertNotIn("task.page(", code)


class QuietLoginMarkerTest(unittest.TestCase):
    """--no-login-prompt 只该压弹窗，不该把「这几个要登录」的事实一起吞掉。"""

    def test_quiet_run_still_writes_marker(self):
        import tempfile
        logins = [({"id": "workbuddy", "name": "WorkBuddy", "url": "https://example.com/a"}, "https://example.com/a")]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            collect.request_login(logins, out, quiet=True)
            self.assertEqual(
                json.loads((out / "login-required.json").read_text(encoding="utf-8")),
                ["workbuddy"],
            )


class EgoWebFailureTest(unittest.TestCase):
    def test_failed_ego_round_leaves_evidence(self):
        import tempfile

        class Fake:
            returncode = 1
            stdout = ""
            stderr = "Error: task.listTabs: Control of this task space is with the user"

        original = collect.run
        collect.run = lambda *a, **k: Fake()
        try:
            with tempfile.TemporaryDirectory() as td:
                out = Path(td)
                got = collect._capture_web_ego(
                    [{"id": "workbuddy", "url": "https://example.com"}], out, False
                )
                self.assertEqual(got, [], "失败了就不能凭空造出 manifest")
                self.assertIn(
                    "Control of this task space",
                    (out / "_web-error.txt").read_text(encoding="utf-8"),
                )
        finally:
            collect.run = original


class LastJsonTest(unittest.TestCase):
    def test_picks_result_out_of_noisy_stdout(self):
        out = 'ego: starting\n{"opened": [], "failed": []}\n{"taskSpaceId": 7, "asked": 8, "opened": ["a", "b"], "failed": []}\n'
        got = collect._last_json(out)
        self.assertEqual(got.get("opened"), ["a", "b"])
        self.assertEqual(got.get("taskSpaceId"), 7)

    def test_no_result_is_empty_dict_not_guess(self):
        self.assertEqual(collect._last_json("nothing here\n"), {})
        self.assertEqual(collect._last_json(""), {})


if __name__ == "__main__":
    unittest.main()
