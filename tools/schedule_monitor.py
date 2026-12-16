# -*- coding: utf-8 -*-
"""本机定时任务监控：把 launchd / cron 的任务清单和真实执行记录拼成一张表。

三件事分开做，因为它们的可信度完全不同：

1. **清单**来自 launchd 的 plist 与 ``crontab -l``。计划时间以本机时区为准，
   界面再折算一列北京时间——盘上写 01:30，人想的是北京 17:30，只显示一个
   数字就会天天误判「怎么没跑」。
2. **状态**来自 ``launchctl list / print``：pid、runs 计数、last exit code。
   这只说明「最后一次 résultat」和「一共跑过几次」，没有时间轴。
3. **执行史**来自 macOS 统一日志里 launchd 自己打的那行
   ``exited due to exit(0), ran for 297234ms``——时间、退出码、耗时全在。
   它需要 ``log show`` 扫日志（24 小时约 20~30 秒），所以只在后台补一次、
   之后按游标增量拉，绝不放在页面请求路径上。

历史落盘到 ``scratch/schedule/events.jsonl``（scratch 已在 .gitignore 里），
重启后不必重新回溯。拿不到统一日志时（权限、日志被清），状态仍然可用，
只是曲线从监控启动那一刻开始长——界面必须如实说明这一点，不能画假曲线。
"""

from __future__ import annotations

import json
import os
import plistlib
from xml.parsers.expat import ExpatError
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

try:  # 包内导入（server.py 把 tools/ 加进 sys.path）
    import schedule_meta
except ImportError:  # pragma: no cover - 直接跑脚本时的兜底
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import schedule_meta

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / "scratch" / "schedule"
EVENTS_FILE = STATE_DIR / "events.jsonl"
META_FILE = STATE_DIR / "meta.json"

SHANGHAI = ZoneInfo("Asia/Shanghai")
LOG_BIN = "/usr/bin/log"
LAUNCHCTL_BIN = "/bin/launchctl"

# 统一日志里把 24 小时全扫一遍要二三十秒；回溯窗口再大就变成开机卡顿。
BACKFILL_HOURS = 24
# 增量拉取回退 3 分钟：日志写入有延迟，严格按游标会漏掉最后几条。
SYNC_OVERLAP_SECONDS = 180
SYNC_EVERY_SECONDS = 90
KEEP_DAYS = 14
MAX_EVENTS = 40000
MAX_LOG_TAIL = 60

SKIP_PREFIXES = ("com.apple.", "application.", "com.openssh.")
# 本工作台自己的任务前缀。这是产品身份，不是谁的私有信息：
# 任何一台跑着这个工作台的机器，采集/服务/驱动的 label 都长这样。
SELF_PREFIX = schedule_meta.SELF_PREFIX
SELF_PREFIXES = schedule_meta.SELF_PREFIXES
PROJECT_PREFIXES = tuple(p.rstrip(".") for p in SELF_PREFIXES)
# 第三方软件那一组的键（与 schedule_meta 内置项目同名）。这一块在页面上是整块收起的，
# 所以它的「已停用」不按个人任务那样藏起来，否则脚注里的数量和点开后看到的不一致。
VENDOR_PROJECT = "vendor"

# 元数据（项目名、任务名、仓库位置）全在 ~/.config/tokenbook/schedule-meta.json。
# 仓库里只有「本工作台自己」和「第三方软件」两组内置兜底，别人的产品名一个字不留。
_meta_lock = threading.Lock()
_meta_cache = {"meta": None, "stamp": None}


def _meta_stamp(path):
    """mtime + size 当指纹：改了配置文件不用重启服务，下一页就换。"""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def meta(reload: bool = False):
    """当前生效的元数据。文件被删/写坏时退回内置兜底，不让整页挂掉。"""
    path = schedule_meta.config_path()
    stamp = _meta_stamp(path)
    with _meta_lock:
        cached = _meta_cache["meta"]
        if cached is not None and not reload and _meta_cache["stamp"] == stamp:
            return cached
        loaded = schedule_meta.load(path)
        _meta_cache["meta"] = loaded
        _meta_cache["stamp"] = stamp
        return loaded


def reload_meta():
    """配置写完立刻生效。正常路径由 mtime 自动发现，这个给显式刷新用。"""
    return meta(reload=True)


# 这一页自己跑在哪个端口：server.py 启动时告诉它，页面就能在
# 「工作台服务（当前页面）」那一行写出 127.0.0.1:8770，
# 不用人去终端里翻日志。独立跑（测试、命令行）时为空，前端退回 location.port。
_serve_endpoint = None


def set_serve_endpoint(host: str, port: int) -> None:
    global _serve_endpoint
    _serve_endpoint = {"host": host, "port": int(port), "url": f"http://{host}:{port}/"}


def serve_endpoint():
    return dict(_serve_endpoint) if _serve_endpoint else None


def _stamp_serve(jobs):
    """把「这一页自己监听在哪」写到工作台服务那一行。

    只有它是「端口就是身份」的服务；给别的任务也印一行地址是噪音。
    """
    serve = serve_endpoint()
    if not serve:
        return None
    label = meta().serve_label
    for job in jobs:
        if job.get("label") == label:
            job["listen"] = f"{serve['host']}:{serve['port']}"
            job["url"] = serve["url"]
    return serve


# launchd 的 StartCalendarInterval 用 Weekday 0/7 表示周日；Python 是 0=周一。
WEEKDAY_NAMES = ("每周一", "每周二", "每周三", "每周四", "每周五", "每周六", "每周日")


# --------------------------------------------------------------------- 基础

def _system_tz():
    """本机时区的 IANA 名。读 /etc/localtime 软链比 tzinfo 的缩写可靠。"""
    try:
        link = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in link:
            return ZoneInfo(link.split("zoneinfo/", 1)[1])
    except (OSError, ValueError):
        pass
    return None


SYSTEM_TZ = _system_tz()


def _iso(dt: datetime) -> str:
    return dt.astimezone(SHANGHAI).isoformat(timespec="seconds")


def _parse_iso(text):
    try:
        return datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None


# 「这一轮主动让路」的两种写法，都在任务自己的 stdout 里：
#   [skip] 2026-12-11 09:14:50 小时档上一轮 … → 本次不重复采集   （窗口内已跑过）
#   [skip] 已有采集在跑（pid=33234 …），本次退出，不动账本        （撞锁让路）
# 第二种没有时刻，它上面最近一条 [run] <时刻> 就是这次触发的时刻。
SKIP_STAMP = re.compile(r"^\[skip\] (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\b")
RUN_STAMP = re.compile(r"^\[run\] (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\b")


def _skip_times(out_path, tail_bytes=262144):
    """任务 stdout 里「这一轮主动让路」的时刻（本机时区的 naive 字符串）。

    判「疑似空跑」只看时长，而正常让路恰好就是一百多毫秒的一次成功退出——
    缺了这份证据，每小时一条「只跑了 186ms」，全是假故障。
    只读文件尾巴：日志是 append 的，没人清，读全量没意义。
    """
    if not out_path:
        return []
    try:
        with open(out_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - tail_bytes))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    out = []
    last_run = None
    for line in text.splitlines():
        line = line.strip()
        run = RUN_STAMP.match(line)
        if run:
            last_run = run.group(1)
            continue
        if not line.startswith("[skip]"):
            continue
        stamp = SKIP_STAMP.match(line)
        raw = stamp.group(1) if stamp else last_run
        if raw:
            out.append(raw)
    return out


def _relay_reason(out_path, when, tolerance_seconds=180):
    """最近这次退出是不是「主动让路」？是就返回一句人话，不是就 None。"""
    if not out_path or when is None:
        return None
    local = when.astimezone(SYSTEM_TZ).replace(tzinfo=None)
    for raw in reversed(_skip_times(out_path)):
        try:
            mark = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if abs((mark - local).total_seconds()) <= tolerance_seconds:
            return "窗口内已跑过或有别的采集正在跑，这一轮主动让路"
    return None


def _run(cmd, timeout=10):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", str(exc)


_PROHIBITED: dict = {}
_PROHIBITED_AT = [0.0]


def _prohibited(domain: str) -> set:
    """launchd 里被真正禁用的标签集合。

    plist 的 `Disabled` 键和 `launchctl disable` 是两套东西：前者写在文件里，
    后者写进 /var/db/com.apple.xpc.launchd/disabled.<uid>.plist。任务被 disable
    之后 plist 一个字都不变，于是页面继续写「开机 / 登录时启动」——明明重启
    也不会起来。停用任务的人第二天回来看，会以为没停掉。

    整份禁用清单一次读完（不是逐条 launchctl print），60 秒缓存。
    system domain 需要 root，读不到就当没有禁用项。
    """
    now = time.time()
    if domain in _PROHIBITED and now - _PROHIBITED_AT[0] < 60:
        return _PROHIBITED[domain]
    code, out, _ = _run(["launchctl", "print-disabled", domain], timeout=5)
    banned = set()
    if code == 0:
        for line in out.splitlines():
            name, sep, value = line.partition("=>")
            if sep and value.strip() == "disabled":
                banned.add(name.strip().strip('"'))
    _PROHIBITED[domain] = banned
    _PROHIBITED_AT[0] = now
    return banned


_state_lock = threading.RLock()
_sync_lock = threading.Lock()
_sync_state = {"running": False, "error": None, "last_sync_at": None, "events": 0}
_thread_started = False
_status_cache = {"at": 0.0, "data": {}}


def _ensure_dir() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)


# ------------------------------------------------------------------ 任务清单

def _interval_text(seconds: int) -> str:
    if seconds % 3600 == 0:
        hours = seconds // 3600
        return f"每 {hours} 小时"
    if seconds % 60 == 0:
        return f"每 {seconds // 60} 分钟"
    return f"每 {seconds} 秒"


def _calendar_specs(interval):
    if isinstance(interval, dict):
        return [interval]
    if isinstance(interval, list):
        return [x for x in interval if isinstance(x, dict)]
    return []


def _spec_weekday(spec):
    raw = spec.get("Weekday")
    if raw is None:
        return None
    try:
        value = int(raw) % 7
    except (TypeError, ValueError):
        return None
    return 6 if value == 0 else value - 1


def _expand_spec(spec):
    """一条 StartCalendarInterval → (weekday, day, month, hour, minute)；缺省即「每个」。"""
    def num(key, low, high):
        raw = spec.get(key)
        if raw is None:
            return None
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return None
        return value if low <= value <= high else None

    return {
        "weekday": _spec_weekday(spec),
        "day": num("Day", 1, 31),
        "month": num("Month", 1, 12),
        "hour": num("Hour", 0, 23),
        "minute": num("Minute", 0, 59),
        "raw": spec,
    }


