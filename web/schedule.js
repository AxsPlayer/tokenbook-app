// 定时任务监控页。数据全部来自 /api/schedule：launchd 的清单与状态、
// 统一日志里的真实退出记录。这一页只读，没有「立即执行」按钮——
// 在监控面板上放一颗能触发任意本机脚本的按钮，是另一种权限放大。

// 两层归属由后端下发（/api/schedule 的 projects，每个项目里嵌 modules）。
// 这里只留一份兜底，防止旧缓存里的接口响应没有这两层字段时整页画不出来。
// 兜底里不写任何产品名：那些来自本机配置（~/.config/tokenbook/schedule-meta.json），
// 前端不该藏一份副本——否则换个人用，页面上会冒出别人的项目。
const SCHED_CATEGORY_FALLBACK = [
  { key: "other", label: "其他任务", note: "还没配到项目里的本机任务" },
];

const SCHED_PROJECT_LABELS = SCHED_CATEGORY_FALLBACK.reduce((acc, c) => {
  acc[c.key] = c.label;
  return acc;
}, {});

// 任务属于哪个项目 / 哪块子模块。后端给了就用后端的；旧数据退回子模块键的
// 前缀（invest.market → invest），再退回 category，最后兜到第三方软件——
// 宁可归错一堆，也不能让任务从清单里消失。
function schJobProject(job) {
  if (job.project) return job.project;
  const key = job.module || job.category || "vendor";
  return String(key).split(".")[0] || "vendor";
}

function schJobModule(job) {
  return job.module || job.category || "vendor";
}

function schIsBad(job) {
  return ["crashloop", "fail", "failed", "failing", "overdue"].includes(job.state);
}

const SCHED_STATE = {
  ok: ["成功", "is-ok"],
  fail: ["失败", "is-fail"],
  failed: ["上次失败", "is-fail"],
  failing: ["连续失败", "is-fail"],
  // 常驻服务起来就死、被反复拉：比「连续失败」更急，单独一个词。
  crashloop: ["崩溃循环", "is-fail"],
  overdue: ["逾期未跑", "is-warn"],
  running: ["运行中", "is-run"],
  last_ok: ["上次成功", "is-idle"],
  stopped: ["已停止", "is-warn"],
  disabled: ["已停用", "is-idle"],
  unloaded: ["未载入", "is-idle"],
  idle: ["无记录", "is-idle"],
  unmanaged: ["无退出码", "is-idle"],
};

function schState(job) {
  return SCHED_STATE[job.state] || [job.state || "未知", "is-idle"];
}

function schTime(iso, withDate = true) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hour12: false,
  }).formatToParts(d);
  const get = (t) => (parts.find((x) => x.type === t) || {}).value || "";
  return withDate ? `${get("month")}-${get("day")} ${get("hour")}:${get("minute")}` : `${get("hour")}:${get("minute")}`;
}

// 系统时区和北京不一样时（人在海外、机器跟着本地走），页面上的北京时间会被读成
// 「怎么是明天」。所有关键时刻旁边附一份本机时间；时区相同就不重复。
function schTzDiffers(data) {
  return !!(data && data.tz && data.tz.differs);
}
function schLocalTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  }).formatToParts(d);
  const get = (t) => (parts.find((x) => x.type === t) || {}).value || "";
  return `${get("month")}-${get("day")} ${get("hour")}:${get("minute")}`;
}
function schTzNote(data) {
  if (!schTzDiffers(data)) return "";
  const sys = (data.tz && data.tz.system) || "本机";
  return `<span class="sc-tz-note" title="本机时区 ${esc(sys)}">时间按北京时间显示 · 本机现在 ${esc(schLocalTime(new Date().toISOString()))}</span>`;
}

function schAgoFuture(iso) {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "";
  const mins = Math.round((t - Date.now()) / 60000);
  if (mins <= 0) return "马上";
  if (mins < 60) return `${mins} 分钟后`;
  const hours = Math.round(mins / 60);
  return hours < 24 ? `${hours} 小时后` : `${Math.round(hours / 24)} 天后`;
}

function schAgo(iso) {
  if (!iso) return "从未";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "从未";
  const diff = Date.now() - t;
  if (diff < 0) return "刚刚";
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "昨天" : `${days} 天前`;
}

function schPlanClocks(job) {
  const sch = job.schedule || {};
  const clocks = sch.clocks || [];
  const locals = clocks.filter((c) => c.local).map((c) => c.local);
  if (!locals.length) return "";
  if (locals.length > 1) {
    const all = clocks
      .filter((c) => c.local && c.beijing)
      .map((c) => `${c.local} → 北京 ${c.beijing}`)
      .join(" · ");
    return `<span class="sc-clock" title="全部时点（本机 → 北京）：${esc(all)}">本机 ${esc(locals[0])} 起 · 共 ${locals.length} 个时点</span>`;
  }
  // 副行是本机时间，但要连「每周几」一起带出来：周任务跨过午夜后，
  // 北京是周一、本机还是周日，只写 08:10 会让人以为星期对不上。
  const localText = (sch.text || "").replace(/^每天 /, "");
  return `<span class="sc-clock">本机 ${esc(localText || locals[0])}</span>`;
}

// 本机时间只放悬停：每行都印两遍时间，一行的高度就翻倍了。
function schPlanLocalTip(job) {
  const sch = job.schedule || {};
  const clocks = (sch.clocks || []).filter((c) => c.local);
  if (clocks.length > 1) return "本机 → 北京：" + clocks.filter((c) => c.beijing).map((c) => `${c.local} → ${c.beijing}`).join(" · ");
  return `本机 ${(sch.text || "").replace(/^每天 /, "") || (clocks[0] && clocks[0].local) || ""}`;
}

// 计划那一列的大字号。后端已经把本机钟点换算成北京（周任务的星期也跟着挪），
// 这里直接用；老接口没有 beijing_text 时退回本机文本。
function schPlanText(job) {
  const sch = job.schedule || {};
  const base = sch.beijing_text || sch.text || "—";
  // 被 launchctl disable 的任务，plist 里还写着 RunAtLoad。照抄就是告诉人
  // 「重启会自动起来」，而它根本不会起——停用任务的第二天看到这句会以为没停成。
  return job.disabled ? `已禁用 · ${base}` : base;
}

function schHasBeijing(job) {
  const sch = job.schedule || {};
  return !!(sch.beijing_text && sch.beijing_text !== sch.text);
}

// 24 根小柱：一眼看出「这个任务今天在不在动」。柱高按该任务自己的最大值归一，
// 不跟别的任务比——每小时 24 次和每周 1 次放在同一把尺子上，后者永远是 0。
function schSpark(job) {
  const spark = (job.stats && job.stats.spark) || [];
  const total = spark.reduce((a, b) => a + (b.n || 0), 0);
  if (!total) return `<span class="sc-spark is-empty">—</span>`;
  const max = Math.max(...spark.map((b) => b.n || 0), 1);
  const bars = spark.map((b) => {
    const n = b.n || 0;
    const h = n ? Math.max(2, Math.round((n / max) * 16)) : 1;
    const cls = [n ? "" : "is-zero", b.fail ? "is-fail" : ""].filter(Boolean).join(" ");
    return `<i style="height:${h}px" class="${cls}"></i>`;
  }).join("");
  return `<span class="sc-spark" title="近 24 小时每小时执行次数，红色是有失败的那一小时">${bars}</span>`;
}

