#!/usr/bin/env python3
"""从历史采集证据里重读「每周用量」，生成补录序列。

为什么需要它：Grok Bot 早期规则读的是「额外用量」（充值钱包，单位美元），
后来才改成「每周用量」（套餐额度，单位百分比）。量纲一变，`build_spend_series`
只保留与最新口径相同的采样点，于是 Grok 的曲线只剩今天这一个点。

但证据没有变——每一轮的 `grok-bot-ultra.txt` 里都印着「每周用量：N% 已用」，
只是当时的规则没读它。这跟 Antigravity 读错池子是同一类问题：不是数据缺失，
是解析读错了字段。所以这里按正确口径把历史重新读一遍，而不是让它空着等明天。

输出写到 `scratch/collect/_reparse/weekly_usage.json`，server 在拼序列时合并进来。
只写一个小 JSON，不让 server 每接一次请求就去扫几百个证据文本。

用法：
  python3 tools/reparse_weekly_usage.py            # 扫描全部历史轮次，重写补录文件
  python3 tools/reparse_weekly_usage.py --dry-run  # 只看会补出哪些点，不落盘
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COLLECT = ROOT / "scratch" / "collect"
OUT = COLLECT / "_reparse" / "weekly_usage.json"

# 「每周用量：24% 已用」/「每周用量 24%」/「每周用量：24% 剩余」
PATTERN = re.compile(r"每周用量[：:\s]*(\d+(?:\.\d+)?)\s*%\s*(已用|已使用|剩余|可用)?")

# 只重读这些账户。它们的早期规则读错了字段，历史证据里才有正确口径。
TARGETS = {"grok-bot-ultra": "百分比"}


def parse_round(folder: Path, account: str) -> tuple[str, float] | None:
    evidence = folder / f"{account}.txt"
    if not evidence.is_file():
        return None
    try:
        text = evidence.read_text(errors="ignore")
    except OSError:
        return None
    if "每周用量" not in text:
        return None
    match = PATTERN.search(text)
    if not match:
        return None
    value = float(match.group(1))
    used = match.group(2) not in ("剩余", "可用")
    remaining = round(max(0.0, 100.0 - value), 1) if used else value
    try:
        stamp = datetime.strptime(folder.name, "%Y%m%d-%H%M%S").astimezone()
    except ValueError:
        return None
    return stamp.isoformat(timespec="minutes"), remaining


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = ap.parse_args()

    rounds = sorted(p for p in COLLECT.glob("2*-*") if p.is_dir())
    series: dict[str, list] = {}
    skipped: list[str] = []
    for account in TARGETS:
        points = []
        for folder in rounds:
            got = parse_round(folder, account)
            if got:
                points.append([got[0], got[1], folder.name])
            elif (folder / f"{account}.txt").is_file():
                skipped.append(folder.name)
        if points:
            series[account] = points

    for account, points in series.items():
        print(f"{account}: {len(points)} 点")
        for stamp, value, folder in points:
            print(f"  {stamp}  剩余 {value:g}%   （来自 {folder}）")
    if skipped:
        print(f"跳过 {len(skipped)} 轮：证据里没有「每周用量」（当时没打开到用量页）")

    if args.dry_run:
        print("[dry-run] 未写文件")
        return 0
    if not series:
        print("没有可补录的点，保持原样")
        return 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "note": (
            "从 scratch/collect 各轮证据文本里按「每周用量」口径重读出的采样点。"
            "不是新采集的数据，也不是估算：每一轮都对应一份原始页面快照。"
            "由 tools/reparse_weekly_usage.py 生成，可重复运行。"
        ),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "units": TARGETS,
        "series": series,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(f"已写入 {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
