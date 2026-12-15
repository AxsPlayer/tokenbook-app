#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日体检：额度采集这条「航线」今天到底跑没跑、数据对不对、页面同没同步。

只读。不改账本、不触发采集（要补跑用 `tools/collector/run_daily.sh --force`）。

三个问题按顺序回答：

1. **在采集吗** —— 最近一次「完整」采集是什么时候，今天这次该做的做没做；
2. **同步到页面了吗** —— 账本 verified_at、接口返回的 verified_at、文件 mtime 是否同一份；
3. **数据正确且连续吗** —— 覆盖数、未核验账户、逐日断档、字段校验、可疑余额。

退出码：0 全部正常；1 有需要注意的项；2 有必须处理的问题。

    python3 tools/healthcheck.py            # 人看的报告
    python3 tools/healthcheck.py --json     # 机器读
    python3 tools/healthcheck.py --days 14  # 连续性的回看天数
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import socket
import subprocess
import sys
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from data_path import data_source, resolve_data_dir  # noqa: E402
import labels as launchd_labels  # noqa: E402

# 装了哪个名字就查哪个：换 label 之后旧名字的 plist 可能还留着。
PLIST = launchd_labels.plist_path("collect")
COLLECT_LABEL = launchd_labels.active_label("collect")
COLLECT_DIR = ROOT / "scratch" / "collect"
GRACE = timedelta(minutes=45)  # 与 README 的超期口径一致：应触发时刻 + 45 分钟


def tznow() -> datetime:
    return datetime.now().astimezone()


def parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def schedule_times() -> tuple[int, int] | None:
    try:
        data = plistlib.loads(PLIST.read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return None
    interval = data.get("StartCalendarInterval")
    if isinstance(interval, dict) and interval:
        return int(interval.get("Hour", 0)), int(interval.get("Minute", 0))
    return None


def last_due(now: datetime, hour: int, minute: int) -> datetime:
    today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return today if now >= today else today - timedelta(days=1)


def rounds() -> list[dict]:
    """所有带 run-complete.json 的轮次，按 finished_at 升序。"""
    out = []
    if not COLLECT_DIR.is_dir():
        return out
    for d in sorted(COLLECT_DIR.iterdir()):
        if not d.is_dir():
            continue
        meta = load_json(d / "run-complete.json")
        if not isinstance(meta, dict):
            continue
        finished = parse_iso(meta.get("finished_at"))
        started = None
        try:
            started = datetime.strptime(d.name[:15], "%Y%m%d-%H%M%S").astimezone()
        except ValueError:
            pass
        out.append({"dir": d.name, "meta": meta, "finished": finished, "started": started})
    out.sort(key=lambda r: r["finished"] or r["started"] or datetime.min.astimezone())
    return out


def http_json(host: str, port: int, route: str, timeout: float = 3.0):
    req = urllib.request.Request(f"http://{host}:{port}{route}", headers={"Host": f"{host}:{port}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def find_server() -> tuple[int, dict] | tuple[None, None]:
    # 固定端口是 8770；还往后扫一段只是为了认出「临时用 --port 起过」的实例
    # （拿 /api/meta 认门牌，别的程序占着也不会被误认）。报错文案一律以 8770 为准。
    for port in (8770, *range(8771, 8800)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.15)
            if s.connect_ex(("127.0.0.1", port)) != 0:
                continue
        try:
            return port, http_json("127.0.0.1", port, "/api/meta")
        except Exception:  # noqa: BLE001 - 端口被别的程序占着很常见
            continue
    return None, None


def value_of(item: dict) -> str:
    bal = item.get("balance") or {}
    if bal.get("status") != "已核验":
        return "未核验"
    val = bal.get("value")
    unit = bal.get("unit") or ""
    if val is None:
        return "未核验"
    num = f"{val:g}" if isinstance(val, (int, float)) else str(val)
    return f"{num} {unit}".strip()


def history_values(data_dir: Path, days: int) -> dict[str, list[tuple[str, str]]]:
    """从 billing.json.bak-* 还原每天的余额，用来看「连续几天一个数没动」。"""
    # 同一天可能有多个备份（手动重跑），按日期去重，后写的覆盖先写的。
    per_day: dict[str, dict[str, str]] = {}
    for f in sorted(data_dir.glob("billing.json.bak-*")):
        payload = load_json(f)
        if not isinstance(payload, dict):
            continue
        stamp = (payload.get("verified_at") or "")[:10]
        if not stamp:
            continue
        slot = per_day.setdefault(stamp, {})
        for item in payload.get("items", []):
            slot[item.get("id", "?")] = value_of(item)
    by_day = sorted(per_day.items())[-days:]
    series: dict[str, list[tuple[str, str]]] = {}
    for stamp, slot in by_day:
        for aid, val in slot.items():
            series.setdefault(aid, []).append((stamp, val))
    return series


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--days", type=int, default=7, help="连续性回看天数，默认 7")
    ap.add_argument("--skip-validate", action="store_true", help="跳过字段校验（更快）")
    args = ap.parse_args()

    now = tznow()
    problems: list[str] = []   # 必须处理
    warnings: list[str] = []   # 值得看一眼
    notes: list[str] = []
    report: dict = {"checked_at": now.isoformat(timespec="seconds")}

    # ---- 1. 盘与账本 ----
    data_dir = resolve_data_dir()
    info = data_source(data_dir)
    report["data_dir"] = info
    billing_path = data_dir / "billing.json"
    billing = load_json(billing_path)
    if not info.get("ok") or not isinstance(billing, dict):
        problems.append(f"账本读不到：{data_dir}（{info.get('reason') or 'billing.json 缺失或损坏'}）")
        report["result"] = "error"
        report["problems"] = problems
        print_human(report, problems, warnings, notes, args)
        return 2

    items = billing.get("items", [])
    visible = [i for i in items if not i.get("hidden")]
    ledger_verified = parse_iso(billing.get("verified_at"))
    report["ledger"] = {
        "verified_at": billing.get("verified_at"),
        "items": len(items),
        "visible": len(visible),
        "mtime": datetime.fromtimestamp(billing_path.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
    }

    # ---- 2. 采集轮次 ----
    all_rounds = rounds()
    complete = [r for r in all_rounds if r["meta"].get("complete") is True]
    last = complete[-1] if complete else None
    sched = schedule_times()
    report["schedule"] = {"local": f"{sched[0]:02d}:{sched[1]:02d}" if sched else None,
                          "tz": str(now.tzinfo)}

    if not sched:
        warnings.append("读不到 launchd 的采集时刻（plist 未安装或损坏），无法判断今天该跑的一轮有没有跑")
        due = None
    else:
        due = last_due(now, *sched)

    overdue = None
    if last and last["finished"]:
        age = now - last["finished"]
        overdue = age > GRACE + (due - last["finished"] if due and due > last["finished"] else timedelta(0))
        report["last_complete"] = {
            "dir": last["dir"],
            "finished_at": last["meta"].get("finished_at"),
            "age_hours": round(age.total_seconds() / 3600, 1),
            "accounts": last["meta"].get("accounts"),
            "verified": last["meta"].get("verified"),
            "unverified": last["meta"].get("unverified"),
            "attempted": last["meta"].get("attempted"),
            "configured": last["meta"].get("configured"),
        }
        if due and last["finished"] < due - GRACE:
            problems.append(
                f"今天这一轮没跑：最近一次完整采集 {last['meta'].get('finished_at')}，"
                f"应触发 {due.isoformat(timespec='minutes')}（已过宽限 45 分钟）"
            )
        elif age > timedelta(hours=30):
            problems.append(f"采集断了 {age.total_seconds() / 3600:.1f} 小时（>30h），最近一次是 {last['meta'].get('finished_at')}")
        elif age > timedelta(hours=26):
            warnings.append(f"距上次完整采集 {age.total_seconds() / 3600:.1f} 小时（>26h），界面会标红")
    else:
        problems.append("没有任何一轮完整采集记录")

    # 覆盖
    cov = {}
    if last:
        m = last["meta"]
        cov = {k: m.get(k) for k in ("accounts", "verified", "unverified", "attempted", "configured")}
        report["coverage"] = cov
        if (m.get("unverified") or 0) > 0:
            # 以账本当下为准：定向采集可能刚补上，run-complete 里的数字是那一轮的历史值。
            ids = [i["id"] for i in visible if (i.get("balance") or {}).get("status") == "未核验"]
            if ids:
                warnings.append(f"{len(ids)} 个账户余额未核验：{', '.join(ids)}")
        if (m.get("attempted") or 0) < (m.get("configured") or 0):
            problems.append(f"上一轮只试了 {m.get('attempted')}/{m.get('configured')} 个账户，没采全")

    # 残缺轮（定向采集）不算故障，只是记录
    partial = [r for r in all_rounds[-10:] if r["meta"].get("only")]
    if partial:
        notes.append("最近有定向采集：" + "、".join(f"{r['dir']}（{','.join(r['meta'].get('only') or [])}）" for r in partial[-3:]))

    # ---- 3. 连续性：逐日是否有完整轮 ----
    by_day: dict[date, dict] = {}
    for r in complete:
        fin = r["finished"]
        if fin:
            by_day.setdefault(fin.astimezone().date(), r)
    missing = []
    for i in range(args.days):
        d = (now - timedelta(days=i)).date()
        if d not in by_day:
            missing.append(d.isoformat())
    # 今天还没到点不算断档
    today_pending = bool(sched and now < now.replace(hour=sched[0], minute=sched[1], second=0, microsecond=0))
    report["continuity"] = {
        "days": args.days,
        "covered": sorted(d.isoformat() for d in by_day if (now.date() - d).days < args.days),
        "missing": sorted(missing),
        "total_complete_rounds": len(complete),
        "today_pending": bool(now.date().isoformat() in missing and today_pending),
    }
    real_missing = [m for m in missing if m != now.date().isoformat() or not today_pending]
    if real_missing:
        problems.append(f"完整性断档：{', '.join(sorted(real_missing))} 没有完整采集轮次")

    # ---- 4. 账本新鲜度与逐账户 as_of 一致性 ----
    if ledger_verified:
        lag = now - ledger_verified
        report["ledger"]["age_hours"] = round(lag.total_seconds() / 3600, 1)
        if lag > timedelta(hours=26):
            problems.append(f"账本 {ledger_verified.isoformat(timespec='minutes')} 之后没更新（{lag.total_seconds() / 3600:.1f}h）")
    # 注意：定向采集（--only）也会把账本 verified_at 推到当下，但只更新一个账户。
    # 所以「哪些账户还停在上一轮」要拿**最近一次完整轮**的时刻比，不是 verified_at。
    ref = last["finished"] if last and last.get("finished") else None
    stale_asof = []
    if ref:
        for i in visible:
            bal = i.get("balance") or {}
            if bal.get("status") != "已核验":
                continue
            asof = parse_iso(bal.get("as_of"))
            if asof and asof < ref - timedelta(minutes=1):
                stale_asof.append(i["id"])
    if stale_asof:
        warnings.append(
            f"{len(stale_asof)} 个账户的余额停在上一轮完整采集之前（下次 09:00 会补齐）：{', '.join(stale_asof)}"
        )

    # ---- 5. 可疑余额 ----
    zeros = [i["id"] for i in visible if value_of(i).startswith("0 ")]
    if zeros:
        notes.append(f"余额为 0（可能是真的用完了，也可能是抽取失败）：{', '.join(zeros)}")
    hist = history_values(data_dir, max(args.days, 3))
    flat = []
    for i in visible:
        seq = [v for _, v in hist.get(i["id"], [])]
        if len(seq) >= 4 and len(set(seq[-4:])) == 1 and seq[-1] != "未核验":
            flat.append(f"{i['id']}={seq[-1]}")
    if flat:
        notes.append(f"最近 4 个采集日数值完全没变（多数是真没消耗，留意抽取是否卡住）：{'、'.join(flat)}")
    report["suspicious"] = {"zero": zeros, "flat": flat}

    # ---- 5b. 到期日 / 积分批次：现在由采集器自动写，但批次可能读不全、也可能停在旧快照 ----
    now_utc = datetime.now().astimezone()
    expiring, expired_membership, stale_batches, unreconciled, auto_renewing = [], [], [], [], []
    for i in visible:
        mem = i.get("membership") or {}
        mem_exp = parse_iso(mem.get("expires_at"))
        # 「到期」和「要你动手」是两件事。自动续费开着时，到期日只是扣款日，
        # 报成「还有 N 天到期」就是逼人去做一件系统已经替他做完的事。
        auto = mem.get("auto_renew")
        if mem_exp:
            # 日期按它自己带的时区算，不要换算成本机时区再取日：2026-12-08T00:00+08:00
            # 换到 PST 会变成 12-07，差一天就够让人以为记错了。
            tz = mem_exp.tzinfo or now_utc.tzinfo
            days = (mem_exp.date() - now_utc.astimezone(tz).date()).days
            if days < 0:
                tail = "（自动续费开着却没续上，先查扣款是否失败）" if auto is True else ""
                expired_membership.append(f"{i['id']} 已于 {mem_exp.date()} 到期{tail}")
            elif days <= 14:
                if auto is True:
                    auto_renewing.append(f"{i['id']} {mem_exp.date()} 自动扣款（还有 {days} 天）")
                else:
                    expiring.append(f"{i['id']} 还有 {days} 天到期（{mem_exp.date()}）")
        checked = parse_iso(i.get("credit_batches_checked_at"))
        if i.get("credit_batches") and not isinstance(i.get("credit_batches_unreconciled"), dict):
            # 已标「读不全」的账户不再追时效：它的批次本来就没法自动维护，
            # 每天挂一条消不掉的警告等于训练人忽略警告。
            if not checked:
                stale_batches.append(f"{i['id']}（无核验时间）")
            elif now_utc - checked > timedelta(days=7):
                stale_batches.append(f"{i['id']}（{(now_utc - checked).days} 天前）")
        bad = i.get("credit_batches_unreconciled")
        if isinstance(bad, dict):
            unreconciled.append(f"{i['id']}（读到 {bad.get('read_total')} / 余额 {bad.get('balance')}）")
    report["manual_fields"] = {
        "expiring": expiring,
        "expired_membership": expired_membership,
        "stale_batches": stale_batches,
        "unreconciled": unreconciled,
        "auto_renewing": auto_renewing,
    }
    if expired_membership:
        warnings.append("会员/套餐已过到期日：" + "；".join(expired_membership))
    if expiring:
        notes.append("14 天内到期、且没读到自动续费：" + "；".join(expiring))
    if auto_renewing:
        notes.append("已开自动续费，到期日自动扣款，不用手动：" + "；".join(auto_renewing))
    if stale_batches:
        warnings.append("积分批次数据超过 7 天没更新（页面差额多半来自这里）：" + "；".join(stale_batches))
    if unreconciled:
        notes.append("上轮读到的批次合计与余额对不上，未落库：" + "；".join(unreconciled))

    # ---- 6. 页面同步 ----
    port, meta = find_server()
    if not port:
        problems.append("本地服务没在跑（8770 上连不上，也不在任何 87xx 端口），页面看不到任何数据")
    else:
        report["server"] = {"port": port}
        try:
            api_billing = http_json("127.0.0.1", port, "/api/billing")
            api_verified = api_billing.get("verified_at")
            report["server"]["api_verified_at"] = api_verified
            if api_verified != billing.get("verified_at"):
                problems.append(f"页面数据与账本不同步：接口 {api_verified} ≠ 账本 {billing.get('verified_at')}")
            meta_billing = next((f for f in (meta or {}).get("files", []) if f.get("name") == "billing.json"), None)
            api_mtime = parse_iso(meta_billing.get("mtime")) if meta_billing else None
            disk_mtime = datetime.fromtimestamp(billing_path.stat().st_mtime).astimezone()
            if api_mtime and abs((api_mtime - disk_mtime).total_seconds()) > 5:
                notes.append(f"接口 meta 的 billing.json mtime={api_mtime.isoformat(timespec='seconds')}，"
                             f"磁盘 mtime={disk_mtime.isoformat(timespec='seconds')}（不是同一份文件？）")
            report["server"]["meta_ok"] = bool((meta or {}).get("data_source", {}).get("ok"))
        except Exception as exc:  # noqa: BLE001
            problems.append(f"服务在 {port} 但 /api/billing 打不通：{exc}")

    # ---- 6b. 目录快照 ----
    # snapshot.json 是 Notion 只读的模型目录（模型/通道/路由），不随余额每天变。
    # 侧栏曾经把它的时间当「快照时间」，11-20 看起来就像采集中断。这里单独盯它：
    # 慢一两周正常，拖过一个月说明目录该重采了——但不算管道故障，只报提示。
    snap_path = data_dir / "snapshot.json"
    try:
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        snap_at = parse_iso(snap.get("captured_at"))
        if snap_at:
            age = (now - snap_at).days
            report["catalog"] = {"captured_at": snap.get("captured_at"), "days": age}
            if age >= 30:
                notes.append(f"模型目录快照是 {age} 天前的（{snap_at.date()}），只能说明目录旧，"
                             f"余额看账本 verified_at；想更新目录得重采 Notion")
    except FileNotFoundError:
        warnings.append("账本目录里没有 snapshot.json：模型目录页会打不开")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"snapshot.json 读不了（{exc}），目录快照年龄未知")

    # ---- 7. launchd 注册 ----
    try:
        out = subprocess.run(["launchctl", "list"], capture_output=True, text=True, timeout=10).stdout
        line = next((l for l in out.splitlines() if COLLECT_LABEL in l), None)
        report["launchd"] = {"registered": bool(line), "raw": line.strip() if line else None}
        if not line:
            problems.append(f"launchd 任务 {COLLECT_LABEL} 没注册，明天这个点不会自动跑")
        else:
            parts = line.split()
            if len(parts) >= 2 and parts[1] not in ("0", "-"):
                warnings.append(f"采集任务上次退出码 {parts[1]}（非 0），上一轮可能报错")
    except Exception:  # noqa: BLE001
        warnings.append("launchctl 读不到（可能不是 GUI 会话），定时状态未知")

    # ---- 8. 字段校验 ----
    if not args.skip_validate:
        proc = subprocess.run([sys.executable, str(ROOT / "tools" / "validate_data.py")],
                              capture_output=True, text=True)
        ok = proc.returncode == 0
        report["validate"] = {"ok": ok, "output": (proc.stdout + proc.stderr).strip()[:800]}
        if not ok:
            problems.append("字段校验失败：" + (proc.stdout + proc.stderr).strip().splitlines()[-1] if (proc.stdout + proc.stderr).strip() else "字段校验失败")

    report["problems"] = problems
    report["warnings"] = warnings
    report["notes"] = notes
    report["result"] = "error" if problems else ("warn" if warnings else "ok")

    print_human(report, problems, warnings, notes, args)
    return 2 if problems else (1 if warnings else 0)


def print_human(report: dict, problems: list[str], warnings: list[str], notes: list[str], args) -> None:
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return
    print(f"体检时间 {report['checked_at']}  ·  结果 {report.get('result', 'error').upper()}")
    src = report.get("data_dir") or {}
    print(f"账本目录 {src.get('dir')}  （{src.get('source')}）")
    lc = report.get("last_complete")
    if lc:
        print(f"最近完整采集 {lc['finished_at']}  ·  {lc['age_hours']}h 前  ·  "
              f"{lc['verified']}/{lc['accounts']} 已核验（试了 {lc['attempted']}/{lc['configured']}）")
    cont = report.get("continuity") or {}
    if cont:
        miss = ", ".join(cont["missing"]) or "无"
        tail = "（今天还没到点，正常）" if cont.get("today_pending") else ""
        print(f"近 {cont['days']} 天覆盖 {len(cont['covered'])} 天  ·  缺 {miss}{tail}")
    srv = report.get("server") or {}
    if srv:
        print(f"页面 127.0.0.1:{srv['port']}  ·  接口 verified_at={srv.get('api_verified_at')}")
    lg = report.get("ledger") or {}
    if lg:
        print(f"账本 verified_at={lg.get('verified_at')}  ·  {lg.get('visible')}/{lg.get('items')} 条可见")
    cat = report.get("catalog") or {}
    if cat:
        print(f"模型目录快照 {str(cat.get('captured_at'))[:10]}  ·  {cat.get('days')} 天前（只是目录，与余额无关）")
    for label, rows in (("问题", problems), ("注意", warnings), ("提示", notes)):
        for r in rows:
            print(f"  [{label}] {r}")
    if not problems and not warnings:
        clock = (report.get("schedule") or {}).get("local") or "采集点"
        if (report.get("continuity") or {}).get("today_pending"):
            print(f"  一切正常：页面读到的是同一份、逐日没有断档；今天 {clock} 那轮还没到点。")
        else:
            print("  一切正常：今天该采的采了、页面读到的是同一份、逐日没有断档。")


if __name__ == "__main__":
    sys.exit(main())