// 运维判定优先：「成功」但疑似空跑、「失败」但系统在重试——这两种原来的状态词都说错了。
const SCHED_TRIAGE_CLS = { human: "is-fail", attention: "is-warn", watch: "is-watch", ok: "is-ok" };
function schVerdictPill(job) {
  const v = job.verdict;
  const level = schTriage(job);
  if (level === "ok") return null;
  const word = [opsStatus(v), v?.category_label].filter(Boolean).join(" · ");
  return [word, SCHED_TRIAGE_CLS[level]];
}

function schPill(job) {
  const [label, cls] = schVerdictPill(job) || schState(job);
  return `<span class="sc-state ${cls}"><i></i>${esc(label)}</span>`;
}

function schLastCell(job) {
  const s = job.stats || {};
  const status = job.status || {};
  // 常驻服务先判：它还在跑，，「最近执行」写「刚刚 · 33s」会被读成
  // 「33 秒前跑完了一次」，其实那是上一个实例的存活时长。
  if (job.job_kind === "service" && status.pid) {
    const tail = s.last_at
      ? `<span title="pid ${esc(status.pid)}">上次退出 ${esc(schTime(s.last_at))}</span>`
      : `<span>pid ${esc(status.pid)}</span>`;
    return `<b>运行中</b>${tail}`;
  }
  if (s.last_at) {
    // 「到点时窗口内已经跑过」是设计里的跳过。照旧显示 186ms，会被读成「空跑」。
    const dur = s.last_was_skip ? " · 到点时已跑过，跳过" : (s.last_duration_text ? ` · ${esc(s.last_duration_text)}` : "");
    const code = s.last_status === "fail" && s.last_code != null ? ` · 退出 ${s.last_code}` : "";
    return `<b>${esc(schAgo(s.last_at))}</b><span>${esc(schTime(s.last_at))}${dur}${code}</span>`;
  }
  if (s.last_basis === "launchd" && s.last_status) {
    const word = s.last_status === "ok" ? "上次成功" : s.last_status === "fail" ? `上次失败（退出 ${s.last_code}）` : "上次被终止";
    // 周任务本来就不该出现在 24 小时里，写「没有时间」会让人以为记录丢了。
    const weekly = String((job.schedule && job.schedule.text) || "").startsWith("每周");
    return `<b>${esc(word)}</b><span>${weekly ? "周任务，近 24 小时没到点" : "launchd 只记结果，没记时间"}</span>`;
  }
  return `<b class="is-muted">无记录</b><span>监控窗口内没跑过</span>`;
}

function schNextCell(job) {
  const sch = job.schedule || {};
  if (!sch.next_label) return `<b class="is-muted">—</b><span>${job.job_kind === "service" ? "" : sch.interval_seconds ? "等下一次触发" : "算不出下一次"}</span>`;
  // 「计划 01:30 / 下次 17:30」不是错，是时差。时区必须跟着写，
  // 否则人只会以为任务跑错了点。主行是北京时间、表头已注明，副行只留本机对照——
  // 之前写「北京时间 · 本机 21:32」，84px 的格子里会被截成「北京时间 · 本机 12…」。
  const label = sch.next_label || "";
  const localLabel = sch.next_local_label || "";
  let local = "";
  if (localLabel && localLabel !== label) {
    // 跨天时日期不能省：北京 12-05 05:00 对应本机 12-04 13:00。
    local = label.slice(0, 5) === localLabel.slice(0, 5)
      ? `本机 ${localLabel.slice(6)}`
      : `本机 ${localLabel}`;
  }
  // 估算只在时间前加一个 ≈，不再写「按上次估算」——那五个字会把本机时间挤出格子。
  return `<b${local ? ` title="${esc(local)}"` : ""}>${sch.next_estimated ? "≈" : ""}${esc(label)}</b><span>${esc(sch.next_at ? schAgoFuture(sch.next_at) : "")}</span>`;
}

function schRepoTag(repo) {
  if (!repo) return "";
  const name = repo.local ? "本机脚本" : repo.name;
  const tip = repo.local
    ? (repo.note || "代码在本机，但没有进任何仓库")
    : `仓库：${repo.title ? repo.title + " · " : ""}${repo.url || repo.path || ""}`;
  return `<span class="sc-job-repo${repo.local ? " is-local" : ""}" title="${esc(tip)}">${esc(name)}</span>`;
}

function schJobRow(job, repoTag) {
  const isService = job.job_kind === "service";
  // 分类和「定时」都已经写在分组标题上，每行再印一遍是噪音。这里只留例外信息：
  // 常驻服务的启动方式、每 3 秒级的高频任务、crontab。普通定时任务留空。
  const sub = isService
    ? (job.disabled ? "常驻 · 已禁用" : job.run_at_load ? "常驻 · 开机自启" : "常驻")
    : [job.high_freq ? "高频" : "", job.kind === "cron" ? "cron" : ""].filter(Boolean).join(" · ");
  const stats = job.stats || {};
  // 红只表示「现在还没好」。24 小时里失败过几次是历史，写数字就行——
  // 已经跑成功的任务，那个数字再红一次，等于每次打开页面都以为它挂了。
  const bad = ["crashloop", "fail", "failed", "failing", "overdue"].includes(job.state);
  const tri = schTriage(job);
  const fail = tri === "human" ? " is-bad" : tri === "attention" ? " is-fixing" : tri === "watch" ? " is-watch" : "";
  // 一天一次的任务在「近 24h」里永远只有一个点，只写「1 次」会被读成
  // 「总共才成功过一次」。单位说清口径，累计数放进悬停和抽屉。
  const text = (job.schedule && job.schedule.text) || "";
  const cadence = /^每天/.test(text) ? "天" : /^每周/.test(text) ? "周" : "";
  const unit = cadence ? `次/${cadence}` : "次";
  const total = stats.runs_total != null ? `，launchd 累计 ${stats.runs_total} 次` : "";
  const runsTitle = `近 24 小时 ${stats.runs_24h || 0} 次${total}`;
  const runs = isService
    ? `<b>${stats.runs_24h || 0}</b><span>次退出</span>`
    : `<b>${stats.runs_24h || 0}</b><span class="${bad && stats.fails_24h ? "is-fail" : ""}">${unit}${stats.fails_24h ? ` · ${stats.fails_24h} 失败` : ""}</span>`;
  // 同一组里分属多个仓库时，行内标一下「这条代码在哪」；只有唯一仓库时
  // 标题上已经写过了，每行重复十遍反而糊。
  const metaBits = [];
  // 只在「这一行不是本块的主流仓库」时标一次。整块都属于同一个仓库时每行印一遍
  // 仓库名，等于把页头已经说过的话重复六遍，反而盖住真正要看的例外。
  const hint = repoTag ? repoTag(job) : null;
  if (hint) metaBits.push(schRepoTag(hint));
  if (sub) metaBits.push(`<span>${esc(sub)}</span>`);
  const meta = metaBits.length ? `<small class="sc-job-meta">${metaBits.join(" · ")}</small>` : "";
  return `<div class="sc-row${fail}" data-sched-open="${esc(job.id)}" role="button" tabindex="0">
    <span class="sc-job">
      <span class="sc-dot ${(schVerdictPill(job) || schState(job))[1]}"></span>
      <span class="sc-job-text">
        <b${job.desc ? ` title="${esc(job.desc)}"` : ""}>${esc(job.name)}</b>
        ${meta}
      </span>
    </span>
    <span class="sc-plan"><b${schHasBeijing(job) ? ` title="${esc(schPlanLocalTip(job))}"` : ""}>${esc(schPlanText(job))}</b>${job.listen ? `<span class="sc-clock sc-listen" title="这一页就服务在这个地址上，固定端口，不会漂">${esc(job.listen)}</span>` : ""}</span>
    <span class="sc-last">${schLastCell(job)}</span>
    <span class="sc-runs" title="${esc(runsTitle)}">${schSpark(job)}${runs}</span>
    <span class="sc-next">${schNextCell(job)}</span>
    <span class="sc-status">${schPill(job)}</span>
    <span class="sc-act">${typeof tkActButtons === "function" ? tkActButtons(job) : ""}</span>
  </div>`;
}

