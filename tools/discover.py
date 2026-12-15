#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机自动发现与可迁移配置（开源 / 换机傻瓜化向导底座）。

职责分三块，全部只读或显式确认后才写：
1. ``scan()``           — 扫本机已装的 AI CLI、监听中的 HTTP 服务、系统定时任务（launchd / cron）。
                          绝不擅自写入配置、绝不静默抓 Cookie。
2. ``apply(selection)`` — 按用户勾选结果，把选中的产品 / 服务 / 任务一键写进本机配置
                          （accounts.json / ops.json / schedule-meta.json），只加不删。
3. ``export_profile()`` / ``import_profile()`` — 导出/导入「零密钥」的单一配置清单
                          （tokenbook-profile/v1），换电脑直接导入就能恢复全部监控项，
                          密钥与登录态留在各自本机重登。
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import data_path as paths  # noqa: E402
import ops_checks  # noqa: E402
import ops_config  # noqa: E402
import schedule_meta  # noqa: E402
import schedule_monitor  # noqa: E402
import setup as setup_mod  # noqa: E402

PROFILE_SCHEMA = "tokenbook-profile/v1"
# 过滤掉明显不是用户业务 Web 服务的端口（系统、代理、数据库、Tokenbook 自己）
IGNORE_PORTS = {8770, 5432, 3306, 6379, 27017, 7890, 7891, 7897, 1080, 1087, 6152, 6153, 9222, 9229}
IGNORE_CMDS = set(ops_checks.SYSTEM_LISTENERS) | {
    "Clash", "mihomo", "Surge", "v2ray", "xray", "sing-box",
    "postgres", "mysqld", "redis-ser", "mongod", "Google", "Chrome",
    "Electron", "Code", "Cursor", "WorkBuddy", "WeChat", "Feishu", "Lark",
    "Spotify", "Dropbox", "OneDrive", "OneDriveS", "Raycast", "1Password",
    "rapportd", "AirPlay", "ControlCe", "sharingd", "identitys",
    "agy", "YouNavi", "Mira", "editor_sd", "backend-a", "com.vorte",
}

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _probe_local_http(port: int, timeout: float = 0.55) -> tuple[bool, int | None, str]:
    """轻量探测 127.0.0.1:<port>/ 是否像个 HTTP 服务，顺手捞一下 <title>。"""
    url = f"http://127.0.0.1:{port}/"
    # 走直连，不经系统代理
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "tokenbook-discover"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            code = getattr(resp, "status", 200)
            body = resp.read(4096).decode("utf-8", errors="ignore")
            m = _TITLE_RE.search(body)
            title = re.sub(r"\s+", " ", m.group(1)).strip()[:40] if m else ""
            return True, int(code), title
    except urllib.error.HTTPError as exc:
        # 401/403/404 依然说明背后是个活着的服务
        return True, int(exc.code), ""
    except Exception:
        # BadStatusLine / RemoteDisconnected / 超时 / 非 HTTP 协议端口
        return False, None, ""


def _read_raw_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json_atomic(path: Path, data: dict, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, path)


def _build_env_map(catalog: dict) -> dict[str, str | None]:
    names = {"ego-browser", "cua-driver", "dsh"}
    for p in catalog.get("products") or []:
        b = (p.get("cli") or {}).get("binary")
        if b:
            names.add(b)
    return {name: setup_mod.find_bin(name) for name in names}


def _scan_products() -> list[dict]:
    """扫描产品目录：标出本机已安装（CLI / 桌面 App）和已接入的产品。"""
    catalog = setup_mod.load_catalog()
    env_map = _build_env_map(catalog)
    configured = setup_mod.configured_index()

    out = []
    for p in catalog.get("products") or []:
        if p.get("retired"):
            continue
        pid = p["id"]
        channels = setup_mod.product_channels(p)
        cli_bin = (p.get("cli") or {}).get("binary")
        cli_found = bool(cli_bin and env_map.get(cli_bin))
        ready, why = setup_mod.readiness(p, env_map)
        out.append({
            "id": pid,
            "name": p.get("name") or pid,
            "kind": p.get("kind") or "quota",
            "channels": channels,
            "binary": cli_bin or "",
            "detected": cli_found,
            "configured": pid in configured,
            "ready": ready,
            "why": why,
            "placeholder": "your-org" in json.dumps(p, ensure_ascii=False),
        })
    # 已检测到且未接入的排最前面，方便用户一眼勾
    out.sort(key=lambda x: (not x["detected"], x["configured"], x["name"].lower()))
    return out


