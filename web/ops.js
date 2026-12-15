// 运维三页：今天（跨模块收件箱）、服务（常驻服务与机器体检）、任务页上半屏（三分法）。
//
// 数据来自两处：
//   /api/ops       哨兵的总结：四桶、服务探活、机器体检、自愈与通知记录、告警通道状态
//   /api/schedule  任务清单本身（每个任务带 verdict）
// 总账、模型、福利的待办直接复用各页自己的计算函数，不另起一套口径。
/* global state, esc, formatNum, render, schTime, schAgo, schJobProject, tkActButtons,
   lgTodos, skillLatestTest, pkPendingSummary, mmToast */

const OPS_TRIAGE = {
  human: { label: "需要处理", tone: "red", short: "需要处理" },
  attention: { label: "建议关注", tone: "amber", short: "建议关注" },
  watch: { label: "待确认", tone: "gray", short: "待确认" },
  ok: { label: "正常", tone: "green", short: "正常" },
};

let opsFetching = false;
let opsFetchedAt = 0;

async function refreshOps(opts) {
  if (opsFetching) return;
  if (!(opts && opts.force) && Date.now() - opsFetchedAt < 5000) return;
  opsFetching = true;
  try {
    const res = await fetch("/api/ops", { headers: { Accept: "application/json" }, cache: "no-store" });
    if (res.status === 404) {
      // 前端是新的、后端还是旧进程：改完 server.py 没重启。别让页面一直转圈。
      state.opsStale = true;
      if (["today", "services"].includes(state.page)) render();
      return;
    }
    if (!res.ok) return;
    state.opsStale = false;
    state.ops = await res.json();
    opsFetchedAt = Date.now();
    if (["today", "services", "schedule"].includes(state.page)) render();
    else if (typeof renderNav === "function") renderNav();
  } catch (e) {
    /* 静默：下一轮会补上 */
  } finally {
    opsFetching = false;
  }
}

// ---------------------------------------------------------------- 小件

function opsAgo(iso) { return typeof schAgo === "function" ? schAgo(iso) : (iso || ""); }
function opsBj(iso) { return typeof schTime === "function" ? schTime(iso) : (iso || ""); }

function opsProjectLabel(key) {
  if (key === "machine") return "本机";
  const p = ((state.schedule && state.schedule.projects) || []).find((x) => x.key === key);
  return p ? p.label : "";
}

// 推迟提醒：只藏，不删。到点自己回来。
function opsSnoozed() {
  try {
    const raw = JSON.parse(localStorage.getItem("mm-snooze") || "{}");
    const now = Date.now();
    const live = {};
    Object.entries(raw).forEach(([k, v]) => { if (v > now) live[k] = v; });
    return live;
  } catch (e) { return {}; }
}
function opsSnooze(id, hours) {
  const all = opsSnoozed();
  all[id] = Date.now() + hours * 3600e3;
  try { localStorage.setItem("mm-snooze", JSON.stringify(all)); } catch (e) { /* 存不下就算了 */ }
}

function opsActButtons(it) {
  const job = ((state.schedule && state.schedule.jobs) || []).find((j) => j.id === it.job_id);
  return job && typeof tkActButtons === "function" ? tkActButtons(job) : "";
}




function opsStamp() {
  const now = new Date().toISOString();
  return `<div class="lg-stamp" title="本机 ${esc(typeof schLocalTime === "function" ? schLocalTime(now) : "")}"><span class="lg-live"></span>北京 ${esc(opsBj(now))}</div>`;
}

function opsLoading(title) {
  if (state.opsStale) {
    return `<div class="lg-page op-page"><header class="lg-head"><div><div class="lg-eyebrow">${esc(title)}</div><h1>工作台服务还是旧版本</h1><p class="lg-lead">页面已经更新，但后台进程还没重启，读不到运维接口。在终端进到仓库目录跑一次 <code>bash tools/restart.sh</code>，然后刷新。这是最后一次手动重启：新版本会在代码改动后自己换进程。</p></div></header></div>`;
  }
  return `<div class="lg-page op-page"><header class="lg-head"><div><div class="lg-eyebrow">${esc(title)}</div><h1>正在读取…</h1><p class="lg-lead">第一次打开要等哨兵探完一轮服务，约十几秒。</p></div></header></div>`;
}

// ---------------------------------------------------------------- 今天

function opsLedgerTodos() {
  if (!state.billing || typeof lgTodos !== "function") return [];
  try {
    return lgTodos().filter((t) => t.tone !== "quiet").map((t, i) => ({
      id: `ledger:${t.title}`,
      source: "ledger",
      triage: t.tone === "red" ? "human" : "watch",
      name: t.title,
      category_label: t.key || "额度",
      reason: t.detail,
      href: t.href || "#/overview",
      rank: i,
    }));
  } catch (e) { return []; }
}

function opsModelTodos() {
  const items = (state.skills && state.skills.items) || [];
  if (typeof skillLatestTest !== "function") return [];
  const bad = items.filter((x) => { const t = skillLatestTest(x); return t && !t.loading && t.ok === false; });
  if (!bad.length) return [];
  return [{
    id: "models:failed", source: "models", triage: "human", category_label: "模型渠道",
    name: `${bad.length} 个直连渠道调不通`,
    reason: bad.slice(0, 3).map((x) => x.name || x.title || x.id).join("、"),
    href: "#/models",
  }];
}

function opsPerksTodo() {
  if (typeof pkPendingSummary !== "function") return null;
  try {
    const s = pkPendingSummary();
    if (!s || !s.count) return null;
    return { count: s.count, worth: s.worth };
  } catch (e) { return null; }
}

// 近 24 小时系统自己处理掉的事：重试成功、补跑、守护拉起、渠道自动探活。
// 修好的事不该留成失败记录，但要让人知道「它坏过、已经被处理」。
function opsHandledToday(ops) {
  const dayAgo = Date.now() - 86400e3;
  const done = (ops.actions || []).filter((a) => ["retry", "catch_up", "restart", "probe"].includes(a.kind) && Date.parse(a.t) >= dayAgo);
  if (!done.length) return "";
  const ok = done.filter((a) => a.ok).length;
  return `<details class="op-sec op-fold"${state.opsHandledOpen ? " open" : ""} data-op-handled>
    <summary class="op-h2">近 24 小时系统已自动处理 <span>${done.length}</span><em>${ok === done.length ? "都处理成功了" : `${done.length - ok} 次没成功，已转到上面`}</em></summary>
    <div class="op-acts op-panel">${done.slice(0, 20).map(opsActionRow).join("")}</div>
  </details>`;
}