// ---------------------------------------------------------------- 曲线
function schCurve(series, range) {
  const w = 760;
  const h = 250;
  const padL = 44;
  const padR = 16;
  const padT = 18;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  if (!series || !series.length) return `<p class="tiny">暂无数据。</p>`;
  const max = Math.max(1, ...series.map((p) => p.total));
  const step = max <= 4 ? 1 : Math.pow(10, Math.floor(Math.log10(max))) / 2;
  const top = Math.max(step, Math.ceil(max / step) * step);
  const yOf = (v) => padT + (1 - v / top) * plotH;
  const slot = plotW / series.length;
  const xOf = (i) => padL + slot * (i + 0.5);

  const ticks = [];
  for (let v = 0; v <= top + 1e-9; v += step) ticks.push(v);
  const grid = ticks.map((v, i) => {
    const y = yOf(v).toFixed(1);
    return `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" class="${i === 0 ? "sc-base" : "sc-grid"}"/>`
      + `<text x="${padL - 10}" y="${(Number(y) + 3.5).toFixed(1)}" text-anchor="end" class="sc-axis">${formatNum(v)}</text>`;
  }).join("");

  const pts = series.map((p, i) => [xOf(i), yOf(p.total)]);
  // 折线在 24 个点上会像心电图；用二次中点做平滑，只影响观感，不影响读数。
  let path = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for (let i = 1; i < pts.length; i += 1) {
    const [px, py] = pts[i - 1];
    const [cx, cy] = pts[i];
    const mx = (px + cx) / 2;
    path += ` C ${mx.toFixed(1)} ${py.toFixed(1)}, ${mx.toFixed(1)} ${cy.toFixed(1)}, ${cx.toFixed(1)} ${cy.toFixed(1)}`;
  }
  const area = `${path} L ${xOf(series.length - 1).toFixed(1)} ${(padT + plotH).toFixed(1)} L ${xOf(0).toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;

  // 失败次数通常只有个位数，按次数画进 0~25 的坐标里会全部贴在基线上，等于看不见。
  // 改成基线上方一排固定的红色刻度：只表达「这一格有失败」，具体次数交给悬停。
  const failTicks = series.map((p, i) => (p.fail
    ? `<rect x="${(xOf(i) - 1.6).toFixed(1)}" y="${(padT + 2).toFixed(1)}" width="3.2" height="11" rx="1.6" class="sc-fail-tick"/>`
    : "")).join("");

  const narrow = typeof window !== "undefined" && window.innerWidth && window.innerWidth < 720;
  const every = narrow ? 8 : series.length > 30 ? 8 : 4;
  const xLabels = series.map((p, i) => {
    const isLast = i === series.length - 1;
    // 最后一格上标签会和前一格叠在一起（28 格时 24 和 27 只差 3 格），
    // 挤在一起的两个时间比没有标签更难读。
    if (i % every !== 0 && !(isLast && i % every >= every / 2)) return "";
    const label = range === "7d" ? `${p.t.slice(5, 10)} ${p.t.slice(11, 13)}h` : p.t.slice(11, 16);
    return `<text x="${xOf(i).toFixed(1)}" y="${h - 12}" text-anchor="middle" class="sc-axis${isLast ? " is-now" : ""}">${esc(label)}</text>`;
  }).join("");

  const stepMs = range === "7d" ? 6 * 3600000 : 3600000;
  const hits = series.map((p, i) => {
    const end = series[i + 1] ? series[i + 1].t : new Date(Date.parse(p.t) + stepMs).toISOString();
    const label = `${schTime(p.t, true)}–${schTime(end, false)}`;
    return `<rect x="${(padL + slot * i).toFixed(1)}" y="${padT}" width="${slot.toFixed(1)}" height="${plotH}" fill="transparent" class="sc-hit">`
      + `<title>${esc(label)}：执行 ${p.total} 次，成功 ${p.ok}，失败 ${p.fail}${p.aborted ? `，中断 ${p.aborted}` : ""}</title></rect>`;
  }).join("");

  const peak = series.reduce((a, p) => (p.total > a.total ? p : a), series[0]);
  return `<svg class="sc-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="定时任务执行次数曲线">
    ${grid}
    <path d="${area}" fill="var(--ink)" fill-opacity=".06"/>
    <path d="${path}" class="sc-line"/>
    ${failTicks}
    ${xLabels}
    <g class="sc-peak">
      <rect x="${Math.min(w - padR - 96, Math.max(padL, xOf(series.indexOf(peak)) - 44)).toFixed(1)}" y="${Math.max(4, yOf(peak.total) - 30).toFixed(1)}" width="88" height="20" rx="6"/>
      <text x="${Math.min(w - padR - 52, Math.max(padL + 44, xOf(series.indexOf(peak)))).toFixed(1)}" y="${Math.max(18, yOf(peak.total) - 16).toFixed(1)}" text-anchor="middle">峰值 ${formatNum(peak.total)} 次</text>
    </g>
    ${hits}
  </svg>`;
}

// ---------------------------------------------------------------- 页面
function schSyncLine(data) {
  const sync = data.sync || {};
  if (sync.running) return { cls: "is-live", text: "正在回溯执行记录（首次约 20 秒）…", hint: "" };
  if (sync.error) return { cls: "is-stale", text: `读不到统一日志：${sync.error}`, hint: "状态仍在更新，曲线只从监控启动后开始" };
  const since = data.summary && data.summary.history_since;
  const events = (data.summary && data.summary.events_recorded) || 0;
  const when = sync.last_sync_at ? schTime(sync.last_sync_at) : "—";
  // 起始时间只在悬停里给，页面上留「已记录 N 次 · 同步于 X」一句就够。
  return {
    cls: "is-live",
    text: since
      ? `已记录 ${formatNum(events)} 次 · ${when} 同步`
      : `执行史正在建立 · ${when} 同步`,
    hint: since ? `执行史从 ${schTime(since)} 起` : "执行史正在建立",
  };
}

function schFailurePanel(data) {
  const failures = data.failures || [];
  if (!failures.length) return "";
  const showAll = !!state.schedShowAllFailures;
  // 失败是历史事件：任务后来跑好了，这条记录还会留在 24 小时窗口里。
  // 后端已按任务合并，并标了 recovered；这里只负责说清楚「还在坏没有」。
  const now = new Map((data.jobs || []).map((j) => [j.id, j.state]));
  const projLabels = new Map(((data.projects) || []).map((p) => [p.key, p.label]));
  const stillBad = (f) => !f.recovered && ["crashloop", "fail", "failed", "failing"].includes(now.get(f.id) || f.state);
  const bad = failures.filter(stillBad);
  const total = failures.reduce((n, f) => n + (f.count || 1), 0);
  const allOk = !bad.length;
  const LIMIT = 5;
  const rows = (showAll ? failures : failures.slice(0, LIMIT)).map((f) => {
    const isBad = stillBad(f);
    const loop = (now.get(f.id) || f.state) === "crashloop";
    const times = f.count > 1 ? `<i class="sc-fail-count">${formatNum(f.count)} 次</i>` : "";
    const code = f.code != null ? `退出码 ${f.code}` : f.signal || "非零退出";
    // 原因放在第二行最显眼的位置：12-05 那次排查，答案就是这一行
    // 「Address already in use」，以前要点进日志翻 2MB 才看得到。
    const reason = f.reason
      ? `<code class="sc-fail-reason" title="${esc(f.reason)}">${esc(f.reason)}</code>`
      : `<small>${esc(code)}${f.duration_text ? ` · 跑了 ${f.duration_text}` : ""}</small>`;
    return `
    <button type="button" class="sc-fail-row${isBad ? "" : " is-healed"}${loop ? " is-loop" : ""}" data-sched-open="${esc(f.id)}">
      <span class="sc-fail-when">${esc(schTime(f.at))}<small title="${esc(schTzDiffers(data) ? `本机 ${schLocalTime(f.at)}` : "")}">${esc(schAgo(f.at))}</small></span>
      <span class="sc-fail-name">
        <span class="sc-fail-title"><b>${esc(f.name)}</b>${projLabels.get(f.project) ? `<i class="sc-fail-proj">${esc(projLabels.get(f.project))}</i>` : ""}${loop ? `<i class="sc-loop-pill">崩溃循环</i>` : ""}${times}${isBad ? "" : `<i class="sc-heal-pill">✓ 已恢复</i>`}</span>
        ${reason}
      </span>
      <span class="sc-fail-go">看日志</span>
    </button>`;
  }).join("");
  const head = allOk
    ? `${failures.length} 个任务失败过<em class="sc-all-ok">均已恢复</em>`
    : `${bad.length} 个任务正在失败${failures.length > bad.length ? `<em class="sc-sub-ok">另 ${failures.length - bad.length} 个已恢复</em>` : ""}`;
  return `<section class="sc-card sc-fail-card${allOk ? " is-healed" : ""}">
    <div class="sc-card-head">
      <div><span class="sc-kicker">FAILURES</span><h2>${head}</h2></div>
      <span class="sc-fail-meta">共 ${formatNum(total)} 次 · 最近 ${esc(schTime(failures[0].at))}</span>
    </div>
    <div class="sc-fail-list">${rows}</div>
    ${failures.length > LIMIT ? `<button type="button" class="sc-more" data-sched-more-fails="1">${showAll ? "收起" : `展开全部 ${failures.length} 个任务`}</button>` : ""}
  </section>`;
}

function schTriage(j) { return opsLevel(j.verdict); }
function schNeedsLook(j) { return schTriage(j) !== "ok"; }

function schFilterCounts(jobs) {
  return {
    attention: jobs.filter(schNeedsLook).length,
    human: jobs.filter((j) => schTriage(j) === "human").length,
    all: jobs.length,
    running: jobs.filter((j) => j.state === "running").length,
  };
}

// 默认只看「需关注」：34 行全展开是原来最乱的地方。没有需关注的就退回全部。
function schDefaultFilter(jobs) {
  return jobs.some(schNeedsLook) ? "attention" : "all";
}

function schFilteredJobs(jobs) {
  const filter = state.schedFilter || schDefaultFilter(jobs);
  if (filter === "attention") return jobs.filter(schNeedsLook);
  if (filter === "human") return jobs.filter((j) => schTriage(j) === "human");
  if (filter === "running") return jobs.filter((j) => j.state === "running");
  return jobs;
}

// 项目和子模块的顺序、名称、说明全部来自后端：前端再维护一份映射，迟早对不上。
// 第三方软件默认不进清单（全是更新器和远程控制），但它必须留下一行交代，
// 否则就是悄悄少报任务。
function schProjectMeta(data) {
  if (data.projects && data.projects.length) return data.projects;
  // 旧接口只有一层分类：把每一类当成「只有一个子模块的项目」，至少不丢任务。
  const cats = (data.categories && data.categories.length) ? data.categories : SCHED_CATEGORY_FALLBACK;
  const byProject = new Map();
  cats.forEach((c) => {
    const key = c.project || String(c.key).split(".")[0] || "other";
    if (!byProject.has(key)) {
      byProject.set(key, {
        key,
        label: SCHED_PROJECT_LABELS[key] || c.label,
        note: c.note || "",
        modules: [],
      });
    }
    byProject.get(key).modules.push({ key: c.key, label: c.label, note: c.note || "" });
  });
  return [...byProject.values()];
}

function schProjectGroups(data, jobs) {
  const meta = schProjectMeta(data);
  const known = new Set(meta.map((p) => p.key));
  const groups = meta.map((p) => {
    const members = jobs.filter((j) => schJobProject(j) === p.key);
    const modules = (p.modules || [])
      .map((m) => ({ ...m, members: members.filter((j) => schJobModule(j) === m.key) }))
      .filter((m) => m.members.length);
    // 任务出现了但元数据里没有这块（新增任务忘了写 MODULE_META）：补一块「其他」，
    // 不能让任务静默消失。
    const knownMods = new Set(modules.map((m) => m.key));
    const extra = members.filter((j) => !knownMods.has(schJobModule(j)));
    if (extra.length) modules.push({ key: p.key + ".__extra", label: "其他任务", note: "", members: extra });
    return { ...p, members, modules };
  }).filter((g) => g.members.length);
  const rest = jobs.filter((j) => !known.has(schJobProject(j)));
  if (rest.length) {
    groups.push({
      key: "other", label: "其他", note: "没归进已知项目",
      members: rest, modules: [{ key: "other.__extra", label: "其他任务", members: rest }],
    });
  }
  return groups;
}

function schCallout(job) {
  return schIsBad(job) ? " is-bad" : "";
}

// 一组任务的统计：只累计定时任务的执行。常驻服务那一列是「重启了几次」，
// 混进来分组头上的数字会虚高，也对不上上面那条只画定时的曲线。
function schCounts(members) {
  const timers = members.filter((j) => j.job_kind === "timer");
  const services = members.filter((j) => j.job_kind === "service");
  const bad = members.some(schIsBad);
  return {
    timers,
    services,
    bad,
    runs: timers.reduce((a, j) => a + ((j.stats && j.stats.runs_24h) || 0), 0),
    fails: timers.reduce((a, j) => a + ((j.stats && j.stats.fails_24h) || 0), 0),
  };
}

function schReposFrom(members) {
  const seen = new Map();
  members.forEach((j) => {
    const r = j.repo;
    if (!r) return;
    const id = r.url || r.name;
    if (seen.has(id)) return;
    seen.set(id, r);
  });
  return [...seen.values()];
}

function schRepoChips(repos) {
  return repos.map((r) => {
    if (!r.local && !r.url) return "";
    if (r.local) {
      return `<span class="sc-repo is-local" title="${esc(r.note || "代码在本机，但没有进任何仓库")}">本机脚本</span>`;
    }
    return `<a class="sc-repo" href="${esc(r.url)}" target="_blank" rel="noopener" title="${esc(r.title ? r.title + " · " : "")}${esc(r.url)}">${esc(r.name)}<svg viewBox="0 0 12 12" width="9" height="9" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8.5l5-5M4.5 3.5h4v4"></path></svg></a>`;
  }).join("");
}