def _beijing_clock(day: datetime, hour: int, minute: int, tz) -> str:
    local = datetime.combine(day.date(), datetime.min.time(), tzinfo=tz).replace(hour=hour, minute=minute)
    return local.astimezone(SHANGHAI).strftime("%H:%M")


def _beijing_specs(specs):
    """把「本机钟点的日历」换成等价的「北京钟点日历」。

    只把 03:10 改成 19:10 是不够的：周日 08:10（本机）其实是北京周一 00:10，
    星期也要跟着挪。做法是算出这个 spec 的下一次触发，换算到北京后再读它的
    星期 / 日 / 月；日任务没有星期，只有钟点会变。
    """
    now = datetime.now(timezone.utc)
    out = []
    for spec in specs:
        shifted = dict(spec)
        if spec.get("hour") is not None:
            nxt = _calendar_next([spec], now)
            if nxt:
                beijing = nxt.astimezone(SHANGHAI)
                shifted["hour"] = beijing.hour
                shifted["minute"] = beijing.minute
                if spec.get("weekday") is not None:
                    shifted["weekday"] = beijing.weekday()
                if spec.get("day") is not None:
                    shifted["day"] = beijing.day
                if spec.get("month") is not None:
                    shifted["month"] = beijing.month
        out.append(shifted)
    return out


def _calendar_text(specs, tz):
    """plist 的钟点 → 「每周日 10:30」这种人话，同时给出北京时间。"""
    tz = tz or SYSTEM_TZ
    # 用本机日期换算：以北京日期去套本机钟点，跨过午夜那一天会算错一小时。
    today = datetime.now(tz or SHANGHAI)
    clocks = []
    for spec in specs:
        hour = spec["hour"]
        minute = spec["minute"]
        if hour is None:
            label = f"每小时第 {minute if minute is not None else 0:02d} 分"
            clocks.append({"label": label, "local": None, "beijing": None})
            continue
        local = f"{hour:02d}:{minute if minute is not None else 0:02d}"
        clocks.append({
            "label": local,
            "local": local,
            "beijing": _beijing_clock(today, hour, minute or 0, tz),
        })

    weekdays = {s["weekday"] for s in specs}
    days = {s["day"] for s in specs}
    months = {s["month"] for s in specs}
    prefix = ""
    if len(months) == 1 and None not in months:
        prefix = f"每年 {months.pop()} 月 "
    elif None not in days and len(days) <= 3:
        prefix = "每月 " + "、".join(str(d) for d in sorted(days)) + " 日 "
    elif len(weekdays) == 1 and None not in weekdays:
        prefix = WEEKDAY_NAMES[weekdays.pop()] + " "
    elif None not in weekdays and len(weekdays) <= 3:
        prefix = "、".join(WEEKDAY_NAMES[d] for d in sorted(weekdays)) + " "

    labels = [c["label"] for c in clocks if c["label"]]
    if not labels:
        return {"text": "未识别的日历计划", "clocks": clocks}
    # 没有「每周几 / 每月几号」前缀时，光一个 13:00 看不出是每天跑还是只跑一次。
    # cron 那条分支早就写了「每天 13:00」，这里补齐，两条路径说法一致。
    daily = prefix or "每天 "
    if all(c["local"] is None for c in clocks):
        text = "、".join(labels)
    elif len(labels) == 1:
        text = daily + labels[0]
    elif not prefix:
        # 每天跑、一天有好几个钟点：第一个是正点，后面几个是「机器睡了 / 上一轮失败」
        # 时的补跑槽位（这些脚本自己守「今天做过了就跳」）。全列出来会读成
        # 「一天干四遍活」，所以主行只写第一个，其余数量交给副行交代。
        text = f"每天 {labels[0]}"
    elif len(labels) <= 4:
        text = daily + " / ".join(labels)
    else:
        text = f"{daily}{len(labels)} 个时点（{labels[0]} 起）"
    return {"text": text, "clocks": clocks}


def _calendar_next(specs, now=None):
    """下一次触发（返回带时区 datetime）。最多往后找 9 天。"""
    tz = SYSTEM_TZ
    now_local = (now or datetime.now(timezone.utc)).astimezone(tz)
    best = None
    for offset in range(0, 10):
        day = now_local.date() + timedelta(days=offset)
        for spec in specs:
            if spec["month"] is not None and day.month != spec["month"]:
                continue
            if spec["day"] is not None and day.day != spec["day"]:
                continue
            if spec["weekday"] is not None and day.weekday() != spec["weekday"]:
                continue
            hours = [spec["hour"]] if spec["hour"] is not None else range(24)
            minute = spec["minute"] or 0
            for hour in hours:
                candidate = datetime.combine(day, datetime.min.time(), tzinfo=tz).replace(
                    hour=hour, minute=minute
                )
                if candidate <= now_local:
                    continue
                if best is None or candidate < best:
                    best = candidate
    return best


def _next_label(dt: datetime | None) -> str | None:
    return dt.astimezone(SHANGHAI).strftime("%m-%d %H:%M") if dt else None


def _human_duration(ms):
    if ms is None:
        return None
    try:
        ms = int(ms)
    except (TypeError, ValueError):
        return None
    if ms < 1000:
        return f"{ms}ms"
    seconds = ms / 1000
    if seconds < 60:
        return f"{seconds:.1f}s" if seconds < 10 else f"{round(seconds)}s"
    minutes = seconds / 60
    if minutes < 60:
        return f"{int(minutes)}分{int(seconds % 60):02d}秒"
    return f"{minutes / 60:.1f} 小时"


def _command_text(args):
    if isinstance(args, str):
        args = [args]
    if not isinstance(args, list) or not args:
        return ""
    parts = [str(x) for x in args]
    # /bin/bash /path/run.sh hourly → /path/run.sh hourly，读的人只关心跑的是什么。
    if len(parts) >= 3 and Path(parts[0]).name in ("bash", "sh", "zsh"):
        parts = parts[1:]
    text = " ".join(parts)
    return text if len(text) <= 160 else text[:157] + "…"


def _short_name(label: str) -> str:
    """任务名。配置里写了就用配置的，没写就按 label 自动拆成人能读的样子。

    自动拆出来的名字是「事实的描述」，不是猜的意思：com.acme.backup.daily
    → 「acme · backup · daily」。它不假装知道这个任务在干什么，也不编中文名。
    """
    meta_now = meta()
    custom = meta_now.job(label).get("name")
    if custom:
        return custom
    if label in schedule_meta.BUILTIN_JOB_NAMES:
        return schedule_meta.BUILTIN_JOB_NAMES[label]
    name = label
    for prefix in PROJECT_PREFIXES + meta_now.prefixes:
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    name = name.strip(".")
    # 第三方任务没有中文名，也别硬翻成一句假人话：去掉 com./io. 这种 TLD 前缀，
    # 其余原样保留——工程师一眼能对上 launchctl list 里的那一行。
    for tld in ("com.", "io.", "org.", "net."):
        if name.startswith(tld):
            name = name[len(tld):]
            break
    parts = []
    for part in name.split("."):
        if not part or (parts and parts[-1] == part):
            continue
        parts.append(part)
    return " · ".join(parts) or label


_repo_cache = {}


def _repo_root(path) -> Path | None:
    """从脚本 / 解释器路径往上找 .git，找到就是它所属的仓库。

    不 resolve 软链：.venv/bin/python 是软链，追到真身就跳出仓库了。
    """
    if not path:
        return None
    try:
        p = Path(os.path.abspath(os.path.expanduser(str(path))))
    except (OSError, ValueError):
        return None
    for parent in (p, *list(p.parents)[:6]):
        if (parent / ".git").exists():
            return parent
    return None


def _repo_info(root) -> dict:
    """仓库名 + 远端地址。只在第一次问 git，之后用缓存。"""
    key = str(root)
    if key in _repo_cache:
        return _repo_cache[key]
    url = ""
    code, out, _ = _run(["git", "-C", str(root), "remote", "get-url", "origin"])
    if code == 0:
        url = out.strip().splitlines()[0] if out.strip() else ""
    if url.startswith("git@") and ":" in url:  # git@github.com:owner/repo.git → https
        host, _, rest = url[4:].partition(":")
        url = f"https://{host}/{rest}"
    if url.endswith(".git"):
        url = url[:-4]
    # 仓库名以远端地址为准：本机目录名可能还是改名前的旧名字，
    # 写出来会让人以为是另一个仓库。
    name = url.rstrip("/").rsplit("/", 1)[-1] if url else Path(root).name
    info = {
        "name": name,
        "title": "",
        "path": str(root),
        "url": url or None,
        "local": False,
    }
    _repo_cache[key] = info
    return info


def _local_repo(note: str) -> dict:
    """没进仓库的本机脚本。这里不编 URL，也不冒充任何仓库。"""
    return {
        "name": "本机脚本",
        "title": "未入库",
        "path": None,
        "url": None,
        "local": True,
        "note": note,
    }


def _repo_for(label: str, args) -> dict | None:
    """这条任务的代码属于哪个仓库。

    三步，一步比一步弱：配置里直接指定了路径 → 用配置的；配置标了「本机脚本」
    → 就说是本机脚本，不冒充仓库；都没有 → 拿参数里第一个绝对路径往上找 .git。
    全落空时返回 None，页面不显示仓库，宁缺毋滥。
    """
    meta_now = meta()
    row = meta_now.job(label)
    if row.get("local"):
        return _local_repo(row["local"])
    pinned = meta_now.repo_for(label)
    if pinned and pinned.get("path"):
        root = Path(pinned["path"]).expanduser()
        if (root / ".git").exists():
            info = dict(_repo_info(root))
            if pinned.get("title"):
                info["title"] = pinned["title"]
            return info
    for cand in (args if isinstance(args, list) else [args]):
        # 只看绝对路径，且跳过参数开关。相对路径会被 abspath 拽到「当前工作目录」
        # ——launchd 从仓库目录里起进程时，一个 --with-trades 就能把所有任务
        # 都认成这个仓库的。
        if not isinstance(cand, str) or not cand.startswith(("/", "~")):
            continue
        found = _repo_root(cand)
        if found:
            info = dict(_repo_info(found))
            info["title"] = meta_now.repo_titles.get(info["name"], "")
            return info
    return None


