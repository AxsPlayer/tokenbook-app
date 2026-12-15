// 总账页按订阅金额、账户额度、用量和明细组织。账单与用量使用独立数据源。
//
// 数据全部复用 operate.js 里已有的口径函数（monthlyCostSummary / attentionEvents /
// todoItems / quotaDeadline），这里只换呈现。口径改了只改一处。
/* global state, show, esc, formatNum, monthlyCostSummary, monthlyCostBoard, attentionEvents, todoItems,
   quotaDeadline, shortPlan, unitText, collectButton, render */

const LG_RED_DAYS = 2;      // ≤2 天用完 / 到期：红
const LG_WARN_DAYS = 5;     // ≤5 天进待办预警（断供、到期、重置前浪费）：留足分配时间
const LG_WASTE_PCT = 30;    // 重置前预计还剩 ≥30% 才提醒「趁重置前优先用」
const LG_AMBER_DAYS = 14;   // 额度表里 14 天内用完：琥珀

function lgSpend() {
  const sp = state.spend || {};
  return new Map((sp.series || []).map((s) => [s.id, s]));
}

function lgDays(n) {
  if (n == null) return null;
  if (n <= 0) return "已用完";
  if (n < 1) return `约 ${Math.max(1, Math.round(n * 24))} 小时`;
  if (n < 2) return "约 1 天";
  return `约 ${Math.round(n)} 天`;
}

// 速度是用多长的样本推的：不写这一句，「约 3 天」就等于凭空长出来的。
function lgBasis(hours) {
  const h = Number(hours);
  if (!Number.isFinite(h) || h <= 0) return "";
  if (h < 24) return `${Math.max(1, Math.round(h))} 小时`;
  const d = h / 24;
  return `${d < 10 ? Math.round(d * 10) / 10 : Math.round(d)} 天`;
}

// 待办卡右上角时间标签用：只给时长（5 小时 / 3 天），前缀由标签自己写。
function lgSpan(days) {
  const d = Number(days);
  if (!Number.isFinite(d)) return "";
  if (d <= 0) return "已过期";
  if (d < 1 / 24) return `${Math.max(1, Math.round(d * 1440))} 分钟`;
  // 两天以内直接说到小时：这种距离说「1 天」等于没说，今天还是明天差很多。
  if (d < 2) return `${Math.max(1, Math.round(d * 24))} 小时`;
  return `${Math.round(d)} 天`;
}

// 分批积分：一笔一行。给量、给到期的北京时刻、给还剩多久。
// 同一天到期的多批先合并——WorkBuddy 在 01-01 有两批，拆开看只会以为日期不同。
function lgBatchRows(b) {
  const qs = quotaBatches(b).filter((q) => Number(q.value) > 0 && Number.isFinite(Date.parse(String(q.expires_at || ""))));
  if (!qs.length) return null;
  const groups = [];
  for (const q of qs.slice().sort((x, y) => Date.parse(x.expires_at) - Date.parse(y.expires_at))) {
    const at = Date.parse(q.expires_at);
    const hit = groups.find((g) => g.at === at);
    if (hit) hit.value += Number(q.value);
    else groups.push({ at, value: Number(q.value), reset: /重置/.test(String(q.reset_label || "")) });
  }
  if (groups.length < 2) return null;
  return { unit: unitText((b.balance || {}).unit) || "积分", groups };
}

// 分批明细块：三列对齐（量 / 时刻 / 还剩），不到 5 天的那行标红。
function lgBatchBlock(bl) {
  const rows = bl.groups.map((g) => {
    const days = (g.at - Date.now()) / 864e5;
    const cls = days < 0 ? " is-out" : days < 5 ? " is-red" : "";
    const span = days < 0 ? "已过期" : `${lgSpan(days)}后`;
    return `<span class="lg-bl-row${cls}">
      <b class="num">${formatNum(g.value)} ${show(bl.unit)}</b>
      <i class="num">${lgDayLabel(g.at)}</i>
      <em class="num">${show(span)}</em>
    </span>`;
  }).join("");
  return `<span class="lg-bl-cap">共 ${bl.groups.length} 批 · 北京时间</span>${rows}`;
}

// 一批积分占整笔多少：只写「12-06 到期」会让人以为整笔都没了。
// 给出「这一批多少 + 占几成」，比例不到 10% 的算小批次，只提醒不报警。
function lgShare(part, total, unit) {
  const p = Number(part), t = Number(total);
  if (!Number.isFinite(p) || !(t > 0)) return null;
  const pct = (p / t) * 100;
  const pctText = pct < 1 ? "不到 1%" : `${pct < 10 ? pct.toFixed(1) : Math.round(pct)}%`;
  return { pct, pctText, text: `${formatNum(p)} ${unit || "积分"}（${pctText}）` };
}

// 额度表用：这一波到期占整笔多少。48 小时内一起到期的算同一波——
// WorkBuddy 的四批全挤在 01-01 前后，按「首批 100 分」算成小批次是错的，
// 那一波其实是 99% 的余额。
function lgBatchShare(b, dl) {
  const bl = lgBatchRows(b);
  if (!bl) return null;
  const first = bl.groups[0].at;
  const wave = bl.groups.filter((g) => g.at - first <= 48 * 3600e3).reduce((a, g) => a + g.value, 0);
  return lgShare(wave, Number((b.balance || {}).value), unitText((b.balance || {}).unit));
}

// 距到期还有多久：看到「12-13 10:23」还要自己算，这里直接给天数。
// 不到一天说小时，不到一小时说分钟；已过就说「已过」，不装作还没到。
function lgEta(at) {
  if (!Number.isFinite(at)) return { text: "", tone: "" };
  const ms = at - Date.now();
  const abs = Math.abs(ms);
  let span;
  if (abs < 36e5) span = `${Math.max(1, Math.round(abs / 6e4))} 分钟`;
  else if (abs < 864e5) span = `${Math.max(1, Math.round(abs / 36e5))} 小时`;
  else span = `${Math.round(abs / 864e5)} 天`;
  const days = abs / 864e5;
  const tone = ms < 0 ? "past" : days <= LG_RED_DAYS ? "now" : days <= LG_WARN_DAYS ? "soon" : "";
  return { text: ms >= 0 ? `还有 ${span}` : `已过 ${span}`, tone };
}

// 时刻 + 相对量一起说：「12-06 16:23 北京 · 还有 5 小时」
// 北京日历口径的今天 / 明天 / 后天：日期写「12-06」但其实是今天下午时，
// 人对着自己的日历会算成明天，顺手把日子说成相对词，省得自己推。
function lgBjDate(ts) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(ts));
}
function lgDayWord(at) {
  if (!Number.isFinite(at)) return "";
  const a = lgBjDate(at), n = lgBjDate(Date.now());
  if (a === n) return "今天";
  const d = Math.round((Date.parse(`${a}T00:00:00Z`) - Date.parse(`${n}T00:00:00Z`)) / 864e5);
  return d === 1 ? "明天" : d === 2 ? "后天" : "";
}
// 分批行：给到期的日子。今天 / 明天 / 后天 只留时刻，远的照旧写月日。
function lgDayLabel(at) {
  const md = lgShortDate(new Date(at).toISOString());
  const w = lgDayWord(at);
  return w ? `${w} ${md.slice(6)}` : md;
}
// 到期标签：把「12-06 16:23 北京」换成「今天 16:23 北京」。只有带时刻的才换，纯日期不动。
function lgWhenLabel(dl) {
  const label = String((dl && dl.label) || "");
  if (!dl || !Number.isFinite(dl.at)) return label;
  const m = label.match(/^(\d{2}-\d{2})([\s\S]*)$/);
  const w = lgDayWord(dl.at);
  if (!w || !m || m[2].indexOf(":") < 0) return label;
  return `${w}${m[2]}`;
}
function lgDeadlineText(dl) {
  if (!dl) return "";
  const eta = lgEta(dl.at);
  const label = /首批/.test(dl.kind || "") ? `首批 ${lgWhenLabel(dl)}` : lgWhenLabel(dl);
  return eta.text ? `${label} · ${eta.text}` : label;
}

// 本机时钟。页面全按北京时间走，但看的人用的是自己的日历，
// 两边差着时区时，光写「今天 16:25 北京」他会以为是明天。
function lgLocalClock() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function lgShortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(5, 10);
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  }).formatToParts(d);
  const g = (t) => (parts.find((x) => x.type === t) || {}).value || "";
  return `${g("month")}-${g("day")} ${g("hour")}:${g("minute")}`;
}

// 余额显示成「剩多少」：百分比直接写，积分/货币写数字+单位
function lgRemain(b) {
  const bal = b.balance || {};
  const v = Number(bal.value);
  if (!lgHasQuota(b)) return { text: "未核验", pct: null };
  const unit = String(bal.unit || "").trim();
  if (/^(百分比|%|％)$/.test(unit)) return { text: `${formatNum(v)}%`, pct: v >= 0 && v <= 100 ? v : null };
  const money = { 元: "¥", 美元: "$" }[unit];
  const text = money ? `${money}${formatNum(v)}` : `${formatNum(v)} ${unitText(unit)}`;
  const used = lgUsageRate(b).pct;
  return { text, pct: used == null ? null : 100 - used };
}

// 快重置但还剩大量额度：算一下按现在速度到重置时还会浪费多少。
// 只在「重置」类节点生效（积分过期另有专门提醒），提前 LG_WARN_DAYS 天给足分配时间。
function lgWasteInfo(b, s, dl) {
  if (!lgHasQuota(b) || b.subscription_quota || !dl || !dl.at || !/重置/.test(dl.kind || "")) return null;
  const daysToReset = (dl.at - Date.now()) / 86400000;
  if (!(daysToReset > 0 && daysToReset <= LG_WARN_DAYS)) return null;
  const rem = lgRemain(b);
  const r = (s && s.runway) || {};
  // 速度是拿不到 6 小时的样本推的：不拿它算「重置前会剩多少」——一小时的斜率
  // 乘五天，结论必然是错的，而这种错会直接变成一条「赶紧去用」的琥珀色提醒。
  // 首次采集可能只有余额，没有可比序列。缺少速度不能当作消耗为零。
  if (r.confidence === 'low' || !Number.isFinite(r.rate_per_day) ||
      !Number.isFinite(r.basis_hours) || r.basis_hours < 6) return null;
  let pct = rem.pct;
  let dailyDropPct = 0;
  if (pct != null) {
    // 积分消耗速度以积分/天记录，按同一总额换算成百分点/天。
    const cap = /^(百分比|%|％)$/.test(b.balance.unit.trim()) ? 100 : Number(b.quota_denominator);
    if (r.rate_per_day < 0) dailyDropPct = Math.abs(r.rate_per_day) * 100 / cap;
  } else if (s && s.points && s.points.length) {
    const peak = Math.max(...s.points.map((p) => Number(p[1])).filter(Number.isFinite));
    const now = Number((b.balance || {}).value);
    if (peak > 0 && Number.isFinite(now)) {
      pct = Math.max(0, Math.min(100, (now / peak) * 100));
      if (r.rate_per_day != null && r.rate_per_day < 0) dailyDropPct = (Math.abs(r.rate_per_day) / peak) * 100;
    }
  }
  if (pct == null || pct < LG_WASTE_PCT) return null;
  const projectedLeft = Math.max(0, pct - dailyDropPct * daysToReset);
  if (projectedLeft < LG_WASTE_PCT) return null;
  return {
    daysToReset,
    pct,
    projectedLeft: Math.round(projectedLeft),
    needPerDay: Math.round(pct / Math.max(daysToReset, 0.5)),
  };
}

