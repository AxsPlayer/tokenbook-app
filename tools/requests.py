#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地申请队列的命令行处理入口。

网页只负责追加申请；接受、拒绝和完成都在这里做，避免再开一个 Web 写接口。
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
REQUESTS = ROOT / "data/requests.json"
SHANGHAI = ZoneInfo("Asia/Shanghai")

TYPE_LABELS = {"access": "申请接入", "change_default": "申请改默认", "compare": "申请补对比"}
STATUS_LABELS = {"queued": "待处理", "accepted": "已接受", "rejected": "已拒绝", "done": "已完成"}
FOLLOW_UP = (
    "按申请内容更新 data/software.json 或 data/snapshot.json 的接入状态，"
    "运行 python3 tools/build_canonical.py，再运行 python3 tools/validate_data.py，"
    "最后用 done 标记完成。"
)


def load() -> dict:
    try:
        store = json.loads(REQUESTS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"requests": []}
    except json.JSONDecodeError as exc:
        raise SystemExit(f"无法解析 {REQUESTS}：{exc}") from exc
    if not isinstance(store, dict) or not isinstance(store.get("requests"), list):
        raise SystemExit(f"{REQUESTS} 应为 {{\"requests\": [...]}}")
    return store


def save(store: dict) -> None:
    tmp = REQUESTS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, REQUESTS)


def now() -> datetime:
    return datetime.now(SHANGHAI)


def target(row: dict) -> str:
    return row.get("model_name") or row.get("route_name") or row.get("model_id") or row.get("route_id") or row.get("note") or "—"


def resolve(rows: list[dict], prefix: str) -> dict:
    exact = [row for row in rows if row.get("id") == prefix]
    if exact:
        return exact[0]
    matches = [row for row in rows if str(row.get("id", "")).startswith(prefix)]
    if not matches:
        raise SystemExit(f"找不到 ID 以 {prefix!r} 开头的申请")
    if len(matches) > 1:
        print(f"ID 前缀 {prefix!r} 匹配到 {len(matches)} 条，请写得更具体：", file=sys.stderr)
        for row in matches:
            print(f"  {row['id'][:12]}  {target(row)}", file=sys.stderr)
        raise SystemExit(2)
    return matches[0]


def cmd_list(args) -> int:
    rows = load()["requests"]
    if args.status != "all":
        rows = [row for row in rows if (row.get("status") or "queued") == args.status]
    if not rows:
        print("队列为空。" if args.status == "all" else f"没有状态为 {args.status} 的申请。")
        return 0
    print(f"{'ID':<10} {'状态':<8} {'类型':<12} {'创建时间':<24} 目标")
    for row in rows:
        status = row.get("status") or "queued"
        created = row.get("created_at_label") or row.get("created_at") or "—"
        print(
            f"{str(row.get('id', ''))[:8]:<10} "
            f"{STATUS_LABELS.get(status, status):<8} "
            f"{TYPE_LABELS.get(row.get('type'), row.get('type') or '—'):<12} "
            f"{created:<24} {target(row)}"
        )
        if row.get("decision_note"):
            print(f"{'':<10} 备注：{row['decision_note']}")
    counts = {key: 0 for key in STATUS_LABELS}
    for row in load()["requests"]:
        status = row.get("status") or "queued"
        counts[status] = counts.get(status, 0) + 1
    print("\n合计：" + " · ".join(f"{STATUS_LABELS[key]} {counts[key]}" for key in STATUS_LABELS))
    return 0


def cmd_decide(args) -> int:
    store = load()
    row = resolve(store["requests"], args.id)
    current = row.get("status") or "queued"
    if current == args.status:
        print(f"{row['id'][:8]} 已是「{STATUS_LABELS[args.status]}」，未改动。")
        return 0

    stamp = now()
    row["status"] = args.status
    row["decided_at"] = stamp.isoformat(timespec="seconds")
    row["decided_by"] = getpass.getuser()
    if args.note:
        row["decision_note"] = args.note
    if args.status == "accepted":
        row["next_action"] = FOLLOW_UP
    if args.status == "done":
        row["completed_at"] = stamp.isoformat(timespec="seconds")
    save(store)

    print(f"{row['id'][:8]} {TYPE_LABELS.get(row.get('type'), row.get('type'))} · {target(row)}")
    print(f"状态：{STATUS_LABELS.get(current, current)} → {STATUS_LABELS[args.status]}")
    if args.status == "accepted":
        print(f"\n下一步：{FOLLOW_UP}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="处理本机申请队列")
    sub = parser.add_subparsers(dest="command", required=True)

    listing = sub.add_parser("list", help="查看申请")
    listing.add_argument("--status", choices=["all", *STATUS_LABELS], default="all")
    listing.set_defaults(func=cmd_list)

    for name, status, help_text in (
        ("accept", "accepted", "接受申请，并打印落地步骤"),
        ("reject", "rejected", "拒绝申请"),
        ("done", "done", "标记为已完成"),
    ):
        decide = sub.add_parser(name, help=help_text)
        decide.add_argument("id", help="申请 ID 或唯一前缀")
        decide.add_argument("--note", default="", help="处理备注")
        decide.set_defaults(func=cmd_decide, status=status)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
