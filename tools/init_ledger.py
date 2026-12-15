#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从零搭一个能打开工作台的账本目录。

开源之后，别人拿到的是代码，不是账本。工作台要认六个文件，缺一个就只显示
「读不到账本」；仓库里 data/ 那份是**标明为示例**的账本，拷过来用等于让人
对着别人的余额做决定——对一个账本项目，这是最坏的开局。

所以这里不搬示例数据，也不编数字：按采集清单给每个产品建一条「未核验」的
空条目，其余结构文件写成空壳。跑完第一轮采集，真实数字才会填进来。

对已有账本再跑一次是安全的：缺的文件补上，清单里有、账本里没有的账户追加
一条空条目；已有文件里的数字一概不动（``--force`` 才覆盖，且先备份）。

用法：
  python3 tools/init_ledger.py                        # 当前解析到的数据目录
  python3 tools/init_ledger.py --data-dir ~/ledger     # 指定目录
  python3 tools/init_ledger.py --empty                 # 不按清单建条目，只写结构
  python3 tools/init_ledger.py --force                 # 覆盖已有文件（先备份）
  python3 tools/init_ledger.py --json                  # 机器可读结果

退出码：0 完成；1 有文件写失败或 canonical 生成失败。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import data_path as paths  # noqa: E402
from data_path import resolve_data_dir  # noqa: E402
from ledger_io import LOCK_NAME, try_ledger_lock, write_json_atomic  # noqa: E402

COLLECTOR = ROOT / "tools" / "collector"
CATALOG = COLLECTOR / "catalog.json"
BUILD_CANONICAL = ROOT / "tools" / "build_canonical.py"

# 和 server.py 的 LEDGER_FILES 同一份；requests.json 不算核心账本，
# 但校验器会读它，缺了就报「文件不存在」，所以初始化也一并写上。
LEDGER_FILES = (
    "billing.json",
    "snapshot.json",
    "software.json",
    "comparisons.json",
    "canonical.json",
    "requests.json",
)

# 采集清单里的通道顺序 = 页面上展示的顺序。
CHANNELS = ("web", "desktop", "cli", "subscriptions", "bills")
# subscriptions 那一段不是账户，是「这几个产品的订阅时间在这一页」的指向
# （google-one 的 items 是 gemini + antigravity）。按它建条目会凭空多出一个
# 谁也没订阅过的账户，所以建账本条目时跳过这一段。
ACCOUNT_CHANNELS = ("web", "desktop", "cli", "bills")

# catalog.json 的 kind 决定「这个账户的钱是什么形态」，口径直接照抄它的说明，
# 不在初始化这一步另立一套说法。
KIND_SCOPE = {
    "wallet": "预充值余额：花完要充",
    "quota": "套餐额度：按周期重置或一次性到期",
    "expiry": "只有到期日，没有余额可读",
}
# 订阅制账户本来就没有余额，写成「未核验」会天天黄着——口径错，不是诚实。
KIND_BALANCE = {"wallet": "未核验", "quota": "未核验", "expiry": "不适用"}


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def local_tz_name() -> str:
    """账本里存 IANA 名字（Asia/Shanghai、America/Los_Angeles），不存 +08:00。

    夏令时地区用固定偏移会在换季那天把「今天」算错一天。
    """
    name = os.environ.get("TZ") or ""
    if name and "/" in name:
        return name
    try:
        link = Path("/etc/localtime").resolve()
        parts = link.parts
        if "zoneinfo" in parts:
            return str(Path(*parts[parts.index("zoneinfo") + 1:]))
    except OSError:
        pass
    return "Asia/Shanghai"


def load_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def load_catalog(path: Path = CATALOG) -> dict:
    data = load_json(path)
    products = data.get("products") if isinstance(data, dict) else None
    return {p["id"]: p for p in products or [] if isinstance(p, dict) and p.get("id")}


def resolve_accounts_file(data_dir: Path, explicit: str | Path | None = None) -> Path | None:
    """采集清单在哪：账本目录 > 旧位置（仓库 tools/collector/）> 没有。

    以前这里写死了仓库里的 accounts.json。清单搬到数据目录之后那个路径就不存在了，
    于是新用户配好产品、点「补齐账户条目」，得到的是「新增 0 条」——
    清单里明明有，账本里永远是空的。
    """
    if explicit:
        return Path(explicit).expanduser()
    for path in (paths.accounts_path(data_dir), paths.LEGACY_ACCOUNTS):
        if path.is_file():
            return path
    return None