def _scan_services() -> tuple[list[dict], list[dict]]:
    """扫描本机监听中的 TCP 端口，并对照 ops.json 里已监控的 HTTP 服务。"""
    cfg = ops_config.load()
    configured_http = []
    monitored_urls = set()
    for c in cfg.get("checks") or []:
        if c.get("type") == "http" and c.get("url"):
            url = str(c["url"]).rstrip("/")
            monitored_urls.add(url)
            configured_http.append({
                "name": c.get("name") or url,
                "url": str(c["url"]),
            })

    discovered = []
    seen_ports: set[int] = set()
    try:
        proc = subprocess.run(
            ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=6,
        )
        rows = ops_checks.parse_lsof_listen(proc.stdout or "") if proc.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        rows = []

    for row in rows:
        port = row.get("port")
        cmd = (row.get("cmd") or "").strip()
        if not port or port in seen_ports or port in IGNORE_PORTS:
            continue
        # 49152+ 是操作系统临时端口区间，基本都是 IDE/桌面 App 内部随机 IPC
        if port < 1024 or port >= 49152:
            continue
        if any(cmd.startswith(ig) for ig in IGNORE_CMDS):
            continue
        seen_ports.add(port)
        http_ok, code, title = _probe_local_http(port)
        if not http_ok:
            continue
        url = f"http://127.0.0.1:{port}/"
        suggested = title or f"{cmd} (:{port})"
        discovered.append({
            "port": port,
            "cmd": cmd,
            "pid": row.get("pid"),
            "addr": row.get("addr") or "127.0.0.1",
            "url": url,
            "http_code": code,
            "title": title,
            "suggested_name": suggested,
            "monitored": url.rstrip("/") in monitored_urls,
        })

    discovered.sort(key=lambda x: (x["monitored"], x["port"]))
    return discovered, configured_http


def _scan_jobs() -> tuple[list[dict], dict]:
    """扫描本机 launchd / crontab 任务，标出哪些还没归类、哪些是 Tokenbook 自己的采集任务。"""
    try:
        raw_jobs = schedule_monitor.discover_jobs()
    except Exception:
        raw_jobs = []
    if isinstance(raw_jobs, dict):
        raw_jobs = raw_jobs.get("jobs") or []

    meta_raw = _read_raw_json(schedule_meta.config_path())
    explicit_jobs = meta_raw.get("jobs") if isinstance(meta_raw.get("jobs"), dict) else {}

    self_collect_count = 0
    user_jobs = []
    for j in raw_jobs:
        label = j.get("label") or ""
        if not label:
            continue
        if any(label.startswith(p) for p in schedule_meta.SELF_PREFIXES):
            if "collect" in label:
                self_collect_count += 1
            continue
        project = j.get("project") or "other"
        is_vendor = project == "vendor"
        configured = label in explicit_jobs
        # 第三方软件（如输入法、更新器）默认不打扰用户，只在未归类或已纳管里展示
        if is_vendor and not configured:
            continue
        user_jobs.append({
            "label": label,
            "name": j.get("name") or schedule_monitor._short_name(label),
            "schedule": j.get("schedule_text") or j.get("kind") or "定时",
            "kind": j.get("job_kind") or "timer",
            "project": project,
            "configured": configured,
        })

    user_jobs.sort(key=lambda x: (x["configured"], x["label"]))
    self_schedule = {
        "installed": self_collect_count > 0,
        "count": self_collect_count,
        "install_cmd": "bash tools/collector/install_schedule.sh",
    }
    return user_jobs, self_schedule


def scan() -> dict:
    """执行一次只读本机扫描，返回三大类候选清单 + 摘要。"""
    products = _scan_products()
    services, configured_http = _scan_services()
    jobs, self_schedule = _scan_jobs()

    return {
        "ok": True,
        "scanned_at": _now_iso(),
        "products": products,
        "services": services,
        "configured_services": configured_http,
        "jobs": jobs,
        "self_schedule": self_schedule,
        "summary": {
            "detected_products": sum(1 for p in products if p["detected"]),
            "configured_products": sum(1 for p in products if p["configured"]),
            "discovered_services": len(services),
            "monitored_services": len(configured_http),
            "discovered_jobs": len(jobs),
            "configured_jobs": sum(1 for j in jobs if j["configured"]),
        },
    }