// 今天页与侧栏红点共用一份清单：两处数字必须一样。
function opsTodayItems() {
  const ops = state.ops;
  if (!ops || !ops.items) return { all: [], live: [] };
  const snoozed = opsSnoozed();
  const fromOps = [...(ops.items.human || []), ...(ops.items.auto || []), ...(ops.items.watch || [])];
  // 渠道体检开着时，它已经按「掉登录 / 调不通」分好了；模型页的同一批失败不再重复一张卡。
  const hasChannelCheck = (ops.checks || []).some((c) => c.type === "channels");
  const all = [...fromOps, ...opsLedgerTodos(), ...(hasChannelCheck ? [] : opsModelTodos())];
  return { all, live: all.filter((it) => !snoozed[it.id]) };
}

function opsTodayHumanCount() {
  return opsTodayItems().live.filter((it) => it.triage === "human").length;
}


// ---------------------------------------------------------------- 服务




const OPS_ACTION_WORD = { retry: "自动重试", catch_up: "自动补跑", restart: "守护拉起", give_up: "守护放弃", notify: "飞书告警", recover: "恢复通知", probe: "自动探登录态" };

function opsActionRow(a) {
  const word = OPS_ACTION_WORD[a.kind] || a.kind;
  return `<div class="op-act-row${a.ok ? "" : " is-bad"}">
    <span class="op-act-when" title="北京 ${esc(opsBj(a.t))}">${esc(opsAgo(a.t))}</span>
    <span class="op-act-kind">${esc(word)}</span>
    <b>${esc(a.name)}</b>
    <span class="op-act-msg" title="${esc(a.message || "")}">${esc(a.message || (a.ok ? "成功" : "没成功"))}</span>
  </div>`;
}

function opsAlertPanel(ops) {
  const n = ops.notify || {};
  const hb = ops.heartbeat || {};
  const cfg = ops.config || {};
  const k = ops.contracts || {};
  const quiet = (n.quiet || []).length === 2 ? `${n.quiet[0]}–${n.quiet[1]}（北京）只攒不推` : "无";
  return `<section class="op-sec op-panel" id="overview-alert">
    <h2 class="op-h2">告警与心跳</h2>
    <div class="op-kv">
      <span>告警方式</span><b class="is-ok">${n.configured ? "飞书 + 本页" : "只在本页"}</b>
      <span>${n.configured ? `要你处理的事持续 ${n.escalate_after_minutes || 60} 分钟才推；恢复时再推一次；安静时段 ${esc(quiet)}` : "要你处理的事出现在「今天」页和侧栏红点，不推外部通道（notify.channel = page）"}</span>
      <button type="button" class="op-ghost" data-op-test="notify"${n.configured ? "" : " disabled"}>发一条测试</button>

      <span>外部心跳</span><b class="${hb.configured ? (hb.last_ok ? "is-ok" : "is-warn") : ""}">${hb.configured ? (hb.last_ok ? `${esc(opsAgo(hb.last_ok))}报过平安` : "还没成功过") : "未启用"}</b>
      <span>${hb.configured ? `每 ${hb.every_minutes || 30} 分钟报一次；Mac 睡了、断网了、服务挂了，外面那头会通知你` : "可选：这台 Mac 自己挂了的时候，只有机器外的心跳能发现（heartbeat.enabled）"}</span>
      <button type="button" class="op-ghost" data-op-test="heartbeat"${hb.configured ? "" : " disabled"}>立即报一次</button>

      <span>任务契约</span><b>${k.defined || 0} / ${k.timers || 0}</b>
      <span>写了契约的定时任务才能判「产出过期」「疑似空跑」；没写的按默认规则判</span>
      <span></span>
    </div>
    <p class="op-cfg">配置文件：<code>${esc(cfg.local || "ops.local.json")}</code>${cfg.home ? ` 或 <code>${esc(cfg.home)}</code>` : ""}，模板见 <code>tools/ops.example.json</code>。改完两分钟内生效，不用重启。
    ${(cfg.errors || []).length ? `<br><b class="is-warn">${esc(cfg.errors.join("；"))}</b>` : ""}</p>
    ${(k.undefined || []).length ? `<details class="op-fold"><summary>${k.undefined.length} 个定时任务还没写契约</summary><p class="op-undef">${k.undefined.map((u) => `<code title="${esc(u.label)}">${esc(u.name || u.label)}</code>`).join(" ")}</p></details>` : ""}
  </section>`;
}


// ---------------------------------------------------------------- 任务页上半屏


// 近 7 天事件：失败（含已恢复）与自动处理放在一条时间线上，已恢复的不再占页首。
function opsTimeline(data) {
  const fails = (data.failures || []).map((f) => ({
    t: f.at, kind: f.recovered ? "healed" : "fail", name: f.name,
    msg: f.reason || (f.code != null ? `退出码 ${f.code}` : "非零退出"), id: f.id, count: f.count,
  }));
  const acts = ((state.ops && state.ops.actions) || []).map((a) => ({
    t: a.t, kind: a.kind, name: a.name, msg: a.message, ok: a.ok,
  }));
  const weekAgo = Date.now() - 7 * 86400e3;
  const rows = [...fails, ...acts].filter((r) => Date.parse(r.t) >= weekAgo).sort((a, b) => String(b.t).localeCompare(String(a.t)));
  if (!rows.length) return "";
  const LIMIT = 12;
  const open = !!state.opsTimelineOpen;
  const word = { fail: "失败中", healed: "失败过 · 已恢复", ...OPS_ACTION_WORD };
  const shown = open ? rows : rows.slice(0, LIMIT);
  return `<section class="sc-card op-timeline">
    <div class="sc-card-head"><div><h2>近 7 天的失败、恢复与自动处理</h2></div></div>
    <div class="op-acts">${shown.map((r) => `<div class="op-act-row${r.kind === "fail" || r.ok === false ? " is-bad" : r.kind === "healed" ? " is-healed" : ""}"${r.id ? ` data-sched-open="${esc(r.id)}" role="button" tabindex="0"` : ""}>
      <span class="op-act-when" title="北京 ${esc(opsBj(r.t))}">${esc(opsBj(r.t))}</span>
      <span class="op-act-kind">${esc(word[r.kind] || r.kind)}${r.count > 1 ? ` · ${formatNum(r.count)} 次` : ""}</span>
      <b>${esc(r.name)}</b>
      <span class="op-act-msg" title="${esc(r.msg || "")}">${esc(r.msg || "")}</span>
    </div>`).join("")}</div>
    ${rows.length > LIMIT ? `<button type="button" class="sc-more" data-op-timeline="1">${open ? "收起" : `展开全部 ${rows.length} 条`}</button>` : ""}
  </section>`;
}

