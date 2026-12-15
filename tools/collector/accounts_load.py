# -*- coding: utf-8 -*-
"""加载采集账户清单：数据目录里的 accounts.json 优先，否则回退到仓库里的示例模板。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from data_path import read_accounts_path  # noqa: E402

COLLECTOR = Path(__file__).resolve().parent
ACCOUNTS_EXAMPLE = COLLECTOR / "accounts.example.json"


def load_accounts_config() -> dict:
    """返回 {note, web, desktop, cli, ...}。本机清单存在且可读时用它，不存在或损坏时用示例。

    本机清单跟账本一起放数据目录；旧版本把它放在仓库 tools/collector/ 下，
    这里仍能读到（迁移之前或迁移失败时），但不再是写入位置。
    """
    candidates = [p for p in (read_accounts_path(), ACCOUNTS_EXAMPLE) if p]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            data.setdefault("web", [])
            data.setdefault("desktop", [])
            data.setdefault("cli", [])
            data.setdefault("subscriptions", [])
            data.setdefault("bills", [])
            return data
    return {"note": "", "web": [], "desktop": [], "cli": [], "subscriptions": [], "bills": []}