def _port_flag(args) -> int | None:
    """从 ProgramArguments 里读 --port（把端口写在参数里的那种服务）。"""
    if not isinstance(args, list):
        return None
    for i, arg in enumerate(args):
        if arg == "--port" and i + 1 < len(args):
            try:
                return int(args[i + 1])
            except (TypeError, ValueError):
                return None
        if isinstance(arg, str) and arg.startswith("--port="):
            try:
                return int(arg.split("=", 1)[1])
            except ValueError:
                return None
    return None


def _port_env(data) -> int | None:
    """plist 的 EnvironmentVariables.PORT（把端口写成环境变量的那种服务）。"""
    env = data.get("EnvironmentVariables") if isinstance(data, dict) else None
    if not isinstance(env, dict):
        return None
    value = env.get("PORT")
    try:
        port = int(value)
    except (TypeError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def _group_of(label: str, kind: str) -> str:
    """粗分三类：常驻服务 / 你自己的任务 / 第三方软件。

    这一层只用于前端折叠第三方任务，不承担「哪个产品」的语义——那是模块的事。
    """
    if kind == "service":
        return "service"
    if label.startswith(PROJECT_PREFIXES):
        return "project"
    prefixes = meta().prefixes
    if prefixes and label.startswith(prefixes):
        return "mine"
    return "vendor"


# 第三方软件的识别规则：装的什么就长什么样，跟使用者无关，可以写在代码里。
_VENDOR_RULES = (
    ("com.google.", "vendor.update"),
    ("io.github.clash-verge", "vendor.proxy"),
    ("com.sogou.", "vendor.input"),
    ("com.netease.uuremote", "vendor.remote"),
)


def _looks_own(args) -> bool:
    """没配置时唯一的判断依据：它跑的是主目录里的脚本吗。

    App 的辅助进程几乎都在 /Library、/Applications 或 ~/Library（Helper、
    Application Support），而自己写的任务通常在 Documents、~/.config 之类。
    只看主目录下、且不在 ~/Library 里——这一条不足以下结论，但足够把
    「一堆我不认识的任务」先分成「像我的」和「像软件的」两堆，而不是统统
    标成第三方。
    """
    home = Path.home()
    for cand in (args if isinstance(args, list) else [args]):
        if not isinstance(cand, str) or not cand.startswith(("/", "~")):
            continue
        try:
            path = Path(os.path.expanduser(cand))
        except (OSError, ValueError):
            continue
        if home not in path.parents:
            continue
        parts = path.relative_to(home).parts
        if parts and parts[0] == "Library":
            continue
        return True
    return False


def _module_of(label: str, kind: str, args=None) -> str:
    """这条任务落在哪个子模块。四层，越靠前越具体：

    1. 配置里逐条写的 module（最准，能处理「同一个前缀下分属两处」）
    2. 配置里的前缀规则（同一个前缀下十几条任务共用一个模块时，不用抄十几遍）
    3. 本工作台自己的 label：服务归「常驻服务」，按点跑的归「采集」
    4. 第三方软件按 bundle id 认；剩下的全进「未归类」——不猜，也不丢
    """
    explicit = meta().module_key_for(label)
    if explicit:
        return explicit
    if label.startswith(SELF_PREFIXES):
        return "workbench.runtime" if kind == "service" else "workbench.collect"
    if "Updater" in label:
        return "vendor.update"
    for prefix, module in _VENDOR_RULES:
        if label.startswith(prefix):
            return module
    # 剩下的按「是不是你自己的」分两边：你的任务进「未归类」，别人的兜到
    # 「其他后台服务」。把第三方 App 塞进「其他任务」会让人以为是自己装的脚本，
    # 反过来把自己的脚本说成第三方，会让人以为这台机器上多了个不认识的东西。
    prefixes = meta().prefixes
    if (prefixes and label.startswith(prefixes)) or _looks_own(args):
        return "other.custom"
    return "vendor.other"


def _project_of(module: str) -> str:
    """项目由子模块反推：归属只维护在子模块这一处，不会两处打架。"""
    found = meta().module_of(module)
    return found["project"] if found else "other"


def _load_plist_job(path: Path, scope: str):
    try:
        data = plistlib.loads(path.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError, ExpatError):
        return None
    if not isinstance(data, dict):
        return None
    label = data.get("Label")
    if not isinstance(label, str) or not label.strip():
        return None
    if label.startswith(SKIP_PREFIXES):
        return None
    interval = data.get("StartInterval")
    calendar = data.get("StartCalendarInterval")
    try:
        interval = int(interval) if interval is not None else None
    except (TypeError, ValueError):
        interval = None
    specs = [_expand_spec(s) for s in _calendar_specs(calendar)]
    kind = "timer" if (interval or specs) else "service"

    schedule = {
        "type": "calendar" if specs else ("interval" if interval else "run_at_load"),
        "interval_seconds": interval,
        "specs": [s["raw"] for s in specs],
        "text": "开机 / 登录时启动",
        "beijing_text": "",
        "clocks": [],
        "next_at": None,
        "next_label": None,
        "next_estimated": False,
    }
    if specs:
        info = _calendar_text(specs, SYSTEM_TZ)
        schedule["text"] = info["text"]
        schedule["clocks"] = info["clocks"]
        # 页面主行写北京时间（人在这边想的是 19:10，不是盘上的 03:10），
        # 本机时间退到副行。周任务跨过午夜时星期也会跟着挪（周日 08:10 →
        # 周一 00:10），所以不能只把钟点加 16 小时，要用真实换算后的日历再生成一次。
        schedule["beijing_text"] = (
            _calendar_text(_beijing_specs(specs), SHANGHAI)["text"]
            if SYSTEM_TZ != SHANGHAI else info["text"]
        )
        nxt = _calendar_next(specs)
        schedule["next_at"] = _iso(nxt) if nxt else None
        schedule["next_label"] = _next_label(nxt)
        schedule["next_local_label"] = (
            nxt.astimezone(SYSTEM_TZ).strftime("%m-%d %H:%M") if nxt else None
        )
    elif interval:
        schedule["text"] = _interval_text(interval)

    args = data.get("ProgramArguments") or data.get("Program") or ""
    # 代码属于哪个仓库：先看配置里的逐条标注（同一个模块里可能分属两个仓库），
    # 没有标注再退回参数路径推断。
    repo = _repo_for(label, args)
    port = None
    if kind == "service":
        # 端口可能写在参数里（--port 8765），也可能在 plist 的
        # EnvironmentVariables.PORT 里。
        # 只在参数里找，会把「端口写在环境变量里」的服务写成默认端口，
        # 那个地址点开是死的。
        port = _port_flag(args) or _port_env(data)
    module = _module_of(label, kind, args)
    domain = "system" if scope == "daemon" else f"gui/{os.getuid()}"

    return {
        "id": "launchd:" + label,
        "kind": "launchd",
        "job_kind": kind,
        "label": label,
        "name": _short_name(label),
        # 名字之外再说一句「它在做什么」，抽屉里显示，悬停也有。
        "desc": meta().job(label).get("note", ""),
        "scope": scope,
        "group": _group_of(label, kind),
        # 两层归属：项目回答「哪个产品」，子模块回答「产品里的哪一块」。
        # category 留一份子模块键给旧客户端，新代码一律读 module / project。
        "project": _project_of(module),
        "module": module,
        "category": module,
        "domain": domain,
        "plist": str(path),
        "command": _command_text(args),
        "run_at_load": bool(data.get("RunAtLoad")),
        # 每 3 秒一次的守护任务会把整条曲线压成一条平线，聚合图里必须单列。
        "high_freq": bool(interval and interval < 120),
        "keep_alive": bool(data.get("KeepAlive")),
        # plist 里写 Disabled 只是其中一种停法；launchctl disable 不改文件，
        # 但那个才是真正挡住开机自启的东西，两边都得看。
        "disabled": bool(data.get("Disabled")) or label in _prohibited(domain),
        "out_path": data.get("StandardOutPath"),
        "err_path": data.get("StandardErrorPath"),
        "schedule": schedule,
        # 服务监听在哪：--port 写在参数里的直接读出来，
        # 工作台自己那条由 server.py 用真实绑定值覆盖。
        "listen": f"127.0.0.1:{port}" if port else None,
        "url": f"http://127.0.0.1:{port}/" if port else None,
        "repo": repo,
    }


def _cron_jobs():
    code, out, _ = _run(["crontab", "-l"])
    if code != 0 or not out.strip():
        return []
    jobs = []
    for index, line in enumerate(out.splitlines(), 1):
        text = line.strip()
        if not text or text.startswith("#") or "=" in text.split(" ", 1)[0]:
            continue
        parts = text.split(None, 5)
        if len(parts) < 6:
            continue
        minute, hour, dom, month, dow, command = parts
        jobs.append({
            "id": f"cron:{index}",
            "kind": "cron",
            "job_kind": "timer",
            "label": f"cron #{index}",
            "name": command.split()[0].rsplit("/", 1)[-1] or "cron 任务",
            "scope": "user",
            "group": "mine",
            "desc": "",
            # crontab 里的任务没有可靠前缀，统一落在「未归类」，不假装知道用途。
            "project": "other",
            "module": "other.custom",
            "category": "other.custom",
            "domain": "cron",
            "plist": None,
            "command": command,
            "run_at_load": False,
            "keep_alive": False,
            "disabled": False,
            "high_freq": False,
            "out_path": None,
            "err_path": None,
            "schedule": {
                "type": "cron",
                "interval_seconds": None,
                "specs": [],
                "text": _cron_text(minute, hour, dom, month, dow),
                "clocks": [],
                "next_at": None,
                "next_label": None,
                "next_estimated": True,
                "expression": f"{minute} {hour} {dom} {month} {dow}",
            },
        })
    return jobs


def _cron_text(minute, hour, dom, month, dow):
    tz = SYSTEM_TZ or SHANGHAI
    if minute.startswith("*/") and hour == "*" and dom == "*" and month == "*" and dow == "*":
        return f"每 {minute[2:]} 分钟"
    if minute.isdigit() and hour.isdigit() and dom == "*" and month == "*" and dow == "*":
        local = f"{int(hour):02d}:{int(minute):02d}"
        beijing = _beijing_clock(datetime.now(SHANGHAI), int(hour), int(minute), tz)
        return f"每天 {local}" + (f"（北京 {beijing}）" if beijing != local else "")
    if minute.isdigit() and hour == "*":
        return f"每小时第 {int(minute):02d} 分"
    return f"cron {minute} {hour} {dom} {month} {dow}"


def discover_jobs():
    """本机所有非 Apple 的 launchd 任务 + cron 任务。"""
    jobs = []
    seen = set()
    roots = [
        (Path.home() / "Library" / "LaunchAgents", "agent"),
        (Path("/Library/LaunchAgents"), "agent"),
        (Path("/Library/LaunchDaemons"), "daemon"),
    ]
    skipped = 0
    total = 0
    for folder, scope in roots:
        if not folder.is_dir():
            continue
        try:
            entries = sorted(folder.glob("*.plist"))
        except OSError:
            continue
        for path in entries:
            total += 1
            job = _load_plist_job(path, scope)
            if job is None:
                skipped += 1
                continue
            if job["label"] in seen:
                continue
            seen.add(job["label"])
            jobs.append(job)
    for job in _cron_jobs():
        if job["label"] not in seen:
            jobs.append(job)
    return {"jobs": jobs, "scanned": total, "skipped": skipped}


# ------------------------------------------------------------------ launchd 状态

def _launchd_list():
    code, out, _ = _run([LAUNCHCTL_BIN, "list"], timeout=8)
    rows = {}
    if code != 0:
        return rows
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        pid, status, label = parts[0].strip(), parts[1].strip(), parts[2].strip()
        rows[label] = {
            "pid": int(pid) if pid.isdigit() else None,
            "status": status if status != "-" else None,
        }
    return rows


def _launchd_print(job):
    code, out, _ = _run([LAUNCHCTL_BIN, "print", f"{job['domain']}/{job['label']}"], timeout=6)
    if code != 0:
        return None
    info = {"loaded": True, "state": None, "pid": None, "runs": None, "last_exit": None}
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("state = ") and info["state"] is None:
            info["state"] = line.split("=", 1)[1].strip()
        elif line.startswith("pid = ") and info["pid"] is None:
            raw = line.split("=", 1)[1].strip()
            info["pid"] = int(raw) if raw.isdigit() else None
        elif line.startswith("runs = ") and info["runs"] is None:
            raw = line.split("=", 1)[1].strip()
            info["runs"] = int(raw) if raw.isdigit() else None
        elif line.startswith("last exit code = "):
            raw = line.split("=", 1)[1].strip()
            try:
                info["last_exit"] = int(raw)
            except ValueError:
                info["last_exit"] = None
    return info


def attach_status(jobs, ttl=8.0):
    """给每个任务挂上 pid / 运行状态 / runs / 最后退出码。带 8 秒缓存。"""
    now = time.time()
    with _state_lock:
        cached = dict(_status_cache["data"]) if now - _status_cache["at"] < ttl else {}
        listing = _launchd_list()
        for job in jobs:
            if job["kind"] != "launchd":
                job["status"] = {"loaded": None, "state": "unmanaged", "pid": None,
                                 "runs": None, "last_exit": None, "runs_source": "cron"}
                continue
            if job["label"] in cached:
                job["status"] = cached[job["label"]]
                continue
            info = _launchd_print(job)
            listed = listing.get(job["label"]) or {}
            if info is None:
                info = {
                    "loaded": False,
                    "state": "not loaded",
                    "pid": listed.get("pid"),
                    "runs": None,
                    "last_exit": int(listed["status"]) if (listed.get("status") or "").lstrip("-").isdigit() else None,
                }
            else:
                if info["pid"] is None and listed.get("pid"):
                    info["pid"] = listed["pid"]
                if info["last_exit"] is None and listed.get("status"):
                    raw = listed["status"]
                    if raw.lstrip("-").isdigit():
                        info["last_exit"] = int(raw)
            info["runs_source"] = "launchd"
            job["status"] = info
            cached[job["label"]] = info
        if now - _status_cache["at"] >= ttl:
            _status_cache["data"] = cached
            _status_cache["at"] = now
    return jobs


# -------------------------------------------------------------------- 执行史

LOG_LINE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\.(\d{3})\s+\S+\s+launchd\[\d+:\w+\]\s+"
    r"\[(?:[a-z]+/\d+|system)/([^\s\]]+)\s+\[\d+\]:\]\s+(.*)$"
)
EXIT_CODE = re.compile(r"exited due to exit\((\d+)\)")
SIGNAL = re.compile(r"exited due to (SIG[A-Z]+)")
RAN_FOR = re.compile(r"ran for (\d+(?:\.\d+)?)(ms|s|m|h)")