// ===== 信号板：整台机器一条，每个被盯着的东西一盏灯 =====
// 形状说是什么（方 = 定时任务，圆 = 常驻服务，菱 = 机器体检），颜色说怎么样。
// 一眼看完 60 来盏灯，红的就是要你去的地方；悬停看名字，点进去看详情。
const OPS_LAMP_TONE = { human: "red", attention: "amber", watch: "watch", ok: "ok" };

// 保留后端处置队列，按同一套证据为卡片、任务列表和信号板分级。
function opsLevel(v) {
  if (!v || v.status === "skip" || v.health === "skip") return "watch";
  if (v.triage === "human") return "human";
  if (v.triage === "auto" || v.source === "ledger" || ["alert", "flapping", "hollow"].includes(v.health)) return "attention";
  if ((v.status || v.health) === "warn") return ["logins", "channels"].includes(v.type || v.category) ? "watch" : "attention";
  return v.triage === "ok" ? "ok" : "watch";
}

function opsStatus(v) {
  return OPS_TRIAGE[opsLevel(v)].label + (v?.triage === "auto" ? " · 自动修复中" : "");
}

function opsTally(list) {
  const counts = { human: 0, attention: 0, watch: 0, ok: 0 };
  for (const item of list) counts[opsLevel(item)]++;
  return counts;
}

function opsBoardGroups(opts) {
  const o = opts || {};
  const data = o.schedule || state.schedule || {};
  const ops = state.ops || {};
  const jobs = (data.jobs || []).filter((j) => !j.hidden && schJobProject(j) !== "vendor" && (!o.timersOnly || j.job_kind === "timer"));
  const order = (data.projects || []).map((p) => p.key);
  const groups = new Map();
  jobs.forEach((j) => {
    const key = schJobProject(j) || "other";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push({
      kind: j.job_kind === "service" ? "svc" : "job",
      tone: OPS_LAMP_TONE[opsLevel(j.verdict)],
      name: j.name,
      note: [opsStatus(j.verdict), j.verdict?.reason || j.verdict?.category_label].filter(Boolean).join(" · "),
      href: j.job_kind === "service" ? `#/services?job=${j.id}` : `#/schedule?job=${j.id}`,
    });
  });
  const out = [...groups.entries()]
    .sort((a, b) => (order.indexOf(a[0]) + 1 || 99) - (order.indexOf(b[0]) + 1 || 99))
    .map(([key, lamps]) => ({ key, label: opsProjectLabel(key) || key, lamps }));
  if (!o.timersOnly && (ops.checks || []).length) {
    out.push({
      key: "machine", label: "本机",
      lamps: ops.checks.map((c) => ({
        kind: "chk", tone: OPS_LAMP_TONE[opsLevel(c)], name: c.name,
        note: [opsStatus(c), c.summary].filter(Boolean).join(" · "), href: "#/services?s=machine",
      })),
    });
  }
  return out;
}

function opsBoard(opts) {
  const groups = opsBoardGroups(opts);
  if (!groups.length) return "";
  const lamp = (l) => `<a class="op-lamp k-${l.kind} t-${l.tone}" href="${esc(l.href)}" title="${esc(l.name)}：${esc(l.note || "")}" aria-label="${esc(l.name)}：${esc(l.note || "")}"></a>`;
  return `<section class="op-board" aria-label="全部监控项">
    <p class="op-board-lead">一个点＝一个监控项。形状分类型，颜色分状态；鼠标停上去看它是谁，点进去看详情。</p>
    ${groups.map((g) => {
      const worst = g.lamps.some((l) => l.tone === "red") ? " has-red" : g.lamps.some((l) => l.tone === "amber") ? " has-amber" : "";
      return `<div class="op-board-g${worst}"><div class="op-lamps">${g.lamps.map(lamp).join("")}</div><span>${esc(g.label)}</span></div>`;
    }).join("")}
    <div class="op-legend">
      <span class="op-legend-title">形状</span>
      <span><i class="op-lamp k-job t-ok"></i>方块＝定时任务</span>
      <span><i class="op-lamp k-svc t-ok"></i>圆＝常驻服务</span>
      <span><i class="op-lamp k-chk t-ok"></i>菱形＝机器体检</span>
      <span class="op-legend-title">颜色</span>
      <span><i class="op-lamp k-job t-ok"></i>绿＝正常</span>
      <span><i class="op-lamp k-job t-red"></i>红＝需要处理</span>
      <span><i class="op-lamp k-job t-amber"></i>琥珀＝建议关注</span>
      <span><i class="op-lamp k-job t-watch"></i>空心＝待确认</span>
    </div>
  </section>`;
}

