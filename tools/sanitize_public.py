#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「本机在用、但不该出现在公开仓库」的服务条目从发布快照里摘掉。

为什么不在主库里删：
  这些条目是作者本机真实在用的账户，采集器和技能测试要靠它们跑。删掉开发版
  就少两块功能，等于为了开源阉掉自己在用的工具。所以分两层：开发库保留，
  公开快照里剔除。清单放在仓库外，脚本自己不提名字。

删什么、怎么删：
  - tools/collector/catalog.json      → 对应账户的采集条目（按 id / url 判）
  - tools/collector/learned_rules.seed.json → 同名自学规则
  - tools/collector/rules.py          → 规则映射行与专用解析函数（用 AST 定位，不靠正则数括号）
  - tools/skills_hub.py               → 技能条目（同上）
  - 注释里举例提到的名字              → 换成中性说法，别当广告位

用法：
  python3 tools/sanitize_public.py           # 就地清理当前工作树（发布前跑）
  python3 tools/sanitize_public.py --check   # 只检查，发现残留即以非零码退出
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 要剔除哪些服务，写在仓库外的私有清单里（默认 ~/.config/tokenbook/private-services.json）：
# 哪些 id、哪些规则函数、哪些字符串算「本机私有」，全由它决定。脚本自己不提名字，
# 因为脚本本身要随快照公开——把清单钉在代码里，等于换个地方把订阅情况写出去。
CONFIG_ENV = "TOKENBOOK_PRIVATE_SERVICES"
CONFIG_DEFAULT = Path.home() / ".config/tokenbook/private-services.json"


