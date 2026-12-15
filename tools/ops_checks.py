# -*- coding: utf-8 -*-
"""机器级体检：磁盘、外接盘、网络出口、文件新鲜度、监听端口、睡眠、额度消耗异常。

每一项返回同一个形状，页面和告警一视同仁：

    {"id": "check:disk:/", "type": "disk", "name": "系统盘",
     "triage": "ok|watch|human", "status": "ok|warn|fail|skip",
     "summary": "剩 82 GB（18%）", "detail": "...", "checked_at": iso}

为什么放在任务监控旁边：定时任务挂掉的头号原因不是代码，是环境——外接盘没挂、
磁盘满了、代理出口断了、Mac 睡着了。只看退出码，永远是在事后猜。
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOOPBACK = ("127.0.0.1", "::1", "[::1]", "localhost")
# macOS 自带、本来就对局域网开放的进程：隔空播放接收器、接力、共享。不是你的服务。
SYSTEM_LISTENERS = ("ControlCe", "rapportd", "sharingd", "AirPlayXP", "remoted", "launchd",
                    "mDNSRespo", "netbiosd", "WiFiAgent", "identitys", "IDECacheD")


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _row(check, status, summary, detail="", triage=None, **extra):
    triage = triage or {"ok": "ok", "skip": "watch", "warn": "watch", "fail": "human"}[status]
    row = {
        "id": f"check:{check.get('type')}:{check.get('path') or check.get('url') or check.get('name') or ''}",
        "type": check.get("type"),
        "name": check.get("name") or check.get("type"),
        "status": status,
        "triage": triage,
        "summary": summary,
        "detail": detail,
        "checked_at": _iso(_now()),
    }
    row.update(extra)
    return row


def _fmt_bytes(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


# ---------------------------------------------------------------- 各项


def check_disk(c):
    path = os.path.expanduser(c.get("path") or "/")
    try:
        usage = shutil.disk_usage(path)
    except OSError as exc:
        return _row(c, "fail", "读不到磁盘", str(exc))
    pct = usage.free / usage.total * 100 if usage.total else 0
    need = float(c.get("min_free_pct") or 15)
    text = f"剩 {_fmt_bytes(usage.free)}（{pct:.1f}%）"
    if pct < need / 2:
        gap = _fmt_bytes(usage.total * need / 200 - usage.free)
        return _row(c, "fail", text, f"低于 {need / 2:g}% 严重告警线，日志和备份可能写入失败。还需约 {gap} 可用空间才能退出严重告警。", free_pct=round(pct, 1))
    if pct < need:
        return _row(c, "warn", text, f"低于 {need:.0f}%，该清一清了", free_pct=round(pct, 1))
    return _row(c, "ok", text, free_pct=round(pct, 1))


def check_volume(c):
    path = os.path.expanduser(c.get("path") or "")
    if not path:
        return _row(c, "skip", "没写路径")
    if not os.path.exists(path):
        return _row(c, "fail", "没挂载", f"{path} 不存在：依赖它的服务和任务都会失败")
    if path.startswith("/Volumes/") and not os.path.ismount(path):
        return _row(c, "fail", "只剩空目录", f"{path} 存在但不是挂载点，外接盘多半没接上")
    if not os.access(path, os.W_OK):
        return _row(c, "fail", "只读", f"{path} 写不进去")
    try:
        usage = shutil.disk_usage(path)
        pct = usage.free / usage.total * 100 if usage.total else 0
        text = f"已挂载 · 剩 {_fmt_bytes(usage.free)}（{pct:.0f}%）"
        if pct < float(c.get("min_free_pct") or 10):
            return _row(c, "warn", text, "空间不多了")
        return _row(c, "ok", text)
    except OSError:
        return _row(c, "ok", "已挂载")


def check_http(c, timeout=6.0):
    url = c.get("url")
    if not url:
        return _row(c, "skip", "没写地址")
    handlers = []
    if c.get("proxy"):
        handlers.append(urllib.request.ProxyHandler({"http": c["proxy"], "https": c["proxy"]}))
    opener = urllib.request.build_opener(*handlers)
    started = time.monotonic()
    code = None
    try:
        with opener.open(urllib.request.Request(url, method="GET", headers={"User-Agent": "tokenbook-ops"}),
                         timeout=float(c.get("timeout") or timeout)) as resp:
            code = resp.status
    except urllib.error.HTTPError as exc:
        code = exc.code
    except Exception as exc:  # noqa: BLE001 - 网络错误种类太多，统一当不通
        ms = int((time.monotonic() - started) * 1000)
        return _row(c, "fail", "不通", f"{type(exc).__name__}: {str(exc)[:160]}", ms=ms)
    ms = int((time.monotonic() - started) * 1000)
    expect = c.get("expect_status")
    if c.get("any_status") or (expect is None and code and code < 500) or code == expect:
        slow = ms > int(c.get("slow_ms") or 4000)
        return _row(c, "warn" if slow else "ok", f"HTTP {code} · {ms}ms", "响应偏慢" if slow else "", ms=ms)
    return _row(c, "fail", f"HTTP {code}", f"期望 {expect or '< 500'}", ms=ms)


def check_file_fresh(c):
    raw = os.path.expanduser(c.get("path") or "")
    if not raw:
        return _row(c, "skip", "没写路径")
    files = [p for p in glob.glob(raw) if os.path.exists(p)] if any(ch in raw for ch in "*?[") else ([raw] if os.path.exists(raw) else [])
    if not files:
        return _row(c, "fail", "找不到文件", raw)
    newest = max(files, key=lambda p: os.stat(p).st_mtime)
    age_h = (time.time() - os.stat(newest).st_mtime) / 3600
    limit = float(c.get("max_age_hours") or 26)
    text = f"{age_h:.1f} 小时前更新"
    if age_h > limit:
        return _row(c, "fail", text, f"超过 {limit:.0f} 小时没更新：{newest}", age_hours=round(age_h, 1))
    return _row(c, "ok", text, newest, age_hours=round(age_h, 1))


def check_expires(c):
    """已知会过期的东西（OAuth、API key、证书、年付会员）：提前几天提醒。"""
    at = c.get("expires_at")
    try:
        when = datetime.fromisoformat(str(at))
    except (TypeError, ValueError):
        return _row(c, "skip", "没写到期时间")
    if not when.tzinfo:
        when = when.replace(tzinfo=timezone.utc)
    days = (when - _now()).total_seconds() / 86400
    warn = float(c.get("warn_days") or 3)
    if days < 0:
        return _row(c, "fail", "已过期", f"{when.date()} 到期")
    if days < warn:
        return _row(c, "warn", f"{days:.1f} 天后到期", f"{when.date()} 到期，提前续上")
    return _row(c, "ok", f"{days:.0f} 天后到期")


def _run(cmd, timeout=10):
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""


def parse_lsof_listen(text):
    """lsof -nP -iTCP -sTCP:LISTEN 的输出 → [{cmd, pid, addr, port}]。"""
    rows = []
    for line in (text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 9:
            continue
        name = parts[8] if parts[-1] != "(LISTEN)" else parts[-2]
        m = re.match(r"^(.*):(\d+)$", name)
        if not m:
            continue
        rows.append({"cmd": parts[0], "pid": int(parts[1]) if parts[1].isdigit() else None,
                     "addr": m.group(1), "port": int(m.group(2))})
    return rows


def allowed_ports(raw):
    """`allow_ports` 里既认端口数字，也认 {port, why}——写不清理由的允许清单等于没记。

    写成对象是为了让「为什么允许它对局域网开放」留在配置里：半年后看到 8790 开着，
    没人记得那是因为 iPhone 要往这台机器推健康数据。
    """
    out = {}
    for item in raw or []:
        if isinstance(item, dict):
            port = item.get("port")
            if isinstance(port, int) and not isinstance(port, bool):
                out[port] = str(item.get("why") or item.get("reason") or "").strip()
        elif isinstance(item, int) and not isinstance(item, bool):
            out[item] = ""
    return out


def check_ports(c):
    code, out = _run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"], timeout=8)
    if code == 127:
        return _row(c, "skip", "本机没有 lsof")
    rows = parse_lsof_listen(out)
    allowed = allowed_ports(c.get("allow_ports"))
    exposed = {}
    open_allowed = {}
    for r in rows:
        if r["addr"] in LOOPBACK:
            continue
        if r["port"] in allowed:
            open_allowed.setdefault(r["port"], r)
            continue
        if r["cmd"].startswith(SYSTEM_LISTENERS):
            continue
        exposed.setdefault((r["cmd"], r["port"]), r)
    if not exposed:
        detail = f"{len(rows)} 个监听，全部只绑本机或系统服务"
        if open_allowed:
            bits = [f"{p}（{allowed[p]}）" if allowed.get(p) else str(p) for p in sorted(open_allowed)]
            detail += f"；{len(bits)} 个对局域网开放的在允许清单：{'、'.join(bits)}"
            silent = [str(p) for p in sorted(allowed) if p not in open_allowed]
            if silent:
                detail += f"；清单里 {'、'.join(silent)} 现在没在听"
        return _row(c, "ok", f"{len(rows)} 个监听，没有未登记的对外端口", detail)
    items = sorted(exposed.values(), key=lambda r: r["port"])
    text = "、".join(f"{r['cmd']}:{r['port']}" for r in items[:6])
    return _row(c, "warn", f"{len(items)} 个端口对局域网开放", f"{text}。如果不是故意的，改成只绑 127.0.0.1；是故意的就写进 allow_ports",
                exposed=[{"cmd": r["cmd"], "port": r["port"], "addr": r["addr"]} for r in items])


_SLEEP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} [+-]\d{4})\s+(Sleep|Wake|DarkWake)\s", re.M)


def parse_pmset_log(text, now=None, hours=24):
    """pmset -g log → 近 N 小时的睡眠段 [(开始, 结束)]。DarkWake 不算醒（盖着盖子的维护唤醒）。"""
    now = now or _now()
    since = now - timedelta(hours=hours)
    events = []
    for m in _SLEEP_RE.finditer(text or ""):
        try:
            t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S %z")
        except ValueError:
            continue
        events.append((t, m.group(2)))
    spans, start = [], None
    for t, kind in events:
        if kind == "Sleep":
            start = start or t
        elif kind == "Wake" and start:
            if t >= since:
                spans.append((max(start, since), t))
            start = None
    if start and start < now:
        spans.append((max(start, since), now))
    return spans


def check_sleep(c):
    code, out = _run(["pmset", "-g", "log"], timeout=15)
    if code == 127 or not out:
        return _row(c, "skip", "读不到睡眠记录")
    spans = parse_pmset_log(out[-400_000:])
    if not spans:
        return _row(c, "ok", "近 24 小时没睡过")
    longest = max(spans, key=lambda s: s[1] - s[0])
    hours = (longest[1] - longest[0]).total_seconds() / 3600
    total = sum((b - a).total_seconds() for a, b in spans) / 3600
    text = f"近 24 小时睡了 {len(spans)} 次，共 {total:.1f} 小时"
    limit = float(c.get("max_sleep_hours") or 3)
    if hours > limit:
        return _row(c, "warn", text, f"最长一次 {hours:.1f} 小时（{longest[0].astimezone().strftime('%m-%d %H:%M')} 起），这段时间里的定时任务都不会跑",
                    spans=[[_iso(a), _iso(b)] for a, b in spans])
    return _row(c, "ok", text, spans=[[_iso(a), _iso(b)] for a, b in spans])


# 一次落差最多能代表多久的消耗：小时档 1 小时、每日档 24 小时，留点余量。
# 超过这个跨度的一段落差没有归属日——采集断了四天，回来一看掉了 57 个百分点，
# 那不是「今天用掉的」，把它算进近 24 小时就是一个 ×20.9 的假警报。
MAX_SPEND_GAP = timedelta(hours=26)


def burn_spikes(series, ratio=1.5, now=None):
    """额度消耗异常：近 24 小时消耗 > 之前 7 天日均 × ratio。

    只算「下降」：回满、充值是上升，不算消耗。样本少于两天的账户不判。
    跨度过大的一段（见 MAX_SPEND_GAP）两边都不算：它的时刻无法归属，
    算进哪一天都是编。
    """
    now = now or _now()
    day = now - timedelta(days=1)
    week = now - timedelta(days=8)
    out = []
    for s in series or []:
        pts = []
        for p in s.get("points") or []:
            try:
                t = datetime.fromisoformat(str(p[0]))
                v = float(p[1])
            except (TypeError, ValueError, IndexError):
                continue
            if not t.tzinfo:
                t = t.replace(tzinfo=timezone.utc)
            pts.append((t, v))
        pts.sort()
        if len(pts) < 3 or pts[0][0] > now - timedelta(days=2):
            continue
        recent = prior = 0.0
        prior_start = None
        for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
            drop = v0 - v1
            if drop <= 0:
                continue
            if (t1 - t0) > MAX_SPEND_GAP:
                continue
            if t1 >= day:
                recent += drop
            elif t1 >= week:
                prior += drop
                prior_start = prior_start or t0
        if not prior or not prior_start:
            continue
        days = max(1.0, (day - prior_start).total_seconds() / 86400)
        avg = prior / days
        current = pts[-1][1]
        if avg > 0 and recent > avg * ratio and recent >= max(current, 1) * 0.02:
            out.append({"id": s.get("id"), "name": s.get("name") or s.get("id"), "unit": s.get("unit") or "",
                        "recent": round(recent, 2), "avg": round(avg, 2), "times": round(recent / avg, 1)})
    return sorted(out, key=lambda r: -r["times"])


def check_spend(c, spend_source=None):
    if spend_source is None:
        return _row(c, "skip", "没有额度序列")
    try:
        data = spend_source() or {}
    except Exception as exc:  # noqa: BLE001
        return _row(c, "skip", "额度序列读不了", str(exc)[:160])
    if data.get("example"):
        return _row(c, "skip", "示例账本不判")
    spikes = burn_spikes(data.get("series") or [], float(c.get("ratio") or 1.5))
    if not spikes:
        return _row(c, "ok", "近 24 小时消耗都在平常范围")
    top = spikes[0]
    text = "、".join(f"{s['name']} ×{s['times']}" for s in spikes[:3])
    return _row(c, "warn", f"{len(spikes)} 个账户消耗异常", f"{text}（近 24 小时 / 之前日均）。如果不是你在大量使用，查一下是不是有脚本失控",
                spikes=spikes, top=top)


def _run_rows(run_dir):
    """一轮的逐账户结果（``extracted.json``）。

    既收 ``scratch/collect/<轮次>/`` 的正式采集，也收 ``scratch/probe/<时间>/`` 的手动试读：
    试读只跑规则、只盯几个账户，但它就是用户登录完之后亲手按下的那次检测，
    是当时最硬的证据。
    """
    import json
    p = Path(str(run_dir))
    if not p.is_absolute():
        p = Path(__file__).resolve().parents[1] / "scratch" / "collect" / str(run_dir)
    try:
        rows = json.loads((p / "extracted.json").read_text("utf-8"))
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _evidence_dirs(max_runs=40, base=None):
    """登录态的证据来源，按时间倒序：正式采集轮次 + 手动试读。

    两边目录名都是 ``%Y%m%d-%H%M%S``，放一起排序就是「最近发生了什么」。
    试读不进 ``scratch/collect``：那里是采集轮次池，``prune_scratch`` 会按 tier 删、
    ``_latest_full_rows`` 会把它当「今天跑完了」，混进去会污染补跑守门。
    """
    base = Path(base) if base is not None else Path(__file__).resolve().parents[1] / "scratch"
    found = []
    for sub in ("collect", "probe"):
        try:
            found.extend(d for d in (base / sub).iterdir() if d.is_dir() and d.name[:1].isdigit())
        except OSError:
            continue
    found.sort(key=lambda d: d.name, reverse=True)
    return found[:max_runs]


def _latest_full_rows(min_rows=5):
    """最近一轮「真把账户都试了一遍」的结果。

    只试了两三个账户的轮次（被打断、分档轮）不能代表登录态；更不能退回很久以前的
    完整轮——那会把「现在掉登录」说成「都正常」。
    """
    root = Path(__file__).resolve().parents[1] / "scratch" / "collect"
    try:
        dirs = sorted((d for d in root.iterdir() if d.is_dir() and d.name[:1].isdigit()), reverse=True)
    except OSError:
        return [], None
    for d in dirs[:60]:
        rows = _run_rows(d.name)
        if len([r for r in rows if isinstance(r, dict)]) >= min_rows:
            return rows, d.name
    return [], None


def _is_definite_row(r: dict) -> bool:
    """这一行算不算「这个账户此刻的定论」。

    - 读到了值：有余额，当然算。
    - 明确是登录框：掉登录，算。
    - 页面开了、不是登录页、只是规则没认出字段（``login_required=False``）：算「没掉登录」。
      漏掉最后一种，用户登录好了、页面也打开了，面板会一直拿几天前那条「未登录」当现状，
      继续催他去登录一个已经登好的账户。
    """
    return (
        r.get("status") == "未登录"
        or r.get("login_required") is False
        or (r.get("value") is not None and r.get("status") != "未核验")
    )


def _configured_account_ids():
    """采集清单里现在还有哪些账户。

    摘掉一个产品之后，它的旧证据还躺在 scratch 里；``_latest_status_rows`` 取
    「每个账户最近一次定论」，那个已经被删掉的账户永远没有更新的一轮，于是
    「掉登录」会一直挂着它——用户已经把产品从账本里删了，面板还在催他去登录。
    清单读不到就返回 None，宁可不筛，也不能因为读配置失败把真问题藏起来。
    """
    import sys

    here = Path(__file__).resolve().parent
    if str(here / "collector") not in sys.path:
        sys.path.insert(0, str(here / "collector"))
    try:
        from accounts_load import load_accounts_config
    except Exception:  # noqa: BLE001
        return None
    try:
        cfg = load_accounts_config() or {}
    except Exception:  # noqa: BLE001
        return None
    ids = set()
    for ch in ("web", "cli", "desktop"):
        for acc in cfg.get(ch) or []:
            if isinstance(acc, dict) and acc.get("id"):
                ids.add(str(acc["id"]))
    return ids or None


def _latest_status_rows(max_runs=40, base=None):
    """每个账户各取「最近一次有定论」的那一行：读到了值，或者明确是登录框。

    被打断的轮次里没抓到的账户（「本轮没有抓到这个账户的页面」）不算定论——
    否则一轮半途而废的采集会把掉登录的账户说成没事，也会把刚登好的说成还掉着。
    手动试读（``scratch/probe``）同一批证据里一起排序：用户登录完点的那次试读，
    必须能盖掉之前那条「未登录」，否则面板永远在催一件已经做完的事。
    """
    seen = {}
    for d in _evidence_dirs(max_runs, base=base):
        for r in _run_rows(d):
            if not isinstance(r, dict) or not r.get("id") or r["id"] in seen:
                continue
            if _is_definite_row(r):
                seen[r["id"]] = r
    return list(seen.values())


def _lost_since(lost_ids):
    """这批账户从哪一轮起一直是「未登录」：往回翻，直到有一轮里它们不全是未登录。"""
    import json
    root = Path(__file__).resolve().parents[1] / "scratch" / "collect"
    first = None
    try:
        dirs = sorted((d for d in root.iterdir() if d.is_dir() and d.name[:1].isdigit()), reverse=True)
    except OSError:
        return None
    for d in dirs[:400]:
        try:
            rows = json.loads((d / "extracted.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(rows, list) or len(rows) < 5:
            continue  # 只采几个账户的分档轮次不算数
        status = {r.get("id"): r.get("status") for r in rows if isinstance(r, dict)}
        if all(status.get(i) == "未登录" for i in lost_ids):
            first = d.name
        else:
            break
    if not first:
        return None
    try:
        return datetime.strptime(first, "%Y%m%d-%H%M%S").astimezone()
    except ValueError:
        return None


def check_logins(c, sources=None):
    """网页采集的登录态：最近一轮采集里，哪些账户打开就是登录框。

    不能看账本：掉登录时账本会保留上一次核验的余额（宁可旧也不写 0），
    状态还是「已核验」——12-07 起 7 个账户掉了登录，账本上一个都看不出来。
    所以只认采集轮次自己的逐账户结果。
    """
    fn = (sources or {}).get("collector")
    if fn is None:
        return _row(c, "skip", "没有采集状态")
    try:
        st = fn() or {}
    except Exception as exc:  # noqa: BLE001
        return _row(c, "skip", "采集状态读不了", str(exc)[:160])
    rows = _latest_status_rows()
    live = _configured_account_ids()
    if live:
        rows = [r for r in rows if isinstance(r, dict) and str(r.get("id")) in live]
    lost = [r for r in rows if isinstance(r, dict) and r.get("status") == "未登录"]
    if lost:
        ids = [r.get("id") for r in lost]
        names = [r.get("name") or r.get("id") for r in lost]
        since = _lost_since(ids)
        since_txt = f"从 {since:%m-%d %H:%M} 起" if since else ""
        return _row(c, "fail", f"{len(lost)} 个账户掉登录：{'、'.join(names[:4])}{' 等' if len(names) > 4 else ''}",
                    (f"{since_txt}掉登录，这几个账户的余额停在那之前。" if since_txt else "这几个账户的余额停在掉登录之前。") + "登录后下一轮采集自动恢复",
                    accounts=ids, since=since.isoformat() if since else None, category="auth", action="open_logins")
    fresh = st.get("freshness") or {}
    if fresh.get("stale"):
        # 「超期」有三个阶段，混成一句「采集过期」就会让人以为点了没用：
        # 正在补跑的那一轮还没落 run-complete.json，基准天然还是旧的。
        last = st.get("last_complete_label_bj") or st.get("last_complete_label") or "（没有完整采集过）"
        ago = fresh.get("age_hours")
        ago_txt = f"{ago} 小时前" if ago is not None else "时间不明"
        if st.get("in_progress") is True:
            since = st.get("running_since_bj")
            return _row(c, "warn", "采集正在补跑",
                        f"这一轮{('从 ' + since + ' 北京开始') if since else '正在跑'}，跑完这条自己变绿；"
                        f"上次完整采集 {last}（{ago_txt}）")
        if st.get("tier") == "daily" and st.get("complete") is False and st.get("finished_at"):
            return _row(c, "warn", "刚跑过一轮，没算成完整采集",
                        f"最近一轮只试了 {st.get('attempted')}/{st.get('configured')} 个账户；"
                        f"上次完整采集 {last}（{ago_txt}）")
        return _row(c, "warn", "采集过期", f"上次完整采集 {last}（{ago_txt}）")
    pending = (st.get("coverage") or {}).get("pending") or []
    seen = {r.get("id") for r in rows if isinstance(r, dict)}
    # 新部署可能只有手动试读，尚无定时采集的 coverage 摘要。
    known = {p['id']: p.get('name') or p['id'] for p in pending if isinstance(p, dict) and p.get('id')}
    unknown = sorted((live if live is not None else set(known)) - seen)
    if unknown:
        names = '、'.join(known.get(key, key) for key in unknown[:4])
        return _row(c, 'warn', f'{len(unknown)} 个账户尚未确认登录状态',
                    f'{names} 缺少有效的采集结果，请在设置中试读。')
    if not seen:
        return _row(c, 'skip', '尚无可核对的账户登录记录')
    return _row(c, 'ok', f'已检查 {len(seen)} 个账户，未发现登录失效')


# 只认「登录 / 密钥」本身的问题。「鉴权/限制未通过」是测试结果的统一前缀，地区资格、
# 额度用尽也会带上它——Antigravity 的「Eligibility check failed」不是掉登录，重新登录也没用。
_AUTH_HINTS = ("not logged in", "please run /login", "log in", "sign in", "unauthor", "401", "403",
               "invalid api key", "token expired", "expired token", "未登录", "重新登录", "密钥被拒")
_NOT_AUTH = ("eligib", "location", "region", "地区", "quota", "额度", "rate limit")


# 真正零消耗的测试：拉模型列表、探 MCP 端点。文字 CLI 与聊天 API 的「测试」是一次真实问答，
# 会花额度——哨兵绝不自动跑它们，只看上一次手动测试的结果。
FREE_TEST_KINDS = ("cli_models", "mcp_probe")


def _api_key_probe(spec):
    """聊天 API 的密钥：GET {base}/models 带上密钥。401/403 = 密钥失效，200 = 有效，其余不下结论。零消耗。"""
    import skills_hub
    env = spec.get("env_var")
    endpoint = str(spec.get("endpoint") or "")
    if not env or not endpoint.startswith("http"):
        return None
    key = (skills_hub._load_local_api_keys() or {}).get(env) or os.environ.get(env)
    if not key:
        return {"ok": False, "summary": f"没有配置 {env}"}
    base = re.sub(r"/(chat/)?completions/?$", "", endpoint.rstrip("/"))
    # OpenRouter 的 /models 不验密钥（谁都能看），要用 /key 才会对坏密钥回 401。
    path = "/key" if "openrouter.ai" in base else "/models"
    req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {key}", "User-Agent": "tokenbook-ops"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return {"ok": resp.status < 400, "summary": f"密钥有效（GET {path} {resp.status}）"}
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return {"ok": False, "summary": f"密钥被拒（HTTP {exc.code}）：Unauthorized"}
        return None
    except Exception:  # noqa: BLE001 - 网络不通不等于密钥失效，交给网络出口那一项
        return None


def check_channels(c, record=None):
    """直连渠道（CLI / API / MCP）的登录态与密钥。

    - 模型列表、MCP 端点：零消耗，每 probe_every_hours 小时自动探一次；
    - 聊天 API：用 GET /models 验密钥，零消耗；
    - 文字 CLI：一测就是一次真实问答，不自动测，只看上一次结果；太久没测提醒你去模型页测一次。
    """
    try:
        import skills_hub
    except Exception as exc:  # noqa: BLE001
        return _row(c, "skip", "渠道清单读不了", str(exc)[:160])
    every = float(c.get("probe_every_hours") or 24)
    stale_days = float(c.get("stale_days") or 14)
    skip = set(c.get("skip") or ["local-mlx"]) | set(getattr(skills_hub, "RETIRED_CHANNEL_IDS", ()))
    specs = [s for s in skills_hub.SKILLS_SPEC if s.get("id") not in skip and not s.get("retired")]
    history = skills_hub.load_test_history() or {}
    now = _now()

    def age_hours(last):
        try:
            when = datetime.fromisoformat(str(last.get("tested_at")))
        except (TypeError, ValueError):
            return None
        if not when.tzinfo:
            when = when.replace(tzinfo=timezone.utc)
        return (now - when).total_seconds() / 3600

    state = {}
    probed = []
    for spec in specs:
        kind = spec.get("test_kind") or "cli_chat"
        last = history.get(spec["id"]) or {}
        age = age_hours(last)
        if kind in FREE_TEST_KINDS and (age is None or age >= every):
            try:
                last = skills_hub.test_skill(spec["id"], "probe")
            except Exception as exc:  # noqa: BLE001
                last = {"ok": False, "summary": f"{type(exc).__name__}: {exc}"}
            probed.append(spec["name"])
            age = 0
        elif kind == "api_chat":
            res = _api_key_probe(spec)
            if res is not None:
                last = {**last, **res}
                age = 0
        state[spec["id"]] = (spec, last, age, kind)
    if probed and record:
        record("probe", "check:channels", "直连渠道登录态", ok=True,
               message=f"零消耗探了 {len(probed)} 个：{'、'.join(probed[:4])}")

    lost, broken, stale = [], [], []
    for spec, last, age, kind in state.values():
        if last.get("ok") is False:
            text = str(last.get("summary") or last.get("error") or "")
            low = text.lower()
            is_auth = any(k in low for k in _AUTH_HINTS) and not any(k in low for k in _NOT_AUTH)
            (lost if is_auth else broken).append((spec, text))
        elif age is None or age > stale_days * 24:
            stale.append(spec)
    if lost:
        spec, text = lost[0]
        names = "、".join(s["name"] for s, _ in lost[:4])
        also = f"另有 {len(broken)} 个调不通（{'、'.join(s['name'] for s, _ in broken[:3])}），重新登录也没用。" if broken else ""
        msg = re.sub(r"^鉴权/限制未通过：", "", text)[:70]
        login = re.search(r"`([^`]+)`|（([^）]*login[^）]*)）", spec.get("auth_hint") or "")
        how = (login.group(1) or login.group(2)) if login else (spec.get("auth_hint") or "")[:40]
        return _row(c, "fail", f"{len(lost)} 个渠道掉登录：{names}（{msg}）", f"在终端跑一次 {how}。{also}"[:300],
                    channels=[s["id"] for s, _ in lost], category="auth")
    if broken:
        names = "、".join(s["name"] for s, _ in broken[:4])
        return _row(c, "warn", f"{len(broken)} 个渠道调不通", f"{names}：{broken[0][1][:120]}")
    if stale:
        names = "、".join(s["name"] for s in stale[:4])
        return _row(c, "warn", f"{len(stale)} 个渠道超过 {stale_days:.0f} 天没测", f"{names}。文字 CLI 一测就是一次真实问答，不自动测；有空去「模型」页点一次")
    return _row(c, "ok", f"{len(specs)} 个渠道登录态正常",
                "模型列表、MCP、API 密钥每天零消耗自动探；文字 CLI 看上一次手动测试")


RUNNERS = {
    "disk": check_disk,
    "volume": check_volume,
    "http": check_http,
    "file_fresh": check_file_fresh,
    "expires": check_expires,
    "ports": check_ports,
    "sleep": check_sleep,
}


def run_all(checks, spend_source=None, sources=None, record=None):
    out = []
    for c in checks or []:
        kind = c.get("type")
        try:
            if kind == "spend":
                out.append(check_spend(c, spend_source))
            elif kind == "logins":
                out.append(check_logins(c, sources))
            elif kind == "channels":
                out.append(check_channels(c, record))
            elif kind in RUNNERS:
                out.append(RUNNERS[kind](c))
        except Exception as exc:  # noqa: BLE001 - 一项坏了不拖垮其它项
            out.append(_row(c, "skip", "体检脚本出错", f"{type(exc).__name__}: {exc}"[:200]))
    return out