// 周期边界可能落在连续的满额读数之间，服务端只按余额跳升切段时会漏掉这种重置。
function lgCycleSpend(s, dl) {
  const r = s?.runway;
  if (!r || r.days_left === 0) return s;
  const hours = {'周额度':168, '日额度':24, '5h 额度':5}[dl?.cycle];
  const start = dl?.at - hours * 3600e3;
  const points = s.points || [];
  const crossed = Date.parse(points[0]?.[0]) < start;
  const current = crossed ? points.filter(p => Date.parse(p[0]) >= start) : points;
  const first = current[0], last = current[current.length - 1];
  const span = current.length ? (Date.parse(last[0]) - Date.parse(first[0])) / 3600e3 : crossed ? 0 : r.basis_hours;
  if (span < 6 || (r.basis_hours != null && r.basis_hours < 6)) {
    return {...s, runway:{...r, confidence:'low', basis_hours:span, days_left:null, rate_per_day:null, empty_at:null}};
  }
  if (!crossed) return s;
  const rate = (last[1] - first[1]) * 24 / span;
  const days = rate < 0 ? last[1] / -rate : null;
  return {...s, runway:{...r, basis_hours:span, rate_per_day:rate, days_left:days,
    empty_at:days == null ? null : new Date(Date.parse(last[0]) + days * 864e5).toISOString()}};
}

// ---------------------------------------------------------------- 1. 待办
// 把四类信号合成一张清单，按紧急度排：
//   · 额度跑道 ≤ 5 天（含已用完）：≤2 天红，3–5 天琥珀
//   · 快重置且预计浪费 ≥ 30%（≤ 5 天内重置）：琥珀，提醒优先消耗
//   · 会员到期 / 积分过期 ≤ 5 天（小额积分 < 余额 10% 降为琥珀）
//   · todoItems 里的系统问题（透支、采集超期、续费没扣上）
function lgTodos() {
  const items = (state.billing.items || []).filter((b) => !b.hidden);
  const spend = lgSpend();
  const out = [];
  const seen = new Set();

  for (const b of items) {
    if (lgRunwayMuted(b)) continue; // 手动屏蔽的账户不参与额度预警
    if (!lgHasQuota(b)) continue;
    const dl = quotaDeadline(b);
    const s = lgCycleSpend(spend.get(b.id), dl);
    const r = s?.runway;
    if (r?.confidence === 'low' && r.days_left !== 0) continue;
    if (r?.days_left === 0 && Number(b.balance.value) > 0) continue;
    if (r && r.days_left != null && r.days_left <= LG_WARN_DAYS) {
      // 重置比用完早，就不算「会断」——但已经是 0 的仍然要报：重置前调不了
      const resetsFirst = r.days_left > 0 && dl && dl.at && r.empty_at && dl.at < Date.parse(r.empty_at);
      if (!resetsFirst) {
        const rem = lgRemain(b);
        const rate = r.rate_per_day != null ? `每天掉 ${formatNum(Math.abs(r.rate_per_day))}${unitText((b.balance || {}).unit)}` : "";
        const urgent = r.days_left <= LG_RED_DAYS;
        const cyc = dl && dl.cycle ? dl.cycle : "";
        out.push({
          tone: urgent ? "red" : "amber",
          quotaId: b.id,
          risk: r.days_left <= 0 ? '额度已用完' : `按近期用量，预计 ${lgSpan(r.days_left)}后用完`,
          rank: r.days_left,
          key: cyc || "额度",
          eta: r.days_left <= 0 ? { head: "", body: "已用完" } : { head: "剩", body: lgSpan(r.days_left) },
          title: `${b.name} 剩 ${rem.text}`,
          detail: [rate, dl ? `${dl.kind || "重置"} ${lgDeadlineText(dl)}` : "", r.days_left <= 0 ? "重置前调不了" : "提前安排切换或充值"].filter(Boolean).join("，") + "。",
          href: "#/overview?s=quota",
          act: "看额度",
        });
        seen.add(b.id);
        continue;
      }
    }
    const waste = lgWasteInfo(b, s, dl);
    if (waste) {
      const rem = lgRemain(b);
      const resetKind = (dl && dl.kind) || "重置";
      out.push({
        tone: "amber",
        quotaId: b.id,
        risk: `距重置 ${lgSpan(waste.daysToReset)}，预计剩余 ${waste.projectedLeft}%`,
        rank: 8 + waste.daysToReset,
        key: (dl && dl.cycle) || "额度",
        eta: { head: "距重置", body: lgSpan(waste.daysToReset) },
        title: `${b.name} 剩 ${rem.text} · 趁重置前用`,
        detail: `${lgDeadlineText(dl)} ${resetKind}，按现在速度到时候还剩约 ${waste.projectedLeft}%，建议每天用约 ${waste.needPerDay}%。`,
        href: "#/overview?s=quota",
        act: "看额度",
      });
      seen.add(b.id);
    }
  }

  let attn = [];
  try { attn = attentionEvents(items) || []; } catch (e) { attn = []; }
  for (const e of attn) {
    const id = e.itemId || e.name;
    if (seen.has(id)) continue;
    const d = e.days;
    if (d == null || d > LG_WARN_DAYS) continue;
    const owner = items.find((x) => x.id === e.itemId || x.name === e.name) || {};
    if (owner.id && lgRunwayMuted(owner)) continue; // 手动屏蔽的账户也不报到期待办
    // 重置类已在上面按「浪费预警」处理；review 是停在上一期的提示，不进待办。
    if (e.kind !== "member" && e.kind !== "credit") continue;
    const kind = e.kind === "credit" ? "积分到期" : "到期";
    // 积分过期：取即将过期的这一批数量（e.batches[0].num），而不是整账户总余额 e.num。
    const bal = Number((owner.balance || {}).value);
    const expNum = Number((e.batches && e.batches[0] ? e.batches[0].num : e.num) || 0);
    const sh = e.kind === "credit" ? lgShare(expNum, bal, unitText((owner.balance || {}).unit)) : null;
    // 只占余额一小撮（如即梦 44 / 25,501 = 0.2%）不值得用红或琥珀：卡片降成中性，
    // 文案直说「其余 25,457 不受影响」。要么整笔都在到期，要么就别吓人。
    const small = !!sh && sh.pct < 10;
    const restNum = Number.isFinite(bal) && bal > expNum ? bal - expNum : null;
    const dayTxt = String(e.iso || "").slice(5);
    out.push({
      tone: small ? "quiet" : d <= 1 ? "red" : "amber",
      rank: (small ? 20 : 10) + d,
      key: small ? "小批次到期" : kind,
      eta: (() => {
        const ms = Number.isFinite(e.at) ? e.at - Date.now() : null;
        // 已经过期的批次不能说「剩 已过期」：剩是给未来的，过去的事件直接说已过期。
        if (ms != null) {
          return ms <= 0 ? { head: "", body: "已过期" } : { head: "剩", body: lgSpan(ms / 864e5) };
        }
        return d <= 0 ? { head: "", body: "今天" } : { head: "剩", body: lgSpan(d) };
      })(),
      title: `${e.name || owner.name} · ${dayTxt}`,
      scope: sh ? `${small ? "仅 " : "本批 "}${sh.text}` : "",
      detail: kind === "积分到期"
        ? (small && restNum != null
          ? `其余 ${formatNum(restNum)} 积分不受影响，${dayTxt} 当天用掉即可。`
          : `${dayTxt} 到期作废，先用掉。`)
        : `${shortPlan(owner) || "会员"}，不续就会在 ${dayTxt} 停掉。`,
      href: "#/overview?s=quota",
      act: kind === "积分到期" ? "看额度" : "去续费",
    });
    seen.add(id);
  }

  let extra = [];
  try { extra = todoItems({ skipExpiry: true }) || []; } catch (e) { extra = []; }
  // 系统级问题（采集超期、采集中断、透支、续费没扣上）：high 用红，mid 用琥珀。
  // low（没定时唤醒、断电不自启）是体检建议，不占待办位，留在明细里。
  for (const t of extra) {
    if (seen.has(t.id) || (t.tone !== "high" && t.tone !== "mid")) continue;
    const high = t.tone === "high";
    out.push({ tone: high ? "red" : "amber", rank: high ? 5 : 15, key: high ? "要处理" : "留意", title: t.title, detail: t.detail, href: t.href, act: t.link || "去处理" });
  }

  out.sort((a, b) => a.rank - b.rank);
  return out;
}

function lgTodoBoard(list) {
  const other = list.filter(t => !t.quotaId);
  if (list.length && !other.length) return '';
  list = other;
  if (!list.length) {
    return `<div class="lg-calm"><span class="lg-calm-dot"></span><b>今天没有要动手的</b><span>没有 ${LG_WARN_DAYS} 天内会用完、到期或将浪费的额度。</span></div>`;
  }
  const LIMIT = 6;
  const open = !!state.lgTodosOpen;
  const shown = open ? list : list.slice(0, LIMIT);
  // 2 项或 4 项排成 2 列，不留孤零零的空位；其余用 3 列。
  const cols = (shown.length === 2 || shown.length === 4) ? 2 : 3;
  const cards = shown.map((t) => `
    <a class="lg-todo is-${t.tone}" href="${esc(t.href)}">
      <span class="lg-todo-head">
        <span class="lg-todo-k">${show(t.key)}</span>
        ${t.eta ? `<span class="lg-todo-eta">${t.eta.head ? `<i>${show(t.eta.head)}</i>` : ""}<b>${show(t.eta.body)}</b></span>` : ""}
      </span>
      <b class="lg-todo-t">${show(t.title)}</b>
      ${t.scope ? `<span class="lg-todo-s">${show(t.scope)}</span>` : ""}
      <span class="lg-todo-d">${show(t.detail)}</span>
      <span class="lg-todo-act">${show(t.act)}</span>
    </a>`).join("");
  const more = list.length > LIMIT
    ? `<button type="button" class="lg-more-btn" data-lg-more-todos="1">${open ? "收起" : `展开其余 ${list.length - LIMIT} 项`}</button>`
    : "";
  return `<div class="lg-todos" data-cols="${cols}">${cards}</div>${more}`;
}

