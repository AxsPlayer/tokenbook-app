// 侧栏分两组，外加一个首页：
//   今天 = 跨模块收件箱：只放要你动手的事（任务、服务、额度、渠道、体检）
//   运行 = 任务（定时任务三分法）· 服务（常驻服务探活、机器体检、告警通道）
//   账本 = 总账（花了多少、还剩多少）· 福利（今天能领什么）· 模型（哪条能真调通）
// #/billing、#/overview 都进入总账；#/skills、#/models 都进入模型。
const NAV_ITEMS = [
  { label: "今天", to: "today", pages: ["today"] },
  { label: "任务", to: "schedule", pages: ["schedule"], group: "运行" },
  { label: "服务", to: "services", pages: ["services"], group: "运行" },
  { label: "总账", to: "overview", pages: ["overview"], group: "账本" },
  { label: "福利", to: "free", pages: ["free"], group: "账本" },
  { label: "模型", to: "models", pages: ["models"], group: "账本" },
  { label: "评估", to: "eval", pages: ["eval"], group: "账本" },
];
// 侧栏图标：线性 18px，跟文字同色（currentColor），选中时由样式加亮。
const NAV_ICON = (d) => `<svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const NAV_ICONS = {
  today: NAV_ICON('<rect x="3" y="3" width="7" height="9" rx="1.5"></rect><rect x="14" y="3" width="7" height="5" rx="1.5"></rect><rect x="14" y="12" width="7" height="9" rx="1.5"></rect><rect x="3" y="16" width="7" height="5" rx="1.5"></rect>'),
  schedule: NAV_ICON('<circle cx="12" cy="12" r="9"></circle><path d="M12 7v5l3 2"></path>'),
  services: NAV_ICON('<rect x="3" y="4" width="18" height="7" rx="2"></rect><rect x="3" y="13" width="18" height="7" rx="2"></rect><path d="M7 7.5h.01M7 16.5h.01"></path>'),
  overview: NAV_ICON('<rect x="3" y="5" width="18" height="14" rx="2"></rect><path d="M3 10h18M7 15h4"></path>'),
  free: NAV_ICON('<rect x="3" y="8" width="18" height="13" rx="2"></rect><path d="M12 8v13M3 12h18M12 8c-1.5-3-5-3.5-5-1s3.5 1 5 1c1.5 0 5 1.5 5-1s-3.5-2-5 1z"></path>'),
  models: NAV_ICON('<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"></path><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"></path>'),
  eval: NAV_ICON('<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.8 3h10.4a2 2 0 0 0 1.8-3l-5-9V3"></path><path d="M7.5 14h9"></path>'),
};
// settings / welcome 不进左侧导航：前者是「配一次就不常用」，后者只在没配好时出现。
const PAGES = ["today", "overview", "free", "models", "eval", "schedule", "services", "settings", "welcome"];
const PAGE_TITLES = { today: "今天", overview: "总账", free: "福利", models: "模型", eval: "评估", schedule: "任务", services: "服务", settings: "设置", welcome: "新手导引" };
// 把 ISO 时刻显示成北京时间短串。历史记录标签以前直接贴 as_of 原串，
// 页面上会露出 2025-01-01T18:23:28-08:00 这种看不出是哪个时区的写法。
function bjShort(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(d);
  const g = (t) => (parts.find((x) => x.type === t) || {}).value || "";
  return `${g("month")}-${g("day")} ${g("hour")}:${g("minute")}`;
}

const HASH_REDIRECT = {
  catalog: "models",
  compare: "models",
  requests: "models",
  software: "models",
  apis: "models",
  channels: "models",
  live: "models",
  skills: "models",
  cron: "schedule",
  tasks: "schedule",
  schedule: "schedule",
  routing: "overview",
  billing: "overview",
};
const SKILLS_HASHES = new Set(["skills", "software", "apis", "channels", "live"]);

const CAP_ORDER = ["文本大模型", "生图", "视频", "语音合成", "语音识别", "视觉理解", "音乐"];
const BUCKETS = ["已接入", "待授权", "不可用"];
const CHANNEL_TYPE_FILTERS = [
  ["全部", "全部"],
  ["云MCP", "云 MCP"],
  ["本地API", "本机接口"],
  ["CLI", "CLI"],
  ["未填写类型", "未填写类型"],
];

// 名称里的通用清洗：登录页抄来的字符串常带括号备注和多余空格。
// 只做产品无关的整理，不认任何特定机器的叫法——那些属于数据，不属于代码。
const NAME_OVERRIDES = {
  "Logged in using ChatGPT": "ChatGPT 账号",
};

const state = {
  snapshot: null,
  software: null,
  billing: null,
  comparisons: null,
  requests: [],
  meta: null,
  page: "overview",
  cap: "全部",
  bucket: "全部",
  source: "全部",
  q: "",
  channelType: "全部",
  compareCap: "image",
  modelDomain: "text",
  showArchivedModels: false,
  spendChartId: null,
  // 历史消费柱状图当前选中的月份（YYYY-MM）。null = 跟本月走；选中的月份
  // 滑出 12 个月窗口后自动退回本月，不留在空白面板上。
  costMonth: null,
  collector: null,
  spend: null,
  costs: null,
  claims: null,
  // 已领的圆圈被点过一次、等第二次确认撤销的那一条（见 toggleClaim）。
  undoArm: null,
  dataBlocked: null,
  billingFilter: "全部",
  billingQuery: "",
  skills: null,
  skillFilter: "全部",
  skillQuery: "",
  // 评估页：接口原样载荷、已选项（通道 / 套题 / 重复）、展开看原文的那一行。
  evals: null,
  evSel: null,
  evOpen: null,
  // 账本「钱花在哪」：收起时只列前 5 项，点「其余 N 项」展开后面每一项的钱。
  lgMixOpen: false,
  skillTests: {},
  localOnly: false,
  drawerId: null,
  theme: localStorage.getItem("mm-theme") || "dark",
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

function sanitize(text) {
  if (text == null) return "";
  let s = String(text);
  Object.entries(NAME_OVERRIDES).forEach(([from, to]) => {
    if (s.includes(from)) s = s.split(from).join(to);
  });
  return s.replace(/[ \t]{2,}/g, " ").replace(/；{2,}/g, "；").trim();
}

function show(text) {
  return esc(sanitize(text));
}

function byId(list, id) {
  return (list || []).find((x) => x.id === id);
}
function names(list, ids) {
  return (ids || []).map((id) => {
    const row = byId(list, id);
    return row ? sanitize(row.name) : sanitize(id);
  }).filter(Boolean);
}


function derivedInitial(name, explicit) {
  const typed = (explicit || "").trim();
  if (typed) return typed.slice(0, 1);
  const text = (name || "").trim() || "用户";
  const ch = text.slice(0, 1);
  return /^[A-Za-z]$/.test(ch) ? ch.toUpperCase() : ch;
}

function applyIdentity(settings) {
  const fallbackName = "用户";
  let name = fallbackName;
  let initial = "用";
  if (settings && settings.display_name) {
    name = settings.display_name;
    initial = derivedInitial(name, settings.avatar_initial);
  } else {
    try {
      name = localStorage.getItem("mm-display-name") || fallbackName;
      initial = localStorage.getItem("mm-avatar-initial") || derivedInitial(name);
    } catch (err) {
      name = fallbackName;
      initial = derivedInitial(name);
    }
  }
  const nameEl = document.getElementById("me-name") || document.querySelector(".me-user b");
  const av = document.getElementById("me-avatar") || document.querySelector(".me-user .avatar");
  if (nameEl) nameEl.textContent = name;
  if (av) av.textContent = initial;
  try {
    localStorage.setItem("mm-display-name", name);
    localStorage.setItem("mm-avatar-initial", initial);
  } catch (err) {}
  return { display_name: name, avatar_initial: initial };
}

function exampleBanner() {
  const src = state.meta && state.meta.data_source;
  if (!src || src.external || !src.has_ledger) return "";
  return `<div class="example-banner" role="status">当前显示的是仓库自带的<strong>示例账本</strong>，数字均为演示，不是你的真实余额。
    <a class="example-link" href="#/welcome">建我自己的账本 →</a></div>`;
}

function fillSettingsForm(settings) {
  const name = document.getElementById("settings-name");
  const initial = document.getElementById("settings-initial");
  const dir = document.getElementById("settings-dir");
  if (!settings) return;
  if (name) name.value = settings.display_name || "";
  if (initial) initial.value = settings.avatar_initial || "";
  if (dir) {
    // 优先用 ~ 缩过的写法：/Users/xxx/Documents/... 一行装不下，还得横向拖着看。
    const src = settings.data_source || (state.meta && state.meta.data_source) || {};
    dir.value = src.display_dir || settings.data_dir || "";
  }
}

// 设置以前是侧栏里的浮窗：宽度被侧栏锁死，字段一多就要在 300px 里挤，
// 「接入产品」那种列表根本放不下。现在是一整页，浮窗只留一个跳转。
function openSettings() {
  if (location.hash === "#/settings") return;
  location.hash = "#/settings";
}

function closeSettings() {
  // 兼容旧调用点（Esc、齿轮）：离开设置页回总账。
  if (state.page === "settings") location.hash = "#/overview";
}

async function saveSettings() {
  const nameEl = document.getElementById("settings-name");
  const initialEl = document.getElementById("settings-initial");
  const dirEl = document.getElementById("settings-dir");
  const status = document.getElementById("settings-status");
  const beforeDir = (state.meta && state.meta.data_dir) || "";
  const payload = {
    display_name: nameEl ? nameEl.value.trim() : "",
    avatar_initial: initialEl ? initialEl.value.trim() : "",
    data_dir: dirEl ? dirEl.value.trim() : "",
  };
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || "保存失败");
    }
    state.settings = data;
    if (state.meta) state.meta.settings = data;
    if (data.data_source) {
      if (state.meta) state.meta.data_source = data.data_source;
      if (!data.data_source.ok) state.dataBlocked = data.data_source;
      else state.dataBlocked = null;
    }
    applyIdentity(data);
    fillSettingsForm(data);
    // 换目录是「整页数据源都变了」：重载一次，比逐个面板打补丁可靠。
    const dirChanged = !!(data.data_dir && beforeDir && data.data_dir !== beforeDir);
    if (status) {
      status.hidden = false;
      status.textContent = dirChanged
        ? `已切换到 ${data.data_dir}，正在重读账本…`
        : "已保存到本机配置。";
    }
    if (typeof toast === "function") {
      toast(dirChanged ? `账本已切到 ${data.data_dir}` : "设置已保存");
    }
    if (dirChanged) setTimeout(() => location.reload(), 500);
  } catch (err) {
    if (status) {
      status.hidden = false;
      status.textContent = err.message || "保存失败";
    }
    if (typeof toast === "function") toast(err.message || "保存失败");
  }
}

function applyTheme() {
  const root = document.documentElement;
  if (state.theme === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", state.theme);
  document.querySelectorAll(".me-theme [data-theme]").forEach((btn) => {
    btn.setAttribute("aria-pressed", btn.dataset.theme === state.theme ? "true" : "false");
  });
}

// 端口固定，写在侧栏底部：这一页现在不会自己漂到 8771 了，
// 别的产品要按地址找它、或者你要在终端 curl，都不用翻日志。点一下复制整条地址。
function applyEndpoint() {
  const node = document.getElementById("me-endpoint");
  if (!node) return;
  const port = location.port || (location.protocol === "https:" ? "443" : "80");
  const host = location.hostname || "127.0.0.1";
  const addr = `${host}:${port}`;
  const url = `${location.protocol}//${addr}/`;
  node.textContent = addr;
  node.title = `只绑回环地址，端口固定 · 点击复制 ${url}`;
  if (!node.addEventListener) return; // 校验脚本里的 DOM 桩没有事件
  node.addEventListener("click", () => {
    const done = () => {
      node.textContent = "已复制";
      node.classList.add("is-copied");
      setTimeout(() => {
        node.textContent = addr;
        node.classList.remove("is-copied");
      }, 1200);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(done).catch(() => {});
    }
  });
}