def parse_log_lines(lines, labels=None, tz=None):
    """统一日志 → 执行事件。没有退出码的行一律丢掉，不猜。"""
    tz = tz or SYSTEM_TZ
    events = []
    for line in lines:
        match = LOG_LINE.match(line.rstrip("\n"))
        if not match:
            continue
        label = match.group(3)
        if labels is not None and label not in labels:
            continue
        try:
            naive = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S").replace(
                microsecond=int(match.group(2)) * 1000
            )
            when = naive.replace(tzinfo=tz).astimezone(SHANGHAI)
        except (ValueError, TypeError):
            continue
        rest = match.group(4)
        code_match = EXIT_CODE.search(rest)
        signal_match = SIGNAL.search(rest)
        duration = RAN_FOR.search(rest)
        ms = None
        if duration:
            value = float(duration.group(1))
            unit = duration.group(2)
            ms = int(value if unit == "ms" else value * 1000 if unit == "s" else value * 60000 if unit == "m" else value * 3600000)
        if code_match:
            code = int(code_match.group(1))
            status = "ok" if code == 0 else "fail"
            signal = None
        elif signal_match:
            code = None
            signal = signal_match.group(1)
            # 被 launchd / 用户主动停掉，和「跑崩了」是两件事。对常驻服务尤其如此：
            # 每次改配置重启都会留一条 SIGTERM，全算失败的话失败面板永远清不空。
            status = "aborted" if signal in ("SIGTERM", "SIGKILL", "SIGINT", "SIGHUP") else "fail"
        else:
            continue
        events.append({
            "t": when.isoformat(timespec="seconds"),
            "ms_at": int(when.timestamp() * 1000),
            "label": label,
            "status": status,
            "code": code,
            "signal": signal,
            "dur_ms": ms,
        })
    return events


def _load_events():
    if not EVENTS_FILE.is_file():
        return []
    events = []
    try:
        with EVENTS_FILE.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("label") and row.get("t"):
                    events.append(row)
    except OSError:
        return []
    return events


def _write_events(rows):
    _ensure_dir()
    cutoff_ms = int((datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).timestamp() * 1000)
    rows = [r for r in rows if int(r.get("ms_at") or 0) >= cutoff_ms]
    rows.sort(key=lambda r: int(r.get("ms_at") or 0))
    if len(rows) > MAX_EVENTS:
        rows = rows[-MAX_EVENTS:]
    tmp = EVENTS_FILE.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    os.replace(tmp, EVENTS_FILE)
    return rows


def _append_events(events):
    with _state_lock:
        existing = _load_events()
        seen = {(r.get("label"), r.get("ms_at"), r.get("status")) for r in existing}
        added = 0
        for row in events:
            key = (row.get("label"), row.get("ms_at"), row.get("status"))
            if key in seen:
                continue
            seen.add(key)
            existing.append(row)
            added += 1
        if added:
            _write_events(existing)
        return added


def _read_meta():
    try:
        data = json.loads(META_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_meta(data):
    _ensure_dir()
    tmp = META_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, META_FILE)