// 元数据状态。两种要说的情况，都是「页面还能用，但名字不是你起的」：
//   1. 配置写坏了（JSON 语法错）——按 label 自动命名，并让人知道去哪修；
//   2. 还没配过——第一次用的人看到的是自己机器的任务，但没有项目分组。
// 这不是错误提示，是一条「想让这里更像你的机器，就做这一步」的邀请。
function schMetaNote(data) {
  const profile = (data && data.profile) || {};
  if (profile.error) {
    return `<p class="tiny sc-meta-note is-warn"><b>任务名配置读不了</b>：${esc(profile.error)}。现在按 label 自动命名，任务照常监控。</p>`;
  }
  if (!profile.configured) {
    return `<p class="tiny sc-meta-note">这些任务按 label 自动命名、按「本工作台 / 第三方软件」分组。想让它们按你自己的项目排，运行 <code>python3 tools/schedule_meta.py --init</code> 生成 <code>~/.config/tokenbook/schedule-meta.json</code>，再填名字。</p>`;
  }
  return "";
}

// 子模块头：项目内部再分一层（微信整理 / 录音同步 / 屏幕时间…）。
// 它是「这块在干什么」的路标，字号比项目名小一档，不跟项目争层级。
function schModuleBlock(m, dominantRepo) {
  const c = schCounts(m.members);
  // 仓库标签只标「例外」：主流仓库写在项目页头，每行再印一遍只是噪音。
  // dominantRepo 是项目里任务最多的那个仓库；一块里混了别的仓库时不靠猜，
  // 直接把不一致的行标出来（同一块里那条本机脚本、那条第三方驱动）。
  const repoTag = dominantRepo
    ? (j) => (j.repo && (j.repo.url || j.repo.name) !== dominantRepo ? j.repo : null)
    : null;
  const bits = [`${m.members.length} 个`];
  if (c.runs) bits.push(`近 24h ${formatNum(c.runs)} 次`);
  // 历史失败只上灰字；现在还有任务没好才标红。跟顶部卡片、侧栏 badge 一个口径。
  if (c.fails) bits.push(c.bad ? `<b>${c.fails} 次失败</b>` : `${c.fails} 次失败`);
  return `<div class="sc-mod${schCallout(c)}">
      <div class="sc-mod-head">
        <span class="sc-mod-name"${m.note ? ` title="${esc(m.note)}"` : ""}>${esc(m.label || m.key)}</span>
        <span class="sc-mod-stat">${bits.join(" · ")}</span>
      </div>
      ${m.members.map((j) => schJobRow(j, repoTag)).join("")}
    </div>`;
}

