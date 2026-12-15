#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""服务端口守护：按固定端口探活，没在监听就重新拉起。

launchd 的 KeepAlive 管得了「进程退出了」，管不了下面三种情况：

1. **进程活着，端口没开**——卡在启动、死锁、或者第一步就读不到数据就不吭声地停在那儿。
   KeepAlive 看着「还在跑」，什么也不做，页面就是打不开。
2. **开机时依赖还没就绪**——外接盘挂载晚于 launchd，服务第一次启动失败；
   ThrottleInterval 一到就放弃，之后永远不再试。
3. **launchd 自己把任务判成「不支持」**——一个 plist 写错一次，之后每次开机都静默不起。

这三种都是「配置没问题，服务没起来」。所以要一层旁路：定时探端口，不通就拉。

探测分三种结论，动作完全不同：

- `ok`     端口在监听，且认得出是我们的服务（门牌对）→ 什么都不做；
- `dead`   端口没人监听 → `launchctl kickstart`，等两秒复检；
- `foreign`端口在监听，但门牌不对（别的程序占了）→ **绝不杀**，只报警。
  杀错进程的代价比服务停着大得多：占端口的可能是你正在用的别的东西。

防抖两条：同一个服务 30 分钟内最多拉 3 次（超过就判「起不来，要人看」，
不再动手——脚本改坏了的时候，无限重启只会把日志刷爆）；
拉起时进程还在 running 就用 `kickstart -k`（真卡住了才重建），
进程已经不在就用普通 `kickstart`（别多杀一次）。

用法：

    python3 tools/service_guard.py              # 探一轮，该拉就拉
    python3 tools/service_guard.py --dry-run    # 只看结论，不动手
    python3 tools/service_guard.py --json       # 机器读
    python3 tools/service_guard.py --list       # 打印守护清单

退出码：0 全部正常（含「刚被拉起，现在已经好了」）；2 端口被别人占着，或有服务
反复拉不起来、需要人工看一眼。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

HOME = Path.home()
LOG_DIR = HOME / "Library" / "Logs" / "tokenbook"
STATE_DIR = HOME / "Library" / "Application Support" / "tokenbook"
LOG_PATH = LOG_DIR / "service-guard.log"
STATE_PATH = STATE_DIR / "service-guard.json"
LOCK_PATH = STATE_DIR / "service-guard.lock"

# 同一个服务在窗口内最多拉几次。3 次足够渡过「开机时外接盘晚挂」这种几分钟的窗口
# （间隔 5 分钟 × 3 = 一刻钟），再多就说明不是时序问题，是代码或配置坏了。
RETRY_WINDOW_MIN = 30
RETRY_LIMIT = 3

PROBE_TIMEOUT = 3.0
REVIVE_WAIT = 2.5


@dataclass(frozen=True)
class Service:
    """一个要守的常驻服务。

    `expect` 是这个端口的门牌：响应体里必须出现这串字，才算「是我们的服务」。
    留空表示只要求「有 HTTP 应答」——健康服务回 401 也算活着，它确实在跑。
    """

    label: str
    name: str
    port: int
    path: str = "/"
    expect: str = ""
    needs: str = ""  # 依赖的本机路径（外接盘等），没就绪就不算服务的错

    @property
    def plist(self) -> Path:
        return HOME / "Library" / "LaunchAgents" / f"{self.label}.plist"


# 内置只守本工作台自己（8770）。其余本机常驻服务写在用户级配置
# ~/.config/tokenbook/services.json（不在仓库里，避免把个人项目清单开源出去）。
BUILTIN_SERVICES: tuple[Service, ...] = (
    Service("com.tokenbook.serve", "本工作台", 8770, "/api/meta", "generated_at"),
)
SERVICES: tuple[Service, ...] = BUILTIN_SERVICES


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(HOME / ".config")
    return Path(base) / "tokenbook" / "services.json"


def load_services(path: Path | None = None) -> tuple[Service, ...]:
    """合并内置服务与本机配置 ~/.config/tokenbook/services.json。"""
    p = path or config_path()
    out: list[Service] = list(BUILTIN_SERVICES)
    seen = {s.label for s in out}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return tuple(out)
    rows = raw.get("services") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    for item in rows or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if not label or label in seen:
            continue
        try:
            port = int(item.get("port"))
        except (TypeError, ValueError):
            continue
        if port <= 0:
            continue
        out.append(Service(
            label=label,
            name=str(item.get("name") or label).strip(),
            port=port,
            path=str(item.get("path") or "/"),
            expect=str(item.get("expect") or ""),
            needs=str(item.get("needs") or ""),
        ))
        seen.add(label)
    return tuple(out)