// ===== 卡片与行 =====
function opsCard(it, opts) {
  const o = opts || {};
  const tri = OPS_TRIAGE[opsLevel(it)];
  const proj = opsProjectLabel(it.project);
  const since = it.since ? `<span class="op-since" title="${esc(opsBj(it.since))}（北京）">${esc(opsAgo(it.since))}</span>` : "";
  const logins = it.check_action === "open_logins" && (it.accounts || []).length
    ? `<button type="button" class="op-btn is-primary" data-op-logins="${esc((it.accounts || []).join(","))}">打开 ${it.accounts.length} 个登录页</button>` : "";
  return `<article class="op-card is-${tri.tone}">
    <header class="op-card-top">
      <span class="op-cat">${esc(it.category_label || tri.short)}</span>
      ${proj ? `<span class="op-proj">${esc(proj)}</span>` : ""}
      ${since}
    </header>
    <a class="op-card-name" href="${esc(it.href || "#/schedule")}">${esc(it.name)}</a>
    ${it.reason ? `<p class="op-reason" title="${esc(it.reason)}">${esc(it.reason)}</p>` : ""}
    ${it.hint ? `<p class="op-hint"><b>下一步</b>${esc(it.hint)}</p>` : ""}
    <footer class="op-card-act">
      ${logins}
      ${opsActButtons(it)}
      ${o.snooze ? `<button type="button" class="op-btn" data-op-snooze="${esc(it.id)}">4 小时后再提醒</button>` : ""}
    </footer>
  </article>`;
}

function opsRow(it) {
  const tri = OPS_TRIAGE[opsLevel(it)];
  const proj = opsProjectLabel(it.project);
  return `<a class="op-row is-${tri.tone}" href="${esc(it.href || "#/schedule")}">
    <span class="op-dot"></span>
    <b>${esc(it.name)}</b>
    <span class="op-cat">${esc(it.triage === "auto" ? "自动修复中" : it.category_label || tri.short)}</span>
    <span class="op-row-reason" title="${esc(it.reason || "")}">${esc(it.reason || it.hint || "")}</span>
    ${proj ? `<span class="op-proj">${esc(proj)}</span>` : "<span></span>"}
  </a>`;
}

// 额度类待办：不是「坏了」，是「快不够了」——一行说清，不占一张卡。
function opsQuotaRow(it) {
  const tone = it.triage === "human" ? "red" : "amber";
  return `<a class="op-quota is-${tone}" href="${esc(it.href || "#/overview")}">
    <span class="op-dot"></span>
    <b>${esc(it.name)}</b>
    <span class="op-quota-d" title="${esc(it.reason || "")}">${esc(it.reason || "")}</span>
    <span class="op-quota-go">去总账</span>
  </a>`;
}

// ===== 今天：一屏总览（2026-12 重构）=====
// 四个数 + 额度水位 + 接下来。全部读现成数据：账本没到就写「读取中」，
// 渠道没测过就写「没测」，不拿默认值顶。
function opsTodayDate() {
  const d = new Date();
  const p = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "numeric", day: "numeric", weekday: "short" }).formatToParts(d);
  const g = (t) => (p.find((x) => x.type === t) || {}).value || "";
  return `${g("month")} 月 ${g("day")} 日 ${g("weekday")}`;
}

function opsBillItems() {
  return state.billing && Array.isArray(state.billing.items) ? state.billing.items.filter((b) => !b.hidden) : null;
}

function opsKpiTile(o) {
  const tone = o.tone ? ` is-${o.tone}` : "";
  const inner = `<span class="td-kpi-k">${esc(o.k)}</span>
    <span class="td-kpi-v"><b class="num"${o.exact ? ` title="${esc(o.exact)}"` : ''}>${esc(o.v)}</b>${o.u ? `<em>${esc(o.u)}</em>` : ""}</span>
    ${o.bar != null ? `<span class="td-bar"><i style="width:${Math.max(0, Math.min(100, o.bar))}%"></i></span>` : ""}
    <span class="td-kpi-d">${esc(o.d || "")}</span>
    ${o.d2 ? `<span class="td-kpi-d is-dim">${esc(o.d2)}</span>` : ""}`;
  return o.href ? `<a class="td-kpi${tone}" href="${esc(o.href)}">${inner}</a>` : `<div class="td-kpi${tone}">${inner}</div>`;
}

function opsUsageTile(data) {
  const tile = { k: "今日 Token", v: "—", d: "正在读取本机统计…", href: "#/overview" };
  if (!data) return opsKpiTile(tile);
  if (data.error) return opsKpiTile({...tile, d: "读取失败，查看统计设置", href: "#/settings"});
  if (!data.enabled) return opsKpiTile({...tile, d: "未开启本机统计", href: "#/welcome"});
  const active = data.rows.filter(r => Number.isSafeInteger(r.today) && r.today > 0);
  const total = active.reduce((sum, r) => sum + r.today, 0);
  const skipped = data.rows.reduce((sum, r) => sum + (r.skipped || 0), 0);
  return opsKpiTile({...tile, v: total ? lgTokenText(total) : '—', exact: total ? `${total.toLocaleString('zh-CN')} Token` : '',
    d: total ? `${active.length} 个客户端有记录` : "今日暂无用量记录",
    d2: `本机时间 ${String(data.as_of || "").slice(11, 16)} · ${skipped ? `${skipped} 项未计入` : "含缓存与上下文"}`});
}

let opsUsageRequest;
async function opsLoadUsage() {
  const host = document.querySelector("[data-today-usage]");
  if (!host) return;
  if (!opsUsageRequest) {
    opsUsageRequest = fetch("/api/local-usage", {cache: "no-store"}).then(r => {
      if (!r.ok) throw new Error("usage");
      return r.json();
    }).then(opsUsageTile).catch(() => opsUsageTile({error:true})).finally(() => { opsUsageRequest = null; });
  }
  const html = await opsUsageRequest;
  if (state.page === "today" && host.isConnected) host.innerHTML = html;
}

function opsPaidToday(items, summary, day = shDay(new Date())) {
  let amount = 0, count = 0, unknown = 0;
  const rows = [];
  for (const bill of items) {
    if (bill.hidden || !Array.isArray(bill.payments)) continue;
    for (const p of bill.payments) {
      if (!p || p.type === "refund" || shDay(p.paid_at) !== day) continue;
      const currency = String(p.currency || "CNY").toUpperCase();
      const value = Number(p.amount) * paymentRate(p, summary.rate, summary.sgd);
      const valid = ["CNY", "USD", "SGD", "CLP"].includes(currency) && Number.isFinite(value) && value > 0;
      rows.push({ name: bill.name, currency, original: Number(p.amount), cny: valid ? value : null });
      if (!valid) { unknown++; continue; }
      amount += value;
      count++;
    }
  }
  return { day, amount, count, unknown, rows };
}