# ---------------------------------------------------------------- 一键写入


def _apply_products(product_ids: list[str]) -> int:
    ids = [str(x).strip() for x in (product_ids or []) if str(x).strip()]
    if not ids:
        return 0
    catalog = setup_mod.load_catalog()
    valid = setup_mod.catalog_ids(catalog)
    ids = [x for x in ids if x in valid]
    if not ids:
        return 0
    env_map = _build_env_map(catalog)
    cli_paths = {k: v for k, v in env_map.items() if v}
    acc_path = setup_mod.accounts_file()
    existing = _read_raw_json(acc_path)
    before = {a.get("id") for a in (existing.get("accounts") or []) if isinstance(a, dict)}
    fresh = setup_mod.build_accounts(ids, catalog, cli_paths)
    merged = setup_mod.merge_accounts(existing, fresh) if existing else fresh
    setup_mod.write_json(acc_path, merged)
    after = {a.get("id") for a in (merged.get("accounts") or []) if isinstance(a, dict)}
    return max(0, len(after - before))


def _apply_services(services: list[dict], remove_urls: list[str] | None = None) -> tuple[int, int]:
    """把选中的 HTTP 服务合并写入 ~/.config/tokenbook/ops.json，保留现有体检项。"""
    if not services and not remove_urls:
        return 0, 0
    ops_path = ops_config.home_path()
    raw = _read_raw_json(ops_path)
    checks = list(raw.get("checks")) if isinstance(raw.get("checks"), list) else list(ops_config.DEFAULTS["checks"])

    rm_set = {str(u).strip().rstrip("/") for u in (remove_urls or []) if str(u).strip()}
    removed = 0
    if rm_set:
        kept = []
        for c in checks:
            if c.get("type") == "http" and str(c.get("url") or "").rstrip("/") in rm_set:
                removed += 1
                continue
            kept.append(c)
        checks = kept

    existing_urls = {
        str(c.get("url") or "").rstrip("/")
        for c in checks if isinstance(c, dict) and c.get("type") == "http"
    }
    added = 0
    for item in (services or []):
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        norm = url.rstrip("/")
        if norm in existing_urls:
            continue
        name = str(item.get("name") or url).strip()[:48]
        checks.append({"type": "http", "name": name, "url": url})
        existing_urls.add(norm)
        added += 1

    if added or removed:
        raw["checks"] = checks
        _write_json_atomic(ops_path, raw)
    return added, removed


def _apply_jobs(jobs: list[dict]) -> int:
    """把选中的本机定时任务写入 ~/.config/tokenbook/schedule-meta.json 的「我的项目」组。"""
    if not jobs:
        return 0
    meta_path = schedule_meta.config_path()
    raw = _read_raw_json(meta_path)
    raw.setdefault("schema", schedule_meta.SCHEMA)
    projects = list(raw.get("projects") or [])
    modules = list(raw.get("modules") or [])
    job_map = dict(raw.get("jobs") or {})

    if not any(isinstance(p, dict) and p.get("key") == "mine" for p in projects):
        projects.insert(0, {"key": "mine", "label": "我的项目", "note": "从本机扫描勾选纳入监控的任务"})
    if not any(isinstance(m, dict) and m.get("key") == "mine.jobs" for m in modules):
        modules.insert(0, {"key": "mine.jobs", "project": "mine", "label": "本机定时任务", "note": "已确认关注的系统任务"})

    added = 0
    for item in jobs:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if not label:
            continue
        name = str(item.get("name") or schedule_monitor._short_name(label)).strip()[:48]
        prev = job_map.get(label) if isinstance(job_map.get(label), dict) else {}
        if label not in job_map or prev.get("name") != name:
            job_map[label] = {
                **prev,
                "name": name,
                "module": prev.get("module") or "mine.jobs",
            }
            added += 1

    if added:
        raw["projects"] = projects
        raw["modules"] = modules
        raw["jobs"] = job_map
        _write_json_atomic(meta_path, raw)
        try:
            schedule_monitor.reload_meta()
        except Exception:
            pass
    return added