// 项目块：一份代码 / 一个产品。块与块之间是真隔离（各自带边框与页头），
// 因为跨项目的东西不该混着看——A 产品的备份和 B 产品的采集没有关系。
function schProjectBlock(g) {
  const c = schCounts(g.members);
  const bits = [`${g.members.length} 个`];
  if (c.timers.length && c.services.length) bits.push(`${c.timers.length} 定时 / ${c.services.length} 常驻`);
  else if (c.timers.length) bits.push("定时");
  else bits.push("常驻");
  if (c.runs) bits.push(`近 24h ${formatNum(c.runs)} 次`);
  if (c.fails) bits.push(c.bad ? `<b>${c.fails} 次失败</b>` : `${c.fails} 次失败`);
  const repos = g.machine ? [] : ((g.repos && g.repos.length) ? g.repos : schReposFrom(g.members));
  // 只有项目横跨多个仓库时才需要在行内回答「这条代码在哪」。
  const dominantRepo = repos.length > 1 ? (repos[0].url || repos[0].name) : null;
  const canFold = g.key === "vendor" && !!state.schedShowVendor;
  const look = g.members.filter(schNeedsLook);
  const worst = look.some((j) => schTriage(j) === "human") ? "is-fail" : look.some((j) => schTriage(j) === "attention") ? "is-warn" : look.length ? "is-watch" : "is-ok";
  const opened = state.schedOpenProj || {};
  const folded = (state.schedFilter || "") === "all" && !look.length && !opened[g.key] && g.key !== "vendor";
  if (folded) {
    return `<section class="sc-proj is-folded">
      <button type="button" class="sc-proj-head sc-proj-toggle" data-sched-proj="${esc(g.key)}" aria-expanded="false">
        <span class="sc-dot ${worst}"></span>
        <div class="sc-proj-title"><h3>${esc(g.label)}</h3></div>
        <span class="sc-proj-stat">${bits.join(" · ")}</span>
        <span class="sc-proj-fold">展开</span>
      </button>
    </section>`;
  }
  return `<section class="sc-proj${schCallout(c)}">
    <header class="sc-proj-head">
      <div class="sc-proj-title">
        <h3>${esc(g.label)}</h3>
        ${schRepoChips(repos)}
        ${g.note ? `<small class="sc-proj-note" title="${esc(g.note)}">${esc(g.note)}</small>` : ""}
      </div>
      <span class="sc-proj-stat">${bits.join(" · ")}</span>
      ${canFold ? `<button type="button" class="sc-proj-fold" data-sched-vendor="1" aria-expanded="true">收起</button>` : ""}
    </header>
    ${g.modules.map((m) => schModuleBlock(m, dominantRepo)).join("")}
  </section>`;
}

function schHiddenVendor(g) {
  const fails = g.members.reduce((a, j) => a + ((j.stats && j.stats.fails_24h) || 0), 0);
  return `<p class="tiny sc-hidden-note">
    <span>另有 ${g.members.length} 个第三方软件任务（更新器、远程控制）未列出${fails ? `，其中 <b>${fails} 次失败</b>` : "，近 24 小时无执行"}。</span>
    <button type="button" class="sc-inline-link" data-sched-vendor="1">查看</button>
  </p>`;
}

// 已停用的任务默认不进清单：它不跑、不占资源，占着一行只会让人天天问
// 「这个是不是坏了」。但也不能一声不响地少一行——停用是人的决定，
// 一年后自己都不记得关过什么，所以留一句可点开的交代。
function schHiddenDisabled(list) {
  const on = !!state.schedShowDisabled;
  return `<p class="tiny sc-hidden-note">
    <span>${on
      ? `已停用的 ${list.length} 个任务也列在上面，灰着，不会自己跑起来。`
      : `另有 ${list.length} 个已停用的任务未列出（不跑，也不计入在册任务）。`}</span>
    <button type="button" class="sc-inline-link" data-sched-disabled="1">${on ? "收起" : "查看"}</button>
  </p>`;
}

