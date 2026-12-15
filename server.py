#!/usr/bin/env python3
"""Tokenbook 工作台：只绑定 127.0.0.1，提供只读快照与本地申请队列，不下载、不登录、不改路由。"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta
from datetime import time as dt_time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
WEB = (ROOT / "web").resolve()

sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "collector"))
import data_path as paths  # noqa: E402
import labels as launchd_labels  # noqa: E402
from data_path import data_source as describe_data  # noqa: E402
from data_path import learned_rules_path  # noqa: E402
from data_path import config_file  # noqa: E402
from data_path import load_local_config  # noqa: E402
from data_path import migrate as migrate_local_data  # noqa: E402
from data_path import resolve_data_dir  # noqa: E402
from data_path import save_local_config  # noqa: E402
import skills_hub  # noqa: E402
import evals  # noqa: E402
import discover  # noqa: E402
import webdrive  # noqa: E402
import account_connect as connections  # noqa: E402
from ledger_io import write_json_atomic  # noqa: E402
import schedule_monitor  # noqa: E402
import ops_sentinel  # noqa: E402
import claim_driver  # noqa: E402
from accounts_load import load_accounts_config  # noqa: E402

DATA = resolve_data_dir()
SNAPSHOT = DATA / "snapshot.json"
SOFTWARE = DATA / "software.json"
BILLING = DATA / "billing.json"
COMPARISONS = DATA / "comparisons.json"
REQUESTS = DATA / "requests.json"
MAX_BODY = 32_768
ALLOWED_TYPES = {"access", "change_default", "compare"}
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
SHANGHAI = ZoneInfo("Asia/Shanghai")
REQUESTS_LOCK = threading.Lock()
DATA_FILES = (
    "snapshot.json",
    "software.json",
    "billing.json",
    "comparisons.json",
    "canonical.json",
    "requests.json",
)
RECORD_KEYS = {
    "snapshot.json": "models",
    "software.json": "items",
    "billing.json": "items",
    "comparisons.json": "capabilities",
    "canonical.json": "models",
    "requests.json": "requests",
}


def set_data_dir(path: Path | str) -> None:
    """切换数据目录，并把派生的文件路径一起重设。"""
    global DATA, SNAPSHOT, SOFTWARE, BILLING, COMPARISONS, REQUESTS
    DATA = Path(path).expanduser().resolve()
    SNAPSHOT = DATA / "snapshot.json"
    SOFTWARE = DATA / "software.json"
    BILLING = DATA / "billing.json"
    COMPARISONS = DATA / "comparisons.json"
    REQUESTS = DATA / "requests.json"


def is_repo_data(path: Path | str | None = None) -> bool:
    """这个目录是不是仓库自带的示例账本。往里写，等于把演示数据改成一个「真账本」。"""
    return Path(path or DATA).expanduser().resolve() == (ROOT / "data").resolve()


def switch_data_dir(raw: str | Path) -> Path:
    """把账本切到指定目录：建目录、写本机配置、当场生效。

    这里刻意不返回「请重启服务」的提示：set_data_dir 已经把派生路径一起换掉了，
    下一次请求读到的就是新目录。以前那条「改完跑 tools/restart.sh」的提示是假的，
    新人照着做只会以为自己配错了地方。
    """
    text = str(raw or "").strip()
    if not text:
        raise ValueError("数据目录不能为空")
    target = Path(text).expanduser()
    if not target.is_absolute():
        raise ValueError("数据目录要写绝对路径，比如 ~/Documents/tokenbook-ledger")
    target = target.resolve()
    if target == Path("/") or target == Path.home().resolve():
        raise ValueError("数据目录不能是整个磁盘或主目录")
    repo_data = (ROOT / "data").resolve()
    if target == repo_data or repo_data in target.parents:
        raise ValueError("账本不能放在仓库的 data/ 里：那是示例账本，会被提交进 git")
    if target == ROOT.resolve() or ROOT.resolve() in target.parents:
        raise ValueError("账本要放在代码目录之外，避免被提交进 git")
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"建不了目录：{exc}") from exc
    save_local_config({"data_dir": str(target)})
    set_data_dir(target)
    return target


DEFAULT_DISPLAY_NAME = "用户"


def derive_avatar_initial(name: str, explicit: str | None = None) -> str:
    if explicit is not None:
        initial = str(explicit).strip()
        if initial:
            return initial[0]
    text = (name or "").strip() or DEFAULT_DISPLAY_NAME
    ch = text[0]
    if ch.isascii() and ch.isalpha():
        return ch.upper()
    return ch


def _display_name() -> str:
    """本机配置里的称呼；没填过时给占位「用户」，不替人编一个名字。"""
    return str(load_local_config().get("display_name") or "").strip() or DEFAULT_DISPLAY_NAME


def public_settings() -> dict:
    cfg = load_local_config()
    name = _display_name()
    initial = derive_avatar_initial(name, cfg.get("avatar_initial"))
    state = data_state()
    return {
        "display_name": name,
        "avatar_initial": initial,
        "data_dir": str(DATA),
        "data_source": state,
        # 「跑道表不显示哪些账户」是使用者的个人偏好，不该写死在 web/ledger.js 里：
        # 每个人不常用的账户不同，公开仓库里留一张固定的屏蔽表，等于把自己的习惯
        # 变成别人的默认行为。这里只透传本机配置，没配过就是空表，谁也不屏蔽。
        "runway_muted": _runway_muted(cfg),
        "local_token_usage": not is_repo_data() and cfg.get("local_token_usage") is True,
    }


def _runway_muted(cfg: dict) -> list:
    raw = cfg.get("runway_muted")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        key = str(item or "").strip().lower()
        if key and len(key) <= 40 and key not in out:
            out.append(key)
    return out


def apply_settings_update(payload: dict) -> dict:
    """保存本机显示偏好、个人账本位置及本地计数授权。"""
    if not isinstance(payload, dict):
        raise ValueError("expected object")
    updates = {}
    if "local_token_usage" in payload:
        enabled = payload["local_token_usage"]
        if type(enabled) is not bool:
            raise ValueError("本机用量开关必须为布尔值")
        if enabled and (is_repo_data() or not data_state()["ok"] or "data_dir" in payload):
            raise ValueError("请先建好个人账本，再开启本机用量")
        updates["local_token_usage"] = enabled
    if "display_name" in payload:
        name = str(payload.get("display_name") or "").strip()
        if not name:
            raise ValueError("display_name 不能为空")
        if len(name) > 40:
            raise ValueError("display_name 最多 40 个字")
        updates["display_name"] = name
    if "avatar_initial" in payload:
        raw = payload.get("avatar_initial")
        if raw is None or str(raw).strip() == "":
            updates["avatar_initial"] = None
        else:
            initial = str(raw).strip()
            if len(initial) > 2:
                raise ValueError("avatar_initial 最多 2 个字")
            updates["avatar_initial"] = initial
    if "data_dir" in payload:
        raw_dir = str(payload.get("data_dir") or "").strip()
        if not raw_dir:
            raise ValueError("data_dir 不能为空")
        # 建目录 + 写配置 + 热切换都在这一处；保存完就能读到新目录，不用重启。
        target = switch_data_dir(raw_dir)
        updates["data_dir"] = str(target)
    if not updates:
        raise ValueError("没有可保存的字段")
    save_local_config(updates)
    # 改了称呼，账本里那句归属也要跟着改——不然设置页写新名字、账本还是旧名字，
    # 同一个人的两个名字。只在 owner.user 等于本机账号时才改，见 update_owner_name。
    # 显式指了配置目录（测试、临时环境）时不碰账本：那种运行不该改写真实数据的归属。
    if updates.get("display_name") and not os.environ.get("TOKENBOOK_CONFIG_DIR"):
        paths.update_owner_name(DATA, updates["display_name"])
    result = public_settings()
    result["ok"] = True
    return result


# ---------------------------------------------------------------- 接入（产品目录）
# 生成 accounts.json 的逻辑只有一份，在 tools/setup.py 里；这里只做 HTTP 包装。
# 网页和命令行各写一套，迟早会走岔——那时候「页面说得通、采不到」最难查。

SETUP_DEPS = ("browser",)

# 工作台读的账本文件。缺一个页面就会明说「读不到账本」，但不会说是哪个——
# 新人对着一个空目录只能猜。导引第一步把这份清单逐项列出来。
# requests.json 也算：校验器会读它，缺了就报「文件不存在」，初始化时一并写上。
LEDGER_FILES = ("billing.json", "snapshot.json", "software.json", "comparisons.json", "canonical.json", "requests.json")
assert set(LEDGER_FILES) == set(DATA_FILES), "两份清单必须一致"


def _load_setup_wizard():
    spec = importlib.util.spec_from_file_location("setup_wizard", ROOT / "tools" / "setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_wizard = _load_setup_wizard()


def setup_env() -> dict:
    """探一遍本机依赖。网页通道只要有一个 Chromium 内核浏览器就能跑。"""
    ego = setup_wizard.find_bin('ego-browser')
    env = {'browser': ego if _web_driver() == 'ego' else webdrive.find_chrome(),
           'ego-browser': ego, 'libtv': setup_wizard.find_bin('libtv')}
    for product in setup_wizard.load_catalog()["products"]:
        binary = (product.get("cli") or {}).get("binary")
        if binary:
            env[binary] = setup_wizard.find_bin(binary)
    return env


def _login_hint(channels: list[str]) -> str:
    if {"web", "bills", "subscriptions"} & set(channels):
        return "浏览器"
    if "cli" in channels:
        return "CLI"
    if "desktop" in channels:
        return "App"
    return ""


def _ledger_item_count() -> int | None:
    """账本里已登记的账户数；账本还不存在就返回 None（不是 0——那是两件事）。"""
    try:
        data = json.loads((DATA / "billing.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    items = data.get("items") if isinstance(data, dict) else None
    return len(items) if isinstance(items, list) else None


def _web_driver():
    raw = os.environ.get('TOKENBOOK_WEB_DRIVER') or load_local_config().get('web_driver')
    return 'ego' if str(raw).lower().strip() == 'ego' else 'chrome'


def build_setup_state() -> dict:
    """页面要的全部：有哪些产品、我接了哪些、本机缺什么。"""
    import local_usage
    catalog = setup_wizard.load_catalog()
    configured = setup_wizard.configured_index()
    owned = setup_wizard.catalog_ids(catalog)
    env = setup_env()
    clients = local_usage.detect()
    recent = {} if is_repo_data() else connections.recent_runs(DATA)
    accounts = connections.read(setup_wizard.accounts_file(DATA))
    items = {} if is_repo_data() else {i.get('id'): i for i in connections.read(BILLING).get('items', []) if isinstance(i, dict)}
    products = []
    for p in catalog["products"]:
        ready, why = setup_wizard.readiness(p, env)
        rec = configured.get(p['id'])
        item = items.get(p['id'], {})
        bal = item.get('balance') or {}
        enabled = connections.enabled(p, accounts)
        payments = [row for row in item.get('payments') or [] if isinstance(row, dict)
                    and row.get('type') != 'refund' and row.get('paid_at')
                    and type(row.get('amount')) in (int, float) and 0 < row['amount'] < float('inf')]
        last = max(payments, key=lambda row: str(row['paid_at']), default={})
        urls = {ch: p[ch]['url'] for ch in connections.WEB if (p.get(ch) or {}).get('url')}
        products.append({
            'urls': urls,
            'enabled_channels': enabled,
            'plan': item.get('plan') or '',
            'quota_denominator': item.get('quota_denominator'),
            'detected': connections.detected(p, clients, env),
            'connection': connections.describe(DATA, p, enabled, recent) if rec else {},
            'balance': {k: bal.get(k) for k in ('value', 'unit', 'status', 'as_of')},
            'payment_count': len(payments),
            'payments_checked_at': item.get('payments_checked_at'),
            'last_payment': {k: last.get(k) for k in ('paid_at', 'amount', 'currency', 'fx_cny', 'fx_date', 'fx_provider')} if last else None,
            'bill_hint': {'chatgpt': '试用 · 仅识别网页订阅发票，应用商店订单需另查',
                          'jimeng-member': '只读核对个人会员购买记录及有效期，积分仍由命令行同步',
                          'google-ai': '试用 · 打开 Google Play 订单记录，仅提取 Google AI 套餐'}.get((p.get('bills') or {}).get('scope'), ''),
            "id": p["id"],
            "name": p["name"],
            "kind": p.get("kind") or "",
            "unit": p.get("unit") or "",
            "channels": p["channels"],
            "login": _login_hint(p["channels"]),
            "rule": bool(p.get("rule")),
            "retired": bool(p.get("deprecated")),
            "configured": bool(rec),
            "ready": ready,
            "why": why,
            "missing": setup_wizard.problems_of(rec, env) if rec else [],
            "placeholder": bool(p.get("placeholder")),
            "url": (p.get("web") or {}).get("url") or "",
            "binary": Path(env.get((p.get("cli") or {}).get("binary")) or
                           (p.get("cli") or {}).get("binary") or "").name,
            "note": p.get("note") or "",
        })
    acct_file = init_ledger_tool.resolve_accounts_file(DATA)
    expected = init_ledger_tool.configured_accounts(
        load_accounts_config() if acct_file else {},
        {p["id"]: p for p in catalog["products"]},
    )
    return {
        "ok": True,
        "data_dir": str(DATA),
        "data_source": describe_data(DATA),
        "repo_data": is_repo_data(DATA),
        'local_clients': clients,
        'web_driver': _web_driver(),
        'ego_ready': bool(env.get('ego-browser')),
        'auto_sync': connections.schedule_ready(),
        "local_token_usage": not is_repo_data() and load_local_config().get("local_token_usage") is True,
        "suggested_dir": paths.pretty_path(paths.SUGGESTED_DATA_DIR),
        "ledger_owner": paths.read_marker(DATA).get("owner") or {},
        "configured_count": sum(
            1 for p in catalog["products"]
            if not p.get("deprecated") and p["id"] in configured
        ),
        # 目录外、自己手写进 accounts.json 的条目。页面不展示它们的开关（不认识它们是什么），
        # 但必须如实列出来——保存时它们会被原样保留，用户得知道这一点。
        "custom": [
            {"id": pid, "name": rec.get("name") or pid, "channels": sorted(rec.get("channels") or [])}
            for pid, rec in sorted(configured.items())
            if pid not in owned
        ],
        "deps": [{"key": key, "path": env.get(key)} for key in SETUP_DEPS],
        "ledger_files": [
            {"name": name, "present": (DATA / name).is_file()} for name in LEDGER_FILES
        ],
        # 「账本里有几条账户」和「清单里有几个账户」要分开给：前者是账本的事实，
        # 后者是初始化后应该有的数。两个数不一样，就说明该补条目了。
        # 只认本机清单：拿 accounts.example.json 当分母的话，新人还没选产品，
        # 页面就会说「清单里 4 个、账本里 0 个」，越补越像坏了。
        "ledger_items": _ledger_item_count(),
        "ledger_expected": len(expected),
        "accounts_file": str(setup_wizard.accounts_file(DATA)),
        "accounts_exists": acct_file is not None,
        # 导引第一步问「你是谁」：名字只存在本机配置里，没有任何默认值可以代劳。
        # `named` 区分「真的填过」和「还没填、只是显示成占位的 用户」。
        "identity": {
            "display_name": _display_name(),
            "avatar_initial": derive_avatar_initial(_display_name(), load_local_config().get("avatar_initial")),
            "named": bool(str(load_local_config().get("display_name") or "").strip()),
        },
        "products": products,
    }


def _load_init_ledger():
    spec = importlib.util.spec_from_file_location("init_ledger", ROOT / "tools" / "init_ledger.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


init_ledger_tool = _load_init_ledger()


def setup_init_ledger(payload: dict) -> dict:
    """建库：切到指定目录（可选）、建目录、记归属、补齐账本结构。

    新用户到这里只该做一件事——「在这儿建我的账本」。以前要分三步：保存位置、
    刷新页面、再点一次生成骨架；中间还会被告知去跑 restart.sh。现在一次做完。

    已经有账本时只补缺的文件和条目，真实数字一个字节都不动。
    """
    raw = str((payload or {}).get("data_dir") or "").strip()
    if (payload or {}).get("quick_start") is True:
        if not is_repo_data() or raw:
            raise ValueError("账本位置发生变化，请刷新后再试")
        if os.environ.get("MODEL_DATA_DIR"):
            raise ValueError("启动环境固定了账本目录，请先取消 MODEL_DATA_DIR 后重新启动")
        target = paths.SUGGESTED_DATA_DIR
        try:
            target.mkdir(mode=0o700, exist_ok=False)
        except FileExistsError as exc:
            raise ValueError("默认位置已有文件或账本。请在下方「建你自己的账本」核对归属或另选空目录。") from exc
        raw = str(target)
    before = str(DATA)
    if raw:
        switch_data_dir(raw)
    if is_repo_data(DATA):
        raise ValueError("还没有自己的账本目录：先选一个位置建库；仓库里的 data/ 只是示例")
    report = init_ledger_tool.init_ledger(DATA)
    report["ok"] = bool(report.get("ok"))
    if report["errors"] and not report["created"]:
        report["ok"] = False
    if str(DATA) != before:
        report["switched_from"] = before
    state = build_setup_state()
    state["ledger"] = report
    return state


def apply_setup_selection(payload: dict) -> dict:
    """按页面勾选重写 accounts.json。只认目录里的 id，别的一概拒绝。"""
    if not isinstance(payload, dict):
        raise ValueError("expected object")
    raw = payload.get("products")
    if not isinstance(raw, list):
        raise ValueError("products 必须是数组")
    catalog = setup_wizard.load_catalog()
    known = {p["id"] for p in catalog["products"]}
    selected: list = []
    for item in raw:
        pid = str(item or "").strip()
        if not pid:
            continue
        if pid not in known:
            raise ValueError(f"不认识的产品：{pid}")
        if pid not in selected:
            selected.append(pid)
    mode = "append" if str(payload.get("mode") or "").lower() == "append" else "replace"
    env = setup_env()
    cli_paths = {}
    for p in catalog["products"]:
        binary = (p.get("cli") or {}).get("binary")
        if binary and env.get(binary):
            cli_paths[binary] = env[binary]
    acct_path = setup_wizard.accounts_file(DATA)
    try:
        existing = json.loads(acct_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        existing = {}
    if not isinstance(existing, dict):
        raise ValueError('账户清单格式有误，未覆盖原文件')
    accounts = setup_wizard.apply_selection(existing, selected, catalog, cli_paths, mode)
    # Product selection cannot grant a new billing permission or undo a pause.
    for ch in setup_wizard.CHANNELS:
        prior = {a['id']: a for a in existing.get(ch, []) if isinstance(a, dict) and a.get('id')}
        for i, row in enumerate(accounts.get(ch, [])):
            if row.get('id') in prior:
                old = prior[row['id']]
                if 'enabled' in old:
                    row['enabled'] = old['enabled']
                if ch == 'bills' and 'pages' in old:
                    row['pages'] = old['pages']
            elif ch in ('bills', 'subscriptions'):
                row['enabled'] = False
    backup_name = ""
    if acct_path.exists():
        backup = acct_path.with_name(
            f"accounts.json.bak-{datetime.now():%Y%m%d-%H%M%S}"
        )
        shutil.copy2(acct_path, backup)
        backup_name = backup.name
    setup_wizard.write_json(acct_path, accounts)
    # 清单刚写好的这一刻，账本里就该出现这几个账户（余额「未核验」，等首轮采集填）。
    # 否则新用户选完产品，总账仍是空的，还得再找一次「补齐账户条目」。
    # 只补缺的条目，已有数字不动；仓库示例目录绝不写。
    ledger = None
    if not is_repo_data(DATA):
        ledger = init_ledger_tool.init_ledger(DATA, accounts_path=acct_path)
    state = build_setup_state()
    state["saved"] = {"selected": selected, "mode": mode}
    state["backup"] = backup_name
    if ledger is not None:
        state["ledger"] = ledger
    return state


def _selected_ids(payload: dict) -> list[str]:
    """校验前端传来的产品 id。只认目录里的，空列表直接拒绝（这两件事都要动手）。"""
    raw = (payload or {}).get("products")
    if not isinstance(raw, list):
        raise ValueError("products 必须是数组")
    known = {p["id"] for p in setup_wizard.load_catalog()["products"]}
    out: list[str] = []
    for item in raw:
        pid = str(item or "").strip()
        if not pid:
            continue
        if pid not in known:
            raise ValueError(f"不认识的产品：{pid}")
        if pid not in out:
            out.append(pid)
    if not out:
        raise ValueError("至少选一个产品")
    return out


def setup_connect(payload: dict) -> dict:
    ids = _selected_ids(payload)
    if len(ids) != 1:
        raise ValueError('请一次连接一个产品')
    product = next(p for p in setup_wizard.load_catalog()['products'] if p['id'] == ids[0])
    channels = payload.get('channels')
    with connections.LOCK:
        data = DATA
        if is_repo_data(data) or not (data / 'billing.json').is_file():
            raise ValueError('请先创建个人账本，再连接官网账户。')
        if channels and connections.state(data, ids[0]).get('phase') in connections.ACTIVE:
            raise RuntimeError('连接正在进行中，请完成登录或先暂停。')
        path = setup_wizard.accounts_file(data)
        original = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if not isinstance(original, dict):
            raise ValueError('账户清单格式有误，未覆盖原文件')
        env = setup_env()
        accounts = connections.configure(product, channels, copy.deepcopy(original), setup_wizard, env)
        if not channels and not any(e.get('id') == ids[0] for c in product['channels'] for e in original.get(c, [])):
            raise ValueError('此产品尚未配置')
        if set(channels).intersection(connections.WEB) and _web_driver() != 'ego':
            save_local_config({'web_driver': 'ego'})
        if accounts != original:
            if path.is_file():
                write_json_atomic(path.with_name(f'accounts.json.bak-{datetime.now():%Y%m%d-%H%M%S-%f}'), original)
            write_json_atomic(path, accounts)
        if channels:
            report = init_ledger_tool.init_ledger(data, accounts_path=path)
            if not report.get('ok'):
                if accounts != original:
                    write_json_atomic(path, original)
                raise RuntimeError('账本暂时无法写入，请在当前采集结束后重试。')
        result = connections.start(data, product, list(dict.fromkeys(channels)), env.get('ego-browser'),
                                   probe_run_dir, ops_sentinel.cycle)
        return {'ok': True, 'connection': result}


def setup_open_logins(payload: dict) -> dict:
    """把选中产品的登录页推到 EgoLite 里交给用户。只开页面，不读数据。

    交接逻辑在 collect.py 的 ``--login-only``，和定时任务半夜弹登录页用的是同一段代码：
    两处各写一套，迟早出现「导引里能登录、定时任务里登不上」。
    """
    ids = _selected_ids(payload)
    if collector_running() is True:
        raise RuntimeError("正在跑一轮采集，等它结束再打开登录页")
    accounts = connections.read(setup_wizard.accounts_file(DATA))
    accounts = {k: [a for a in rows if a.get('enabled', True)] for k, rows in accounts.items() if k in setup_wizard.CHANNELS}
    web_ids, app_ids, cli_bins, seen = [], [], [], set()
    for key in ("web", "bills", "subscriptions"):
        for a in accounts.get(key) or []:
            aid = a.get("id")
            if aid in ids and aid not in seen and (a.get("url") or ""):
                web_ids.append(aid)
                seen.add(aid)
    for a in accounts.get("desktop") or []:
        aid = a.get("id")
        if aid in ids and aid not in seen:
            app_ids.append(a.get("app") or a.get("name") or aid)
            seen.add(aid)
    for a in accounts.get("cli") or []:
        if a.get("id") in ids and a["id"] not in seen:
            cli_bins.append(a.get("binary") or a["id"])
            seen.add(a["id"])

    if not web_ids and not app_ids:
        if not cli_bins:
            raise ValueError("清单里还没有这些产品，先保存接入再打开登录页")
        # 只有 CLI：没有页面可开，如实告诉用户要在终端里登一次。
        return {"ok": True, "opened": [], "cli": cli_bins, "note": "这些产品只有命令行通道，没有页面可开。"}

    run_dir = tempfile.mkdtemp(prefix="mm-login-")
    cmd = [sys.executable, str(ROOT / "tools" / "collector" / "collect.py"),
           "--only", ",".join(ids), "--login-only", "--run-dir", run_dir]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    failed = read_json(Path(run_dir) / 'login-failed.json', [])
    return {
        "ok": proc.returncode == 0 and not failed,
        "opened": [x for x in web_ids + app_ids if x not in failed] if proc.returncode == 0 else [],
        "cli": cli_bins,
        "note": "部分登录页未能打开，请检查浏览器安装及专用窗口。" if failed or proc.returncode else "",
    }


PROBE_TIMEOUT = 240

PROBE_DIR = ROOT / "scratch" / "probe"
PROBE_KEEP_DAYS = 30


def probe_run_dir() -> Path:
    """试读结果的落盘位置：``scratch/probe/<时间>/``。

    以前是 ``tempfile.mkdtemp()``——跑完就扔，所以「登录完点试读」这件事对运维面板
    完全不可见：面板只读 ``scratch/collect``，试读再绿，那张「要登录」的卡也还在。
    试读就是用户亲手触发的那次登录态检测，必须留下证据。
    不进 ``scratch/collect``：那里是采集轮次池，会被按 tier 清理、被补跑守门当成
    「今天跑完了」，混进去会污染采集判定。

    目录名必须和采集轮次同一套时钟：``datetime.now()``（本机时区）。
    采集器自己按本机时区命名，两批目录要放进同一条时间线排序，
    一边用北京时区一边用本机时区，先后就会错位。
    """
    now = datetime.now()
    base = PROBE_DIR / now.strftime("%Y%m%d-%H%M%S")
    target, n = base, 1
    while target.exists():
        n += 1
        target = base.with_name(f"{base.name}-{n}")
    target.mkdir(parents=True, exist_ok=True)
    prune_probe(PROBE_KEEP_DAYS)
    return target


def prune_probe(keep_days: float) -> None:
    """试读多了会堆目录，留一个月足够回看「那天登录到底通没通」。"""
    cutoff = time.time() - keep_days * 86400
    try:
        dirs = [p for p in PROBE_DIR.iterdir() if p.is_dir()]
    except OSError:
        return
    for p in dirs:
        try:
            if p.stat().st_mtime < cutoff:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            continue


def probe_balance(run: Path, pid: str, balance: dict, success: bool, login: bool) -> dict:
    """Reject stale ledger values unless this run produced matching evidence."""
    def missing(note):
        return {"status": "未核验", "value": None, "note": note}

    if login:
        return missing("在专用窗口完成登录，返回后点击试读。")
    complete = success and (run / 'run-complete.json').is_file()
    rows = read_json(run / 'extracted.json', [])
    result = next((r for r in reversed(rows) if r.get('id') == pid), {})
    value = result.get('value')
    if isinstance(value, str):
        try:
            value = float(value.replace(',', '').strip())
        except ValueError:
            value = None
    if (complete and value is not None and value == balance.get('value')
            and result.get('status', '已核验') == '已核验' and balance.get('status') == '已核验'):
        return balance
    captures = read_json(run / 'capture-summary.json', {})
    for channel, entries in captures.items():
        row = next((r for r in entries if r.get('id') == pid), None)
        if not row or row.get('ok'):
            continue
        if channel == 'web':
            error = str(row.get('error') or '')
            if '断开' in error or '关闭' in error:
                return missing("浏览器连接中断。请重新打开专用登录页，登录后保留窗口再试读。")
            return missing("网页读取失败，请检查网络和登录页是否能打开，再试读。")
        if channel == 'cli':
            return missing("命令行读取失败，请先检查工具安装和登录状态。")
        return missing("请检查客户端是否已打开，以及桌面采集组件是否可用。")
    if (run / '_web-error.txt').exists() and not any(r.get('id') == pid for rows in captures.values() for r in rows):
        return missing('EgoLite 连接失败，请检查浏览器后重试。' if _web_driver() == 'ego' else '专用浏览器未启动。请确认已安装 Chrome 或 Edge，关闭旧的专用窗口后重试。')
    if not complete:
        if value is not None:
            return missing("本轮已读到数字，但未确认写入账本。请检查账本目录的写入权限，再试读。")
        return missing("采集未完成，请检查采集进程或账本写入权限后重试。")
    if balance.get('status') == '不适用' and result:
        return balance
    return missing("本轮没有匹配到额度。请确认登录的账号和额度页面，历史读数不计入本轮。")


def setup_probe(payload: dict) -> dict:
    """只读试一次：用规则跑这几个产品，然后把账本里它们的结果原样报回来。

    ``--rules-only``：试读不该烧模型。没规则的产品会诚实地显示「未核验」，
    这比让用户以为「已经通了、结果不准」好。
    """
    ids = _selected_ids(payload)
    if collector_running() is True:
        raise RuntimeError("正在跑一轮采集，等它结束再试读")
    accounts = connections.read(setup_wizard.accounts_file(DATA))
    accounts = {k: [a for a in rows if a.get('enabled', True)] for k, rows in accounts.items() if k in setup_wizard.CHANNELS}
    channels: list[str] = []
    saved: list[str] = []
    for key in ("web", "cli", "desktop", "bills", "subscriptions"):
        for a in accounts.get(key) or []:
            if a.get("id") in ids:
                saved.append(a["id"])
                if key not in channels:
                    channels.append(key)
    # 勾了但还没保存：没有条目可跑，直接说清楚，别拿采集器的堆栈去糊人。
    not_saved = [i for i in ids if i not in saved]
    if not saved:
        return {
            "ok": False,
            "results": [
                {"id": pid, "name": pid, "status": "未核验", "value": None, "unit": "",
                 "as_of": "", "note": "还没保存进清单，先点保存接入", "needs_login": False}
                for pid in ids
            ],
            "channels": [],
            "seconds": 0,
            "log": "",
        }
    # 账单/订阅页一轮要几十秒，且与「能不能读到数」无关，试读只看额度本身。
    run_channels = [c for c in channels if c in ("web", "cli", "desktop")] or ["web"]
    run_dir = str(probe_run_dir())
    cmd = [sys.executable, str(ROOT / "tools" / "collector" / "collect.py"),
           "--only", ",".join(saved), "--channels", ",".join(run_channels),
           "--rules-only", "--no-shot", "--no-login-prompt", "--no-prune", "--no-learn", "--run-dir", run_dir]
    started = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=PROBE_TIMEOUT)
    logins: list = []
    marker = Path(run_dir) / "login-required.json"
    if marker.is_file():
        try:
            logins = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logins = []
    ledger = {i.get("id"): i for i in (read_json(BILLING, {}) or {}).get("items", []) if i.get("id")}
    results = []
    for pid in ids:
        if pid not in saved:
            results.append({
                "id": pid, "name": pid, "status": "未核验", "value": None, "unit": "",
                "as_of": "", "note": "还没保存进清单，先点保存接入", "needs_login": False,
            })
            continue
        item = ledger.get(pid) or {}
        bal = probe_balance(Path(run_dir), pid, item.get("balance") or {}, proc.returncode == 0, pid in logins)
        results.append({
            "id": pid,
            "name": item.get("name") or pid,
            "status": bal.get("status") or "未核验",
            "value": bal.get("value"),
            "unit": bal.get("unit") or "",
            "as_of": bal.get("as_of") or "",
            "note": bal.get("note") or "",
            "needs_login": pid in logins,
        })
    # 这一轮试读刚产出登录态证据，让运维面板立刻重算一次，
    # 不用等两分钟的哨兵循环——用户点完「试读」就该看到「要登录」的卡自己消失。
    if any(r.get("status") != "未核验" or r.get("value") is not None for r in results):
        threading.Thread(target=ops_sentinel.cycle, name="ops-after-probe", daemon=True).start()
    return {
        "ok": proc.returncode == 0,
        "results": results,
        "channels": run_channels,
        "seconds": round(time.time() - started, 1),
        "log": ((proc.stdout or "") + (proc.stderr or ""))[-800:],
    }



# 示例账本里的相对到期：`example:+3h` / `example:+24h` / `example:-25m`。
# 只在字段值本身是这种记号时改写成绝对北京时间，真实账本用 ISO，不会被碰。
# 打开模板时永远能看到「3 小时后」「24 小时后」，而不会在几天后变成「已过期」。
EXAMPLE_DUE_RE = re.compile(
    r"^example:(?P<sign>[+-])(?:(?P<days>\d+)d)?(?:(?P<hours>\d+)h)?(?:(?P<minutes>\d+)m)?$"
)


def parse_example_due_token(value, now):
    if not isinstance(value, str):
        return None
    matched = EXAMPLE_DUE_RE.fullmatch(value.strip())
    if not matched:
        return None
    days = int(matched.group("days") or 0)
    hours = int(matched.group("hours") or 0)
    minutes = int(matched.group("minutes") or 0)
    if days == hours == minutes == 0:
        return None
    delta = timedelta(days=days, hours=hours, minutes=minutes)
    if matched.group("sign") == "-":
        delta = -delta
    if now.tzinfo is None:
        now = now.replace(tzinfo=SHANGHAI)
    return now + delta


def _example_due_iso(when) -> str:
    return when.astimezone(SHANGHAI).isoformat(timespec="seconds")


def _example_due_label(when) -> str:
    bj = when.astimezone(SHANGHAI)
    return f"{bj.year}年{bj.month}月{bj.day}日 {bj.hour:02d}:{bj.minute:02d}（北京时间）"


def materialize_example_dues(payload, now=None):
    """把示例相对到期改写成绝对时间。真实 ISO 原样返回。"""
    now = now or datetime.now(SHANGHAI)
    data = copy.deepcopy(payload)
    if not isinstance(data, dict):
        return data

    def apply_token(obj, key, at_key=None, label_key=None):
        if not isinstance(obj, dict):
            return
        instant = parse_example_due_token(obj.get(key), now)
        if instant is None:
            return
        if key in {"expires_at", "reset_at", "starts_at", "verified_at", "as_of", "checked_at", "verification_checked_at", "auto_renew_checked_at"}:
            obj[key] = _example_due_iso(instant)
        elif key in {"reset_label", "expires_label", "renewal_label"}:
            obj[key] = _example_due_label(instant)
        else:
            obj[key] = _example_due_iso(instant)
        if at_key and (obj.get(at_key) is None or parse_example_due_token(obj.get(at_key), now)):
            obj[at_key] = _example_due_iso(instant)
        if label_key:
            existing = obj.get(label_key)
            if existing is None or parse_example_due_token(existing, now):
                obj[label_key] = _example_due_label(instant)

    def walk(obj):
        if isinstance(obj, dict):
            # 先处理本层记号，再往下走（避免刚写进去的 ISO 被再走一遍，无害但浪费）
            apply_token(obj, "expires_at", label_key="expires_label")
            apply_token(obj, "reset_at", label_key="reset_label")
            apply_token(obj, "starts_at")
            apply_token(obj, "verified_at")
            apply_token(obj, "as_of")
            apply_token(obj, "checked_at")
            apply_token(obj, "verification_checked_at")
            apply_token(obj, "auto_renew_checked_at")
            apply_token(obj, "reset_label", at_key="reset_at")
            apply_token(obj, "expires_label", at_key="expires_at")
            apply_token(obj, "renewal_label")
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)
    return data


def data_state() -> dict:
    return describe_data(DATA)


def die(msg: str, code: int = 1) -> None:
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def port_owner(port: int) -> str:
    """反查占着端口的进程，报错时直接说清是谁，省得人再 lsof 一遍。"""
    try:
        out = subprocess.run(
            ["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpc"],
            capture_output=True, text=True, timeout=4,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    pid = ""
    for line in out.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("c") and line[1:]:
            return f"{line[1:]}，pid {pid}" if pid else line[1:]
    return ""


def bind_server(host: str, port: int):
    """端口是固定的：占了就报错退出，不偷偷往后飘。

    以前 8770 被占会自动退到 8771–8799。页面自己还能打开，但别的东西写的
    http://127.0.0.1:8770 全部失效，而且得翻日志才知道飘到哪儿去了。
    失败是看得见的，飘走是看不见的——所以这里宁可不启动。
    """
    try:
        return Server((host, port), Handler)
    except OSError:
        owner = port_owner(port)
        # 两行封顶：launchd 每 10 秒重试一次，长文案会把 server.log 撑爆。
        die(
            f"端口 {port} 已被占用{f'（{owner}）' if owner else ''}。固定端口不漂移，"
            f"换了别处写死的地址就找不到这一页。\n"
            f"腾端口：lsof -nP -iTCP:{port} -sTCP:LISTEN；占着的是本仓库的旧实例就跑 bash tools/restart.sh。"
        )


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as exc:
        raise ValueError(f"无法解析 {path}") from exc


def host_allowed(value: str) -> bool:
    host = (value or "").strip().lower()
    if not host:
        return True
    if host.startswith("["):
        return False
    if ":" in host:
        host = host.rsplit(":", 1)[0]
    return host in ALLOWED_HOSTS


def origin_allowed(value: str, port: int) -> bool:
    if not value:
        return True
    try:
        parsed = urlparse(value)
        origin_port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
        return False
    return origin_port in {None, port}


def write_json(path: Path, payload) -> None:
    resolved = path.resolve()
    if resolved.parent != DATA.resolve():
        die("拒绝写入数据目录以外的文件")
    tmp = resolved.with_suffix(resolved.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, resolved)


def file_meta(name: str) -> dict:
    path = DATA / name
    if not path.is_file():
        return {"name": name, "exists": False, "records": None}
    blob = path.read_bytes()
    records = None
    try:
        data = json.loads(blob.decode("utf-8"))
        key = RECORD_KEYS[name]
        if isinstance(data, dict) and isinstance(data.get(key), list):
            records = len(data[key])
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass
    return {
        "name": name,
        "exists": True,
        "bytes": len(blob),
        "mtime": datetime.fromtimestamp(path.stat().st_mtime, SHANGHAI).isoformat(timespec="seconds"),
        "sha256": hashlib.sha256(blob).hexdigest()[:16],
        "records": records,
    }


STALE_AFTER_HOURS = 26  # 调度表读不到时的兜底阈值，不用于正常判断
# 到点之后给多久的宽限才算「该有还没有」。采集本身约 1~2 分钟，45 分钟足够
# 吸收 launchd 抖动、机器刚唤醒补跑、以及页面刷新延迟。
FIRE_GRACE_MINUTES = 45


def expected_last_fire(interval, now=None, tz=None, grace_minutes=FIRE_GRACE_MINUTES):
    """调度表 → 「最近一次早就该跑完的那个时间点」（北京时间）。

    这就是判断「今天到底跑没跑」的正确锚点。用固定小时数会漏判：
    每天 09:00 跑，若今天 09:00 没跑，上午十点只过了 25 小时，
    26 小时的阈值不会响，界面照样显示昨天的余额。
    """
    if not isinstance(interval, dict):
        return None
    try:
        hour = int(interval.get("Hour", 0))
        minute = int(interval.get("Minute", 0))
    except (TypeError, ValueError):
        return None
    tz = tz or system_timezone()
    base = now or datetime.now(SHANGHAI)
    local_now = base.astimezone(tz) if tz else base.astimezone()
    cutoff = local_now - timedelta(minutes=grace_minutes)
    target = datetime.combine(local_now.date(), dt_time(hour, minute), tzinfo=local_now.tzinfo)
    # 最多回退 3 天就够：连续三天都没跑，早该是另一种故障了。
    for _ in range(4):
        if target <= cutoff:
            return target.astimezone(SHANGHAI)
        target -= timedelta(days=1)
    return target.astimezone(SHANGHAI)


def collector_freshness(run_name, interval=None, now=None, local_tz=None):
    """采集目录名（YYYYmmdd-HHMMSS，**本机时区**）→ 上次运行时间、距今小时数、是否超期。

    目录名是 collect.py 里 ``datetime.now()`` 生成的，也就是本机时区。
    若按北京时间解析，而本机时区西偏 16 小时（测试里用 America/Los_Angeles
    举例，不是产品默认时区），就会凭空多算 16 小时：45 分钟前刚跑完
    的一轮会显示成「16 小时前」。

    有调度表时按「最近一次应触发时间」判断，能抓住当天漏跑；
    读不到调度表才退回固定 26 小时。

    ``local_tz`` 只为可测性存在：默认取本机时区，测试可显式注入，
    否则同一份用例在某一时区能过、在 UTC 的 CI 上必挂。
    """
    base = now or datetime.now(SHANGHAI)
    base = base.astimezone(SHANGHAI)
    local_tz = local_tz or system_timezone()
    try:
        naive = datetime.strptime(str(run_name), "%Y%m%d-%H%M%S")
        stamp = naive.replace(tzinfo=local_tz or base.tzinfo).astimezone(SHANGHAI)
    except (TypeError, ValueError):
        return {
            "last_run_at": None,
            "age_hours": None,
            "stale": None,
            "stale_after_hours": STALE_AFTER_HOURS,
            "basis": "unknown",
        }
    age = round((base - stamp).total_seconds() / 3600, 1)
    due = expected_last_fire(interval, now=base, tz=local_tz)
    if due is None:
        return {
            "last_run_at": stamp.isoformat(timespec="seconds"),
            "age_hours": age,
            "stale": age > STALE_AFTER_HOURS,
            "stale_after_hours": STALE_AFTER_HOURS,
            "basis": "age",
        }
    return {
        "last_run_at": stamp.isoformat(timespec="seconds"),
        "age_hours": age,
        "stale": stamp < due,
        "due_at": due.isoformat(timespec="seconds"),
        "due_label": due.strftime("%m-%d %H:%M"),
        "grace_minutes": FIRE_GRACE_MINUTES,
        "basis": "schedule",
    }


def system_timezone():
    """本机时区的 IANA 名字（例如 America/Los_Angeles，仅举例，不是产品默认）。

    从 /etc/localtime 的软链里取，比 tzinfo 的 str() 可靠——后者只会给出
    "PST" 这种缩写，既分不清南北半球，也没法正确处理夏令时。
    """
    try:
        link = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in link:
            return ZoneInfo(link.split("zoneinfo/", 1)[1])
    except (OSError, ValueError):
        pass
    return None


def power_policy():
    """本机电源策略里跟「准点跑」有关的三项。

    只看 `pmset -g sched` 是不够的：一台常开的台式机（``sleep 0``）压根不会
    睡，再提示「要设定时唤醒」就是纯假警报。真正会让任务错过的只有三件事——
    系统休眠、休眠时数据目录未就绪、断电后不自启。
    """
    try:
        proc = subprocess.run(["pmset", "-g", "custom"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return parse_power_policy("")
    return parse_power_policy(proc.stdout)


def parse_power_policy(text):
    """解析 `pmset -g custom`。只认 AC Power 段，缺项一律为 None（未知 ≠ 0）。"""
    policy = {
        "system_sleep_minutes": None,
        "disk_sleep_minutes": None,
        "autorestart": None,
        "sleeps": None,
    }
    section = None
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # 段头（"AC Power:" / "Battery Power:"）顶格，取值的行都缩进。
        if not line[0].isspace() and stripped.endswith(":"):
            section = stripped.rstrip(":")
            continue
        if section != "AC Power":
            continue
        parts = stripped.split()
        # "Sleep On Power Button 1" 这种多词键直接跳过，别把末位数字当值。
        if len(parts) != 2 or not parts[1].isdigit():
            continue
        key, value = parts[0], int(parts[1])
        if key == "sleep":
            policy["system_sleep_minutes"] = value
        elif key == "disksleep":
            policy["disk_sleep_minutes"] = value
        elif key == "autorestart":
            policy["autorestart"] = value
    if policy["system_sleep_minutes"] is not None:
        policy["sleeps"] = policy["system_sleep_minutes"] > 0
    return policy


def schedule_view(interval, now=None, tz=None):
    """把 StartCalendarInterval 翻译成人能对上的两个时间。

    launchd 的钟点永远是「本机时区」，而界面其余部分一律用北京时间。
    例如本机时区若是 America/Los_Angeles（举例，不是产品默认），09:00
    其实是北京 01:00——只写 09:00 会让人以为九点没跑，进而怀疑任务坏了。

    ``tz`` 只在测试里显式传入；正常运行取本机时区。
    """
    if not isinstance(interval, dict):
        return None
    try:
        hour = int(interval.get("Hour", 0))
        minute = int(interval.get("Minute", 0))
    except (TypeError, ValueError):
        return None

    tz = tz or system_timezone()
    local_now = now.astimezone(tz) if (now is not None and tz) else (
        now.astimezone() if now is not None else datetime.now().astimezone(tz or None)
    )
    local_label = f"{hour:02d}:{minute:02d}"

    def at(day):
        return datetime.combine(day, dt_time(hour, minute), tzinfo=local_now.tzinfo)

    target = at(local_now.date())
    if target <= local_now:
        target = at(local_now.date() + timedelta(days=1))

    beijing = target.astimezone(SHANGHAI)
    return {
        "local": local_label,
        "local_tz": getattr(tz, "key", None) or str(local_now.tzinfo),
        "beijing": beijing.strftime("%H:%M"),
        "next_fire_at": beijing.isoformat(timespec="seconds"),
        "next_fire_label": beijing.strftime("%m-%d %H:%M"),
        "tz_differs": beijing.strftime("%H:%M") != local_label,
    }


def read_json(path, default):
    """读 JSON，读不到就返回默认值——状态接口不该因为一个坏文件整页崩掉。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def run_label(name):
    """采集目录名 → 「2026-11-21 09:00」。名字是本机时区，按本机钟点显示最直观。"""
    try:
        stamp = datetime.strptime(str(name), "%Y%m%d-%H%M%S")
    except (TypeError, ValueError):
        return None
    return stamp.strftime("%Y-%m-%d %H:%M")


