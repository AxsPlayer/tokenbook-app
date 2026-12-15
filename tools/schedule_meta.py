# -*- coding: utf-8 -*-
"""任务清单的「这一条到底叫什么」——全部来自本机配置，仓库里不留任何人的项目名。

为什么不写在代码里：任务名、项目归属、仓库位置是**这台机器的事实**，不是程序的
逻辑。写进仓库就等于把使用者的产品路线图和数据流一起开源了；换个人用这份代码，
那些名字一条都对不上，却还得先读懂别人的机器才能改。

所以这里只做三件事：

1. **内置一份谁都成立的最小元数据**：本工作台自己的几条任务（采集 / 服务 / 驱动）、
   第三方软件的兜底分组、以及「其他任务」这个筐。不写任何人的产品名。
2. **读本机配置** ``~/.config/tokenbook/schedule-meta.json``，把用户自己的项目、
   子模块、任务名、仓库位置叠上去。文件不存在不影响页面——任务照常列出来，
   只是都落在「其他任务」里。
3. **给一份模板生成器**：扫一遍本机任务，按 label 生成待填的骨架，让用户从
   「27 条我不认识的任务」开始，而不是从空白 JSON 开始。

配置结构（缺字段一律当没有，不报错）：

    {
      "schema": "tokenbook-schedule/v1",
      "prefixes": ["com.yourco."],              # 你自己的任务前缀
      "serve_label": "com.tokenbook.serve",
      "projects": [{"key": "app", "label": "我的产品", "note": "一句话"}],
      "modules":  [{"key": "app.etl", "project": "app", "label": "数据同步", "note": "..."}],
      "repos":    {"app": {"path": "~/code/app", "title": "我的产品"}},
      "repo_titles": {"app-repo": "我的产品"},
      "module_prefixes": {"com.yourco.etl.": "app.etl"},
      "jobs": {
        "com.yourco.etl.daily": {
          "name": "每日增量同步", "note": "它在做什么", "module": "app.etl",
          "repo": "app", "order": 10, "local": "代码在这台机器上，没进仓库"
        }
      }
    }

``projects`` 与 ``modules`` 的数组顺序就是页面上的顺序；``jobs`` 里没写 ``order``
的排在 99，再按名字。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import labels as launchd_labels

SCHEMA = "tokenbook-schedule/v1"
FILE_NAME = "schedule-meta.json"

# 本工作台自己的任务前缀：这是产品身份，不是谁的私有信息。
# 新名字与改名前装好的旧名字都要认——列表里出现一个「com.model-management.x」
# 却被判成别人的任务，是最难查的那种错。
SELF_PREFIX = launchd_labels.SELF_PREFIX
SELF_PREFIXES = launchd_labels.SELF_PREFIXES

# 内置项目与子模块：对任何一台装着这个工作台的机器都成立。
# 顺序即展示顺序；用户配置里的同名 key 会覆盖这里的 label / note。
BUILTIN_PROJECTS = (
    {"key": "workbench", "label": "本工作台", "note": "额度与账单采集，以及这一页自己依赖的服务"},
    {"key": "vendor", "label": "第三方软件", "note": "跟安装包一起进来的更新器与后台服务，不归你维护"},
    {"key": "other", "label": "其他任务", "note": "还没配到项目里的本机任务"},
)

BUILTIN_MODULES = (
    {"key": "workbench.collect", "project": "workbench", "label": "额度与账单采集",
     "note": "网页、CLI 与桌面 App 的额度，分三档跑"},
    {"key": "workbench.runtime", "project": "workbench", "label": "常驻服务",
     "note": "这一页跑在固定端口；抓额度时用本机浏览器驱动"},
    {"key": "vendor.update", "project": "vendor", "label": "自动更新器", "note": "安装包自带的唤醒器，只负责检查更新"},
    {"key": "vendor.proxy", "project": "vendor", "label": "代理与网络", "note": "代理工具的常驻后台服务"},
    {"key": "vendor.input", "project": "vendor", "label": "输入法", "note": "输入法的常驻进程"},
    {"key": "vendor.remote", "project": "vendor", "label": "远程控制", "note": "远程控制软件的后台服务"},
    {"key": "vendor.other", "project": "vendor", "label": "其他后台服务", "note": "装软件时一起进来的常驻进程"},
    {"key": "other.custom", "project": "other", "label": "未归类", "note": "还没写进配置的任务"},
)

# 本工作台自己的任务名。产品内部的名字，跟使用者是谁无关。
# 新旧 label 各登记一份：机器上还装着旧名字的，页面照样显示中文名而不是裸 label。
BUILTIN_JOB_NAMES = {
    f"{launchd_labels.LABEL_PREFIX}.{kind}": name
    for kind, name in (
        ("collect", "额度账单全量（含桌面 App）"),
        ("collect-hourly", "网页与 CLI 额度"),
        ("collect-slow", "账单与订阅到期"),
        ("serve", "工作台服务（当前页面）"),
        ("cuadriver", "浏览器驱动服务"),
    )
}
BUILTIN_JOB_NAMES.update({
    f"{launchd_labels.LEGACY_PREFIX}.{kind}": name
    for kind, name in (
        ("collect", "额度账单全量（含桌面 App）"),
        ("collect-hourly", "网页与 CLI 额度"),
        ("collect-slow", "账单与订阅到期"),
        ("serve", "工作台服务（旧版配置）"),
        ("cuadriver", "浏览器驱动服务"),
    )
})


def config_path() -> Path:
    """配置文件位置。跟账本、显示名同一套配置目录，测试里可用环境变量改道。"""
    override = os.environ.get("TOKENBOOK_CONFIG_DIR")
    base = Path(override).expanduser() if override else Path.home() / ".config" / "tokenbook"
    return base / FILE_NAME


def _as_list(value) -> list:
    return list(value) if isinstance(value, (list, tuple)) else []


def _clean_text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _clean_project(raw: dict) -> dict | None:
    key = _clean_text(raw.get("key"))
    if not key:
        return None
    return {
        "key": key,
        # 没写 label 就用 key：文档里说过「键就是名字」时，页面不该显示一片空白。
        "label": _clean_text(raw.get("label")) or key,
        "note": _clean_text(raw.get("note")),
        # 机器级项目：任务是这台机器的维护，不属于任何一个产品仓库。
        # 页面拿到它就不在项目头上挂仓库标签——「本机维护 → 某个产品仓库」
        # 只会让人以为这一块归那个产品管。
        "machine": bool(raw.get("machine")),
    }


def _clean_module(raw: dict) -> dict | None:
    key = _clean_text(raw.get("key"))
    project = _clean_text(raw.get("project")) or key.split(".", 1)[0]
    if not key:
        return None
    return {
        "key": key,
        "project": project,
        "label": _clean_text(raw.get("label")) or key.split(".")[-1],
        "note": _clean_text(raw.get("note")),
    }


class ScheduleMeta:
    """一份读好的元数据。构造即完成校验，读失败不抛给调用方。"""

    def __init__(self, data: dict | None = None, path: Path | None = None, error: str = ""):
        data = data if isinstance(data, dict) else {}
        self.path = path or config_path()
        self.error = error
        self.schema = _clean_text(data.get("schema")) or SCHEMA
        self.prefixes = tuple(p for p in (_clean_text(x) for x in _as_list(data.get("prefixes"))) if p)
        self.serve_label = _clean_text(data.get("serve_label")) or launchd_labels.label("serve")
        self.repo_titles = {
            str(k): _clean_text(v) for k, v in (data.get("repo_titles") or {}).items()
        } if isinstance(data.get("repo_titles"), dict) else {}

        self.projects = self._merge(
            BUILTIN_PROJECTS,
            [_clean_project(x) for x in _as_list(data.get("projects")) if isinstance(x, dict)],
        )
        self.modules = self._merge(
            BUILTIN_MODULES,
            [_clean_module(x) for x in _as_list(data.get("modules")) if isinstance(x, dict)],
        )
        keys = {m["key"] for m in self.modules}
        # 子模块指向了不存在的项目，页面上那块就挂空——补一个项目出来，别让任务消失。
        for module in self.modules:
            if module["project"] not in {p["key"] for p in self.projects}:
                self.projects.append({
                    "key": module["project"], "label": module["project"], "note": "",
                })
        self.modules = [m for m in self.modules if m["key"] in keys]

        self.repos = {}
        raw_repos = data.get("repos")
        if isinstance(raw_repos, dict):
            for key, val in raw_repos.items():
                if not isinstance(val, dict):
                    continue
                self.repos[str(key)] = {
                    "path": _clean_text(val.get("path")),
                    "title": _clean_text(val.get("title")),
                }

        self.jobs = {}
        raw_jobs = data.get("jobs")
        if isinstance(raw_jobs, dict):
            for label, val in raw_jobs.items():
                if not isinstance(val, dict) or not str(label).strip():
                    continue
                row = {}
                for field in ("name", "note", "module", "repo", "local"):
                    text = _clean_text(val.get(field))
                    if text:
                        row[field] = text
                order = val.get("order")
                if isinstance(order, (int, float)) and not isinstance(order, bool):
                    row["order"] = int(order)
                self.jobs[str(label).strip()] = row

        # 前缀规则：长的优先，否则 "com.x." 会盖住 "com.x.etl."。
        self.module_prefixes = []
        raw_prefixes = data.get("module_prefixes")
        if isinstance(raw_prefixes, dict):
            self.module_prefixes = sorted(
                ((k, _clean_text(v)) for k, v in raw_prefixes.items() if _clean_text(v)),
                key=lambda kv: len(kv[0]),
                reverse=True,
            )

        self.configured = bool(self.jobs or data.get("projects") or data.get("modules"))

    @staticmethod
    def _merge(builtin, custom) -> list[dict]:
        """内置打底、用户配置覆盖，顺序以用户写的为准。

        为什么不「配置存在就整份替换」：那样用户只想给三条任务改名，也得把
        「本工作台」「第三方软件」全抄一遍，抄漏一次页面就少一块。
        为什么顺序听用户的：数组顺序就是页面顺序，把 workbench/vendor 钉死在
        最前面，用户排好的「投资 → 生活 → 自媒体」会被拆散。

        唯一的例外是兜底组（other）：它收的是「没配上的」，永远排最后。
        """
        merged = {row["key"]: dict(row) for row in builtin}
        order = []
        for row in custom:
            if not row:
                continue
            if row["key"] in merged:
                merged[row["key"]].update({k: v for k, v in row.items() if v})
            else:
                merged[row["key"]] = dict(row)
            if row["key"] not in order:
                order.append(row["key"])
        order += [row["key"] for row in builtin if row["key"] not in order]

        def is_tail(key):
            row = merged[key]
            # 项目行没有 project 字段（用 key 兜底），子模块行才有。
            return key == "other" or row.get("project") == "other"

        order.sort(key=is_tail)  # False 在前、True 在后；稳定排序，组内顺序不变
        return [merged[key] for key in order]

    # ---- 查询 ----------------------------------------------------------
    def project_of(self, key: str) -> dict | None:
        return next((p for p in self.projects if p["key"] == key), None)

    def module_of(self, key: str) -> dict | None:
        return next((m for m in self.modules if m["key"] == key), None)

    def job(self, label: str) -> dict:
        return self.jobs.get(label) or {}

    def module_key_for(self, label: str) -> str:
        """先看逐条标注，再看前缀规则。都不中返回空串，由调用方兜底。"""
        explicit = _clean_text(self.job(label).get("module"))
        if explicit and self.module_of(explicit):
            return explicit
        for prefix, module in self.module_prefixes:
            if label.startswith(prefix) and self.module_of(module):
                return module
        return ""

    def repo_for(self, label: str) -> dict | None:
        key = _clean_text(self.job(label).get("repo"))
        return self.repos.get(key) if key else None

    def summary(self) -> dict:
        """给前端的体检信息：配了没有、几个项目、几处对不上。"""
        unknown = [m["key"] for m in self.modules if m["project"] not in {p["key"] for p in self.projects}]
        return {
            "configured": self.configured,
            "path": str(self.path),
            "projects": len(self.projects),
            "modules": len(self.modules),
            "jobs": len(self.jobs),
            "error": self.error,
            "dangling_modules": unknown,
        }


def load(path: Path | None = None) -> ScheduleMeta:
    """读配置。文件不存在是正常状态（第一次用），不是错误。"""
    target = path or config_path()
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ScheduleMeta(None, target)
    except OSError as exc:
        return ScheduleMeta(None, target, f"读不了 {target}：{exc}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return ScheduleMeta(None, target, f"{target.name} 不是合法 JSON（第 {exc.lineno} 行）：{exc.msg}")
    if not isinstance(data, dict):
        return ScheduleMeta(None, target, f"{target.name} 顶层应该是对象")
    return ScheduleMeta(data, target)


def template(jobs: list[dict]) -> dict:
    """按本机实际任务生成一份待填骨架。

    名字先留空、模块先归「未归类」——模板的用处是「让你少打 label」，
    不是替你把名字编出来（编出来的名字看着像事实，反而误导）。
    """
    rows = {}
    for job in jobs:
        label = job.get("label") or ""
        if not label or label.startswith("cron #"):
            continue
        rows[label] = {
            "name": "",
            "note": "",
            # 留空而不是填 other.custom：留空才走内置识别（第三方软件自动归
            # 「自动更新器」），填上就把所有任务都钉进「未归类」了。
            "module": "",
        }
    return {
        "schema": SCHEMA,
        "prefixes": [],
        "serve_label": "com.tokenbook.serve",
        "projects": [dict(p) for p in BUILTIN_PROJECTS],
        "modules": [dict(m) for m in BUILTIN_MODULES],
        "repos": {},
        "repo_titles": {},
        "module_prefixes": {},
        "jobs": rows,
    }


def write_template(path: Path, jobs: list[dict], overwrite: bool = False) -> Path:
    """写模板。默认不覆盖已有配置——那里面是用户手工填的东西。"""
    if path.exists() and not overwrite:
        raise FileExistsError(str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(template(jobs), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


# ------------------------------------------------------------------ 命令行

def _discovered_labels() -> list[dict]:
    """扫一遍本机任务。只在生成模板时用，所以延后导入，避免循环引用。"""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import schedule_monitor
    return schedule_monitor.discover_jobs()["jobs"]


def _report(meta: ScheduleMeta, rows=None) -> list[str]:
    """体检结果。返回给人看的行，不抛异常。"""
    lines = [f"配置：{meta.path}"]
    if meta.error:
        lines.append(f"  ✗ {meta.error}")
    if not meta.configured:
        lines.append("  还没有配置：任务会按 label 自动命名，分组只有「本工作台 / 第三方软件」。")
        lines.append("  先生成模板：python3 tools/schedule_meta.py --init")
    lines.append(f"  项目 {len(meta.projects)} 个 · 子模块 {len(meta.modules)} 个 · 任务 {len(meta.jobs)} 条")
    module_keys = {m["key"] for m in meta.modules}
    project_keys = {p["key"] for p in meta.projects}
    bad = []
    for label, row in meta.jobs.items():
        if row.get("module") and row["module"] not in module_keys:
            bad.append(f"  ✗ {label} 指向不存在的子模块 {row['module']}")
        if row.get("repo") and row["repo"] not in meta.repos:
            bad.append(f"  ✗ {label} 指向不存在的仓库 {row['repo']}")
    for module in meta.modules:
        if module["project"] not in project_keys:
            bad.append(f"  ✗ 子模块 {module['key']} 指向不存在的项目 {module['project']}")
    for key, repo in meta.repos.items():
        path = Path(repo["path"]).expanduser() if repo["path"] else None
        if path and not (path / ".git").exists():
            bad.append(f"  ! 仓库 {key} 的路径不是 git 仓库：{repo['path']}")
    lines += bad or ["  ✓ 没有指向不存在项的条目"]
    if rows is not None:
        known = set(meta.jobs)
        unknown = [j["label"] for j in rows if j["label"] not in known]
        if unknown:
            lines.append(f"  · 本机还有 {len(unknown)} 条任务没写进配置（照常监控，只是名字自动生成）")
    return lines


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        prog="schedule_meta.py",
        description="本机任务清单的元数据：项目名、任务名、仓库位置。",
    )
    parser.add_argument("--init", action="store_true", help="按本机实际任务生成一份待填模板")
    parser.add_argument("--check", action="store_true", help="只体检，不写文件")
    parser.add_argument("--path", default="", help="换一个配置文件（默认 ~/.config/tokenbook/schedule-meta.json）")
    parser.add_argument("--force", action="store_true", help="配合 --init：覆盖已有配置")
    args = parser.parse_args(argv)

    target = Path(args.path).expanduser() if args.path else config_path()
    rows = _discovered_labels()

    if args.init:
        try:
            write_template(target, rows, overwrite=args.force)
        except FileExistsError:
            print(f"{target} 已经存在，没有覆盖。要重写就加 --force（会丢掉手填的名字）。")
            return 1
        print(f"已生成模板：{target}")
        print(f"里面列了 {len([r for r in rows if not (r.get('label') or '').startswith('cron #')])} 条任务，name 留空——")
        print("填上名字、把 module 指到你的项目，然后刷新页面即可（不用重启服务）。")
        return 0

    loaded = load(target)
    for line in _report(loaded, rows):
        print(line)
    if args.check and loaded.error:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
