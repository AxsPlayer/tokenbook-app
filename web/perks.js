// 福利页（B 方案）。
//
// 一屏回答「今天要去点哪几下」：
//   1. 结论标题：今天还有几项要领、折算多少钱
//   2. 待领清单：只列现在能领、还没领的，按节奏分组，一行一项、一个主按钮
//   3. 不用管的：自动发放 / 已领 / 已过期，收成一行一行的灰条，不跟待领抢眼
//
// 交互全部复用 app.js 里的委托事件（data-claim / data-claim-all / data-summon /
// data-open-app），这里只换外观。口径函数（claimOf / offerNextReset / OFFER_CADENCE）
// 仍在 operate.js，算钱、翻篇只有一处实现。
/* global state, esc, formatNum, OFFERS, OFFER_CADENCE, claimOf, offerNextReset, hoursUntil,
   bjShift, pad2 */

function pkYuan(n) {
  const v = Math.round(n * 100) / 100;
  const i = Math.floor(v);
  const f = Math.round((v - i) * 100);
  return formatNum(i) + (f ? "." + String(f).padStart(2, "0") : "");
}

function pkAction(o) {
  if (o.app && o.mode !== "passive") {
    return o.summon
      ? `<button type="button" class="pk-go is-primary" data-summon="${esc(o.summon)}" data-offer="${esc(o.id)}" title="替你走完前面几步，把${esc(o.app)}的签到面板推到前台">打开签到</button>`
      : `<button type="button" class="pk-go is-primary" data-open-app="${esc(o.app)}" title="在 ${esc(o.app)} 客户端里领，网页上点不到">打开客户端</button>`;
  }
  return `<a class="pk-go${o.mode === "passive" ? "" : " is-primary"}" href="${esc(o.url)}" target="_blank" rel="noopener noreferrer">${o.mode === "passive" ? "看额度" : "去领"}</a>`;
}

function pkCheck(o, c) {
  const arm = state.undoArm === o.id;
  return `<button type="button" class="pk-check${c.done ? " is-done" : ""}${arm ? " is-confirm" : ""}" data-claim="${esc(o.id)}" data-claim-done="${c.done ? "1" : "0"}" aria-pressed="${c.done ? "true" : "false"}" aria-label="${arm ? "确认撤销" : c.done ? "撤销" : "标记已领"}">${arm ? "?" : c.done ? "✓" : ""}</button>`;
}

// 一项待领：勾选框 · 厂商 + 送什么 · 门槛 · 值多少 · 去领
function pkRow(o) {
  const c = claimOf(o);
  const reqs = (o.reqs || []).slice(0, 3).map((r) => `<span>${esc(r)}</span>`).join("");
  const tags = [
    o.mode === "auto" ? `<em class="pk-tag is-auto">自动签到</em>` : "",
    o.api ? `<em class="pk-tag is-api">可当 API</em>` : "",
    o.deadline ? `<em class="pk-tag is-due">到 ${esc(String(o.deadline).slice(5))}</em>` : "",
  ].join("");
  return `<li class="pk-row">
    ${pkCheck(o, c)}
    <div class="pk-main">
      <div class="pk-title"><b>${esc(o.vendor)}</b><span>${esc(o.title)}</span>${tags}</div>
      <div class="pk-reqs">${reqs}<span class="pk-verify">${esc(o.verify || "")} 核实</span></div>
    </div>
    <div class="pk-worth num${o.worth == null ? " is-none" : ""}" title="${esc(o.basis || "")}">${o.worth != null ? `≈¥${pkYuan(o.worth)}` : "不折现"}</div>
    ${pkAction(o)}
  </li>`;
}

// 领取时间统一按北京时间显示。历史记录里既有 +08:00（服务端写的），
// 也有 Z（前端乐观更新写的 UTC）——直接切字符串会把后者显示早 8 小时。
function pkWhen(at) {
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return String(at || "").slice(5, 16).replace("T", " ");
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(d);
  const g = (t) => (parts.find((x) => x.type === t) || {}).value || "";
  return `${g("month")}-${g("day")} ${g("hour")}:${g("minute")}`;
}

// 不用管的：自动发放、已领、已过期——一行一条，灰的
function pkQuietRow(o, kind) {
  const c = claimOf(o);
  const when = kind === "done"
    ? `${c.rec && c.rec.by === "auto" ? "已自动领到" : "已领"} ${c.rec ? esc(pkWhen(c.rec.at)) : ""}`
    : kind === "expired" ? `已过期（到 ${esc(String(o.deadline).slice(5))}）` : "登录即发放";
  const lead = kind === "done" ? pkCheck(o, c) : `<span class="pk-check is-static" aria-hidden="true">·</span>`;
  return `<li class="pk-quiet-row${kind === "expired" ? " is-expired" : ""}">
    ${lead}
    <span class="pk-q-name"><b>${esc(o.vendor)}</b>${esc(o.title)}</span>
    <span class="pk-q-when">${when}</span>
    ${kind === "expired" ? "" : pkAction(o)}
  </li>`;
}

// 给「今天」页用的摘要：今天还有几项要领、折算多少钱。口径与福利页标题完全一致。
function pkPendingSummary() {
  const all = (typeof OFFERS !== "undefined" ? OFFERS : []);
  const now = new Date();
  const todayKey = (() => { const x = bjShift(now); return `${x.getUTCFullYear()}-${pad2(x.getUTCMonth() + 1)}-${pad2(x.getUTCDate())}`; })();
  const pending = all.filter((o) => o.mode !== "passive" && !(o.deadline && String(o.deadline) < todayKey) && !claimOf(o).done);
  const worth = pending.filter((o) => o.worth != null).reduce((s, o) => s + Number(o.worth), 0);
  return { count: pending.length, worth };
}