def load_private_config() -> dict:
    raw = os.environ.get(CONFIG_ENV)
    path = Path(raw).expanduser() if raw else CONFIG_DEFAULT
    if not path.is_file():
        raise SystemExit(
            "找不到本机私有清单：%s\n"
            "发布会把不该公开的订阅条目原样带走，所以直接中止。\n"
            "也可用环境变量 %s 指定路径。" % (path, CONFIG_ENV)
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("denied_ids", "denied_funcs", "denied_tokens"):
        data.setdefault(key, [])
    data.setdefault("comment_replacements", [])
    return data


CFG = load_private_config()
DENY_IDS = {str(x) for x in CFG["denied_ids"]}
DENY_FUNCS = {str(x) for x in CFG["denied_funcs"]}
DENY_TOKENS = tuple(str(x) for x in CFG["denied_tokens"])
COMMENT_REPLACEMENTS = [(str(a), str(b)) for a, b in CFG["comment_replacements"]]

TEXT_SUFFIXES = {".py", ".js", ".mjs", ".json", ".md", ".sh", ".yml", ".toml", ".html"}
# 这些目录本来就不入库（见 .gitignore），快照里不该有，扫描时也跳过
SKIP_DIRS = {".git", ".workbuddy", "scratch", "artifacts", "__pycache__", "node_modules"}
# 本脚本自己写着这些名字（要删什么得先写出来），不算泄漏
SELF = Path(__file__).resolve()


def rel(p: Path) -> str:
    return str(p.relative_to(ROOT))


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def drop_catalog_entries() -> list[str]:
    """catalog.json 里按 id 或 url 命中就整条删掉。"""
    path = ROOT / "tools/collector/catalog.json"
    if not path.is_file():
        return []
    data = load_json(path)
    removed = []

    def hit(entry: dict) -> bool:
        if not isinstance(entry, dict):
            return False
        if str(entry.get("id", "")).strip() in DENY_IDS:
            return True
        url = str((entry.get("web") or {}).get("url") or entry.get("url") or "")
        return any(t in url.lower() for t in DENY_TOKENS)

    for key, block in list(data.items()):
        if not isinstance(block, list):
            continue
        keep = [e for e in block if not hit(e)]
        for e in block:
            if hit(e):
                removed.append(f"catalog.{key}:{e.get('id')}")
        data[key] = keep
    # 有些版本是顶层字典，id 当键
    if not removed:
        for k in list(data.keys()):
            if isinstance(data[k], dict) and hit({**data[k], "id": data[k].get("id", k)}):
                removed.append(f"catalog.{k}")
                del data[k]
    if removed:
        dump_json(path, data)
    return removed


def drop_seed_rules() -> list[str]:
    path = ROOT / "tools/collector/learned_rules.seed.json"
    if not path.is_file():
        return []
    data = load_json(path)
    removed = [k for k in list(data.keys()) if k.lower() in DENY_IDS or k.lower() in DENY_TOKENS]
    for k in removed:
        del data[k]
    if removed:
        dump_json(path, data)
    return [f"learned_rules.seed:{k}" for k in removed]


def _delete_lines(path: Path, ranges: list[tuple[int, int]]) -> None:
    """按 1-based 闭区间删行，倒序执行避免行号漂移。"""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    for start, end in sorted(ranges, reverse=True):
        # 顺带吃掉紧跟在后面的一个空行，避免留下连续空行
        if end < len(lines) and not lines[end].strip():
            end += 1
        del lines[start - 1 : end]
    path.write_text("".join(lines), encoding="utf-8")


def drop_python_entries(path: Path) -> list[str]:
    """用 AST 找要删的函数与字典项，返回删掉了什么。"""
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    removed, ranges = [], []

    lines = src.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = "\n".join(lines[node.lineno - 1 : node.end_lineno])
            if node.name in DENY_FUNCS or any(
                token in body for token in (*DENY_FUNCS, *DENY_IDS)
            ):
                # 名字登在 DENY_FUNCS 上，或者函数体里引用了被删掉的规则/id——
                # 后者主要是测试：规则删了，测它的用例跟着走，不然公开库 CI 直接红。
                ranges.append((node.lineno, node.end_lineno))
                removed.append(f"{rel(path)}:{node.name}()")
        elif isinstance(node, ast.Dict):
            ident = None
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "id" and isinstance(v, ast.Constant):
                    ident = v.value
            if ident and str(ident).lower() in DENY_IDS:
                ranges.append((node.lineno, node.end_lineno))
                removed.append(f"{rel(path)}:dict[{ident}]")

    if ranges:
        _delete_lines(path, ranges)
        ast.parse(path.read_text(encoding="utf-8"))  # 删完还得是合法 Python
    return removed


def drop_mapping_lines() -> list[str]:
    """collector/rules.py 顶部那张 `"某账户": rule_xxx,` 的映射表，按 key 删行。"""
    path = ROOT / "tools/collector/rules.py"
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    keep, removed = [], []
    for line in lines:
        stripped = line.strip()
        key = stripped.split(":", 1)[0].strip().strip('"').strip("'") if ":" in stripped else ""
        if stripped.endswith(",") and key.lower() in DENY_IDS:
            removed.append(f"rules.py:{key}")
            continue
        keep.append(line)
    if removed:
        path.write_text("".join(keep), encoding="utf-8")
        ast.parse(path.read_text(encoding="utf-8"))
    return removed


def neutral_comments() -> list[str]:
    changed = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        if SKIP_DIRS & set(path.parts) or path == SELF:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        new = text
        for old, rep in COMMENT_REPLACEMENTS:
            new = new.replace(old, rep)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(rel(path))
    return changed


def find_leftovers() -> list[str]:
    hits = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        if SKIP_DIRS & set(path.parts) or path == SELF:
            continue
        try:
            text = path.read_text(encoding="utf-8").lower()
        except (UnicodeDecodeError, OSError):
            continue
        for token in DENY_TOKENS:
            if token in text:
                hits.append(f"{rel(path)}: {token}")
                break
    return hits


def main() -> int:
    check_only = "--check" in sys.argv[1:]

    if check_only:
        hits = find_leftovers()
        if hits:
            print("发现不该公开的服务标识：")
            for h in hits:
                print("  -", h)
            return 1
        print("干净：没有私人服务标识残留")
        return 0

    actions = []
    actions += drop_catalog_entries()
    actions += drop_seed_rules()
    for py in sorted(ROOT.rglob("*.py")):
        if SKIP_DIRS & set(py.relative_to(ROOT).parts):
            continue
        if py == SELF:
            continue
        actions += drop_python_entries(py)
    actions += drop_mapping_lines()
    actions += [f"注释中性化:{p}" for p in neutral_comments()]

    if actions:
        print("公开快照已剔除 %d 处本机私有条目：" % len(actions))
        for a in actions:
            print("  -", a)
    else:
        print("公开快照没有需要剔除的私有条目")

    leftovers = find_leftovers()
    if leftovers:
        print("仍有残留，中止发布：")
        for h in leftovers:
            print("  -", h)
        return 1
    print("自检通过：公开快照里没有私人服务标识")
    return 0


if __name__ == "__main__":
    sys.exit(main())
