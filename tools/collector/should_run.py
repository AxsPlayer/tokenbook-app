#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补跑守门：现在这一轮到底该不该跑？

早先用「距上次成功采集不足 20 小时就跳过」，有两个洞：

1. 前一天晚上登录触发过一次（或手动跑过一次完整采集），第二天 13:00
   只隔 16 小时，例行采集被整轮跳过——「每天一轮」直接断掉。
2. 反过来，机器睡了几天后第一次登录，可能又刚好落在窗口外，白跑一轮。

正确的问法不是「过了几小时」，而是「**今天这次该做的采集做过了没有**」：
拿最近一次完整采集的时刻，和「最近一次应触发时刻」比——比它早就得跑。

  - 13:04 采过，14:00 登录 → 最近应触发是今天 13:00，13:04 更晚 → 跳过
  - 昨晚 21:07 采过，今晚 22:00 登录 → 应触发仍是今天 13:00 → 跳过
  - 昨晚 21:07 采过，今天 13:00 到点 → 应触发变成今天 13:00，21:07 更早 → 跑

退出码：0 = 该跑；10 = 该跳过。跑崩了用别的码，免得又被当成「跑」。
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import sys
from datetime import datetime, timedelta
from pathlib import Path

SKIP_CODE = 10
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labels as launchd_labels  # noqa: E402

# 读的是「这台机器上装的那个」：换过 label 之后 plist 文件名跟着变，写死就永远读空。
PLIST = launchd_labels.plist_path("collect")
TIERS = ("daily", "slow", "hourly")
TIER_NAMES = {"daily": "每日", "slow": "慢变", "hourly": "小时"}
# 从「上一轮开始」算间隔，不是从结束算：一轮跑 60~110 秒，
# 按结束时间算下一次触发时只隔 58 分钟，60 分钟的窗口会把自己挡掉。
# 留 5 分钟余量给 launchd 的抖动和上一轮拖长。
WINDOW_SLACK_MIN = 5