// ---------------------------------------------------------------- 2. 钱
function lgUsageRate(b) {
  const a = b.balance || {};
  if (!lgHasQuota(b)) return b.id === 'antigravity'
    ? {label:'周额度待连接',note:'用订阅账号登录 agy 后同步'} : {label:'余额待同步',note:'在设置中连接额度'};
  const pool = b.subscription_quota;
  if (pool && a.unit === '积分' && [pool.remaining,pool.total].every(Number.isFinite) && pool.total > 0 &&
      pool.remaining >= 0 && pool.remaining <= pool.total && pool.remaining <= Number(a.value) && Date.parse(pool.until) > Date.now()) {
    return {pct:100*(pool.total-pool.remaining)/pool.total, pool,
      note:`订阅剩余 ${formatNum(pool.remaining)} / ${formatNum(pool.total)} 积分`};
  }
  const remaining = Number(a.value);
  const percent = /^(%|％|百分比)$/.test(String(a.unit || '').trim());
  const cap = percent ? 100 : Number(b.quota_denominator);
  if (!Number.isFinite(cap) || cap <= 0 || !a.unit) return {label:`剩余 ${formatNum(remaining)} ${unitText(a.unit)}`, note:'本期发放额待核验'};
  if (remaining < 0 || remaining > cap) return {note:'余额超出额度范围'};
  const bucket = percent && b.usage_windows?.find(w=>w?.used_percent != null && Math.abs(100-remaining-Number(w.used_percent))<0.001);
  const note = percent ? `${bucket?.name || '额度'}剩余 ${formatNum(remaining)}%` : `剩余 ${formatNum(remaining)} / ${formatNum(cap)} ${a.unit}`;
  return {pct:100*(cap-remaining)/cap, note};
}

function lgHasQuota(b) {
  const a = b.balance || {};
  return a.status === '已核验' && (typeof a.value === 'number' || typeof a.value === 'string') &&
    String(a.value).trim() !== '' && Number.isFinite(Number(a.value));
}

// 各平台额度不相加。横轴按真实采样间隔绘制，重置、充值前的数据由服务端切段。
function lgQuotaHistory(b, series) {
  if (!lgHasQuota(b) || b.hidden || !series || unitText(series.unit) !== unitText(b.balance.unit)) return null;
  const points = (series.points || []).filter(p => Array.isArray(p) && Number.isFinite(Date.parse(p[0])) && Number.isFinite(p[1]));
  if (points.length < 2 || Date.parse(points[0][0]) >= Date.parse(points[points.length-1][0])) return null;
  const start = points[0], end = points[points.length-1];
  const delta = Math.round((end[1] - start[1])*100)/100;
  const unit = unitText(series.unit);
  const change = delta === 0 ? '余额持平' : `${delta > 0 ? '增加' : '减少'} ${formatNum(Math.abs(delta))} ${unit === '%' ? '个百分点' : unit}`;
  const label = n => `${formatNum(n)}${unit === '%' ? '%' : ' ' + unit}`;
  return {id:b.id,name:b.name,points,change,label,start,end};
}

function lgBalancePlot(h, compact = false) {
  const left = Date.parse(h.start[0]), span = Date.parse(h.end[0]) - left;
  let low = Infinity, high = -Infinity;
  for (const [,v] of h.points) { low = Math.min(low,v); high = Math.max(high,v); }
  const height = compact ? 32 : 90;
  const xy = h.points.map(([t,v]) => [
    (4 + 392*(Date.parse(t)-left)/span).toFixed(2),
    (high === low ? height/2 : 5 + (height-10)*(high-v)/(high-low)).toFixed(2)
  ]);
  const line = xy.map(p=>p.join(',')).join(' ');
  const text = `${h.name} · ${h.label(h.start[1])} → ${h.label(h.end[1])} · ${h.change}`;
  return `<svg class="lg-balance-line" viewBox="0 0 400 ${height}" preserveAspectRatio="none" role="img" aria-label="${esc(text)}">
    <polygon points="4,${height} ${line} 396,${height}" fill="currentColor" opacity="0.08"/>
    <polyline points="${line}" fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round"/>
    ${compact ? '' : xy.map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="3" fill="currentColor"><title>${esc(lgShortDate(h.points[i][0])+' · '+h.label(h.points[i][1]))}</title></circle>`).join('')}
  </svg>`;
}

// 相同账户在费用构成和余额中共用标记。只缩写默认名称，用户改名后按原文显示。
function lgProduct(b) {
  const entry = new Map([
    ['workbuddy', ['WorkBuddy','WorkBuddy',0,'M3 6l4 12 5-9 5 9 4-12']],
    ['jimeng-vip', ['即梦 maestro VIP','即梦',1,'M12 2Q12 12 2 12Q12 12 12 22Q12 12 22 12Q12 12 12 2ZM18 3v4m-2-2h4']],
    ['openai-pending', ['OpenAI · ChatGPT','ChatGPT',2,'M6 18l-2 3 6-2h4a8 8 0 1 0-4-16 8 8 0 0 0-4 15ZM8 9h8m-8 4h5']],
    ['antigravity', ['Google Antigravity','Antigravity',3,'M3 18Q7 18 10 7Q12 2 14 7Q17 18 21 18M9 16l3-4 3 4']],
    ['libtv-vip', ['LibTV 至尊版（Liblib）','LibTV',4,'M4 5h16v14H4zM10 9l5 3-5 3z']]
  ]).get(b.id);
  const fallback = [...String(b.id || '')].reduce((n,c)=>(n*31+c.charCodeAt(0))%5,0);
  const [original,name,index,path] = entry || [null,null,fallback,'M5 5h14v14H5zM9 9h6m-6 5h4'];
  return {name:original && b.name===original ? name : b.name, color:`var(--lg-c${index})`,
    mark:`<svg class="lg-mark" aria-hidden="true" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round"><path d="${path}"/></svg>`};
}

function lgQuotaCards(items, todos = []) {
  const risks = new Map(todos.filter(t => t.quotaId).map(t => [t.quotaId, t]));
  const spend = lgSpend();
  const visible = items.filter(b => !b.hidden);
  if (!visible.length) return '';
  const cards = visible.map(b => {
    const bal = b.balance || {}, known = lgHasQuota(b), rate = lgUsageRate(b);
    const pct = rate.pct == null ? null : 100 - rate.pct;
    const subscription = !known && !!b.plan && !!(b.plan_checked_at || b.membership?.verified);
    const percent = /^(百分比|%|％)$/.test(String(bal.unit || '').trim());
    const windows = Array.isArray(b.usage_windows) ? b.usage_windows : [];
    const win = percent && pct != null && windows.find(w => w?.used_percent != null && Math.abs(Number(w.used_percent) - rate.pct) < 0.001);
    const summary = known ? lgRemain(b).text : subscription ? '仅同步订阅' : '尚未读到额度';
    const cap = rate.pool ? rate.note : known && !percent && pct != null ? `总额 ${formatNum(b.quota_denominator)} ${unitText(bal.unit)}` : '';
    const hint = !known ? (subscription && b.id === 'antigravity' ? '额度需要连接 agy 命令行' : '到设置查看采集范围')
      : [cap || win?.name, pct != null ? `已用 ${rate.pct.toFixed(1)}%` : rate.note === '余额超出额度范围' ? rate.note : '未提供总额度'].filter(Boolean).join(' · ');
    const date = known ? bal.as_of : b.plan_checked_at || b.renewal_checked_at;
    const reset = rate.pool ? `订阅积分${b.id==='libtv-vip'?'重置':'到期'} ${lgShortDate(rate.pool.until)}` : win?.reset_label ? `重置 ${win.reset_label}` : '';
    const poolLabel = rate.pool ? '订阅积分剩余比例' : '剩余额度';
    const extra = b.id === 'antigravity' ? windows.filter(w=>w!==win && Number.isFinite(w?.used_percent) && w.used_percent>=0 && w.used_percent<=100) : [];
    const more = extra.length ? `<details class="lg-usage-source"><summary>其他额度</summary>${extra.map(w=>`<p>${show(w.name)} · 剩余 ${(100-w.used_percent).toFixed(1)}%${w.reset_label?`<br>重置 ${show(w.reset_label)}`:''}</p>`).join('')}</details>` : '';
    const mem = b.membership || {};
    const renewal = mem.renews_at && mem.auto_renew !== false ? `续订 ${String(mem.renews_at).slice(0,10)}` : mem.auto_renew === false && mem.expires_at ? `已关闭续订 · 到期 ${String(mem.expires_at).slice(0,10)}` : '';
    let dates = [reset, renewal];
    if (b.id === 'jimeng-vip') {
      const batches = quotaBatches(b).sort((x,y)=>Date.parse(x.expires_at)-Date.parse(y.expires_at));
      dates = batches.map(q=>`${q.bucket || '积分'} ${formatNum(q.value)} · ${lgDayLabel(Date.parse(q.expires_at))} 到期`);
      if (known && Number(bal.value) > batches.reduce((n,q)=>n+Number(q.value),0)) dates.push('部分积分有效期待核验');
      if (mem.expires_at && mem.auto_renew !== true && Number.isFinite(Date.parse(mem.expires_at))) {
        dates.push(`会员到期 ${lgBjDate(Date.parse(mem.expires_at))} ${lgShortDate(mem.expires_at).slice(6)}${mem.auto_renew===false?' · 已关闭续订':''}`);
      } else if (renewal) dates.push(renewal);
    }
    const risk = risks.get(b.id);
    const history = lgQuotaHistory(b, spend.get(b.id));
    const trend = history ? `<div class="lg-mini-history">${lgBalancePlot(history,true)}<small>${show(lgShortDate(history.start[0]).slice(0,5) === lgShortDate(history.end[0]).slice(0,5) ? lgShortDate(history.start[0]).slice(6) + ' 起' : lgShortDate(history.start[0]).slice(0,5) + ' 起')} · ${show(history.change)}</small></div>` : known ? '<small>下次采到可比余额后显示趋势</small>' : '';
    const product = lgProduct(b);
    const plan = b.plan || (known ? '账户余额' : '等待核验');
    return `<article class="lg-quota-item" data-quota-id="${esc(b.id)}" tabindex="-1" style="--product:${product.color}">
      <div class="lg-quota-name">${product.mark}<b title="${esc(b.name)}">${show(product.name)}</b>
        <small title="${date ? esc(lgShortDate(date)+' 北京时间') : ''}">${Number.isFinite(Date.parse(date)) ? show(lgDayLabel(Date.parse(date)).replace(/^今天 /,'')) : ''}</small></div>
      <span class="lg-meta" title="${esc(plan)}">${show(plan)}</span>
      <strong class="${known ? 'num' : 'lg-no-quota'}">${show(summary)}${rate.pool ? ' <small>总余额</small>' : ''}</strong>
      ${pct == null ? '' : `<div class="lg-bar" role="meter" aria-label="${poolLabel}" aria-valuenow="${pct.toFixed(1)}" aria-valuemin="0" aria-valuemax="100"><i style="width:${pct.toFixed(2)}%"></i></div>`}
      <span class="lg-quota-hint">${show(hint)}</span><div class="lg-dates">${dates.filter(Boolean).map(text => `<small>${show(text)}</small>`).join('')}${more}</div>
      ${risk ? `<small class="lg-quota-risk is-${risk.tone}" title="${esc(risk.detail)}">${show(risk.risk)}</small>` : ''}
      <a class="lg-sync-status" href="#/settings" hidden></a>${trend}
    </article>`;
  });
  return `<section id="overview-balances" class="lg-card lg-quota-panel"><div class="lg-card-h"><h2>剩余额度</h2><a href="#/settings">管理账户</a></div><div class="lg-quota-grid">${cards.join('')}</div></section>`;
}

