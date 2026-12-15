#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""首跑向导：把「要不要采集、采哪些产品、在哪登录」问清楚，然后写成本机配置。

    python3 tools/setup.py              # 交互向导（推荐第一次用）
    python3 tools/setup.py --check      # 只看环境与已配状态，不改任何文件
    python3 tools/setup.py --list       # 打印支持矩阵
    python3 tools/setup.py --yes openrouter,workbuddy
    python3 tools/setup.py --yes all --dry-run

写两份本机配置，都不在代码目录里：
    ~/.config/tokenbook/config.json  数据目录 + 显示名
    <数据目录>/accounts.json          要采哪些产品（从 catalog.json 生成）

设计上只做「加配」，不做「重写」：没被选中的已有条目原样保留，
所以第二次进来补一个产品，不会把上次配好的清掉。要推倒重来用 --reset。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import data_path as paths  # noqa: E402

COLLECTOR = ROOT / "tools" / "collector"
CATALOG = COLLECTOR / "catalog.json"
LOCAL_CONFIG = paths.config_file()          # 兼容旧引用；实际写入用 paths.save_local_config
DEFAULT_DATA_DIR = str(paths.SUGGESTED_DATA_DIR)


def accounts_file(data_dir: Path | None = None) -> Path:
    """账户清单路径：跟账本放一起，不再放仓库里。"""
    return paths.accounts_path(data_dir)


def local_config_file() -> Path:
    return paths.config_file()

CHANNELS = ("web", "cli", "desktop", "bills", "subscriptions")
NEEDS_OF = {"web": "ego-browser", "bills": "ego-browser", "subscriptions": "ego-browser",
            "desktop": "cua-driver", "cli": None}

# 终端里别用花哨颜色：先看 NO_COLOR 与是否 tty，再用最少量的标记。
_TTY = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _TTY else text


def dim(t: str) -> str:
    return _c(t, "2")


def bold(t: str) -> str:
    return _c(t, "1")


def ok(t: str) -> str:
    return _c(t, "32")


def warn(t: str) -> str:
    return _c(t, "33")


def bad(t: str) -> str:
    return _c(t, "31")


_ANSI = re.compile(r"\033\[[0-9;]*m")


def _w(text: str) -> int:
    """终端显示宽度：中文按 2 列算，否则表格会歪。"""
    plain = _ANSI.sub("", text)
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in plain)


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _w(text))


# ------------------------------------------------------------------ catalog
def load_catalog(path: Path | None = None) -> dict:
    p = path or CATALOG
    data = json.loads(Path(p).read_text(encoding="utf-8"))
    products = []
    seen = set()
    for raw in data.get("products") or []:
        item = dict(raw)
        if not item.get("id") or not item.get("name"):
            raise ValueError(f"catalog 条目缺 id/name：{raw!r}")
        if item["id"] in seen:
            raise ValueError(f"catalog 里 id 重复：{item['id']}")
        seen.add(item["id"])
        item["channels"] = [c for c in CHANNELS if isinstance(item.get(c), dict)]
        if not item["channels"]:
            raise ValueError(f"{item['id']} 没有任何通道配置")
        products.append(item)
    data["products"] = products
    return data


def product_channels(product: dict) -> list[str]:
    return product.get("channels") or [c for c in CHANNELS if isinstance(product.get(c), dict)]


def describe(product: dict) -> str:
    """类型摘要：余额类型 + 单位。通道单独一列，免得中英混排把表格撑歪。"""
    kind = product.get("kind") or ""
    label = {"wallet": "余额", "quota": "额度", "expiry": "到期"}.get(kind, kind)
    return f"{label} {product.get('unit') or ''}".strip()


def pname(channel: str) -> str:
    return {"web": "网页", "cli": "CLI", "desktop": "App",
            "bills": "账单", "subscriptions": "订阅"}.get(channel, channel)


