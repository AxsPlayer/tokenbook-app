"""把「只能在客户端领」的签到面板推到前台——只推到按钮前面，不代点。

为什么停在最后一步（2026-12-03 实测，WorkBuddy 5.11.3 / cua-driver 0.37.0）：

「成长计划」弹窗一打开，整个 AXWebArea 的可访问元素从 395 条掉到 15 条，
只剩窗口外壳和菜单栏——「领取礼物」那颗按钮在辅助功能树里根本不存在。
拿不到元素就只能按截图坐标点，而坐标点偏一次可能落到旁边的「购买积分」上，
换个分辨率或对方改一次版，也不会报错，只会静静地越点越偏。

所以这里只做「替你走完前面几步，让那颗按钮出现在眼前」，点不点、领没领
仍然由人确认：本模块**不写 claims.json**，一次都不写。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

OPEN_TIMEOUT = 20
STATUS_TIMEOUT = 20
STEPS_TIMEOUT = 90
LAUNCH_WAIT = 8.0


def default_bin(name: str) -> str:
    found = shutil.which(name)
    return found or str(Path.home() / ".local" / "bin" / name)


# 每家的「怎么走到签到面板」不一样，一个 preset 一条路径。
#
# 只按角色/名称定位，不写坐标：名字对不上就老实失败，不要瞎点。
# nth 只在同名元素有多个时用——WorkBuddy 顶部有两个 popupbutton
# （「发现应用」和账号菜单），账号菜单是第二个。
PRESETS: dict[str, dict] = {
    "WorkBuddy": {
        "app": "WorkBuddy",
        "label": "成长计划",
        "steps": [
            {"click": {"role": "popupbutton", "nth": 1}},
            {"click": {"role": "button", "name": "成长计划"}},
        ],
        # 正常窗口里一定读得到的那个元素。签到弹窗一开，整棵树就只剩外壳，
        # 它不是「改版了」，是「有东西挡着」——用这个标签把两种情形分开。
        "marker": "发现应用",
        # 面板开了之后要人自己按的那颗按钮，写进提示里，免得推到前台还找不到
        "then": "点「领取礼物」；今天领过的会显示已领，不必重复点",
    },
}

REASON_TEXT = {
    "no-driver": "本机没装 cua-driver，只能打开 App 自己找",
    "no-daemon": "cua-driver 守护进程没启动：先跑 cua-driver serve",
    "app-not-running": "{app} 没起来（点开了但进程没在跑）",
    "step-failed": "走到第 {step} 步就断了（{target}），界面可能改版了",
    "blocked": "前面已经有个弹窗挡着（多半就是签到面板），先看一眼它是不是",
    "bad-preset": "没有这一家的签到路径",
}


class ClaimDriverError(Exception):
    """带上原因码，前端按码说人话。"""

    def __init__(self, reason: str, **extra):
        super().__init__(reason)
        self.reason = reason
        self.extra = extra


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def driver_state(run=_run) -> dict:
    """驱动装没装、守护进程起没起。两者都没有也不报错，只是这条路走不通。"""
    binary = default_bin("cua-driver")
    if not Path(binary).exists():
        return {"binary": None, "daemon": False}
    try:
        proc = run([binary, "status"], STATUS_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return {"binary": binary, "daemon": False}
    text = f"{proc.stdout}\n{proc.stderr}".lower()
    return {"binary": binary, "daemon": "daemon is running" in text}


def _app_running(binary: str, app: str, run) -> dict | None:
    """返回这个 App 的进程信息；一个都没有就 None。"""
    proc = run([binary, "call", "list_apps"], STATUS_TIMEOUT)
    try:
        apps = json.loads(proc.stdout).get("apps", [])
    except (json.JSONDecodeError, AttributeError, TypeError):
        return None
    for item in apps:
        if item.get("name") == app and item.get("running"):
            return item
    return None


def _window_blocked(binary: str, pid: int, marker: str, run) -> bool:
    """前面是不是已经有弹窗挡着（打开签到面板后整棵树会塌到十几条）。

    只用来解释失败：连着点两次「打开签到」时，第二次找不到账号菜单，
    报「界面改版了」会让人去翻版本号，其实面板早就开着。
    """
    try:
        proc = run([binary, "call", "list_windows", json.dumps({"pid": pid})], STATUS_TIMEOUT)
        windows = [w for w in json.loads(proc.stdout).get("windows", []) if w.get("layer") == 0]
    except (json.JSONDecodeError, AttributeError, TypeError, OSError, subprocess.SubprocessError):
        return False
    if not windows:
        return False
    win = max(windows, key=lambda w: (w.get("bounds") or {}).get("width", 0) * (w.get("bounds") or {}).get("height", 0))
    try:
        args = {"pid": pid, "window_id": win.get("window_id"), "tree_format": "markdown", "max_elements": 200}
        proc = run([binary, "call", "get_window_state", json.dumps(args)], STEPS_TIMEOUT)
        tree = json.loads(proc.stdout).get("tree_markdown") or ""
    except (json.JSONDecodeError, AttributeError, TypeError, OSError, subprocess.SubprocessError):
        return False
    return marker not in tree


def summon(preset_key: str, run=_run) -> dict:
    """打开 App 并走完预设路径，把人送到签到面板前面。

    成功也只代表「走到了那颗按钮前」，不代表领到了——所以返回值里没有
    「已领」这种字段，调用方也无从伪造。
    """
    preset = PRESETS.get(preset_key)
    if not preset:
        raise ClaimDriverError("bad-preset", preset=preset_key)
    app = preset["app"]
    state = driver_state(run)
    if not state["binary"]:
        raise ClaimDriverError("no-driver", app=app)
    if not state["daemon"]:
        raise ClaimDriverError("no-daemon", app=app)
    binary = state["binary"]

    try:
        run(["open", "-a", app], OPEN_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        pass  # 打不开也继续查：App 可能本来就开着，只是没在前台

    deadline = time.time() + LAUNCH_WAIT
    info = _app_running(binary, app, run)
    while info is None and time.time() < deadline:
        time.sleep(0.4)
        info = _app_running(binary, app, run)
    if info is None:
        raise ClaimDriverError("app-not-running", app=app)

    batch = {
        "app": app,
        "delivery_mode": "foreground",
        "foreground_fallback": True,
        "delay_ms": 300,
        "steps": preset["steps"],
    }
    proc = run([binary, "call", "run_steps", json.dumps(batch)], STEPS_TIMEOUT)
    try:
        payload = json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError):
        raise ClaimDriverError("step-failed", step=1, target=(proc.stderr or "")[:160])
    failed = payload.get("failed_step")
    if failed is not None:
        steps = payload.get("steps") or []
        target = ""
        if isinstance(failed, int) and 0 <= failed < len(steps):
            target = str((steps[failed].get("target") or {}).get("element") or "")
        if _window_blocked(binary, info["pid"], preset.get("marker", ""), run):
            raise ClaimDriverError("blocked", app=app)
        raise ClaimDriverError("step-failed", step=(failed if isinstance(failed, int) else 1) + 1,
                               target=target or "界面元素")

    return {
        "ok": True,
        "app": app,
        "panel": preset["label"],
        "steps": len(preset["steps"]),
        "then": preset["then"],
        # 到这一步为止都只证明了「窗口在、菜单点得开」；面板里的按钮不暴露元素，
        # 到底领没领，只有人看一眼才算数。
        "verified": "panel-opened",
    }


def describe_error(exc: ClaimDriverError) -> str:
    template = REASON_TEXT.get(exc.reason, "这一步没走通")
    values = {"app": exc.extra.get("app", "客户端"), "step": exc.extra.get("step", "?"),
              "target": exc.extra.get("target", "未知元素")}
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        return template
