# -*- coding: utf-8 -*-
"""运维哨兵：判定 → 归因 → 自愈 → 升级，外加心跳与每日摘要。

跑在工作台服务的后台线程里，两分钟一轮：

1. **探活**：常驻服务逐个打 HTTP（端口守护的清单 + 契约里写了 health 的）。
2. **判定**：给每个任务一个 verdict（见 ops_rules.judge），归进四个桶。
3. **自愈**：只做两件事——网络/限流/超时类失败按退避重试；契约里打开 catch_up 的
   漏跑任务补跑一次。每个任务每小时最多 N 次（默认 3），超了就停手交给人。
   常驻服务的拉起归端口守护（service_guard），这里只把它的动作读进时间线，
   不重复拉——两个人同时拉同一个服务，只会互相踩。
4. **升级**：「要你动手」的事持续超过 escalate_after_minutes 才推飞书；同一件事只推
   一次，恢复时再推一次。安静时段只攒不推（心跳那条线不受影响，它在机器外面）。
5. **心跳**：每 N 分钟向机器外的地址报一次平安。Mac 睡了、断网了、这个服务挂了，
   报平安就停了——外面那一头会在超时后通知你。本机无法报告自己的死亡。
6. **摘要**：每天一次，把自愈成功的、待确认的、即将到期的汇成一条。

每一次自愈与通知都写进 ``scratch/schedule/actions.jsonl``，页面上能翻到。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import ops_checks
import ops_config
import ops_rules

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / "scratch" / "schedule"
ACTIONS_FILE = STATE_DIR / "actions.jsonl"
OPS_STATE_FILE = STATE_DIR / "ops-state.json"
SHANGHAI = ZoneInfo("Asia/Shanghai")

LOOP_SECONDS = 120
ACTIONS_KEEP = 2000
RETRY_BACKOFF_MIN = (1, 5, 15)

_lock = threading.RLock()
_probe_cache: dict = {}            # label -> {verdict, note, ms, checked_at}
_checks_cache: dict = {"at": 0.0, "rows": []}
_snapshot: dict = {"at": 0.0, "data": None}
_spend_source = None
_started = False
_cycle_lock = threading.Lock()


_sources: dict = {}


def set_spend_source(fn):
    global _spend_source
    _spend_source = fn
    _sources["spend"] = fn


def set_source(name, fn):
    """体检要的外部数据：spend（额度序列）、collector（采集状态）。由 server 注入。"""
    _sources[name] = fn


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse(iso):
    return ops_rules._parse(iso)


def _bj(dt):
    return dt.astimezone(SHANGHAI)


# ---------------------------------------------------------------- 持久状态


def _read_state() -> dict:
    try:
        data = json.loads(OPS_STATE_FILE.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = OPS_STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", "utf-8")
        tmp.replace(OPS_STATE_FILE)
    except OSError:
        pass


def record_action(kind: str, label: str, name: str, *, ok: bool, message: str = "", reason: str = "", source: str = "sentinel") -> dict:
    row = {"t": _iso(_now()), "kind": kind, "label": label, "name": name, "ok": bool(ok),
           "message": message[:300], "reason": (reason or "")[:300], "source": source}
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with ACTIONS_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        _trim_actions()
    except OSError:
        pass
    return row


def _trim_actions():
    try:
        if ACTIONS_FILE.stat().st_size < 600_000:
            return
        rows = ACTIONS_FILE.read_text("utf-8").splitlines()[-ACTIONS_KEEP:]
        ACTIONS_FILE.write_text("\n".join(rows) + "\n", "utf-8")
    except OSError:
        pass


def load_actions(limit=400) -> list:
    rows = []
    try:
        lines = ACTIONS_FILE.read_text("utf-8").splitlines()[-limit:]
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("t"):
            rows.append(row)
    return rows


# 端口守护的日志：「2026-12-09 22:20:01 已拉起 示例服务（com.example.web）：…」
_GUARD_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (\S+) (.+?)（([^）]+)）：(.*)$")
_GUARD_KIND = {"已拉起": ("restart", True), "拉起失败": ("restart", False), "停止重试": ("give_up", False),
               "等依赖": ("wait", True)}


def guard_actions(limit=300) -> list:
    """把端口守护写的人话日志读成同一种动作记录。它是本机时间，没有时区，按本机时区解释。"""
    try:
        import service_guard
        path = service_guard.LOG_PATH
        lines = path.read_text("utf-8").splitlines()[-limit:]
    except Exception:  # noqa: BLE001
        return []
    out = []
    local = datetime.now().astimezone().tzinfo
    for line in lines:
        m = _GUARD_LINE.match(line.strip())
        if not m:
            continue
        kind, ok = _GUARD_KIND.get(m.group(2), (None, None))
        if not kind or kind == "wait":
            continue
        t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=local)
        out.append({"t": _iso(t), "kind": kind, "label": m.group(4), "name": m.group(3), "ok": ok,
                    "message": m.group(5)[:300], "reason": "", "source": "guard"})
    return out


# ---------------------------------------------------------------- 探活


def _guard_services():
    try:
        import service_guard
        return {s.label: s for s in service_guard.load_services()}
    except Exception:  # noqa: BLE001
        return {}


def _guard_gave_up(label) -> bool:
    try:
        import service_guard
        state = service_guard.load_state()
        return service_guard.attempts_within(state.get(label, {}), service_guard.RETRY_WINDOW_MIN) >= service_guard.RETRY_LIMIT
    except Exception:  # noqa: BLE001
        return False


def _probe_url(url, expect="", timeout_ms=3000):
    started = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tokenbook-ops"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout_ms / 1000) as resp:
            body = resp.read(4096).decode("utf-8", "replace")
            code = resp.status
    except urllib.error.HTTPError as exc:
        code, body = exc.code, ""
    except Exception as exc:  # noqa: BLE001
        return {"verdict": "dead", "note": f"连不上：{type(exc).__name__}", "ms": int((time.monotonic() - started) * 1000)}
    ms = int((time.monotonic() - started) * 1000)
    if expect and expect not in body:
        return {"verdict": "foreign", "note": f"HTTP {code}，但响应里没有 {expect!r}", "ms": ms, "code": code}
    if code >= 500:
        return {"verdict": "dead", "note": f"HTTP {code}", "ms": ms, "code": code}
    return {"verdict": "ok", "note": f"HTTP {code}", "ms": ms, "code": code}


def probe_services(jobs, cfg) -> dict:
    guard = _guard_services()
    out = {}
    for job in jobs:
        if job.get("job_kind") != "service" or job.get("hidden") or job.get("project") == "vendor":
            continue
        label = job["label"]
        contract = ops_rules.merge_contract((ops_config.job_conf(cfg, label) or {}).get("contract"))
        started = time.monotonic()
        if contract.get("health"):
            h = contract["health"]
            res = _probe_url(h["url"], h.get("expect", ""), h.get("timeout_ms", 3000))
            res["target"] = h["url"]
        elif label in guard:
            import service_guard
            verdict, note = service_guard.probe(guard[label])
            res = {"verdict": verdict, "note": note, "ms": int((time.monotonic() - started) * 1000),
                   "target": f"127.0.0.1:{guard[label].port}{guard[label].path}"}
        else:
            continue
        res["checked_at"] = _iso(_now())
        # 连续几次同一个结论：一次探不通可能是正好赶上重启，连着两次才算数。
        prev = _probe_cache.get(label) or {}
        res["streak"] = (prev.get("streak") or 1) + 1 if prev.get("verdict") == res["verdict"] else 1
        out[label] = res
    with _lock:
        _probe_cache.clear()
        _probe_cache.update(out)
    return out


def probes() -> dict:
    with _lock:
        return dict(_probe_cache)


# ---------------------------------------------------------------- 判定（给 schedule_monitor.payload 用）


def _freshness_age(contract):
    fresh = contract.get("freshness")
    if not fresh:
        return None
    import glob
    raw = os.path.expanduser(fresh["path"])
    files = glob.glob(raw) if any(ch in raw for ch in "*?[") else ([raw] if os.path.exists(raw) else [])
    if not files:
        return None
    newest = max(os.stat(p).st_mtime for p in files)
    return (time.time() - newest) / 60


def _heal_budget(label, since_iso, cfg, actions):
    limit = int((cfg.get("heal") or {}).get("max_per_hour") or 3)
    hour_ago = _now() - timedelta(hours=1)
    mine = [a for a in actions if a.get("label") == label and a.get("source") == "sentinel"
            and a.get("kind") in ("retry", "catch_up")]
    used = sum(1 for a in mine if (_parse(a["t"]) or _now()) >= hour_ago)
    since = _parse(since_iso)
    tries = sum(1 for a in mine if since and (_parse(a["t"]) or _now()) >= since)
    last = max((a["t"] for a in mine), default=None)
    return {"used": used, "limit": limit if (cfg.get("heal") or {}).get("enabled", True) else 0,
            "tries": tries, "last_at": last}


_EXC_LINE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception))(?::.*)?$")


def _exception_line(path, max_bytes=24_576):
    """日志尾部最后一段 Traceback 的那一句异常（NameError: …）。

    脚本自己的日志里，最后一行常是包装脚本写的「FAIL live rc=1」——那只说明失败了，
    真正的原因在它上面那句异常里。只看最后一次运行（最后一个 START 之后）。
    """
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            blob = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    lines = blob.splitlines()
    start = max((i for i, ln in enumerate(lines) if " START " in ln), default=0)
    tail = lines[start:]
    for idx in range(len(tail) - 1, -1, -1):
        text = tail[idx].strip()
        if _EXC_LINE.match(text):
            where = None
            for prev in reversed(tail[:idx]):
                m = _FILE_LINE.search(prev)
                if m:
                    where = f"{os.path.basename(m.group(1))} 第 {m.group(2)} 行"
                    break
            _last_exc_where[path] = where
            return text[:240]
    return None


_FILE_LINE = re.compile(r'File "([^"]+)", line (\d+)')
_last_exc_where: dict = {}

_ALERT_MARK = re.compile(r"🔴|❌|\bCRITICAL\b|\bALERT\b")


def _alert_headline(path, max_bytes=16_384):
    """告警类任务最后一条告警说的是什么。

    退出码 1 那种「按约定是告警」的任务，页面上只说「有告警」，人还得自己去翻
    它自己的日志才能知道是哪一项对不上——而这句话本身就是它写好的。这里把它
    最末尾那条 🔴 连同下面那句细节摘出来，页面直接写「差多少、哪个账户」。
    """
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            blob = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    lines = [ln.rstrip() for ln in blob.splitlines()]
    idx = next((i for i in range(len(lines) - 1, -1, -1) if _ALERT_MARK.search(lines[i])), None)
    if idx is None:
        return None
    head = _ALERT_MARK.sub("", lines[idx]).replace("**", "").strip(" \t：:—-*")
    detail = ""
    for nxt in lines[idx + 1:]:
        text = nxt.strip()
        if not text or set(text) <= {"-", "—", "*", " "}:
            continue
        if text.startswith("---") or _ALERT_MARK.search(text):
            break
        detail = text.replace("`", "").split("。")[0]
        break
    if len(detail) > 140:
        detail = detail[:138] + "…"
    if head and detail:
        return f"{head}｜{detail}"
    return head or detail or None


def _skipped_detached_repos(path):
    """已完成的本轮同步即使返回零，也可能因分离 HEAD 跳过仓库。"""
    try:
        with open(path, 'rb') as stream:
            stream.seek(max(0, stream.seek(0, 2) - 65536))
            lines = stream.read().decode('utf-8', 'replace').strip().splitlines()
    except OSError:
        return 0
    if not lines or not re.search(r'结束：成功 \d+，提交 \d+，推送 \d+，跳过 \d+，失败 0$', lines[-1]):
        return 0
    count = 0
    for line in reversed(lines[:-1]):
        if '结束：成功 ' in line:
            break
        if '跳过（detached HEAD）' in line:
            count += 1
    return count


def annotate(jobs, failure_reason=None):
    """给每个任务挂 verdict；名字按运维配置覆盖。返回四桶计数。"""
    cfg = ops_config.load()
    actions = load_actions()
    probe_map = probes()
    counts = {"human": 0, "auto": 0, "watch": 0, "ok": 0}
    for job in jobs:
        conf = ops_config.job_conf(cfg, job.get("label", ""))
        if conf.get("name"):
            job["name"] = conf["name"]
        if conf.get("module"):
            # 没进 schedule-meta 的任务，在运维配置里也能归到项目下（只认已有的子模块）。
            try:
                import schedule_monitor
                mod = schedule_monitor.meta().module_of(conf["module"])
            except Exception:  # noqa: BLE001
                mod = None
            if mod:
                job["module"] = mod["key"]
                job["category"] = mod["key"]
                job["project"] = mod["project"]
        if conf.get("note"):
            job["note"] = conf["note"]
        contract = ops_rules.merge_contract(conf.get("contract"))
        stats = job.get("stats") or {}
        try:
            import schedule_monitor
            if job.get("label") == schedule_monitor.meta().serve_label:
                job["is_self"] = True
        except Exception:  # noqa: BLE001
            pass
        reason = job.get("reason")
        if reason is None and failure_reason and contract.get("log") and job.get("state") in ("failing", "failed"):
            reason = _exception_line(os.path.expanduser(contract["log"])) or failure_reason(os.path.expanduser(contract["log"]))
            if reason:
                job["reason_from"] = contract["log"]
        if reason is None and failure_reason and job.get("state") in ("failing", "failed", "crashloop"):
            reason = failure_reason(job.get("err_path") or job.get("out_path"))
            if reason is None and job.get("err_path") and job.get("out_path") and job["err_path"] != job["out_path"]:
                reason = failure_reason(job.get("out_path"))
        since = stats.get("last_fail_at") or stats.get("due_at") or stats.get("last_at")
        heal = _heal_budget(job.get("label"), since, cfg, actions)
        if job.get("job_kind") == "service":
            heal["gave_up"] = _guard_gave_up(job.get("label"))
        alert_note = None
        if (contract.get("log") and stats.get("last_code") in (contract.get("alert_exit_codes") or [])):
            alert_note = _alert_headline(os.path.expanduser(contract["log"]))
            if alert_note:
                job["alert_from"] = contract["log"]
        verdict = ops_rules.judge(job, contract, reason=reason, freshness_age_min=_freshness_age(contract),
                                  probe=probe_map.get(job.get("label")), heal=heal, alert_note=alert_note)
        if (verdict['triage'] == 'ok' and job.get('state') == 'last_ok' and contract.get('log')
                and 'git-autosync' in job.get('label', '')):
            skipped = _skipped_detached_repos(os.path.expanduser(contract['log']))
            if skipped:
                verdict.update(health='alert', triage='watch', category_label='同步跳过',
                               reason=f'{skipped} 个仓库处于分离 HEAD 状态，本次未同步。',
                               hint='检查同步日志和本地改动，确认分支后再同步。')
        where = _last_exc_where.get(os.path.expanduser(contract["log"])) if contract.get("log") else None
        if where and verdict.get("category") == "code" and verdict.get("triage") == "human":
            verdict["hint"] = f"改 {where}，改完点「立即跑」验证"
        verdict["contract_defined"] = bool(contract.get("defined"))
        verdict["probe"] = probe_map.get(job.get("label"))
        verdict["heal"] = heal
        job["verdict"] = verdict
        if not job.get("hidden") and job.get("project") != "vendor":
            counts[verdict["triage"]] = counts.get(verdict["triage"], 0) + 1
    return counts


# ---------------------------------------------------------------- 自愈


def _due_for_retry(heal):
    tries = heal.get("tries") or 0
    wait = RETRY_BACKOFF_MIN[min(tries, len(RETRY_BACKOFF_MIN) - 1)]
    last = _parse(heal.get("last_at"))
    return not last or _now() - last >= timedelta(minutes=wait)


def heal(jobs, run_action):
    cfg = ops_config.load()
    if not (cfg.get("heal") or {}).get("enabled", True):
        return []
    done = []
    for job in jobs:
        v = job.get("verdict") or {}
        if v.get("triage") != "auto" or job.get("job_kind") != "timer":
            continue
        if "run" not in (job.get("actions") or []):
            continue
        h = v.get("heal") or {}
        if (h.get("used") or 0) >= (h.get("limit") or 0) or not _due_for_retry(h):
            continue
        kind = "catch_up" if v.get("category") == "missed" else "retry"
        try:
            res = run_action(job["id"], "run")
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        done.append(record_action(kind, job["label"], job.get("name") or job["label"], ok=bool(res.get("ok")),
                                  message=res.get("message") or res.get("error") or "",
                                  reason=f"{v.get('category_label') or ''} · {v.get('reason') or ''}"))
    return done


# ---------------------------------------------------------------- 通知


def _quiet_now(cfg) -> bool:
    quiet = (cfg.get("notify") or {}).get("quiet") or []
    if len(quiet) != 2:
        return False
    now = _bj(_now()).strftime("%H:%M")
    start, end = quiet
    return start <= now < end if start < end else (now >= start or now < end)


def _push_enabled(cfg) -> bool:
    notify = cfg.get("notify") or {}
    return (notify.get("channel") or "page") == "feishu" and bool(notify.get("feishu_webhook"))


def send_feishu(text: str, cfg=None, force=False) -> dict:
    cfg = cfg or ops_config.load()
    notify = cfg.get("notify") or {}
    if not force and not _push_enabled(cfg):
        return {"ok": False, "skipped": True, "error": "告警只在页面提示（notify.channel = page）"}
    url = notify.get("feishu_webhook")
    if not url:
        return {"ok": False, "error": "没有配置飞书 webhook"}
    body = {"msg_type": "text", "content": {"text": text}}
    secret = notify.get("feishu_secret")
    if secret:
        ts = str(int(time.time()))
        sign = base64.b64encode(hmac.new(f"{ts}\n{secret}".encode(), b"", hashlib.sha256).digest()).decode()
        body.update({"timestamp": ts, "sign": sign})
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            reply = json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    code = reply.get("code", reply.get("StatusCode", 0))
    if code not in (0, None):
        return {"ok": False, "error": f"飞书返回 {code}：{reply.get('msg') or reply.get('StatusMessage')}"}
    return {"ok": True}


def _page_url():
    try:
        import schedule_monitor
        ep = schedule_monitor.serve_endpoint()
        return ep["url"] if ep else "http://127.0.0.1:8770/"
    except Exception:  # noqa: BLE001
        return "http://127.0.0.1:8770/"


def _item_line(it):
    parts = [it.get("name") or it.get("id")]
    if it.get("category_label"):
        parts.append(it["category_label"])
    if it.get("reason"):
        parts.append(str(it["reason"])[:120])
    line = " · ".join(parts)
    if it.get("hint"):
        line += f"\n  → {it['hint']}"
    return line


def escalate(items, cfg, state):
    """开事故、到点升级、恢复时收尾。state['incidents'] = {id: {...}}。"""
    incidents = state.setdefault("incidents", {})
    now = _now()
    notify = cfg.get("notify") or {}
    default_after = int(notify.get("escalate_after_minutes") or 60)
    live = {it["id"]: it for it in items if it.get("triage") == "human"}
    sent = []

    for iid, it in live.items():
        inc = incidents.get(iid)
        if not inc:
            inc = incidents[iid] = {"first_seen": _iso(now), "name": it.get("name"), "notified": None}
        inc.update({"last_seen": _iso(now), "category": it.get("category_label"), "reason": it.get("reason")})
        after = it.get("escalate_after_minutes", default_after)
        age = (now - (_parse(inc["first_seen"]) or now)).total_seconds() / 60
        if inc.get("notified") or age < after or not _push_enabled(cfg):
            continue
        if _quiet_now(cfg) and not it.get("critical"):
            continue
        res = send_feishu(f"🔴 需要你处理（已持续 {int(age)} 分钟）\n{_item_line(it)}\n{_page_url()}#/today", cfg)
        inc["notified"] = _iso(now) if res.get("ok") else None
        inc["notify_error"] = None if res.get("ok") else res.get("error")
        if res.get("ok"):
            sent.append(record_action("notify", iid, it.get("name") or iid, ok=True, message="已推送飞书"))

    for iid in [k for k in incidents if k not in live]:
        inc = incidents.pop(iid)
        if inc.get("notified"):
            res = send_feishu(f"✅ 已恢复：{inc.get('name') or iid}（持续 {_span_text(inc)}）", cfg)
            sent.append(record_action("recover", iid, inc.get("name") or iid, ok=bool(res.get("ok")),
                                      message="已推送恢复" if res.get("ok") else res.get("error", "")))
    return sent


def _span_text(inc):
    a, b = _parse(inc.get("first_seen")), _parse(inc.get("last_seen"))
    if not a or not b:
        return "—"
    mins = int((b - a).total_seconds() / 60)
    return f"{mins} 分钟" if mins < 120 else f"{mins / 60:.1f} 小时"


def heartbeat(cfg, state, force=False):
    hb = cfg.get("heartbeat") or {}
    url = hb.get("url")
    info = state.setdefault("heartbeat", {})
    if not url or hb.get("enabled", True) is False:
        return info
    every = max(5, int(hb.get("every_minutes") or 30))
    last = _parse(info.get("last_try"))
    if not force and last and _now() - last < timedelta(minutes=every):
        return info
    info["last_try"] = _iso(_now())
    try:
        opener = urllib.request.build_opener()
        with opener.open(urllib.request.Request(url, headers={"User-Agent": "tokenbook-ops"}), timeout=10) as resp:
            ok = resp.status < 400
    except Exception as exc:  # noqa: BLE001
        ok = False
        info["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    if ok:
        info["last_ok"] = info["last_try"]
        info["error"] = None
    return info


def digest(snapshot, cfg, state, force=False):
    notify = cfg.get("notify") or {}
    at = notify.get("digest_at") or "09:00"
    bj = _bj(_now())
    today = bj.strftime("%Y-%m-%d")
    if not force and (state.get("digest_day") == today or bj.strftime("%H:%M") < at):
        return None
    items = snapshot.get("items") or {}
    actions = [a for a in snapshot.get("actions") or []
               if (_parse(a["t"]) or _now()) >= _now() - timedelta(days=1) and a.get("kind") in ("retry", "catch_up", "restart", "probe")]
    lines = [f"📋 Tokenbook 每日摘要 · {bj.strftime('%m-%d')}"]
    c = snapshot.get("counts") or {}
    lines.append(f"需要你处理 {c.get('human', 0)} · 自动修复中 {c.get('auto', 0)} · 待确认 {c.get('watch', 0)} · 正常 {c.get('ok', 0)}")
    if items.get("human"):
        lines.append("\n【需要你处理】")
        lines += [f"• {_item_line(it)}" for it in items["human"][:8]]
    if actions:
        fixed = [a for a in actions if a.get("ok")]
        lines.append(f"\n【近 24 小时自动处理 {len(actions)} 次，成功 {len(fixed)} 次】")
        lines += [f"• {a['name']} · {dict(retry='重试', catch_up='补跑', restart='拉起').get(a['kind'], a['kind'])}{'' if a['ok'] else '（失败）'}"
                  for a in actions[-6:]]
    if items.get("watch"):
        lines.append("\n【待确认】")
        lines += [f"• {_item_line(it)}" for it in items["watch"][:8]]
    text = "\n".join(lines)
    state["digest_day"] = today
    state["digest_last"] = {"at": _iso(_now()), "text": text}
    if _push_enabled(cfg):
        res = send_feishu(text, cfg)
        state["digest_last"]["sent"] = bool(res.get("ok"))
        state["digest_last"]["error"] = res.get("error")
    return text


# ---------------------------------------------------------------- 汇总


def _job_item(job):
    v = job.get("verdict") or {}
    return {
        "id": f"job:{job['label']}",
        "source": "service" if job.get("job_kind") == "service" else "job",
        "label": job["label"],
        "job_id": job.get("id"),
        "name": job.get("name") or job["label"],
        "project": job.get("project"),
        "triage": v.get("triage"),
        "health": v.get("health"),
        "category": v.get("category"),
        "category_label": v.get("category_label"),
        "reason": v.get("reason"),
        "hint": v.get("hint"),
        "since": v.get("since"),
        "actions": job.get("actions") or [],
        "contract_defined": v.get("contract_defined"),
        "href": f"#/schedule?job={job.get('id')}" if job.get("job_kind") != "service" else f"#/services?job={job.get('id')}",
    }


def _check_item(row):
    return {
        "id": row["id"], "source": "check", "label": row["id"], "name": row["name"], "project": "machine",
        "triage": row["triage"], "health": row["status"], "category": row["type"],
        "category_label": {"disk": "磁盘", "volume": "外接盘", "http": "网络", "file_fresh": "产出", "expires": "到期",
                           "ports": "端口", "sleep": "睡眠", "spend": "消耗",
                           "logins": "登录态", "channels": "登录态"}.get(row["type"], row["type"]),
        "reason": row["summary"], "hint": row.get("detail"), "since": row.get("since") or row.get("checked_at"), "actions": [],
        "href": "#/services?s=machine", "critical": row["type"] in ("volume", "disk"),
        "check_action": row.get("action"), "accounts": row.get("accounts"),
    }


def _version(job):
    """进程启动早于仓库最新提交 → 跑的不是最新代码。不需要服务自己报版本。"""
    repo = job.get("repo") or {}
    path = repo.get("path")
    status = job.get("status") or {}
    up = status.get("uptime")
    if not path or up is None:
        return None
    try:
        import schedule_monitor
        code, out, _ = schedule_monitor._run(["git", "-C", path, "log", "-1", "--format=%h%x09%cI%x09%s"], timeout=5)
    except Exception:  # noqa: BLE001
        return None
    if code != 0 or not out.strip():
        return None
    short, when, subject = (out.strip().split("\t") + ["", ""])[:3]
    commit_at = _parse(when)
    started = _now() - timedelta(seconds=float(up))
    return {"head": short, "head_at": when, "subject": subject[:80], "started_at": _iso(started),
            "behind": bool(commit_at and commit_at > started + timedelta(seconds=30))}


_version_cache: dict = {}


def services_view(jobs):
    out = []
    for job in jobs:
        if job.get("job_kind") != "service" or job.get("hidden") or job.get("project") == "vendor":
            continue
        key = (job["label"], (job.get("status") or {}).get("pid"))
        ver = _version_cache.get(key)
        if ver is None or time.time() - ver[0] > 300:
            ver = (time.time(), _version(job))
            _version_cache[key] = ver
        st = job.get("stats") or {}
        status = job.get("status") or {}
        if status.get("pid") and status.get("uptime") is None:
            try:
                import schedule_monitor
                status["uptime"] = schedule_monitor._proc_uptime(status["pid"])
            except Exception:  # noqa: BLE001
                pass
        out.append({
            "id": job.get("id"), "label": job["label"], "name": job.get("name"), "project": job.get("project"),
            "port": job.get("port") or (job.get("serve") or {}).get("port"), "state": job.get("state"),
            "pid": (job.get("status") or {}).get("pid"), "uptime": (job.get("status") or {}).get("uptime"),
            "restarts_24h": st.get("runs_24h"), "fails_24h": st.get("fails_24h"),
            "verdict": job.get("verdict"), "probe": (job.get("verdict") or {}).get("probe"),
            "version": ver[1], "repo": job.get("repo"), "actions": job.get("actions") or [],
        })
    order = ops_rules.TRIAGE_ORDER
    out.sort(key=lambda s: (order.get((s.get("verdict") or {}).get("triage"), 9), s.get("name") or ""))
    return out


def build_snapshot(sched_payload) -> dict:
    cfg = ops_config.load()
    state = _read_state()
    jobs = [j for j in sched_payload.get("jobs") or [] if not j.get("hidden") and j.get("project") != "vendor"]
    items = [_job_item(j) for j in jobs if (j.get("verdict") or {}).get("triage") in ("human", "auto", "watch")]
    with _lock:
        checks = list(_checks_cache["rows"])
    items += [_check_item(r) for r in checks if r["triage"] != "ok"]

    hb = state.get("heartbeat") or {}
    hb_cfg = cfg.get("heartbeat") or {}
    hb_on = bool(hb_cfg.get("url")) and hb_cfg.get("enabled", True) is not False
    if hb_on and hb.get("last_try") and not hb.get("last_ok"):
        items.append({"id": "system:heartbeat", "source": "system", "name": "外部心跳", "triage": "human",
                      "category_label": "心跳", "reason": hb.get("error") or "一直没报成功",
                      "hint": "检查心跳地址是否正确、本机能否出网", "href": "#/services?s=machine", "actions": []})
    notify_cfg = cfg.get("notify") or {}
    if (notify_cfg.get("channel") or "page") == "feishu" and not notify_cfg.get("feishu_webhook"):
        items.append({"id": "system:setup", "source": "system", "name": "飞书告警没配", "triage": "watch",
                      "category_label": "配置", "reason": "notify.channel 写了 feishu，但没有 webhook",
                      "hint": f"在 {cfg['_meta']['local']} 里填 notify.feishu_webhook，或把 channel 改回 page",
                      "href": "#/services?s=alert", "actions": []})
    undefined = [j for j in jobs if j.get("job_kind") == "timer" and not (j.get("verdict") or {}).get("contract_defined")]

    order = ops_rules.TRIAGE_ORDER
    items.sort(key=lambda it: (order.get(it.get("triage"), 9), str(it.get("since") or "")))
    buckets = {k: [it for it in items if it.get("triage") == k] for k in ("human", "auto", "watch")}
    counts = {k: len(v) for k, v in buckets.items()}
    counts["ok"] = sum(1 for j in jobs if (j.get("verdict") or {}).get("triage") == "ok") + sum(1 for r in checks if r["triage"] == "ok")

    actions = sorted(load_actions() + guard_actions(), key=lambda a: a["t"], reverse=True)[:120]
    return {
        "ok": True,
        "generated_at": _iso(_now()),
        "counts": counts,
        "items": buckets,
        "services": services_view(jobs),
        "checks": checks,
        "actions": actions,
        "incidents": state.get("incidents") or {},
        "heartbeat": {**(state.get("heartbeat") or {}), "configured": hb_on,
                      "every_minutes": hb_cfg.get("every_minutes")},
        "notify": {"configured": _push_enabled(cfg), "channel": notify_cfg.get("channel") or "page",
                   "escalate_after_minutes": (cfg.get("notify") or {}).get("escalate_after_minutes"),
                   "quiet": (cfg.get("notify") or {}).get("quiet")},
        "digest_last": state.get("digest_last"),
        "contracts": {"defined": len(jobs) - len(undefined) - sum(1 for j in jobs if j.get("job_kind") == "service"),
                      "timers": sum(1 for j in jobs if j.get("job_kind") == "timer"),
                      "undefined": [{"label": j["label"], "name": j.get("name")} for j in undefined]},
        "config": ops_config.summary(cfg),
        "checks_at": _checks_cache.get("at"),
    }


# ---------------------------------------------------------------- 一轮


def cycle(force_checks=False):
    """跑一轮：探活 → 体检 → 判定 → 自愈 → 升级 → 心跳 → 摘要。"""
    import schedule_monitor
    if not _cycle_lock.acquire(blocking=False):
        with _lock:
            if _snapshot["data"] is not None:
                return _snapshot["data"]
        return build_snapshot(schedule_monitor.payload())
    try:
        cfg = ops_config.load()
        sched = schedule_monitor.payload()
        probe_services(sched.get("jobs") or [], cfg)
        if force_checks or time.time() - _checks_cache["at"] > 300:
            rows = ops_checks.run_all(cfg.get("checks") or [], _spend_source, sources=_sources, record=record_action)
            with _lock:
                _checks_cache.update({"at": time.time(), "rows": rows})
        sched = schedule_monitor.payload()   # 带上刚探到的结果重新判
        heal(sched.get("jobs") or [], schedule_monitor.run_action)
        sched = schedule_monitor.payload()
        snap = build_snapshot(sched)
        state = _read_state()
        all_items = [it for k in ("human", "auto", "watch") for it in snap["items"][k]]
        escalate(all_items, cfg, state)
        heartbeat(cfg, state)
        digest(snap, cfg, state)
        _write_state(state)
        snap = build_snapshot(sched)
        with _lock:
            _snapshot.update({"at": time.time(), "data": snap})
        return snap
    finally:
        _cycle_lock.release()


def snapshot(max_age=150):
    with _lock:
        data, at = _snapshot["data"], _snapshot["at"]
    if data is not None and time.time() - at < max_age:
        return data
    if _cycle_lock.locked():
        # 后台那一轮正在探活（可能要十几秒）：先用现有的判定给一份，不让页面干等。
        import schedule_monitor
        return build_snapshot(schedule_monitor.payload())
    return cycle()


def ensure_background():
    global _started
    if _started:
        return
    _started = True

    def loop():
        time.sleep(15)
        while True:
            try:
                cycle()
            except Exception:  # noqa: BLE001 - 哨兵自己不能因为一次异常就停
                pass
            time.sleep(LOOP_SECONDS)

    threading.Thread(target=loop, name="ops-sentinel", daemon=True).start()


def test_notify():
    cfg = ops_config.load()
    res = send_feishu(force=True, cfg=cfg, text=f"🔔 Tokenbook 告警通道测试 · {_bj(_now()).strftime('%m-%d %H:%M')}\n能看到这条，说明飞书告警是通的。\n{_page_url()}")
    record_action("notify", "system:test", "告警通道测试", ok=bool(res.get("ok")), message=res.get("error") or "已送达")
    return res


def test_heartbeat():
    cfg = ops_config.load()
    state = _read_state()
    info = heartbeat(cfg, state, force=True)
    _write_state(state)
    return {"ok": bool(info.get("last_ok") and info.get("last_ok") == info.get("last_try")), **info}