function lgBillActions(setup, items) {
  if (!setup || setup.repo_data) return '';
  const ids = new Set(items.filter(b => !b.hidden).map(b => b.id));
  const products = (setup.products || []).filter(p => ids.has(p.id) && p.configured && !p.retired && p.channels.includes('bills'));
  if (!products.length) return '';
  let syncing = 0, pending = 0;
  const rows = products.map(p => {
    const active = p.enabled_channels || [], on = active.includes('bills');
    const c = p.connection || {}, busy = ['opening', 'waiting', 'syncing'].includes(c.phase);
    const failed = ['error', 'partial'].includes(c.phase);
    if (busy) syncing++;
    else if (!on || failed || !p.payment_count || c.phase !== 'ok') pending++;
    const msg = busy ? c.note || '正在连接' : !on ? '账单未开启' : failed ? c.note || '账单待核验'
      : p.payment_count ? `已记录 ${p.payment_count} 笔付款` : '尚未同步到付款记录';
    const label = (on ? '重新同步' : '授权并同步') + ' ' + p.name + ' 账单';
    const domain = /^https:\/\/([^/?#]+)/.exec(p.urls?.bills || '')?.[1];
    const last = p.last_payment;
    const recent = last?.currency && last.amount > 0 ? `最近实付 ${String(last.paid_at).slice(0,10)} · ${last.currency} ${Number(last.amount).toLocaleString('en-US',{minimumFractionDigits:last.currency==='CLP'?0:2})}` : '';
    const fxNote = last?.fx_cny ? `约 ${lgYuan(last.amount*last.fx_cny)} · ${last.fx_date} ${last.fx_provider} × ${last.fx_cny}` : last?.currency==='CLP' ? '暂无当期汇率，仅展示原币' : '';
    return `<div class="lg-bill-action"><span><b>${show(p.name)}</b><small>${show(msg)}</small>${[recent,fxNote,on && p.payment_count ? '' : p.bill_hint,domain && 'EgoLite · '+domain].filter(Boolean).map(t=>`<small>${show(t)}</small>`).join('')}</span>
      ${!busy && setup.ego_ready ? `<button type="button" data-lg-bills="${esc(p.id)}" aria-label="${esc(label)}">${on?'同步':'授权'}</button>` : '<a href="#/settings">查看状态</a>'}</div>`;
  }).join('');
  const status = [syncing && `${syncing} 个同步中`,pending && `${pending} 个待核对`].filter(Boolean).join(' · ') || `${products.length} 个账户已同步`;
  return `<details class="lg-sync-panel"${state.lgSyncOpen?' open':''}><summary><span>账单与同步</span><span class="lg-sync-summary${pending?' needs-check':''}">${status}</span></summary>${rows}</details>`;
}

// 每次渲染只保留一条轮询链，旧请求不得覆盖后来的授权或账本。
let lgConnectionTimer, lgConnectionVersion = 0;
async function lgRefreshConnections(retries = 2) {
  clearTimeout(lgConnectionTimer);
  const version = ++lgConnectionVersion;
  const root = document.getElementById('overview-money');
  const current = () => root?.isConnected && version === lgConnectionVersion;
  if (!current()) return;
  const later = (delay, left = 2) => {
    if (!current()) return;
    clearTimeout(lgConnectionTimer);
    lgConnectionTimer = setTimeout(() => {
      if (current()) lgRefreshConnections(left);
    }, delay);
  };
  try {
    const response = await fetch('/api/setup', {cache:'no-store'});
    if (!response.ok) throw new Error('无法读取账户状态');
    const setup = await response.json();
    if (!current() || setup.repo_data) return;
    const items = state.billing.items || [];
    const actions = document.getElementById('lg-bill-actions');
    if (actions && !actions.dataset.sending) {
      const html = lgBillActions(setup, items);
      if (html !== actions.dataset.markup) {
        actions.innerHTML = html;
        actions.dataset.markup = html;
        const panel = actions.querySelector?.('.lg-sync-panel');
        if (panel) panel.ontoggle = () => { if (panel.isConnected) state.lgSyncOpen = panel.open; };
      }
    }
    const products = setup.products.filter(p => p.configured && !p.retired);
    const busy = p => ['opening','waiting','syncing'].includes(p.connection?.phase);
    for (const card of document.querySelectorAll('#overview-balances [data-quota-id]')) {
      const p = products.find(row => row.id === card.dataset.quotaId);
      if (!p) continue;
      const status = card.querySelector('.lg-sync-status');
      const last = lgHasQuota(p) ? ' · 显示上次余额' : '';
      const phase = p.connection?.phase;
      status.textContent = !p.enabled_channels.length ? '已暂停' + last : busy(p) ? p.connection.note || '正在同步'
        : phase === 'error' ? '同步失败' + last : phase === 'partial' ? '部分同步，查看详情' : '';
      status.hidden = !status.textContent;
    }
    const stale = products.some(p => {
      const b = items.find(row => row.id === p.id);
      return !b || ['as_of','status','value','unit'].some(k => (b.balance?.[k] ?? null) !== (p.balance?.[k] ?? null)) ||
        (b.plan || '') !== (p.plan || '') || (b.quota_denominator ?? null) !== (p.quota_denominator ?? null) ||
        (b.payments_checked_at ?? null) !== (p.payments_checked_at ?? null) ||
        (b.payments || []).filter(row => row && row.type !== 'refund' && row.paid_at && Number.isFinite(row.amount) && row.amount > 0).length !== p.payment_count;
    });
    if (products.some(busy) || (stale && !canSoftRefresh())) later(3000);
    if (!stale || !canSoftRefresh()) return;
    const [fresh, trends] = await Promise.all([
      fetch('/api/billing', {cache:'no-store'}),
      fetch('/api/spend', {cache:'no-store'}).then(r=>r.ok?r.json():null).catch(()=>null)
    ]);
    if (!fresh.ok) throw new Error('无法读取账本');
    const billing = await fresh.json();
    if (!current()) return;
    if (!canSoftRefresh()) return later(3000);
    if (Array.isArray(billing.items) && JSON.stringify(billing.items) !== JSON.stringify(items)) {
      state.billing = billing;
      if (Array.isArray(trends?.series)) state.spend = trends;
      render();
    }
  } catch (_) {
    if (retries > 0) later(5000, retries - 1);
  }
}

document.addEventListener('click', async ev => {
  const button = ev.target.closest?.('[data-lg-bills]');
  if (!button || button.disabled) return;
  const host = button.closest('#lg-bill-actions');
  if (!host || host.dataset.sending) return;
  if (document.querySelector('.lg-cost-form[data-dirty], .cost-editor[open]')) {
    toast('请先保存正在编辑的月费，再连接账单。');
    return;
  }
  host.dataset.sending = '1';
  button.disabled = true;
  const old = button.textContent;
  button.textContent = '正在连接 EgoLite…';
  try {
    const setup = await fetch('/api/setup', {cache:'no-store'}).then(r => r.json());
    const p = setup.products.find(row => row.id === button.dataset.lgBills);
    if (!host.isConnected || !button.isConnected || setup.repo_data || !setup.ego_ready || !p?.configured || p.retired || !p.channels.includes('bills') || !Array.isArray(p.enabled_channels)) throw new Error('账户状态有变，请在设置中检查。');
    if (document.querySelector('.lg-cost-form[data-dirty], .cost-editor[open]')) throw new Error('请先保存正在编辑的月费。');
    const channels = Array.from(new Set([...p.enabled_channels, 'bills']));
    const res = await fetch('/api/setup/connect', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({products:[p.id],channels})});
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || '未能连接官网');
    if (host.isConnected) {
      delete host.dataset.sending;
      state.lgSyncOpen = true;
      delete host.dataset.markup;
      button.textContent = '同步中';
      lgRefreshConnections();
    }
  } catch (err) {
    delete host.dataset.sending;
    button.disabled = false;
    button.textContent = old;
    toast(err.message || '账单连接失败，请重试');
  }
});

function lgSubscriptions(items, summary) {
  if (!items.length) return '';
  const costs = new Map(summary.rows.map(r => [r.bill.id, r]));
  const rows = items.map(b => {
    const rate = lgUsageRate(b), r = costs.get(b.id);
    const priced = r && (r.byBill || (r.price && !r.price.exempt));
    const cost = priced ? `¥${r.monthlyCny.toFixed(2)}` : b.paying === false ? '免费' : '月费待补充';
    const source = priced ? (r.byBill ? '按账单摊销' : r.price.manual ? '手动录入' : '按套餐价估算') : b.paying === false ? '不计月费' : '暂不计入汇总';
    const date = b.balance?.as_of ? String(b.balance.as_of).slice(0,10) : '';
    return `<div class="lg-subrow"><b>${show(b.name)}<small>${date ? `余额记录 ${show(date)}` : '暂无核验日期'}</small></b>
        <span>${cost}<small>${source}</small></span>
        <span>${rate.pct == null ? show(rate.label || '额度待核对') : `已用 ${rate.pct.toFixed(1)}%`}<small>${show(rate.note)}</small></span></div>`;
  });
  return `<section class="lg-card"><div class="lg-card-h"><h2>账户明细</h2><a data-lg-jump="overview-spend" href="#overview-spend">录入月费</a></div>
    ${rows.join('')}<p class="lg-meta">费用按月摊销。即梦和 LibTV 只计算订阅积分，赠送、充值和模型卡积分仅计入总余额。Google 按 Gemini 周额度计算。</p></section>`;
}