function schLegacyTop(data, s, sync, nextOne, failTone, series, range, weekReady) {
  return `<header class="overview-heading page-heading">
    <div>
      <div class="eyebrow">SCHEDULE / 定时任务</div>
      <h1>本机每一个定时，<em>都在这里跑。</em></h1>
      <div class="freshness ${sync.cls}"><span class="live-dot ${sync.cls}"></span><span>${esc(sync.text)}</span>${schTzNote(data)}</div>
    </div>
    <div class="overview-signals sc-signals">
      <a href="#/schedule"><span>在册任务</span><b class="num">${formatNum(s.jobs || 0)}</b></a>
      <a href="#/schedule"><span>近 24h 执行</span><b class="num">${formatNum(s.runs_24h || 0)}</b></a>
      <a href="#/schedule" class="${failTone}"><span>24h 失败</span><b class="num">${formatNum(s.fails_24h || 0)}</b></a>
      <a href="#/schedule"><span>下次触发</span><b class="num sc-next-num">${esc((nextOne && nextOne.schedule.next_label) || "—")}</b></a>
    </div>
  </header>
  ${schFailurePanel(data)}
  <section class="sc-card sc-chart-card">${schCurve(series, range)}</section>`;
}

function renderSchedulePage() {
  applyScheduleQuery();
  const data = state.schedule;
  if (!data) {
    return `<header class="overview-heading page-heading"><div>
      <div class="eyebrow">SCHEDULE / 定时任务</div>
      <h1>本机每一个定时，<em>都在这里跑。</em></h1>
      <p class="lead">正在读取 launchd 清单与统一日志里的执行记录。首次回溯需要二三十秒，完成后会自动出现曲线。</p>
    </div></header>
    <section class="sc-card"><div class="sc-skeleton"><span></span><span></span><span></span></div><p class="tiny">如果一直停在这里，说明本机没有可读的 launchd 任务，或服务端点被禁用。</p></section>`;
  }
  const s = data.summary || {};
  const jobs = data.jobs || [];
  const timers = jobs.filter((j) => j.job_kind === "timer");
  // 7 天视图要真的能看到 7 天：回溯只覆盖 24 小时，硬切过去会得到
  // 六天贴着 0、最后半天突然拉起——那种线只会让人误判「任务坏了六天」。
  const historyMs = data.summary && data.summary.history_since ? Date.parse(data.summary.history_since) : 0;
  const weekReady = !!historyMs && Date.now() - historyMs > 6.4 * 86400000;
  const range = state.schedRange === "7d" && weekReady ? "7d" : "24h";
  const series = (data.series && data.series[range]) || [];
  const sync = schSyncLine(data);
  // 第三方软件不进清单，所以「全部」这个数字也得排除它——否则筛选项写着 36，
  // 列表里数得到 27 行，差别只能靠脚注解释，那叫自找麻烦。
  // 已停用的自己也一样：先按 hidden 收起来，再按项目收第三方，两层都收完才数。
  const listable = jobs.filter((j) => !j.hidden || state.schedShowDisabled);
  const visibleJobs = listable.filter((j) => schJobProject(j) !== "vendor" || state.schedShowVendor);
  const counts = schFilterCounts(visibleJobs);
  const shown = schFilteredJobs(visibleJobs);
  // allGroups 用全量算：脚注里「另有 N 个」不该随筛选条件变化。
  const allGroups = schProjectGroups(data, jobs);
  const groups = schProjectGroups(data, shown).filter((g) => g.key !== "vendor" || state.schedShowVendor);
  const hiddenVendor = state.schedShowVendor ? [] : allGroups.filter((g) => g.key === "vendor");
  const disabled = jobs.filter((j) => j.hidden);
  const filter = state.schedFilter || schDefaultFilter(visibleJobs);
  const filterItems = [
    ["attention", "需关注", counts.attention],
    ["human", "要你处理", counts.human],
    ["all", "全部", counts.all],
    ["running", "运行中", counts.running],
  ];
  const nextJobs = timers
    .filter((j) => j.schedule && j.schedule.next_at)
    .sort((a, b) => String(a.schedule.next_at).localeCompare(String(b.schedule.next_at)));
  const nextOne = nextJobs[0];
  const failTone = s.failing_jobs ? "is-bad" : "";

  // B 方案：上半屏（结论 / 事故卡 / 失败 / 项目热力条）由 tasks.js 画；
  // 没加载到时退回原来的页首与曲线，不白屏。
  const top = typeof opsTaskTop === "function" ? opsTaskTop(data)
    : typeof tkTopHalf === "function" ? tkTopHalf(data) : schLegacyTop(data, s, sync, nextOne, failTone, series, range, weekReady);
  return `<div class="sc-page tk-page">
  ${top}
  ${schMetaNote(data)}

  <section class="sc-card">
    <div class="sc-card-head sc-list-head">
      <div>
        <h2>任务清单</h2>
      </div>
      <div class="chips sc-chips">
        ${filterItems.map(([key, label, n]) => `<button type="button" class="chip" data-sched-filter="${key}" aria-pressed="${filter === key}">${esc(label)}<span class="chip-count${n ? "" : " zero"}">${n}</span></button>`).join("")}
      </div>
    </div>
    ${shown.length ? `
    <div class="sc-table" role="table">
      <div class="sc-head" role="row">
        <span>任务</span><span title="大字号是北京时间，小字是本机时间">计划（北京）</span><span>最近执行</span><span>近 24h</span><span>下次（北京）</span><span>状态</span><span></span>
      </div>
      ${groups.map(schProjectBlock).join("")}
    </div>
    ${hiddenVendor.length ? schHiddenVendor(hiddenVendor[0]) : ""}
    ${disabled.length ? schHiddenDisabled(disabled) : ""}` : `<p class="tiny sc-empty">${filter === "attention" || filter === "human" ? "没有需要关注的任务。" : "没有匹配的任务。"}</p>`}
  </section>
  ${typeof opsTimeline === "function" ? opsTimeline(data) : ""}
</div>`;
}

// ---------------------------------------------------------------- 抽屉
function schEventRow(ev) {
  const word = ev.alert ? "告警（按约定，不算失败）" : ev.status === "ok" ? "成功" : ev.status === "fail" ? "失败" : "被终止";
  const cls = ev.status === "ok" ? "is-ok" : ev.status === "fail" ? "is-fail" : "is-warn";
  // 成功那行不再重复印 exit 0：左边已经写了「成功」，右边只说用时。
  const reason = ev.status === "fail"
    ? (ev.code != null ? `退出码 ${ev.code}` : ev.signal || "非零退出")
    : ev.status === "aborted" ? (ev.signal || "被终止") : "";
  const detail = [reason, ev.dur_ms != null ? schHumanMs(ev.dur_ms) : ""].filter(Boolean).join(" · ");
  return `<li class="sc-ev ${cls}"><i></i><span class="sc-ev-t">${esc(schTime(ev.t))}</span><span class="sc-ev-s">${esc(word)}</span><span class="sc-ev-d">${esc(detail || "—")}</span></li>`;
}

function schHumanMs(ms) {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms}ms`;
  const sec = ms / 1000;
  if (sec < 60) return `${sec < 10 ? sec.toFixed(1) : Math.round(sec)}s`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min}分${String(Math.round(sec % 60)).padStart(2, "0")}秒`;
  return `${(min / 60).toFixed(1)} 小时`;
}