function pillKind(text) {
  const t = String(text || "");
  if (/未登录|认证失败|未接入|未安装|阻塞/.test(t)) return "pill-red";
  if (/不可用|暂禁用|未配置|不适用/.test(t)) return "pill-gray";
  if (/未核|历史|待授权|待复核|待验证|离线|历史记录/.test(t)) return "pill-amber";
  if (/已接入|可调用|已安装|已连接|按请求核验|正在付费/.test(t)) return "pill-green";
  return "pill-gray";
}

function pill(text, kind) {
  if (text == null || text === "") return "";
  const label = sanitize(text);
  if (!label) return "";
  const cls = kind || pillKind(label);
  return `<span class="pill${cls ? " " + cls : ""}">${esc(label)}</span>`;
}

function extLink(url, label) {
  if (!url) return `<span class="sub">—</span>`;
  const text = sanitize(label || url);
  return `<a class="ext" href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>`;
}

// 侧栏原来只有一行「快照时间」，读的是 snapshot.json 的 captured_at——那不是余额，
// 是 Notion 只读的模型目录快照（模型/通道/路由），几周才动一次。余额每天在变，
// 人却拿这一行判断数据新不新，于是「11-20」看起来像采集中断。
// 现在拆成两行：上面是每天真的会动的余额核验时刻（跟着账本 verified_at 走），
// 下面单独标出目录快照并写明它只是目录，还带「几天前」。
function fmtStamp(iso) {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return null;
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(d);
  const get = (t) => (parts.find((x) => x.type === t) || {}).value || "";
  return { day: `${get("month")}-${get("day")}`, time: `${get("hour")}:${get("minute")}`, tz: "北京" };
}