function lgCostForm(pending) {
  if (!pending.length) return '';
  return `<form class="lg-cost-form" autocomplete="off">
    ${pending.map(b => `<div class="lg-cost-entry" data-price-for="${esc(b.id)}">
      <label><b>${show(b.name)}</b><input type="number" inputmode="decimal" min="0.01" step="0.01" placeholder="填金额" aria-label="${show(b.name)}订阅金额"></label>
      <select aria-label="${show(b.name)}币种" name="currency"><option value="CNY">人民币</option><option value="USD">美元</option></select>
      <select aria-label="${show(b.name)}周期" name="cycle"><option value="monthly">月付</option><option value="yearly">年付</option></select>
      <label class="lg-start-month">价格生效月<select name="start_month" aria-label="${show(b.name)}价格生效月">${last12Months().reverse().map((m,i)=>`<option value="${m}">${m}${i?'':'（本月）'}</option>`).join('')}</select></label>
    </div>`).join('')}
    <div class="lg-cost-actions"><span class="lg-meta" role="status">可只填一项，年付填全年金额。</span><button type="submit" class="btn btn-sm">保存订阅价</button></div>
  </form>`;
}

function lgCostPayload(form) {
  const items = Object.create(null);
  for (const row of form.querySelectorAll('[data-price-for]')) {
    const input = row.querySelector('input');
    if (!input.value.trim()) continue;
    const amount = Number(input.value);
    if (!Number.isFinite(amount) || amount < 0.01 || !Number.isSafeInteger(Math.round(amount*100))) throw new Error('请填写有效的订阅金额');
    const start = row.querySelector('[name=start_month]')?.value;
    items[row.dataset.priceFor] = {amount, currency:row.querySelector('[name=currency]').value, cycle:row.querySelector('[name=cycle]').value,
      ...(last12Months().includes(start) ? {start_month:start} : {})};
  }
  if (!Object.keys(items).length) throw new Error('请至少填写一项订阅金额');
  return items;
}

document.addEventListener('click', ev => {
  const button = ev.target.closest?.('[data-lg-price-open]');
  if (!button) return;
  const details = document.querySelector('#overview-money .lg-manual');
  if (!details) return;
  details.open = true;
  const id = button.dataset.lgPriceOpen;
  const row = [...details.querySelectorAll('[data-price-for]')].find(el=>!id || el.dataset.priceFor === id);
  row?.scrollIntoView({block:'center'});
  row?.querySelector('input')?.focus({preventScroll:true});
});

document.addEventListener('input', ev => {
  const form = ev.target.closest?.('.lg-cost-form');
  if (form) form.dataset.dirty = '1';
});

document.addEventListener('submit', async ev => {
  const form = ev.target;
  if (!form.matches?.('.lg-cost-form')) return;
  ev.preventDefault();
  const status = form.querySelector('[role=status]');
  const controls = form.querySelectorAll('input,select,button');
  if (form.querySelector('button').disabled) return;
  try {
    const items = lgCostPayload(form);
    form.dataset.dirty = '1';
    controls.forEach(c => c.disabled = true);
    status.textContent = '正在保存…';
    const response = await fetch('/api/costs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({items})});
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || '保存失败，请重试');
    if (!Object.entries(items).every(([id,row]) => Object.entries(row).every(([k,v])=>data.items?.[id]?.[k]===v))) throw new Error('金额、周期或生效月未能核实，请刷新核对');
    state.costs = data;
    if (form.isConnected && state.page === 'overview') {
      render();
      document.getElementById('overview-money')?.scrollIntoView({block:'center'});
      toast('订阅价已保存，本月摊销已更新');
    }
  } catch (err) {
    status.textContent = err.message || '保存失败，请重试';
  } finally { controls.forEach(c => c.disabled = false); }
});

function lgYuan(n) {
  return '¥' + Number(n).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
}

// 未记录的月份保留空位。月摊和付款只按各自的证据分别统计。
function lgAmountTrend(s, mode='monthly', selected) {
  const paid = mode === 'paid';
  const months = last12Months(s.month).slice(-6);
  const points = months.map(month=>{
    const rows = [];
    for (const r of s.rows) {
      const value = paid ? (r.payList || []).filter(p=>p.kind!=='topup' && p.type!=='refund' && shDay(p.paid_at)?.slice(0,7)===month)
        .reduce((sum,p)=>sum+Number(p.amount)*paymentRate(p,s.rate,s.sgd),0) : r.byMonth.get(month);
      if (Number.isFinite(value) && value>0) rows.push({name:r.bill.name,value,source:paid?'已付款':r.byBill?'账单摊销':r.price?.manual?'手填价格':'套餐估算'});
    }
    const snapshot = s.data.history?.[month];
    if (!paid && month!==s.month && !snapshot?.items && Number(snapshot?.total_cny)>0) {
      return {month,rows:[{name:'历史汇总',source:'已保存',value:snapshot.total_cny}],total:Number(snapshot.total_cny)};
    }
    const total = rows.length ? rows.reduce((sum,r)=>sum+r.value,0) : null;
    return {month,rows,total};
  });
  const peak = Math.max(...points.map(p=>p.total||0));
  const chosen = points.find(p=>p.month===selected) || points[points.length-1];
  const bars = points.map(p=>{
    const known = p.total!==null;
    const label = `${p.month} · ${known ? lgYuan(p.total) : '缺少记录'}`;
    return `<button type="button" data-lg-month="${p.month}" aria-label="${label}" title="${label}" aria-pressed="${p===chosen}"><span class="lg-column">${known?`<i style="height:${Math.max(2,100*p.total/peak)}%"></i>`:'<em>—</em>'}</span><span>${Number(p.month.slice(5))}月</span></button>`;
  }).join('');
  const tabs = [['monthly','按月摊销'],['paid','订阅实付']].map(([key,label])=>`<button type="button" data-lg-amount-mode="${key}" aria-pressed="${mode===key}">${label}</button>`).join('');
  const details = chosen.rows.map(r=>`<div class="lg-amount-entry"><span>${show(r.name)} · ${r.source}</span><b>${lgYuan(r.value)}</b></div>`).join('');
  const prev = points[points.indexOf(chosen)-1]?.total;
  const delta = prev > 0 && chosen.total > 0 ? (chosen.total/prev-1)*100 : null;
  const caption = `${Number(chosen.month.slice(5))} 月${paid?'订阅实付':'订阅摊销'}`;
  const fx = s.rows.some(r=>r.payList.some(p=>p.currency && p.currency!=='CNY'));
  return `<div class="lg-amount-head"><h2>订阅金额趋势</h2><div class="lg-seg">${tabs}</div></div>
    <div class="lg-amount-stat" aria-live="polite"><div class="lg-big num">${chosen.total===null?'—':lgYuan(chosen.total)}</div>
    <div class="lg-delta"><span>${caption}</span>${delta===null?'':`<span title="上月 ${lgYuan(prev)}">环比 ${delta>=0?'+':''}${delta.toFixed(1)}%</span>`}</div></div>
    <div class="lg-amount-plot" aria-label="近六个月订阅金额">${bars}</div>
    ${chosen.total!==null ? `<details class="lg-amount-breakdown"${chosen.month!==s.month || paid?' open':''}><summary><span>${caption}明细</span><small>${paid?'不含充值与退款':'年付按月分摊'}${fx?' · 含外币折算':''}</small></summary>${details}</details>` : `<div class="lg-meta">${chosen.month} 暂无记录</div>`}`;
}

document.addEventListener('click', ev=>{
  const btn = ev.target.closest?.('[data-lg-month],[data-lg-amount-mode]');
  if (!btn) return;
  const host = btn.closest('.lg-amount-history');
  if (!host) return;
  const mode = btn.dataset.lgAmountMode || host.querySelector('[data-lg-amount-mode][aria-pressed=true]').dataset.lgAmountMode;
  const month = btn.dataset.lgMonth || host.querySelector('[data-lg-month][aria-pressed=true]').dataset.lgMonth;
  state.lgAmountMode = mode;
  state.lgAmountMonth = month;
  host.innerHTML = lgAmountTrend(monthlyCostSummary(state.billing.items||[]),mode,month);
  host.querySelector(btn.dataset.lgMonth?'[data-lg-month][aria-pressed=true]':'[data-lg-amount-mode][aria-pressed=true]')?.focus({preventScroll:true});
});

