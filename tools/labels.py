# -*- coding: utf-8 -*-
"""launchd 任务的 label —— 只在这一个地方定义。

为什么收拢：这五个 label 之前散在十九个文件里，改一次名要动十九处，漏一处就是
「任务明明在跑，监控却看不见它」。更麻烦的是机器上已经装好的 plist 还叫旧名字：
代码不能直接认新名字，否则会把正在跑的服务当成别人的任务。

所以这里做两件事：

1. 新名字只写一次（``LABEL_PREFIX``），别处一律 ``label()`` 取，不许再抄字符串。
2. 认 label 时**先看机器上实际装了哪个**：装了新的用新的，只有旧的就用旧的。
   换机器、换版本、装了一半的情况都不会把任务认丢。

命令行（给 shell 脚本用，避免 shell 里再抄一遍）：

    python3 tools/labels.py all              # 五个新 label
    python3 tools/labels.py serve            # 这台机器上实际生效的那一个
    python3 tools/labels.py serve --new      # 新名字，不管装没装（安装脚本用）
    python3 tools/labels.py serve --legacy   # 改名前的旧名字（安装时用来清掉旧任务）
    python3 tools/labels.py --log-dir        # 日志目录
"""

from __future__ import annotations

import sys
from pathlib import Path

# 产品身份：跟仓库名一致。旧前缀只用于兼容已经装在机器上的 plist。
LABEL_PREFIX = "com.tokenbook"
LEGACY_PREFIX = "com.model-management"

# 日志目录同理：新装的一律写 tokenbook，旧机器上已有 model-management 的继续用。
LOG_DIR_NAME = "tokenbook"
LEGACY_LOG_DIR_NAME = "model-management"

SELF_PREFIX = LABEL_PREFIX + "."           # 兼容旧调用点（只认新名字的场合）
SELF_PREFIXES = (LABEL_PREFIX + ".", LEGACY_PREFIX + ".")

KINDS = ("serve", "collect", "collect-hourly", "collect-slow", "cuadriver")


def label(kind: str) -> str:
    """新 label。kind 不带前缀，例如 ``serve``。"""
    if kind not in KINDS:
        raise ValueError(f"未知任务种类：{kind}（可选：{', '.join(KINDS)}）")
    return f"{LABEL_PREFIX}.{kind}"


def legacy_label(kind: str) -> str:
    if kind not in KINDS:
        raise ValueError(f"未知任务种类：{kind}（可选：{', '.join(KINDS)}）")
    return f"{LEGACY_PREFIX}.{kind}"


def candidates(kind: str) -> tuple[str, ...]:
    """从新到旧。"""
    return (label(kind), legacy_label(kind))


def agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def plist_path(kind: str) -> Path:
    """机器上实际存在的那个 plist；都没有时给新名字的路径（给安装脚本用）。"""
    for name in candidates(kind):
        path = agents_dir() / f"{name}.plist"
        if path.is_file():
            return path
    return agents_dir() / f"{label(kind)}.plist"


def active_label(kind: str) -> str:
    """这台机器上这个任务实际叫的名字。

    以 plist 文件名为准，不看 launchctl 输出：没加载但已经装好的 plist 同样算数，
    那种情况正需要按它的名字去 bootstrap。
    """
    stem = plist_path(kind).stem
    return stem if stem in candidates(kind) else label(kind)


def log_dir() -> Path:
    """日志目录：已有的沿用旧的，避免历史日志突然断在半路；新机器用新名字。"""
    base = Path.home() / "Library" / "Logs"
    legacy = base / LEGACY_LOG_DIR_NAME
    new = base / LOG_DIR_NAME
    if legacy.is_dir() and not new.is_dir():
        return legacy
    return new


def _main(argv: list[str]) -> int:
    if "--log-dir" in argv:
        print(log_dir())
        return 0
    legacy = "--legacy" in argv
    want_new = "--new" in argv
    kinds = [a for a in argv if not a.startswith("-")]
    if not kinds or kinds == ["all"]:
        kinds = list(KINDS)
    try:
        for kind in kinds:
            if legacy:
                print(legacy_label(kind))
            else:
                print(label(kind) if want_new else active_label(kind))
    except ValueError as exc:      # 名字写错时给一句人话，别甩 traceback 给 shell 脚本
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