def run_label_bj(name):
    """同一轮采集的北京时间。

    目录名是本机时区（本机在西八区时，「12-09 13:00」其实是北京「12-10 05:00」）。
    页面右上角挂的是北京时间，超期文案又写「44 小时前」——两套钟点混着出现，
    用户会以为「13:00 到现在怎么才 44 小时」。所以凡是和「多久前」并列出现的时间，
    一律给北京口径。
    """
    try:
        naive = datetime.strptime(str(name), "%Y%m%d-%H%M%S")
    except (TypeError, ValueError):
        return None
    local = system_timezone()  # 已经是 ZoneInfo；再包一层会抛 TypeError
    if local is None:
        return naive.strftime("%m-%d %H:%M")
    try:
        stamp = naive.replace(tzinfo=local).astimezone(SHANGHAI)
    except Exception:  # noqa: BLE001 - 时区库异常就退回本机钟点，不编一个假时间
        return naive.strftime("%m-%d %H:%M")
    return stamp.strftime("%m-%d %H:%M")


def pick_latest_run(runs):
    """挑出「最近一次已落库的采集」，并列出它之后没能落库的轮次和最近一次完整采集。

    判据只有一个：采集器自己写的 ``run-complete.json``。早先用
    「extracted.json 条目数 >= 5」猜哪一轮算数，后果是只采到 2 个账户的
    残缺轮被静默跳过，界面把更早的一轮当成「最近一次」——满屏绿色，实际
    那天没采全。这种错比直接报错难发现得多。

    返回 (最近一次, 断掉的轮次, 最近一次完整采集)。最后一个单独给出来，
    是因为新鲜度必须挂在完整采集上：否则一轮 2 个账户的采空就能把
    「今天没采全」判成「今天采过了」。

    目录名是 YYYYmmdd-HHMMSS，字典序即时间序，所以直接比字符串。
    """
    markers = {}
    for d in runs:
        markers[d] = read_json(d / "run-complete.json", {})
    marked = [d for d in runs if (d / "run-complete.json").is_file()]
    latest = marked[-1] if marked else runs[-1]
    unfinished = [d for d in runs if d.name > latest.name and d not in marked]
    complete = [d for d in marked if markers[d].get("complete") is True]
    return latest, unfinished, (complete[-1] if complete else None)