function opsKpis(ops) {
  const tiles = [];
  const items = opsBillItems();
  const money = n => `¥${n.toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
  const paid = {k:"今日实付", v:"—", d:"正在读取账本…", href:"#/overview?s=detail"};
  tiles.push(paid);
  // 只统计逐笔付款，套餐标价仅用于月度摊销。
  if (items && typeof monthlyCostSummary === "function") {
    try {
      const summary = monthlyCostSummary(items);
      const today = opsPaidToday(items, summary);
      paid.v = today.count ? money(today.amount) : "—";
      paid.d = today.count ? `${today.count} 笔付款 · 折人民币` : today.unknown ? "付款金额待核验" : "今日暂无付款记录";
      paid.d2 = today.unknown ? `${today.unknown} 笔未计入` : "北京时间 · 不含退款";
      tiles.push({k:"本月摊销", v:summary.priced ? money(summary.totalCny) : "—",
        d:summary.priced ? `${summary.priced} 个账户已计入` : "尚未录入价格或账单", d2:"按订阅周期分摊 · 折人民币", href:"#/overview"});
    } catch (e) {
      paid.d = "账本待核验";
      tiles.push({k:"本月摊销", v:"—", d:"账本待核验", href:"#/overview"});
    }
  } else tiles.push({k:"本月摊销", v:"—", d:"正在读取账本…", href:"#/overview"});
  const urls = (ops.checks || []).filter(c => c.type === "http");
  const online = urls.filter(c => c.status === "ok").length;
  const failed = urls.filter(c => c.status === "fail").length;
  const down = (ops.services || []).filter(s => s.verdict?.health === "offline" && s.probe?.verdict !== "ok").length;
  tiles.push({ k:"服务探活", v:urls.length ? `${online}/${urls.length}` : "—", u:urls.length ? "网址正常" : "",
    d: failed ? `${failed} 个网址探活失败` : urls.length ? (online === urls.length ? "已检查的网址均可访问" : "部分网址待确认") : "尚无网址探活记录",
    d2: down ? `${down} 个后台服务离线` : "查看后台服务与登录项", tone:failed || down ? "red" : "", href:"#/services" });
  return `<section class="td-kpis" aria-label="关键指标"><div data-today-usage aria-live="polite">${opsUsageTile()}</div>${tiles.map(opsKpiTile).join("")}</section>`;
}

// 额度水位：取总账跑道排序最紧的几条，只放有进度可画的。
function opsLevels() {
  const items = opsBillItems();
  if (!items || typeof lgRunwayRows !== "function") return "";
  let rows = [];
  try { rows = lgRunwayRows(items).filter((r) => r.pct != null).slice(0, 6); } catch (e) { rows = []; }
  if (!rows.length) return "";
  const body = rows.map((r) => {
    const tone = r.tone === "red" || (r.pct != null && r.pct <= 15) ? "red" : r.tone === "amber" || (r.pct != null && r.pct <= 40) ? "amber" : "ok";
    const when = r.dl ? (typeof lgWhenLabel === "function" ? lgWhenLabel(r.dl) : r.dl.label) : "无到期";
    const plan = String(r.b.plan || "").trim();
    return `<a class="td-level is-${tone}" href="#/overview">
      <span class="td-level-top"><span><b>${show(r.b.name)}</b>${plan ? `<i> · ${esc(plan.length > 14 ? plan.slice(0, 14) + "…" : plan)}</i>` : ""}</span><span><b class="num">${show(r.rem.text)}</b><i> · ${esc(when)}</i></span></span>
      <span class="td-bar"><i style="width:${Math.max(2, r.pct)}%"></i></span>
    </a>`;
  }).join("");
  return `<section class="td-card">
    <div class="td-card-h"><h2>额度水位</h2><a href="#/overview">全部 ${items.length} 个 →</a></div>
    <div class="td-levels">${body}</div>
  </section>`;
}

// 接下来：未来 14 天的重置、到期，按时间排。
function opsUpcoming() {
  const items = opsBillItems();
  if (!items || typeof quotaDeadline !== "function") return "";
  const now = Date.now();
  const list = [];
  items.forEach((b) => {
    let dl = null;
    try { dl = quotaDeadline(b); } catch (e) { dl = null; }
    if (!dl || !Number.isFinite(dl.at) || dl.at < now || dl.at > now + 14 * 864e5) return;
    list.push({ b, dl });
  });
  list.sort((a, b) => a.dl.at - b.dl.at);
  if (!list.length) return `<section class="td-card"><div class="td-card-h"><h2>接下来</h2></div><p class="td-empty">未来两周没有重置或到期。</p></section>`;
  const rows = list.slice(0, 7).map(({ b, dl }) => {
    const label = typeof lgWhenLabel === "function" ? lgWhenLabel(dl) : dl.label;
    const eta = typeof lgEta === "function" ? lgEta(dl.at) : { text: "", tone: "" };
    const kind = /重置/.test(dl.kind || "") ? "重置" : "到期";
    return `<li class="td-next${eta.tone === "now" ? " is-now" : ""}">
      <span class="td-next-when num">${esc(String(label).replace(/\s*北京$/, ""))}</span>
      <span class="td-next-what"><b>${show(b.name)}</b> ${esc(kind)}<i>${esc(eta.text)}</i></span>
    </li>`;
  }).join("");
  return `<section class="td-card">
    <div class="td-card-h"><h2>接下来</h2><span>重置 · 到期 · 北京时间</span></div>
    <ol class="td-nexts">${rows}</ol>
  </section>`;
}

// ===== 今天 =====
function renderTodayPage() {
  const ops = state.ops;
  if (!ops) return opsLoading("今天");
  const { all, live } = opsTodayItems();
  const human = live.filter((it) => it.triage === "human");
  const fix = human.filter((it) => it.source !== "ledger");
  const quota = live.filter((it) => it.source === "ledger");
// 采集那几行不是产品：只有它们真在列表里时，才需要补一句口径说明。
// 采集正常时还挂着「其中『采集已经超期』说的是采集器本身」，等于在解释一个不存在的行。
  const hasCollector = quota.some((q) => /^采集/.test(q.name || ""));
  const auto = live.filter((it) => it.triage === "auto");
  const watch = live.filter(it => opsLevel(it) === "watch");
  const attention = live.filter(it => opsLevel(it) === "attention" && it.source !== "ledger");
  const counts = opsTally(live);
  const hidden = all.length - live.length;
  const perks = opsPerksTodo();
  const n = human.length;
  const h1 = n ? `今天有 ${n} 件事要你处理` : "今天没有要你处理的事";
  const parts = [];
  const bySource = new Map();
  for (const it of human) {
    const group = ({ job: "任务", service: "服务", check: "机器体检", ledger: "额度", models: "模型" })[it.source] || "其他";
    bySource.set(group, (bySource.get(group) || 0) + 1);
  }
  if (n) parts.push(`合计包含${Array.from(bySource, ([k,v]) => `${k} ${v} 项`).join("、")}`);
  const notLoaded = watch.filter(it => it.health === "unloaded").length;
  if (notLoaded) parts.push(`${notLoaded} 个后台配置未加载`);
  if (watch.some(it => it.label === "com.tokenbook.collect-hourly" && it.health === "unloaded")) parts.push("每小时额度采集尚未运行");
  if (counts.attention) parts.push(`${counts.attention} 项建议关注${auto.length ? `（其中 ${auto.length} 项自动修复中）` : ""}`);
  if (counts.watch) parts.push(`${counts.watch} 项待确认`);
  const lead = parts.length ? parts.join("，") + "。" : watch.length ? `另有 ${watch.length} 项待确认。` : "暂时没有紧急提醒。";
  return `<div class="lg-page op-page td-page">
    <header class="op-head">
      <div>
        <div class="td-date">${esc(opsTodayDate())}</div>
        <h1${n ? ' class="is-alert"' : ""}>${esc(h1)}</h1>
        <p class="op-lead">${esc(lead)}</p>
      </div>
      ${opsStamp()}
    </header>

    ${opsKpis(ops)}

    ${fix.length ? `<section class="op-sec">
      <h2 class="op-h2">需要处理<span>${fix.length}</span></h2>
      <div class="op-grid">${fix.map((it) => opsCard(it, { snooze: true })).join("")}</div>
    </section>` : ""}

    <div class="td-split">${opsLevels()}${opsUpcoming()}</div>

    ${quota.length ? `<section class="op-sec">
      <h2 class="op-h2">额度与采集<span>${quota.length}</span></h2>
      <p class="op-sec-note">每行一个产品。左边点是紧急度：红＝要你处理，琥珀＝只是提醒。右边「去总账」看明细。${hasCollector ? "其中以「采集」开头的那几行说的是采集器本身，不是某个产品。" : ""}</p>
      <div class="op-quotas">${quota.map(opsQuotaRow).join("")}</div>
    </section>` : ""}

    ${perks ? `<a class="op-chore" href="#/free"><b>今天还有 ${perks.count} 项福利可以领</b>${perks.worth ? `<span>约 ¥${formatNum(Math.round(perks.worth))}</span>` : ""}<i>去领</i></a>` : ""}

    ${!all.length && ops.counts?.ok > 0 ? `<div class="op-calm"><b>已检查项正常</b><span>${esc(opsSystemLine(ops))}</span></div>` : ""}

    ${attention.length ? `<section class="op-sec">
      <h2 class="op-h2">建议关注<span>${attention.length}</span></h2>
      <div class="op-rows">${attention.map(opsRow).join("")}</div>
    </section>` : ""}

    ${opsHandledToday(ops)}

    ${watch.length ? `<details class="op-sec op-fold"${state.opsWatchOpen ? " open" : ""} data-op-watch>
      <summary class="op-h2">待确认<span>${watch.length}</span><em>检查授权、登录项或运行记录</em></summary>
      <div class="op-rows">${watch.map(opsRow).join("")}</div>
    </details>` : ""}

    <section class="op-sec">
      <h2 class="op-h2">全部监控项<em>每个点是一个被盯着的东西</em></h2>
      ${opsBoard()}
    </section>

    <footer class="op-foot">
      <span>${esc(opsSystemLine(ops))}</span>
      ${hidden ? `<button type="button" class="op-btn" data-op-unsnooze="1">恢复 ${hidden} 项已推迟的提醒</button>` : ""}
      <a href="#/services?s=alert">告警设置</a>
    </footer>
  </div>`;
}

function opsSystemLine(ops) {
  const sched = state.schedule && state.schedule.summary;
  const bits = [
    sched ? `${sched.timers || 0} 个定时任务` : "",
    `${(ops.services || []).length} 个常驻服务`,
    `${(ops.checks || []).length} 项机器体检`,
  ].filter(Boolean).join("、");
  const alert = ops.notify && ops.notify.configured ? "告警同时推飞书" : "告警只在本页提示";
  return `正在盯着 ${bits}；${alert}。`;
}

// ===== 服务 =====
function opsUptime(sec) {
  if (sec == null) return "—";
  const s = Number(sec);
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} 分钟`;
  if (s < 86400) return `${(s / 3600).toFixed(1)} 小时`;
  return `${Math.floor(s / 86400)} 天`;
}