def apply(selection: dict) -> dict:
    """应用扫描向导里用户勾选的监控项。"""
    if not isinstance(selection, dict):
        raise ValueError("请求体必须是对象")
    p_added = _apply_products(selection.get("products") or [])
    s_added, s_removed = _apply_services(
        selection.get("services") or [],
        selection.get("remove_service_urls") or [],
    )
    j_added = _apply_jobs(selection.get("jobs") or [])

    parts = []
    if p_added:
        parts.append(f"接入 {p_added} 个额度产品")
    if s_added:
        parts.append(f"新增 {s_added} 个服务探活")
    if s_removed:
        parts.append(f"移除 {s_removed} 个服务")
    if j_added:
        parts.append(f"纳管 {j_added} 条定时任务")
    msg = "已更新：" + "、".join(parts) if parts else "配置已经是最新，没有新增项"
    return {
        "ok": True,
        "applied": {
            "products_added": p_added,
            "services_added": s_added,
            "services_removed": s_removed,
            "jobs_added": j_added,
        },
        "message": msg,
    }


# ---------------------------------------------------------------- 零密钥配置导入/导出


def export_profile() -> dict:
    """导出单一可迁移配置（tokenbook-profile/v1），严格剥离所有密钥、Cookie、Webhook。"""
    local_cfg = paths.load_local_config()
    configured = setup_mod.configured_index()
    catalog = setup_mod.load_catalog()
    valid_ids = setup_mod.catalog_ids(catalog)
    products = sorted(pid for pid in configured.keys() if pid in valid_ids)

    ops_loaded = ops_config.load()
    checks = ops_loaded.get("checks") if isinstance(ops_loaded.get("checks"), list) else []
    services = [
        {"name": str(c.get("name") or c.get("url")), "url": str(c["url"])}
        for c in checks if isinstance(c, dict) and c.get("type") == "http" and c.get("url")
    ]
    disk_checks = [
        {k: c[k] for k in ("type", "name", "path", "min_free_pct") if k in c}
        for c in checks if isinstance(c, dict) and c.get("type") in ("disk", "volume")
    ]

    sched_raw = _read_raw_json(schedule_meta.config_path())
    schedule_part = {
        "prefixes": sched_raw.get("prefixes") or [],
        "projects": sched_raw.get("projects") or [],
        "modules": sched_raw.get("modules") or [],
        "jobs": sched_raw.get("jobs") or {},
    }

    return {
        "schema": PROFILE_SCHEMA,
        "exported_at": _now_iso(),
        "secrets_included": False,
        "note": "本文件不含任何 API Key、Cookie、密码或飞书 Webhook，可安全同步到另一台电脑导入。",
        "identity": {
            "display_name": local_cfg.get("display_name") or "",
            "avatar_initial": local_cfg.get("avatar_initial") or "",
        },
        "products": products,
        "services": services,
        "disk_checks": disk_checks,
        "schedule": schedule_part,
    }