def _active_services() -> tuple[Service, ...]:
    # 单测会 mock SERVICES；未被替换时从本机配置加载完整清单。
    return load_services() if SERVICES is BUILTIN_SERVICES else SERVICES


# ---------------------------------------------------------------- 探测


def _http_code(port: int, path: str, timeout: float) -> tuple[int | None, str]:
    """只用一个裸 socket 发 GET，不引 urllib 的重定向和异常栈。

    返回 (状态码, 响应体前 2KB)。拿不到状态行就算不是 HTTP 服务。
    """
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        "Connection: close\r\n"
        "User-Agent: service-guard\r\n\r\n"
    ).encode()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall(req)
            chunks = []
            while len(chunks) < 64:
                chunk = s.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
                if sum(len(c) for c in chunks) > 2048:
                    break
    except OSError:
        return None, ""
    raw = b"".join(chunks).decode("utf-8", "replace")
    head, _, body = raw.partition("\r\n\r\n")
    first = head.split("\r\n", 1)[0]
    parts = first.split()
    if len(parts) < 2 or not parts[0].startswith("HTTP/"):
        return None, raw[:200]
    try:
        code = int(parts[1])
    except ValueError:
        return None, raw[:200]
    return code, body


def probe(svc: Service) -> tuple[str, str]:
    """返回 (结论, 人话说明)。结论是 ok / dead / foreign / waiting。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        listening = s.connect_ex(("127.0.0.1", svc.port)) == 0

    if not listening:
        # 外接盘还没挂上来时，「服务没起」不是服务的错：它起来也会立刻退出。
        # 这种要说成 waiting，不占重试配额，也不该报警。
        if svc.needs and not Path(svc.needs).exists():
            return "waiting", f"{svc.needs} 还没挂载，先不拉"
        return "dead", f"{svc.port} 没有监听"

    code, body = _http_code(svc.port, svc.path, PROBE_TIMEOUT)
    if code is None:
        return "foreign", f"{svc.port} 有人在听，但不是 HTTP（响应：{body[:60]!r}）"
    if svc.expect and svc.expect not in body:
        return "foreign", f"{svc.port} 回了 {code}，但门牌里没有 {svc.expect!r}"
    return "ok", f"{svc.port} 正常（HTTP {code}）"


# ---------------------------------------------------------------- 拉起


def _launchctl(*args: str) -> tuple[int, str]:
    try:
        done = subprocess.run(
            ["launchctl", *args], capture_output=True, text=True, timeout=15
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return done.returncode, (done.stderr or done.stdout).strip()


def runtime_state(label: str) -> str:
    """running / waiting / not-loaded。

    `launchctl print` 的 state 字段：running 表示进程在；waiting 表示被节流在等；
    整个 label 查不到就是没 bootstrap 进当前会话（重启后最常见的一种「没起来」）。
    """
    uid = os.getuid()
    code, out = _launchctl("print", f"gui/{uid}/{label}")
    if code != 0:
        return "not-loaded"
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("state = "):
            return line.split("=", 1)[1].strip()
    return "unknown"


def revive(svc: Service) -> tuple[bool, str]:
    """让服务重新跑起来。返回 (是否算成功, 说明)。

    进程还在 running 就用 -k 重建（多半是卡死：活着但不监听）；
    不在就用普通 kickstart。plist 没被加载时兜底 bootstrap，因为重启后
    LaunchAgents 偶尔会漏加载——这时候光 kickstart 只会报「找不到服务」。
    """
    state = runtime_state(svc.label)
    # 进程在就 -k 重建；已经不在就直接 kickstart，不必多杀一次。
    target = f"gui/{os.getuid()}/{svc.label}"
    args = ["kickstart", "-k", target] if state == "running" else ["kickstart", target]
    code, out = _launchctl(*args)
    if code != 0 and state == "not-loaded" and svc.plist.exists():
        _launchctl("bootstrap", f"gui/{os.getuid()}", str(svc.plist))
        code, out = _launchctl("kickstart", target)
    if code != 0:
        return False, f"launchctl 失败：{out[:160] or 'exit ' + str(code)}"
    return True, f"已从 {state} 拉起"


# ---------------------------------------------------------------- 状态与日志


def load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", "utf-8")
    tmp.replace(STATE_PATH)


def attempts_within(entry: dict, minutes: int) -> int:
    """窗口内已经拉过几次。时间戳存 epoch 秒，比字符串好算，也不怕时区。"""
    cutoff = time.time() - minutes * 60
    return sum(1 for ts in entry.get("attempts", []) if ts >= cutoff)


def record_attempt(state: dict, label: str) -> dict:
    entry = state.setdefault(label, {"attempts": []})
    keep = [ts for ts in entry.get("attempts", []) if ts >= time.time() - 24 * 3600]
    keep.append(time.time())
    entry["attempts"] = keep[-24:]
    return entry


def clear_attempts(state: dict, label: str) -> None:
    state.pop(label, None)


def log(line: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(f"{stamp} {line}\n")


# ---------------------------------------------------------------- 主流程


def run_once(dry_run: bool) -> dict:
    results = []
    state = load_state()
    changed = False

    for svc in _active_services():
        verdict, note = probe(svc)
        row = {
            "label": svc.label,
            "name": svc.name,
            "port": svc.port,
            "verdict": verdict,
            "note": note,
            "action": "none",
        }

        if verdict == "ok":
            if state.pop(svc.label, None) is not None:
                changed = True
            row["note"] = note
        elif verdict == "waiting":
            row["action"] = "wait"
        elif verdict == "foreign":
            row["action"] = "none"
        else:  # dead
            used = attempts_within(state.get(svc.label, {}), RETRY_WINDOW_MIN)
            if used >= RETRY_LIMIT:
                row["action"] = "give-up"
                row["note"] = (
                    f"{note}；{RETRY_WINDOW_MIN} 分钟内已拉过 {used} 次都没好，"
                    "先不动了，等人工看"
                )
            elif dry_run:
                row["action"] = "would-revive"
            else:
                ok, why = revive(svc)
                state = {**state, svc.label: record_attempt(state, svc.label)}
                changed = True
                if not ok:
                    row["action"] = "revive-failed"
                    row["note"] = why
                else:
                    # 拉起不等于好了：给它两秒，端口真开了才算数。
                    time.sleep(REVIVE_WAIT)
                    after, after_note = probe(svc)
                    if after == "ok":
                        row["action"] = "revived"
                        row["note"] = f"{note}；{why}，现在{after_note}"
                        clear_attempts(state, svc.label)
                    else:
                        row["action"] = "revive-failed"
                        row["note"] = f"{note}；{why}，但两秒后{after_note}"

        results.append(row)

    if changed and not dry_run:
        save_state(state)

    events = [r for r in results if r["action"] != "none"]
    for r in events:
        tag = {
            "revived": "已拉起",
            "revive-failed": "拉起失败",
            "give-up": "停止重试",
            "would-revive": "待拉起",
            "wait": "等依赖",
        }.get(r["action"], r["action"])
        if not dry_run:
            log(f"{tag} {r['name']}（{r['label']}）：{r['note']}")

    return {"checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "services": results}


def exit_code(results: list[dict]) -> int:
    """只有「需要人动手」才非 0。

    刚被拉起但已经好了，不能算失败：任务页把任何非 0 退出码直接标成「失败」，
    而「自动救回来了」不需要人做任何事。给它记一条红色，等于训练自己忽略告警。
    真要追溯「今天被救过几次」，日志里逐条都有。
    """
    needs_human = any(
        r["verdict"] == "foreign" or r["action"] in ("give-up", "revive-failed")
        for r in results
    )
    return 2 if needs_human else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按端口探活，挂了就拉起。")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--dry-run", action="store_true", help="只探不拉")
    parser.add_argument("--list", action="store_true", help="打印守护清单")
    args = parser.parse_args(argv)

    if args.list:
        for svc in _active_services():
            dep = f"（依赖 {svc.needs}）" if svc.needs else ""
            print(f"{svc.port:>6}  {svc.name:<10} {svc.label}{dep}")
        return 0

    # 两个实例同时跑会互相踩：一个刚拉起，另一个看到端口还是空的又拉一次。
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOCK_PATH.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not args.json:
                print("上一轮还没跑完，本次跳过。")
            return 0
        try:
            report = run_once(args.dry_run)
        except Exception as exc:  # noqa: BLE001 - 守护脚本自己崩了也要留个记录
            log(f"守护脚本异常：{exc!r}")
            if args.json:
                print(json.dumps({"error": repr(exc)}, ensure_ascii=False))
            else:
                print(f"守护脚本异常：{exc!r}", file=sys.stderr)
            return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        for r in report["services"]:
            mark = {"ok": "✓", "waiting": "…", "dead": "✗", "foreign": "!"}[r["verdict"]]
            print(f"  {mark} {r['name']:<10} {r['port']:<6} {r['note']}")
        if not any(r["action"] != "none" for r in report["services"]):
            print("  全部正常。")

    return exit_code(report["services"])


if __name__ == "__main__":
    sys.exit(main())