function opsProbeWord(p) {
  if (!p || !p.verdict) return "只看进程";
  return { ok: "探活正常", dead: "探不通", foreign: "门牌不对", waiting: "等依赖" }[p.verdict] || p.verdict;
}

function opsServiceCard(svc) {
  const v = svc.verdict || {};
  const tri = OPS_TRIAGE[opsLevel(v)];
  const p = svc.probe || {};
  const ver = svc.version;
  return `<article class="op-card is-${tri.tone}" id="svc-${esc(svc.id)}">
    <header class="op-card-top">
      <span class="op-cat">${esc([opsStatus(v), v.category_label].filter(Boolean).join(" · "))}</span>
      <span class="op-proj">${esc(opsProjectLabel(svc.project))}</span>
      <span class="op-since">${esc(p.target || "")}</span>
    </header>
    <span class="op-card-name">${esc(svc.name)}</span>
    ${v.reason ? `<p class="op-reason">${esc(v.reason)}</p>` : ""}
    <dl class="op-facts">
      <dt>探活</dt><dd>${esc(opsProbeWord(p))}${p.ms != null ? `，${p.ms} ms` : ""}</dd>
      <dt>${svc.state === "unloaded" ? "登录项" : "已运行"}</dt><dd>${svc.state === "unloaded" ? "未加载" : svc.pid ? esc(opsUptime(svc.uptime)) : "未确认进程"}</dd>
      <dt>近 24 小时</dt><dd>${svc.restarts_24h ? `退出 ${svc.restarts_24h} 次` : "没退出过"}</dd>
      ${ver ? `<dt>代码</dt><dd class="${ver.behind ? "is-behind" : ""}">${ver.behind ? `落后：仓库 ${esc(opsBj(ver.head_at))} 有新提交，重启后生效` : `运行最新版 ${esc(ver.head)}`}</dd>` : ""}
    </dl>
    ${v.hint ? `<p class="op-hint"><b>下一步</b>${esc(v.hint)}</p>` : ""}
    <footer class="op-card-act">${opsActButtons({ job_id: svc.id })}</footer>
  </article>`;
}