TIER_LABEL = {"daily": "每日完整", "hourly": "每小时额度", "slow": "6 小时账单"}


def run_scope(marker: dict) -> str:
    """这一轮采集实际覆盖了多少 —— 决定界面该报警还是该解释。

    ``complete`` 只说明「每个启用账户都试过」，不说明「读了几个」；而
    ``attempted < configured`` 有两种完全不同的原因，混在一起就会误报：

    - ``complete``：启用账户全试过。唯一算「这一天的例行做完了」的。
    - ``partial``：采集器自己记了 ``--only``，本来就是定向采集，不是故障。
    - ``tiered``：小时/慢变档跑完了自己这一档。「完整轮」只属于每日档
      （只有它读账单和桌面 App），所以这两档的 ``complete`` 恒为 false。
      拿 ``complete`` 判它们，就会每小时报一次「只试了 15/15 个账户就结束
      了」——数字自己都说着没少试，句子却在喊中断。
    - ``single``：只留下一个账户的证据、又没记 ``--only``（旧轮次或单账户
      试跑）。分不清是冒烟还是中断，所以不报警——「多久没有完整采集」
      由 freshness 单独判，同一件事不需要喊两遍。
    - ``short``：这一档自己该试的账户都没试全，这才是真的断在半路。
    """
    marker = marker or {}
    attempted = marker.get("attempted")
    configured = marker.get("configured")
    if marker.get("complete") is True:
        return "complete"
    if marker.get("only"):
        return "partial"
    tier = marker.get("tier") or "daily"
    if tier != "daily":
        # 慢变档的 configured 只数额度类账户（账单页不进那个分母），
        # 所以 0 或「比 attempted 小」都算试全了，不能当残缺。
        if not isinstance(attempted, int):
            return "tiered"
        if not isinstance(configured, int) or configured <= 0 or attempted >= configured:
            return "tiered"
        return "short"
    if isinstance(attempted, int) and isinstance(configured, int) and attempted <= 1 < configured:
        return "single"
    return "short"