def configured_accounts(accounts: dict, catalog: dict) -> list[dict]:
    """把 accounts.json 里勾选的产品摊平成一张有序表。

    同一个产品可能在多条通道里（WorkBuddy 有网页和账单两个入口），
    账本里只建一条条目——余额是账户的属性，不是页面的属性。
    """
    seen: set[str] = set()
    rows: list[dict] = []
    for key in ACCOUNT_CHANNELS:
        for raw in (accounts or {}).get(key) or []:
            if not isinstance(raw, dict):
                continue
            pid = str(raw.get("id") or "").strip()
            if not pid or pid in seen:
                continue
            seen.add(pid)
            meta = catalog.get(pid) or {}
            rows.append(
                {
                    "id": pid,
                    # 目录里的名字经过整理（去掉「账单与发票」这类入口残留），优先用它。
                    "name": str(meta.get("name") or raw.get("name") or pid),
                    "kind": str(meta.get("kind") or "quota"),
                    "unit": str(meta.get("unit") or raw.get("unit") or ""),
                }
            )
    return rows


def _vendor(name: str) -> str:
    """厂商名只能从产品名推，推不出就原样返回。

    目录里没有独立的 vendor 字段，而校验器要求非空。宁可写「LibTV 至尊版」
    这种带后缀的名字，也不去猜一个不存在的公司。
    """
    head = str(name or "").split(" · ")[0].strip()
    head = re.sub(r"[（(][^）)]*[）)]", "", head).strip()
    return head or str(name or "").strip() or "未标注"


def ledger_item(pid: str, name: str, kind: str = "quota", unit: str = "", ts: str | None = None,
                source: str = "tools/init_ledger.py") -> dict:
    """一条「账户已登记、数字还没读」的条目。

    paying 写 null 而不是 false：没读过套餐页就说「免费」，是替用户做决定。
    页面把 null 显示成「付费待核验」，跑完第一轮采集自然会被真实套餐覆盖。
    """
    kind = kind or "quota"
    stamp = ts or now_iso()
    return {
        "id": pid,
        "name": name,
        "vendor": _vendor(name),
        "scope": f"{KIND_SCOPE.get(kind, '额度口径未标注')}；初始化时尚未核验。",
        "paying": None,
        "balance": {
            "status": KIND_BALANCE.get(kind, "未核验"),
            "value": None,
            "unit": unit or "",
            "as_of": None,
            "note": "已登记账户，还没读过余额或套餐",
        },
        "per_model": [],
        "related_software_ids": [],
        # 校验器要求这个键存在（值可以为 null）：分母未知就是 null，不能凭空填 100。
        "quota_denominator": None,
        "provenance": {"source": source, "checked_at": stamp, "read_only": True},
    }


def build_billing(items: list[dict], ts: str) -> dict:
    return {
        "schema": "model-management-billing/v1",
        "verified_at": ts,
        "display_timezone": local_tz_name(),
        "honesty": (
            "账本由 tools/init_ledger.py 初始化：账户清单已就位，余额全部是「未核验」。"
            "跑过一轮采集后才会写入真实数字；在那之前，任何地方都不会显示推算出来的余额。"
        ),
        "items": items,
    }


def build_snapshot(ts: str) -> dict:
    day = ts[:10]
    return {
        "schema": "model-management-snapshot/v1",
        "captured_at": ts,
        "captured_at_label": f"{ts[:16].replace('T', ' ')} 本机时间（初始化）",
        "ledger_as_of": day,
        "provenance": {"kind": "init", "label": "初始化生成的空快照"},
        "honesty": {
            "balances": "空快照，没有任何模型记录",
            "note": "模型目录还没采过。这张表宁可空着，也不拿示例型号填。",
        },
        "machine": {"name": socket.gethostname(), "os": platform.system() or "unknown"},
        "counts": {"已接入": 0, "待授权": 0, "不可用": 0, "未分类": 0},
        "models": [],
        "channels": [],
        "routes": [],
        "login_groups": [],
        "gaps": [],
    }