function opsServiceRow(svc) {
  const p = svc.probe || {};
  const ver = svc.version;
  return `<div class="op-svc-row" id="svc-${esc(svc.id)}">
    <span class="op-lamp k-svc t-ok" aria-hidden="true"></span>
    <b>${esc(svc.name)}</b>
    <span class="op-proj">${esc(opsProjectLabel(svc.project))}</span>
    <span class="op-num" title="${esc(p.target || p.note || "")}">${(String(p.target || "").match(/:(\d+)/) || [])[1] || "—"}</span>
    <span class="op-num">${p.ms != null ? `${p.ms} ms` : "—"}</span>
    <span class="op-num">${svc.pid ? esc(opsUptime(svc.uptime)) : "—"}</span>
    <span class="op-num${ver && ver.behind ? " is-behind" : ""}" title="${esc(ver ? ver.subject : "")}">${ver ? (ver.behind ? "有新代码" : esc(ver.head)) : ""}</span>
    <span class="op-row-act">${opsActButtons({ job_id: svc.id })}</span>
  </div>`;
}

function renderServicesPage() {
  const ops = state.ops;
  if (!ops) return opsLoading("服务");
  const services = ops.services || [];
  const problem = services.filter(s => opsLevel(s.verdict) !== "ok");
  const healthy = services.filter(s => opsLevel(s.verdict) === "ok");
  const checks = ops.checks || [];
  const svc = opsTally(services.map(s => s.verdict)), machine = opsTally(checks);
  const offline = problem.filter(s => s.verdict?.health === 'offline' && s.probe?.verdict !== 'ok').length;
  const urgent = svc.human + machine.human;
  const h1 = offline ? `${services.length} 个服务，${offline} 个不在线` : urgent ? `服务与机器体检，${urgent} 项需要处理`
    : svc.attention + machine.attention ? "服务与机器体检有建议关注项" : svc.watch + machine.watch ? "服务与机器体检有待确认项" : "服务与机器体检暂无提醒";
  const leadBits = [];
  if (svc.watch) leadBits.push(`${svc.watch} 个服务待确认`);
  if (machine.human) leadBits.push(`体检 ${machine.human} 项需要处理`);
  if (machine.watch) leadBits.push(`体检 ${machine.watch} 项待确认`);
  if (svc.attention + machine.attention) leadBits.push(`${svc.attention + machine.attention} 项建议关注`);
  const urls = checks.filter(c => c.type === "http");
  if (urls.length) leadBits.unshift(`网址探活 ${urls.filter(c => c.status === "ok").length}/${urls.length} 正常`);
  const lead = (leadBits.length ? leadBits.join("，") + "。" : "") + "登录项反映后台启动状态，探活反映当前可用性。";
  const actions = (ops.actions || []).slice(0, 30);
  const sortedChecks = [...checks].sort((a, b) => ops_rank(opsLevel(a)) - ops_rank(opsLevel(b)));
  return `<div class="lg-page op-page">
    <header class="op-head">
      <div>
        <h1${urgent ? ' class="is-alert"' : ""}>${esc(h1)}</h1>
        <p class="op-lead">${esc(lead)}</p>
      </div>
      ${opsStamp()}
    </header>

    ${problem.length ? `<section class="op-sec"><div class="op-grid">${problem.map(opsServiceCard).join("")}</div></section>` : ""}

    <section class="op-sec op-panel">
      <h2 class="op-h2">在线<span>${healthy.length}</span></h2>
      <div class="op-svc-table">
        <div class="op-svc-row is-head"><span></span><span>服务</span><span>项目</span><span>端口</span><span>响应</span><span>已运行</span><span>代码</span><span></span></div>
        ${healthy.map(opsServiceRow).join("")}
      </div>
    </section>

    <section class="op-sec op-panel" id="overview-machine">
      <h2 class="op-h2">这台机器<span>${checks.length}</span><button type="button" class="op-btn" data-op-refresh="1">重新体检</button></h2>
      <div class="op-checks">${checks.length ? sortedChecks.map(opsCheckRow).join("") : `<p class="op-empty">还没跑过体检，两分钟内会出来。</p>`}</div>
    </section>

    ${opsAlertPanel(ops)}

    <section class="op-sec op-panel">
      <h2 class="op-h2">自动处理记录<span>${actions.length}</span><em>重试、补跑、守护拉起和告警</em></h2>
      <div class="op-acts">${actions.length ? actions.map(opsActionRow).join("") : `<p class="op-empty">还没有自动处理过任何事。</p>`}</div>
    </section>
  </div>`;
}

function ops_rank(t) { return { human: 0, attention: 1, watch: 2, ok: 3 }[t] ?? 4; }