def collector_running():
    """有没有一轮采集正握着我这份账本的锁（True / False / None=不确定）。

    ``launchd`` 的 state 只看得到每日那个任务；小时档和慢变档跑在另外两个
    plist 下，正在跑的时候每日任务照样显示「空闲」。于是界面会把刚开跑的
    那一轮列进「没跑完、未计入」，一小时一次假故障。
    锁是采集器自己抢的（``collector.lock``，与账本同目录），谁握着就是谁在跑，
    比问 launchd 可靠得多。
    """
    path = BILLING.with_name("collector.lock")
    if not path.is_file():
        return False
    try:
        import fcntl

        with open(path, "a+", encoding="utf-8") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False
    except OSError:
        return None


def collector_running_since():
    """占着锁的那一轮是什么时候开跑的（ISO 原文），读不到就 None。

    界面上「正在补跑」要给出起点，而起点不能拿「最近一轮目录名」顶替：
    新一轮的目录还没建出来（run_daily.sh 先等锁、再启动 collect.py），
    那个名字是上一轮的时刻——照着写就变成「这一轮从 6 小时前开始」。
    锁文件里由抢到锁的一方写了 ``<pid> <iso>``，那才是真正的起点。
    """
    path = BILLING.with_name("collector.lock")
    try:
        head = path.read_text(encoding="utf-8").strip().splitlines()[0]
    except (OSError, IndexError):
        return None
    since = head.partition(" ")[2].strip()
    return since or None


def iso_label_bj(iso):
    """ISO 时刻 → 北京钟点「12-12 01:03」。解析不了就返回 None，不编时间。"""
    try:
        return datetime.fromisoformat(str(iso)).astimezone(SHANGHAI).strftime("%m-%d %H:%M")
    except (TypeError, ValueError):
        return None