function schDurationChart(points) {
  const rows = (points || []).filter((p) => p.ms != null);
  if (rows.length < 2) return `<p class="tiny">可比较的耗时样本不足两次。</p>`;
  const w = 620;
  const h = 150;
  const padL = 40;
  const padR = 10;
  const padT = 12;
  const padB = 22;
  const max = Math.max(1, ...rows.map((p) => p.ms));
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const step = plotW / Math.max(1, rows.length - 1);
  const yOf = (v) => padT + (1 - v / max) * plotH;
  const pts = rows.map((p, i) => [padL + i * step, yOf(p.ms)]);
  const d = pts.map((p, i) => `${i ? "L" : "M"} ${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
  const dots = rows.map((p, i) => `<circle cx="${pts[i][0].toFixed(1)}" cy="${pts[i][1].toFixed(1)}" r="${p.status === "fail" ? 3.4 : 2.4}" class="${p.status === "fail" ? "sc-dot-fail" : "sc-dot-ok"}"><title>${esc(schTime(p.t))}：${esc(schHumanMs(p.ms))}${p.status === "fail" ? "（失败）" : ""}</title></circle>`).join("");
  return `<svg class="sc-dur-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="最近执行耗时">
    <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" class="sc-base"/>
    <text x="${padL - 8}" y="${padT + 4}" text-anchor="end" class="sc-axis">${esc(schHumanMs(max))}</text>
    <text x="${padL - 8}" y="${padT + plotH}" text-anchor="end" class="sc-axis">0</text>
    <path d="${d}" class="sc-line sc-line-dim"/>
    ${dots}
    <text x="${padL}" y="${h - 5}" class="sc-axis">${esc(schTime(rows[0].t))}</text>
    <text x="${w - padR}" y="${h - 5}" text-anchor="end" class="sc-axis">${esc(schTime(rows[rows.length - 1].t))}</text>
  </svg>`;
}

// 抽屉顶部：这件事归哪一桶、为什么、下一步做什么、有没有写契约。
function schVerdictBlock(job) {
  const v = job.verdict;
  if (!v) return "";
  const word = opsStatus(v);
  const tone = SCHED_TRIAGE_CLS[schTriage(job)];
  const heal = v.heal || {};
  const bits = [];
  if (v.reason) bits.push(`<p class="sc-verdict-reason">${esc(v.reason)}</p>`);
  if (v.hint) bits.push(`<p class="sc-verdict-hint"><b>下一步</b>${esc(v.hint)}</p>`);
  const meta = [
    v.contract_defined ? "已写契约" : "没写契约（按默认规则判）",
    heal.limit ? `本小时已自动处理 ${heal.used || 0}/${heal.limit} 次` : "自动修复已关闭",
  ];
  return `<div class="sc-verdict ${tone}">
    <div class="sc-verdict-head"><b>${esc(word)}</b>${v.category_label ? `<span>${esc(v.category_label)}</span>` : ""}</div>
    ${bits.join("")}
    <p class="sc-verdict-meta">${esc(meta.join(" · "))}</p>
  </div>`;
}

function renderScheduleDetail(data) {
  const job = data.job || {};
  const s = job.stats || {};
  const [stateLabel, stateCls] = schState(job);
  const rate = s.success_rate_7d == null ? "—" : `${Math.round(s.success_rate_7d * 100)}%`;
  const log = data.log || {};
  const outLog = data.out_log && data.out_log.path !== log.path ? data.out_log : null;
  const logLines = (log.lines || []).slice(-24).join("\n");
  const cats = (state.schedule && state.schedule.categories) || SCHED_CATEGORY_FALLBACK;
  const cat = cats.find((c) => c.key === schJobModule(job));
  const projects = (state.schedule && state.schedule.projects) || [];
  const proj = projects.find((p) => p.key === schJobProject(job))
    || (cat && cat.project ? { key: cat.project, label: SCHED_PROJECT_LABELS[cat.project] || cat.project, note: "" } : null);
  const facts = [
    ...(job.desc ? [["它在做什么", `<span class="sc-desc">${esc(job.desc)}</span>`]] : []),
    ["项目", proj ? `${esc(proj.label)}<span class="sc-fact-note">${esc(proj.note || "")}</span>` : "—"],
    ["子模块", cat ? `${esc(cat.label)}<span class="sc-fact-note">${esc(cat.note || "")}</span>` : "—"],
    // 副行写「本机 13:00」而不是「本机 每天 13:00」：主行已经交代了每日，
    // 副行要的是「盘上写的是几点」，多一个「每天」反而读成两个不同的计划。
    ["计划", `${esc(schPlanText(job))}${schHasBeijing(job) ? `<span class="sc-fact-note">本机 ${esc(((job.schedule && job.schedule.text) || "").replace(/^每天 /, ""))}</span>` : ""}`],
    ["下次", job.schedule && job.schedule.next_label ? `${esc(job.schedule.next_label)}（北京时间${job.schedule.next_estimated ? "，估算" : ""}）` : "—"],
    ...(job.listen
      ? [["监听", job.url
          ? `<a class="sc-link" href="${esc(job.url)}" target="_blank" rel="noopener">${esc(job.listen)}<svg viewBox="0 0 12 12" width="9" height="9" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8.5l5-5M4.5 3.5h4v4"></path></svg></a>`
          : `<code>${esc(job.listen)}</code>`]]
      : []),
    ...(job.repo
      ? [["仓库", job.repo.local
          ? `<span>本机脚本</span><span class="sc-fact-note">${esc(job.repo.note || "代码在本机，但没有进任何仓库")}</span>`
          : `${job.repo.url ? `<a class="sc-link" href="${esc(job.repo.url)}" target="_blank" rel="noopener">${esc(job.repo.name)}<svg viewBox="0 0 12 12" width="9" height="9" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8.5l5-5M4.5 3.5h4v4"></path></svg></a>` : esc(job.repo.name)}<span class="sc-fact-note">${esc([job.repo.title, job.repo.path].filter(Boolean).join(" · "))}</span>`]]
      : []),
    ["命令", `<code>${esc(job.command || "—")}</code>`],
    ["任务标识", `<code>${esc(job.label || "")}</code>`],
    ["plist", job.plist ? `<code>${esc(job.plist)}</code>` : "crontab 条目"],
    ["累计运行", s.runs_total != null ? `${formatNum(s.runs_total)} 次（launchd 计数）` : "—"],
  ];
  return `
    <div class="sc-detail">
      <div class="sc-detail-top">
        <span class="sc-state ${stateCls}"><i></i>${esc(stateLabel)}</span>
        <span class="sc-detail-nums">
          <span><b class="num">${formatNum(s.runs_24h || 0)}</b><small>近 24h 执行</small></span>
          <span><b class="num">${formatNum(s.fails_24h || 0)}</b><small>失败</small></span>
          <span><b class="num">${esc(rate)}</b><small>7 天成功率</small></span>
        </span>
      </div>
      ${schVerdictBlock(job)}
      ${job.stats && job.stats.overdue ? `<p class="sc-detail-warn">已经过了计划的执行时间还没跑：${esc(schTime(s.due_at))} 之后没有记录。</p>` : ""}
      <dl class="facts facts-wide">${facts.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>
      <section class="sc-detail-block">
        <h3>最近 30 次耗时</h3>
        ${schDurationChart(data.duration_series)}
      </section>
      <section class="sc-detail-block">
        <h3>执行时间线 <span class="tiny">最近 ${(data.events || []).length} 次</span></h3>
        ${s.runs_total > (data.events || []).length ? `<p class="tiny">launchd 记了 ${formatNum(s.runs_total)} 次，这里只画监控启动之后的记录${(state.schedule && state.schedule.summary && state.schedule.summary.history_since) ? `（${esc(schTime(state.schedule.summary.history_since))} 起）` : ""}；更早的没有时间轴，但「累计运行」里有总数。</p>` : ""}
        ${(data.events || []).length ? `<ul class="sc-events">${data.events.map(schEventRow).join("")}</ul>` : `<p class="tiny">监控窗口内没有执行记录。${s.last_basis === "launchd" ? `launchd 记录的最后结果是「${s.last_status === "ok" ? "成功" : "失败"}」，但没有留下时间。` : ""}</p>`}
      </section>
      ${data.contract_log && (data.contract_log.lines || []).length ? `<section class="sc-detail-block">
        <h3>任务自己的日志 <span class="tiny">${esc(data.contract_log.path)}</span></h3>
        <pre class="sc-log">${esc(data.contract_log.lines.slice(-24).join("\n"))}</pre>
      </section>` : ""}
      <section class="sc-detail-block">
        <h3>日志尾部 <span class="tiny">${esc(log.path || "未配置日志路径")}</span></h3>
        ${log.lines && log.lines.length ? `<pre class="sc-log">${esc(logLines)}</pre>` : `<p class="tiny">${log.exists === false ? "日志文件还没生成（任务可能从未在这台机器上跑过）。" : log.bytes === 0 ? "日志文件是空的：脚本没往 stderr 写过东西，失败原因只能看它自己的输出或退出码。" : "没有可读的日志内容。"}</p>`}
      </section>
      ${outLog ? `<details class="sc-detail-block sc-log-more"><summary>stdout 另存为 ${esc(outLog.path)}</summary><pre class="sc-log">${esc((outLog.lines || []).slice(-16).join("\n"))}</pre></details>` : ""}
    </div>`;
}