def _log_lines(start=None, hours=None):
    cmd = [LOG_BIN, "show", "--style", "compact", "--predicate",
           'process == "launchd" AND eventMessage CONTAINS "exited due"']
    if start is not None:
        cmd += ["--start", start.astimezone(SYSTEM_TZ or SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")]
    else:
        cmd += ["--last", f"{int(hours or BACKFILL_HOURS)}h"]
    code, out, err = _run(cmd, timeout=180)
    if code != 0:
        raise RuntimeError(err.strip() or "log show 执行失败")
    return out.splitlines()


def sync(force_backfill=False):
    """后台同步：先补齐 24 小时，再按游标增量拉。失败只记录，不抛给页面。"""
    if not _sync_lock.acquire(blocking=False):
        return 0
    try:
        meta = _read_meta()
        facts = discover_jobs()
        labels = {j["label"] for j in facts["jobs"] if j["kind"] == "launchd"}
        if not labels:
            _sync_state["error"] = "没有发现 launchd 任务"
            return 0
        added = 0
        need_backfill = force_backfill or not meta.get("backfilled_at") or not _load_events()
        if need_backfill:
            _sync_state["running"] = True
            _sync_state["phase"] = "backfill"
            lines = _log_lines(hours=BACKFILL_HOURS)
            added += _append_events(parse_log_lines(lines, labels))
            meta["backfilled_at"] = _iso(datetime.now(timezone.utc))
            meta["backfill_hours"] = BACKFILL_HOURS
            # 回溯已经覆盖到此刻，游标必须一起前移：否则下面这次增量会
            # 又把同样的 24 小时扫一遍，开机白等第二个三十秒。
            meta["cursor"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            _sync_state["error"] = None
        cursor = _parse_iso(meta.get("cursor"))
        start = (cursor - timedelta(seconds=SYNC_OVERLAP_SECONDS)) if cursor else (
            datetime.now(timezone.utc) - timedelta(hours=BACKFILL_HOURS)
        )
        lines = _log_lines(start=start)
        added += _append_events(parse_log_lines(lines, labels))
        now = datetime.now(timezone.utc)
        meta["cursor"] = now.isoformat(timespec="seconds")
        meta["last_sync_at"] = _iso(now)
        _write_meta(meta)
        _sync_state.update({"last_sync_at": meta["last_sync_at"], "events": added, "error": None})
        return added
    except Exception as exc:  # noqa: BLE001 - 监控层不因为取不到日志就把页面打挂
        _sync_state["error"] = str(exc)
        return 0
    finally:
        _sync_state["running"] = False
        _sync_state.pop("phase", None)
        _sync_lock.release()


def ensure_background(interval=SYNC_EVERY_SECONDS):
    """服务启动时调用一次。首轮在后台跑，不挡首页。"""
    global _thread_started
    with _state_lock:
        if _thread_started:
            return
        _thread_started = True

    def loop():
        while True:
            try:
                sync()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(interval)

    threading.Thread(target=loop, name="schedule-monitor", daemon=True).start()


# --------------------------------------------------------------------- 汇总

def _alert_codes() -> dict:
    """契约里写了 alert_exit_codes 的任务：{label: {退出码}}。读不到配置就当没有。"""
    try:
        import ops_config
        cfg = ops_config.load()
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for label, row in (cfg.get("jobs") or {}).items():
        contract = (row or {}).get("contract") or {}
        codes = (contract.get("success") or {}).get("alert_exit_codes", contract.get("alert_exit_codes"))
        if isinstance(codes, list):
            ok = {c for c in codes if isinstance(c, int) and not isinstance(c, bool) and c != 0}
            if ok:
                out[label] = ok
    return out


def _apply_alert_codes(events):
    """按约定用非 0 退出表示「发出了告警」的任务：那一次不是失败，是告警。

    在事件这一层改，下游（成功率、连续失败、失败面板、曲线、侧栏计数）就全部一致，
    不会出现「状态写告警、失败面板里还挂着一条红的」这种两套口径。
    """
    codes = _alert_codes()
    if not codes:
        return events
    out = []
    for row in events:
        allowed = codes.get(row.get("label"))
        if allowed and row.get("status") == "fail" and row.get("code") in allowed:
            row = {**row, "status": "ok", "alert": True}
        out.append(row)
    return out


def _events_by_label(events):
    grouped = {}
    for row in events:
        grouped.setdefault(row.get("label"), []).append(row)
    for rows in grouped.values():
        rows.sort(key=lambda r: int(r.get("ms_at") or 0))
    return grouped


def _bucket_series(events, labels, range_key, now=None):
    """执行次数曲线：24h 按小时，7d 按 6 小时。只统计定时任务，常驻服务另算。"""
    now = now or datetime.now(timezone.utc)
    if range_key == "7d":
        step = 6 * 3600
        buckets = 28
    else:
        step = 3600
        buckets = 24
    # 结束在当前整点/整格，不含尚未跑完的这一格：否则最后一根总是半截，
    # 看起来像「刚刚掉下去了」，其实只是这一小时还没过完。
    end = int(now.timestamp()) // step * step
    start = end - buckets * step
    series = [{
        "t": datetime.fromtimestamp(start + i * step, SHANGHAI).isoformat(timespec="seconds"),
        "ok": 0, "fail": 0, "aborted": 0,
    } for i in range(buckets)]
    for row in events:
        if row.get("label") not in labels:
            continue
        ts = int(row.get("ms_at") or 0) / 1000
        if ts < start or ts >= end:
            continue
        idx = min(buckets - 1, int((ts - start) // step))
        series[idx][row.get("status") or "ok"] += 1
    for point in series:
        point["total"] = point["ok"] + point["fail"] + point["aborted"]
    # 第一格往往只覆盖了回溯窗口的一半（比如从 01:40 才开始有记录），
    # 留着它会画出一个从 10 爬到 22 的假斜坡——像任务刚恢复，其实是日志只有半格。
    # 丢掉这一格，宁可少画一小时，也不造一个不存在的趋势。
    if events:
        earliest = min(int(r.get("ms_at") or 0) / 1000 for r in events)
        if earliest > start + 300 and series:
            series = series[1:]
    return series


def _hour_spark(rows, now=None, hours=24):
    """24 根柱子，每根带「这一小时失败了几次」。

    只给总数的话，界面只能把整条 sparkline 染红来表示「有过失败」，
    看起来像每一小时都挂了。失败要落在具体那一根上。
    """
    now = now or datetime.now(timezone.utc)
    end = int(now.timestamp()) // 3600 * 3600 + 3600
    start = end - hours * 3600
    spark = [{"n": 0, "fail": 0} for _ in range(hours)]
    for row in rows:
        ts = int(row.get("ms_at") or 0) / 1000
        if start <= ts < end:
            slot = spark[min(hours - 1, int((ts - start) // 3600))]
            slot["n"] += 1
            if row.get("status") == "fail":
                slot["fail"] += 1
    return spark


def _job_stats(label, rows, job, now=None):
    now = now or datetime.now(timezone.utc)
    day_ago = now - timedelta(days=1)
    week_ago = now - timedelta(days=7)
    runs_24h = [r for r in rows if _parse_iso(r.get("t")) and _parse_iso(r["t"]) >= day_ago]
    runs_7d = [r for r in rows if _parse_iso(r.get("t")) and _parse_iso(r["t"]) >= week_ago]
    fails_24h = [r for r in runs_24h if r.get("status") == "fail"]
    fails_7d = [r for r in runs_7d if r.get("status") == "fail"]
    aborts_7d = [r for r in runs_7d if r.get("status") == "aborted"]
    last = rows[-1] if rows else None
    streak = 0
    for row in reversed(rows):
        if row.get("status") == "fail":
            streak += 1
        elif row.get("status") == "ok":
            break
    judged = len(runs_7d) - len(aborts_7d)
    rate = (judged - len(fails_7d)) / judged if judged else None

    # 十分钟内的「短命退出」：没活到两分钟就退出的次数，失败和被 SIGTERM 都算。
    # 这是「现在还在转圈」的唯一可靠证据——常驻服务活得好好的不会 70 秒一换，
    # 而 24 小时的累计次数分不清「昨天崩了一场」和「此刻正在崩」。
    # 窗口只取十分钟：改代码时一天里重启七八次很常见，攒在一个小时里就冤枉了。
    churn_since = now - timedelta(minutes=10)
    churn = [
        r for r in rows
        if (_parse_iso(r.get("t")) or now) >= churn_since
        and r.get("status") in ("fail", "aborted")
        and (r.get("dur_ms") or 0) < CRASHLOOP_STABLE_SECONDS * 1000
    ]

    # launchd 自己的 last exit code 能覆盖「24 小时里没跑过」的任务：周任务、
    # 或者日志被清掉的那些。它没有时间，只有结果——所以单独标 basis，
    # 别让界面把「上次结果」说成「上次运行时间」。
    status = job.get("status") or {}
    last_basis = "log" if last else None
    last_at = last["t"] if last else None
    last_status = last.get("status") if last else None
    last_code = last.get("code") if last else None
    last_signal = last.get("signal") if last else None
    if not last and status.get("last_exit") is not None:
        exit_code = status["last_exit"]
        last_code = exit_code
        last_status = "ok" if exit_code == 0 else ("aborted" if exit_code < 0 else "fail")
        last_basis = "launchd"

    overdue = False
    due_at = None
    schedule = job.get("schedule") or {}
    if job.get("job_kind") == "timer" and last:
        last_dt = _parse_iso(last["t"])
        interval = schedule.get("interval_seconds")
        if interval and last_dt:
            due = last_dt + timedelta(seconds=interval * 1.6 + 600)
            overdue = now > due
        elif schedule.get("type") == "calendar":
            prev = _calendar_prev(schedule.get("specs") or [], now)
            if prev:
                due_at = prev
                # 计划刚改过，prev 就是旧时刻表里的那一格——新计划根本没有这一次。
                # 12-06 12:09 北京时间把三个任务的 plist 从本机 07:10 挪到 15:10
                # （对齐北京 07:10），挪完比「北京 07:10」还晚五个小时，三个任务
                # 当天就被一起标成「逾期没跑」。改计划不是漏跑，给这一格免责。
                rewritten = _plist_rewritten_at(job)
                if not (rewritten and rewritten > prev - timedelta(minutes=6)):
                    if _timer_still_has_time(now, prev, status, schedule.get("specs") or []):
                        overdue = False
                    else:
                        overdue = last_dt < prev - timedelta(minutes=6)

    # 这一轮是「到点了但主动让路」吗？看任务日志里有没有对得上时刻的 [skip]。
    # 只对「跑得很短」的那次去翻日志：真跑了一分钟以上的，不需要这份证据，
    # 也就不必为每个任务读一遍文件。
    relay = None
    if last_at and (last.get("dur_ms") or 0) < 60000:
        relay = _relay_reason(job.get("out_path"), _parse_iso(last_at))

    return {
        "last_at": last_at,
        "last_basis": last_basis,
        "last_status": last_status,
        "last_code": last_code,
        # 「只跑了 186ms」有两种：真空跑，和「主动让路」（窗口内已跑过 / 撞锁）。
        # 后者每小时一次，不区分就会变成每小时一条假故障。
        "last_was_skip": bool(relay),
        "last_skip_reason": relay,
        "last_alert": bool(last and last.get("alert")),
        "alerts_24h": sum(1 for r in runs_24h if r.get("alert")),
        "last_signal": last_signal,
        "runs_total": status.get("runs"),
        "last_duration_ms": last.get("dur_ms") if last else None,
        "last_duration_text": _human_duration(last.get("dur_ms")) if last else None,
        "runs_24h": len(runs_24h),
        "fails_24h": len(fails_24h),
        "runs_7d": len(runs_7d),
        "fails_7d": len(fails_7d),
        "aborts_7d": len(aborts_7d),
        "streak_fail": streak,
        # 十分钟内活不过两分钟就退出的次数（崩溃 + 被反复杀掉都算），见上。
        "churn_10m": len(churn),
        # 最近一次「失败退出」的时刻。崩溃循环和「历史上一段」的唯一区别就是这一格的远近，
        # 所以必须带出来，不能只在界面上说个「24 小时 N 次」。
        "last_fail_at": fails_24h[-1]["t"] if fails_24h else None,
        "success_rate_7d": round(rate, 4) if rate is not None else None,
        "overdue": overdue,
        "due_at": _iso(due_at) if due_at else None,
        "spark": _hour_spark(runs_24h, now),
        # 近 24 小时里最长的一次：判「疑似空跑」要看全天，不能只看最后一次。
        "max_duration_24h": max((r.get("dur_ms") for r in runs_24h if r.get("dur_ms") is not None), default=None),
        "event_count": len(rows),
    }


def _plist_rewritten_at(job):
    """plist 最后一次被改写的时刻（带时区）。

    只用来回答一件事：这个「计划时点」是新计划定下来的，还是改计划之前就过去的？
    后者说明那一格从来没被排进日程，不能算「该跑没跑」。
    """
    path = job.get("plist")
    if not path:
        return None
    try:
        return datetime.fromtimestamp(Path(path).stat().st_mtime, timezone.utc)
    except OSError:
        return None


def _calendar_prev(specs, now=None):
    """比「下一次」更简单：从今天往回找最近一个已经过去的计划时点。"""
    specs = [_expand_spec(s) if isinstance(s, dict) else s for s in specs]
    specs = [s for s in specs if isinstance(s, dict) and s.get("hour") is not None]
    now_local = (now or datetime.now(timezone.utc)).astimezone(SYSTEM_TZ)
    best = None
    for offset in range(0, 4):
        day = now_local.date() - timedelta(days=offset)
        for spec in specs:
            if spec.get("month") is not None and day.month != spec["month"]:
                continue
            if spec.get("day") is not None and day.day != spec["day"]:
                continue
            if spec.get("weekday") is not None and day.weekday() != spec["weekday"]:
                continue
            candidate = datetime.combine(day, datetime.min.time(), tzinfo=SYSTEM_TZ or SHANGHAI).replace(
                hour=spec["hour"], minute=spec.get("minute") or 0
            )
            if candidate <= now_local and (best is None or candidate > best):
                best = candidate
    return best


def _next_run(job, stats):
    """interval 任务的「下次」只能估：launchd 从上一次跑完起算。"""
    schedule = job.get("schedule") or {}
    if schedule.get("type") == "interval" and schedule.get("interval_seconds"):
        last = _parse_iso(stats.get("last_at"))
        if last:
            nxt = last + timedelta(seconds=schedule["interval_seconds"])
            schedule["next_at"] = _iso(nxt)
            schedule["next_label"] = _next_label(nxt)
            schedule["next_local_label"] = nxt.astimezone(SYSTEM_TZ or SHANGHAI).strftime("%m-%d %H:%M")
            schedule["next_estimated"] = True
    return schedule


def _is_hidden(job) -> bool:
    """这条任务要不要从清单里收起来（页面仍会留一行脚注交代数量）。

    只收「人主动停掉、现在也没在跑」的个人任务。两个例外都不是例外，是口径：
    · 还在跑的（state 不是 disabled）不收——停用只是挡住了下次自启，进程还在，
      把它藏起来等于藏住一个正在运行的东西；
    · 第三方软件不收——那一块本来就整块收在脚注后面，里面写着「已停用」
      反而是审计信息（这条更新器是关着的，不是掉线了），不该跟着一起消失。
    """
    return job.get("state") == "disabled" and job.get("project") != VENDOR_PROJECT


# 常驻服务 24 小时里退出这么多次，就不是「偶尔重启」，是起来就死、被 KeepAlive 反复拉。
CRASHLOOP_FAILS_24H = 10


# 「现在还在崩」的证据是「最近还在崩」，不是「24 小时里崩过」。
# 崩溃循环靠 launchd 每 10 秒重拉维持，最后一次失败必然就在眼前；反过来说，
# 最后一次失败是几小时前、进程此刻又在跑，那就是历史，只剩计数没清掉。
# 不留这一条，24 小时内每重启一次服务，页面都要亮两分钟红灯喊「24 小时 2,359 次」。
CRASHLOOP_RECENT_MINUTES = 10


# 十分钟内活不过两分钟的退出次数到这么多次，就不需要再问「24 小时崩了多少」了。
# 门槛放在 5：改代码时连着重启四五次是常事，那不该被说成崩溃循环；真循环几分钟就到。
CRASHLOOP_SHORT_EXITS_10M = 5


# 进程活过这么久，就算稳住了：launchd 节流是 10 秒一拉，崩溃循环里的进程活不过几秒。
CRASHLOOP_STABLE_SECONDS = 120

# 到点之后的宽限期。launchd 触发到「这一次」出现在日志/状态里有一两分钟，
# 这期间 last 还是上一轮的时刻，按「上次运行早于本次计划」判就会报漏跑。
# 2026-12-12 01:30 的 invest-mirror.daily 就是这样：任务 74ms 就跑完了，
# 面板上先挂了一条「计划时点过了没跑」，一分钟后自己消失——这种红点只会
# 训练人怀疑面板。睡眠唤醒后 launchd 补跑的那一次也落在宽限里。
JOB_GRACE = timedelta(minutes=10)


def _timer_still_has_time(now, prev, status, specs=()):
    """到点了，但还没到该说「没跑」的时候。"""
    # 正在跑就不用猜了：pid 在、或者 launchd 说 running。
    if status.get("state") == "running" or status.get("pid"):
        return True
    if (now - prev) < JOB_GRACE:
        return True
    # 今天还有后续槽位：那几个槽位本来就是为了「上一槽没跑成」准备的兜底。
    # A 股日更一天有 4 格（北京 17:30/18:30/19:30/22:30），间隔这么密不是重复，
    # 是冗余。在最后一格到点之前就报漏跑，等于把冗余设计当成故障。
    if specs:
        expanded = [_expand_spec(s) if isinstance(s, dict) else s for s in specs]
        nxt = _calendar_next([s for s in expanded if isinstance(s, dict) and s.get("hour") is not None], now)
        if nxt and nxt.astimezone(SYSTEM_TZ).date() == now.astimezone(SYSTEM_TZ).date():
            return True
    return False


def _proc_uptime(pid):
    """进程已经活了多少秒；查不到返回 None。"""
    if not pid:
        return None
    # macOS 的 ps 没有 etimes，只有 etime：[[dd-]hh:]mm:ss
    code, out, _ = _run(["ps", "-o", "etime=", "-p", str(pid)], timeout=3)
    return _parse_etime(out) if code == 0 else None


def _parse_etime(text):
    raw = str(text or "").strip()
    if not raw:
        return None
    days = 0
    if "-" in raw:
        d, raw = raw.split("-", 1)
        try:
            days = int(d)
        except ValueError:
            return None
    try:
        parts = [int(x) for x in raw.split(":")]
    except ValueError:
        return None
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, sec = parts[-3:]
    return days * 86400 + h * 3600 + m * 60 + sec


def _is_crashloop(job, stats):
    """常驻服务是不是「现在还在转圈」——起来就退出、被反复拉。

    某次本地服务被终端里手动起的一份占了端口，launchd 每 10 秒拉一次、
    每次 exit 1，一夜 2300 多次，任务页只写了个「已停止」，看着跟主动停掉一样。
    这种状态必须单独叫出来、排到最前面。

    判定分两层，缺一层就会误报：

    **先看现在稳住没有。** launchd 节流 10 秒，循环里的进程活不过几秒；一个已经
    活了 2 分钟的进程，不管 24 小时里失败过多少次，都不是循环里的那一个。

    **再看证据有多新。** 24 小时的累计次数分不清「昨天崩了一场」和「此刻正在崩」：
    12-06 那一场 2,359 次，往后 24 小时里每重启一次服务，页面就亮两分钟红灯。
    所以要么半小时内就有 ≥3 次活不过两分钟的退出（被杀也算），要么最后一次失败
    就在十分钟内——只认这两种「刚刚还在转」。
    """
    if job.get("job_kind") != "service":
        return False
    status = job.get("status") or {}
    if status.get("last_exit") == 0 or stats.get("last_status") == "ok":
        return False
    up = status.get("uptime")
    if up is None and status.get("pid"):
        up = _proc_uptime(status["pid"])
        status["uptime"] = up
    if up is not None and up >= CRASHLOOP_STABLE_SECONDS:
        return False
    # ① 半小时内反复起落：现在就在转圈，失败或被 SIGTERM 都算。
    if (stats.get("churn_10m") or 0) >= CRASHLOOP_SHORT_EXITS_10M:
        return True
    # ② 失败次数够多，而且最后一次就发生在刚才。
    if (stats.get("fails_24h") or 0) < CRASHLOOP_FAILS_24H:
        return False
    last_fail = _parse_iso(stats.get("last_fail_at"))
    if last_fail and datetime.now(timezone.utc) - last_fail > timedelta(minutes=CRASHLOOP_RECENT_MINUTES):
        return False
    return True


def _status_word(job, stats):
    status = job.get("status") or {}
    if job.get("kind") == "cron":
        return "unmanaged"
    # 被禁用、且当前没在跑：这不是「未载入」（像是掉线了），是人主动停的。
    # 两者在页面上必须分开，否则停掉的任务永远挂着一个看着像故障的灰字。
    if job.get("disabled") and status.get("loaded") is False:
        return "disabled"
    if status.get("loaded") is False:
        return "unloaded"
    if job.get("job_kind") == "service" and _is_crashloop(job, stats):
        return "crashloop"
    if status.get("state") == "running" or status.get("pid"):
        return "running"
    # 常驻服务没有「逾期」：进程不在就是停了，不该显示成「无记录」。
    if job.get("job_kind") == "service":
        if _is_crashloop(job, stats):
            return "crashloop"
        return "stopped" if status.get("loaded") else "unloaded"
    if stats.get("streak_fail"):
        return "failing"
    if stats.get("overdue"):
        return "overdue"
    if stats.get("last_status") == "fail":
        return "failed"
    if stats.get("last_status") == "aborted":
        return "stopped"
    if stats.get("last_status") == "ok":
        # launchd 只留了退出码、没留下时间（周任务、日志已滚掉）：说「成功」会让人
        # 以为刚跑过。降一级成灰字「上次成功」，时间那一列会写清没有时间。
        return "last_ok" if stats.get("last_basis") == "launchd" else "ok"
    return "idle"


# 日志里「真正的错误」那一行：Python 异常的最后一行、shell 的 error/fatal、
# 带 ✗ / FAIL 的行。Traceback 前面那十几行栈帧没信息量，失败面板只要这一句。
_ERR_LINE = re.compile(
    r"^(?:[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt)\b.*"
    r"|.*\b(?:error|fatal|failed|denied|refused|not found|No such file)\b.*"
    r"|.*(?:✗|FAIL|错误|失败|报错|找不到).*)$",
    re.IGNORECASE,
)

# 服务日志里最常见的一类「错误」其实是客户端先走了：浏览器切页、刷新、关标签，
# socket 已经断了，服务这头写回去就抛 BrokenPipe / ConnectionReset。任务本身没出错，
# 拿它当「失败原因」会把一次正常翻页说成服务崩了。
_CLIENT_NOISE = re.compile(
    r"(?:BrokenPipe|ConnectionReset|ConnectionAborted|\[Errno (?:32|54|104)\]|"
    r"Connection refused.*client)",
    re.IGNORECASE,
)


def _failure_reason(path, max_bytes=16_384):
    """从任务日志尾部挑出最后一条像错误的行，给失败面板当一句话原因。

    只读尾部 16KB：失败原因总在最后；整份读会被 2MB 的循环报错日志拖慢。
    找不到就返回 None——宁可空着让人点「看日志」，也不拿一行无关输出冒充原因。
    """
    if not path:
        return None
    try:
        target = Path(path)
        if not target.is_file():
            return None
        size = target.stat().st_size
        with target.open("rb") as fh:
            fh.seek(max(0, size - max_bytes))
            blob = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    for line in reversed([ln.strip() for ln in blob.splitlines()]):
        # 同步脚本的末行包含“失败 N”，需要继续找本轮的具体错误。
        summary = re.search(r'结束：成功 \d+，提交 \d+，推送 \d+，跳过 \d+，失败 (\d+)$', line)
        if summary:
            if int(summary.group(1)) == 0:
                return None
            continue
        if '变基冲突，已回滚' in line:
            repo = Path(line.rsplit(' ', 1)[-1]).name
            name = repo if re.fullmatch(r'[\w.-]{1,64}', repo) else 'Git 仓库'
            return f'{name} 上次同步发生变基冲突，已回滚。等待下一次执行结果。'
        if not line or line.startswith(("File \"", "^", "~")):
            continue
        if _CLIENT_NOISE.search(line):
            continue
        if _ERR_LINE.match(line):
            return line[:240]
    return None


def _log_tail(path, limit=MAX_LOG_TAIL):
    if not path:
        return None
    target = Path(path)
    try:
        if not target.is_file():
            return {"path": str(target), "exists": False, "lines": []}
        size = target.stat().st_size
        with target.open("rb") as fh:
            fh.seek(max(0, size - 24_576))
            blob = fh.read().decode("utf-8", "replace")
        lines = [ln for ln in blob.splitlines() if ln.strip()]
        return {"path": str(target), "exists": True, "lines": lines[-limit:], "bytes": size}
    except OSError as exc:
        return {"path": str(target), "exists": False, "lines": [], "error": str(exc)}


def _group_summary(members):
    """一组任务的头条数字：几个、几个定时、近 24h 跑了多少。

    只累计定时任务的执行。常驻服务的 runs_24h 是「重启了几次」，和「跑了多少轮」
    不是一回事——混进来会把分组头上的数字撑虚，也对不上只画定时的那条曲线。
    """
    counted = [
        j for j in members
        if j["job_kind"] == "timer" and not j.get("high_freq")
    ]
    return {
        "jobs": len(members),
        "timers": len([j for j in members if j["job_kind"] == "timer"]),
        "services": len([j for j in members if j["job_kind"] == "service"]),
        "runs_24h": sum(j["stats"]["runs_24h"] for j in counted),
        "fails_24h": sum(j["stats"]["fails_24h"] for j in counted),
        "failing": len([
            j for j in members if j["state"] in ("crashloop", "failing", "failed", "overdue")
        ]),
    }


def _repos_of(members):
    """一组任务涉及哪些仓库，按任务数从多到少。

    一个项目可以横跨多个仓库：同一块功能里，有的任务在仓库里，有的只是本机脚本，
    有的来自第三方。页头据此决定挂一个链接还是列几个，并在行内标出「这条代码在哪」。
    """
    repos = []
    seen = {}
    for member in members:
        found = member.get("repo")
        if not found:
            continue
        identity = found.get("url") or found.get("name")
        seen[identity] = seen.get(identity, 0) + 1
        if seen[identity] > 1:
            continue
        repos.append(found)
    # 主要那个仓库排前面：5 条属于同一个仓库、1 条是本机脚本时，先看到那个仓库。
    repos.sort(key=lambda r: -seen.get(r.get("url") or r.get("name"), 0))
    return repos


def payload():
    """页面用的一份完整快照。所有子进程调用都在 8 秒缓存里。"""
    now = datetime.now(timezone.utc)
    facts = discover_jobs()
    jobs = attach_status(facts["jobs"])
    events = _apply_alert_codes(_load_events())
    grouped = _events_by_label(events)
    # 注意别叫 meta：这个名字已经被「任务元数据」占了，同名会遮住模块级函数。
    sync_meta = _read_meta()
    with _state_lock:
        sync_state = dict(_sync_state)
    sync_state["backfilled_at"] = sync_meta.get("backfilled_at")
    sync_state["backfill_hours"] = sync_meta.get("backfill_hours")
    sync_state["cursor"] = sync_meta.get("cursor")

    timer_labels = {
        j["label"] for j in jobs
        if j["job_kind"] == "timer" and j["kind"] == "launchd" and not j.get("high_freq")
    }
    for job in jobs:
        rows = grouped.get(job["label"], [])
        job["stats"] = _job_stats(job["label"], rows, job, now)
        job["schedule"] = _next_run(job, job["stats"])
        job["state"] = _status_word(job, job["stats"])
        job["events_recorded"] = len(rows)
        job["actions"] = job_actions(job)
        # 崩溃循环当场诊断：事故卡要写「端口被谁占着、能不能一键停」。
        # 只对 crashloop 跑 lsof，正常情况下不多花这几十毫秒。
        if job["state"] == "crashloop":
            job["diagnose"] = diagnose(job)
            job["reason"] = _failure_reason(job.get("err_path") or job.get("out_path"))
        # 已停用（plist 写了 Disabled，或 launchctl disable 过）且现在也没在跑，
        # 就是「主动关掉的东西」：不跑、不占资源，也不该占着清单里的位置。
        # 这里只打标记，页面自己决定要不要收起来——后端先删掉的话，
        # 前端没有数据可展开，只能编一行假的脚注。
        job["hidden"] = _is_hidden(job)

    # 运维判定：每个任务挂一个 verdict（要你动手 / 系统在修 / 待确认 / 正常），
    # 名字按运维配置覆盖。判定失败不能拖垮整页——清单照样出来，只是没有分桶。
    try:
        import ops_sentinel
        triage_counts = ops_sentinel.annotate(jobs, _failure_reason)
    except Exception as exc:  # noqa: BLE001
        triage_counts = {"error": f"{type(exc).__name__}: {exc}"[:200]}

    # 这一页本身跑在哪个端口：只有「工作台服务」那一行的身份就是端口号，
    # 别的任务写出来是噪音。没被告知（测试里直接调 payload）就留空。
    serve = _stamp_serve(jobs)

    # 排序按三层：项目 → 子模块 → 任务。前两层就是配置文件里数组的顺序
    # （用户写配置时排的先后），任务层仍然「按点跑的在前、坏的在前、
    # 配置里的 order、最后按名字」。
    profile = meta()
    proj_order = {p["key"]: i for i, p in enumerate(profile.projects)}
    mod_order = {m["key"]: i for i, m in enumerate(profile.modules)}
    jobs.sort(key=lambda j: (
        proj_order.get(j.get("project"), len(proj_order)),
        mod_order.get(j.get("module"), len(mod_order)),
        # 同一块里定时排前面：人先看「按点该跑的东西」，再看「一直挂着的服务」。
        0 if j["job_kind"] == "timer" else 1,
        {"human": 0, "auto": 1, "watch": 2}.get((j.get("verdict") or {}).get("triage"), 3),
        profile.job(j["label"]).get("order", 99),
        j["name"],
    ))

    # 清单只留还在用的任务，统计口径也跟着这份走：一个停掉的任务留在
    # 「在册任务 36」里，那个数字就永远对不上眼睛数到的行数。
    all_jobs = jobs
    jobs = [j for j in all_jobs if not j.get("hidden")]

    # 失败面板按任务合并：同一个服务崩溃循环一夜能刷 2000 条，
    # 逐条列只会让 16 行全是它，其他任务的失败被挤出去看不见。
    # 每个任务一行：最近一次的时间与退出码、24h/7d 次数、日志里那句原因。
    failures = []
    for job in jobs:
        fails = [r for r in grouped.get(job["label"], []) if r.get("status") == "fail"]
        if not fails:
            continue
        last = fails[-1]
        err_path = job.get("err_path") or job.get("out_path")
        failures.append({
            "id": job["id"],
            "name": job["name"],
            "label": job["label"],
            # 失败面板是混排的（哪个项目的都往里塞），不写项目名就得靠猜
            # 「这条任务是谁的、该去哪个仓库看」。
            "project": job.get("project"),
            "module": job.get("module"),
            "at": last["t"],
            "first_at": fails[0]["t"],
            "count": len(fails),
            "fails_24h": job["stats"].get("fails_24h", 0),
            "code": last.get("code"),
            "signal": last.get("signal"),
            "duration_text": _human_duration(last.get("dur_ms")),
            "err_path": err_path,
            "reason": _failure_reason(err_path),
            "state": job.get("state"),
            # 已经恢复的单独标，面板上压暗，不跟正在坏的混在一起。
            # 「恢复」= 现在不在任何坏状态里：之后又成功过、或常驻服务已经稳定跑起来
            # （修复时 kill 掉旧进程会留下 -15，不能拿退出码判）。
            "recovered": job.get("state") not in ("crashloop", "fail", "failed", "failing", "overdue"),
            "verdict": job.get("verdict"),
        })
    # 先按时间倒序，再按层（正在崩 > 正在坏 > 已恢复）稳定排序：同层内仍是新的在前。
    failures.sort(key=lambda f: f["at"], reverse=True)
    failures.sort(key=lambda f: (f["recovered"], f["state"] != "crashloop"))

    timers = [j for j in jobs if j["job_kind"] == "timer"]
    counted = [j for j in timers if not j.get("high_freq")]
    services = [j for j in jobs if j["job_kind"] == "service"]
    runs_24h = sum(j["stats"]["runs_24h"] for j in counted)
    fails_24h = sum(j["stats"]["fails_24h"] for j in counted)
    aborts_24h = sum(
        1 for row in events
        if row.get("status") == "aborted" and row.get("label") in timer_labels
        and (_parse_iso(row.get("t")) or now) >= now - timedelta(days=1)
    )
    summary = {
        "jobs": len(jobs),
        "timers": len(timers),
        "services": len(services),
        "high_freq": len([j for j in timers if j.get("high_freq")]),
        "cron": len([j for j in jobs if j["kind"] == "cron"]),
        "runs_24h": runs_24h,
        "fails_24h": fails_24h,
        "aborts_24h": aborts_24h,
        "failing_jobs": len([j for j in jobs if j["state"] in ("crashloop", "failing", "failed")]),
        "crashloop_jobs": len([j for j in jobs if j["state"] == "crashloop"]),
        "overdue_jobs": len([j for j in jobs if j["state"] == "overdue"]),
        "running_jobs": len([j for j in jobs if j["state"] == "running"]),
        "last_fail_at": failures[0]["at"] if failures else None,
        "events_recorded": len(events),
        "history_since": min((r["t"] for r in events), default=None),
        # 四桶：human 要你动手 / auto 系统在修 / watch 待确认 / ok 正常。
        "triage": triage_counts,
    }

    # 两层的头都要一组同样的数字，抽出来算一次，免得模块头和项目头各写一遍
    # 口径（尤其「只累计定时」那条，写漏一个就虚高）。
    categories = []
    for module in profile.modules:
        members = [j for j in jobs if j.get("module") == module["key"]]
        # 子模块的尺寸按「现在看得见的任务」算，但块的名单要留着有停用任务的那一块：
        # 否则在页面上一展开「已停用」，那些行没有归属，会被塞进「其他任务」。
        # 空块由前端按成员数丢掉，这里多留一份元数据不花什么钱。
        if not members and not any(j.get("module") == module["key"] for j in all_jobs):
            continue
        repos = _repos_of(members)
        categories.append({
            "key": module["key"],
            "project": module["project"],
            "label": module["label"],
            "note": module["note"],
            **_group_summary(members),
            "repos": repos,
            # 只有一个仓库时保持老字段，旧客户端也能直接用。
            "repo": repos[0] if len(repos) == 1 else None,
        })

    # 项目块。项目里再嵌 modules，页面按「项目块 → 子模块 → 任务行」三层画。
    projects = []
    for project in profile.projects:
        pmodules = [m for m in categories if m["project"] == project["key"]]
        if not pmodules:
            continue
        members = [j for j in jobs if j.get("project") == project["key"]]
        # 机器级项目（本机维护）没有「对应仓库」这回事：它的任务都是本机脚本，
        # 谁家的仓库里恰好放着其中一段代码，不代表这一块归那个产品管。
        # 挂一个具体产品的仓库标签在「本机维护」头上，只会让人误解归属。
        machine = bool(project.get("machine"))
        repos = [] if machine else _repos_of(members)
        projects.append({
            "key": project["key"],
            "label": project["label"],
            "note": project["note"],
            **_group_summary(members),
            "modules": pmodules,
            "machine": machine,
            "repos": repos,
            "repo": repos[0] if len(repos) == 1 else None,
        })

    tz = SYSTEM_TZ
    return {
        "ok": True,
        "generated_at": _iso(now),
        # 页面自己的地址。前端用它显示端口，也用它判断「这一页就是从那里开的」。
        "server": serve,
        "tz": {
            "system": getattr(tz, "key", None) or str(tz),
            "beijing": "Asia/Shanghai",
            "differs": bool(tz) and getattr(tz, "key", "") != "Asia/Shanghai",
        },
        "summary": summary,
        # projects 是页面要的两层结构（项目 → 子模块）；categories 是子模块的
        # 平铺视图，抽屉和旧客户端还在用，两边由同一份配置推出来。
        "projects": projects,
        "categories": categories,
        # 元数据体检：配了几项、文件在哪、有没有写坏。页面据此提示「还没配对」。
        "profile": profile.summary(),
        # 全量仍然给出去（带 hidden 标记）：清单里默认不列停用的任务，
        # 但「另有 N 个已停用」那行得能点开，深链接也得还能打开那一行。
        "jobs": all_jobs,
        "series": {
            "24h": _bucket_series(events, timer_labels, "24h", now),
            "7d": _bucket_series(events, timer_labels, "7d", now),
        },
        "failures": failures[:16],
        "sync": sync_state,
        "sources": {
            "scanned": facts["scanned"],
            "skipped": facts["skipped"],
            "launchd": len([j for j in jobs if j["kind"] == "launchd"]),
            "cron": len([j for j in jobs if j["kind"] == "cron"]),
        },
    }


def _contract_log_tail(label):
    try:
        import ops_config
        contract = (ops_config.job_conf(ops_config.load(), label) or {}).get("contract") or {}
    except Exception:  # noqa: BLE001
        return None
    path = contract.get("log")
    return _log_tail(os.path.expanduser(path)) if isinstance(path, str) and path else None


def job_detail(job_id):
    """单个任务的执行时间线与日志尾部。给抽屉用，只读。"""
    if not job_id:
        return None
    facts = discover_jobs()
    jobs = attach_status(facts["jobs"])
    job = next((j for j in jobs if j["id"] == job_id), None)
    if job is None:
        return None
    rows = _events_by_label(_apply_alert_codes(_load_events())).get(job["label"], [])
    now = datetime.now(timezone.utc)
    _stamp_serve([job])  # 抽屉里也要写「监听 127.0.0.1:8770」，跟清单那一行对齐
    job["stats"] = _job_stats(job["label"], rows, job, now)
    job["schedule"] = _next_run(job, job["stats"])
    job["state"] = _status_word(job, job["stats"])
    try:
        import ops_sentinel
        ops_sentinel.annotate([job], _failure_reason)
    except Exception:  # noqa: BLE001
        pass
    recent = list(reversed(rows[-MAX_LOG_TAIL:]))
    durations = [r for r in rows if r.get("dur_ms") is not None][-30:]
    return {
        "ok": True,
        "job": job,
        "events": recent,
        "duration_series": [
            {"t": r["t"], "ms": r["dur_ms"], "status": r.get("status")} for r in durations
        ],
        "log": _log_tail(job.get("err_path") or job.get("out_path")),
        # 契约里写了任务自己的日志（脚本把输出重定向到别处）：抽屉里也给出来。
        "contract_log": _contract_log_tail(job.get("label")),
        "out_log": _log_tail(job.get("out_path")) if job.get("err_path") else None,
    }


# ---------------------------------------------------------------- 行内操作
# 任务页上「立即跑 / 重启 / 停掉占端口的进程」。只读监控变成能动手，边界要先划死：
#   · 只动 launchd 里、属于你自己的任务（第三方软件的后台项不碰）；
#   · 不动工作台自己那条（重启它等于把正在点按钮的页面关掉）；
#   · 停端口占用者只在「占着端口的进程跑的是同一个程序」时允许——
#     例如终端里手动起的同款服务实例。占着端口的是别的程序就只报告，不杀。
ACTIONS = ("run", "restart", "free_port")


def _port_of(job):
    listen = job.get("listen") or ""
    try:
        return int(listen.rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return None


def _port_holder(port):
    """谁在监听这个端口：{pid, command}，没人则 None。只看本机回环 TCP。"""
    if not port:
        return None
    code, out, _ = _run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp"], timeout=5)
    if code != 0:
        return None
    pid = next((int(ln[1:]) for ln in out.splitlines() if ln.startswith("p") and ln[1:].isdigit()), None)
    if not pid:
        return None
    code, cmd, _ = _run(["ps", "-o", "command=", "-p", str(pid)], timeout=5)
    return {"pid": pid, "command": cmd.strip()} if code == 0 else {"pid": pid, "command": ""}


def _same_program(job_command, holder_command):
    """占端口的进程是不是这条任务的另一份：比对「-m 模块」或脚本路径，外加端口参数。

    不能只比 python 解释器——机器上几十个 python 进程都长一个样。
    """
    def key(cmd):
        parts = str(cmd or "").split()
        if "-m" in parts:
            i = parts.index("-m")
            if i + 1 < len(parts):
                return "m:" + parts[i + 1]
        for part in parts[1:]:
            if part.endswith((".py", ".sh", ".js", ".mjs")):
                return "f:" + part.rsplit("/", 1)[-1]
        return None
    a, b = key(job_command), key(holder_command)
    return bool(a and a == b)


def job_actions(job):
    """这条任务在页面上能点哪些按钮。前端照着画，后端执行时再校验一遍。"""
    if job.get("kind") != "launchd" or job.get("project") == VENDOR_PROJECT:
        return []
    if job.get("label") == meta().serve_label or job.get("is_self"):
        return []
    if job.get("disabled") or (job.get("status") or {}).get("loaded") is False:
        return []
    stats = job.get("stats") or {}
    if (stats.get("last_code") == 126
            and re.search(r"/Users/[^/\s]+/(?:Documents|Desktop|Downloads)/", job.get("command") or "")):
        # macOS 拦住了后台读取受保护目录里的脚本：重启或立即跑只会再失败一次。
        return []
    acts = ["restart"] if job.get("job_kind") == "service" else ["run"]
    if job.get("state") == "crashloop" and _port_of(job):
        acts.append("free_port")
    return acts


def diagnose(job):
    """崩溃循环的现场：端口被谁占着、是不是自己人。给事故卡用。"""
    port = _port_of(job)
    holder = _port_holder(port) if port else None
    same = bool(holder and _same_program(job.get("command"), holder.get("command")))
    status = job.get("status") or {}
    if holder and status.get("pid") == holder["pid"]:
        return {"port": port, "holder": holder, "same_program": same, "own": True}
    return {"port": port, "holder": holder, "same_program": same, "own": False}


def run_action(job_id, action):
    """执行一个行内操作。返回 {ok, message, ...}；不合法一律拒绝并说明原因。"""
    if action not in ACTIONS:
        return {"ok": False, "error": "不支持的操作"}
    facts = discover_jobs()
    jobs = attach_status(facts["jobs"])
    job = next((j for j in jobs if j["id"] == job_id), None)
    if job is None:
        return {"ok": False, "error": "找不到这个任务"}
    rows = _events_by_label(_apply_alert_codes(_load_events())).get(job["label"], [])
    _stamp_serve([job])
    job["stats"] = _job_stats(job["label"], rows, job, datetime.now(timezone.utc))
    job["state"] = _status_word(job, job["stats"])
    allowed = job_actions(job)
    if action not in allowed:
        return {"ok": False, "error": "这个任务不允许这个操作（第三方 / 工作台自身 / 已停用的任务不能在这里动）"}
    target = f"{job['domain']}/{job['label']}"

    if action == "free_port":
        diag = diagnose(job)
        holder = diag.get("holder")
        if not holder:
            return {"ok": True, "message": "端口已经空出来了，launchd 下一轮会自己接上", "diagnose": diag}
        if diag["own"]:
            return {"ok": False, "error": "占着端口的就是这个任务自己，不需要停", "diagnose": diag}
        if not diag["same_program"]:
            return {"ok": False, "error": f"端口被别的程序占着（pid {holder['pid']}），不替你杀。命令：{holder['command'][:120]}", "diagnose": diag}
        try:
            os.kill(holder["pid"], 15)
        except ProcessLookupError:
            pass
        except PermissionError:
            return {"ok": False, "error": f"没有权限停掉 pid {holder['pid']}"}
        # 不等 launchd 的 10 秒节流：直接踢一下，让托管的那份立刻接手
        _run(["launchctl", "kickstart", target], timeout=10)
        return {"ok": True, "message": f"已停掉重复的一份（pid {holder['pid']}），launchd 正在接管", "diagnose": diag}

    flags = ["-k"] if action == "restart" else []
    code, _out, err = _run(["launchctl", "kickstart", *flags, target], timeout=15)
    if code != 0:
        return {"ok": False, "error": (err or "launchctl 执行失败").strip()[:200]}
    return {"ok": True, "message": "已重启" if action == "restart" else "已触发，跑完会出现在最近一次里"}


def sync_in_background():
    """页面上的「立即刷新」：只排队，不让人等 20 秒。"""
    def run():
        sync(force_backfill=False)
    threading.Thread(target=run, name="schedule-sync-now", daemon=True).start()
    return {"queued": True, "running": _sync_lock.locked()}


def read_meta():
    return _read_meta()