def build_collector_status() -> dict:
    """最近一次采集的可见状态：给界面显示，只读，不触发采集。"""
    import plistlib

    scratch = ROOT / "scratch" / "collect"
    runs = sorted([d for d in scratch.glob("2*-*") if d.is_dir()])
    if not runs:
        return {"ok": False, "reason": "还没有采集记录"}
    latest, unfinished, last_complete = pick_latest_run(runs)
    # 正在跑的那一轮没有 run-complete.json，天然会落进 unfinished。它不是在
    # 「上一轮没跑完」，而是「这一轮还没跑完」——除非确认没人握锁，才当残缺。
    running = collector_running()
    holes = unfinished[:-1] if (running is True and unfinished) else unfinished
    rows = read_json(latest / "extracted.json", [])
    if not isinstance(rows, list):
        rows = []
    marker = read_json(latest / "run-complete.json", {})
    if not isinstance(marker, dict):
        marker = {}
    # 「最近一次完整采集」自己的数字。残缺轮当了 latest 之后，界面上那个
    # 「1/15」会盖住「16/16」，看上去像采集坏了——所以完整轮的数要单独给。
    complete_marker = read_json(last_complete / "run-complete.json", {}) if last_complete else {}
    if not isinstance(complete_marker, dict):
        complete_marker = {}
    # 状态以落库结果为准：extracted.json 是中间产物，规则命中时根本没有 status 字段，
    # 拿它统计会把「读到了数字」误判成「未核验」。
    ledger = {}
    try:
        ledger = {
            item["id"]: item
            for item in json.loads(BILLING.read_text(encoding="utf-8")).get("items", [])
            if isinstance(item, dict) and item.get("id")
        }
    except (OSError, json.JSONDecodeError):
        pass

    evidence = read_json(latest / 'channel-results.json', {})
    if (not isinstance(evidence, dict) or not marker.get('finished_at') or
            marker.get('ledger_id') != hashlib.sha256(str(DATA.resolve()).encode()).hexdigest()):
        evidence = {}

    def balance_status(row: dict):
        # 单独核对订单或订阅时，只使用这一轮写回的对应凭证，避免拿旧余额判断同步结果。
        if row.get('payments_only') or row.get('subscription_only'):
            aid = row.get('id')
            proof = evidence.get(aid)
            if aid not in ledger or not isinstance(proof, dict):
                return '未核验'
            if row.get('payments_only') or row.get('bill_page'):
                count = proof.get('bills')
                if type(count) is not int or count <= 0:
                    return '未核验'
            if row.get('subscription_only') and proof.get('subscriptions') is not True:
                return '未核验'
            return '已核验'
        return ((ledger.get(row.get("id")) or {}).get("balance") or {}).get("status")

    verified = [r for r in rows if balance_status(r) == "已核验"]
    unverified = [r for r in rows if balance_status(r) == "未核验"]
    not_logged = [r for r in rows if balance_status(r) == "未登录"]
    try:
        learned_path = learned_rules_path()
    except Exception:
        learned_path = ROOT / "tools" / "collector" / "learned_rules.json"
    learned = {}
    try:
        learned = json.loads(learned_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    label = run_label(latest.name)
    # 「跑过」和「该跑的都跑过」不是一回事，界面必须能分开说，否则一次
    # `--only workbuddy` 的冒烟轮会被读成「采集断在半路」，天天报一个不存在
    # 的故障。四种口径见 run_scope。
    scope = run_scope(marker)
    launchd = {
        "loaded": None,
        "state": None,
        "last_exit": None,
        "next_run": None,
        "runs": None,
        "trigger": None,
        "wake_scheduled": None,
        "wake_detail": None,
    }
    # label 与 plist 路径只从 tools/labels.py 取：机器上装的是旧名字时也要认得出来。
    collect_label = launchd_labels.active_label("collect")
    plist_path = launchd_labels.plist_path("collect")
    schedule_interval = None
    if plist_path.is_file():
        try:
            data = plistlib.loads(plist_path.read_bytes())
            interval = data.get("StartCalendarInterval") or {}
            if isinstance(interval, dict) and interval:
                schedule_interval = interval
                launchd["next_run"] = f"{int(interval.get('Hour', 0)):02d}:{int(interval.get('Minute', 0)):02d}"
                launchd["schedule"] = schedule_view(interval)
        except (OSError, plistlib.InvalidFileException, ValueError):
            pass
        try:
            proc = subprocess.run(
                ["launchctl", "print", f"gui/{os.getuid()}/{collect_label}"],
                capture_output=True, text=True, timeout=5,
            )
            if proc.returncode == 0:
                launchd["loaded"] = True
                # 有日历触发器才说明「到点会自己跑」；只是 loaded 不算数。
                launchd["trigger"] = "com.apple.launchd.calendarinterval" in proc.stdout
                for line in proc.stdout.splitlines():
                    line = line.strip()
                    # 只认第一条 state：顶层是服务状态（running / not running），
                    # 后面 coalition 块里也有 "state = active"，覆盖过来就成了
                    # 一个不存在的状态名，界面上会直接显示 "active"。
                    if line.startswith("state = ") and launchd["state"] is None:
                        launchd["state"] = line.split("=", 1)[1].strip()
                    elif line.startswith("last exit code = "):
                        launchd["last_exit"] = line.split("=", 1)[1].strip()
                    elif line.startswith("runs = ") and launchd["runs"] is None:
                        raw_runs = line.split("=", 1)[1].strip()
                        if raw_runs.isdigit():
                            launchd["runs"] = int(raw_runs)
            else:
                launchd["loaded"] = False
        except (OSError, subprocess.SubprocessError):
            pass
    # 定时唤醒计划。没有它，机器睡着时 09:00 这个点根本不会被叫醒，
    # launchd 只会在下次唤醒后补跑——「按点跑」这件事就有前提了。
    # 但前提的前提是「机器会睡」：常开的台式机 sleep=0，这件事根本不成立。
    launchd["power"] = power_policy()
    try:
        pm = subprocess.run(["pmset", "-g", "sched"], capture_output=True, text=True, timeout=5)
        text = pm.stdout.strip()
        launchd["wake_scheduled"] = bool(text) and "No scheduled" not in text
        launchd["wake_detail"] = text or None
    except (OSError, subprocess.SubprocessError):
        launchd["wake_scheduled"] = None
        launchd["wake_detail"] = None
    return {
        "ok": True,
        "run_dir": latest.name,
        "run_label": label,
        # 北京口径的同一时刻。目录名是本机时区的，「多久前」是北京算的，
        # 两个钟点挨着写会让人怀疑时区算错了（见 run_label_bj 的说明）。
        "run_label_bj": run_label_bj(latest.name),
        # 最近一次「完整」采集。残缺轮可以当最近一次，但不能当新鲜度基准，
        # 否则 20:45 采了 2 个账户就能把「今天 09:00 没采全」洗成一切正常。
        "last_complete_dir": last_complete.name if last_complete else None,
        "last_complete_label": run_label(last_complete.name) if last_complete else None,
        "last_complete_label_bj": run_label_bj(last_complete.name) if last_complete else None,
        "last_complete": {
            "dir": last_complete.name,
            "label": run_label(last_complete.name),
            "accounts": complete_marker.get("accounts"),
            "verified": complete_marker.get("verified"),
            "attempted": complete_marker.get("attempted"),
            "configured": complete_marker.get("configured"),
            "finished_at": complete_marker.get("finished_at"),
        } if last_complete else None,
        # 采集期间会持续往 extracted.json 里追加，这时账户数是半成品。
        # 不标出来的话，一天里那几分钟会误报成「5 项待补」。
        "in_progress": running is True or launchd.get("state") == "running",
        "running": running,
        # 正在跑的那一轮的起点。没有它，界面只能说「正在跑」，用户没法判断是不是
        # 自己刚点的那一次；也绝不能用 run_label 顶替（那是上一轮目录的时刻）。
        "running_since": collector_running_since() if running is True else None,
        "running_since_bj": iso_label_bj(collector_running_since()) if running is True else None,
        "accounts": len(rows),
        "verified": len(verified),
        "unverified": len(unverified),
        "not_logged": len(not_logged),
        "verified_ids": [r.get("id") for r in verified],
        "unverified_ids": [r.get("id") for r in unverified],
        "not_logged_ids": [r.get("id") for r in not_logged],
        "used_agent": (latest / "_llm.session.txt").is_file() or (latest / "_prompt.txt").is_file(),
        "rule_only": not ((latest / "_llm.session.txt").is_file()),
        "learned_rules": len(learned),
        # 所有账号是否都在正常采集——这是唯一能回答「覆盖率」的数，
        # 其余指标只说明流程跑完了。
        "coverage": coverage_summary(ledger),
        # 「跑完了」和「采全了」是两件事：complete 只表示每个启用的账户都试过，
        # 不代表每个都读到了余额（登录态过期的账户照样会被试、然后降级成未核验）。
        "complete": marker.get("complete"),
        "attempted": marker.get("attempted"),
        "configured": marker.get("configured"),
        # 这一轮属于哪一档（daily / hourly / slow）。界面对三档的口径不同：
        # 只有每日档才有「完整 / 残缺」之分。
        "tier": marker.get("tier") or "daily",
        "tier_label": TIER_LABEL.get(marker.get("tier") or "daily", "分档"),
        # 只在 --only 时出现。界面要靠它区分「冒烟测试」和「真跑了一半就断」。
        "only": marker.get("only"),
        "scope": scope,
        "finished_at": marker.get("finished_at"),
        # 最近一轮之后没有完成标记的目录：要么正在跑，要么中途断了。
        # 不能像以前那样按条目数把它们当噪音丢掉。
        "unfinished": [
            {"run_dir": d.name, "accounts": len(read_json(d / "extracted.json", []) or [])}
            for d in holes[-5:]
        ],
        "launchd": launchd,
        # 基准取「最近一次完整采集」，和 run_daily.sh 的守门口径保持一致：
        # 两边都只认 complete=true，才不会出现「界面说新鲜、守门却在补采」。
        "freshness": collector_freshness((last_complete or latest).name, schedule_interval),
        "freshness_basis_dir": (last_complete or latest).name,
    }


def coverage_summary(ledger):
    """启用账户里，当前有多少个真的读到了余额。

    「都试过了」和「都读到了」是两件事：16 个账户全打开过页面，其中 4 个停在
    登录页——那不算采全。这个数才是「所有账号是否都在正常采集」的答案，
    其余指标（attempted/configured）只说明流程跑完了。
    """
    try:
        cfg = load_accounts_config()
    except (OSError, json.JSONDecodeError):
        return {"total": None, "verified": None, "pending": []}
    enabled = [
        (a["id"], a.get("name") or a["id"])
        for k in ("web", "desktop", "cli")
        for a in (cfg.get(k) or [])
        if a.get("enabled", True) and a.get("id")
    ]
    verified, pending = [], []
    for aid, name in enabled:
        bal = (ledger.get(aid) or {}).get("balance") or {}
        status = bal.get("status")
        if status == "已核验":
            verified.append(aid)
        elif status != "不适用":  # 「不适用」= 订阅制账户，本来就没有余额，不计入待办
            pending.append({"id": aid, "name": name, "status": status, "note": bal.get("note")})
    return {"total": len(enabled), "verified": len(verified), "pending": pending}


SPEND_JUMP_RATIO = 0.25  # 相邻两点「向上」变动超过这个比例，视为口径变化（充值 / 回满 / 抓错字段），切断序列
SPEND_COLLAPSE_RATIO = 0.15  # 跌到原来的 15% 以下，基本是读到了另一个字段，同样切断
SPEND_MIN_POINTS = 2


def _spend_points(scratch: Path):
    """把每轮采集的余额摊成「账户 -> [(时间, 值, 单位)]」。

    余额不是一条单调下降的线：订阅账户每月回满、按量账户会充值、早期规则也抓错过
    数字（WorkBuddy 从 734 跳到 9,398 就是抓到别的字段）。直接首尾相减会得出假的
    消耗量，所以这里只负责摊平，断点判定交给 build_spend_series。
    """
    per: dict[str, list] = {}
    runs = 0
    # 登录后的首次写回在 probe 中。仅并入当前账本已成功写回的额度，避免混入试读、账单或其他账本。
    ledger_id = hashlib.sha256(str(DATA.resolve()).encode()).hexdigest()
    probe = scratch.parent / 'probe'
    folders = [f for base in (scratch, probe) for f in base.glob('2*-*') if f.is_dir()]
    for folder in sorted(folders, key=lambda f: f.name):
        marker = read_json(folder / 'run-complete.json', {})
        if not isinstance(marker, dict):
            continue
        channels = None
        if folder.parent == probe or 'ledger_id' in marker:
            if marker.get('ledger_id') != ledger_id or not marker.get('finished_at'):
                continue
            channels = read_json(folder / 'channel-results.json', None)
            if not isinstance(channels, dict):
                continue
        target = folder / "extracted.json"
        if not target.is_file():
            continue
        try:
            rows = read_json(target, None)
        except ValueError:
            continue
        if not isinstance(rows, list) or not rows:
            continue
        try:
            stamp = datetime.strptime(folder.name, "%Y%m%d-%H%M%S").astimezone()
            if channels is not None:
                stamp = datetime.fromisoformat(str(marker['finished_at']).replace('Z', '+00:00')).astimezone()
        except ValueError:
            continue
        counted = False
        for row in rows:
            if not isinstance(row, dict):
                continue
            account = row.get("id")
            value = row.get("value")
            if not isinstance(account, str) or not account or isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            if channels is not None:
                proof = channels.get(account)
                if not isinstance(proof, dict) or not any(proof.get(ch) is True for ch in ('web', 'cli', 'desktop')):
                    continue
            unit = row.get("unit") or ""
            # Antigravity 早期把「5 小时池」当主口径写进了 value，但同一行的 quote 里
            # 就带着周池数字（gemini-weekly=89%）。周额度才是有意义的那个，所以这里
            # 直接从证据重算，而不是沿用当时的判断——否则曲线会在规则修正处
            # 留下一个「0.8% 突然跳到 100%」的假断崖。
            weekly = re.search(r"gemini-weekly=([\d.]+)%", str(row.get("quote") or ""))
            if weekly:
                value = float(weekly.group(1))
                unit = "百分比"
            # 剩余百分比只可能落在 0–100。若把「按需钱包 -$2.50」这类美元余额当成百分比抽出来，
            # 留在序列里就是先贴底、再跳到 50% 的假曲线。越界的采样点整条丢掉，不猜它是什么。
            if "百分比" in unit and not 0 <= float(value) <= 100:
                continue
            per.setdefault(account, []).append((stamp, float(value), unit))
            if not counted:
                runs += 1
                counted = True
    # 补录点：早期规则读错字段的账户（Grok Bot 读的是「额外用量」美元钱包），
    # 历史证据文本里其实一直印着「每周用量：N% 已用」。tools/reparse_weekly_usage.py
    # 已按正确口径把历史重读了一遍，落成一个小 JSON——同一份证据的另一种读法，
    # 不是估算、也不是新采集。不合并的话，Grok 的曲线会因为口径切换只剩一个点。
    reparse = read_json(ROOT / "scratch" / "collect" / "_reparse" / "weekly_usage.json", None)
    if isinstance(reparse, dict):
        units = reparse.get("units") or {}
        for account, points in (reparse.get("series") or {}).items():
            unit = units.get(account) or "百分比"
            for pt in points or []:
                try:
                    when = datetime.fromisoformat(str(pt[0]))
                    value = float(pt[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if "百分比" in unit and not 0 <= value <= 100:
                    continue
                per.setdefault(account, []).append((when, value, unit))
    return per, runs


def _is_spend_break(prev, nxt) -> bool:
    """相邻两次采样算不算「口径断裂」，而不是真的消耗。

    百分比账户要单独看：相对比例对它没有意义（剩 50% 掉到剩 28% 是 -44%，
    但那只是正常用掉 22 个百分点）。剩余百分比只有「回满」会向上跳，所以只把
    向上跳当断点；向下掉都是真的在用，不该被切断。

    积分 / 货币 / 流量同理：往下掉是消耗，往上跳才是充值、套餐回满或抓到了别的
    字段。原来对任何方向都用「变动超过 25%」判断裂，WorkBuddy 这种一天用掉四成
    积分的账户每次采样都被判成断点，最后只剩一个点，趋势图永远是「等待第 2 次采集」。
    现在只把「向上跳」和「几乎归零的暴跌」当断点。
    """
    unit = nxt[2] or ""
    if "百分比" in unit:
        return nxt[1] > prev[1] + 5
    if prev[1] > 0 and nxt[1] <= prev[1] * SPEND_COLLAPSE_RATIO:
        return True
    base = max(abs(prev[1]), 1.0)
    return (nxt[1] - prev[1]) / base > SPEND_JUMP_RATIO


# ---- 手动触发采集 ----------------------------------------------------------
# 定时采集一天只有一次，白天用掉的额度得等到下一轮才反映。页面上的「立即采集」
# 走这条通道：起一个后台进程跑完整一轮（约 4 分钟），前端轮询状态直到结束。
#
# 为什么必须经 /bin/bash 起：macOS 的 TCC 下，直接由 launchd 拉起的 python3
# 读不到配置的数据目录里的账本，而 /bin/bash 已经拿到完全磁盘访问权限，经它转手的
# 子进程才继承得到。run_daily.sh 的注释里记过同一件事。
COLLECT_LOCK = threading.Lock()
COLLECT_LOG = ROOT / "scratch" / "collect-manual.log"
# 手动采集只跑规则，不调模型兜底（--no-llm）：
# 兜底那条链的单次超时是 30 分钟，页面命中不到规则时（比如某个站要重新登录），
# 点一下按钮就得等半小时——那不是「立即采集」，是「挂起」。
# 兜底的价值是学新规则，交给每天那一轮定时采集去做就够了；手动要的是「现在多少」。
COLLECT_TIMEOUT = 10 * 60
COLLECT_STATE: dict = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "ok": None,
    "exit_code": None,
    "tail": "",
    "verified_at": None,
    "timed_out": False,
    "adopted": False,
}


def _lock_owner() -> dict | None:
    """账本边上有没有另一轮采集正在跑。返回占锁者的 pid 与开始时间。

    为什么不能只信 COLLECT_STATE：那个 dict 活在服务进程里，服务一重启就清空。
    而采集进程是 start_new_session 出来的，服务死了它照样跑完、照样写账本。
    这中间页面看到的是「立即采集」，点下去拿到 already running，紧接着轮询到
    running=False，于是当场宣布「已更新」——账本其实还在被另一个进程改写。

    为什么不直接 flock 试探：那会和真正要跑的采集抢锁，恰好撞上定时任务时
    会让它 [skip] 掉一整轮。改成读锁文件里的 pid + 查进程是不是 collect.py：
    不改动锁，也不会把「pid 被复用」当成「还在跑」。
    """
    path = BILLING.with_name("collector.lock")
    try:
        first = path.read_text(encoding="utf-8").strip().splitlines()[0]
    except (OSError, IndexError):
        return None
    pid_s, _, since = first.partition(" ")
    if not pid_s.strip().isdigit():
        return None
    pid = int(pid_s.strip())
    try:
        os.kill(pid, 0)  # 只探活，不发信号
    except OSError:
        return None
    try:
        cmd = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=3,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if "collect.py" not in cmd:
        return None  # pid 被别的进程复用了，锁文件是旧的
    return {"pid": pid, "since": since.strip() or None}


def _as_dt(text):
    try:
        return datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None


def _aware_dt(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.astimezone()
    return value


def _units_match(left, right):
    if not left or not right:
        return True
    if left == right:
        return True
    return "百分" in str(left) and "百分" in str(right)


def _live_ledger_point(meta, unit_now):
    # Verified ledger balance with as_of, for a weekly reset written without a collect.
    bal = (meta or {}).get("balance") or {}
    if bal.get("status") != "已核验":
        return None
    raw = bal.get("value")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    value = float(raw)
    unit = bal.get("unit") or unit_now or ""
    if not _units_match(unit, unit_now):
        return None
    stamp = None
    for key in (
        bal.get("as_of"),
        bal.get("verified_at"),
        (meta or {}).get("as_of"),
        (meta or {}).get("verified_at"),
    ):
        stamp = _aware_dt(_as_dt(key))
        if stamp is not None:
            break
    if stamp is None:
        return None
    return (stamp, value, unit_now or unit)


def _merge_live_point(dedup, meta, unit_now):
    # Append a newer verified ledger point. Do not invent midpoints.
    # 9 -> 99.9 is a weekly refill; existing break logic isolates the new point.
    live = _live_ledger_point(meta, unit_now)
    if not live or not dedup:
        return dedup
    stamp, value, unit = live
    last_t, last_v, last_u = dedup[-1]
    last_t = _aware_dt(last_t)
    if last_t is None:
        return dedup
    if int(stamp.timestamp()) // 60 == int(last_t.timestamp()) // 60:
        if value != last_v:
            dedup[-1] = (stamp, value, unit)
        return dedup
    if stamp <= last_t or value == last_v:
        return dedup
    dedup.append((stamp, value, unit))
    return dedup


def collect_status() -> dict:
    with COLLECT_LOCK:
        state = dict(COLLECT_STATE)
    # 只有「本进程起的、进程还在」才能直接信状态。接续跟踪的那种得回头看锁：
    # 它没有 watcher 线程，收尾只能靠下一次问状态时现算。
    if state["running"] and not state.get("adopted"):
        return state
    owner = _lock_owner()
    if owner:
        # 有一轮在跑，但不是本进程起的：接续跟踪，别让页面以为可以再点一次。
        adopted = {
            "running": True,
            "started_at": owner["since"] or state["started_at"],
            "finished_at": None,
            "ok": None,
            "exit_code": None,
            "timed_out": False,
            "adopted": True,
            "tail": "这一轮不是从页面发起的（定时任务，或服务重启前就开始的那次），跑完账本会自己更新。",
        }
        with COLLECT_LOCK:
            COLLECT_STATE.update(adopted)
        return dict(adopted)
    if state.get("adopted"):
        # 接续跟踪的那一轮结束了。没有退出码可看，只能问账本：
        # verified_at 比这一轮的开始时间新，才算它真的写进去了。
        verified = (read_json(BILLING, {}) or {}).get("verified_at")
        began, done = _as_dt(state.get("started_at")), _as_dt(verified)
        ok = bool(done and (began is None or done >= began))
        settled = {
            "running": False,
            "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "ok": ok,
            "exit_code": None,
            "adopted": False,
            "timed_out": False,
            "verified_at": verified,
            "tail": f"账本已更新到 {(verified or '未知')}。" if ok else "这一轮跑完了，但账本没有更新，看采集日志。",
        }
        with COLLECT_LOCK:
            COLLECT_STATE.update(settled)
        return dict(settled)
    return state


def _watch_collect(proc) -> None:
    """等子进程结束，把退出码和日志尾巴记进状态——前端靠这个决定何时重读账本。

    外加一道看门狗：单个站点的页面卡住（弹了验证码、窗口没渲染出来）会让整轮挂住，
    点按钮的人不该被一个看不见的进程悬在半空。超时就收掉，标记成失败。
    """
    timed_out = False
    try:
        code = proc.wait(timeout=COLLECT_TIMEOUT)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.terminate()
        try:
            code = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait()
    tail = ""
    try:
        lines = COLLECT_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = "\n".join(lines[-8:])
    except OSError:
        pass
    verified = (read_json(BILLING, {}) or {}).get("verified_at")
    with COLLECT_LOCK:
        COLLECT_STATE.update(
            {
                "running": False,
                "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "ok": code == 0 and not timed_out,
                "exit_code": code,
                "tail": (f"超过 {COLLECT_TIMEOUT // 60} 分钟未完成，已中止。\n" + tail) if timed_out else tail,
                "timed_out": timed_out,
                "verified_at": verified,
                "adopted": False,
            }
        )
    # 采集一结束就重算一次体检。体检结果有 5 分钟缓存，不主动刷新的话，
    # 「采集登录态」会在跑完之后继续挂着「采集过期 / 正在补跑」几分钟——
    # 用户点了跑一轮、看着它跑完了，面板却还在说没跑，这就是最典型的误解来源。
    try:
        import ops_sentinel

        threading.Thread(
            target=lambda: ops_sentinel.cycle(force_checks=True),
            name="ops-refresh-after-collect",
            daemon=True,
        ).start()
    except Exception as exc:  # noqa: BLE001 - 体检刷不动不该影响采集结果
        print(f"[ops] 采集结束后重算体检失败：{exc}", flush=True)


def start_collect() -> dict:
    """起一轮强制采集。已经在跑就直接返回当前状态，不排第二个进程。"""
    # 先问 collect_status：它连「定时任务正占着账本」也算进去。少了这一步，
    # 页面会在定时采集跑到一半时再起一个——那个进程抢锁失败直接 [skip]，
    # 退出码却是 0，于是页面报「已更新」，而账本其实还没被写。
    busy = collect_status()
    if busy["running"]:
        return {"started": False, "reason": "already running", "status": busy}
    with COLLECT_LOCK:
        if COLLECT_STATE["running"]:
            return {"started": False, "reason": "already running", "status": dict(COLLECT_STATE)}
        COLLECT_LOG.parent.mkdir(parents=True, exist_ok=True)
        try:
            stream = COLLECT_LOG.open("w", encoding="utf-8")
        except OSError as exc:
            return {"started": False, "reason": f"日志打不开：{exc}", "status": dict(COLLECT_STATE)}
        # 先把状态置为运行中再拉进程：否则两次点击之间有空档，会开出两个采集器
        # 同时写账本（后面那个的备份会盖掉前面那个的结果）。
        COLLECT_STATE.update(
            {
                "running": True,
                "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "finished_at": None,
                "ok": None,
                "exit_code": None,
                "tail": "正在启动采集…",
                "verified_at": None,
                "timed_out": False,
                "adopted": False,
            }
        )
        try:
            proc = subprocess.Popen(
                ["/bin/bash", str(ROOT / "tools" / "collector" / "run_daily.sh"), "--force", "--no-llm"],
                cwd=str(ROOT),
                stdout=stream,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
            )
        except Exception as exc:  # noqa: BLE001 - 起不来就把原因还给页面
            COLLECT_STATE.update({"running": False, "ok": False, "tail": f"启动失败：{exc}"})
            return {"started": False, "reason": str(exc), "status": dict(COLLECT_STATE)}
        finally:
            stream.close()
    threading.Thread(target=_watch_collect, args=(proc,), daemon=True).start()
    return {"started": True, "status": collect_status()}


def _example_spend_points(data_dir: Path):
    """仓库示例账本自带的演示采集序列。

    真实采集落在 scratch/collect（gitignore），第一次克隆仓库、还没跑过采集时
    那是空的，额度趋势图会整片「等待历史采集」。示例账本既然已经是演示数字，
    就把同样标明为示例的时间序列放在 data/spend-history.json，仅在本机还没有
    任何采集轮次时使用。有真实采集时绝不混入，避免把演示曲线画进私人账本。
    """
    payload = read_json(Path(data_dir) / "spend-history.json", None)
    if not isinstance(payload, dict):
        return {}, 0
    points = payload.get("points")
    if not isinstance(points, dict):
        return {}, 0
    per: dict[str, list] = {}
    stamps: set = set()
    for account, rows in points.items():
        if not account or not isinstance(rows, list):
            continue
        for pt in rows:
            if not isinstance(pt, (list, tuple)) or len(pt) < 2:
                continue
            try:
                when = datetime.fromisoformat(str(pt[0]))
                value = float(pt[1])
            except (TypeError, ValueError, IndexError):
                continue
            unit = str(pt[2]) if len(pt) > 2 and pt[2] is not None else ""
            if ("百分比" in unit or unit == "%") and not 0 <= value <= 100:
                continue
            if unit == "%":
                unit = "百分比"
            per.setdefault(str(account), []).append((when, value, unit))
            if when.tzinfo is not None:
                stamps.add(when.replace(second=0, microsecond=0))
            else:
                stamps.add(when)
    if not per:
        return {}, 0
    declared = payload.get("runs")
    runs = declared if isinstance(declared, int) and declared > 0 else len(stamps)
    return per, runs



RUNWAY_WINDOW_HOURS = 7 * 24
# 一小时的样本已经能看出「这个额度在被快速吃掉」，硬卡 6 小时只会把最新开的账户
# 一律写成「不会用完」——事实相反。真正的门槛是「至少两个点、跨度大于 0」。
RUNWAY_MIN_HOURS = 1.0
# 跨度到这么长才算「稳」：短于此的速度照算，但只当参考，不上红标、不进待办。
RUNWAY_SOLID_HOURS = 6.0


def spend_runway(points, now=None) -> dict:
    """按最近 7 天的消耗速度，算这个额度还能撑多久。

    points 是同一口径、同一段（没有回满/充值断点）的 [(datetime, value), ...]，按时间升序。
    返回：
      rate_per_day  每天变化量（负数=在消耗）；样本不足 1 小时为 None
      days_left     按这个速度几天到 0；不在消耗时为 None；已经是 0 时为 0
      empty_at      预计用完的时刻（ISO）
      basis_hours   速度是用多长一段样本算的
      confidence    low = 跨度不足 RUNWAY_SOLID_HOURS，速度只当参考；ok = 可以当真
      reason        为什么给不出/给出速度：ok｜flat（基本没在用）｜short（样本太短）｜
                    empty（一直是 0）｜none（没有采样点）。界面靠它区分「用不完」和
                    「还不知道」，这两件事写成同一句话就是在骗人。

    只看最近 7 天：一个月前的用法和现在没关系。速度用首尾差而不是逐点平均——
    采样间隔不均匀（小时级 + 每日一轮），逐点平均会被密集的那几个小时主导。
    """
    pts = [(t, float(v)) for t, v in points if v is not None]
    out = {"rate_per_day": None, "days_left": None, "empty_at": None, "basis_hours": 0,
           "empty": False, "confidence": "low", "reason": "none"}
    if not pts:
        return out
    last_t, last_v = pts[-1]
    if last_v <= 0:
        # 一直是 0（MiniMax 没开 Key、B 站大积分没攒）和「刚用完」是两回事：
        # 前者不该进「已用完」的红色待办。只有窗口里出现过正数才算用完。
        cutoff0 = last_t - timedelta(hours=RUNWAY_WINDOW_HOURS)
        had = any(v > 0 for t, v in pts if t >= cutoff0)
        out.update(days_left=0 if had else None, empty=not had, rate_per_day=None,
                   reason="ok" if had else "empty", confidence="ok" if had else "low")
        return out
    cutoff = last_t - timedelta(hours=RUNWAY_WINDOW_HOURS)
    window = [p for p in pts if p[0] >= cutoff]
    head_t, head_v = window[0]
    hours = (last_t - head_t).total_seconds() / 3600
    out["basis_hours"] = round(hours, 1)
    if hours < RUNWAY_MIN_HOURS:
        out["reason"] = "short"
        return out
    out["confidence"] = "ok" if hours >= RUNWAY_SOLID_HOURS else "low"
    rate = (last_v - head_v) / hours * 24
    out["rate_per_day"] = round(rate, 2)
    # 每天掉得不到余额的 0.1%，等于没在用：给个「几千天」只是噪音
    if rate >= -max(abs(last_v) * 0.001, 1e-9):
        out["reason"] = "flat"
        return out
    days = last_v / -rate
    out["days_left"] = round(days, 1)
    out["empty_at"] = (last_t + timedelta(days=days)).isoformat(timespec="minutes")
    out["reason"] = "ok"
    return out


def build_spend_series(ledger=None) -> dict:
    """余额时间序列 + 可比区间净变化。

    窗口只有一天多（采集从 11-21 早上开始），所以这里给的是「可核对的变化」，
    不是「花销」。花销需要订阅价格，账本里没有这个字段——缺就写缺，不拿
    余额下跌冒充花了多少钱。
    """
    ledger = ledger or {}
    example = False
    per, runs = _spend_points(ROOT / "scratch" / "collect")
    if runs == 0:
        example_per, example_runs = _example_spend_points(DATA)
        if example_runs:
            per, runs = example_per, example_runs
            example = True
    series = []
    for account, points in per.items():
        # 账本里 hidden 的账户（例如已停采的 Google Gemini）不再进趋势。
        # 采集目录是历史证据，scratch 里当然还有它的采样点；但页面不该再算它。
        meta = ledger.get(account) or {}
        if meta.get("hidden"):
            continue
        points.sort(key=lambda x: x[0])
        # 同一账户可能被抽成过不同口径：例如先抽到「按需钱包 -$2.50」（美元），
        # 后面才改成周额度百分比。两个量不同量纲，落在同一条曲线上就是先贴底、
        # 再跳到 50% 的假折线。只保留与最新一次口径相同的采样点。
        unit_now = points[-1][2]
        points = [p for p in points if p[2] == unit_now]
        dedup: list = []
        for stamp, value, unit in points:
            if dedup and int(stamp.timestamp()) // 60 == int(dedup[-1][0].timestamp()) // 60:
                dedup[-1] = (stamp, value, unit)
            else:
                dedup.append((stamp, value, unit))
        dedup = _merge_live_point(dedup, meta, unit_now)
        if len(dedup) < SPEND_MIN_POINTS:
            continue
        segments: list[list] = []
        current = [dedup[0]]
        jumps = 0
        for prev, nxt in zip(dedup, dedup[1:]):
            if _is_spend_break(prev, nxt):
                jumps += 1
                segments.append(current)
                current = [nxt]
            else:
                current.append(nxt)
        segments.append(current)
        # 只认最近一段：跨断点的差额没有意义。前面几段只用来数断点次数。
        head, tail = segments[-1][0], segments[-1][-1]
        hours = round((tail[0] - head[0]).total_seconds() / 3600, 2)
        delta = round(tail[1] - head[1], 2)
        series.append(
            {
                "id": account,
                "name": meta.get("name") or account,
                "unit": tail[2],
                # 只画最近一段。跨断点的那一截（周额度回满、钱包充值、规则改口径）
                # 连起来就是一根直上直下的线，而底部「窗口 -22%」只算最近一段——
                # 图和数字各说各话，用户没法判断到底掉了多少。断点要么切断，要么不画。
                "points": [[t.isoformat(timespec="minutes"), v] for t, v, _ in segments[-1]],
                "delta": delta,
                "hours": hours,
                "per_day": round(delta / hours * 24, 2) if hours > 0 else None,
                "comparable": len(segments[-1]) >= SPEND_MIN_POINTS and hours > 0,
                "jumps": jumps,
                "runway": spend_runway([(t, v) for t, v, _ in segments[-1]]),
            }
        )
    stamps = [p[0] for pts in per.values() for p in pts]
    series.sort(key=lambda s: (not s["comparable"], s["per_day"] if s["per_day"] is not None else 0))
    priced = [b.get("name") or b.get("id") for b in ledger.values() if b.get("paying") is True]
    return {
        "ok": bool(series),
        "runs": runs,
        "example": example,
        "window": {
            "from": min(stamps).isoformat(timespec="minutes") if stamps else None,
            "to": max(stamps).isoformat(timespec="minutes") if stamps else None,
            "hours": round((max(stamps) - min(stamps)).total_seconds() / 3600, 1) if stamps else 0,
        },
        "series": series,
        "cost": {
            "available": False,
            "reason": "账本里没有任何订阅价格或账单金额字段，算不出花销曲线。余额下降不等于花销——有的额度是套餐内含、月底回满的。",
            "needs": [
                "每个付费账户的套餐价格与计费周期（月付/年付）",
                "或账单邮件、银行流水的月度支出记录",
            ],
            "unpriced_accounts": priced,
        },
    }


def build_meta() -> dict:
    state = data_state()
    files = [file_meta(name) for name in DATA_FILES]
    issues = []
    skipped = None
    if not state["ok"]:
        # 数据目录不可用时不要假装校验通过：明确说没校验。
        skipped = state.get("reason") or "数据目录不可用，未执行校验"
    else:
        try:
            tools = str(ROOT / "tools")
            if tools not in sys.path:
                sys.path.insert(0, tools)
            from validate_data import validate_all

            issues = [issue.as_dict() for issue in validate_all(DATA)]
        except Exception as exc:  # 校验器本身出错也要让界面看见，而不是静默通过
            issues = [{"file": "validate_data.py", "field": "$", "message": f"校验器运行失败：{exc}", "level": "error"}]
    errors = [issue for issue in issues if issue.get("level") != "warning"]
    canonical = {"matches": False}
    try:
        snapshot_bytes = SNAPSHOT.read_bytes()
        current = hashlib.sha256(snapshot_bytes).hexdigest()
        built = json.loads((DATA / "canonical.json").read_text(encoding="utf-8")).get("raw_snapshot_sha256")
        canonical = {"snapshot_sha256": built, "current": current, "matches": built == current}
    except (OSError, json.JSONDecodeError) as exc:
        canonical["error"] = str(exc)
    return {
        "generated_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        "data_source": state,
        "settings": public_settings(),
        "files": files,
        "canonical": canonical,
        "validation": {"ok": not errors and not skipped, "error_count": len(errors), "skipped": skipped, "issues": issues},
    }


def request_key(row: dict) -> tuple:
    req_type = row.get("type")
    if req_type == "change_default":
        return (req_type, row.get("route_id") or row.get("route_name"))
    if req_type == "compare":
        return (req_type, row.get("model_name") or row.get("note"))
    return (req_type, row.get("model_id") or row.get("model_name"))


COSTS_FILE = config_file("monthly-costs.json")


def costs_path() -> Path:
    """页面在演示仓库账本上时，实付价也读仓库自带的那份。

    12-06 发现的问题：示例账本加了「数字均为演示」的横幅，截图里的
    本月消费和年费却是本机 `~/.config/tokenbook/monthly-costs.json` 算出来的
    真钱——横幅盖不住数字。所以演示模式下连录入价一起换成仓库里的演示值：
    截图可复现，clone 下来看到的也一致，且与本人实际支出无关。
    """
    if is_repo_data(DATA):
        return DATA / "monthly-costs.json"
    return COSTS_FILE

# 汇率默认值。写死一个数就意味着它会过时，所以只当「没手动填过」时的起点：
# 2026-11-28 银行现汇价 6.64–6.67（建行 6.6426/6.6773，北京银行 6.6397/6.6695），
# 取中间偏整的 6.65。真实数值以文件里保存的为准，界面上可随时改。
USD_CNY_DEFAULT = 6.65

# 进程启动时刻。用来判断「代码已经改过、但服务还跑着旧代码」——见 code_staleness()。
SERVER_BOOT = time.time()


def clean_cost_item(value) -> dict | None:
    """一条本地录入价格。amount 是周期原价：yearly=年费，monthly=月费。"""
    if not isinstance(value, dict):
        return None
    try:
        amount = float(value.get("amount", 0))
    except (TypeError, ValueError):
        return None
    if amount <= 0:
        return None
    currency = "USD" if str(value.get("currency") or "").upper() == "USD" else "CNY"
    cycle = str(value.get("cycle") or "monthly").strip().lower()
    if cycle not in {"yearly", "monthly"}:
        cycle = "monthly"
    row = {"amount": round(amount, 2), "currency": currency, "cycle": cycle}
    start = str(value.get('start_month') or '')
    if re.fullmatch(r'[1-9][0-9]{3}-(0[1-9]|1[0-2])', start) and start <= datetime.now(SHANGHAI).strftime('%Y-%m'):
        row['start_month'] = start
    source = str(value.get("source") or "").strip()
    if source and len(source) <= 80:
        row["source"] = source
    return row


def clean_cost_items(raw) -> dict:
    """只接受正数价格；空值/0 表示未录入，不能当成免费订阅。缺 cycle 时按 monthly。"""
    items = raw if isinstance(raw, dict) else {}
    clean = {}
    for key, value in items.items():
        row = clean_cost_item(value)
        if row:
            clean[str(key)] = row
    return clean


def cost_total_cny(items: dict, usd_to_cny: float) -> float:
    """摊销月成本：年付按 12 个月摊，月付按原额。避免把年费整笔写进当月快照。"""
    total = 0.0
    for row in items.values():
        amount = float(row["amount"])
        if row.get("cycle") == "yearly":
            amount = amount / 12.0
        if row.get("currency") == "USD":
            amount *= float(usd_to_cny)
        total += amount
    return round(total, 2)


def code_staleness() -> dict:
    """进程起来之后 server.py 又被改过吗？

    launchd 常驻服务不会自己重载代码。改了常量却忘了 kickstart，接口会一直
    返回旧值，而前端看起来「界面没改」——汇率 7.25 那次就是这个原因，
    排查了半天以为是缓存。现在让接口自己说出来。
    """
    mtime = _newest_code_mtime()
    if not mtime:
        return {"stale": False}
    return {
        "stale": mtime > SERVER_BOOT + 1.0,
        "auto_reload_blocked": _auto_reload_state["blocked"] or None,
        "booted_at": datetime.fromtimestamp(SERVER_BOOT, SHANGHAI).isoformat(timespec="seconds"),
        "code_mtime": datetime.fromtimestamp(mtime, SHANGHAI).isoformat(timespec="seconds"),
    }


def _code_files():
    """服务进程实际加载的代码：server.py 与 tools/ 下的模块（采集器另起进程，不算）。"""
    files = [Path(__file__)]
    files += sorted((ROOT / "tools").glob("*.py"))
    return files


def _newest_code_mtime() -> float:
    newest = 0.0
    for f in _code_files():
        try:
            newest = max(newest, f.stat().st_mtime)
        except OSError:
            continue
    return newest


def _code_compiles() -> tuple[bool, str]:
    """换代码前先确认新代码能编译：写坏了就继续跑旧的，别把服务重启成一个起不来的进程。"""
    import py_compile
    for f in _code_files():
        try:
            py_compile.compile(str(f), doraise=True, cfile=os.devnull)
        except py_compile.PyCompileError as exc:
            return False, f"{f.name}: {str(exc.msg)[:200]}"
        except OSError:
            continue
    return True, ""


AUTO_RELOAD_SETTLE_SECONDS = 45     # 最后一次改动后静置这么久才换，免得改到一半就重启
AUTO_RELOAD_CHECK_SECONDS = 20
_auto_reload_state = {"blocked": ""}


def start_auto_reload(label: str) -> bool:
    """代码改了就自己换成新进程——不用再记得跑 tools/restart.sh。

    只在 launchd 托管时生效（KeepAlive 会立刻拉起新进程）；手动 python3 server.py
    跑的时候不动，免得开发时进程自己消失。新代码编译不过就不换，页面上照样提示「旧版本」。
    """
    if os.environ.get("MM_AUTO_RELOAD", "1") == "0":
        return False
    if os.environ.get("XPC_SERVICE_NAME") != label:
        return False

    def loop():
        while True:
            time.sleep(AUTO_RELOAD_CHECK_SECONDS)
            newest = _newest_code_mtime()
            if newest <= SERVER_BOOT + 1.0:
                continue
            if time.time() - newest < AUTO_RELOAD_SETTLE_SECONDS:
                continue
            # 评估在跑的时候不换进程：一次 run 要连续调几十次模型，
            # 中途 os._exit 会把这一批打断成半截数据。等它跑完再说。
            if evals.run_active():
                _auto_reload_state["blocked"] = "评估正在跑，跑完再重载"
                continue
            ok, why = _code_compiles()
            if not ok:
                _auto_reload_state["blocked"] = why
                continue
            print(f"代码已更新（{datetime.fromtimestamp(newest, SHANGHAI):%m-%d %H:%M:%S}），换成新进程。", flush=True)
            os._exit(0)  # KeepAlive 会在 ThrottleInterval 后拉起新进程

    threading.Thread(target=loop, name="auto-reload", daemon=True).start()
    return True


CLAIMS_FILE = config_file("claims.json")
CLAIM_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
CLAIM_LOG_KEEP = 200
# 领取是「读整份 → 改一条 → 写整份」。ThreadingHTTPServer 会并发处理请求，
# 两个请求同时读到旧值，后写的那个就把前一个的记录整条盖掉——所以整段要串行。
CLAIMS_LOCK = threading.Lock()


def load_claims() -> dict:
    """今天的羊毛领了没有。

    只存「最近一次领取」，翻篇由前端按厂商钟点算：云端算出一个 due/done 会
    把时区问题藏进服务端，改一次钟点要动两边。这里只记事实——
    「谁、什么时候、以什么方式、成没成、证据是什么」。
    """
    empty = {"ok": True, "items": {}, "log": []}
    if not CLAIMS_FILE.is_file():
        return empty
    try:
        raw = json.loads(CLAIMS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(raw, dict):
        return empty
    items = {}
    for key, value in (raw.get("items") or {}).items():
        if not isinstance(key, str) or not CLAIM_ID_RE.match(key) or not isinstance(value, dict):
            continue
        at = str(value.get("at") or "")
        if not at:
            continue
        by = "auto" if value.get("by") == "auto" else "manual"
        items[key] = {
            "at": at,
            "by": by,
            "ok": value.get("ok") is not False,
            "note": str(value.get("note") or "")[:200],
        }
    log = []
    for row in raw.get("log") or []:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("id") or "")
        if not CLAIM_ID_RE.match(cid):
            continue
        log.append({
            "id": cid,
            "at": str(row.get("at") or ""),
            "by": "auto" if row.get("by") == "auto" else "manual",
            "ok": row.get("ok") is not False,
        })
    return {"ok": True, "items": items, "log": log[-CLAIM_LOG_KEEP:]}


def _write_claims(state: dict) -> None:
    CLAIMS_FILE.parent.mkdir(parents=True, exist_ok=True)
    out = {"updated_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"), **state}
    # 临时文件名带上线程号：两个请求同时写同一个 claims.tmp 时，先写完的把
    # 文件 replace 走，后一个再 replace 就是 FileNotFoundError（接口直接 500）。
    tmp = CLAIMS_FILE.with_name(f"{CLAIMS_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(CLAIMS_FILE)


def _claim_targets(payload: dict) -> list[str]:
    """一次可以记一条，也可以记一组（页面上「本组全部已领」）。

    先把所有 id 都验完再动文件：一组的第 3 条不合法时，前 2 条也不能写进去，
    否则界面上会出现「点了一次，只领到一半」这种更难解释的状态。
    """
    raw = payload.get("ids")
    if raw is None:
        raw = [payload.get("id")]
    if not isinstance(raw, list):
        raise ValueError("ids 要是数组")
    ids: list[str] = []
    for value in raw:
        cid = str(value or "").strip()
        if not cid:
            continue
        if not CLAIM_ID_RE.match(cid):
            raise ValueError("领取记录的 id 不合法")
        ids.append(cid)
    if not ids:
        raise ValueError("没有要记的 id")
    if len(ids) > 200:
        raise ValueError("一次最多记 200 条")
    return ids


def save_claim(payload: dict) -> dict:
    """记一次领取（或一组），也能撤销误点。"""
    cids = _claim_targets(payload)
    with CLAIMS_LOCK:
        state = load_claims()
        items = dict(state["items"])
        log = list(state["log"])
        if payload.get("clear"):
            for cid in cids:
                items.pop(cid, None)
        else:
            now = datetime.now(SHANGHAI).isoformat(timespec="seconds")
            by = "auto" if payload.get("by") == "auto" else "manual"
            ok = payload.get("ok") is not False
            note = str(payload.get("note") or "")[:200]
            for cid in cids:
                items[cid] = {"at": now, "by": by, "ok": ok, "note": note}
                log.append({"id": cid, "at": now, "by": by, "ok": ok})
        _write_claims({"items": items, "log": log[-CLAIM_LOG_KEEP:]})
    return {"ok": True, **load_claims()}


# 客户端名只允许字母数字、汉字和少量分隔符：这个值会进 `open -a`，
# 放开来等于给页面一个执行任意命令的口子（虽然 `open -a` 不是 shell）。
APP_NAME_RE = re.compile(r"^[\w\u4e00-\u9fa5][\w\u4e00-\u9fa5 .+-]{0,39}$")
APP_DIRS = ("/Applications", "/System/Applications")
APP_LAUNCH_TIMEOUT = 20


def app_path(name: str) -> Path | None:
    for base in APP_DIRS:
        path = Path(base) / f"{name}.app"
        if path.is_dir():
            return path
    home_apps = Path.home() / "Applications"
    path = home_apps / f"{name}.app"
    return path if path.is_dir() else None


def open_client_app(payload: dict) -> dict:
    """把某个客户端唤到前台——不是为了代点，是因为有些额度只能在里面领。

    网页端替不了这一步：Qoder 官方写明领取渠道仅限桌面端/移动端/IDE，
    WorkBuddy、豆包、TRAE 的每日额度也都在客户端里。能做的只有把它打开，
    剩下那颗「签到」得你本人按。
    """
    name = str(payload.get("app") or "").strip()
    if not APP_NAME_RE.match(name):
        raise ValueError("客户端名不合法")
    path = app_path(name)
    if path is None:
        return {
            "ok": False,
            "installed": False,
            "app": name,
            "note": f"本机没装 {name}。这一条只能在客户端里领，网页上点不到。",
        }
    proc = subprocess.run(["open", "-a", str(path)], capture_output=True, text=True, timeout=APP_LAUNCH_TIMEOUT)
    detail = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return {
        "ok": proc.returncode == 0,
        "installed": True,
        "app": name,
        "path": str(path),
        "detail": detail[-200:],
    }


# 哪些条目能走「推到签到面板」。一家一家加：每家客户端的路都不一样，
# 没实测过的不要往里写，写进来就等于承诺按钮点得准。
CLAIM_SUMMON = {"workbuddy-daily": "WorkBuddy"}


def summon_claim_panel(payload: dict) -> dict:
    """走完客户端里前面几步，把签到面板推到前台。不记领取——见 claim_driver 的说明。"""
    cid = str(payload.get("id") or "").strip()
    preset = CLAIM_SUMMON.get(cid)
    if not preset:
        raise KeyError(cid)
    try:
        return claim_driver.summon(preset)
    except claim_driver.ClaimDriverError as exc:
        return {
            "ok": False,
            "reason": exc.reason,
            "note": claim_driver.describe_error(exc),
        }


def load_monthly_costs() -> dict:
    month = datetime.now(SHANGHAI).strftime("%Y-%m")
    default = {"ok": True, "current_month": month, "usd_to_cny": USD_CNY_DEFAULT, "items": {}, "history": {}}
    source = costs_path()
    if not source.is_file():
        return default
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default
        rate = float(raw.get("usd_to_cny") or USD_CNY_DEFAULT)
        if not 1.0 <= rate <= 20.0:
            rate = USD_CNY_DEFAULT
        items = clean_cost_items(raw.get("items"))
        history = {}
        for key, value in (raw.get("history") or {}).items():
            if not isinstance(key, str) or not isinstance(value, dict):
                continue
            try:
                datetime.strptime(key, "%Y-%m")
                past_rate = float(value.get("usd_to_cny") or rate)
            except (TypeError, ValueError):
                continue
            if not 1.0 <= past_rate <= 20.0:
                continue
            past_items = clean_cost_items(value.get("items"))
            history[key] = {
                "items": past_items,
                "usd_to_cny": round(past_rate, 4),
                "total_cny": cost_total_cny(past_items, past_rate),
                "recorded_at": value.get("recorded_at"),
            }
        return {
            "ok": True,
            "current_month": month,
            "usd_to_cny": round(rate, 4),
            "items": items,
            "history": dict(sorted(history.items())),
            "updated_at": raw.get("updated_at"),
        }
    except (OSError, json.JSONDecodeError, ValueError):
        return default


def save_monthly_costs(payload: dict) -> dict:
    if is_repo_data(DATA):
        # 仓库里的示例账本只读：写进去就成了「一份真账本」，还改坏了演示数据。
        raise ValueError("仓库自带的示例账本只读；要记实付价，先切到自己的账本目录")
    cur_data = load_monthly_costs()
    items = dict(cur_data.get("items") or {})
    if "usd_to_cny" in payload:
        try:
            rate = float(payload["usd_to_cny"])
            if 1.0 <= rate <= 20.0:
                cur_data["usd_to_cny"] = round(rate, 4)
        except (TypeError, ValueError):
            pass
    incoming = payload.get("items")
    if isinstance(incoming, dict):
        for key, value in incoming.items():
            sid = str(key).strip()
            if not sid or len(sid) > 64:
                continue
            if value is None or value == "":
                items.pop(sid, None)
                continue
            if isinstance(value, dict):
                row = clean_cost_item(value)
                if value.get('start_month') and not (row or {}).get('start_month'):
                    raise ValueError('订阅价格生效月须为有效月份，且不能晚于本月')
                if row:
                    prior = items.get(sid, {})
                    if 'start_month' not in value and prior.get('start_month'):
                        unchanged = all(prior.get(k) == row.get(k) for k in ('amount','currency','cycle'))
                        row['start_month'] = prior['start_month'] if unchanged else cur_data['current_month']
                    items[sid] = row
                else:
                    items.pop(sid, None)
    now = datetime.now(SHANGHAI)
    month = now.strftime("%Y-%m")
    history = dict(cur_data.get("history") or {})
    # 每次保存都给当月留一个真实快照；历史曲线只来自这些快照，不从余额下降反推花销。
    history[month] = {
        "items": items,
        "usd_to_cny": cur_data["usd_to_cny"],
        "total_cny": cost_total_cny(items, cur_data["usd_to_cny"]),
        "recorded_at": now.isoformat(timespec="seconds"),
    }
    out = {
        "current_month": month,
        "usd_to_cny": cur_data["usd_to_cny"],
        "items": items,
        "history": dict(sorted(history.items())),
        "updated_at": now.isoformat(timespec="seconds"),
    }
    COSTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = COSTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(COSTS_FILE)
    return {"ok": True, **out}


def safe_web_file(url_path: str) -> Path | None:
    raw = unquote(url_path)
    if raw in ("", "/"):
        raw = "/index.html"
    if "?" in raw:
        raw = raw.split("?", 1)[0]
    if raw.startswith("/api/"):
        return None
    rel = raw.lstrip("/")
    if not rel or rel.endswith("/"):
        rel = (rel + "index.html") if rel else "index.html"
    candidate = (WEB / rel).resolve()
    try:
        candidate.relative_to(WEB)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "ModelManagement/2.0"

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _guard(self) -> bool:
        """只接受本机 Host；写入请求还必须是同源。"""
        if not host_allowed(self.headers.get("Host", "")):
            self._json(HTTPStatus.FORBIDDEN, {"error": "host not allowed"})
            return True
        if self.command == "POST" and not origin_allowed(
            self.headers.get("Origin", ""), self.server.server_address[1]
        ):
            self._json(HTTPStatus.FORBIDDEN, {"error": "origin not allowed"})
            return True
        return False

    def do_GET(self) -> None:  # noqa: N802
        if self._guard():
            return
        path = urlparse(self.path).path
        files = {
            "/api/snapshot": SNAPSHOT,
            "/api/software": SOFTWARE,
            "/api/comparisons": COMPARISONS,
            "/api/canonical": DATA / "canonical.json",
        }
        if path == "/api/billing":
            if not BILLING.is_file():
                state = data_state()
                if not state["ok"]:
                    self._json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "data unavailable", "reason": state.get("reason"), "data_source": state},
                    )
                    return
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            billing = read_json(BILLING, None)
            if not isinstance(billing, dict):
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "invalid billing ledger"})
                return
            self._json(HTTPStatus.OK, materialize_example_dues(billing))
            return
        if path in files:
            target = files[path]
            if not target.is_file():
                state = data_state()
                if not state["ok"]:
                    self._json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "data unavailable", "reason": state.get("reason"), "data_source": state},
                    )
                    return
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            self._send(HTTPStatus.OK, target.read_bytes(), "application/json; charset=utf-8")
            return
        if path == "/api/settings":
            self._json(HTTPStatus.OK, public_settings())
            return
        if path == "/api/setup":
            self._json(HTTPStatus.OK, build_setup_state())
            return
        if path == "/api/meta":
            self._json(HTTPStatus.OK, build_meta())
            return
        if path == "/api/startup":
            import start_macos
            self._json(HTTPStatus.OK, start_macos.diagnostics())
            return
        if path == "/api/local-usage":
            if is_repo_data() or load_local_config().get("local_token_usage") is not True:
                self._json(HTTPStatus.OK, {"enabled": False})
                return
            import local_usage
            self._json(HTTPStatus.OK, local_usage.snapshot())
            return
        if path == "/api/collector":
            self._json(HTTPStatus.OK, build_collector_status())
            return
        # 定时任务监控：清单、执行史、失败。所有子进程查询都在 schedule_monitor
        # 内部缓存；页面永远不会因为一次 25 秒的 log show 而转圈。
        if path == "/api/schedule":
            self._json(HTTPStatus.OK, schedule_monitor.payload())
            return
        # 运维总览：四桶（要你动手 / 系统在修 / 待确认 / 正常）、服务探活、机器体检、
        # 自愈与通知记录。重活（探活、体检）在哨兵后台线程里做，这里拿缓存。
        if path == "/api/ops":
            self._json(HTTPStatus.OK, ops_sentinel.snapshot())
            return
        if path == "/api/schedule/job":
            query = parse_qs(urlparse(self.path).query)
            detail = schedule_monitor.job_detail((query.get("id") or [None])[0])
            if detail is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": "unknown scheduled job"})
                return
            self._json(HTTPStatus.OK, detail)
            return
        if path == "/api/collect/status":
            self._json(HTTPStatus.OK, collect_status())
            return
        if path == "/api/spend":
            ledger = {b.get("id"): b for b in (read_json(BILLING, {}) or {}).get("items", []) if b.get("id")}
            self._json(HTTPStatus.OK, build_spend_series(ledger))
            return
        if path == "/api/claims":
            self._json(HTTPStatus.OK, load_claims())
            return
        if path == "/api/costs":
            payload = load_monthly_costs()
            payload["server"] = code_staleness()
            self._json(HTTPStatus.OK, payload)
            return
        if path == "/api/skills":
            billing_data = read_json(BILLING, {}) if BILLING.is_file() else {}
            canon_file = DATA / "canonical.json"
            canon_data = read_json(canon_file, {}) if canon_file.is_file() else {}
            self._json(HTTPStatus.OK, skills_hub.build_skills_payload(billing_data, canon_data))
            return
        if path == "/api/skills/bundle.zip":
            billing_data = read_json(BILLING, {}) if BILLING.is_file() else {}
            canon_file = DATA / "canonical.json"
            canon_data = read_json(canon_file, {}) if canon_file.is_file() else {}
            blob = skills_hub.build_skills_bundle_zip(billing_data, canon_data)
            self._send(
                HTTPStatus.OK,
                blob,
                "application/zip",
                {"Content-Disposition": 'attachment; filename="model-invoke-skills.zip"'},
            )
            return
        if path.startswith("/api/skills/") and path.endswith("/download"):
            slug = path[len("/api/skills/") : -len("/download")].strip("/")
            billing_data = read_json(BILLING, {}) if BILLING.is_file() else {}
            canon_file = DATA / "canonical.json"
            canon_data = read_json(canon_file, {}) if canon_file.is_file() else {}
            got = skills_hub.build_skill_md_bytes(slug, billing_data, canon_data)
            if not got:
                self._json(HTTPStatus.NOT_FOUND, {"error": "skill not found"})
                return
            filename, body = got
            self._send(
                HTTPStatus.OK,
                body,
                "text/markdown; charset=utf-8",
                {"Content-Disposition": f'attachment; filename="{filename}"'},
            )
            return
        if path == "/api/discover":
            self._json(HTTPStatus.OK, discover.scan())
            return
        if path == "/api/profile/export":
            prof = discover.export_profile()
            if "download=1" in (urlparse(self.path).query or ""):
                blob = (json.dumps(prof, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                self._send(
                    HTTPStatus.OK,
                    blob,
                    "application/json; charset=utf-8",
                    {"Content-Disposition": 'attachment; filename="tokenbook-profile.json"'},
                )
            else:
                self._json(HTTPStatus.OK, prof)
            return
        if path == "/api/evals":
            self._json(HTTPStatus.OK, evals.build_payload())
            return
        if path.startswith("/api/evals/") and path.endswith("/detail"):
            run_id = path[len("/api/evals/") : -len("/detail")].strip("/")
            got = evals.run_detail(run_id)
            if not got:
                self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "run not found"})
                return
            self._json(HTTPStatus.OK, got)
            return
        if path == "/api/requests":
            try:
                self._json(HTTPStatus.OK, read_json(REQUESTS, {"requests": []}))
            except ValueError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        if path.startswith("/api/"):
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        file_path = safe_web_file(path)
        if file_path is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        ctype = CONTENT_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
        self._send(HTTPStatus.OK, file_path.read_bytes(), ctype)

    def do_POST(self) -> None:  # noqa: N802
        if self._guard():
            return
        path = urlparse(self.path).path
        if path not in ("/api/requests", "/api/skills/test", "/api/evals/run", "/api/discover/apply", "/api/profile/import", "/api/costs", "/api/claims", "/api/claims/open-app", "/api/claims/summon", "/api/collect", "/api/settings", "/api/setup", "/api/setup/connect", "/api/setup/login", "/api/setup/probe", "/api/setup/ledger", "/api/schedule/sync", "/api/schedule/action", "/api/ops/refresh", "/api/ops/test-notify", "/api/ops/test-heartbeat"):
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "expected application/json"})
            return
        length = self.headers.get("Content-Length")
        try:
            size = int(length or "0")
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid content length"})
            return
        if size < 0 or size > MAX_BODY:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "payload too large"})
            return
        raw = self.rfile.read(size)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid json"})
            return
        if not isinstance(data, dict):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "expected object"})
            return
        if path == "/api/discover/apply":
            try:
                res = discover.apply(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except OSError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"写入本机配置失败：{exc}"})
                return
            self._json(HTTPStatus.OK, res)
            return
        if path == "/api/profile/import":
            try:
                res = discover.import_profile(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except OSError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"导入配置失败：{exc}"})
                return
            self._json(HTTPStatus.OK, res)
            return
        if path == "/api/costs":
            try:
                self._json(HTTPStatus.OK, save_monthly_costs(data))
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return
        if path == "/api/claims":
            try:
                self._json(HTTPStatus.OK, save_claim(data))
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            except OSError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"领取记录写不进本机：{exc}"})
            return
        if path == "/api/claims/open-app":
            try:
                result = open_client_app(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except subprocess.TimeoutExpired:
                self._json(HTTPStatus.GATEWAY_TIMEOUT, {"ok": False, "error": "唤起客户端超时"})
                return
            self._json(HTTPStatus.OK, result)
            return
        if path == "/api/claims/summon":
            try:
                self._json(HTTPStatus.OK, summon_claim_panel(data))
            except KeyError:
                self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "这条没有签到路径"})
            return
        if path == "/api/settings":
            try:
                result = apply_settings_update(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except OSError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"无法写入本机配置：{exc}"})
                return
            self._json(HTTPStatus.OK, result)
            return
        if path == "/api/setup":
            try:
                with connections.LOCK:
                    result = apply_setup_selection(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except OSError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"写不进采集清单：{exc}"})
                return
            self._json(HTTPStatus.OK, result)
            return
        if path == "/api/setup/ledger":
            try:
                result = setup_init_ledger(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except OSError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"写不进账本目录：{exc}"})
                return
            self._json(HTTPStatus.OK if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR, result)
            return
        if path == '/api/setup/connect':
            try:
                result = setup_connect(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': str(exc)})
            except RuntimeError as exc:
                self._json(HTTPStatus.CONFLICT, {'ok': False, 'error': str(exc)})
            except OSError:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {'ok': False, 'error': '无法保存连接，请检查账本写入权限。'})
            else:
                self._json(HTTPStatus.OK, result)
            return
        if path == "/api/setup/login":
            try:
                result = setup_open_logins(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except RuntimeError as exc:
                self._json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
                return
            except subprocess.TimeoutExpired:
                self._json(HTTPStatus.GATEWAY_TIMEOUT, {"ok": False, "error": "打开登录页超时，检查 EgoLite 是否在运行"})
                return
            self._json(HTTPStatus.OK, result)
            return
        if path == "/api/setup/probe":
            try:
                result = setup_probe(data)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except RuntimeError as exc:
                self._json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
                return
            except subprocess.TimeoutExpired:
                self._json(HTTPStatus.GATEWAY_TIMEOUT, {"ok": False, "error": "试读超时（4 分钟），先在终端跑一次看日志"})
                return
            self._json(HTTPStatus.OK, result)
            return
        if path == "/api/schedule/action":
            # 立即跑 / 重启 / 停掉占端口的重复进程。同源校验已在方法开头做过；
            # 能不能做由 schedule_monitor 按任务再判一次，页面上不画的按钮这里也不认。
            job_id = str(data.get("id") or "")
            action = str(data.get("action") or "")
            result = schedule_monitor.run_action(job_id, action)
            self._json(HTTPStatus.OK if result.get("ok") else HTTPStatus.CONFLICT, result)
            return
        if path == "/api/schedule/sync":
            # 一次后台 log show 会吃掉几十秒 CPU，用 POST + 同源校验挡住
            # 「别的网页挂一张 <img src=...> 就能反复触发」。
            self._json(HTTPStatus.ACCEPTED, {"ok": True, **schedule_monitor.sync_in_background()})
            return
        if path == "/api/ops/refresh":
            threading.Thread(target=lambda: ops_sentinel.cycle(force_checks=True), name="ops-refresh", daemon=True).start()
            self._json(HTTPStatus.ACCEPTED, {"ok": True, "queued": True})
            return
        if path == "/api/ops/test-notify":
            result = ops_sentinel.test_notify()
            self._json(HTTPStatus.OK if result.get("ok") else HTTPStatus.CONFLICT, result)
            return
        if path == "/api/ops/test-heartbeat":
            result = ops_sentinel.test_heartbeat()
            self._json(HTTPStatus.OK if result.get("ok") else HTTPStatus.CONFLICT, result)
            return
        if path == "/api/collect":
            # 放在 body 校验之后：Origin 检查已经在这个方法开头做过，
            # 别的网页没法借着你的浏览器触发一轮采集。
            result = start_collect()
            self._json(HTTPStatus.ACCEPTED if result.get("started") else HTTPStatus.CONFLICT, result)
            return
        if path == "/api/evals/run":
            channels = data.get("channels")
            suites = data.get("suites")
            repeat = data.get("repeat")
            resume = str(data.get("resume") or "").strip() or None
            if not isinstance(channels, list):
                channels = []
            if not isinstance(suites, list):
                suites = []
            if not resume and (not channels or not suites):
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "channels / suites 必须是数组"})
                return
            channels = [str(x).strip() for x in channels if str(x).strip()]
            suites = [str(x).strip() for x in suites if str(x).strip()]
            if repeat in (None, "", "default"):
                repeat = None
            else:
                try:
                    repeat = int(repeat)
                except (TypeError, ValueError):
                    self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "repeat 必须是整数"})
                    return
                if repeat not in (1, 2, 3):
                    self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "repeat 只能是 1–3"})
                    return
            try:
                started = evals.start_run(channels, suites, repeat,
                                          label=str(data.get("label") or "")[:40], resume=resume)
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            self._json(HTTPStatus.ACCEPTED, {"ok": True, **started})
            return
        if path == "/api/skills/test":
            slug = str(data.get("id") or "").strip()
            mode = str(data.get("mode") or "probe").strip().lower()
            if slug not in skills_hub.SPEC_BY_ID:
                self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "unknown skill id"})
                return
            if mode not in ("probe", "live"):
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid mode"})
                return
            self._json(HTTPStatus.OK, skills_hub.test_skill(slug, mode))
            return
        req_type = data.get("type") or "access"
        if req_type not in ALLOWED_TYPES:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid type"})
            return
        model_id = str(data.get("model_id") or "").strip()
        model_name = str(data.get("model_name") or "").strip()
        route_id = str(data.get("route_id") or "").strip() or None
        route_name = str(data.get("route_name") or "").strip() or None
        note = str(data.get("note") or "").strip()
        if len(model_name) > 200 or len(note) > 1000:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "field too long"})
            return
        if req_type == "access" and not (model_id or model_name):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "model required"})
            return
        if req_type == "change_default" and not (route_id or route_name):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "route required"})
            return
        if req_type == "compare" and not (model_name or note):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "capability required"})
            return
        now = datetime.now(SHANGHAI)
        record = {
            "id": str(uuid.uuid4()),
            "type": req_type,
            "model_id": model_id or None,
            "model_name": model_name or None,
            "route_id": route_id,
            "route_name": route_name,
            "note": note or None,
            "created_at": now.isoformat(timespec="seconds"),
            "created_at_label": now.strftime("%Y-%m-%d %H:%M Asia/Shanghai"),
            "status": "queued",
            "executed": False,
            "effects": "none",
        }
        with REQUESTS_LOCK:
            try:
                store = read_json(REQUESTS, {"requests": []})
            except ValueError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return
            if not isinstance(store, dict) or not isinstance(store.get("requests"), list):
                store = {"requests": []}
            duplicate = next(
                (
                    row
                    for row in store["requests"]
                    if (row.get("status") or "queued") == "queued" and request_key(row) == request_key(record)
                ),
                None,
            )
            if duplicate:
                self._json(
                    HTTPStatus.OK,
                    {"ok": True, "duplicate": True, "request": duplicate, "message": "队列里已有一条相同申请，未重复追加。"},
                )
                return
            store["requests"].insert(0, record)
            write_json(REQUESTS, store)
        self._json(HTTPStatus.CREATED, {"ok": True, "request": record, "message": "已加入本地申请清单，未下载、未登录、未改路由或配置。"})

    def do_PUT(self) -> None:  # noqa: N802
        self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method not allowed"})

    def do_DELETE(self) -> None:  # noqa: N802
        self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method not allowed"})