# ------------------------------------------------------------------ 环境探测
def find_bin(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    local = Path.home() / ".local" / "bin" / name
    if local.is_file() and os.access(local, os.X_OK):
        return str(local)
    if name == 'agy' and os.environ.get('TOKENBOOK_AGY_BIN'):
        managed = Path(os.environ['TOKENBOOK_AGY_BIN']).expanduser()
        if managed.is_absolute() and managed.is_file() and not managed.is_symlink() and os.access(managed, os.X_OK):
            return str(managed)
    # 官方 CLI 另有只提供余额的 dreamina 版本，优先保留批次版。
    return find_bin("dreamina") if name == "dreamina-canvas" else None


def probe_env() -> list[dict]:
    """返回环境检查项。status: ok / missing / optional。"""
    items = []

    py = sys.version_info
    items.append({
        "key": "python", "label": "Python",
        "status": "ok" if py >= (3, 9) else "missing",
        "detail": f"{py.major}.{py.minor}.{py.micro}" + ("" if py >= (3, 9) else "（需要 3.9+）"),
        "hint": "macOS 自带 python3 够用，不必装 pip 包",
    })

    node = find_bin("node")
    node_ver = ""
    if node:
        try:
            node_ver = subprocess.run([node, "-v"], capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            node_ver = ""
    items.append({
        "key": "node", "label": "Node",
        "status": "ok" if node else "optional",
        "detail": f"{node} {node_ver}".strip() if node else "没有（只影响 tools/check.sh 的整仓校验）",
        "hint": "工作台与采集器不依赖它；跑完整校验才需要 20+",
    })

    for key, label, hint in (
        ("ego-browser", "EgoLite（ego-browser）", "网页通道全靠它打开额度页；装好后在 EgoLite 里登录各产品"),
        ("cua-driver", "cua-driver", "只有「桌面 App」通道需要；装好后先跑一次 cua-driver serve"),
        ("dsh", "dsh（模型兜底）", "可选。规则读不到时才调用，会消耗该工具的额度；--rules-only 可完全关掉"),
    ):
        path = find_bin(key)
        required = key == "ego-browser"
        items.append({
            "key": key, "label": label,
            "status": "ok" if path else ("missing" if required else "optional"),
            "detail": path or "未找到",
            "hint": hint,
        })

    cfg = paths.load_local_config()
    data_dir = Path(str(cfg.get("data_dir") or "")).expanduser() if cfg.get("data_dir") else None
    if data_dir:
        has_ledger = (data_dir / "billing.json").is_file()
        items.append({
            "key": "data_dir", "label": "数据目录",
            "status": "ok" if has_ledger else "warn",
            "detail": f"{data_dir}" + ("" if has_ledger else "（还没有 billing.json，跑一轮采集就会生成）"),
            "hint": "账本放在仓库之外；本机配置写在 ~/.config/tokenbook/config.json",
        })
    else:
        items.append({
            "key": "data_dir", "label": "数据目录",
            "status": "warn",
            "detail": "尚未配置，当前会读仓库里的示例账本",
            "hint": "本向导会问你要放哪",
        })
    return items


def print_env(items: list[dict]) -> bool:
    """打印环境表，返回是否具备「至少能跑网页通道」的前提。"""
    print(bold("环境"))
    for it in items:
        mark = {"ok": ok("✓"), "warn": warn("!"), "optional": dim("–"), "missing": bad("✗")}[it["status"]]
        print(f"  {mark} {pad(it['label'], 30)} {it['detail']}")
        if it["status"] in ("missing", "warn") and it.get("hint"):
            print(f"    {dim(it['hint'])}")
    return all(it["status"] == "ok" for it in items if it["key"] == "python")


# ------------------------------------------------------------------ 状态
def configured_index() -> dict[str, dict]:
    """已配的 {id: {name, channels, entries}}，用来标「已配」与判断依赖是否齐。"""
    out: dict[str, dict] = {}
    try:
        data = json.loads(accounts_file().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return out
    for ch in CHANNELS:
        for entry in data.get(ch) or []:
            if not (isinstance(entry, dict) and entry.get("id")):
                continue
            rec = out.setdefault(entry["id"], {"name": "", "channels": set(), "entries": []})
            rec["channels"].add(ch)
            rec["entries"].append((ch, entry))
            if entry.get("name"):
                rec["name"] = entry["name"]
    return out


def problems_of(rec: dict, env: dict[str, str | None]) -> list[str]:
    """已配条目现在跑不起来的原因（照实说，不猜）。"""
    out = []
    for ch, entry in rec.get("entries") or []:
        if not entry.get('enabled', True):
            continue
        need = NEEDS_OF.get(ch)
        if need and not env.get(need):
            out.append(need)
        if ch == "cli":
            binary = entry.get("binary")
            if binary and not find_bin(binary):
                out.append(Path(str(binary)).name)
        if "<your-org>" in str(entry.get("url") or ""):
            out.append("URL 占位符")
    return sorted(set(out))


def readiness(product: dict, env: dict[str, str | None]) -> tuple[bool, str]:
    """这道产品现在能不能跑：依赖在不在。返回 (可跑, 说明)。"""
    missing = []
    for ch in product_channels(product):
        need = NEEDS_OF.get(ch)
        if need and not env.get(need):
            missing.append(need)
        if ch == "cli":
            binary = (product.get("cli") or {}).get("binary")
            if binary and not env.get(binary):
                missing.append(binary)
    if product.get("placeholder"):
        return False, "URL 里有 <your-org> 之类占位符，要手动改"
    if missing:
        return False, "缺 " + "、".join(sorted(set(missing)))
    return True, ""


# ------------------------------------------------------------------ 交互
def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        got = input(f"{prompt}{suffix}：").strip()
    except EOFError:
        got = ""
    if not _TTY:
        print()  # 管道输入时终端不回显回车，自己补一个换行，日志才读得懂
    return got or default


def parse_selection(raw: str, products: list[dict]) -> list[str]:
    """支持 1,3,5 / 2-4 / all / web,cli / 产品 id。"""
    raw = (raw or "").strip().lower()
    if not raw:
        return []
    tokens = [t.strip() for t in raw.replace("，", ",").split(",") if t.strip()]
    picked: list[str] = []
    by_id = {p["id"]: p for p in products}
    for tok in tokens:
        if tok in ("all", "*"):
            picked.extend(p["id"] for p in products if not p.get("deprecated"))
            continue
        if tok in ("web", "cli", "desktop", "bills", "subscriptions"):
            picked.extend(p["id"] for p in products if tok in product_channels(p) and not p.get("deprecated"))
            continue
        if tok in by_id:
            picked.append(tok)
            continue
        if "-" in tok:
            a, _, b = tok.partition("-")
            if a.isdigit() and b.isdigit():
                lo, hi = sorted((int(a), int(b)))
                picked.extend(p["id"] for p in products[lo - 1:hi] if not p.get("deprecated"))
                continue
        if tok.isdigit():
            idx = int(tok)
            if 1 <= idx <= len(products):
                picked.append(products[idx - 1]["id"])
                continue
        print(warn(f"  跳过看不懂的选项：{tok}"))
    seen, out = set(), []
    for pid in picked:
        if pid not in seen:
            seen.add(pid)
            out.append(pid)
    return out


def interactive_pick(products: list[dict], env: dict[str, str | None]) -> list[str]:
    configured = configured_index()
    print()
    print(bold("可接的产品") + dim("（输入编号，逗号分隔；也可 all，或 web / cli / desktop 筛出带该通道的产品；回车＝先不接）"))
    print(dim("  标记：● 已配　△ 依赖没装　! 要手改 URL　✗ 本项目已不推荐"))
    last_chan = None
    for i, p in enumerate(products, 1):
        chan = product_channels(p)[0]
        if chan != last_chan:
            label = {"web": "网页通道 —— 需要 EgoLite，并在 EgoLite 里登录",
                     "cli": "命令行通道 —— 需要产品自己的 CLI 已登录",
                     "desktop": "桌面 App 通道 —— 需要 cua-driver + App 已登录"}[chan]
            print(f"\n  {bold(label)}")
            last_chan = chan
        ready, why = readiness(p, env)
        if p.get("deprecated"):
            mark = bad("✗")
        elif p["id"] in configured:
            mark = ok("●")
        elif not ready:
            mark = warn("!" if p.get("placeholder") else "△")
        else:
            mark = dim("·")
        extra = why or ("已配" if p["id"] in configured else "")
        print(f"  {mark} {i:>2}. {pad(p['name'], 24)} {dim(pad(describe(p), 26))} {dim(extra)}")
    print()
    return parse_selection(ask("要接哪些", ""), products)


# ------------------------------------------------------------------ 生成配置
def build_accounts(selected: list[str], catalog: dict, cli_paths: dict[str, str]) -> dict:
    """按 catalog 生成 accounts.json 的五段结构（不含已有条目）。"""
    by_id = {p["id"]: p for p in catalog["products"]}
    out: dict[str, list] = {ch: [] for ch in CHANNELS}
    for pid in selected:
        p = by_id.get(pid)
        if not p:
            continue
        for ch in product_channels(p):
            block = dict(p.get(ch) or {})
            # 订阅页的 id 可以跟产品不同（antigravity 的续订日挂在 google-one 这张页上），
            # 账单页则沿用产品自己的 id。
            entry = {"id": block.pop("id", None) or pid,
                     "name": block.pop("name", None) or p["name"]}
            # 账单页没有「余额单位」这个概念，别把产品的 unit 带过去——
            # 采集器按 unit 校验数值，多一个「积分」会让人误以为账单也是积分。
            if "unit" in p and ch in ("web", "cli", "desktop", "subscriptions") and "unit" not in block:
                entry["unit"] = p["unit"]
            if ch == "cli":
                binary = block.get("binary") or ""
                resolved = cli_paths.get(binary)
                if resolved:
                    block["binary"] = resolved
            entry.update(block)
            if p.get("note"):
                entry["note"] = p["note"]
            out[ch].append(entry)
    for ch in CHANNELS:
        # 账单/订阅条目挂在产品上，不产生余额，但要跟产品一起出现；同 id 只留一份。
        seen, deduped = set(), []
        for e in out[ch]:
            key = e["id"]
            if key in seen:
                continue
            seen.add(key)
            deduped.append(e)
        out[ch] = deduped
    return {ch: out[ch] for ch in CHANNELS if out[ch]}


DEFAULT_ACCOUNTS_NOTE = (
    "采集账户清单（由 tools/setup.py 生成，可手改）。"
    "web=EgoLite 打开官网额度页；desktop=cua-driver 读本机 App；cli=本机 CLI 静默读取；"
    "bills=账单页；subscriptions=订阅页。"
)


def merge_accounts(existing: dict, fresh: dict) -> dict:
    """加配语义：选中的覆盖同 id 条目，未选中的旧条目原样保留。

    顺序也要保住——已被采集器写进账本的产品，在清单里的位置别因为重跑一次向导而跳来跳去。
    """
    merged: dict[str, list] = {}
    for ch in CHANNELS:
        old = [e for e in (existing.get(ch) or []) if isinstance(e, dict)]
        new = fresh.get(ch) or []
        new_by_id = {e["id"]: e for e in new}
        out: list = []
        for e in old:
            out.append(new_by_id.pop(e.get("id"), e))
        out.extend(new_by_id.values())  # 剩下的都是这次新加的
        merged[ch] = out
    merged["note"] = existing.get("note") or DEFAULT_ACCOUNTS_NOTE
    return merged


def catalog_ids(catalog: dict) -> set[str]:
    """目录「拥有」的 id：产品自己，加上它挂的订阅页（antigravity 的续订日记在 google-one 上）。

    少了后者，取消勾选 antigravity 会留下一张没人认领的订阅页，
    页面上还会把 google-one 当成用户手写的条目。
    """
    ids: set[str] = set()
    for product in catalog.get("products") or []:
        ids.add(product["id"])
        sub_id = (product.get("subscriptions") or {}).get("id")
        if sub_id:
            ids.add(str(sub_id))
    return ids


def apply_selection(existing: dict, selected: list[str], catalog: dict,
                    cli_paths: dict[str, str], mode: str = "replace") -> dict:
    """网页勾选用的写入语义。

    replace（默认）：勾选状态即最终状态——目录内没勾的条目从清单里移除，
                     目录外手写的条目原样保留（那是用户自己加的，不该被页面删掉）。
    append：只加不减，CLI 向导用它，补一个产品不会把上次配好的清掉。
    """
    fresh = build_accounts(selected, catalog, cli_paths)
    if mode == "append":
        return merge_accounts(existing, fresh) if existing else fresh

    catalog_ids_set = catalog_ids(catalog)
    merged: dict[str, list] = {}
    for ch in CHANNELS:
        new_by_id = {e["id"]: e for e in (fresh.get(ch) or [])}
        out: list = []
        for e in existing.get(ch) or []:
            if not isinstance(e, dict):
                continue
            eid = e.get("id")
            if eid in new_by_id:
                # 重新勾上：换成目录里的最新定义，位置不动
                out.append(new_by_id.pop(eid))
            elif eid not in catalog_ids_set:
                out.append(e)
            # 目录内但这次没勾 → 丢弃
        out.extend(new_by_id.values())
        if out:
            merged[ch] = out
    merged["note"] = (existing.get("note") if isinstance(existing, dict) else "") or DEFAULT_ACCOUNTS_NOTE
    return merged


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


# ------------------------------------------------------------------ 命令
def cmd_list(catalog: dict, env: dict[str, str | None]) -> None:
    configured = configured_index()
    print(bold(f"内置支持 {len(catalog['products'])} 个产品") + dim("（catalog.json；规则列 ✓ 表示有内置解析规则）"))
    print()
    print("  " + pad(bold("产品"), 26) + pad(bold("类型"), 12) + pad(bold("通道"), 18)
          + pad(bold("规则"), 6) + bold("状态"))
    for p in catalog["products"]:
        ready, why = readiness(p, env)
        state = ("已配" if p["id"] in configured else
                 ("已停采" if p.get("deprecated") else ("就绪" if ready else why)))
        print("  " + pad(p["name"], 26) + pad(describe(p), 12)
              + pad("+".join(pname(c) for c in product_channels(p)), 18)
              + pad("✓" if p.get("rule") else "—", 6) + state)
    print()
    print(dim("  想让某个产品出现「✓」规则：在 tools/collector/rules.py 里加一条，或先靠模型兜底自学习。"))


def cmd_check(catalog: dict, env: dict[str, str | None]) -> None:
    print_env(probe_env())
    print()
    configured = configured_index()
    if configured:
        print(bold("已配") + dim(f"（{len(configured)} 个；这里读的是 accounts.json 实际内容）"))
        for pid, rec in sorted(configured.items(), key=lambda kv: kv[1]["name"] or kv[0]):
            missing = problems_of(rec, env)
            flag = ok("可跑") if not missing else warn("缺 " + "、".join(missing))
            chans = "+".join(pname(c) for c in sorted(rec["channels"]))
            print("  " + pad(rec["name"] or pid, 26) + pad(chans, 18) + flag)
    else:
        print(bold("已配") + dim("：无（accounts.json 还不存在，或还没选产品）"))
    print()
    print(dim("下一步：python3 tools/setup.py"))


def cmd_wizard(catalog: dict, args) -> int:
    env = {k: find_bin(k) for k in ("ego-browser", "cua-driver", "dsh")}
    products = catalog["products"]
    # CLI 的 binary 也要探测，才能判断「这个产品现在能不能跑」
    for p in products:
        b = (p.get("cli") or {}).get("binary")
        if b:
            env[b] = find_bin(b)

    if not args.yes:
        print(bold("Tokenbook · 接入向导"))
        print(dim("只写两份本机配置（都在代码目录之外），不碰账本、不上传任何登录态。"))
        print()
    print_env(probe_env())
    print()

    cfg = paths.load_local_config()

    # 1) 数据目录
    current = str(cfg.get("data_dir") or "")
    if args.data_dir:
        data_dir = args.data_dir
    elif args.yes:
        data_dir = current or DEFAULT_DATA_DIR
    else:
        print(bold("1. 账本放哪"))
        print(dim("   建议放仓库之外，别跟代码混在一起；采集器会往这里写 billing.json。"))
        data_dir = ask("   数据目录", current or DEFAULT_DATA_DIR)
    data_path = Path(data_dir).expanduser()
    if not args.dry_run:
        data_path.mkdir(parents=True, exist_ok=True)

    # 2) 显示名
    display = cfg.get("display_name") or ""
    if not args.yes and not args.display_name:
        display = ask("2. 显示名（可留空）", display) or display
    elif args.display_name:
        display = args.display_name

    # 3) 产品
    if args.yes:
        raw = args.yes if isinstance(args.yes, str) else "all"
        selected = parse_selection(raw, products)
    else:
        selected = interactive_pick(products, env)
    if not selected:
        print()
        print(warn("没有选任何产品：只写数据目录，页面继续显示示例账本。"))
        print(dim("  以后想接：python3 tools/setup.py"))
    elif not args.yes:
        print()
        for pid in selected:
            p = next(x for x in products if x["id"] == pid)
            ready, why = readiness(p, env)
            print(f"  {'✓' if ready else warn('!')} {pad(p['name'], 24)} {dim(why or '依赖齐了')}")
            if p.get("placeholder"):
                print(f"    {warn('记得把 URL 里的占位符换掉')}：{p.get('web', {}).get('url', '')}")

    # 4) 写配置
    cli_paths = {}
    for p in products:
        b = (p.get("cli") or {}).get("binary")
        if b and env.get(b):
            cli_paths[b] = env[b]

    fresh = build_accounts(selected, catalog, cli_paths)
    acct_path = accounts_file(data_path)
    try:
        existing = json.loads(acct_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        existing = {}
    accounts = fresh if (args.reset or not existing) else merge_accounts(existing, fresh)
    local = dict(cfg)
    local["data_dir"] = str(data_path)
    if display:
        local["display_name"] = display
    local.setdefault("note", "本机配置，不入库。改了这里，server.py 与 tools/ 下的校验脚本都会跟着走。")

    if args.dry_run:
        print()
        print(bold("--dry-run：以下内容不会写入"))
        print(f"  {local_config_file()}  →  data_dir={data_path}"
              + (f"  display_name={display}" if display else ""))
        old_ids = configured_index()
        added = [pid for pid in selected if pid not in old_ids]
        kept = [pid for pid in old_ids if pid not in selected]
        print(f"  {acct_path}  →  新增 {len(added)}、更新 {len(selected) - len(added)}、保留 {len(kept)}")
        for ch in CHANNELS:
            if fresh.get(ch):
                print(f"    {pad(pname(ch), 6)}" + "、".join(e["id"] for e in fresh[ch]))
        return 0

    if acct_path.exists() and not args.reset:
        backup = acct_path.with_name(f"accounts.json.bak-{datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(acct_path, backup)
        print(dim(f"  已备份原清单：{backup.name}"))
    write_json(acct_path, accounts)
    paths.save_local_config(local)
    # 归属标记写在账本目录里：配置丢了还能认出这是谁的库，不只是「一个装 JSON 的文件夹」。
    paths.write_marker(data_path, display or None)

    # 5) 下一步
    print()
    print(bold("写好了"))
    print(f"  {local_config_file()}  →  {data_path}")
    print(f"  {acct_path}  →  {len(selected)} 个产品")
    print()
    print(bold("接下来"))
    print("  1) 起工作台：" + dim("python3 server.py") + "  然后打开 http://127.0.0.1:8770/")
    if selected:
        chans = sorted({c for c in CHANNELS for p in products if p["id"] in selected and c in product_channels(p)}
                       & {"web", "cli", "desktop"})
        flags = ["--no-shot"]  # 第一轮留着截图：读不到时要靠它看页面长什么样
        cmd = (f"python3 tools/collector/collect.py --only {','.join(selected)} "
               f"--channels {','.join(chans or ['web'])} " + " ".join(flags))
        print("  2) 先采一轮，确认能读到数：" + dim(cmd))
        print("     " + dim("读得到再换 --rules-only（省模型额度）；第一轮建议留着模型兜底，读不到时它会把原因写进日志。"))
        print("  3) 读到了再装定时任务：" + dim("bash tools/collector/install_schedule.sh"))
    else:
        print("  2) 以后想接产品：python3 tools/setup.py")
    if args.run and selected:
        print()
        return run_once(selected, products)
    return 0


def run_once(selected: list[str], products: list[dict]) -> int:
    chans = sorted({c for c in ("web", "cli") for p in products if p["id"] in selected and c in product_channels(p)})
    cmd = [sys.executable, str(COLLECTOR / "collect.py"), "--only", ",".join(selected),
           "--no-shot", "--channels", ",".join(chans or ["web"])]
    print(bold("跑一轮") + dim(" ".join(cmd)))
    return subprocess.call(cmd, cwd=str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="接入向导：选产品、写配置、验一轮")
    ap.add_argument("--check", action="store_true", help="只自检环境与已配状态")
    ap.add_argument("--discover", action="store_true", help="扫描本机已装 CLI、监听服务与定时任务（只读）")
    ap.add_argument("--list", action="store_true", help="打印支持矩阵")
    ap.add_argument("--yes", nargs="?", const="all", default=None,
                    help="非交互：接这些产品（逗号分隔的 id，或 all / web / cli）")
    ap.add_argument("--data-dir", help="账本目录，默认 ~/Documents/model-ledger")
    ap.add_argument("--display-name", help="页面上的显示名")
    ap.add_argument("--dry-run", action="store_true", help="只打印将要写入的内容")
    ap.add_argument("--reset", action="store_true", help="丢弃已有 accounts.json，按本次选择重写")
    ap.add_argument("--run", action="store_true", help="写完立刻跑一轮采集")
    args = ap.parse_args(argv)

    # 先把旧位置的本机数据搬到用户级目录：不搬的话下面读到的还是仓库里那份。
    # dry-run 也搬——它只承诺「不往新位置写东西」，而旧文件本来就是配置，不是本轮产物。
    for line in paths.migrate():
        print(dim(f"已迁移：{line}"))

    catalog = load_catalog()
    env = {k: find_bin(k) for k in ("ego-browser", "cua-driver", "dsh")}
    for p in catalog["products"]:
        b = (p.get("cli") or {}).get("binary")
        if b:
            env[b] = find_bin(b)

    if args.discover:
        import discover as discover_mod
        discover_mod._cli_print_scan(discover_mod.scan())
        return 0
    if args.list:
        cmd_list(catalog, env)
        return 0
    if args.check:
        cmd_check(catalog, env)
        return 0
    return cmd_wizard(catalog, args)


if __name__ == "__main__":
    raise SystemExit(main())