def schedule_hour_minute(override: str | None = None) -> tuple[int, int] | None:
    """采集的日历时刻。优先 --schedule/COLLECT_SCHEDULE，其次已安装的 plist。"""
    raw = override or os.environ.get("COLLECT_SCHEDULE")
    if raw:
        try:
            h, m = raw.replace("：", ":").split(":")[:2]
            return int(h), int(m)
        except ValueError:
            return None
    try:
        data = plistlib.loads(PLIST.read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return None
    interval = data.get("StartCalendarInterval") or {}
    if isinstance(interval, dict) and interval:
        try:
            return int(interval.get("Hour", 0)), int(interval.get("Minute", 0))
        except (TypeError, ValueError):
            return None
    return None


def last_due(now: datetime, hour: int, minute: int) -> datetime:
    """最近一次「应该触发」的时刻（本机时区）：今天该点钟点，没过就退回昨天。"""
    today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return today if now >= today else today - timedelta(days=1)


def read_marker(path: Path) -> dict | None:
    try:
        data = json.loads((path / "run-complete.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def finished_at(marker: dict, fallback: datetime) -> datetime | None:
    """这一轮真正结束的时刻。标记里有时刻就用它，否则退回目录名（开始时刻）。"""
    raw = marker.get("finished_at")
    if raw:
        try:
            return datetime.fromisoformat(str(raw)).astimezone()
        except ValueError:
            pass
    return fallback


def started_at(path: Path) -> datetime | None:
    """目录名就是这一轮的开始时刻，比 finished_at 更适合算间隔。"""
    try:
        return datetime.strptime(path.name, "%Y%m%d-%H%M%S").astimezone()
    except ValueError:
        return None


def run_tier(marker: dict) -> str:
    """老标记没有 tier：那时只有每日一轮，按 daily 认。"""
    tier = str(marker.get("tier") or "daily")
    return tier if tier in TIERS else "daily"


def scan_runs(scratch: Path):
    """所有带 run-complete.json 的轮次：(目录, 开始时刻, 标记)。"""
    out = []
    if not scratch.is_dir():
        return out
    for d in sorted(p for p in scratch.iterdir() if p.is_dir() and not p.name.startswith("_")):
        marker = read_marker(d)
        start = started_at(d)
        if not marker or start is None:
            continue
        out.append((d, start, marker))
    return out


def last_run_for_tier(scratch: Path, tier: str, complete_only: bool):
    best = None
    for d, start, marker in scan_runs(scratch):
        if run_tier(marker) != tier:
            continue
        if complete_only and marker.get("complete") is not True:
            continue
        if best is None or start > best[1]:
            best = (d, start, marker)
    return best


def last_complete_run(scratch: Path) -> tuple[Path, datetime] | None:
    """最近一次「完整」采集：只认 complete=true 的标记。

    只看目录名会把「只采到 2 个账户就结束」的残缺轮当成做完了，
    那样一整天的例行采集会被它顶掉。
    """
    best = last_run_for_tier(scratch, "daily", complete_only=True)
    if best is None:
        return None
    d, start, marker = best
    return d, finished_at(marker, start) or start


def decide(repo: Path, now: datetime, schedule: tuple[int, int] | None,
           tier: str = "daily", window: int | None = None):
    """返回 (该不该跑, 原因)。纯函数式，方便测。

    两种判定：
    - window 给了（slow / hourly）：按「距这一档上一轮开始 ≥ window - 5 分钟」。
      这两档本来就是部分通道，所以不要求 complete，只要跑过就算数；
      跑崩了也等下一个窗口，不在这里连环重试。
    - window 没给（daily）：按日历钟点，且只认 complete=true 的完整轮。
    """
    scratch = repo / "scratch" / "collect"
    if window is not None:
        last = last_run_for_tier(scratch, tier, complete_only=False)
        if last is None:
            return True, f"{TIER_NAMES.get(tier, tier)}档还没跑过"
        _, start, marker = last
        minutes = (now - start).total_seconds() / 60
        need = max(1, window - WINDOW_SLACK_MIN)
        return (
            minutes >= need,
            f"{TIER_NAMES.get(tier, tier)}档上一轮 {start:%m-%d %H:%M}"
            f"（{minutes:.0f} 分钟前，窗口 {window} 分钟，阈值 {need}）",
        )

    last = last_complete_run(scratch)
    if last is None:
        return True, "还没有完整采集过，直接跑"
    path, ts = last
    if schedule is None:
        # 读不到调度表就退回保守判断：超过 26 小时一律跑。
        hours = (now - ts).total_seconds() / 3600
        return (hours >= 26), f"读不到日历调度，上次完整采集 {hours:.1f} 小时前"
    due = last_due(now, *schedule)
    ahead = ts >= due
    return (
        not ahead,
        f"上次完整采集 {ts:%m-%d %H:%M}，最近应触发 {due:%m-%d %H:%M}",
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="判断这一轮补采该不该跑")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--now", default=os.environ.get("COLLECT_NOW"),
                    help="固定当前时刻（本机时区），测试用；也可用 COLLECT_NOW")
    ap.add_argument("--schedule", help="覆盖调度时刻，形如 9:0，测试用")
    ap.add_argument("--tier", default="daily", choices=TIERS,
                    help="按档判定：daily 走日历钟点，slow/hourly 按 --window 分钟数")
    ap.add_argument("--window", type=int,
                    help="分钟窗口（slow 用 360，hourly 用 60）；给了就不看日历钟点")
    args = ap.parse_args()

    if args.now:
        try:
            now = datetime.strptime(args.now, "%Y-%m-%d %H:%M").astimezone()
        except ValueError:
            print(f"[skip] 无法解析 --now：{args.now}", file=sys.stderr)
            return 2
    else:
        now = datetime.now().astimezone()

    schedule = schedule_hour_minute(args.schedule)
    run, reason = decide(Path(args.repo), now, schedule, args.tier, args.window)
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    if run:
        print(f"[run] {stamp} {reason} → 开始采集")
        return 0
    print(f"[skip] {stamp} {reason} → 本次不重复采集")
    print("[skip] 确实要跑：tools/collector/run_daily.sh --force")
    return SKIP_CODE


if __name__ == "__main__":
    sys.exit(main())