class Server(ThreadingHTTPServer):
    """本地工作台的服务端。

    TCP 默认的 listen backlog 只有 5：浏览器一屏要拉十几个接口，
    再叠上一个正在跑的领额度页面，多出来的连接会直接被 reset
    （界面上是「加载失败」，日志里什么也没有）。不需要更快的机器，只需要更长的队。
    """

    request_queue_size = 64


def main() -> None:
    parser = argparse.ArgumentParser(description="Tokenbook 工作台（仅 127.0.0.1）")
    parser.add_argument("--host", default="127.0.0.1", help="只能是 127.0.0.1")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument(
        "--data-dir",
        default=None,
        help="数据目录；默认依次读 MODEL_DATA_DIR、~/.config/tokenbook/config.json、仓库 data/",
    )
    args = parser.parse_args()
    # 旧版本把本机配置写在仓库根、采集清单写在 tools/collector/：先搬到用户级位置，
    # 否则 DATA 与 accounts 会继续指向代码目录。
    for line in migrate_local_data():
        print(f"[moved] {line}")
    if args.host not in {"127.0.0.1", "localhost"}:
        die("拒绝绑定非本机回环地址。请使用 127.0.0.1。")
    host = "127.0.0.1"
    if not WEB.is_dir() or not (WEB / "index.html").is_file():
        die(f"缺少界面文件：{WEB / 'index.html'}")
    set_data_dir(resolve_data_dir(args.data_dir))
    # 升级上来的老账本没有归属标记：启动时补一次，只写「这是谁的库」，不动任何数字。
    # 已有 owner 的一律不覆盖——那是别人建的库，接管得手动来。
    if not is_repo_data(DATA) and (DATA / "billing.json").is_file() and not paths.read_marker(DATA):
        paths.write_marker(DATA, load_local_config().get("display_name"), created_at=None)
    state = data_state()
    if state["ok"]:
        if not REQUESTS.exists():
            write_json(REQUESTS, {"requests": []})
    elif not state["exists"]:
        # 不要替尚未就绪的数据目录建空目录，否则下次会误以为「目录在、只是没数据」。
        print(f"警告：数据目录 {state['dir']} 不存在（{state.get('reason')}）。", file=sys.stderr)
    else:
        print(f"提示：{state['dir']} 缺少账本文件（{state.get('reason')}）。", file=sys.stderr)
    port = args.port
    httpd = bind_server(host, port)
    print(f"Tokenbook 已启动：http://{host}:{port}/")
    kind = "外置数据" if state["external"] else "仓库样例数据"
    print(f"数据目录：{DATA}（{kind}{'' if state['ok'] else '，不可用'}）")
    # 定时任务监控：首轮回溯 24 小时统一日志要二三十秒，放后台线程跑，
    # 页面先拿到 launchd 的实时状态，曲线随后自己长出来。
    # 端口先告诉它：任务清单里「工作台服务」那一行要写出自己监听在哪。
    schedule_monitor.set_serve_endpoint(host, port)
    if os.environ.get("MM_SCHEDULE_MONITOR", "1") != "0":
        schedule_monitor.ensure_background()
    # 代码改了自己换进程（只在 launchd 托管下）。
    if start_auto_reload(launchd_labels.label("serve")):
        print("代码自动重载：已开启（改完代码约一分钟内生效）")
    # 运维哨兵：探活、体检、自愈、升级、心跳、摘要。两分钟一轮，后台跑。
    if os.environ.get("MM_OPS_SENTINEL", "1") != "0":
        def _spend_for_ops():
            ledger = {b.get("id"): b for b in (read_json(BILLING, {}) or {}).get("items", []) if b.get("id")}
            return build_spend_series(ledger)
        ops_sentinel.set_spend_source(_spend_for_ops)
        ops_sentinel.set_source("collector", build_collector_status)
        ops_sentinel.ensure_background()
    print("只读快照 + 本地申请队列。不下载、不登录、不改路由。按 Ctrl+C 结束。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
        httpd.server_close()


if __name__ == "__main__":
    main()
