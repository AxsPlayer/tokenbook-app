# -*- coding: utf-8 -*-
"""运维判定的纯规则：一次运行算什么、失败属于哪一类、该谁来处理。

这里不碰 launchctl、不读日志、不发通知——只吃已经拿到手的事实（任务、统计、
契约、日志里那句原因），吐出一个结论。所以能用单元测试把每一条规则钉死。

三个出口，页面和告警都只认它们：

- ``triage``  human（要你动手）/ auto（系统在修）/ watch（待确认，不打扰）/ ok
- ``health``  这次到底算什么：ok / alert / hollow / stale / failing / overdue /
              flapping / offline / unloaded / idle
- ``category`` 失败归因：network / rate_limit / timeout / auth / permission /
              volume / missing_path / port / crash / code / silent / unknown

为什么要「归因」：同样是退出码 1，网络抖一下重试就好，登录过期重试一万次也没用。
不分类就只能二选一——要么什么都重试（把坏掉的脚本跑爆），要么什么都找人（报警疲劳）。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------- 归因

CATEGORIES = {
    "network": ("网络", "网络抖动或代理出口不通", True),
    "rate_limit": ("限流", "对方限流，稍后再试", True),
    "timeout": ("超时", "等太久被掐断", True),
    "auth": ("登录过期", "登录态或密钥失效，要你重新登录", False),
    "permission": ("权限", "文件或系统权限不够", False),
    "privacy": ("缺少文件访问权限",
                "macOS 不允许后台任务读取「文稿」「桌面」或「下载」中的脚本。把运行文件移到 ~/Library/Application Support 等目录后再加载；重启不会解决。",
                False),
    "volume": ("外接盘", "依赖的外接盘没挂上", False),
    "missing_path": ("文件缺失", "脚本或依赖的文件不在了", False),
    "port": ("端口被占", "端口被别的进程占着", False),
    "crash": ("崩溃", "服务起来就退出", False),
    "code": ("代码错误", "脚本本身报错", False),
    "git_conflict": ("Git 冲突", "核对两侧变更并保留本地提交，解决分叉后等待下一轮同步验证。", False),
    "silent": ("未找到错误信息", "检查任务是否把输出写到了独立日志。", False),
    "missed": ("漏跑", "计划时点过了没有运行记录", False),
    "stale": ("产出过期", "跑是跑了，产出没更新", False),
    "hollow": ("疑似空跑", "跑得太快，可能什么都没干", False),
    "skipped": ("主动让路", "窗口内已跑过或有别的采集在跑，跳过是正常的", True),
    "unknown": ("未知", "看不出原因", False),
    "alert": ("告警", "任务按约定发出了告警，不是故障", False),
    "restarted": ("频繁被重启", "被信号终止，不是崩溃", False),
}

# 顺序就是优先级：一段日志里同时出现「timeout」和「Permission denied」，
# 真正的病因是权限——超时只是它的后果。所以硬错误在前，可重试的在后。
_RULES = (
    ("git_conflict", re.compile(r"变基冲突|合并冲突|CONFLICT \(content\)|could not apply [a-f0-9]{7,40}", re.I)),
    # macOS 隐私保护（TCC）：后台进程读文稿、桌面、下载时会被拦下，launchd 记成退出码 126。
    ("privacy", re.compile(r"/Users/[^/\s]+/(?:Documents|Desktop|Downloads)/[^\n]*Operation not permitted"
                           r"|getcwd: cannot access parent directories: Operation not permitted", re.I)),
    ("volume", re.compile(r"/Volumes/[^\s:'\"]+.*(?:No such file|not found|不存在|找不到)|(?:No such file|not found).*?/Volumes/", re.I)),
    ("permission", re.compile(r"Permission denied|PermissionError|Operation not permitted|EACCES|EPERM|权限不足|没有权限", re.I)),
    ("auth", re.compile(r"\b401\b|\b403\b|Unauthori[sz]ed|Forbidden|invalid[_ ]?(?:api[_ ]?)?key|token (?:expired|invalid)|expired token|login required|not logged in|please (?:log ?in|sign in)|未登录|登录(?:失效|过期)|重新登录|鉴权", re.I)),
    ("port", re.compile(r"Address already in use|EADDRINUSE|端口被占", re.I)),
    ("missing_path", re.compile(r"No such file or directory|FileNotFoundError|ModuleNotFoundError|command not found|not found: |找不到文件", re.I)),
    ("rate_limit", re.compile(r"\b429\b|rate[ -]?limit|Too Many Requests|quota exceeded|限流|频率", re.I)),
    ("timeout", re.compile(r"timed? ?out|TimeoutError|ReadTimeout|deadline exceeded|超时", re.I)),
    ("network", re.compile(r"ConnectionError|ConnectionRefused|Connection (?:refused|reset)|Name or service not known|nodename nor servname|Temporary failure in name resolution|getaddrinfo|Network is unreachable|SSLError|ProxyError|ECONNRE|EHOSTUNREACH|无法连接|网络", re.I)),
    ("code", re.compile(r"Traceback|Error\b|Exception\b|SyntaxError|TypeError|KeyError|ValueError|AttributeError|fatal|panic", re.I)),
)


def classify(text: str | None) -> str:
    """一段错误文字属于哪一类。空文字单独算 silent——那本身就是要修的问题。"""
    blob = (text or "").strip()
    if not blob:
        return "silent"
    for key, pattern in _RULES:
        if pattern.search(blob):
            return key
    return "unknown"


def category_info(key: str | None) -> dict:
    label, hint, retry = CATEGORIES.get(key or "unknown", CATEGORIES["unknown"])
    return {"key": key or "unknown", "label": label, "hint": hint, "retryable": retry}


# ---------------------------------------------------------------- 契约

DEFAULT_CONTRACT = {
    "exit_codes": [0],
    "alert_exit_codes": [],
    "min_duration_ms": None,
    "freshness": None,
    "retry": {"max": 2, "only": ["network", "rate_limit", "timeout"]},
    "catch_up": False,
    "escalate_after_minutes": 60,
    "flap": {"max_restarts_24h": 6},
    "health": None,
    "log": None,
}


def merge_contract(raw: dict | None) -> dict:
    """用户写的契约叠在默认值上。写错类型的字段直接忽略，不让整页挂掉。"""
    out = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
           for k, v in DEFAULT_CONTRACT.items()}
    raw = raw if isinstance(raw, dict) else {}
    success = raw.get("success") if isinstance(raw.get("success"), dict) else {}
    src = {**raw, **success}
    for key in ("exit_codes", "alert_exit_codes"):
        val = src.get(key)
        if isinstance(val, list) and all(isinstance(x, int) and not isinstance(x, bool) for x in val):
            out[key] = val
    val = src.get("min_duration_ms")
    if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
        out["min_duration_ms"] = int(val)
    fresh = src.get("freshness")
    if isinstance(fresh, dict) and fresh.get("path"):
        out["freshness"] = {
            "path": str(fresh["path"]),
            "max_age_minutes": int(fresh.get("max_age_minutes") or 1500),
        }
    on_fail = raw.get("on_failure") if isinstance(raw.get("on_failure"), dict) else raw
    retry = on_fail.get("retry")
    if isinstance(retry, dict):
        out["retry"] = {
            "max": int(retry.get("max", out["retry"]["max"]) or 0),
            "only": [str(x) for x in retry.get("only", out["retry"]["only"]) if str(x)],
        }
    elif retry is False:
        out["retry"] = {"max": 0, "only": []}
    if isinstance(on_fail.get("catch_up"), bool):
        out["catch_up"] = on_fail["catch_up"]
    esc = on_fail.get("escalate_after_minutes")
    if isinstance(esc, (int, float)) and not isinstance(esc, bool) and esc >= 0:
        out["escalate_after_minutes"] = int(esc)
    flap = raw.get("flap")
    if isinstance(flap, dict) and isinstance(flap.get("max_restarts_24h"), int):
        out["flap"] = {"max_restarts_24h": flap["max_restarts_24h"]}
    log = raw.get("log")
    if isinstance(log, str) and log.strip():
        out["log"] = log.strip()   # 任务自己的日志（脚本把输出重定向到别处时，原因只在这里）
    health = raw.get("health")
    if isinstance(health, dict) and health.get("url"):
        out["health"] = {
            "url": str(health["url"]),
            "expect": str(health.get("expect") or ""),
            "timeout_ms": int(health.get("timeout_ms") or 3000),
        }
    out["defined"] = bool(raw)
    return out


# ---------------------------------------------------------------- 判定

FAIL_STATES = ("failing", "failed")
HOLLOW_GUESS_MS = 300          # 没写契约时「全天每次都不到 300ms」才算疑似空跑
HOLLOW_GUESS_MIN_RUNS = 4      # 跑得少的任务样本不够，不猜
FLAP_SETTLE_MIN = 60           # 停止被重启这么久之后，「频繁被重启」不再占待确认位


def _parse(iso):
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _minutes_since(iso, now):
    """某件事距今多少分钟。读不出时刻就返回 None——不拿「不知道」当「刚刚」。"""
    dt = _parse(iso)
    if dt is None or now is None:
        return None
    return round((now - dt).total_seconds() / 60, 1)


def _fmt_ago(minutes):
    if minutes is None:
        return ""
    if minutes < 90:
        return f"{int(minutes)} 分钟"
    if minutes < 48 * 60:
        return f"{minutes / 60:.0f} 小时"
    return f"{minutes / 1440:.0f} 天"


_PROTECTED_DIR = re.compile(r"/Users/[^/\s]+/(?:Documents|Desktop|Downloads)/")


def _privacy_blocked(job: dict) -> bool:
    """退出码 126 且脚本在受保护目录：macOS 拦住了读取，不是程序本身崩溃。"""
    stats = job.get("stats") or {}
    return stats.get("last_code") == 126 and bool(_PROTECTED_DIR.search(job.get("command") or ""))


def _verdict(health, triage, category=None, reason=None, since=None, **extra):
    info = category_info(category) if category else None
    out = {
        "health": health,
        "triage": triage,
        "category": info["key"] if info else None,
        "category_label": info["label"] if info else None,
        "hint": extra.pop("hint", None) or (info["hint"] if info else None),
        "reason": reason,
        "since": since,
    }
    out.update(extra)
    return out


def judge(job: dict, contract: dict | None = None, *, reason: str | None = None,
          freshness_age_min: float | None = None, probe: dict | None = None,
          heal: dict | None = None, alert_note: str | None = None,
          now: datetime | None = None) -> dict:
    """一个任务现在该归哪一桶。

    ``probe``  服务的 HTTP 探活结果 {verdict: ok/dead/foreign/waiting, note, ms}
    ``heal``   自愈预算 {used: 近一小时已自动处理次数, limit: 上限, pending: 已排队}
    ``freshness_age_min`` 契约里产出文件的年龄（分钟）；None 表示没配或读不到
    ``alert_note`` 告警类任务最后一条告警说的那句话（由调用方从它自己的日志里摘）
    """
    now = now or datetime.now(timezone.utc)
    c = contract or merge_contract(None)
    stats = job.get("stats") or {}
    state = job.get("state") or "idle"
    kind = job.get("job_kind")
    heal = heal or {}
    budget_left = (heal.get("limit") or 0) - (heal.get("used") or 0)

    if job.get("hidden") or state == "disabled":
        return _verdict("idle", "ok")
    if job.get("project") == "vendor":
        return _verdict("idle", "ok")
    if state == "unmanaged":
        return _verdict("idle", "ok")

    # ---- 常驻服务 -------------------------------------------------------
    if kind == "service":
        if state == "crashloop":
            p0 = probe or {}
            if job.get("is_self") and p0.get("verdict") == "ok":
                # 工作台改自己的代码就会一行行换进程：这是它的自动重载，不是崩溃循环。
                # 只在最近十分钟内真起不来过（比如语法错误）时，才当代码问题喊人。
                fail_age = _minutes_since(stats.get("last_fail_at"), now)
                if fail_age is None or fail_age > 10:
                    return _verdict("flapping", "ok", "restarted",
                                    f"正在改自己的代码，自动重载换了 {stats.get('runs_24h') or 0} 次进程，现在在跑",
                                    hint="自动重载是设计；改坏了起不来（十分钟内启动失败过）才会出现在要你处理")
            if not (stats.get("fails_24h") or 0) and p0.get("verdict") == "ok":
                # 十分钟里换了好几个进程，但一次异常退出都没有、此刻探活正常：是有人在反复重启它
                # （改代码时最常见），不是崩溃循环。
                return _verdict("flapping", "watch", "restarted", "最近十分钟被重启了好几次，没有异常退出，现在探活正常",
                                hint="多半是正在改它的代码；停手后还这样，再查是谁在重启它")
            diag = job.get("diagnose") or {}
            foreign_holder = diag.get("holder") and not diag.get("own")
            cat = "port" if foreign_holder else classify(reason) if reason else "crash"
            if cat in ("silent", "unknown", "crash", "permission") and _privacy_blocked(job):
                cat = "privacy"
            if cat in ("silent", "unknown"):
                cat = "crash"
            return _verdict("flapping", "human", cat, reason, stats.get("last_fail_at"))
        if state == "unloaded":
            check = probe or {}
            if check.get("verdict") == "ok":
                return _verdict("unloaded", "watch", reason="服务可访问，登录项未加载",
                                hint="当前实例可能在退出后停止。需要常驻时请检查登录项。")
            if check.get("verdict") in ("dead", "foreign") and (check.get("streak") or 0) >= 2:
                return _verdict("offline", "human", "port" if check["verdict"] == "foreign" else None,
                                check.get("note") or "连续探活异常，登录项未加载",
                                hint="检查服务进程、端口与登录项状态。")
            required = c.get("defined") or stats.get("runs_24h")
            return _verdict("unloaded", "human" if required else "watch",
                            reason="登录项未加载，尚未确认服务是否在线",
                            hint="如果仍需常驻，请检查系统登录项或添加探活地址。")
        p = probe or {}
        if p.get("verdict") in ("foreign", "waiting", "dead") and (p.get("streak") or 2) < 2 and state != "stopped":
            # 只探到一次异常，多半正好赶上它在重启：下一轮（两分钟后）复核，不先喊人。
            return _verdict("rechecking", "watch", reason=f"刚探到一次异常（{p.get('note') or p.get('verdict')}），下一轮复核")
        if p.get("verdict") == "foreign":
            return _verdict("offline", "human", "port", p.get("note"))
        if p.get("verdict") == "waiting":
            return _verdict("offline", "human", "volume", p.get("note"))
        if state == "stopped" or p.get("verdict") == "dead":
            note = p.get("note") or "进程不在"
            if heal.get("gave_up"):
                return _verdict("offline", "human", "crash", note, hint="守护连拉 3 次都没起来，先看日志")
            return _verdict("offline", "auto", "crash", note, hint="端口守护会在 3 分钟内拉起")
        restarts = stats.get("runs_24h") or 0
        limit = (c.get("flap") or {}).get("max_restarts_24h") or 6
        if restarts > limit and not job.get("is_self"):   # 工作台自己的重启是代码自动重载，不算
            if not (stats.get("fails_24h") or 0):
                # 全是被信号终止（kickstart -k、开发时重启）：不是崩溃，别叫它崩溃。
                quiet = _minutes_since(stats.get("last_at"), now)
                if quiet is not None and quiet >= FLAP_SETTLE_MIN:
                    # 改代码时重启了二十次，人早停手了，条子却还挂着——那是报警疲劳的原料。
                    # 安静够久了就归正常；再被重启（last_at 刷新）会自己回来。
                    return _verdict("flapping", "ok", "restarted",
                                    f"近 24 小时被重启 {restarts} 次，最近一次在 {_fmt_ago(quiet)}前，此后没再动",
                                    hint="已经安静下来，不再算问题；再被重启会重新出现")
                return _verdict("flapping", "watch", "restarted", f"近 24 小时被重启 {restarts} 次，没有一次是崩溃，现在在跑",
                                hint="多半是改代码时在重启它；不在开发它的时候还这样，再查是谁在杀它")
            return _verdict("flapping", "watch", "crash", f"近 24 小时退出 {restarts} 次（{stats.get('fails_24h')} 次异常退出），现在在跑",
                            hint="现在是好的，但反复崩溃说明有隐患，看一眼日志")
        return _verdict("ok", "ok")

    # ---- 定时任务 -------------------------------------------------------
    if state == "unloaded":
        required = c.get("defined") or stats.get("runs_24h") or stats.get("overdue")
        return _verdict("unloaded", "human" if required else "watch", reason="定时任务未加载，无法按计划执行",
                        hint="如需自动运行，请检查系统登录项及后台权限。")

    last_code = stats.get("last_code")
    if last_code is not None and last_code in (c.get("alert_exit_codes") or []):
        # 不是故障，但它发现了点什么：放进「待确认」，在今天页上安静地提一句，不标红。
        n = stats.get("alerts_24h") or 1
        said = (alert_note or "").strip()
        hint = f"近 24 小时告警 {n} 次；" + (f"最近一次说：{said}" if said
                                            else "去它自己的告警渠道看具体是哪一项对不上")
        return _verdict("alert", "watch", "alert", f"上次运行发出了告警（退出码 {last_code}，按约定不算失败）",
                        stats.get("last_at"), hint=hint)

    if state in FAIL_STATES:
        cat = classify(reason)
        since = stats.get("last_fail_at") or stats.get("last_at")
        retry = c.get("retry") or {}
        retryable = cat in (retry.get("only") or []) and (retry.get("max") or 0) > 0
        if retryable and budget_left > 0 and (heal.get("tries") or 0) < retry.get("max", 0):
            return _verdict("failing", "auto", cat, reason, since,
                            hint=f"{category_info(cat)['hint']}；自动重试中（第 {(heal.get('tries') or 0) + 1}/{retry['max']} 次）")
        if cat == "silent":
            code = stats.get('last_code')
            return _verdict("failing", "human", cat, f"上次退出码 {code}" if code is not None else "上次执行失败", since,
                            hint="检查独立日志，或在任务配置的 contract.log 指定日志位置。")
        return _verdict("failing", "human", cat, reason, since)

    if state == "overdue":
        if c.get("catch_up") and budget_left > 0 and not heal.get("tries"):
            return _verdict("overdue", "auto", "missed", "计划时点过了没跑", stats.get("due_at"),
                            hint="补跑一次")
        return _verdict("overdue", "human", "missed", "计划时点过了没跑", stats.get("due_at"),
                        hint="多半是 Mac 在睡眠或外接盘没挂；需要补跑的话在契约里打开 catch_up")

    # ---- 成功了，但真的干活了吗 --------------------------------------------
    fresh = c.get("freshness")
    if fresh and freshness_age_min is not None and freshness_age_min > fresh["max_age_minutes"]:
        hours = freshness_age_min / 60
        return _verdict("stale", "human", "stale",
                        f"产出 {hours:.1f} 小时没更新（上限 {fresh['max_age_minutes'] / 60:.1f} 小时）",
                        hint=f"检查 {fresh['path']}")
    if fresh and freshness_age_min is None:
        return _verdict("stale", "watch", "stale", "契约里的产出文件读不到", hint=f"确认路径 {fresh['path']}")

    dur = stats.get("last_duration_ms")
    min_ms = c.get("min_duration_ms")
    if min_ms and dur is not None and dur < min_ms and stats.get("last_status") == "ok":
        # 「窗口内已跑过 / 撞锁让路」是设计里的主动让路，不是空跑。脚本自己的日志
        # 里有这句 [skip]，没有它才会掉进「只跑了 186ms」——每小时一条假故障。
        if stats.get("last_was_skip"):
            return _verdict("skipped", "ok", "skipped",
                            f"这一轮主动让路（{stats.get('last_skip_reason') or '窗口内已跑过'}），"
                            f"{dur}ms 退出属正常")
        return _verdict("hollow", "watch", "hollow", f"只跑了 {dur}ms，契约要求至少 {min_ms}ms")
    if (not c.get("defined") and not fresh and stats.get("max_duration_24h") is not None
            and stats.get("max_duration_24h") < HOLLOW_GUESS_MS
            and (stats.get("runs_24h") or 0) >= HOLLOW_GUESS_MIN_RUNS):
        return _verdict("hollow", "watch", "hollow",
                        f"近 24 小时 {stats.get('runs_24h')} 次，每次都不到 {HOLLOW_GUESS_MS}ms",
                        hint="如果它本该采集或计算，给它写一条产出新鲜度契约")
    return _verdict("ok", "ok")


TRIAGE_ORDER = {"human": 0, "auto": 1, "watch": 2, "ok": 3}