function opsCheckRow(row) {
  const tone = OPS_LAMP_TONE[opsLevel(row)];
  const skip = row.status === "skip";
  return `<div class="op-check${skip ? " is-skip" : ""}">
    <span class="op-lamp k-chk t-${tone}" aria-hidden="true"></span>
    <b>${esc(row.name)} · ${esc(opsStatus(row))}</b>
    <span class="op-check-sum" title="${esc(row.summary)}">${esc(row.summary)}</span>
    <span class="op-check-detail" title="${esc(row.detail || "")}">${esc(row.detail || "")}</span>
    ${row.action === "open_logins" && (row.accounts || []).length ? `<button type="button" class="op-btn is-primary" data-op-logins="${esc(row.accounts.join(","))}">打开登录页</button>` : "<span></span>"}
  </div>`;
}

// ===== 任务页上半屏 =====
function opsTaskTop(data) {
  const jobs = (data.jobs || []).filter((j) => !j.hidden && schJobProject(j) !== "vendor" && j.job_kind === "timer");
  const counts = opsTally(jobs.map(j => j.verdict));
  const items = jobs.filter(j => ["human", "attention"].includes(opsLevel(j.verdict))).map(j => ({
    ...j.verdict, id: `job:${j.label}`, job_id: j.id, name: j.name, project: j.project,
    href: `#/schedule?job=${j.id}`,
  }));
  const human = items.filter(i => opsLevel(i) === "human");
  const attention = items.filter(i => opsLevel(i) === "attention");
  const svcBad = ((state.ops && state.ops.services) || []).filter((s) => ["human", "auto"].includes((s.verdict || {}).triage)).length;
  const loops = (data.jobs || []).filter((j) => !j.hidden && j.state === "crashloop" && (!j.verdict || j.verdict.triage === "human"));
  let h1 = human.length ? `${jobs.length} 个定时任务，${human.length} 个要你处理`
    : !jobs.length ? "暂无定时任务" : counts.attention || counts.watch ? `${jobs.length} 个定时任务` : `${jobs.length} 个定时任务都正常`;
  if (loops.length) h1 += `，${loops.length} 个服务在崩溃循环`;
  const tally = [
    counts.attention ? `${counts.attention} 个建议关注` : "",
    counts.watch ? `${counts.watch} 个待确认` : "",
    `${counts.ok} 个正常`,
  ].filter(Boolean).join("，");
  return `
  <header class="op-head">
    <div>
      <h1${human.length || loops.length ? ' class="is-alert"' : ""}>${esc(h1)}</h1>
      <p class="op-lead">${esc(tally)}。${state.ops?.config?.heal_enabled === true ? "符合重试条件的任务会按配置自动处理。" : state.ops?.config?.heal_enabled === false ? "自动修复已关闭。" : ""}${svcBad ? `常驻服务另有 <a href="#/services">${svcBad} 个要看</a>。` : ""}</p>
    </div>
    ${opsStamp()}
  </header>
  ${opsBoard({ timersOnly: true, schedule: data })}
  ${typeof tkIncident === "function" ? loops.map(tkIncident).join("") : ""}
  ${human.length ? `<section class="op-sec"><h2 class="op-h2">要你处理<span>${human.length}</span></h2><div class="op-grid">${human.map((it) => opsCard(it)).join("")}</div></section>` : ""}
  ${attention.length ? `<section class="op-sec"><h2 class="op-h2">建议关注<span>${attention.length}</span></h2><div class="op-rows">${attention.map(opsRow).join("")}</div></section>` : ""}`;
}

// ---------------------------------------------------------------- 交互

document.addEventListener("click", async (ev) => {
  const el = ev.target && ev.target.closest ? ev.target : null;
  if (!el) return;
  const snooze = el.closest("[data-op-snooze]");
  if (snooze) {
    ev.preventDefault();
    opsSnooze(snooze.getAttribute("data-op-snooze"), 4);
    if (typeof mmToast === "function") mmToast("4 小时后再提醒");
    render();
    return;
  }
  const logins = el.closest("[data-op-logins]");
  if (logins) {
    ev.preventDefault();
    const products = logins.getAttribute("data-op-logins").split(",").filter(Boolean);
    logins.disabled = true;
    logins.textContent = "正在打开…";
    const res = await fetch("/api/setup/login", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ products }),
    }).then((r) => r.json()).catch((e) => ({ ok: false, error: e.message }));
    logins.disabled = false;
    logins.textContent = `打开 ${products.length} 个登录页`;
    if (typeof mmToast === "function") mmToast(res.ok === false ? (res.error || "没打开") : (res.message || "已在采集用的浏览器里打开，登完关掉就行，下一轮采集自动恢复"));
    return;
  }
  if (el.closest("[data-op-unsnooze]")) {
    try { localStorage.removeItem("mm-snooze"); } catch (e) { /* ignore */ }
    render();
    return;
  }
  if (el.closest("[data-op-timeline]")) {
    state.opsTimelineOpen = !state.opsTimelineOpen;
    render();
    return;
  }
  const refresh = el.closest("[data-op-refresh]");
  if (refresh) {
    refresh.disabled = true;
    refresh.textContent = "体检中…";
    await fetch("/api/ops/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
    setTimeout(() => refreshOps({ force: true }), 12000);
    return;
  }
  const test = el.closest("[data-op-test]");
  if (test) {
    const kind = test.getAttribute("data-op-test");
    test.disabled = true;
    const res = await fetch(`/api/ops/test-${kind === "notify" ? "notify" : "heartbeat"}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
    }).then((r) => r.json()).catch((e) => ({ ok: false, error: e.message }));
    test.disabled = false;
    if (typeof mmToast === "function") mmToast(res.ok ? (kind === "notify" ? "已发出，去飞书看一眼" : "心跳已送达") : (res.error || "没成功"));
    refreshOps({ force: true });
  }
});

document.addEventListener("toggle", (ev) => {
  if (ev.target && ev.target.hasAttribute && ev.target.hasAttribute("data-op-watch")) state.opsWatchOpen = ev.target.open;
  if (ev.target && ev.target.hasAttribute && ev.target.hasAttribute("data-op-handled")) state.opsHandledOpen = ev.target.open;
}, true);

(function initOps() {
  refreshOps({ force: true });
  const timer = setInterval(() => refreshOps(), 60000);
  if (timer && timer.unref) timer.unref();
  window.addEventListener("hashchange", () => {
    if (/today|services|schedule/.test(location.hash || "")) refreshOps();
  });
})();