function lgMoney(items) {
  const s = monthlyCostSummary(items);
  const total = s.totalCny || 0;
  // 趋势可切换月份，右侧构成始终对应账本当月的月摊成本。

  const rows = s.rows.filter((r) => r.monthlyCny > 0).sort((a, b) => b.monthlyCny - a.monthlyCny);
  const top = rows.slice(0, 5);
  const rest = rows.slice(5);
  const restSum = rest.reduce((a, r) => a + r.monthlyCny, 0);
  // 「其余 N 项」不只是个合计：点开能看到是哪几项、各多少钱。
  // 收起时合计与条宽照旧留在原地，所以总账不会因为折叠而对不上。
  const mixOpen = !!state.lgMixOpen;
  const mixRow = (r, cls) => {
    const product = lgProduct(r.bill);
    return `<button type="button" class="lg-mix-row${cls}" style="--product:${product.color}" data-lg-account="${esc(r.bill.id)}" title="查看 ${esc(r.bill.name)} 的剩余额度">
      <span>${show(product.name)}</span><small>${(100*r.monthlyCny/(total || 1)).toFixed(1)}%</small><b class="num">${lgYuan(r.monthlyCny)}</b></button>`;
  };
  const slices = top.map(r=>[lgProduct(r.bill).color,r.monthlyCny,r.bill.name]);
  if (rest.length) slices.push(['var(--muted)',restSum,'其余账户']);
  let offset = 0;
  const segments = slices.map(([color,value,name])=>{
    const share = value/(total || 1)*100;
    const gap = slices.length>1 ? Math.min(.75,share*.18) : 0;
    const arc = `<circle cx="60" cy="60" r="51" pathLength="100" fill="none" stroke="${color}" stroke-width="13" stroke-dasharray="${share-gap} ${100-share+gap}" stroke-dashoffset="${-offset-gap/2}"><title>${show(name)} · ${lgYuan(value)}</title></circle>`;
    offset += share;
    return arc;
  }).join('');
  const wheel = `<div class="lg-wheel" aria-hidden="true"><svg viewBox="0 0 120 120">${segments}</svg><span><b>${rows.length}</b>项订阅</span></div>`;
  const mix = top.map((r) => mixRow(r, "")).join("")
    + (rest.length ? `
      <button type="button" class="lg-mix-row is-rest lg-mix-toggle" data-lg-more-mix="1" aria-expanded="${mixOpen}" title="${mixOpen ? "收起这 " + rest.length + " 项" : "点开看这 " + rest.length + " 项分别是多少"}">
        <span>其余 ${rest.length} 项<i class="lg-mix-caret" aria-hidden="true"></i></span>
        <small>${(restSum*100/(total || 1)).toFixed(1)}%</small>
        <b class="num">${lgYuan(restSum)}</b>
      </button>
      ${mixOpen ? rest.map((r) => mixRow(r, " is-sub")).join("") : ""}` : "");
  const visible = items.filter(b => !b.hidden);
  const covered = new Set(s.rows.filter(r => r.byBill || r.price).map(r => r.bill.id));
  const pending = visible.filter(b => b.paying !== false && b.category !== '非模型' && !covered.has(b.id));
  const free = visible.filter(b => b.paying === false).length;
  const summary = [`已接入 ${visible.length} 个账户`, s.priced ? `${s.priced} 个已计价` : '', pending.length ? `${pending.length} 个待补价格` : '', free ? `${free} 个免费` : ''].filter(Boolean).join(' · ');
  const noPrice = !rows.length;
  const billActions = '<div id="lg-bill-actions" aria-live="polite"></div>';
  const intro = `<div class="lg-price-state"><b>本月暂无订阅金额</b>
    ${pending.length ? '<div class="lg-meta">同步订阅账单，或<button type="button" data-lg-price-open>填写订阅金额</button>，即可查看每月费用。</div>' : ''}</div>`;
  const pendingRows = pending.map(b => {
    const row = s.rows.find(r=>r.bill.id===b.id);
    const note = row?.payList.some(p=>p.kind!=='topup' && !canAmortizePayment(b,p)) ? '已记录实付，周期待确认。可补充订阅价格和周期'
      : b.payments?.some(p=>p?.type!=='refund' && p?.currency==='CLP' && !Number.isFinite(p.fx_cny)) ? '已记录智利比索原币，缺少付款日参考汇率，暂未折算'
      : b.id==='jimeng-vip' ? '可同步官网订阅管理中的购买记录。积分明细不计入付款' : b.plan || '未读取到套餐价格';
    return `<div class="lg-price-line"><span><b>${show(b.name)}</b><small>${show(note)}</small></span><button type="button" data-lg-price-open="${esc(b.id)}">填价格</button></div>`;
  }).join('');

  return {
    total, priced: rows.length, subscriptions: lgSubscriptions(items, s),
    today: typeof opsPaidToday === "function" ? opsPaidToday(items, s) : null,
    html: `<div class="lg-money" id="overview-money">
      <section class="lg-card lg-fees">
        ${noPrice ? intro : ''}
        <div class="lg-amount-history">${lgAmountTrend(s,state.lgAmountMode,state.lgAmountMonth)}</div>
        ${rows.some(r=>!r.byBill&&!r.price?.manual)||pending.length?`<span class="lg-meta">已计入 ${rows.length} 个账户${rows.some(r=>!r.byBill&&!r.price?.manual)?' · 含套餐估算':''}${pending.length?` · 另有 ${pending.length} 个未计价`:''}</span>`:''}
      </section>
      <section class="lg-card lg-allocation">
        <div class="lg-card-h"><h2>${noPrice ? '各账户订阅' : '订阅构成'}</h2><span class="lg-meta" title="${esc(summary)}">${pending.length ? '待定价 ' + pending.length + ' 个' : `${Number(s.month.slice(5))} 月摊销 · ${lgYuan(total)}`}</span></div>
        ${mix ? `<div class="lg-allocation-body">${wheel}<div class="lg-mix">${mix}</div></div>` : pending.length ? pendingRows : `<p class="lg-empty">${visible.length ? '本月暂无可分摊的订阅费用。' : '尚未接入账户。'}</p>`}
        ${mix && pending.length ? pendingRows : ''}
        ${pending.length ? `<div class="lg-price-help">
          <p>手填金额只用于月费摊销，年付按 12 个月分摊。实付以付款记录为准。</p>
          <a href="#/settings">管理同步范围</a> · <a href="#/overview?s=balances">查看各账户剩余额度</a></div>
          <details class="lg-manual"><summary>无法同步？手动补充订阅价</summary>${lgCostForm(pending)}</details>` : ''}
        ${billActions}
        ${noPrice ? `<div class="lg-mix-foot"><span>${summary}</span><a href="#overview-spend" data-lg-jump="overview-spend">明细与改月费</a></div>` : ''}
      </section>
    </div>`,
  };
}