def import_profile(profile: dict) -> dict:
    """导入 tokenbook-profile/v1 配置清单，合并写入本机配置（只加不删，绝不覆盖现有密钥）。"""
    if not isinstance(profile, dict):
        raise ValueError("配置必须是 JSON 对象")
    schema = profile.get("schema")
    if schema and schema != PROFILE_SCHEMA:
        raise ValueError(f"不支持的配置格式：{schema}（需要 {PROFILE_SCHEMA}）")

    # 1. 身份（只在当前未命名时填入，避免覆盖新机器主人）
    ident = profile.get("identity") if isinstance(profile.get("identity"), dict) else {}
    cur_cfg = paths.load_local_config()
    identity_set = False
    if ident.get("display_name") and not cur_cfg.get("display_name"):
        paths.save_local_config({
            "display_name": str(ident["display_name"])[:40],
            "avatar_initial": str(ident.get("avatar_initial") or "")[:2],
        })
        identity_set = True

    # 2. 产品 + 服务
    p_added = _apply_products(profile.get("products") or [])
    s_added, _ = _apply_services(profile.get("services") or [])

    # 3. 定时任务分组与别名
    sched = profile.get("schedule") if isinstance(profile.get("schedule"), dict) else {}
    j_added = 0
    if sched and (sched.get("projects") or sched.get("jobs") or sched.get("prefixes")):
        meta_path = schedule_meta.config_path()
        raw = _read_raw_json(meta_path)
        raw.setdefault("schema", schedule_meta.SCHEMA)
        if sched.get("prefixes"):
            merged_pref = list(dict.fromkeys(list(raw.get("prefixes") or []) + list(sched["prefixes"])))
            raw["prefixes"] = merged_pref
        for field in ("projects", "modules"):
            cur_list = list(raw.get(field) or [])
            seen = {x.get("key") for x in cur_list if isinstance(x, dict) and x.get("key")}
            for item in (sched.get(field) or []):
                if isinstance(item, dict) and item.get("key") and item["key"] not in seen:
                    cur_list.append(item)
                    seen.add(item["key"])
            raw[field] = cur_list
        cur_jobs = dict(raw.get("jobs") or {})
        for label, info in (sched.get("jobs") or {}).items():
            if isinstance(info, dict) and label not in cur_jobs:
                cur_jobs[label] = info
                j_added += 1
        raw["jobs"] = cur_jobs
        _write_json_atomic(meta_path, raw)
        try:
            schedule_monitor.reload_meta()
        except Exception:
            pass

    next_steps = []
    if p_added:
        next_steps.append("去「新手导引」第 4 步给新接入的产品登录一次并试读")
    if s_added:
        next_steps.append("去「服务」页确认新导入的服务探活状态")
    next_steps.append("若需要自动定时采集，在本机执行：bash tools/collector/install_schedule.sh")

    return {
        "ok": True,
        "imported": {
            "identity_set": identity_set,
            "products_added": p_added,
            "services_added": s_added,
            "jobs_added": j_added,
        },
        "next_steps": next_steps,
    }


def _cli_print_scan(data: dict) -> None:
    s = data["summary"]
    print(f"\n本机扫描完成（{data['scanned_at']}）")
    print(f"  · 额度产品：检测到 {s['detected_products']} 个本机 CLI，已接入 {s['configured_products']} 个")
    for p in data["products"]:
        if p["detected"] or p["configured"]:
            tag = "已接" if p["configured"] else "检测到"
            print(f"      [{tag}] {p['name']} ({p['id']})  通道={','.join(p['channels'])}")
    print(f"  · 本机 HTTP 服务：发现 {s['discovered_services']} 个，已监控 {s['monitored_services']} 个")
    for svc in data["services"]:
        tag = "已监控" if svc["monitored"] else "新发现"
        print(f"      [{tag}] {svc['suggested_name']}  {svc['url']} (HTTP {svc['http_code']})")
    print(f"  · 本机定时任务：发现 {s['discovered_jobs']} 条，已归类 {s['configured_jobs']} 条")
    for job in data["jobs"][:12]:
        tag = "已归类" if job["configured"] else "未归类"
        print(f"      [{tag}] {job['name']} ({job['label']})  {job['schedule']}")
    ss = data["self_schedule"]
    print(f"  · Tokenbook 自动采集定时任务：{'已装 (' + str(ss['count']) + ' 条)' if ss['installed'] else '未安装 → ' + ss['install_cmd']}\n")


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Tokenbook 本机扫描与零密钥配置导入/导出")
    ap.add_argument("--json", action="store_true", help="输出 JSON（适合脚本或 AI 代理读取）")
    ap.add_argument("--export", metavar="FILE", help="导出零密钥配置清单到文件（- 表示 stdout）")
    ap.add_argument("--import", dest="import_file", metavar="FILE", help="从配置清单导入监控项")
    args = ap.parse_args(argv)

    if args.export:
        prof = export_profile()
        txt = json.dumps(prof, ensure_ascii=False, indent=2) + "\n"
        if args.export == "-":
            print(txt, end="")
        else:
            Path(args.export).expanduser().write_text(txt, encoding="utf-8")
            print(f"已导出零密钥配置：{args.export}")
        return 0

    if args.import_file:
        raw = json.loads(Path(args.import_file).expanduser().read_text(encoding="utf-8"))
        res = import_profile(raw)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    data = scan()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        _cli_print_scan(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