function renderPerksPage() {
  const all = (typeof OFFERS !== "undefined" ? OFFERS : []).slice();
  const now = new Date();
  const todayKey = (() => { const x = bjShift(now); return `${x.getUTCFullYear()}-${pad2(x.getUTCMonth() + 1)}-${pad2(x.getUTCDate())}`; })();
  const expired = (o) => !!o.deadline && String(o.deadline) < todayKey;
  const actionable = all.filter((o) => o.mode !== "passive" && !expired(o));
  const pending = actionable.filter((o) => !claimOf(o).done);
  const done = actionable.filter((o) => claimOf(o).done);
  const passive = all.filter((o) => o.mode === "passive" && !expired(o));
  const gone = all.filter(expired);

  const worth = pending.filter((o) => o.worth != null).reduce((s, o) => s + Number(o.worth), 0);
  const byCad = {};
  for (const o of pending) if (o.worth != null) byCad[o.cadence || "daily"] = (byCad[o.cadence || "daily"] || 0) + Number(o.worth);
  const resetAt = Math.min(...actionable.map((o) => offerNextReset(o, now)).filter((v) => v != null && v > +now));
  const resetTxt = Number.isFinite(resetAt) ? hoursUntil(resetAt, now) : null;
  const appCount = pending.filter((o) => o.app && o.mode !== "auto").length;

  const h1 = pending.length
    ? `今天还有 ${pending.length} 项要领，<em>≈¥${pkYuan(worth)}</em>`
    : "今天的都领完了";

  // 分组：只放待领。每组有自己的「一起标为已领」
  const order = ["daily", "weekly", "monthly", "once", "always"];
  const groups = order.map((k) => {
    const list = pending.filter((o) => (o.cadence || "daily") === k);
    if (!list.length) return "";
    const sum = list.filter((o) => o.worth != null).reduce((s, o) => s + Number(o.worth), 0);
    const bulk = list.length > 1
      ? `<button type="button" class="pk-bulk" data-claim-all="${esc(k)}">这 ${list.length} 项都领了</button>` : "";
    return `<section class="lg-card pk-group offer-group">
      <div class="lg-card-h">
        <div><h2>${esc(OFFER_CADENCE[k].label)}</h2><span class="lg-meta">${list.length} 项待领${sum > 0 ? ` · 折算 ≈¥${pkYuan(sum)}` : ""}</span></div>
        ${bulk}
      </div>
      <ul class="pk-list">${list.map(pkRow).join("")}</ul>
    </section>`;
  }).join("");

  const quiet = [
    ...done.map((o) => pkQuietRow(o, "done")),
    ...passive.map((o) => pkQuietRow(o, "passive")),
    ...gone.map((o) => pkQuietRow(o, "expired")),
  ];
  const quietBox = quiet.length ? `
    <details class="lg-detail pk-quiet"${state.pkQuietOpen ? " open" : ""} id="pk-quiet">
      <summary><span>不用你动手的 ${quiet.length} 项</span><em>${[done.length ? `已领 ${done.length}` : "", passive.length ? `自动发放 ${passive.length}` : "", gone.length ? `已过期 ${gone.length}` : ""].filter(Boolean).join(" · ")}</em></summary>
      <ul class="pk-quiet-list">${quiet.join("")}</ul>
    </details>` : "";

  const split = ["daily", "weekly", "monthly", "once"].filter((k) => byCad[k] > 0)
    .map((k) => `<div><b class="num">≈¥${pkYuan(byCad[k])}</b><span>${esc(OFFER_CADENCE[k].label)}</span></div>`).join("");

  return `<div class="lg-page pk-page">
    <header class="lg-head">
      <div>
        <div class="lg-eyebrow">福利</div>
        <h1>${h1}</h1>
        <p class="lg-lead">厂商送的额度散在十几个后台里。这里只收用得上的：今天去点哪几下、值多少、门槛是什么。</p>
      </div>
      <div class="lg-stamp"><span class="lg-live"></span>${resetTxt ? `下次翻篇 ${esc(resetTxt)}` : "收录 " + all.length + " 条"}</div>
    </header>

    <section class="tk-health pk-summary${pending.length ? "" : " is-calm"}">
      <div class="pk-sum-main">
        <span class="lg-meta">今天还能领</span>
        <div class="pk-total num free-total">≈¥${pkYuan(worth)}</div>
      </div>
      ${split ? `<div class="pk-split free-split">${split}</div>` : ""}
      <div class="tk-stats">
        <div><b class="num">${pending.length}</b><span>待领</span></div>
        <div><b class="num">${appCount}</b><span>要开客户端</span></div>
        <div><b class="num">${done.length}</b><span>本期已领</span></div>
      </div>
    </section>

    ${pending.length ? groups : `<div class="lg-calm"><span class="lg-calm-dot"></span><b>今天的都领完了</b><span>下一个翻篇${resetTxt ? ` ${esc(resetTxt)}` : "在明天"}，不用再管。</span></div>`}
    ${quietBox}
    <p class="pk-foot">只给能说清单价的折现：只限产品内使用的积分不折成人民币。核实日是从厂商官方页读到的日期；过了厂商写的截止日就不再计入待领。</p>
  </div>`;
}

document.addEventListener("toggle", (ev) => {
  if (ev.target && ev.target.id === "pk-quiet") state.pkQuietOpen = ev.target.open;
}, true);