// ---------------------------------------------------------------- 3. 额度跑道
function lgSpark(points) {
  const v = (points || []).map((p) => Number(p[1])).filter(Number.isFinite);
  if (v.length < 2) return "";
  const step = Math.max(1, Math.floor(v.length / 24));
  const pts = v.filter((_, i) => i % step === 0 || i === v.length - 1);
  const w = 96, h = 28, mn = Math.min(...pts), mx = Math.max(...pts), r = mx - mn || 1;
  const d = pts.map((y, i) => `${((i / (pts.length - 1)) * w).toFixed(1)},${(h - 3 - ((y - mn) / r) * (h - 6)).toFixed(1)}`).join(" ");
  return `<svg class="lg-spark" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${d}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
}

function lgRunwayRows(items, sort) {
  const spend = lgSpend();
  const rows = items.map((b) => {
    const dl = quotaDeadline(b);
    const s = lgCycleSpend(spend.get(b.id), dl) || {};
    const r = s.runway || {confidence:'low', reason:'short'};
    const rem = lgRemain(b);
    // 非百分比账户的进度条：以窗口最高点为满
    let pct = rem.pct;
    if (pct == null && s.points && s.points.length) {
      const peak = Math.max(...s.points.map((p) => Number(p[1])).filter(Number.isFinite));
      const now = Number((b.balance || {}).value);
      if (peak > 0 && Number.isFinite(now)) pct = Math.max(0, Math.min(100, (now / peak) * 100));
    }
    const days = r.days_left;
    // 样本不到 6 小时推出来的速度只当参考：不标红、不进待办、不插到真警报前面。
    // 刚开的账户如果一小时掉一半，照实写出来是对的；但它还不够格叫「马上断供」。
    const lowConf = r.confidence === "low" && days != null;
    // 在重置之前会不会用完：会才算真的会断供
    const resetsFirst = days != null && days > 0 && dl && dl.at && r.empty_at && dl.at < Date.parse(r.empty_at);
    const waste = lgWasteInfo(b, s, dl);
    const tone = waste
      ? "amber"
      : days == null || resetsFirst || lowConf
        ? ""
        : days <= LG_RED_DAYS ? "red" : days < LG_AMBER_DAYS ? "amber" : "";
    return { b, s, r, dl, rem, pct, days, resetsFirst, waste, tone, lowConf };
  });
  const cost = new Map((monthlyCostSummary(items).rows || []).map((x) => [x.bill.id, x.monthlyCny]));
  if (sort === "cost") rows.sort((a, b) => (cost.get(b.b.id) || 0) - (cost.get(a.b.id) || 0));
  else rows.sort((a, b) => {
    // 1. 会用完的（含已用完）按天数升序  2. 快重置要浪费的按距重置天数升序
    // 3. 重置前用不完且充裕的按天数升序  4. 没在用的放最后
    const k = (x) => {
      if (x.days != null && !x.resetsFirst && !x.lowConf) return x.days;
      if (x.waste) return 1e4 + x.waste.daysToReset;
      // 参考值排在真警报之后：一条「按 2 小时样本推的 1 天」不该压在「已经确认真会断」上面
      if (x.lowConf) return 1e5 + x.days;
      if (x.days != null) return 1e6 + x.days;
      return 1e9;
    };
    return k(a) - k(b);
  });
  return rows;
}

function lgCycleBadge(b, dl) {
  if (dl) {
    const c = dl.cycle || "";
    const k = dl.kind || "";
    if (c === "5h 额度") return { label: "5h 重置", tone: "short" };
    if (c === "日额度") return { label: "日重置", tone: "short" };
    if (c === "周额度") return { label: "周重置", tone: "week" };
    if (c === "月额度") return { label: "月重置", tone: "month" };
    if (c === "套餐流量") return { label: "流量重置", tone: "month" };
    if (c === "套餐积分") return { label: "套餐重置", tone: "month" };
    if (c === "批次积分" || /首批/.test(k)) {
      const sh = lgBatchShare(b, dl);
      return { label: sh && sh.pct < 10 ? "小批次" : "分批到期", tone: "batch" };
    }
    if (/重置/.test(k)) return { label: "周期重置", tone: "month" };
    return { label: "按期到期", tone: "batch" };
  }
  const text = `${b.plan || ""} ${b.renewal_label || ""}`;
  if (/按量|Pay-as-you-go|钱包|充值余额/i.test(text)) return { label: "不重置", tone: "none" };
  return { label: "—", tone: "none" };
}

// 「每个额度还能撑多久」里屏蔽掉的账户：仍计入总账与支出，只是不占跑道表。
//
// 名单来自本机配置 ~/.config/tokenbook/config.json 的 runway_muted（id 列表），
// 服务经 public_settings() 透传到 state.settings。以前这里写死过 ListenHub 与
// OpenAI——那是一个人「不常用这两个」的个人偏好，进了公开仓库就变成所有人的
// 默认行为，别人 clone 下来会看到两个账户凭空消失、代码里还找不到理由。
// 没配置就不屏蔽任何一个。
function lgRunwayMuted(b) {
  const list = (state.settings && state.settings.runway_muted) || [];
  if (!list.length) return false;
  const id = String(b.id || "").toLowerCase();
  const name = String(b.name || "").toLowerCase();
  return list.some((raw) => {
    const key = String(raw || "").trim().toLowerCase();
    if (!key) return false;
    return id === key || id.startsWith(`${key}-`) || name.includes(key);
  });
}

function lgIsRunwayExcluded(b, dl) {
  const unit = String((b.balance || {}).unit || "").trim();
  // 手动屏蔽：不常用的免费版 / 试用账户，不参与额度预警
  if (lgRunwayMuted(b)) return true;
  // 现金按量充值账户（元 / 美元）：充多少花多少，不按积分或周期额度算
  if (/^(元|美元|CNY|USD|RMB)$/i.test(unit)) return true;
  // 非模型且无周期重置的会员账户（如视频网站大会员）
  if (b.category === "非模型" && (!dl || unit === "大积分")) return true;
  return false;
}

function lgRunwayTable(items) {
  // 只保留「最紧的在前」「按花费」两种排序；充值 / 非模型会员 / 手动屏蔽的账户不再进这张表
  const sort = state.lgSort === "cost" ? "cost" : "tight";
  const all = items.filter(lgHasQuota);
  const rows = lgRunwayRows(all, sort).filter((x) => !lgIsRunwayExcluded(x.b, x.dl));
  const body = rows.map(({ b, s, r, dl, rem, pct, days, resetsFirst, waste, tone, lowConf }) => {
    const unit = unitText((b.balance || {}).unit);
    const basis = lgBasis(r.basis_hours);
    const rate = r.rate_per_day != null && r.rate_per_day < 0
      ? `−${formatNum(Math.abs(r.rate_per_day))}${unit === "%" ? "%" : ` ${unit}`}/天`
      : r.rate_per_day != null
        ? (r.confidence === "low" ? "短期没动" : "近 7 天没用")
        : days === 0 ? "已见底" : r.empty ? "—" : "样本不足";
    let runway;
    if (r.empty) runway = `<b class="is-muted">—</b><span>一直是 0</span>`;
    else if (waste) runway = `<b>${days != null ? lgDays(days) : "基本没用"}</b><span>重置前预计剩 ${waste.projectedLeft}% · 优先用</span>`;
    // 「还没采到足够样本」和「照现在的用法用不完」是两件事。以前都写成「不会用完」，
    // 于是刚开的账户明明在掉，页面却告诉你用不完——那是错的，不是保守。
    // 「余额刚跳变过」还要再分一层：Fish Audio 从 Free 的 8,000 升到 Plus 的 120,000 之后，
    // 断点把曲线切在新段，本来是「换档后重新起算」，只写「只采了 2 小时」会被读成
    // 「采集坏了」——有人在截图里就是这么问的。
    else if (days == null) runway = (r.reason === "short" || r.confidence === "low")
      ? (s.jumps > 0 && (r.basis_hours || 0) < 12
          // 百分比额度往上跳通常是「重置回满」（Antigravity 每周池一到点就回 100%），
          // 说成「换档」等于把一次正常重置描述成套餐变更。积分往上跳才是真换档。
          ? (unit === "%"
              ? `<b class="is-muted">刚重置</b><span>额度回满后重新起算</span>`
              : `<b class="is-muted">刚换档</b><span>余额跳变后重新起算</span>`)
          : `<b class="is-muted">还估不出</b><span>${basis ? `只采了 ${basis}` : '等待更多采样'}</span>`)
      : `<b class="is-muted">不会用完</b><span>按现在的用法</span>`;
    else if (days <= 0) runway = `<b>已用完</b><span>${dl ? "等重置" : "要充值"}</span>`;
    else if (resetsFirst && b.id==='jimeng-vip') runway = `<b>${lgDays(days)}</b><span>按总余额估算，未扣除到期积分</span>`;
    else if (resetsFirst) runway = lowConf
      ? `<b class="is-muted">${lgDays(days)}</b><span>按 ${basis}样本推 · 重置前用不完</span>`
      : `<b>${lgDays(days)}</b><span>重置前用不完</span>`;
    else runway = lowConf
      ? `<b class="is-muted">${lgDays(days)}</b><span>按 ${basis}样本推${dl ? " · 早于重置" : ""}</span>`
      : `<b>${lgDays(days)}</b><span>${r.empty_at ? `${lgShortDate(r.empty_at).slice(0, 5)} 用完` : "用完"} · ${dl ? "早于重置" : "无重置"}</span>`;
    const meterCls = days != null && days <= 0 ? "is-out" : tone === "red" ? "is-low" : tone === "amber" ? "is-mid" : "";
    const cyc = lgCycleBadge(b, dl);
    const eta = dl ? lgEta(dl.at) : null;
    const sh = lgBatchShare(b, dl);
    const smallBatch = !!sh && sh.pct < 10;
    const shLine = sh ? `<span class="lg-share">${show(`${smallBatch ? "仅 " : "本批 "}${sh.text}`)}</span>` : "";
    // 分批账户：每一批单独一行，量 / 到期时刻 / 还剩多久，全在这一格里排。
    // 之前是跨列的整宽子行，落点正好在「剩余」下面，看着像把到期时间塞进了余额。
    const bl = lgBatchRows(b);
    const when = bl
      ? lgBatchBlock(bl)
      : !dl
      ? `<span class="is-muted">${b.id==='jimeng-vip' && Number(b.balance?.value)>0 ? '积分有效期待核验' : '无到期'}</span>`
      : `${/首批/.test(dl.kind || "") ? `首批 ${show(lgWhenLabel(dl))}` : show(lgWhenLabel(dl))}${eta && eta.text ? `<em class="lg-eta${eta.tone && !smallBatch ? ` is-${eta.tone}` : ""}">${show(eta.text)}</em>` : ""}${shLine}`;
    return `<tr>
      <td class="lg-pname"><b>${show(b.name)}</b><span>${show(shortPlan(b) || "")}</span></td>
      <td><div class="lg-meter ${meterCls}"><div class="lg-track"><i style="width:${pct != null ? pct : 0}%"></i></div><em class="num">${show(rem.text)}</em></div></td>
      <td class="lg-trend">${lgSpark(s.points)}<span class="num">${show(rate)}</span></td>
      <td class="lg-runway ${days != null && days <= 0 ? "is-red" : tone ? `is-${tone}` : ""}">${runway}</td>
      <td class="lg-cyc-cell"><span class="lg-cyc is-${cyc.tone}">${show(cyc.label)}</span></td>
      <td class="lg-r">${when}</td>
    </tr>`;
  }).join("");
  const tbody = rows.length
    ? body
    : `<tr><td colspan="6"><span class="is-muted">没有需要跟踪的额度账户</span></td></tr>`;
  const seg = [["tight", "最紧的在前"], ["cost", "按花费"]]
    .map(([k, l]) => `<button type="button" data-lg-sort="${k}" aria-pressed="${sort === k}">${l}</button>`).join("");
  const sp = state.spend || {};
  const win = sp.window || {};
  return `<section class="lg-card" id="overview-quota">
    <div class="lg-card-h">
      <div><h2>每个额度还能撑多久</h2><span class="lg-meta">先排会用完的，再排快重置要浪费的 · 近 7 天速度 · ${sp.runs || 0} 轮采集${win.hours ? ` · 已记录 ${lgBasis(win.hours)}` : ""}</span></div>
      <div class="lg-tools"><div class="lg-seg">${seg}</div>${typeof collectButton === "function" ? collectButton() : ""}</div>
    </div>
    <div class="lg-table-wrap"><table class="lg-table">
      <thead><tr><th>产品</th><th>剩余</th><th>近 7 天</th><th>按现在速度</th><th>周期</th><th class="lg-r">重置 / 到期</th></tr></thead>
      <tbody>${tbody}</tbody>
    </table></div>
  </section>`;
}

// ---------------------------------------------------------------- 入口
const lgTrend = { range: '7', client: '', date: '' };

// 仅在显示时转为百万，筛选、求和和占比始终使用原始 Token 数。
function lgTokenText(n) {
  if (!Number.isSafeInteger(n) || n < 0) return '—';
  if (n > 0 && n < 1000) return '<0.001M';
  return (n / 1e6).toLocaleString('zh-CN', {maximumFractionDigits:n < 100000 ? 3 : 2}) + 'M';
}

function lgTokenValue(n) {
  if (!Number.isSafeInteger(n) || n < 0) return '—';
  const exact = `${n.toLocaleString('zh-CN')} Token`;
  return `<data value="${n}" title="${exact}" aria-label="${exact}">${esc(lgTokenText(n))}</data>`;
}

function lgTrendHtml(data, filter) {
  const end = data.as_of.slice(0, 10);
  const days = filter.range === 'month' ? Number(end.slice(-2)) : Number(filter.range);
  const dates = Array.from({length: days}, (_, i) => new Date(Date.parse(end + 'T00:00:00Z') - (days - i - 1) * 86400000).toISOString().slice(0,10));
  const totals = new Map(dates.map(d => [d, 0]));
  const models = new Map();
  const selected = totals.has(filter.date) ? filter.date : '';
  // 桌面 Code 是 Claude Code 的子集，只有选中它时才读取子集数据。
  const options = data.rows.flatMap(r => r.name === 'Claude Code' && r.desktop
    ? [r, {name:'仅桌面 Code', daily:r.desktop.daily}] : [r]);
  const client = options.find(r => r.name === filter.client);
  let sum = 0;
  for (const r of client ? [client] : data.rows) {
    for (const x of r.daily || []) {
      if (!totals.has(x.date) || !Number.isSafeInteger(x.tokens) || x.tokens <= 0) continue;
      totals.set(x.date, totals.get(x.date) + x.tokens);
      if (!selected || x.date === selected) {
        // 仅在汇总时去掉已知路由，保留未知命名空间及型号、速度后缀。
        const name = String(x.model || '未标注').replace(/^(?:codex|agy-cli|devin)\/(?=.)/i, '');
        const model = name === 'hy4flash-free' ? 'hy4-flash-free' : name;
        models.set(model, (models.get(model) || 0) + x.tokens);
        sum += x.tokens;
      }
    }
  }
  const peak = Math.max(1, ...totals.values());
  const fmt = n => n ? lgTokenValue(n) : '暂无记录';
  const chart = dates.map(d => {
    const n = totals.get(d);
    const tip = esc(`${d} · ${n ? `${lgTokenText(n)} · ${n.toLocaleString('zh-CN')} Token` : '暂无记录'}`);
    return `<button type="button" data-trend-date="${d}" aria-label="${tip}" title="${tip}" aria-pressed="${selected === d}" class="${n ? '' : 'is-empty'}"><i style="height:${n ? Math.max(2,100*n/peak) : 0}%"></i></button>`;
  }).join('');
  const ranked = [...models].sort((a,b) => b[1] - a[1]);
  const modelRows = ranked.map(([model,n]) => `<div class="lg-model"><div><b>${show(model)}</b><span>${fmt(n)} · ${(100*n/sum).toFixed(1)}%</span></div><i><em style="width:${100*n/sum}%"></em></i></div>`);
  return `<div class="lg-trend-head"><h3>每日用量</h3><select aria-label="按客户端筛选" data-trend-client><option value="">所有客户端</option>${options.map(r => `<option ${client === r ? 'selected' : ''}>${show(r.name)}</option>`).join('')}</select>
    <div class="lg-seg">${[['7','近 7 天'],['30','近 30 天'],['month','本月']].map(([key,title]) => `<button type="button" data-trend-range="${key}" aria-pressed="${key === filter.range}">${title}</button>`).join('')}</div></div>
    <div class="lg-trend-body"><div><div class="lg-trend-total"><b>${fmt(sum)}</b> ${sum ? 'Token' : ''} <span>${selected || '所选时段'}</span></div>
    <div class="lg-days">${chart}</div><div class="lg-axis"><span>${dates[0].slice(5)}</span><span>${end.slice(5)} 今天</span></div>
    <div class="lg-meta">${selected ? '<button type="button" data-trend-date="">查看整个时段</button>' : '点击柱形查看当天模型占比，虚线表示当天无记录。'}</div></div>
    <div class="lg-models"><h3>模型用量占比</h3>${modelRows.slice(0,4).join('') || '<p class="lg-meta">该时段暂无模型记录</p>'}${ranked.length > 4 ? `<details><summary>其余 ${ranked.length-4} 个模型</summary>${modelRows.slice(4).join('')}</details>` : ''}</div></div>`;
}

function lgBindTrend(host, data) {
  if (!host) return;
  const draw = () => { host.innerHTML = lgTrendHtml(data, lgTrend); };
  host.onchange = e => {
    if (!e.target.matches('[data-trend-client]')) return;
    lgTrend.client = e.target.value;
    draw();
    host.querySelector('select').focus({preventScroll:true});
  };
  host.onclick = e => {
    const button = e.target.closest('button');
    if (!button) return;
    const {trendRange,trendDate} = button.dataset;
    if (trendRange) { lgTrend.range = trendRange; lgTrend.date = ''; }
    else if (trendDate !== undefined) lgTrend.date = lgTrend.date === trendDate ? '' : trendDate;
    else return;
    draw();
    host.querySelector(trendDate ? `[data-trend-date="${trendDate}"]` : '[data-trend-range][aria-pressed="true"]').focus({preventScroll:true});
  };
  draw();
}

function lgUsageCard(row) {
  const num = lgTokenValue;
  const empty = row.today == null;
  const issue = row.skipped > 0;
  const source = {
    'Claude Code':'汇总 ~/.claude/projects 中带 Token 计数的消息。仅当入口标明桌面 Code，或会话标识与桌面 Code 匹配时，才归入桌面用量。普通聊天、Cowork 和网页版不在统计范围内。',
    'CodeBuddy':'统计 ~/.codebuddy/projects 的会话用量及 ~/.codebuddy/logs 的成功调用，按消息去重。',
    'WorkBuddy':'统计 ~/.workbuddy/projects 中记录的会话用量。',
    'Codex':'统计 ~/.codex/sessions 中的用量，累计计数按增量汇总。'
  }[row.name] || '统计此客户端在本机记录的用量。';
  const reason = empty ? (issue ? '有文件或计数未能读取。' : row.activity==='empty' ? '今天的会话文件为空，尚未读到有效计数。' : row.activity==='no_log' ? '今天没有更新的本机会话文件。' : '今天的会话文件中没有可统计的 Token 记录。') : '';
  const desktop = row.name === 'Claude Code' && row.desktop;
  const breakdown = desktop ? `<p><b>桌面 Code（已含在总数中）</b><br>今天 ${num(desktop.today)} · 本月 ${num(desktop.month)}<br>近 30 天 ${num(desktop.recent)}${desktop.last ? `<br>最近 ${show(desktop.last)}` : ''}</p>` : '';
  const coverage = desktop?.encrypted ? '检测到加密文件，未解密。没有本机计数的会话无法计入。' : '';
  const label = desktop ? '桌面 Code 与统计来源' : empty ? '为什么没有数据？' : '统计来源';
  return `<div><b>${show(row.name)}</b><span class="lg-meta">今天</span>
    ${empty ? `<strong class="lg-no-events">${issue?'部分记录未读取':'暂无用量记录'}</strong>` : `<strong>${num(row.today)}</strong>`}
    <span>本月 ${num(row.month)}</span><span class="lg-meta">${row.last ? `最近 ${show(row.last)}` : '近 30 天暂无记录'}${issue?` · ${show(row.skipped)} 项未计入`:''}</span>
    <details class="lg-usage-source"><summary>${label}</summary>${breakdown}<p>${show(reason+source+coverage)}</p></details></div>`;
}

async function loadLocalUsage() {
  const box = document.getElementById("lg-local-usage");
  if (!box) return;
  // 用量图异步插入后，保持已经定位到的账单在原处。
  const detail = document.getElementById("overview-detail");
  const reveal = () => {
    const pinned = detail?.open && Math.abs(detail.getBoundingClientRect().top - 16) < 2;
    box.hidden = false;
    if (pinned) detail.scrollIntoView({block: "start"});
  };
  try {
    const response = await fetch("/api/local-usage", { cache: "no-store" });
    if (!response.ok) throw new Error("usage unavailable");
    const data = await response.json();
    if (!box.isConnected) return;
    if (!data.enabled) {
      box.innerHTML = `<div class="lg-card-h"><h2>本机 Token 用量</h2><a class="btn btn-ghost btn-sm" href="#/welcome">设置本机统计</a></div><p class="lg-meta">可汇总 WorkBuddy、CodeBuddy、Claude Code 和 Codex 的本地日志，无需登录订阅账户。</p>`;
      reveal();
      return;
    }
    box.innerHTML = `<div class="lg-card-h"><h2>本机 Token 用量</h2><span class="lg-meta">${show(data.as_of.slice(11,16))} 更新 · 本地时间</span></div>
      <div class="lg-usage-grid">${data.rows.map(lgUsageCard).join('') || '未发现支持的客户端日志'}</div>
      <div class="lg-trend"></div>
      <p class="lg-meta">1M = 100 万 Token，悬停可查看精确值。按本机日期汇总，含缓存和历史上下文。横线表示无记录。不同客户端口径可能不同，无法直接换算费用或余额。</p>
      <div class="tb-links"><a href="#/settings">管理统计与启动项</a><a href="#/welcome?step=3">连接产品与同步账单</a><a href="#/welcome?step=4">接入本机服务</a></div>`;
    lgBindTrend(box.querySelector?.('.lg-trend'), data);
  } catch (_) {
    if (!box.isConnected) return;
    box.textContent = "本机用量暂时无法读取，请刷新重试。";
  }
  reveal();
}

function lgReceipts(today) {
  if (!today || !today.rows) return "";
  const number = n => n.toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const total = today.count ? `¥${number(today.amount)}` : "—";
  const rows = today.rows.map(r => {
    const origin = Number.isFinite(r.original) && r.original > 0 && r.currency !== "CNY"
      ? `<span>${esc(r.currency)} ${number(r.original)}</span>` : "";
    return `<div class="lg-receipt"><span>${show(r.name || "未命名账户")}</span>${origin}<b>${r.cny == null ? "待核验 · 未计入" : `¥${number(r.cny)}`}</b></div>`;
  }).join("");
  return `<section class="lg-receipts" aria-label="今日实付明细">
    <div class="lg-receipt"><b>今日实付</b><span>${esc(today.day)} · 北京时间</span><b>${total}</b></div>
    ${rows || '<p>今日暂无付款记录</p>'}
    <p>${today.count ? `已计入 ${today.count} 笔付款，折合人民币。` : ""}仅统计账本中的当日付款，不含退款和月费摊销。</p>
  </section>`;
}

function renderLedgerPage() {
  const items = (state.billing.items || []).filter((b) => !b.hidden);
  const todos = lgTodos();
  const money = lgMoney(items);
  // 小批次到期不该混进「要处理」的件数里：44 分（0.2%）和额度见底不是同一件事。
  // 分开计数，标题先报真正要紧的几件，再把小批次挂个尾巴。
  const count = items.filter(lgHasQuota).length;
  const moneyTxt = money.priced ? `本月 ¥${formatNum(Math.round(money.total))}` : `${items.length} 个账户，${count} 个已读到额度`;
  const heavy = todos.filter((t) => t.tone !== "quiet").length;
  const light = todos.length - heavy;
  const headline = todos.length
    ? heavy ? `${moneyTxt}，${heavy} 件事要处理${light ? `，另 ${light} 件小批次到期` : ""}`
            : `${moneyTxt}，只剩 ${light} 件小批次到期`
    : !items.length ? "还没有接入账户"
    : !money.priced ? moneyTxt
    : count < items.length ? `${moneyTxt}，${count} 个账户已读到额度`
    : `${moneyTxt}，暂无额度提醒`;
  const stamp = state.billing.verified_at ? lgShortDate(state.billing.verified_at) : "—";
  const tzOff = new Date().getTimezoneOffset();
  const clock = tzOff === -480 ? `${stamp} 北京` : `${stamp} 北京 · 本地 ${lgLocalClock()}`;
  return `<div class="lg-page">
    <header class="lg-head" aria-label="${esc(headline)}">
      <h1>总账</h1>
      <div class="lg-stamp"><span class="lg-live"></span>${stamp==='—'?'等待首次同步':`更新于 ${show(clock)}`}</div>
      <a class="lg-bill-link" href="#/overview?s=detail">账单明细 <span aria-hidden="true">↘</span></a>
    </header>
    ${heavy ? lgTodoBoard(todos) : ''}
    ${money.html}
    ${!heavy && light ? lgTodoBoard(todos) : ''}
    ${lgQuotaCards(items, todos)}
    <section class="lg-card" id="lg-local-usage" hidden aria-live="polite"></section>
    ${lgRunwayTable(items)}
    ${money.subscriptions ? `<details class="lg-detail" id="lg-subscriptions"${state.lgSubsOpen?' open':''}><summary><span>订阅成本与额度利用率</span><em>按账户核对月摊和已用比例</em></summary>${money.subscriptions}</details>` : ''}
    <details class="lg-detail" id="overview-detail"${state.lgDetailOpen ? " open" : ""}>
      <summary><span>账单明细与编辑</span><em>查今日实付、改月费、看每月构成</em></summary>
      <div class="lg-detail-body">${lgReceipts(money.today)}${typeof monthlyCostBoard === "function" ? monthlyCostBoard(items) : ""}</div>
    </details>
  </div>`;
}

document.addEventListener("toggle", (ev) => {
  if (ev.target && ev.target.id === "overview-detail") state.lgDetailOpen = ev.target.open;
  if (ev.target?.id === 'lg-subscriptions') state.lgSubsOpen = ev.target.open;
}, true);

document.addEventListener("click", (ev) => {
  const product = ev.target.closest?.('[data-lg-account]');
  if (product) {
    const card = [...document.querySelectorAll('[data-quota-id]')].find(el=>el.dataset.quotaId===product.dataset.lgAccount);
    if (card) {
      card.focus({preventScroll:true});
      card.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth',block:'nearest'});
    }
    return;
  }
  const jump = ev.target.closest && ev.target.closest("[data-lg-jump]");
  if (jump) {
    ev.preventDefault();
    const box = document.getElementById("overview-detail");
    if (box) { box.open = true; state.lgDetailOpen = true; }
    const editor = box?.querySelector('.cost-editor');
    if (editor) editor.open = true;
    const el = editor || document.getElementById(jump.getAttribute("data-lg-jump"));
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  const moreBtn = ev.target.closest && ev.target.closest("[data-lg-more-todos]");
  if (moreBtn) {
    state.lgTodosOpen = !state.lgTodosOpen;
    if (typeof render === "function") render();
    return;
  }
  const mixBtn = ev.target.closest && ev.target.closest("[data-lg-more-mix]");
  if (mixBtn) {
    state.lgMixOpen = !state.lgMixOpen;
    if (typeof render === "function") render();
    return;
  }
  const btn = ev.target.closest && ev.target.closest("[data-lg-sort]");
  if (!btn) return;
  state.lgSort = btn.getAttribute("data-lg-sort");
  if (typeof render === "function") render();
});