async function openScheduleDrawer(id) {
  const drawer = document.getElementById("drawer");
  if (!drawer) return;
  document.getElementById("drawer-kicker").textContent = "定时任务";
  document.getElementById("drawer-title").textContent = "读取中…";
  document.getElementById("drawer-body").innerHTML = `<p class="tiny">正在读执行记录与日志…</p>`;
  drawer.hidden = false;
  document.body.style.overflow = "hidden";
  state.drawerId = id;
  try {
    const res = await fetch("/api/schedule/job?id=" + encodeURIComponent(id));
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "读不到这个任务");
    document.getElementById("drawer-title").textContent = data.job.name || data.job.label;
    document.getElementById("drawer-body").innerHTML = renderScheduleDetail(data);
  } catch (err) {
    document.getElementById("drawer-body").innerHTML = `<p class="sub">${esc(err.message || "读不到这个任务")}</p>`;
  }
}

// 深链接：/#/schedule?job=launchd%3Acom.x 直接打开这个任务的抽屉。
// 页面里一条任务就是一个可分享的地址，出问题甩链接比截图有用。
let schedDeepLink = null;

// 视图参数要在渲染前生效，否则先画 24 小时再切成 7 天，会闪一下。
function applyScheduleQuery() {
  const params = new URLSearchParams((location.hash || "").split("?")[1] || "");
  const range = params.get("range");
  if (range === "7d" || range === "24h") state.schedRange = range;
  const filter = params.get("filter");
  if (["all", "fail", "overdue", "running"].includes(filter)) state.schedFilter = filter;
  // ?vendor=1 把第三方软件一起放进来：想一次看全本机任务时用，链接可收藏。
  if (params.get("vendor") === "1") state.schedShowVendor = true;
  if (params.get("disabled") === "1") state.schedShowDisabled = true;
}

function maybeOpenScheduleDeepLink() {
  const params = new URLSearchParams((location.hash || "").split("?")[1] || location.search.replace(/^\?/, ""));
  const id = params.get("job");
  if (!id || id === schedDeepLink) return;
  schedDeepLink = id;
  openScheduleDrawer(id);
}

// ---------------------------------------------------------------- 取数与交互
let schedTimer = null;
let schedFetching = false;
let schedFetchedAt = 0;

async function refreshSchedule(opts) {
  if (schedFetching) return;
  if (!(opts && opts.force) && Date.now() - schedFetchedAt < 5000) return;
  schedFetching = true;
  try {
    const res = await fetch("/api/schedule", { headers: { Accept: "application/json" } });
    if (!res.ok) return;
    const data = await res.json();
    state.schedule = data;
    schedFetchedAt = Date.now();
    if (state.page === "schedule") render();
    else renderNav();
    // 首次回溯要二三十秒。这段时间按一分钟轮询的话，用户会以为页面坏了；
    // 收紧到 5 秒，回溯一结束曲线立刻出现。
    if (data.sync && data.sync.running && state.page === "schedule") {
      setTimeout(() => refreshSchedule({ force: true }), 5000);
    }
  } catch (err) {
    // 静默：监控面板不该因为一次抖动把已有曲线清空。
  } finally {
    schedFetching = false;
  }
}

function startScheduleTimer() {
  if (schedTimer) clearInterval(schedTimer);
  // 一分钟一次：launchd 状态是实时的，曲线来自日志，没必要更密。
  schedTimer = setInterval(() => refreshSchedule(), 60000);
  if (schedTimer.unref) schedTimer.unref();
}

function initSchedule() {
  document.addEventListener("click", (e) => {
    const el = e.target && e.target.nodeType === 1 ? e.target : null;
    if (!el || !el.closest) return;
    const range = el.closest("[data-sched-range]");
    if (range) {
      state.schedRange = range.dataset.schedRange;
      render();
      return;
    }
    const filter = el.closest("[data-sched-filter]");
    if (filter) {
      e.preventDefault();
      state.schedFilter = filter.dataset.schedFilter || "all";
      render();
      return;
    }
    const projBtn = el.closest("[data-sched-proj]");
    if (projBtn) {
      const key = projBtn.dataset.schedProj;
      state.schedOpenProj = { ...(state.schedOpenProj || {}), [key]: !(state.schedOpenProj || {})[key] };
      render();
      return;
    }
    if (el.closest("[data-sched-vendor]")) {
      state.schedShowVendor = !state.schedShowVendor;
      render();
      return;
    }
    if (el.closest("[data-sched-disabled]")) {
      state.schedShowDisabled = !state.schedShowDisabled;
      render();
      return;
    }
    if (el.closest("[data-sched-more-fails]")) {
      state.schedShowAllFailures = !state.schedShowAllFailures;
      render();
      return;
    }
    if (el.closest("[data-sched-sync]")) {
      fetch("/api/schedule/sync", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then(() => {
        if (typeof toast === "function") toast("正在补拉执行记录，约 20 秒后自动刷新");
        setTimeout(() => refreshSchedule({ force: true }), 4000);
        setTimeout(() => refreshSchedule({ force: true }), 12000);
      }).catch(() => {});
      return;
    }
    const open = el.closest("[data-sched-open]");
    if (open) {
      openScheduleDrawer(open.dataset.schedOpen);
      return;
    }
  });
  window.addEventListener("hashchange", () => {
    schedDeepLink = null;
    if ((location.hash || "").includes("schedule")) refreshSchedule();
  });
  startScheduleTimer();
}

initSchedule();