function daysAgo(iso) {
  const t = Date.parse(iso || "");
  if (Number.isNaN(t)) return null;
  return Math.max(0, Math.floor((Date.now() - t) / 86400000));
}

function renderSideStamps(snap) {
  const bal = $("side-stamp");
  if (!bal) return;
  const s = fmtStamp((state.billing || {}).verified_at);
  // 只用账本 verified_at，换算成北京时间；不拿 Notion 目录快照冒充「数据更新」。
  bal.textContent = s ? `${s.day} ${s.time} ${s.tz}` : "—";
  bal.title = s ? "账本余额核验时刻（北京时间）" : "账本没有核验时间";
}

function hero(title, lead, extra) {
  return `<div>
    <h1>${esc(title)}</h1>
    <p class="lead">${lead}</p>
    ${extra || ""}
  </div>`;
}

function facts(rows) {
  const body = rows
    .filter((row) => row && row.length === 2)
    .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v || "—"}</dd>`)
    .join("");
  return `<dl class="facts facts-wide">${body}</dl>`;
}

function navBadgeCount(to) {
  // 侧栏只在「要你动手」的地方亮数字：修好了就消失，系统在自己修的不打扰。
  const ops = state.ops;
  if (to === "today") return typeof opsTodayHumanCount === "function" ? opsTodayHumanCount() : (ops && ops.counts ? ops.counts.human || 0 : 0);
  if (ops?.items && typeof opsTodayItems === "function" && ["schedule", "services"].includes(to)) {
    const sources = to === "schedule" ? ["job"] : ["service", "check"];
    return opsTodayItems().live.filter(it => sources.includes(it.source) && it.triage === "human").length;
  }
  if (to === "schedule") {
    const jobs = (state.schedule && state.schedule.jobs) || [];
    return jobs.filter((j) => !j.hidden && j.job_kind === "timer" && (j.verdict || {}).triage === "human").length;
  }
  if (to === "services") {
    return ((ops && ops.services) || []).filter((s) => (s.verdict || {}).triage === "human").length
      + ((ops && ops.checks) || []).filter((c) => c.triage === "human").length;
  }
  return 0;
}

function renderNav() {
  const el = $("nav");
  if (!el) return;
  const groups = [];
  NAV_ITEMS.forEach((item) => {
    const last = groups[groups.length - 1];
    if (last && last.title === (item.group || "")) last.items.push(item);
    else groups.push({ title: item.group || "", items: [item] });
  });
  el.innerHTML = groups.map((g) => `<div class="nav-group">${g.title ? `<div class="nav-title">${esc(g.title)}</div>` : ""}${g.items.map((item) => {
    const cur = item.pages.includes(state.page) ? " aria-current=\"page\"" : "";
    const n = navBadgeCount(item.to);
    const description = ({ today: "待处理总数，包含各分区提醒", schedule: "待处理的定时任务，已计入今天", services: "待处理的服务与机器体检，已计入今天" })[item.to] || "待处理";
    const badge = n ? `<span class="badge nav-badge" title="${description}" aria-label="${description} ${n} 项">${n}</span>` : "";
    return `<button type="button" class="nav-btn" data-nav="${item.to}"${cur}>${NAV_ICONS[item.to] || ""}<span class="label">${esc(item.label)}</span>${badge}</button>`;
  }).join("")}</div>`).join("");
}

function renderDataHealth() {
  const el = $("data-health");
  if (!el) return;
  const meta = state.meta;
  if (!meta || !meta.validation) {
    el.textContent = "数据校验状态未知";
    el.className = "tiny data-health";
    return;
  }
  const issues = meta.validation.issues || [];
  const errors = issues.filter((i) => i.level !== "warning");
  if (meta.validation.ok) {
    el.textContent = `数据校验通过 · ${(meta.files || []).length} 个文件`;
    el.className = "tiny data-health ok";
    el.title = "";
  } else {
    el.textContent = `数据校验 ${errors.length} 项错误`;
    el.className = "tiny data-health bad";
    el.title = errors.slice(0, 8).map((i) => `${i.file} ${i.field}: ${i.message}`).join("\n");
  }
}

function pageFromHash() {  const raw = (location.hash || "#/today").replace(/^#\/?/, "");
  const path = raw.split("?")[0] || "today";
  const mapped = HASH_REDIRECT[path] || path;
  const page = PAGES.includes(mapped) ? mapped : "today";
  let query = raw.includes("?") ? raw.slice(raw.indexOf("?")) : "";
  if (SKILLS_HASHES.has(path)) {
    const params = new URLSearchParams(query.startsWith("?") ? query.slice(1) : query);
    if (!params.get("s")) params.set("s", "skills");
    query = "?" + params.toString();
  }
  const next = "#/" + page + query;
  if ((HASH_REDIRECT[path] || !PAGES.includes(path) || location.hash !== next) && location.hash !== next) {
    history.replaceState(null, "", next + location.search);
  }
  return page;
}

function modelIdFromLocation() {
  const blob = `${location.hash}&${location.search}`;
  const m = /[?&]model=([^&]+)/.exec(blob);
  return m ? decodeURIComponent(m[1]) : null;
}

function formatNum(n) {
  return Number(n).toLocaleString("zh-Hans");
}

function softwareById(id) {
  return byId((state.software && state.software.items) || [], id);
}
function billingById(id) {
  return byId((state.billing && state.billing.items) || [], id);
}

function matchSoftwareForChannel(channel) {
  const name = channel && channel.name ? channel.name : "";
  const items = (state.software && state.software.items) || [];
  const rules = [
    [/即梦画布/, "jimeng-canvas"],
    [/即梦短剧/, "jimeng-novel"],
    [/^LibTV$/, "libtv-mcp"],
    [/DeepSeek/, "deepseek-harness"],
    [/Devin/, "devin"],
    [/^mflux/, "mflux"],
    [/mlx-audio/i, "mlx-audio"],
    [/MLX-Serve/, "mlx-serve"],
    [/Codex CLI/, "codex-cli"],
  ];
  for (const [re, id] of rules) {
    if (re.test(name)) return byId(items, id);
  }
  return null;
}

function billingForSoftware(sw) {
  if (!sw) return null;
  if (sw.billing_id) return billingById(sw.billing_id);
  const items = (state.billing && state.billing.items) || [];
  return items.find((b) => (b.related_software_ids || []).includes(sw.id)) || null;
}

function billingForChannel(channel) {
  const sw = matchSoftwareForChannel(channel);
  const viaSw = billingForSoftware(sw);
  if (viaSw) return viaSw;
  const name = channel && channel.name ? channel.name : "";
  if (/即梦\/火山|火山/.test(name)) return billingById("jimeng-ark-api");
  return null;
}

function quotaChip(bill) {
  if (!bill) return pill("未登记计费", "pill-gray");
  const b = bill.balance || {};
  if (b.status === "历史记录") {
    const when = b.as_of ? ` · ${bjShort(b.as_of)}` : "";
    return pill(`历史记录${when}`, "pill-amber");
  }
  if (b.status === "未核验") return pill("未核验", "pill-amber");
  if (b.status === "未登录") return pill("未登录", "pill-red");
  if (b.status === "未接入") return pill("未接入", "pill-red");
  if (b.status === "不适用") return pill("无云端额度", "pill-gray");
  return pill(b.status, "pill-gray");
}

function manageFrom(bill, sw, fallbackLabel) {
  const url = (sw && sw.manage_url) || (bill && bill.manage_url);
  const label = (sw && sw.manage_label) || (bill && bill.manage_label) || fallbackLabel;
  return extLink(url, label);
}

function routeRank(enabled) {
  const t = enabled || "";
  if (t === "按请求核验") return 0;
  if (/阻塞/.test(t)) return 1;
  if (/暂禁用/.test(t)) return 2;
  if (/未配置/.test(t)) return 3;
  return 4;
}

function capabilityRows(snap) {
  return CAP_ORDER.map((cap) => {
    const routes = (snap.routes || [])
      .filter((r) => (r.capabilities || []).includes(cap))
      .sort((a, b) => routeRank(a.enabled) - routeRank(b.enabled));
    const preferred = routes.filter((r) => r.enabled === "按请求核验");
    const shown = preferred.length ? preferred : routes.slice(0, 1);
    const others = routes.filter((r) => !shown.includes(r));
    return { cap, routes, shown, others };
  });
}

function chips(key, items, cur) {
  return items.map((x) => {
    const value = Array.isArray(x) ? x[0] : x;
    const label = Array.isArray(x) ? x[1] : x;
    return `<button type="button" class="chip" data-filter="${key}" data-value="${esc(value)}" aria-pressed="${cur === value ? "true" : "false"}">${esc(label)}</button>`;
  }).join("");
}

function filteredModels(snap) {
  const q = state.q.trim().toLowerCase();
  return snap.models.filter((m) => {
    if (state.cap !== "全部" && !(m.capabilities || []).includes(state.cap)) return false;
    if (state.bucket !== "全部" && m.bucket !== state.bucket) return false;
    if (state.source !== "全部" && m.source !== state.source) return false;
    if (!q) return true;
    const blob = [m.name, m.source, m.run_status, m.policy, m.config, m.evidence, ...(m.capabilities || [])].join(" ").toLowerCase();
    return blob.includes(q);
  });
}

function typeLabel(type) {
  if (type === "云MCP") return "云 MCP";
  if (type === "本地API") return "本机接口";
  if (type === "CLI") return "CLI";
  return "";
}

function balanceView(item) {
  const b = item.balance || {};
  if (b.status === "历史记录" && b.value != null) {
    return {
      kind: "historical",
      figure: `${formatNum(b.value)}${b.unit ? " " + b.unit : ""}`,
      tag: `历史记录 · 截至 ${bjShort(b.as_of) || "未知日期"}`,
    };
  }
  if (b.status === "未核验") {
    return {
      kind: "unverified",
      figure: "未核验",
      tag: "不是剩余额度，套餐名里的数字也不算余额",
    };
  }
  return {
    kind: "none",
    figure: b.status || "—",
    tag: b.unit ? `${b.unit}不适用或未知` : "无已核验数字",
  };
}

function closeDrawer() {
  state.drawerId = null;
  $("drawer").hidden = true;
  document.body.style.overflow = "";
  if(state.drawerReturn?.isConnected)state.drawerReturn.focus();
  state.drawerReturn=null;
}

function toast(msg) {
  const el = $("toast");
  el.hidden = false;
  el.textContent = msg;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 4200);
}
// setup.js 是独立一段脚本，复用同一个 toast，别再造一个长得不一样的提示条。
window.mmToast = toast;
// 导引里改完称呼，侧栏要立刻跟着变——不然要刷新一次才「认得自己」。
window.mmApplyIdentity = applyIdentity;

async function saveMonthlyCosts(button) {
  const items = {};
  document.querySelectorAll("[data-cost-id]").forEach((input) => {
    const id = input.dataset.costId;
    const raw = input.value.trim();
    const currency = document.querySelector(`[data-cost-currency="${id}"]`)?.value || "CNY";
    if (!raw) {
      items[id] = null;
      return;
    }
    const typed = Number(raw);
    const cycle = input.dataset.costCycle;
    const period = Number(input.dataset.costPeriod);
    const source = (input.dataset.costSource || "").trim();
    if (cycle === "yearly" && Number.isFinite(period) && period > 0 && Number.isFinite(typed)) {
      const monthly = Math.round((period / 12) * 100) / 100;
      if (Math.abs(typed - monthly) <= 0.015) {
        const row = { amount: period, currency, cycle: "yearly" };
        if (source) row.source = source;
        items[id] = row;
        return;
      }
    }
    items[id] = { amount: typed, currency, cycle: "monthly" };
  });
  const rate = Number(document.querySelector("[data-cost-rate]")?.value || 7.25);
  button.disabled = true;
  try {
    const res = await fetch("/api/costs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ usd_to_cny: rate, items }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "月费保存失败");
    state.costs = data;
    render();
    toast("月费已保存，本月消费与历史快照已更新");
  } catch (err) {
    toast(err.message || "月费保存失败");
  } finally {
    button.disabled = false;
  }
}

// 「撤销」只在确认后生效：点一下已领的圆圈，先把这一行变成「撤销？再点一次确认」，
// 5 秒内不动就自己收回。手机上 30px 的目标仍然会误触，而误触一次就悄悄擦掉
// 一条「我今天领过」的记录——这类事不该由一个圆点直接决定。
let undoArmTimer = null;

function clearUndoArm() {
  clearTimeout(undoArmTimer);
  undoArmTimer = null;
  if (state.undoArm) {
    state.undoArm = null;
    return true;
  }
  return false;
}

async function toggleClaim(id, opts) {
  const undo = !!(opts && opts.undo);
  if (undo && state.undoArm !== id) {
    state.undoArm = id;
    clearTimeout(undoArmTimer);
    render();
    focusClaim(id);
    undoArmTimer = setTimeout(() => {
      undoArmTimer = null;
      if (state.undoArm === id) {
        state.undoArm = null;
        render();
      }
    }, 5000);
    return;
  }
  clearUndoArm();
  const claims = state.claims || { items: {}, log: [] };
  const items = { ...(claims.items || {}) };
  // 重渲染会把按钮换成新节点，键盘用户的焦点会掉到 body 上：
  // 点了第 10 颗再按 Tab，等于从页首重新数一遍。记住是不是这颗有焦点。
  const hadFocus = !!(document.activeElement && document.activeElement.dataset
    && document.activeElement.dataset.claim === id);
  if (undo) items[id] = null;
  else items[id] = { at: bjIsoNow(), by: "manual", ok: true, note: "" };
  state.claims = { ...claims, items };
  render();
  if (hadFocus) focusClaim(id);
  try {
    const res = await fetch("/api/claims", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(undo ? { id, clear: true } : { id, by: "manual" }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "领取记录没写进去");
    state.claims = data;
    render();
    if (hadFocus) focusClaim(id);
  } catch (err) {
    toast(err.message || "领取记录没写进去");
    softRefresh();
  }
}

// 一组一起记：一次请求写一条 log 段，不给服务端制造 7 个并发写。
async function claimMany(ids) {
  if (!ids.length) return;
  clearUndoArm();
  const claims = state.claims || { items: {}, log: [] };
  const items = { ...(claims.items || {}) };
  const now = bjIsoNow();
  ids.forEach((id) => { items[id] = { at: now, by: "manual", ok: true, note: "" }; });
  state.claims = { ...claims, items };
  render();
  try {
    const res = await fetch("/api/claims", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids, by: "manual" }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "这一组没记上");
    state.claims = data;
    render();
    toast(`已标为领到 ${ids.length} 项`);
  } catch (err) {
    toast(err.message || "这一组没记上");
    softRefresh();
  }
}

function focusClaim(id) {
  const el = document.querySelector('[data-claim="' + id + '"]');
  if (el && el.focus) el.focus({ preventScroll: true });
}

async function queueRequest(payload) {
  const res = await fetch("/api/requests", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "申请失败");
  if (data.duplicate) {
    toast(data.message || "已有一条相同的待办，不用重复记录。");
    return;
  }
  state.requests = [data.request, ...state.requests];
  toast(data.message || "已记进总览的待办。");
  render();
}

function renderBlocked(source) {
  const view = $("view");
  if (!view) return;
  const dir = source.dir || "（未配置）";
  const reason = source.reason || "数据目录不可用";
  view.innerHTML = `
    <h1>读不到账本</h1>
    <p class="sub">这不是加载失败，是数据目录本身不在了。页面故意不显示上一次的数字——过期的额度比没有额度更容易让人付错钱。</p>
    <section class="card blocked-card">
      <div class="blocked-row"><span class="blocked-k">原因</span><span class="blocked-v">${esc(reason)}</span></div>
      <div class="blocked-row"><span class="blocked-k">数据目录</span><code class="blocked-v">${esc(dir)}</code></div>
      <div class="blocked-row"><span class="blocked-k">当前来源</span><span class="blocked-v">${source.external ? "配置的数据目录" : "仓库样例目录"}</span></div>
    </section>
    <section class="card">
      <h2>怎么恢复</h2>
      <ol class="blocked-steps">
        <li>确认数据目录已经就绪或配置正确；配好后直接刷新本页。</li>
        <li>换了盘或换了路径，就在下面的「建 / 换账本」里重新指一个目录。</li>
        <li>也可以直接改 <code>~/.config/tokenbook/config.json</code>，或用 <code>python3 server.py --data-dir /路径</code> 启动。</li>
      </ol>
      <p class="tiny">采集与账本都在配置的数据目录里，服务本身不缓存任何数字。</p>
      <div class="blocked-actions">
        <button type="button" class="btn" id="blocked-retry">重新检测</button>
        <button type="button" class="btn btn-ghost" data-nav="welcome">建 / 换账本</button>
      </div>
    </section>`;
  const retry = $("blocked-retry");
  if (retry) retry.addEventListener("click", () => location.reload());
  // 侧栏底部写着「余额核验」——没有数据时必须清掉，否则那个时间会被当成新鲜度。
  const stamp = $("side-stamp");
  if (stamp) stamp.textContent = "—";
  const catStub = $("side-catalog");
  if (catStub) catStub.textContent = "—";
  const health = $("data-health");
  if (health) {
    health.textContent = "数据目录不可用";
    health.className = "tiny data-health bad";
    health.title = dir;
  }
}

// ---------------------------------------------------------------- 设置（整页）
// 为什么不再用浮窗：账本路径要能看全、接入产品是一个 17 行的列表、
// 依赖状态要能并排看三个灯。这三件事在 300px 宽的侧栏浮窗里都做不到。
function settingsSourceLine() {
  const src = (state.meta && state.meta.data_source) || state.dataBlocked || {};
  if (!src.dir) return { tone: "muted", text: "账本位置未知" };
  if (!src.ok) return { tone: "warn", text: src.reason || "账本不可用" };
  if (src.source === "repo") return { tone: "warn", text: "正在读仓库里的示例账本，不是你的真实消费" };
  return { tone: "ok", text: "正在读本机账本" };
}

function renderSettingsPage() {
  const s = state.settings || (state.meta && state.meta.settings) || {};
  const src = settingsSourceLine();
  const raw = (state.meta && state.meta.data_source) || state.dataBlocked || {};
  const owner = raw.owner || {};
  const ownerText = owner.user
    ? `${owner.name && owner.name !== owner.user ? owner.name + "（" + owner.user + "）" : owner.user}${owner.host ? " · " + owner.host : ""}`
    : "";
  // 建库时间只写「建」；老账本补登记的那次别有用心地写成「登记」，不假装知道它是哪天建的。
  const since = raw.created_at
    ? `${String(raw.created_at).slice(0, 10)} 建`
    : (raw.registered_at ? `${String(raw.registered_at).slice(0, 10)} 登记` : "");
  return `
  <header class="overview-heading page-heading"><div>
    <div class="eyebrow">SETTINGS / 设置</div>
    <h1>产品、账本与外观</h1>
    <p class="lead">选择要同步的数据，在产品官网完成登录。采集结果保存在本机账本。</p>
  </div></header>
  <section class="set-card" id="setup-card">
    <div class="set-head"><h2>连接产品</h2></div>
    <div id="setup-page"><p class="tiny">正在读取产品目录…</p></div>
  </section>

  <section class="set-card">
    <div class="set-head"><h2>身份与外观</h2><span class="tiny">只改显示，不影响采集</span></div>
    <div class="set-fields">
      <label class="settings-field">显示名称
        <input id="settings-name" type="text" maxlength="40" autocomplete="nickname" value="${esc(s.display_name || "")}">
      </label>
      <label class="settings-field">头像字
        <input id="settings-initial" type="text" maxlength="2" spellcheck="false" value="${esc(s.avatar_initial || "")}">
      </label>
    </div>
    <div class="set-line">
      <span class="set-label">外观</span>
      <div class="me-theme is-text" role="group" aria-label="外观">
        <button type="button" class="opt" data-theme="system">跟随系统</button>
        <button type="button" class="opt" data-theme="light">浅色</button>
        <button type="button" class="opt" data-theme="dark">深色</button>
      </div>
    </div>
    <p class="tiny">头像字留空则取显示名称的第一个字。</p>
  </section>

  <section class="set-card">
    <div class="set-head"><h2>账本位置</h2><span class="set-flag ${src.tone}">${esc(src.text)}</span></div>
    <p class="tiny">一个目录就是你的数据库：账本、采集清单、自学习规则都在里面。放在仓库之外，跟代码彻底分开。</p>
    ${ownerText ? `<p class="ledger-meta"><span>归属</span><b>${esc(ownerText)}</b>${since ? `<em>${esc(since)}</em>` : ""}</p>` : ""}
    <div class="set-input-row">
      <input id="settings-dir" type="text" spellcheck="false" autocomplete="off" value="${esc(raw.display_dir || s.data_dir || (state.meta && state.meta.data_dir) || "")}" placeholder="~/Documents/tokenbook-ledger">
      <button type="button" class="btn" id="settings-save">保存</button>
    </div>
    <p class="tiny">保存后立即生效：目录不存在会当场建好，页面立刻改读新位置，不用重启。</p>
    <div id="ledger-state"></div>
    <p class="tiny" id="settings-status" hidden></p>
  </section>

  <section class="set-card" id="quick-local"></section>

  <section class="set-card" id="discover-card">
    <div class="set-head is-narrow"><h2>本机扫描 · 服务与定时任务</h2><span class="tiny">扫本机端口与系统任务，勾选后自动写配置</span></div>
    <div id="discover-page"><p class="tiny">点击下方按钮扫描本机正在跑的服务与定时任务…</p></div>
  </section>

  <section class="set-card" id="profile-transfer-card">
    <div class="set-head is-narrow"><h2>换机迁移 · 配置清单</h2><span class="tiny">零密钥 JSON，换电脑一键恢复全部监控项</span></div>
    <div id="profile-transfer-root"><p class="tiny">正在准备导入导出…</p></div>
  </section>

  <section class="set-card">
    <div class="set-head"><h2>新手导引</h2><span class="tiny">换机器、加了新产品或新服务时重走一遍</span></div>
    <div class="set-line">
      <span class="set-label">名字 → 账本 → 发现产品 → 官网登录 → 服务与任务 → 同步状态</span>
      <button type="button" class="btn btn-ghost" data-nav="welcome">打开导引</button>
    </div>
  </section>`;
}

// 数据目录坏掉时 snapshot 读不到，设置页必须还能自己把字段填上。
function hydrateSettingsPage() {
  if (state.settings || (state.meta && state.meta.settings)) {
    fillSettingsForm(state.settings || state.meta.settings);
    applyTheme();
    return;
  }
  fetch("/api/settings", { headers: { Accept: "application/json" } })
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (!data) return;
      state.settings = data;
      fillSettingsForm(data);
    })
    .catch(() => {});
  applyTheme();
}


// 导引页只给骨架，每一步的内容由 setup.js 填——它同时知道目录、依赖和探测结果。
function renderGuideShell() {
  return `
  <header class="overview-heading page-heading"><div>
    <div class="eyebrow">SETUP / 新手导引</div>
    <h1>设置个人账本与同步</h1>
    <p class="lead">本机 Token 统计无需登录。连接产品后，可按需同步额度、账单和订阅。</p>
  </div></header>
  <section class="set-card" id="quick-local"></section>
  <div id="guide-root"><p class="tiny">正在读取本机状态…</p></div>`;
}

function render() {
  // 领额度的勾选、账本的筛选都是「原地重渲染」：整页 innerHTML 换掉之后，
  // 滚动位置会归零，点第 10 行等于被弹回页首。同页重渲染记住位置，换页才回顶。
  const keepY = state.page === pageFromHash() ? window.scrollY : 0;
  state.page = pageFromHash();
  if (state.page !== "overview") state.lgSection = null;
  if (document.body) {
    if (document.body.dataset) document.body.dataset.page = state.page;
    else if (document.body.setAttribute) document.body.setAttribute("data-page", state.page);
  }
  // 标签页标题跟着页面走：开着三个窗口时，不用切回来才知道哪个是「领额度」。
  if (typeof document !== "undefined" && "title" in document) {
    document.title = (PAGE_TITLES[state.page] || "Tokenbook") + " · Tokenbook";
  }
  // 设置与导引不依赖账本。账本路径配错时 snapshot 读不到，
  // 而那时候正是最需要这两页的时候——不能跟着一起白屏。
  // 定时任务监控不依赖账本：账本目录挂了，任务该照样盯。
  if (state.page === "schedule") {
    renderNav();
    applyTheme();
    if (state.billing) renderSideStamps(state.billing);
    $("view").innerHTML = renderSchedulePage();
    if (typeof maybeOpenScheduleDeepLink === "function") maybeOpenScheduleDeepLink();
    document.dispatchEvent(new CustomEvent("mm:page", { detail: { page: state.page } }));
    return;
  }
  // 今天 / 服务：不依赖账本（账本挂了，服务照样要盯）；账本到了再补上额度待办。
  if (state.page === "today" || state.page === "services") {
    renderNav();
    applyTheme();
    if (state.billing) renderSideStamps(state.billing);
    const view = $("view");
    if (state.page === "today") view.innerHTML = typeof renderTodayPage === "function" ? renderTodayPage() : "";
    else view.innerHTML = typeof renderServicesPage === "function" ? renderServicesPage() : "";
    if (state.page === "today" && state.ops && typeof opsLoadUsage === "function") opsLoadUsage();
    closeDrawer();
    const q = (location.hash || "").includes("?") ? location.hash.slice(location.hash.indexOf("?") + 1) : "";
    const params = new URLSearchParams(q);
    const sec = params.get("s");
    const job = params.get("job");
    const target = sec ? document.getElementById("overview-" + sec) : job ? document.getElementById("svc-" + job) : null;
    if (target && typeof target.scrollIntoView === "function") target.scrollIntoView({ block: "start" });
    else if (keepY > 0) window.scrollTo(0, keepY);
    else window.scrollTo(0, 0);
    document.dispatchEvent(new CustomEvent("mm:page", { detail: { page: state.page } }));
    return;
  }
  if (state.page === "settings" || state.page === "welcome") {
    renderNav();
    applyTheme();
    // 这两页不依赖账本，但侧栏那行「账本 …」不该因此变成空白横线。
    if (state.billing) renderSideStamps(state.billing);
    const view = $("view");
    view.innerHTML = state.page === "settings" ? renderSettingsPage() : renderGuideShell();
    hydrateSettingsPage();
    document.dispatchEvent(new CustomEvent("mm:page", { detail: { page: state.page } }));
    window.scrollTo(0, 0);
    return;
  }
  if (state.dataBlocked) {
    renderNav();
    applyTheme();
    renderBlocked(state.dataBlocked);
    return;
  }
  const snap = state.snapshot;
  if (!snap || !state.software || !state.billing || !state.comparisons) return;
  try {
  renderNav();
  applyTheme();
  const view = $("view");
  const reqs = state.requests;
  // 总账走 B 方案的新页；ledger.js 没加载到（旧缓存）时退回原来那页，不白屏。
  if (state.page === "overview") {
    view.innerHTML = typeof renderLedgerPage === "function" ? renderLedgerPage() : renderOverview(snap, reqs);
    if (typeof loadLocalUsage === "function") loadLocalUsage();
    if (typeof lgRefreshConnections === 'function') lgRefreshConnections();
  }
  else if (state.page === "free") view.innerHTML = typeof renderPerksPage === "function" ? renderPerksPage() : renderFree();
  else if (state.page === "software") view.innerHTML = renderSoftware();
  else if (state.page === "models") view.innerHTML = typeof renderModelsPage === "function" ? renderModelsPage() : renderModels(snap);
  else if (state.page === "eval") view.innerHTML = typeof renderEvalPage === "function" ? renderEvalPage() : `<p class="sub">评估模块没加载（旧缓存）。强制刷新一次即可。</p>`;
  else if (state.page === "apis") view.innerHTML = renderApis(snap);
  else if (state.page === "billing") view.innerHTML = renderBilling();
  else if (state.page === "compare") view.innerHTML = renderCompare();
  else if (state.page === "skills") view.innerHTML = renderModels(snap);
  const banner = exampleBanner();
  if (banner && view) view.insertAdjacentHTML("afterbegin", banner);
  renderDataHealth();
  renderSideStamps(snap);
  const mid = modelIdFromLocation();
  if (state.page === "models" && mid && mid !== state.drawerId) openDrawer(mid);
  if (state.page !== "models" && state.page !== "schedule") closeDrawer();
  const rawHash = location.hash || "";
  const q = rawHash.includes("?") ? rawHash.slice(rawHash.indexOf("?") + 1) : "";
  const section = new URLSearchParams(q).get("s");
  let jump = section ? document.getElementById("overview-" + section) : null;
  if (state.page === "overview") {
    // 只在进入链接时展开，刷新数据时保留用户手动收起的状态和阅读位置。
    const entering = section !== state.lgSection;
    state.lgSection = section;
    if (!entering) jump = null;
    else if (["detail", "spend", "cost-history"].includes(section)) {
      const details = document.getElementById("overview-detail");
      if (details) details.open = state.lgDetailOpen = true;
    }
  }
  if (jump && typeof jump.scrollIntoView === "function") jump.scrollIntoView({ block: "start" });
  else if (keepY > 0) window.scrollTo(0, keepY);
  else window.scrollTo(0, 0);
  } catch (err) {
    console.error(err);
    toast(err.message || "界面更新失败");
  }
}

function eventEl(e) {
  const t = e.target;
  if (t && t.nodeType === 1) return t;
  return t && t.parentElement ? t.parentElement : t;
}

function bind() {
  document.body.addEventListener("click", (e) => {
    const el = eventEl(e);
    if (!el || !el.closest) return;
    const nav = el.closest("[data-nav]");
    if (nav) {
      location.hash = "#/" + nav.dataset.nav;
      return;
    }
    // 领额度的勾选：先改本地状态立刻反馈，再把事实写进 claims.json。
    // 反过来的话，每点一次都要等一个来回，勾选框会「慢半拍」。
    const claim = el.closest("[data-claim]");
    if (claim) {
      toggleClaim(claim.dataset.claim, { undo: claim.dataset.claimDone === "1" });
      return;
    }
    // 「打开签到」：服务端用 cua-driver 走完账号菜单 → 签到面板那两步，
    // 人只要点最后一颗按钮。走到哪一步、为什么没走到，都原样报出来。
    const summon = el.closest("[data-summon]");
    if (summon) {
      const id = summon.dataset.offer;
      const label = summon.textContent;
      summon.disabled = true;
      summon.textContent = "正在打开…";
      fetch("/api/claims/summon", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      })
        .then((res) => res.json().then((d) => ({ ok: res.ok, d })))
        .then(({ ok, d }) => {
          if (!ok || !d.ok) toast(d.note || d.error || "没能打开签到面板");
          else toast(`${d.app} 的${d.panel}已在前台，${d.then}`);
        })
        .catch(() => toast("没能打开签到面板"))
        .finally(() => {
          summon.disabled = false;
          summon.textContent = label;
        });
      return;
    }
    // 客户端里领的条目：网页上给不出一颗按钮，只能把人送到那个 App 前面。
    // 这不是「代领」——打开之后那颗签到仍要本人按。
    const openApp = el.closest("[data-open-app]");
    if (openApp) {
      const name = openApp.dataset.openApp;
      openApp.disabled = true;
      fetch("/api/claims/open-app", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ app: name }),
      })
        .then((res) => res.json().then((d) => ({ ok: res.ok, d })))
        .then(({ ok, d }) => {
          if (!ok) toast(d.error || "打不开这个客户端");
          else if (!d.ok) toast(d.note || `打不开 ${name}`);
          else toast(`已打开 ${name}，签到按钮在它自己的界面里`);
        })
        .catch(() => toast(`打不开 ${name}`))
        .finally(() => {
          openApp.disabled = false;
        });
      return;
    }
    // 「本组全部已领」：这个组里还有勾选框的（未领、非被动发放、没过截止日）
    // 一起记上。哪些能领这件事由行自己决定，这里只照着 DOM 收，避免两套规则走偏。
    const bulk = el.closest("[data-claim-all]");
    if (bulk) {
      const group = bulk.closest(".offer-group");
      const ids = group
        ? Array.from(group.querySelectorAll('[data-claim][data-claim-done="0"]')).map((b) => b.dataset.claim)
        : [];
      if (ids.length) claimMany(ids);
      return;
    }
    const themeBtn = el.closest(".me-theme [data-theme]");
    if (themeBtn) {
      state.theme = themeBtn.dataset.theme;
      localStorage.setItem("mm-theme", state.theme);
      applyTheme();
      return;
    }
    if (el.closest("#open-settings") || el.closest("[data-open-settings]")) {
      openSettings();
      return;
    }
    if (el.closest("#close-settings")) {
      closeSettings();
      return;
    }
    if (el.closest("#settings-save")) {
      saveSettings();
      return;
    }
    const filter = el.closest("[data-filter]");
    if (filter) {
      state[filter.dataset.filter] = filter.dataset.value;
      render();
      return;
    }
    const open = el.closest("[data-open]");
    if (open) {
      openDrawer(open.dataset.open);
      return;
    }
    if (el.closest("[data-close-drawer]")) {
      closeDrawer();
      return;
    }
    const costSaveBtn = el.closest("[data-cost-save]");
    if (costSaveBtn) {
      saveMonthlyCosts(costSaveBtn);
      return;
    }
    // 历史消费柱状图：每根柱子（含「回到本月」）换出那个月的构成。
    const costMonthBtn = el.closest("[data-cost-month]");
    if (costMonthBtn) {
      selectCostMonth(costMonthBtn.dataset.costMonth);
      return;
    }
    const skillTestBtn = el.closest("[data-skill-test]");
    if (skillTestBtn) {
      runSkillTest(skillTestBtn.dataset.skillTest, skillTestBtn.dataset.mode || "probe");
      return;
    }
    const skillTestAllBtn = el.closest("[data-skill-test-all]");
    if (skillTestAllBtn) {
      runAllReadySkillTests();
      return;
    }
    const copyBtn = el.closest("[data-copy-text]");
    if (copyBtn) {
      const text = copyBtn.dataset.copyText || "";
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(() => toast(copyBtn.dataset.copyLabel || "已复制")).catch(() => toast("复制失败"));
      } else {
        toast("当前环境不支持剪贴板 API");
      }
      return;
    }
    const req = el.closest("[data-request]");
    if (req) {
      queueRequest({
        type: req.dataset.request,
        model_id: req.dataset.model || "",
        model_name: req.dataset.name || "",
        route_id: req.dataset.route || "",
        route_name: req.dataset.routeName || "",
        note: req.dataset.request === "compare" ? "申请补一次对比，仅写入本机清单。" : "",
      }).catch((err) => toast(err.message));
    }
  });
  document.body.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const open = e.target.closest("[data-open]");
    if (open) {
      e.preventDefault();
      openDrawer(open.dataset.open);
      return;
    }
    // 键盘也能翻月份：Tab 进柱子后按回车看当月，左右键换邻月。
    const bar = e.target.closest("[data-cost-month]");
    if (bar) {
      e.preventDefault();
      selectCostMonth(bar.dataset.costMonth);
    }
  });
  document.body.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const bar = e.target.closest && e.target.closest("[data-cost-month]");
    if (!bar) return;
    e.preventDefault();
    stepCostMonth(e.key === "ArrowLeft" ? -1 : 1);
  });
  document.body.addEventListener("input", (e) => {
    if (e.target.matches("[data-search]")) {
      // data-search="1" 是旧的模型搜索（写 state.q）；带值的按字段名写，
      // 这样额度页的搜索不会和模型页串味。
      const key = e.target.dataset.search === "1" ? "q" : e.target.dataset.search;
      state[key] = e.target.value;
      clearTimeout(bind._t);
      bind._t = setTimeout(() => render(), 80);
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeSettings();
      closeDrawer();
    }
  });
  window.addEventListener("hashchange", render);
}

// 静默刷新：采集一天只跑几次，页面却只在打开时读一次数据。早上开着的标签页，
// 到晚上还停在早上的数字上——看起来像「今天没采集」，其实只是没重新读。
// 这里每 5 分钟重读一次；切回标签页时如果距上次已超过 1 分钟，也读一次。
// 不显示「更新于 xx:xx」：那行用户明确不要。也不打断正在输入或开着抽屉的人。
const REFRESH_MS = 5 * 60 * 1000;
let lastSync = 0;
let syncing = false;

function canSoftRefresh() {
  if (state.page === 'settings' || state.page === 'welcome') return false;
  // 编辑多行月费时，输入框失焦后仍可能有未保存的修改。
  if (state.page === "overview" && document.querySelector("#overview-detail[open] .cost-editor[open], .lg-cost-form[data-dirty]")) return false;
  const active = document.activeElement;
  if (active && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName)) return false;
  const drawer = $("drawer");
  if (drawer && !drawer.hidden) return false;
  return true;
}

async function softRefresh() {
  if (syncing || !canSoftRefresh()) return;
  syncing = true;
  try {
    const [snap, reqs, billing, collector, spend, costs, claims, evalPayload] = await Promise.all([
      fetch("/api/snapshot").then((r) => r.json()),
      fetch("/api/requests").then((r) => r.json()),
      fetch("/api/billing").then((r) => r.json()),
      fetch("/api/collector").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/spend").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/costs").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/claims").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/evals").then((r) => (r.ok ? r.json() : null)).catch(() => null),
    ]);
    if (!canSoftRefresh()) return;
    state.snapshot = snap;
    state.requests = reqs.requests || [];
    state.billing = billing;
    if (collector) state.collector = collector;
    if (spend) state.spend = spend;
    if (costs) state.costs = costs;
    if (claims) state.claims = claims;
    if (evalPayload) state.evals = evalPayload;
    const y = window.scrollY || 0;
    render();
    if (typeof window.scrollTo === "function") window.scrollTo(0, y);
    lastSync = Date.now();
    // 留一个可检查的痕迹：没有可见 UI，但能确认它真的刷过。
    document.documentElement.dataset.synced = new Date().toISOString();
  } catch (err) {
    // 静默失败。一次网络抖动不该把已经显示出来的账本清空。
    console.warn("静默刷新失败，保留当前数据", err);
  } finally {
    syncing = false;
  }
}

function startAutoRefresh() {
  lastSync = Date.now();
  const timer = setInterval(softRefresh, REFRESH_MS);
  if (timer && timer.unref) timer.unref(); // 在 Node 里跑测试时别把进程挂住
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && Date.now() - lastSync > 60000) softRefresh();
  });
}

async function boot() {
  applyIdentity();
  applyTheme();
  applyEndpoint();
  renderNav();
  try {
    // 先问数据目录是否可用：不可用就不去拉账本，免得把 503 的 body 当成数据渲染。
    const [meta, schedule] = await Promise.all([
      fetch("/api/meta").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/schedule").then((r) => (r.ok ? r.json() : null)).catch(() => null),
    ]);
    state.meta = meta;
    state.schedule = schedule;
    if (meta && meta.settings) {
      state.settings = meta.settings;
      applyIdentity(meta.settings);
    }
    const source = meta && meta.data_source;
    if (source && !source.ok) {
      state.dataBlocked = source;
      state.snapshot = null;
      render();
      return;
    }
    const [snap, reqs, software, billing, comparisons, canonical, collector, spend, costs, skills, claims, evalPayload] = await Promise.all([
      fetch("/api/snapshot").then((r) => r.json()),
      fetch("/api/requests").then((r) => r.json()),
      fetch("/api/software").then((r) => r.json()),
      fetch("/api/billing").then((r) => r.json()),
      fetch("/api/comparisons").then((r) => r.json()),
      fetch("/api/canonical").then((r) => {if(!r.ok)throw new Error("canonical unavailable");return r.json();}),
      fetch("/api/collector").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/spend").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/costs").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/skills").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/claims").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/evals").then((r) => (r.ok ? r.json() : null)).catch(() => null),
    ]);
    state.snapshot = snap;
    state.requests = reqs.requests || [];
    state.software = software;
    state.billing = billing;
    state.comparisons = comparisons;
    state.canonical = canonical;
    state.collector = collector;
    state.spend = spend;
    state.costs = costs;
    state.skills = skills;
    state.claims = claims;
    if (evalPayload) state.evals = evalPayload;
    const params = new URLSearchParams(location.hash.split("?")[1] || location.search);
    if (params.get("theme")) {
      state.theme = params.get("theme");
      applyTheme();
    }
    if (modelIdFromLocation() && !location.hash.includes("models")) {
      history.replaceState(null, "", "#/models" + (location.hash.includes("?") ? location.hash.slice(location.hash.indexOf("?")) : location.search));
    }
    if (!location.hash && !location.search && state.meta?.data_source?.source === 'repo') {
      history.replaceState(null, '', '#/welcome');
    }
    render();
    startAutoRefresh();
  } catch (err) {
    $("view").innerHTML = `<p class="sub">无法读取快照。请确认已用 python3 server.py 启动，而不是直接打开 HTML。</p>`;
    console.error(err);
  }
}

