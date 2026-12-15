# -*- coding: utf-8 -*-
"""运维配置：任务契约、告警通道、外部心跳、系统体检项。

两处来源，后者覆盖前者（逐键合并，jobs 按 label 合并）：

1. ``~/.config/tokenbook/ops.json``      本机长期配置
2. 仓库根 ``ops.local.json``            本机覆盖（已被 .gitignore 排除）

两份都不存在时一切照常——只是没有契约（按默认规则判）、没有告警通道、没有心跳，
页面会如实写「未配置」。仓库里只有 ``tools/ops.example.json`` 这份模板。

结构：

    {
      "notify":    {"feishu_webhook": "", "feishu_secret": "", "escalate_after_minutes": 60,
                    "digest_at": "09:00", "quiet": ["01:00", "08:00"]},
      "heartbeat": {"enabled": False, "url": "", "every_minutes": 30},
      "heal":      {"enabled": true, "max_per_hour": 3},
      "checks":    [{"type": "disk", "path": "/", "min_free_pct": 15}, ...],
      "jobs":      {"com.x.y": {"name": "中文名", "contract": {...}}}
    }
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_PATH = ROOT / "ops.local.json"

DEFAULTS = {
    "notify": {
        # page：只在「今天」页提示，不推任何外部通道（也不提醒你去配）；feishu：推飞书
        "channel": "page",
        "feishu_webhook": "",
        "feishu_secret": "",
        "escalate_after_minutes": 60,
        "digest_at": "09:00",       # 北京时间
        "quiet": [],                # ["01:00", "08:00"] 北京时间，安静时段只攒不推（心跳丢失除外）
    },
    "heartbeat": {"enabled": False, "url": "", "every_minutes": 30},
    "heal": {"enabled": True, "max_per_hour": 3},
    "checks": [
        {"type": "disk", "name": "系统盘", "path": "/", "min_free_pct": 15},
        {"type": "ports", "name": "监听端口"},
        {"type": "sleep", "name": "睡眠与唤醒"},
        {"type": "logins", "name": "采集登录态"},
        {"type": "channels", "name": "直连渠道登录态", "probe_every_hours": 24},
    ],
    "jobs": {},
}


def home_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "tokenbook" / "ops.json"


def _read(path: Path):
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, ""
    except OSError as exc:
        return None, f"读不了 {path}：{exc}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"{path.name} 不是合法 JSON（第 {exc.lineno} 行）：{exc.msg}"
    if not isinstance(data, dict):
        return None, f"{path.name} 顶层必须是对象"
    return data, ""


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for key, val in (over or {}).items():
        if key == "jobs" and isinstance(val, dict):
            jobs = {k: dict(v) for k, v in (out.get("jobs") or {}).items() if isinstance(v, dict)}
            for label, row in val.items():
                if isinstance(row, dict):
                    jobs[label] = {**jobs.get(label, {}), **row}
            out["jobs"] = jobs
        elif key == "checks" and isinstance(val, list):
            out["checks"] = [c for c in val if isinstance(c, dict) and c.get("type")]
        elif isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = {**out[key], **val}
        else:
            out[key] = val
    return out


_lock = threading.Lock()
_cache = {"stamp": None, "cfg": None}


def _stamp(path: Path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def load(home: Path | None = None, local: Path | None = None) -> dict:
    home = home or home_path()
    local = local or LOCAL_PATH
    monitor_only = os.environ.get('TOKENBOOK_READ_ONLY') == '1'
    stamp = (_stamp(home), _stamp(local), str(home), str(local), monitor_only)
    with _lock:
        if _cache["cfg"] is not None and _cache["stamp"] == stamp:
            return _cache["cfg"]
    cfg = json.loads(json.dumps(DEFAULTS))
    errors, sources = [], []
    for path in (home, local):
        data, err = _read(path)
        if err:
            errors.append(err)
        if data is not None:
            sources.append(str(path))
            cfg = _merge(cfg, data)
    if monitor_only:
        cfg['heal'] = {**cfg['heal'], 'enabled': False}
        cfg['checks'] = [c for c in cfg['checks'] if c.get('type') != 'channels']
        cfg['heartbeat']['enabled'] = False
        cfg['notify']['channel'] = 'page'
    cfg["_meta"] = {"sources": sources, "errors": errors, "home": str(home), "local": str(local)}
    with _lock:
        _cache["stamp"] = stamp
        _cache["cfg"] = cfg
    return cfg


def job_conf(cfg: dict, label: str) -> dict:
    return (cfg.get("jobs") or {}).get(label) or {}


def summary(cfg: dict) -> dict:
    notify = cfg.get("notify") or {}
    hb = cfg.get("heartbeat") or {}
    jobs = cfg.get("jobs") or {}
    return {
        "sources": cfg.get("_meta", {}).get("sources", []),
        "errors": cfg.get("_meta", {}).get("errors", []),
        "home": cfg.get("_meta", {}).get("home"),
        "local": cfg.get("_meta", {}).get("local"),
        "channel": notify.get("channel") or "page",
        "notify_configured": bool(notify.get("feishu_webhook")),
        "heartbeat_configured": bool(hb.get("url")) and hb.get("enabled", True) is not False,
        "contracts": sum(1 for row in jobs.values() if isinstance(row, dict) and row.get("contract")),
        "heal_enabled": bool((cfg.get("heal") or {}).get("enabled", True)),
    }
