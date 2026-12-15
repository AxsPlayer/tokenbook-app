#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本机配置的本地 Web 服务装成 launchd 常驻服务。

和 Tokenbook 自己的 serve 不同：这些服务各自在独立仓库里，不该为了开机自启
往别人仓库塞 plist 和启动脚本。包装脚本与 plist 统一生成在：

    ~/Library/Application Support/tokenbook/services/<key>.sh
    ~/Library/LaunchAgents/<label>.plist

服务清单放在用户级配置 `~/.config/tokenbook/product-services.json`（不在仓库里），
一条命令装齐，重跑幂等：

    python3 tools/install_product_services.py            # 装/修复清单里的全部服务
    python3 tools/install_product_services.py --dry-run  # 只看会写什么
    python3 tools/install_product_services.py --only app
    python3 tools/install_product_services.py --status   # 只看现在什么状态

为什么经 /bin/bash 中转：macOS TCC 不让 launchd 直接启动的 /usr/bin/python3
读 ~/Documents，而 /bin/bash 有「完全磁盘访问权限」，由它启动的子进程才能读。

端口被占时不硬来：占着的进程如果确实是这个产品自己的（命令里带着同样的入口，
或工作目录对得上），先停掉再装；对不上就中止并说清是谁占的——装不进去事小，
杀了别人正在用的进程事大。
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

HOME = Path.home()
SUPPORT = HOME / "Library" / "Application Support" / "tokenbook" / "services"
AGENTS = HOME / "Library" / "LaunchAgents"
LOGS = HOME / "Library" / "Logs" / "tokenbook"


@dataclass(frozen=True)
class Product:
    key: str
    label: str
    name: str
    port: int
    cwd: Path
    command: tuple[str, ...]
    # 判断「端口上占着的是不是自己人」：命令里必须出现这几个词之一。
    signature: tuple[str, ...] = field(default=())

    @property
    def wrapper(self) -> Path:
        return SUPPORT / f"{self.key}.sh"

    @property
    def plist(self) -> Path:
        return AGENTS / f"{self.label}.plist"

    @property
    def log(self) -> Path:
        return LOGS / f"{self.key}.log"


PRODUCTS: tuple[Product, ...] = ()


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(HOME / ".config")
    return Path(base) / "tokenbook" / "product-services.json"


def _expand_cmd(parts: list[str]) -> tuple[str, ...]:
    out = []
    for i, part in enumerate(parts):
        s = str(part)
        if i == 0 and s.startswith("~"):
            s = str(Path(s).expanduser())
        out.append(s)
    return tuple(out)


def load_products(path: Path | None = None) -> tuple[Product, ...]:
    """从 ~/.config/tokenbook/product-services.json 读取要安装的常驻服务清单。"""
    p = path or config_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ()
    rows = raw.get("products") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    out: list[Product] = []
    for item in rows or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        label = str(item.get("label") or "").strip()
        cmd = item.get("command") or []
        if not key or not label or not isinstance(cmd, list) or not cmd:
            continue
        try:
            port = int(item.get("port"))
        except (TypeError, ValueError):
            continue
        cwd = Path(str(item.get("cwd") or ".")).expanduser()
        sig = tuple(str(x) for x in (item.get("signature") or []) if str(x))
        out.append(Product(
            key=key,
            label=label,
            name=str(item.get("name") or key).strip(),
            port=port,
            cwd=cwd,
            command=_expand_cmd(cmd),
            signature=sig,
        ))
    return tuple(out)


# ---------------------------------------------------------------- 查询