def build_software(ts: str) -> dict:
    return {
        "schema": "model-management-software/v1",
        "as_of": ts[:10],
        "honesty": "空清单：本机装了什么客户端、CLI、MCP，还没采集过。",
        "items": [],
    }


def build_comparisons(ts: str) -> dict:
    return {
        "schema": "model-management-comparisons/v1",
        "honesty": "空对照：还没有任何评测、烟测或并排样本。填入前请保留证据来源。",
        "capabilities": [],
    }


def build_requests(ts: str) -> dict:
    return {"requests": []}


SKELETONS = {
    "software.json": build_software,
    "comparisons.json": build_comparisons,
    "requests.json": build_requests,
}


def build_canonical(data_dir: Path) -> tuple[bool, str]:
    """canonical.json 只能由 build_canonical.py 派生——它和 snapshot 的 sha256 绑定。

    起子进程而不是 import：那两个模块在 import 时就按 MODEL_DATA_DIR 定死了路径，
    同进程里换目录会读到上一份快照。
    """
    env = dict(os.environ)
    env["MODEL_DATA_DIR"] = str(data_dir)
    try:
        proc = subprocess.run(
            [sys.executable, str(BUILD_CANONICAL)],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, ((proc.stderr or "") + (proc.stdout or "")).strip()[-400:]
    return True, ""


def _backup(path: Path) -> str:
    target = path.with_name(f"{path.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(path, target)
    return target.name


def init_ledger(
    data_dir: str | Path,
    *,
    empty: bool = False,
    force: bool = False,
    accounts_path: str | Path | None = None,
    catalog_path: str | Path | None = None,
) -> dict:
    """补全账本目录。返回一份给人看也够用的报告，不抛异常。"""
    target = Path(data_dir).expanduser().resolve()
    ts = now_iso()
    existed = target.is_dir() and (target / "billing.json").is_file()
    report = {
        "ok": True,
        "data_dir": str(target),
        # created = 这次从空目录建起来；adopted = 目录里本来就有账本，只补缺的。
        "mode": "adopted" if existed else "created",
        "created": [],
        "kept": [],
        "backups": [],
        "items_added": 0,
        "items_total": 0,
        "accounts": 0,
        "accounts_file": "",
        "owner": {},
        "errors": [],
    }
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        report["ok"] = False
        report["errors"].append(f"建不了目录：{exc}")
        return report

    try:
        lock = try_ledger_lock(target / LOCK_NAME)
        if lock is None:
            report["ok"] = False
            report["errors"].append("账本正在采集或初始化，请稍后重试")
            return report
        with lock:
            return _init_locked(target, report, ts, empty, force, accounts_path, catalog_path)
    except OSError as exc:
        report["ok"] = False
        report["errors"].append(f"初始化账本失败：{exc}")
        return report


def _init_locked(target, report, ts, empty, force, accounts_path, catalog_path):
    # 归属标记：谁建的库。只在没有标记时写，已有 owner 一概不动。
    try:
        report["owner"] = paths.write_marker(
            target, display_name=paths.load_local_config().get("display_name")
        ).get("owner") or {}
    except Exception:  # noqa: BLE001 - 标记写不进去不该挡住建账本
        report["owner"] = {}

    acct_file = resolve_accounts_file(target, accounts_path)
    report["accounts_file"] = str(acct_file or "")
    rows = [] if empty else configured_accounts(
        (load_json(acct_file) or {}) if acct_file else {},
        load_catalog(Path(catalog_path) if catalog_path else CATALOG),
    )
    report["accounts"] = len(rows)

    def write(name: str, payload: dict) -> None:
        path = target / name
        if path.exists() and not force:
            report["kept"].append(name)
            return
        if path.exists():
            try:
                report["backups"].append(_backup(path))
            except OSError as exc:
                report["errors"].append(f"{name} 备份失败，未覆盖：{exc}")
                return
        write_json_atomic(path, payload)
        report["created"].append(name)

    # billing.json 特殊：已有账本再跑一次时，只追加清单里有、账本里没有的账户。
    # 覆盖它会抹掉真实余额，所以连 --force 也不默认重写（要先确认用户意图）。
    billing_path = target / "billing.json"
    billing = None if force else load_json(billing_path)
    if isinstance(billing, dict) and isinstance(billing.get("items"), list):
        have = {str(i.get("id")) for i in billing["items"] if isinstance(i, dict)}
        added = [ledger_item(r["id"], r["name"], r["kind"], r["unit"], ts) for r in rows if r["id"] not in have]
        if added:
            billing["items"].extend(added)
            try:
                report["backups"].append(_backup(billing_path))
            except OSError:
                pass
            write_json_atomic(billing_path, billing)
            report["items_added"] = len(added)
            report["created"].append("billing.json（追加 %d 条）" % len(added))
        else:
            report["kept"].append("billing.json")
        report["items_total"] = len(billing["items"])
    elif billing_path.exists() and billing is None and not force:
        report["errors"].append("billing.json 解析失败，一个字节都没动；先修好它再初始化")
        report["ok"] = False
        report["kept"].append("billing.json")
    else:
        items = [ledger_item(r["id"], r["name"], r["kind"], r["unit"], ts) for r in rows]
        if billing_path.exists():
            try:
                report["backups"].append(_backup(billing_path))
            except OSError:
                pass
        write_json_atomic(billing_path, build_billing(items, ts))
        report["created"].append("billing.json")
        report["items_added"] = len(items)
        report["items_total"] = len(items)

    snapshot_new = not (target / "snapshot.json").exists()
    write("snapshot.json", build_snapshot(ts))
    for name, builder in SKELETONS.items():
        write(name, builder(ts))

    # canonical 和 snapshot 的 sha256 绑死：快照变了就得重算，否则校验器直接报错。
    canonical_path = target / "canonical.json"
    if snapshot_new or force or not canonical_path.exists():
        ok, why = build_canonical(target)
        if ok:
            report["created"].append("canonical.json")
        else:
            report["errors"].append(f"canonical.json 生成失败：{why}")
            report["ok"] = False
    else:
        report["kept"].append("canonical.json")

    # 去重，保持「先建后留」的阅读顺序。
    for key in ("created", "kept"):
        seen, rows_out = set(), []
        for name in report[key]:
            if name in seen:
                continue
            seen.add(name)
            rows_out.append(name)
        report[key] = rows_out
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="补全账本目录：缺的文件补上，清单里的账户登记为「未核验」")
    parser.add_argument("--data-dir", default=None, help="账本目录（默认按 MODEL_DATA_DIR / ~/.config/tokenbook/config.json 解析）")
    parser.add_argument("--empty", action="store_true", help="不按采集清单建条目，只写空结构")
    parser.add_argument("--force", action="store_true", help="覆盖已有文件（会先备份）")
    parser.add_argument("--json", action="store_true", help="输出 JSON，便于脚本调用")
    args = parser.parse_args()

    target = Path(args.data_dir).expanduser() if args.data_dir else resolve_data_dir()
    report = init_ledger(target, empty=args.empty, force=args.force)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    print(f"账本目录：{report['data_dir']}"
          + ("（已有账本，只补缺的）" if report.get("mode") == "adopted" else "（新建）"))
    owner = report.get("owner") or {}
    if owner.get("user"):
        print(f"归属：{owner.get('user')}@{owner.get('host', '?')}"
              + (f"（{owner['name']}）" if owner.get("name") else ""))
    if report["created"]:
        print("已写入：" + "、".join(report["created"]))
    if report["kept"]:
        print("已存在，未改动：" + "、".join(report["kept"]))
    if report["backups"]:
        print("覆盖前备份：" + "、".join(report["backups"]))
    if report["accounts"]:
        print(
            f"采集清单里 {report['accounts']} 个账户，账本现在共 {report['items_total']} 条"
            f"（本次新增 {report['items_added']}）"
        )
    elif report["ok"]:
        print("采集清单还是空的：账本结构已就位，先跑 tools/setup.py 挑产品再回来补条目")
    for err in report["errors"]:
        print("失败：" + err, file=sys.stderr)
    if not report["errors"]:
        print("\n下一步：python3 tools/collector/collect.py --no-shot    # 跑一轮，真实数字才会进来")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
