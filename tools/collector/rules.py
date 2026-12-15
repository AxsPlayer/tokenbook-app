"""规则抽取：先从证据文本里按站点规则读数，规则不命中才交给模型兜底。

输入是采集器落盘的 <id>.txt（EgoLite 页面快照或 cua AX 树）。
输出与 LLM 抽取相同的结构：{id, status, value, unit, as_of, note, quote}。

原则：规则只做“看到什么读什么”，读不到或互相矛盾就返回 None，绝不给默认值。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOKEN_RE = re.compile(r'"([^"]*)"')
MONEY_RE = re.compile(r"^-?(?:US)?\$?\s*-?[\d,]+(?:\.\d+)?$")
NUM_RE = re.compile(r"^-?[\d,]+(?:\.\d+)?$")


def tokens(text: str) -> list[str]:
    """把快照里的可见文案按出现顺序抽成 token 列表。"""
    out = []
    for line in text.splitlines():
        if not re.search(r"\b(text|container|button|heading|statictext)\b|AXStaticText", line, re.I):
            continue
        out.extend(t.strip() for t in TOKEN_RE.findall(line) if t.strip())
    return out


def _to_float(s: str) -> float | None:
    s = s.replace(",", "").replace("US", "").replace("$", "").replace("¥", "").replace("￥", "").strip()
    m = re.fullmatch(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def parse_date(raw: str) -> tuple[str, str] | None:
    """把页面上的日期串解析成 (ISO 钟点, 命中原文)。

    只解析**完整日期**：`2026/12/21 23:46:43`、`2026.12.08`、`2026年12月8日`。
    不带年份的「12月8日」不猜年份——猜错一年就是一个假到期日，宁可少一条。

    返回的 ISO 保留页面原样的钟点、不带时区：页面标 PST 就给 PST 的钟点，
    标北京时间就给北京钟点。时区拿不准时不假装知道，`expires_label` 留原文。
    """
    if not raw:
        return None
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", raw)
    if not m:
        m2 = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日(?:\s*(\d{1,2}):(\d{2})(?::(\d{2}))?)?", raw)
        if not m2:
            return None
        m = m2
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31 and 2000 <= y <= 2100):
        return None
    hh = int(m.group(4) or 0)
    mi = int(m.group(5) or 0)
    ss = int(m.group(6) or 0)
    if not (0 <= hh <= 23 and 0 <= mi <= 59 and 0 <= ss <= 59):
        return None
    try:
        iso = datetime(y, mo, d, hh, mi, ss).isoformat(timespec="seconds")
    except ValueError:
        return None
    return iso, m.group(0)


def _number_from(tok: str) -> tuple[float, str] | None:
    """从单个 token 里解析 (数值, 形态)：现金 / 整数 / 百分比 / 万。"""
    if not tok:
        return None
    if tok.endswith("%"):
        f = _to_float(tok[:-1])
        return (f, "percent") if f is not None else None
    if tok.endswith("万"):
        f = _to_float(tok[:-1])
        return (f * 10000, "wan") if f is not None else None
    money = tok.replace("US", "").replace("$", "").replace("¥", "").replace("￥", "")
    if MONEY_RE.match(tok.strip()) or re.fullmatch(r"[¥￥]\s*-?[\d,]+(?:\.\d+)?", tok) or re.fullmatch(r"-\s*[¥￥]?\s*[\d,]+(?:\.\d+)?", tok.strip()):
        f = _to_float(money)
        return (f, "money") if f is not None else None
    if NUM_RE.match(tok):
        f = _to_float(tok)
        return (f, "number") if f is not None else None
    return None


def _parse_number_run(toks: list[str], start: int) -> tuple[float, str] | None:
    """从 start 起解析一个数字：单个 token，或 "$","1","1",".","0","0" 这样的碎片串。

    拼接必须有终点。像「12,345」这样带千分位的串本身就是一个完整数字，后面再跟一个
    「12,345」（页面上同一个余额印了两遍，一次在按钮、一次在正文）时不能接上去——
    接上去就成了 1,234,512,345，余额会被写成天文数字。
    碎片串只会在小数点处断开，永远不会在数字中间插逗号，所以带千分位的串一出现就封口。
    """
    frag = re.compile(r"[-\$¥￥\d.,]+$")
    sealed_pat = re.compile(r"[-\$¥￥]?\d{1,3}(,\d{3})+(\.\d+)?$")
    # 四位以上的整数不会是碎片：碎片永远是被排版拆开的单字符/双字符。
    long_complete = re.compile(r"[-\$¥￥]?\d{4,}$")
    if not frag.fullmatch(toks[start]):
        return _number_from(toks[start])
    cand = ""
    j = start
    while j < len(toks) and len(cand) < 24 and frag.fullmatch(toks[j]):
        cand += toks[j]
        j += 1
        v = _number_from(cand)
        if v and (
            sealed_pat.fullmatch(cand)
            or long_complete.fullmatch(cand)
            or j >= len(toks)
            or not frag.fullmatch(toks[j])
        ):
            return v
    return None


def _scan_after(label: str, toks: list[str], window: int = 8, min_value: float | None = None):
    """从 label 之后找第一个可解析的数字（支持跨 token 的碎片数字）。"""
    pat = re.compile(label, re.I)
    for i, t in enumerate(toks):
        if not pat.search(t):
            continue
        for j in range(i + 1, min(i + 1 + window, len(toks))):
            got = _parse_number_run(toks, j)
            if got and (min_value is None or abs(got[0]) >= min_value):
                return got
    return None


def rule_openrouter(text, **_):
    toks = tokens(text)
    for i, t in enumerate(toks):
        m = re.search(r"Total available credits:\s*\$?([\d,.]+)", t, re.I)
        if m:
            return dict(value=_to_float(m.group(1)), unit="美元", quote=t)
        if "total available credits" in t.lower():
            for t2 in toks[i + 1 : i + 4]:
                v = _number_from(t2)
                if v:
                    return dict(value=v[0], unit="美元", quote=f"{t} {t2}")
    return None


# WorkBuddy / CodeBuddy 个人版四档（2026-07 起）：体验 / 标准 / 高级 / 旗舰。
# 这里只认「完整等于版本名」的 token——页面上还有「首月赠送个人标准版基础积分权益」
# 这种营销长句，用包含匹配会把营销文案当成套餐名。
WB_VERSIONS = ("体验版", "标准版", "高级版", "旗舰版", "Buddy One VIP")
WB_CYCLES = ("连续包月", "连续包年", "月付", "年付")
WB_BUCKETS = ("基础积分", "赠送积分", "套餐基础积分", "套餐赠送积分",
              "成长计划奖励", "加油站签到", "Buddy One 升级奖励")


def _wb_plan(toks, anchor):
    """从套餐卡的「到期时间」往前扫，凑出版本 + 续费方式。

    顶部账号区块也有个「个人版」标签，那是账号等级不是套餐，所以必须以
    续费方式（连续包月/月付/…）为锚点，并且只认紧挨着它的版本名。
    """
    version = cycle = None
    auto = None
    for j in range(anchor - 1, max(-1, anchor - 10), -1):
        t = toks[j].strip()
        if version is None and t in WB_VERSIONS:
            version = t
        if cycle is None and t in WB_CYCLES:
            cycle = t
        if auto is None:
            if "关闭自动续费" in t:
                auto = True          # 页面上能点「关闭」，说明现在是开着的
            elif "开启自动续费" in t:
                auto = False
        if version and cycle:
            break
    if not version:
        return None
    return {"version": version, "cycle": cycle, "auto_renew": auto}


def rule_workbuddy(text, **_):
    toks = tokens(text)
    # 2026-12 页面改版：卡片标题从「剩余积分」改成「可用积分」，数字排成
    # 「21,000 / 48,000」（可用 / 总额）。旧标签只在积分明细的小桶里还留着。
    # 优先读新卡，避免被下面单个积分桶的余额覆盖。
    got = None
    label = "剩余积分"
    for candidate in ("可用积分", "剩余积分"):
        got = _scan_after(candidate, toks)
        if got:
            label = candidate
            break
    if not got:
        return None
    value = got[0]
    total = None
    # 只认同一卡片上「余额 / 总额」的配对，跳过积分明细和营销数字。
    for i in range(1, len(toks) - 1):
        if toks[i].strip() != '/' or label not in toks[max(0, i - 9):i]:
            continue
        if not (NUM_RE.fullmatch(toks[i - 1]) and NUM_RE.fullmatch(toks[i + 1])):
            continue
        cap = _to_float(toks[i + 1])
        if _to_float(toks[i - 1]) == value and cap and cap >= value:
            total = cap
            break
    note = f"「{label}」显示 {value:g}" + (f" / {total:g}" if total else "")

    # 积分明细分桶：每个「到期时间：」+ 日期，其后「剩余」+ 数字就是这一桶还剩多少。
    # 顺序是 基础积分 / 赠送积分 / 成长计划奖励 / 加油站签到……桶的数量和名字会变，
    # 所以按「到期时间」逐个扫，不按名字写死。
    batches = []
    renewal = None
    plan = None
    auto_renew = None
    paid = None
    for i, t in enumerate(toks):
        if "到期时间" not in t:
            continue
        date = None
        for t2 in toks[i + 1 : i + 3]:
            if parse_date(t2):
                date = parse_date(t2)
                break
        if not date:
            continue
        if renewal is None:
            # 第一处「到期时间」在套餐卡里，是会员/套餐到期，不是积分桶。
            renewal = {"label": date[1], "at": date[0], "kind": "membership"}
            # 套餐卡上的「到期时间」是本期结束、下一期开始扣钱的时刻。
            # 写着「连续包月 · 到期自动续费」就不是「服务要停」，而是自动扣款，
            # 语义得单独标出来，否则总览会把它列进「30 天内到期」等人工处理。
            # 这里按卡片附近的文字判断，不依赖套餐名能否匹配上白名单。
            card = " ".join(toks[max(0, i - 12) : i + 1])
            if re.search(r"连续包月|连续包年|到期自动续费|自动续费|自动续期", card):
                renewal["semantics"] = "renews"
            # 套餐名就在这张卡里。以前不读它，账本上的 plan 会永久停在录入那天，
            # 于是「体验版」写了一个月，其实早就升到高级版在按月扣钱了。
            info = _wb_plan(toks, i)
            if info:
                plan = f"{info['version']} · {info['cycle']}" if info["cycle"] else info["version"]
                auto_renew = info["auto_renew"]
                if auto_renew is True:
                    renewal["semantics"] = "renews"
                # 套餐卡上同时读到「版本 + 续费方式」，说明订阅正在生效：除体验版
                # 外三档都是付费档。这个字段以前完全靠手写，于是升级了两个月，
                # 账本上的 paying 还停在 false，月费表里一直当它免费。
                paid = bool(info["version"] != "体验版" and info["cycle"])
            continue
        rest = None
        for j in range(i + 1, min(i + 16, len(toks))):
            if toks[j].strip() == "剩余":
                nxt = _parse_number_run(toks, j + 1) if j + 1 < len(toks) else None
                if nxt:
                    rest = nxt[0]
                break
            if "到期时间" in toks[j]:
                break
        if rest is not None:
            # 桶名在「到期时间」前面。带上它，账本才能按名对齐：升级套餐后
            # 「基础积分」还是那一个桶，只是额度从 500 变成 4,000，不该变成两条。
            bucket = next((t.strip() for t in reversed(toks[max(0, i - 4) : i])
                           if len(t.strip()) <= 20 and any(k in t for k in WB_BUCKETS)), None)
            entry = {"value": rest, "expires_label": date[1], "expires_at": date[0]}
            if bucket:
                entry["bucket"] = bucket
            batches.append(entry)

    out = dict(value=value, unit="积分", note=note, quote=f"{label} {value:g}")
    if total:
        out['quota_denominator'] = total
    if renewal:
        out["renewal"] = renewal
    if plan:
        out["plan"] = plan
    if isinstance(paid, bool):
        out["paid"] = paid
    if isinstance(auto_renew, bool):
        out["auto_renew"] = auto_renew
    if batches:
        out["credit_batches"] = batches[:12]
    return out


def rule_fish(text, **_):
    """Fish Audio 账单页有两种渲染，都要认：
    顶栏 <span>剩余1,000积分</span>，和额度卡「1,000 剩余，共 1,000」。
    额度卡的数字要等接口回来才出现，没等到就是「剩余—积分」，这时不能硬读。
    """
    out = None
    m = re.search(r"剩余\s*([\d,]+)\s*积分", text)
    if m:
        out = dict(value=_to_float(m.group(1)), unit="积分", quote=m.group(0))
    else:
        m = re.search(r"([\d,]+)\s*剩余\s*[，,]\s*共\s*([\d,]+)", text)
        if m:
            value = _to_float(m.group(1))
            total = _to_float(m.group(2))
            note = f"本月额度 {value:g} 剩余" + (f"，共 {total:g}" if total else "")
            out = dict(value=value, unit="积分", note=note, quote=m.group(0))
    if not out:
        return None
    # 套餐名与计费周期就在「当前套餐」那张卡里。以前只读余额，账本上的 plan 就永远
    # 停在录入那天——12-11 从 Free 升到 Plus（余额 8,000 → 120,000），台账还写 Free，
    # 两句话互相打架：Free 一个月只送 8,000，哪来 24 万积分。
    toks = tokens(text)
    for i, t in enumerate(toks):
        if "当前套餐" not in t:
            continue
        name = cyc = None
        for x in toks[i + 1 : i + 8]:
            x = x.strip()
            if not x or x == "升级" or "套餐" in x:
                continue
            if x in ("按月", "按年", "月付", "年付"):
                cyc = x
                break
            if not name and not NUM_RE.match(x) and len(x) <= 24:
                name = x
        if name:
            out["plan"] = f"{name} · {cyc}" if cyc else name
            # 卡片上写着套餐名和计费周期，说明正在按这个周期扣钱。账本上的 paying 以前只靠
            # 手填，从 Free 升到 Plus 之后还挂着 false，月费表就一直当它免费。
            if name.strip().lower() not in ("free", "免费", "体验版"):
                out["paid"] = True
        break
    return out




def rule_minimax(text, **_):
    toks = tokens(text)
    got = _scan_after(r"现金余额|可用额度", toks)
    if not got:
        m = re.search(r"¥\s*([\d,.]+)", text)
        return dict(value=_to_float(m.group(1)), unit="元", quote=m.group(0)) if m else None
    return dict(value=got[0], unit="元", quote="现金余额")


def rule_listenhub(text, **_):
    toks = tokens(text)
    got = _scan_after(r"积分", toks)
    return dict(value=got[0], unit="积分", quote="积分") if got else None


def rule_deepseek(text, **_):
    toks = tokens(text)
    for i, t in enumerate(toks):
        if "充值余额" in t:
            for t2 in toks[i + 1 : i + 8]:
                if re.fullmatch(r"[¥￥]\s*[\d,.]+", t2):
                    return dict(value=_to_float(t2), unit="元", quote=f"充值余额 {t2}")
                v = _number_from(t2)
                if v and v[1] == "money":
                    return dict(value=v[0], unit="元", quote=f"充值余额 {t2}")
    return None


def rule_devin(text, **_):
    toks = tokens(text)
    plan_name = None
    for i, t in enumerate(toks):
        if re.fullmatch(r"Current plan", t, re.I):
            for t2 in toks[i + 1 : i + 4]:
                if t2 and not re.search(r"Purchase|Configure|Manage|button", t2, re.I):
                    plan_name = t2.strip()
                    break
            break

    ondemand_val = None
    for i, t in enumerate(toks):
        if re.search(r"Remaining balance", t, re.I):
            for t2 in toks[i + 1 : i + 4]:
                v = _number_from(t2)
                if v and v[1] == "money":
                    ondemand_val = v[0]
                    break
            break

    wk_used = None
    wk_reset = None
    for i, t in enumerate(toks):
        if re.search(r"Weekly quota", t, re.I):
            for t2 in toks[i + 1 : i + 6]:
                m_pct = re.search(r"(\d+(?:\.\d+)?)\s*%\s*used", t2, re.I)
                if m_pct and wk_used is None:
                    wk_used = float(m_pct.group(1))
                elif re.search(r"Resets?\s+in\s+", t2, re.I) and wk_reset is None:
                    wk_reset = t2.strip()
            break

    if wk_used is not None:
        remaining = round(max(0.0, 100.0 - wk_used), 1)
        plan_label = f"Devin {plan_name}" if plan_name else "Devin"
        reset_cn = wk_reset or "每周重置"
        m_days = re.search(r"(\d+)\s*days?", reset_cn, re.I)
        m_hours = re.search(r"(\d+)\s*hours?", reset_cn, re.I)
        m_mins = re.search(r"(\d+)\s*minutes?", reset_cn, re.I)
        if m_days:
            reset_cn = f"约 {m_days.group(1)} 天后重置"
        elif m_hours:
            reset_cn = f"Resets in {m_hours.group(1)} hours"
        elif m_mins:
            reset_cn = f"Resets in {m_mins.group(1)} minutes"
        od_part = ""
        if ondemand_val is not None:
            od_str = f"-${abs(ondemand_val):g}" if ondemand_val < 0 else f"${ondemand_val:g}"
            od_part = f"；按需超额钱包余额 {od_str}（超额时自动暂停，不影响套餐内额度）"
        res = dict(
            value=remaining,
            unit="百分比",
            note=f"{plan_label} 套餐内周额度剩余 {remaining:g}%（已用 {wk_used:g}%，{reset_cn}）{od_part}",
            quote=f"Current plan {plan_name or ''} · Weekly quota {wk_used:g}% used".strip(),
            usage_windows=[
                {
                    "name": "周额度（套餐内）",
                    "used_percent": wk_used,
                    "reset_label": reset_cn,
                }
            ],
        )
        if plan_name:
            res["plan"] = plan_label
            res["name"] = plan_label
        return res

    if ondemand_val is not None:
        return dict(value=ondemand_val, unit="美元", note="按需余额（剩余额度）", quote=f"Remaining balance ${ondemand_val:g}")
    got = _scan_after(r"Remaining balance", toks)
    return dict(value=got[0], unit="美元", note="按需余额（剩余额度）", quote="Remaining balance") if got else None


def jimeng_credits(data, now=None):
    """总余额与分项对账，只采用和订阅剩余批次同一到期时刻的发放记录。"""
    if not isinstance(data, dict):
        return None
    total, left, gift, topup = [data.get(k) for k in ('total', 'remaining', 'gift', 'recharge')]
    if not all(type(v) is int and 0 <= v <= 100000000 for v in (total, left, gift, topup)) or total != left + gift + topup:
        return None
    out = dict(value=total, unit='积分', quote='个人剩余积分', note=f'订阅 {left}，充值 {topup}，赠送 {gift}')
    bj = timezone(timedelta(hours=8))
    current = now or datetime.now(bj)
    # 到期时间由剩余明细独立证明，获得记录只用于核对本期分母。
    packages = data.get('packages')
    if isinstance(packages, dict):
        batches = []
        for key, label in [('remaining', '订阅积分'), ('gift', '赠送积分'), ('recharge', '充值积分')]:
            rows = packages.get(key)
            if not data[key] or not isinstance(rows, list) or not 1 <= len(rows) <= 12:
                continue
            group = []
            for row in rows:
                if not isinstance(row, list) or len(row) != 2 or type(row[0]) is not int or not 0 < row[0] <= data[key]:
                    break
                try:
                    expiry = datetime.strptime(row[1], '%Y-%m-%d %H:%M').replace(tzinfo=bj)
                except (TypeError, ValueError):
                    break
                if expiry <= current:
                    break
                group.append(dict(bucket=label, value=row[0], expires_at=expiry.isoformat(),
                                  expires_label=f'{label} {row[1]}'))
            if len(group) == len(rows) and sum(b['value'] for b in group) == data[key]:
                batches.extend(group)
        out['credit_batches'] = sorted(batches, key=lambda b: b['expires_at'])[:12]
    grants = data.get('grants')
    if not isinstance(grants, list) or len(grants) != 1 or not isinstance(grants[0], list) or len(grants[0]) != 3:
        return out
    at, until, cap = grants[0]
    if type(cap) is not int or not 0 < cap <= 100000000 or cap < left:
        return out
    if isinstance(packages, dict) and packages.get('remaining') != [[left, until]]:
        return out
    try:
        begin, end = (datetime.strptime(t, '%Y-%m-%d %H:%M').replace(tzinfo=bj) for t in (at, until))
    except (TypeError, ValueError):
        return out
    if begin <= (now or datetime.now(bj)) < end:
        out['subscription_quota'] = {'remaining': left, 'total': cap, 'until': end.isoformat()}
    return out


def rule_jimeng(text, **_):
    # CLI 证据（dreamina-canvas auth account）自带批次与会员到期，优先按它读：
    #   可用积分: 1000
    #   批次: 1000 @ 2027-12-31T00:00:00Z
    #   会员: maestro @ 2028-12-31T00:00:00Z
    m = re.search(r"可用积分[:：]\s*([\d,]+)", text)
    if m:
        out = dict(value=_to_float(m.group(1)), unit="积分", note="官方 CLI 读取（精确到个位）", quote=m.group(0))

        def _local(iso: str) -> str:
            """CLI 给的是 UTC。可见标签统一写成北京时间，不写本机 PST/PDT。"""
            try:
                dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
                bj = dt.astimezone(timezone(timedelta(hours=8)))
                return bj.strftime("%Y-%m-%d %H:%M") + " 北京时间"
            except ValueError:
                return iso

        batches = []
        for v, exp in re.findall(r"批次[:：]\s*([\d,.]+)\s*@\s*(\S+)", text):
            if v and exp:
                batches.append({"value": _to_float(v), "expires_at": exp, "expires_label": _local(exp)})
        if batches:
            out["credit_batches"] = batches
        vm = re.search(r"会员[:：]\s*(\S+)\s*@\s*(\S+)", text)
        if vm:
            out["renewal"] = {"label": f"{_local(vm.group(2))} 到期（{vm.group(1)}）", "at": vm.group(2), "kind": "membership"}
        return out
    toks = tokens(text)
    got = _scan_after(r"积分余额", toks, window=4)
    if got:
        return dict(value=got[0], unit="积分", note="页面按「万」取整显示", quote="积分余额")
    m = re.search(r"([\d.]+)\s*万", text)
    return dict(value=_to_float(m.group(1)) * 10000, unit="积分", note="页面按「万」取整显示", quote=m.group(0)) if m else None


def _libtv_api(text):
    """LibTV 的 member/account 接口回包（采集器以 API-RESPONSE: 前缀追加在快照末尾）。

    页面上只有一个总额，接口才拆得开：这里是「会员订阅」这一路唯一的可信来源，
    订阅起止、套餐名、积分分桶都在里面。回包不是 JSON 或 code != 0 就返回 None，
    交给页面规则兜底——登录态过期时接口会回 {"code":401,"msg":"未登录"}。
    """
    m = re.search(r"API-RESPONSE:\s*(\{.*\})\s*$", text, re.S)
    if not m:
        return None
    try:
        payload = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("code") != 0:
        return None
    data = payload.get("data")
    return data if isinstance(data, dict) else None


def _libtv_reset(text):
    """会员订阅积分的周期重置时刻。

    接口只给余额，页面（liblib.art/calculation）才写「会员订阅积分 300 ·
    2026/12/02 08:00 重置」。这个时刻必须原样记下来：它是判断「这批积分
    会不会先作废」的唯一依据，缺了就只能猜。
    """
    toks = tokens(text)
    for i, t in enumerate(toks):
        if "会员订阅积分" not in t:
            continue
        joined = " ".join(toks[i : i + 12])
        m = re.search(r"(\d{4}[/-]\d{1,2}[/-]\d{1,2})\s+(\d{1,2}:\d{2})", joined)
        if m and "重置" in joined:
            day = m.group(1).replace("/", "-")
            return {"at": f"{day} {m.group(2)}", "label": f"{m.group(1)} {m.group(2)} 重置"}
    return None


def rule_libtv(text, **_):
    acc = _libtv_api(text)
    if acc:
        attr = acc.get("attr") if isinstance(acc.get("attr"), dict) else {}
        buckets = []
        # 套餐内剩余（usablePower）和模型卡剩余（exPowerSummary.list）是两个池子。
        # 页面那个 3,300 是两者之和；只记总额的话，没法回答「哪部分先过期」。
        main_left = attr.get("usablePower")
        main_total = attr.get("totalPower")
        reset = _libtv_reset(text)
        if isinstance(main_left, (int, float)):
            buckets.append({
                "value": float(main_left),
                "bucket": "至尊版套餐积分",
                "expires_label": "随会员到期",
                "reset_label": (reset or {}).get("label"),
            })
        ex = attr.get("exPowerSummary") if isinstance(attr.get("exPowerSummary"), dict) else {}
        for item in ex.get("list") or []:
            if not isinstance(item, dict):
                continue
            left = item.get("usablePower")
            if not isinstance(left, (int, float)):
                continue
            buckets.append({
                "value": float(left),
                "bucket": str(item.get("sourceName") or "赠送积分")[:24],
                "expires_label": "有效期未标注",
            })
        if not buckets:
            return None
        total_left = round(sum(b["value"] for b in buckets), 2)
        parts = "、".join(f"{b['bucket']} {b['value']:,.0f}" for b in buckets)
        note = f"会员接口读取：{parts}"
        if isinstance(main_total, (int, float)) and isinstance(main_left, (int, float)):
            note += f"（套餐共 {main_total:,.0f}）"
        out = dict(value=total_left, unit="积分", note=note, quote=f"member/account · {acc.get('name') or ''}".strip())
        # usablePower 含充值及免费积分。订阅分母只取当前会员套餐标明的积分数。
        free, recharge = attr.get('freeUsablePower'), attr.get('rechargeUsablePower')
        plan = re.search(r'[-（( ]([\d,]+)积分(?:[ ）)]|$)', str(acc.get('name') or ''))
        if all(type(n) in (int, float) and 0 <= n <= 1e8 for n in (free, recharge, main_left)):
            left = main_left - free - recharge
            if left >= 0:
                buckets[0].update(value=left, bucket='会员订阅积分', expires_label='按会员周期重置')
                for label, n in [('通用充值积分', recharge), ('免费积分', free)]:
                    if n:
                        buckets.append({'value':n,'bucket':label,'expires_label':'有效期未标注'})
                out['note'] = '、'.join(f"{b['bucket']} {b['value']:,.0f}" for b in buckets)
                cap = _to_float(plan[1]) if plan else None
                if acc.get('effective') is True and cap and cap >= left and reset:
                    try:
                        end = datetime.strptime(reset['at'], '%Y-%m-%d %H:%M')
                    except ValueError:
                        pass
                    else:
                        out['subscription_quota'] = {'remaining':left, 'total':cap,
                            'until':end.replace(tzinfo=timezone(timedelta(hours=8))).isoformat()}
        out["credit_batches"] = buckets
        if acc.get("startTime") and acc.get("endTime"):
            name = str(acc.get("name") or "").strip()
            out["renewal"] = {
                "label": f"{acc['endTime']} 到期" + (f"（{name}）" if name else ""),
                "at": f"{acc['endTime']}T00:00:00",
                "kind": "membership",
            }
            if name:
                out["plan"] = name
        if acc.get("effective") is False:
            out["note"] = note + "；接口标 effective=false，会员已失效"
        return out
    got = _scan_after(r"会员中心", tokens(text), window=6, min_value=1000)
    # quote 里写死过「25,911」，余额早就不是那个数了；证据串必须由本次读数生成，
    # 否则日后核对时会被一句过期的引用带偏。
    if got:
        return dict(value=got[0], unit="积分", quote=f"会员中心 · {got[0]:,.0f}")
    # 积分明细页（liblib.art/calculation）把总额写在标签**前面**：
    # 「3,300 / 当前账户总余额」。这是接口 401 时的唯一退路。
    toks = tokens(text)
    for i, t in enumerate(toks):
        if "当前账户总余额" not in t or i == 0:
            continue
        v = _to_float(toks[i - 1])
        if v and v >= 1000:
            return dict(value=v, unit="积分", quote=f"当前账户总余额 · {v:,.0f}")
    return None


def _auto_renew_flag(toks):
    """判断自动续费是否生效。返回 True/False，读不到返回 None。

    页面写法不统一，三种都见过：
      1) 计数瓷砖「1 自动续期」（B 站）：div 里两个相邻节点，只认紧邻的 1~3 位整数；
      2) 明写的状态「连续包月 · 到期自动续费」（WorkBuddy）；
      3) 只在生效时才出现的按钮「关闭自动续费」/「取消自动续费」。
    读不到就返回 None——不猜，也不默认 False：把「没读到」说成「没开自动续费」，
    等于替用户下结论，而后果是他以为要手动去续。
    """
    for i, t in enumerate(toks):
        if t.strip() not in ("自动续期", "自动续费"):
            continue
        if i == 0:
            continue
        prev = toks[i - 1].strip()
        if re.fullmatch(r"\d{1,3}", prev):
            return int(prev) > 0
    joined = " ".join(toks)
    if re.search(r"(已关闭|未开启|已取消|暂未开启)\s*自动续[费期]", joined):
        return False
    if re.search(r"已开启\s*自动续[费期]|自动续[费期]中", joined):
        return True
    if re.search(r"(关闭|取消)自动续[费期]", joined):
        return True
    if re.search(r"到期自动续[费期]", joined):
        return True
    return None


def rule_bilibili(text, **_):
    toks = tokens(text)
    # 「年度大会员2026.12.08到期」——到期日和余额在同一个页面上，两件事都要收。
    renewal = None
    rm = re.search(r"年度大会员\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})\s*到期", text)
    if rm and parse_date(rm.group(1)):
        iso, _ = parse_date(rm.group(1))
        renewal = {"label": f"{rm.group(1)} 到期", "at": iso, "kind": "membership"}
    def finish(out):
        # 到期日、自动续费、余额是同一张卡上的三件事，一起交出去。
        # 「12-08 到期」单看等于让人手动去续；配上「自动续费生效」才是真相。
        # 自动续费由 extract() 统一补，这里只负责到期日。
        if renewal:
            out["renewal"] = renewal
        return out

    # 「N 大积分」是数字在前、标签在后，而且拆成了两个 text 节点：
    #   text "0" / text "大积分"
    # 早先只找「年度大会员 + 到期日」，把这段整块漏掉，于是这个账户天天
    # 落成「未核验」——数字明明就在页面上，只是方向反了。
    for i, t in enumerate(toks):
        if t.strip() != "大积分" or i == 0:
            continue
        got = _number_from(toks[i - 1])
        if got:
            return finish(dict(value=got[0], unit="大积分", quote=f"{toks[i - 1]} 大积分"))
    for i, t in enumerate(toks):
        if "年度大会员" not in t:
            continue
        for t2 in toks[i : i + 4]:
            m = re.search(r"(\d{4}\.\d{2}\.\d{2})", t2)
            if m:
                return finish(dict(value=None, unit=None, not_verified=f"仅有到期日 {m.group(1)}，无余额数字", quote=t2))
    return None


def rule_gemini(text, **_):
    # 页面显示「当前用量 / 已使用 X% / 重置时间：...」和「每周限额 / 重置时间：... / 已使用 Y%」。
    # 账本统一记剩余百分比（与 OpenAI / Codex 对齐），避免「已使用 0%」在额度页上被当成余额 0%。
    used_matches = re.findall(r"已使用\s*(\d+(?:\.\d+)?)\s*%", text)
    if not used_matches:
        return None
    cur_used = float(used_matches[0])
    remaining = round(max(0.0, 100.0 - cur_used), 1)
    resets = re.findall(r"重置时间[：:]\s*([^\n\"]+)", text)
    parts = [f"当前用量剩余 {remaining:g}%（已使用 {cur_used:g}%"]
    if resets:
        parts[0] += f"，重置时间 {resets[0].strip()}"
    parts[0] += "）"
    windows = [
        {
            "name": "当前用量",
            "used_percent": cur_used,
            **({"reset_label": f"{resets[0].strip()}（官方页时钟）"} if resets else {}),
        }
    ]
    if len(used_matches) >= 2:
        wk_used = float(used_matches[1])
        wk_part = f"每周限额已使用 {wk_used:g}%"
        if len(resets) >= 2:
            wk_part += f"（重置时间 {resets[1].strip()}）"
        parts.append(wk_part)
        windows.append(
            {
                "name": "每周限额",
                "used_percent": wk_used,
                **({"reset_label": f"{resets[1].strip()}（官方页标签）"} if len(resets) >= 2 else {}),
            }
        )
    return dict(
        value=remaining,
        unit="百分比",
        note="；".join(parts),
        quote=f"当前用量 已使用 {cur_used:g}%",
        usage_windows=windows,
    )


def _fmt_bj_time(iso_str: str | None) -> str | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        bj = dt.astimezone(timezone(timedelta(hours=8)))
        return f"{bj.month}月{bj.day}日 {bj:%H:%M}（北京时间）"
    except ValueError:
        return str(iso_str)


def rule_antigravity(text, **_):
    # 优先解析 agy CLI --settings statusLine 产出的实时 quota JSON。
    raw = text.strip()
    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("quota"), dict) and payload["quota"]:
            quota = payload["quota"]
            # 顺序即主次：周池在前，5 小时池在后。note / quote 都以周池开头，
            # 免得读者先看到「5 小时池 100%」以为额度回满了。
            bucket_defs = [
                ("gemini-weekly", "Gemini 每周池"),
                ("gemini-5h", "Gemini 5 小时池"),
                ("3p-weekly", "第三方模型每周池"),
                ("3p-5h", "第三方模型 5 小时池"),
            ]
            windows = []
            note_parts = []
            quote_parts = []
            rems: dict[str, float] = {}
            weekly_resets: list[tuple[str, str]] = []
            for key, label in bucket_defs:
                entry = quota.get(key)
                if not isinstance(entry, dict) or entry.get("remaining_fraction") is None:
                    continue
                try:
                    frac = float(entry["remaining_fraction"])
                except (TypeError, ValueError):
                    continue
                rem = round(max(0.0, min(100.0, frac * 100.0)), 1)
                used = round(max(0.0, min(100.0, 100.0 - rem)), 1)
                rems[key] = rem
                reset_label = _fmt_bj_time(entry.get("reset_time"))
                win = {"name": label, "used_percent": used}
                if reset_label:
                    win["reset_label"] = reset_label
                windows.append(win)
                quote_parts.append(f"{key}={rem:g}%")
                # 主说明只讲周池。5 小时池每隔几小时回满一次，写进 note 会把
                # 「这周花了多少」彻底盖住——用户已经明确说过只看周用量。
                # 它仍然留在 usage_windows / quote 里，需要明细时查得到。
                if key.endswith("-weekly"):
                    part = f"{label}剩余 {rem:g}%"
                    if reset_label:
                        part += f"（重置 {reset_label}）"
                        weekly_resets.append((label.replace("每周池", "").strip(), reset_label))
                    note_parts.append(part)

            if rems:
                # 主口径取「周池」而不是「5 小时池」：5 小时池刚重置就永远是 100%，
                # 拿它画曲线只会得到一条贴着 100% 的平线，中间还夹杂 0.8% 这种真消耗。
                # 周池才是有意义的那个额度——它的下降才是「我这周用掉了多少」。
                primary = rems.get("gemini-weekly", rems.get("gemini-5h", min(rems.values())))
                email = payload.get("email")
                ver = payload.get("version")
                prefix = "agy CLI" + (f" v{ver}" if ver else "") + (f"（{email}）" if email else "")
                out = dict(
                    value=primary,
                    unit="百分比",
                    note=f"{prefix}：" + "；".join(note_parts),
                    quote=" ".join(quote_parts),
                    usage_windows=windows,
                )
                # 重置时间以前只有一句手写文案（「每 5 小时刷新基准配额」），
                # 与「只看周」的口径打架，而且永远不更新。让周池的重置时间自己落到账本。
                if weekly_resets:
                    compact = "、".join(f"{name} {t.replace('（北京时间）', '')}" for name, t in weekly_resets)
                    out["renewal"] = {
                        "label": f"每周限额重置：{compact}（北京时间）",
                        "kind": "refresh",
                    }
                return out

    # 兼容桌面 App Settings 文本快照兜底。
    m = re.search(r"(?:剩余|remaining)\s*(\d+(?:\.\d+)?)\s*%", text, re.I)
    if m:
        val = float(m.group(1))
        return dict(value=val, unit="百分比", note=f"Antigravity 配额剩余 {val:g}%", quote=m.group(0))
    m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:remaining|left|剩余)", text, re.I)
    if m:
        val = float(m.group(1))
        return dict(value=val, unit="百分比", note=f"Antigravity 配额剩余 {val:g}%", quote=m.group(0))
    m = re.search(r"(?:已使用|used)\s*(\d+(?:\.\d+)?)\s*%", text, re.I)
    if m:
        used = float(m.group(1))
        rem = round(max(0.0, 100.0 - used), 1)
        return dict(value=rem, unit="百分比", note=f"Antigravity 配额剩余 {rem:g}%（已使用 {used:g}%）", quote=m.group(0))
    m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:used|已使用)", text, re.I)
    if m:
        used = float(m.group(1))
        rem = round(max(0.0, 100.0 - used), 1)
        return dict(value=rem, unit="百分比", note=f"Antigravity 配额剩余 {rem:g}%（已使用 {used:g}%）", quote=m.group(0))
    return None


def rule_younavi(text, **_):
    toks = tokens(text)
    got = _scan_after(r"当前可用积分|可用积分", toks)
    if not got:
        return None
    out = dict(value=got[0], unit="积分", quote="当前可用积分")
    # 「下次刷新：2026/12/08 00:01」——Free 套餐每月回满，不是会员到期。
    # 原样保留「刷新」二字：界面据此渲染成「额度刷新」而不是「到期」。
    rm = re.search(r"下次刷新[：:]\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:\s*\d{1,2}:\d{2})?)", text)
    if rm and parse_date(rm.group(1)):
        iso, _ = parse_date(rm.group(1))
        out["renewal"] = {"label": rm.group(0), "at": iso, "kind": "refresh"}
    return out


def _pct(num) -> float:
    return round(max(0.0, min(100.0, float(num))), 1)


def _remaining_from_used(used) -> float:
    return _pct(100.0 - float(used))


def _parse_en_datetime(raw: str) -> str | None:
    """Parse 'January 15, 2027, 9:56 PM PST' / 'Jan 15, 2027' into naive ISO (page clock)."""
    if not raw:
        return None
    months = {
        "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
        "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
        "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
        "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
    }
    m = re.search(
        r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
        r"Dec(?:ember)?)\s+(\d{1,2}),?\s+(\d{4})(?:[ T,]*(\d{1,2}):(\d{2})(?:\s*(AM|PM))?)?",
        raw,
        re.I,
    )
    if not m:
        return None
    key = m.group(1).lower()
    mo = months.get(key) or months.get(key[:3])
    if not mo:
        return None
    d, y = int(m.group(2)), int(m.group(3))
    hh = int(m.group(4) or 0)
    mi = int(m.group(5) or 0)
    ap = (m.group(6) or "").upper()
    if ap == "PM" and hh < 12:
        hh += 12
    if ap == "AM" and hh == 12:
        hh = 0
    try:
        return datetime(y, mo, d, hh, mi).isoformat(timespec="seconds")
    except ValueError:
        return None


def _bj_reset_label(raw: str, iso: str | None = None) -> str | None:
    """If the page clock is PST/PDT, show the same instant in Beijing time."""
    if iso:
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            dt = None
        if dt is not None:
            if re.search(r"\b(PST|PDT|PT|Pacific)\b", raw or "", re.I):
                offset = timedelta(hours=-7) if re.search(r"\bPDT\b", raw or "", re.I) else timedelta(hours=-8)
                dt = dt.replace(tzinfo=timezone(offset)).astimezone(timezone(timedelta(hours=8)))
                return dt.strftime("%Y-%m-%d %H:%M") + "（北京时间）"
            if re.search(r"北京", raw or ""):
                return dt.strftime("%Y-%m-%d %H:%M") + "（北京时间）"
    return (raw or "").strip() or None


def _extra_credits(text: str) -> float | None:
    """Read prepaid / additional-usage credit, not the monthly cap or spend."""
    # Prefer explicit balance labels. The overview card also shows
    # "$8.40 of $1" monthly additional usage — that is a cap, not the wallet.
    m = re.search(r"Purchased credits:\s*\$(\d+(?:\.\d+)?)", text, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"Credit balance[^\d$]{0,80}\$(\d+(?:\.\d+)?)", text, re.I | re.S)
    if m:
        return float(m.group(1))
    # Chinese in-app: after「额外用量」,「剩余」「$10.25」, before「每月额外用量」.
    m = re.search(
        r"额外用量([\s\S]{0,800}?)(?:每月额外用量|自动充值|Grok Bot 用量|$)",
        text,
        re.I,
    )
    if m:
        block = m.group(1)
        cm = re.search(r"剩余[^\d$]{0,40}\$(\d+(?:\.\d+)?)", block)
        if cm:
            return float(cm.group(1))
    m = re.search(r"Remaining\s*\$(\d+(?:\.\d+)?)", text, re.I)
    if m:
        return float(m.group(1))
    return None


def rule_grok(text, **_):
    # 这个账户有两套钱，别混：「每周用量」是套餐内的额度（按 % 计），
    # 「额外用量」是充值钱包（$，超额时才会扣）。余额要的是「额度还剩多少」，
    # 钱包里的美元答的不是这个问题——原来就是这么答错的。
    # 主口径只取「每周用量 / Weekly usage limit」，不要误读拆分图里的 55%/20%。
    used = None
    rem = None
    quote = None
    # grok.com/dashboard 的 EgoLite 快照把用量拆成三个独立节点，中间还夹着空容器：
    #   text "100" / text "%" / text "used" / text "Resets Dec 5" / meter "Weekly included usage"
    # 早先那两条正则都要求「Weekly usage」紧挨着数字，这种版式一条也命中不了，
    # 于是落到模型兜底，模型读对了「已用 100%」却把它写进余额字段，
    # 页面就成了「还剩 100%」——真实情况是一个月前就撞上限（页面同时有
    # "You've hit your usage limits"）。这里按 token 顺序读，不依赖两词的间距。
    toks_g = tokens(text)
    for i, t in enumerate(toks_g):
        if not re.fullmatch(r"\d+(?:\.\d+)?", t):
            continue
        ahead = [x.strip().lower() for x in toks_g[i + 1 : i + 5]]
        if not ahead or ahead[0] not in ("%", "％"):
            continue
        if any(k in ahead for k in ("used", "已用", "已使用")):
            used = _pct(float(t))
            rem = _remaining_from_used(used)
            quote = f"{t}% used（weekly included usage）"
            break
        if any(k in ahead for k in ("remaining", "left", "可用", "剩余")):
            rem = _pct(float(t))
            used = _remaining_from_used(rem)
            quote = f"{t}% remaining（weekly included usage）"
            break
    # grok.com/dashboard overview: the number and "%" are often separate nodes:
    #   text "1" / text "%" / text "of weekly included usage" / text "Resets Dec 5"
    if rem is None and used is None:
        m = re.search(
            r"(\d+(?:\.\d+)?)[^\d%]{0,40}%[^\d]{0,40}of weekly included usage",
            text,
            re.I | re.S,
        )
        if m:
            used = _pct(m.group(1))
            rem = _remaining_from_used(used)
            quote = re.sub(r"\s+", " ", m.group(0)).strip()
    if rem is None and used is None:
        m = re.search(
            r"(?:每周用量(?:限制|限额)?|Weekly usage(?: limit)?)[^\d%]{0,160}(\d+(?:\.\d+)?)\s*%\s*(已用|已使用|剩余|可用|used|remaining)?",
            text,
            re.I | re.S,
        )
        if m:
            num = float(m.group(1))
            kind = (m.group(2) or "used").lower()
            quote = re.sub(r"\s+", " ", m.group(0)).strip()
            if kind in ("剩余", "可用", "remaining"):
                rem = _pct(num)
                used = _remaining_from_used(rem)
            else:
                used = _pct(num)
                rem = _remaining_from_used(used)
    if rem is None and used is None:
        got = _scan_after(r"每周用量|Weekly usage(?: limit)?", tokens(text), window=4)
        if not got:
            return None
        used = _pct(got[0])
        rem = _remaining_from_used(used)
        quote = "每周用量"
    if rem is None:
        rem = _remaining_from_used(used)
    if used is None:
        used = _remaining_from_used(rem)

    reset_label = None
    reset = re.search(
        r"((?:\d+\s*天(?:\s*\d+\s*小时)?)|(?:\d+\s*小时)|(?:\d+\s*分钟))\s*后重置",
        text,
    )
    if reset:
        reset_label = re.sub(r"\s+", " ", reset.group(0)).strip()
    if not reset_label:
        reset = re.search(
            r"Resets?\s+(?:in\s+(\d+)\s*(hours?|days?|minutes?)|(?:on\s+)?([A-Za-z]+\s+\d{1,2},?\s+\d{4}(?:[^.\n]{0,40})?))",
            text,
            re.I,
        )
        if reset:
            reset_label = re.sub(r"\s+", " ", reset.group(0)).strip()
    if not reset_label:
        reset = re.search(r"Resets\s+(?:on\s+)?((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?)", text, re.I)
        if reset:
            reset_label = re.sub(r"\s+", " ", reset.group(0)).strip()
    if not reset_label:
        span = re.search(r"(\d{1,2}月\d{1,2}日\s*[–—~-]\s*\d{1,2}月\d{1,2}日)", text)
        # 周期跨度不是重置时刻，只写进 note。
    span = re.search(r"(\d{1,2}月\d{1,2}日\s*[–—~-]\s*\d{1,2}月\d{1,2}日)", text)

    extra = _extra_credits(text)
    note = f"每周用量剩余 {rem:g}%" + (f"（已用 {used:g}%）" if used is not None else "")
    if extra is not None:
        note += f"；额外用量积分剩余 ${extra:g}"
    if span:
        note += f"；{span.group(1)}"
    if reset_label:
        note += f"；{reset_label}"

    iso = None
    if reset_label:
        parsed = parse_date(reset_label)
        iso = parsed[0] if parsed else _parse_en_datetime(reset_label)
    display_reset = _bj_reset_label(reset_label or "", iso) if reset_label else None

    plan = None
    pm = re.search(r"\b(Ultra|Super|Premium|Plus|Pro)\b", text)
    # 避免把按钮文案里偶尔出现的词当套餐；优先「我的计划」附近或独立 Ultra 行。
    if re.search(r"(?:我的计划|My plan|Plan)\W{0,80}\b(Ultra|Super|Premium|Plus)\b", text, re.I):
        plan = re.search(r"(?:我的计划|My plan|Plan)\W{0,80}\b(Ultra|Super|Premium|Plus)\b", text, re.I).group(1)
    elif re.search(r'AXStaticText = "(Ultra|Super|Premium)"', text) or re.search(r'text "(Ultra|Super|Premium)"', text):
        plan = re.search(r'(?:AXStaticText = |text )"(Ultra|Super|Premium)"', text).group(1)

    win = {"name": "每周用量限制", "used_percent": used}
    if display_reset:
        win["reset_label"] = display_reset
    elif reset_label:
        win["reset_label"] = reset_label

    out = dict(
        value=rem,
        unit="百分比",
        note=note,
        quote=quote or "每周用量",
        usage_windows=[win],
    )
    if plan:
        out["plan"] = plan
    end = re.search(r"(?:Your plan ends on|Plan ends|won'?t renew and stays active until)\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})", text, re.I)
    if end:
        end_label = re.sub(r"\s+", " ", end.group(0)).strip()
        out["note"] = (out.get("note") or "") + f"；{end_label}"
        if re.search(r"Canceling|won'?t renew|不会续订", text, re.I):
            out["note"] += "（已取消自动续费，到期后降为 Free）"
        # Weekly reset stays in usage_windows; plan end is membership.
        iso = parse_date(end.group(1)) or ((_parse_en_datetime(end.group(1)),) if _parse_en_datetime(end.group(1)) else None)
        mem = {"label": end.group(0).strip(), "kind": "membership"}
        if isinstance(iso, tuple) and iso[0]:
            mem["at"] = iso[0]
        elif isinstance(iso, str):
            mem["at"] = iso
        # Do not overwrite a weekly refresh renewal if we already have one? 
        # Membership end is more important as kind=membership; weekly is in usage_windows.
        # Prefer membership here so the card can show the Dec 1 plan end.
        out["renewal"] = mem
    if reset_label and "renewal" not in out:
        label = display_reset or reset_label
        renewal = {"label": f"每周用量限制于 {label}重置" if "重置" not in label else label, "kind": "refresh"}
        if iso:
            renewal["at"] = iso
        out["renewal"] = renewal
    return out



def _openai_absolute_reset(text: str) -> str | None:
    """Prefer the official clock on the usage card, e.g. 2026年12月20日星期日 GMT-8 22:05:07."""
    m = re.search(
        r"(\d{4})年(\d{1,2})月(\d{1,2})日[^\d]{0,24}(?:GMT|UTC)\s*([+-]\d{1,2})\s*(\d{1,2}):(\d{2})(?::(\d{2}))?",
        text,
    )
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    off = int(m.group(4))
    hh, mi, ss = int(m.group(5)), int(m.group(6)), int(m.group(7) or 0)
    try:
        dt = datetime(y, mo, d, hh, mi, ss, tzinfo=timezone(timedelta(hours=off)))
    except ValueError:
        return None
    bj = dt.astimezone(timezone(timedelta(hours=8)))
    return bj.strftime("%Y-%m-%d %H:%M") + "（北京时间）"

def rule_openai(text, **_):
    # 桌面端「设置 → 使用情况」常见「每月使用限额 / 剩余 100% / 28天13小时 后重置」。
    # 网页 chatgpt.com/settings/usage 则可能是 5 小时限额 + 每周限额。
    # 不要把「剩余用量不超过 10%」这种重置权限说明当成余额。
    windows = []

    def add_window(name, rem=None, used=None, reset=None, quote=None):
        if rem is None and used is None:
            return
        if rem is None:
            rem = _remaining_from_used(used)
        if used is None:
            used = _remaining_from_used(rem)
        row = {"name": name, "used_percent": used}
        if reset:
            row["reset_label"] = reset
        windows.append({"_rem": rem, "_quote": quote, **row})

    def nearby_reset(after_pos, before_pos=None, radius=240):
        chunk = text[max(0, after_pos): (before_pos if before_pos is not None else after_pos + radius)]
        m = re.search(
            r"((?:\d+\s*天(?:\s*\d+\s*小时)?)|(?:\d+\s*小时)|(?:\d+\s*分钟))\s*后重置",
            chunk,
        )
        if m:
            return re.sub(r"\s+", " ", m.group(0)).strip()
        m = re.search(r"Resets?\s+in\s+\d+\s*(?:hours?|days?|minutes?)", chunk, re.I)
        if m:
            return re.sub(r"\s+", " ", m.group(0)).strip()
        return None

    def nearby_pct(after_pos, radius=400):
        chunk = text[after_pos: after_pos + radius]
        # 明确排除「剩余用量不超过 10%」
        m = re.search(r"(?<!不超过\s)(?<!不超过)剩余\s*(\d+(?:\.\d+)?)\s*%", chunk)
        if m and "不超过" not in text[max(0, after_pos + m.start() - 8): after_pos + m.start()]:
            return _pct(m.group(1)), "remaining", m.group(0)
        m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(remaining|left)\b", chunk, re.I)
        if m:
            return _pct(m.group(1)), "remaining", m.group(0)
        m = re.search(r"(?:已用|已使用)\s*(\d+(?:\.\d+)?)\s*%", chunk)
        if m:
            return _pct(m.group(1)), "used", m.group(0)
        m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*used\b", chunk, re.I)
        if m:
            return _pct(m.group(1)), "used", m.group(0)
        return None

    specs = [
        (r"每月使用限额|Monthly(?: usage)? limit", "每月使用限额"),
        (r"每周限额|Weekly(?: usage)? limit", "每周限额"),
        (r"5\s*小时限额|5-hour(?: usage)? limit|Five-hour(?: usage)? limit", "5 小时限额"),
    ]
    found_spans = []
    for pat, name in specs:
        m = re.search(pat, text, re.I)
        if m:
            found_spans.append((m.start(), m.end(), name, m.group(0)))
    found_spans.sort()

    for i, (start, end, name, raw) in enumerate(found_spans):
        nxt = found_spans[i + 1][0] if i + 1 < len(found_spans) else None
        got = nearby_pct(end)
        if not got:
            continue
        val, kind, quote = got
        rem = val if kind == "remaining" else _remaining_from_used(val)
        used = val if kind == "used" else _remaining_from_used(val)
        reset = nearby_reset(end, nxt)
        add_window(name, rem=rem, used=used, reset=reset, quote=quote)

    # 桌面旧口径：整页只有一处「剩余 X%」（不是权限说明里的 10%）。
    if not windows:
        m = re.search(r"剩余\s*(\d+(?:\.\d+)?)\s*%", text)
        if m and "不超过" not in text[max(0, m.start() - 12): m.start()]:
            rem = _pct(m.group(1))
            reset = nearby_reset(m.start() - 80, m.start() + 80) or nearby_reset(0, len(text), radius=len(text))
            # 上面 nearby_reset from 0 is too broad; prefer the existing dedicated search
            if not reset:
                rm = re.search(r"((?:\d+\s*天(?:\s*\d+\s*小时)?)|(?:\d+\s*小时)|(?:\d+\s*分钟))\s*后重置", text)
                if rm:
                    reset = re.sub(r"\s+", " ", rm.group(0)).strip()
            add_window("每月使用限额", rem=rem, reset=reset, quote=m.group(0))

    if not windows:
        # 最后才试英文 remaining/credits，避免把无关美元余额当成套餐额度。
        toks = tokens(text)
        for i, t in enumerate(toks):
            if re.search(r"(remaining|balance|credits?)", t, re.I) and not re.search(r"reset", t, re.I):
                for t2 in toks[i + 1 : i + 4]:
                    v = _number_from(t2)
                    if v and v[1] == "percent":
                        add_window("用量", rem=_pct(v[0]), quote=f"{t} {t2}")
                        break
                if windows:
                    break

    if not windows:
        return None

    abs_reset = _openai_absolute_reset(text)
    if abs_reset:
        for w in windows:
            if w["name"] == "每月使用限额":
                w["reset_label"] = abs_reset
                break

    # 主口径：每周 > 每月 > 5 小时。5 小时窗经常刚重置就是 100%，拿它画卡会失真。
    priority = {"每周限额": 0, "每月使用限额": 1, "5 小时限额": 2, "用量": 3}
    windows.sort(key=lambda w: priority.get(w["name"], 9))
    primary = windows[0]
    note_parts = []
    for w in windows:
        rem = w.pop("_rem")
        w.pop("_quote", None)
        part = f"{w['name']}剩余 {rem:g}%（已用 {w['used_percent']:g}%"
        if w.get("reset_label"):
            part += f"，{w['reset_label']}"
        part += "）"
        note_parts.append(part)
        w["_rem_keep"] = rem  # temp
    # restore primary rem
    primary_rem = primary["_rem_keep"]
    for w in windows:
        w.pop("_rem_keep", None)

    plan = None
    pm = re.search(r"(ChatGPT\s*(?:免费版|Free|Go|Plus|Pro(?:\s*\d+)?))", text, re.I)
    if pm:
        plan = pm.group(1)

    out = dict(
        value=primary_rem,
        unit="百分比",
        note=("；".join(note_parts) if len(note_parts) > 1 else (f"每月使用限额剩余（Codex / Work / Excel 共享）" + (f"；{primary.get('reset_label')}" if primary.get("reset_label") else "") if primary["name"] == "每月使用限额" and len(windows) == 1 else note_parts[0])),
        quote=f"{primary['name']} 剩余 {primary_rem:g}%",
        usage_windows=[{k: v for k, v in w.items() if not k.startswith("_")} for w in windows],
    )
    if plan:
        out["plan"] = plan
    if primary.get("reset_label"):
        out["renewal"] = {"label": primary["reset_label"], "kind": "refresh"}
    return out


LEARNED_FILENAME = "learned_rules.json"
SEED_PATH = Path(__file__).with_name("learned_rules.seed.json")  # 仓库里的种子，只读
LEARNED_PATH: Path | None = None   # 测试注入用；None 表示按数据目录解析
_learned_path: Path | None = None
_learned_cache: dict | None = None


def learned_path() -> Path:
    """运行时规则文件的位置：数据目录优先，解析不出来才退化到仓库内（测试/CI）。"""
    global _learned_path
    if LEARNED_PATH is not None:      # 单测注入的临时路径优先，绝不碰真实数据
        return LEARNED_PATH
    if _learned_path is None:
        try:
            import sys

            root = Path(__file__).resolve().parents[2]
            tools_dir = str(root / "tools")
            if tools_dir not in sys.path:
                sys.path.insert(0, tools_dir)
            from data_path import learned_rules_path as _resolve

            _learned_path = _resolve()
        except Exception:
            _learned_path = SEED_PATH
    return _learned_path


def load_learned(force: bool = False) -> dict:
    """自学习规则（由兜底 agent 成功后反推得到），每次运行自动加载。"""
    global _learned_cache
    if _learned_cache is not None and not force:
        return _learned_cache
    path = learned_path()
    try:
        if not path.exists() and SEED_PATH.exists() and path != SEED_PATH:
            # 首次迁移：把仓库里的种子搬到数据目录，之后只写数据目录
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(SEED_PATH.read_text(encoding="utf-8"), encoding="utf-8")
        _learned_cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (json.JSONDecodeError, OSError):
        _learned_cache = {}
    return _learned_cache


def save_learned(rules_map: dict) -> None:
    global _learned_cache
    path = learned_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rules_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _learned_cache = rules_map


def apply_learned(account: dict, text: str):
    """命中自学习规则就返回结果；模式失配返回 None（交给兜底并累计 misses）。"""
    lr = load_learned().get(account["id"])
    if not lr or lr.get("disabled"):
        return None
    try:
        m = re.search(lr["pattern"], text)
    except re.error:
        return None
    if not m:
        return None
    value = _to_float(m.group(1))
    if value is None:
        return None
    value = value * lr.get("multiplier", 1)
    got = {
        "value": value,
        "unit": lr.get("unit") or account.get("unit"),
        "note": "自学习规则（兜底成功后固化）",
        "quote": m.group(0)[:160],
    }
    ok, _ = sanity(account, got)
    return got if ok else None


def mark_result(account_id: str, ok: bool) -> None:
    """自学习规则的效果记账：连续 3 次失配就禁用，等人工补充规则。"""
    rules = load_learned()
    lr = rules.get(account_id)
    if not lr:
        return
    if ok:
        lr["hits"] = lr.get("hits", 0) + 1
        lr["misses"] = 0
    else:
        lr["misses"] = lr.get("misses", 0) + 1
        if lr["misses"] >= 3:
            lr["disabled"] = True
    save_learned(rules)


def extract(account: dict, text: str):
    """统一入口：先用人工规则，再试自学习规则。

    自动续费在最后统一补一次：凡是页面提到「自动续费/自动续期」的都记下来，
    不必在每个账户的规则里各写一遍（WorkBuddy 和 B 站写在同一张卡上，
    但一个是「连续包月 · 到期自动续费」，一个是「1 自动续期」）。
    """
    fn = RULES.get(account["id"])
    if fn:
        got = fn(text)
        if got:
            got["_rule_source"] = "builtin"
            return enrich_subscription(_with_auto_renew(got, text), text)
    got = apply_learned(account, text)
    if got:
        got["_rule_source"] = "learned"
        return enrich_subscription(_with_auto_renew(got, text), text)
    return got


def _with_auto_renew(got: dict, text: str):
    # 规则自己读到的优先，不覆盖。
    if "auto_renew" not in got:
        flag = _auto_renew_flag(tokens(text))
        if flag is not None:
            got["auto_renew"] = flag
            got["auto_renew_quote"] = "自动续费生效" if flag else "未开启自动续费"
    return got


# 订阅时间与余额是两件事。额度页上的「到期时间 / Renews on」是唯一一处
# 会随续费变化的事实，不能只靠兜底 agent 偶尔读到——用户续了年、升了级，
# 账本得跟着走。这里做成通用规则，任何账户的文本都能抽。
_CN_DATE = r"\d{4}\s*[年/.-]\s*\d{1,2}\s*[月/.-]\s*\d{1,2}\s*日?(?:\s*\d{1,2}:\d{2}(?::\d{2})?)?"
_EN_DATE = r"[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4}"


def _sub_date(raw: str):
    got = parse_date(raw)
    if got:
        return got
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(" ".join(raw.split()), fmt).isoformat(timespec="seconds"), raw
        except ValueError:
            continue
    return None


# 订阅页上的商品名就是「我现在到底付的哪一档」。Google 在 2026-12 把 Pro 升成了
# Ultra（20 TB），价格从 $19.99 跳到 $99.99，但账本里的 plan 是手写的、永远不会变，
# 于是月费表一直按 Pro 算。商品名只能从这个 anchor 文本里读，它是唯一一处写着档位。
_PLAN_NAME_RE = re.compile(
    r'(?m)^\s*text\s+"((?:Google\s+)?AI\s+(?:Plus|Pro|Ultra)\b[^"]{0,40})"'
)


def parse_subscription_plan(text: str) -> str | None:
    """从订阅页读出当前档位名（如「Google AI Ultra (20 TB)」）。读不到返回 None。"""
    m = _PLAN_NAME_RE.search(text or "")
    if not m:
        return None
    name = re.sub(r"\s+", " ", m.group(1)).strip()
    # 「续订日期：…」常被拼进同一行，切掉它，别让档位名带上日期。
    name = re.split(r"\s*(?:续订日期|Renews?\s+on|到期时间)\s*[:：]?", name)[0].strip()
    return name[:60] or None


def parse_subscription(text: str):
    """从任意订阅/账单页文本里读「订阅时间」。

    三种写法语义不同，不能混：
      续订日期 / Renews on  —— 下次扣费日。月付连续订阅到这里不会停，只是扣钱。
      到期时间 / Plan ends  —— 权益真的在这一天结束。
      2026.12.08 到期       —— 同上，只是日期在前。

    读不到返回 None：不按月付推算下一个周期，那会造出一个页面上不存在的日期。
    """
    body = text or ""
    renewal = None
    for semantics, pat in (
        # 标签和日期之间常夹着快照节点（text "到期时间" / text "2027/01/01"），
        # 允许 40 个非数字字符，而不是只吃空白。
        ("renews", rf"(?:续订日期|下次续费日?|下次扣费日?|Renews?\s+on)[^0-9]{{0,40}}?({_CN_DATE}|{_EN_DATE})"),
        ("expires", rf"(?:到期时间|到期日|有效期至|Plan\s+ends(?:\s+on)?|ends\s+on|expires?\s+on)[^0-9]{{0,40}}?({_CN_DATE}|{_EN_DATE})"),
        ("expires", rf"({_CN_DATE})\s*到期"),
    ):
        m = re.search(pat, body, re.I)
        if not m:
            continue
        got = _sub_date(m.group(1))
        if got:
            raw = m.group(1).strip()
            label = f"续订日期 {raw}" if semantics == "renews" else f"{raw} 到期"
            renewal = {"label": label[:80], "at": got[0], "semantics": semantics}
            break
    if not renewal:
        return None
    auto = None
    if re.search(r"(won'?t renew|will not renew|已取消自动续|已关闭自动续|未开启自动续)", body, re.I):
        auto = False
    elif re.search(r"(到期自动续费|自动续费中|已开启自动续|关闭自动续费|取消自动续费|自动续期|auto-renew)", body, re.I):
        auto = True
    if auto is None and renewal["semantics"] == "renews":
        # 页面写「续订日期 / Renews on」，本身就是「到那天会再扣一次」，
        # 不写自动续费字样也不代表要人工去续。
        auto = True
    return {**renewal, "auto_renew": auto}


def enrich_subscription(got: dict, text: str):
    """规则命中后补订阅时间：已有 renewal 的不覆盖，没有的从页面读。"""
    sub = parse_subscription(text)
    if not sub:
        return got
    got.setdefault("renewal", {"label": sub["label"], "at": sub["at"], "semantics": sub["semantics"]})
    if isinstance(sub.get("auto_renew"), bool) and "auto_renew" not in got:
        got["auto_renew"] = sub["auto_renew"]
    return got


RULES = {
    "openrouter": rule_openrouter,
    "workbuddy": rule_workbuddy,
    "fish-audio": rule_fish,
    "minimax-api": rule_minimax,
    "listenhub": rule_listenhub,
    "deepseek-api": rule_deepseek,
    "devin-pro": rule_devin,
    "jimeng-vip": rule_jimeng,
    "libtv-vip": rule_libtv,
    "bilibili-vip": rule_bilibili,
    "gemini": rule_gemini,
    "antigravity": rule_antigravity,
    "younavi": rule_younavi,
    "grok-bot-ultra": rule_grok,
    "openai-pending": rule_openai,
}


def sanity(account: dict, got: dict) -> tuple[bool, str]:
    """一致性校验：数值、单位、范围、与账户声明单位是否相符。"""
    value = got.get("value")
    if value is None:
        return False, got.get("not_verified") or "规则没有读到数字"
    unit = got.get("unit") or ""
    declared = account.get("unit") or ""
    if declared and unit:
        canon = {
            "元": "cny", "人民币": "cny", "CNY": "cny",
            "美元": "usd", "USD": "usd", "US$": "usd",
            "积分": "credits", "大积分": "credits",
            "百分比": "percent", "用量百分比": "percent", "%": "percent",
            "GB": "gb", "GB/月": "gb",
            "额度": "quota", "套餐": "quota",
        }
        if canon.get(unit, unit) != canon.get(declared, declared):
            return False, f"单位不一致：页面读到「{unit}」，账户声明「{declared}」"
    if unit == "百分比":
        if not (0 <= value <= 100):
            return False, f"百分比越界：{value}"
    else:
        if abs(value) > 1e8:
            return False, f"数值异常：{value}"
    return True, "ok"