def port_holder(port: int) -> tuple[int, str] | None:
    """谁在监听这个端口。返回 (pid, command)。"""
    try:
        done = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    pids = [p for p in done.stdout.split() if p.strip().isdigit()]
    if not pids:
        return None
    pid = int(pids[0])
    try:
        cmd = subprocess.run(
            ["ps", "-o", "command=", "-p", str(pid)],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        cmd = ""
    return pid, cmd


def listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def loaded(label: str) -> str:
    code = subprocess.run(
        ["launchctl", "print", f"gui/{os.getuid()}/{label}"],
        capture_output=True, text=True,
    )
    return "已加载" if code.returncode == 0 else "未加载"


# ---------------------------------------------------------------- 生成


def wrapper_text(p: Product) -> str:
    cmd = " ".join(sh_quote(a) for a in p.command)
    return (
        "#!/bin/bash\n"
        f"# {p.name}（{p.label}）的 launchd 入口，由 tools/install_product_services.py 生成。\n"
        "# 改启动方式请改那个脚本里的 PRODUCTS，再重跑一次；手改这里会被覆盖。\n"
        "set -u\n"
        f"cd {sh_quote(str(p.cwd))} || exit 1\n"
        f"exec {cmd}\n"
    )


def sh_quote(s: str) -> str:
    if not s or any(c in s for c in " \t'\"$`\\!*?[]{}()<>|&;#~"):
        return "'" + s.replace("'", "'\\''") + "'"
    return s


def plist_payload(p: Product) -> dict:
    return {
        "Label": p.label,
        "ProgramArguments": ["/bin/bash", str(p.wrapper)],
        "WorkingDirectory": str(p.cwd),
        "EnvironmentVariables": {
            "HOME": str(HOME),
            "PATH": f"{HOME}/.local/bin:{HOME}/.local/node/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(p.log),
        "StandardErrorPath": str(p.log),
    }


def write_if_changed(path: Path, data: bytes, mode: int, dry: bool) -> bool:
    if path.exists() and path.read_bytes() == data:
        return False
    if dry:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    return True


def render(p: Product, dry: bool) -> list[str]:
    changed = []
    if write_if_changed(p.wrapper, wrapper_text(p).encode(), 0o755, dry):
        changed.append(str(p.wrapper))
    blob = plistlib.dumps(plist_payload(p))
    if write_if_changed(p.plist, blob, 0o644, dry):
        changed.append(str(p.plist))
    return changed


# ---------------------------------------------------------------- 安装


def free_port(p: Product) -> tuple[bool, str]:
    """端口空出来。占着的如果确认是自己人，停掉；不是就中止。"""
    holder = port_holder(p.port)
    if not holder:
        return True, "端口空闲"
    pid, cmd = holder
    mine = any(sig in cmd for sig in p.signature) and str(p.cwd) in _cwd_of(pid)
    if not mine:
        return False, f"{p.port} 被别的程序占着：pid={pid} {cmd[:90]}"
    try:
        os.kill(pid, 15)
    except OSError as exc:
        return False, f"停不掉旧进程 pid={pid}：{exc}"
    for _ in range(20):
        time.sleep(0.25)
        if not listening(p.port):
            return True, f"停掉旧的自己人 pid={pid}"
    return False, f"pid={pid} 停不下来，端口仍占着"


def _cwd_of(pid: int) -> str:
    try:
        done = subprocess.run(
            ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in done.stdout.splitlines():
        if line.startswith("n"):
            return line[1:]
    return ""


def install(p: Product, dry: bool) -> tuple[bool, str]:
    if not p.cwd.is_dir():
        return False, f"目录不存在：{p.cwd}"

    if dry:
        # dry-run 一个进程都不碰：只看会写哪些文件、端口现在归谁。
        holder = port_holder(p.port)
        note = "端口空闲" if not holder else f"{p.port} 现在被 pid={holder[0]} 占着"
        changed = render(p, True)
        return True, "会写：" + (", ".join(changed) if changed else "无变化") + "；" + note

    ok, note = free_port(p)
    if not ok:
        return False, note

    render(p, False)

    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{p.label}"],
                   capture_output=True, text=True)
    done = subprocess.run(
        ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(p.plist)],
        capture_output=True, text=True,
    )
    if done.returncode != 0:
        return False, f"bootstrap 失败：{(done.stderr or done.stdout).strip()[:160]}"

    for _ in range(30):
        time.sleep(0.5)
        if listening(p.port):
            return True, f"{note}；端口 {p.port} 已就绪"
    return False, f"{note}；已加载但 15 秒内 {p.port} 没起来，看 {p.log}"


def status(p: Product) -> str:
    return (
        f"  {p.name:<8} {p.port:<5} launchd {loaded(p.label):<4} "
        f"端口 {'在听' if listening(p.port) else '空'}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把产品页面装成 launchd 常驻服务")
    ap.add_argument("--dry-run", action="store_true", help="只打印会写什么")
    ap.add_argument("--only", action="append", help="只处理指定 key（可重复）")
    ap.add_argument("--status", action="store_true", help="只看状态")
    args = ap.parse_args(argv)

    products = PRODUCTS or load_products()
    if not products:
        print(f"未配置任何产品服务：请在 {config_path()} 写入产品清单（格式见 docs/operations.md）。", file=sys.stderr)
        return 0
    picked = [p for p in products if not args.only or p.key in args.only]
    if not picked:
        print("没有匹配的产品。可用的 key：" + ", ".join(p.key for p in products), file=sys.stderr)
        return 2

    if args.status:
        for p in picked:
            print(status(p))
        return 0

    bad = 0
    for p in picked:
        ok, note = install(p, args.dry_run)
        mark = "✓" if ok else "✗"
        print(f"{mark} {p.name}（{p.label}，{p.port}）：{note}")
        if not ok:
            bad += 1

    if not args.dry_run:
        print("\n现在状态：")
        for p in picked:
            print(status(p))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
