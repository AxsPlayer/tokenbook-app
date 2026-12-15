// 任务页（B 方案）的上半屏：结论横幅 → 事故卡 → 项目热力条。
//
// 下半屏的任务清单沿用 schedule.js（分组、仓库标签、抽屉、第三方/已停用折叠都已经
// 打磨过），这里只给每行补一列「立即跑 / 重启」。
//
// 后端给的字段：
//   job.state         crashloop / failing / failed / overdue / running / ok …
//   job.actions       允许的行内操作：run / restart / free_port（后端按任务判过）
//   job.diagnose      仅 crashloop：{port, holder:{pid,command}, same_program, own}
//   job.reason        仅 crashloop：日志里最后一条错误
//   job.stats.spark   24 格，每格 {n, fail}，最右一格是当前小时
/* global state, esc, formatNum, schTime, schLocalTime, schTzDiffers, schAgo,
   schProjectMeta, schJobProject, schFailurePanel, render, mmToast */

// 「逾期没跑」和「正在失败」不是一回事：前者是计划时点过了没跑（多半在睡觉），
// 后者是跑了但挂了。原来混在一句「N 个在失败」里，用户看到的是三件没毛病的事。
const TK_FAIL = ["crashloop", "fail", "failed", "failing"];
const TK_LATE = ["overdue"];

function tkFailing(job) { return TK_FAIL.includes(job.state); }
function tkLate(job) { return TK_LATE.includes(job.state); }
function tkBad(job) { return tkFailing(job) || tkLate(job); }

// 循环的「多少」要按证据说：有失败退出就说失败次数，只有被反复杀掉就说换了几次。
// 一张卡上写「24 小时 0 次」是最糟的——明明一分钟换一个进程。
function tkLoopCount(stats) {
  const s = stats || {};
  if (s.fails_24h) return `24 小时 ${formatNum(s.fails_24h)} 次`;
  if (s.churn_10m) return `十分钟被换 ${formatNum(s.churn_10m)} 次`;
  return "";
}

function tkNextJob(jobs) {
  return jobs
    .filter((j) => j.job_kind === "timer" && !j.hidden && j.schedule && j.schedule.next_at)
    .sort((a, b) => String(a.schedule.next_at).localeCompare(String(b.schedule.next_at)))[0] || null;
}

// ---------------------------------------------------------------- 结论
function tkHeadline(data) {
  const jobs = (data.jobs || []).filter((j) => !j.hidden);
  const mine = jobs.filter((j) => schJobProject(j) !== "vendor");
  const loops = mine.filter((j) => j.state === "crashloop");
  const fails = mine.filter(tkFailing);
  const late = mine.filter(tkLate);
  const n = (data.summary && data.summary.jobs) || mine.length;
  const badJobs = [...fails, ...late];
  if (loops.length) return { bad: true, h1: `${n} 个定时，${loops.length} 个在崩溃循环`, loops, fails, late, badJobs };
  if (fails.length) return { bad: true, h1: `${n} 个定时，${fails.length} 个在失败`, loops, fails, late, badJobs };
  if (late.length) return { bad: true, h1: `${n} 个定时，${late.length} 个逾期没跑`, loops, fails, late, badJobs };
  return { bad: false, h1: `${n} 个定时，全部正常`, loops, fails, late, badJobs };
}

function tkHealth(data, head) {
  const s = data.summary || {};
  const failures = data.failures || [];
  const healed = failures.filter((f) => f.recovered).length;
  const next = tkNextJob(data.jobs || []);
  const tz = schTzDiffers(data);
  const nextText = next
    ? `下一次触发：${esc(next.name)}，北京 ${esc(next.schedule.next_label)}${tz && next.schedule.next_local_label ? `（本机 ${esc(next.schedule.next_local_label)}）` : ""}。`
    : "";
  let title, body;
  if (head.loops.length) {
    const j = head.loops[0];
    title = head.loops.length > 1 ? `${head.loops.length} 个服务在崩溃循环` : `${j.name} 在崩溃循环`;
    body = `起来就退出，${esc(tkLoopCount(j.stats))}。原因和处理办法在下面。`;
  } else if (head.fails.length) {
    title = `${head.fails.length} 个任务正在失败`;
    body = `${head.fails.map((j) => esc(j.name)).slice(0, 3).join("、")}${head.fails.length > 3 ? " 等" : ""}。点下面的失败记录看原因。`;
  } else if (head.late.length) {
    title = `${head.late.length} 个任务逾期没跑`;
    body = `${head.late.map((j) => esc(j.name)).slice(0, 3).join("、")}${head.late.length > 3 ? " 等" : ""} —— 计划时点过了没跑，多半是那会儿机器在睡。跑过之后会自动消掉。`;
  } else {
    title = "没有正在失败的任务";
    body = (failures.length ? `近 24 小时 ${failures.length} 个任务失败过，${healed === failures.length ? "都已经恢复" : `${healed} 个已恢复`}。` : "近 24 小时没有失败。") + nextText;
  }
  const failing = s.failing_jobs || 0;
  return `<section class="tk-health${head.bad ? " is-bad" : ""}">
    <div class="tk-ring" aria-hidden="true">${head.bad ? "!" : "✓"}</div>
    <div>
      <h2>${title}</h2>
      <p>${body}</p>
    </div>
    <div class="tk-stats">
      <div><b class="num">${formatNum(s.runs_24h || 0)}</b><span>24h 执行</span></div>
      <div><b class="num${failing ? " is-red" : ""}">${failing}</b><span>正在失败</span></div>
      <div><b class="num">${next ? esc(String(next.schedule.next_label).slice(-5)) : "—"}</b><span>下次触发</span>${next && tz && next.schedule.next_local_label ? `<small>本机 ${esc(String(next.schedule.next_local_label).slice(-5))}</small>` : ""}</div>
    </div>
  </section>`;
}

// ---------------------------------------------------------------- 事故卡
function tkIncident(job) {
  const st = job.stats || {};
  const dg = job.diagnose || {};
  const holder = dg.holder;
  let fix = "";
  if (holder && dg.same_program && !dg.own) {
    fix = `${dg.port} 端口被 <code>pid ${holder.pid}</code> 占着，跑的是同一个程序（多半是终端里手动起的一份）。停掉它，launchd 会立刻接管。`;
  } else if (holder && !dg.same_program && !dg.own) {
    fix = `${dg.port} 端口被别的程序占着：<code>pid ${holder.pid}</code> <code>${esc(String(holder.command || "").slice(0, 80))}</code>。不是这个服务自己，不替你停，换端口或手动处理。`;
  } else if (dg.port && !holder) {
    fix = `${dg.port} 端口现在是空的，launchd 下一轮（约 10 秒）会再拉一次。还在循环就看日志。`;
  } else {
    fix = "看日志里最后几行，多半是配置或依赖缺失。修好之后点「重启」。";
  }
  const acts = job.actions || [];
  const canFree = acts.includes("free_port") && holder && dg.same_program && !dg.own;
  return `<section class="tk-incident">
    <div class="tk-incident-h">
      <span class="tk-pill is-red">崩溃循环</span>
      <h3>${esc(job.name)} · 起来就退，${esc(tkLoopCount(st))}</h3>
      <span class="tk-since">${st.last_at ? `最近 ${esc(schTime(st.last_at))} · ${esc(schAgo(st.last_at))}` : ""}</span>
    </div>
    <div class="tk-incident-b">
      <div>
        <div class="tk-reason"><small>日志里最后一条错误${job.err_path ? ` · ${esc(String(job.err_path).split("/").slice(-2).join("/"))}` : ""}</small>${esc(job.reason || "日志里没找到明确的错误行")}</div>
        <p class="tk-fix">${fix}</p>
      </div>
      <div class="tk-acts">
        ${canFree ? `<button type="button" class="tk-btn is-primary" data-tk-act="free_port" data-tk-id="${esc(job.id)}">停掉占用进程</button>` : ""}
        ${acts.includes("restart") ? `<button type="button" class="tk-btn${canFree ? "" : " is-primary"}" data-tk-act="restart" data-tk-id="${esc(job.id)}">重启服务</button>` : ""}
        <button type="button" class="tk-btn" data-sched-open="${esc(job.id)}">看完整日志</button>
      </div>
    </div>
  </section>`;
}

// ---------------------------------------------------------------- 项目热力条
function tkHeat(data) {
  const jobs = (data.jobs || []).filter((j) => !j.hidden && schJobProject(j) !== "vendor");
  const meta = schProjectMeta(data).filter((p) => p.key !== "vendor");
  const known = new Set(meta.map((p) => p.key));
  const groups = meta.map((p) => ({ key: p.key, label: p.label, members: jobs.filter((j) => schJobProject(j) === p.key) }));
  const rest = jobs.filter((j) => !known.has(schJobProject(j)));
  if (rest.length) groups.push({ key: "other", label: "其他", members: rest });
  const rows = groups.filter((g) => g.members.length).map((g) => {
    const cells = Array.from({ length: 24 }, () => ({ n: 0, fail: 0 }));
    // 常驻服务的 spark 是「退出了几次」，混进来会把崩溃循环画成一片深绿。
    // 只累计定时任务的执行；服务的失败单独叠红。
    for (const j of g.members) {
      const sp = (j.stats && j.stats.spark) || [];
      sp.slice(-24).forEach((c, i) => {
        const k = i + (24 - Math.min(24, sp.length));
        if (j.job_kind !== "service") cells[k].n += c.n || 0;
        cells[k].fail += c.fail || 0;
      });
    }
    const max = Math.max(1, ...cells.map((c) => c.n));
    const loop = g.members.some((j) => j.state === "crashloop");
    const bad = g.members.some(tkBad);
    const failed = cells.some((c) => c.fail);
    const runs = g.members.filter((j) => j.job_kind !== "service").reduce((a, j) => a + ((j.stats && j.stats.runs_24h) || 0), 0);
    const fails = g.members.reduce((a, j) => a + ((j.stats && j.stats.fails_24h) || 0), 0);
    const now = new Date();
    const heat = cells.map((c, i) => {
      const hourAgo = 23 - i;
      const label = new Date(now.getTime() - hourAgo * 3600e3);
      const hh = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", hour: "2-digit", hour12: false }).format(label);
      const tip = `北京 ${hh}:00 · 执行 ${c.n} 次${c.fail ? ` · 失败 ${c.fail} 次` : ""}`;
      // 只有「现在还在坏」的项目才画正红；已经恢复的，历史失败画淡红，看得到但不吓人
      if (c.fail) return `<i class="f${bad ? "" : " healed"}" title="${tip}${bad ? "" : "（已恢复）"}"></i>`;
      const lv = c.n === 0 ? 0 : Math.min(3, 1 + Math.floor((c.n / max) * 2.99));
      return `<i class="${lv ? `l${lv}` : ""}" title="${tip}"></i>`;
    }).join("");
    const failing = g.members.filter(tkFailing).length;
    const late = g.members.filter(tkLate).length;
    const sub = `${g.members.length} 个任务${loop ? " · 有服务在崩溃循环" : failing ? ` · ${failing} 个在失败` : late ? ` · ${late} 个逾期没跑` : failed ? " · 失败已恢复" : ""}`;
    return `<div class="tk-proj">
      <div class="tk-proj-name"><b><span class="tk-dot${bad ? " is-red" : failed ? " is-amber" : ""}"></span>${esc(g.label)}</b><span>${esc(sub)}</span></div>
      <div class="tk-heat">${heat}</div>
      <div class="tk-proj-stat">${bad && fails ? `<b class="num">${formatNum(fails)} 次</b>失败` : `<b class="num">${formatNum(runs)} 次</b>24h 执行`}</div>
    </div>`;
  }).join("");
  // 横轴：北京时间整点，等分 7 个刻度，最右是「现在」
  const ticks = [];
  for (let k = 0; k < 7; k++) {
    const hoursAgo = Math.round(23 - (k * 23) / 6);
    const t = new Date(Date.now() - hoursAgo * 3600e3);
    ticks.push(k === 6 ? "现在" : new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", hour: "2-digit", hour12: false }).format(t) + ":00");
  }
  return `<section class="lg-card">
    <div class="lg-card-h"><div><h2>各项目近 24 小时</h2><span class="lg-meta">每格 1 小时（北京时间）· 越深跑得越多 · 红格有失败，淡红是已恢复</span></div></div>
    ${rows}
    <div class="tk-axis"><span></span><div>${ticks.map((t) => `<span>${t}</span>`).join("")}</div><span></span></div>
  </section>`;
}

// ---------------------------------------------------------------- 行内操作
function tkActButtons(job) {
  const acts = (job.actions || []).filter((a) => a !== "free_port");
  if (!acts.length) return "";
  const label = { run: "立即跑", restart: "重启" };
  return acts.map((a) => `<button type="button" class="tk-btn" data-tk-act="${a}" data-tk-id="${esc(job.id)}">${label[a]}</button>`).join("");
}

async function tkRunAction(btn) {
  const id = btn.getAttribute("data-tk-id");
  const act = btn.getAttribute("data-tk-act");
  const job = ((state.schedule && state.schedule.jobs) || []).find((j) => j.id === id) || {};
  if (act === "free_port") {
    const pid = job.diagnose && job.diagnose.holder && job.diagnose.holder.pid;
    if (!window.confirm(`停掉占着端口的 pid ${pid}？\n\n它跑的是同一个程序的另一份，停掉后由 launchd 托管的那份接手。`)) return;
  } else if (act === "restart") {
    if (!window.confirm(`重启「${job.name || id}」？正在处理的请求会被打断。`)) return;
  }
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = act === "run" ? "触发中…" : "处理中…";
  try {
    const res = await fetch("/api/schedule/action", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, action: act }),
    });
    const body = await res.json().catch(() => ({}));
    const msg = body.message || body.error || (res.ok ? "已完成" : "失败了");
    if (typeof window.mmToast === "function") window.mmToast(msg);
    else window.alert(msg);
    // 给 launchd 一点时间，再拉一次清单
    setTimeout(async () => {
      try {
        const r = await fetch("/api/schedule", { cache: "no-store" });
        if (r.ok) { state.schedule = await r.json(); if (typeof render === "function") render(); }
      } catch (e) { /* 下一轮轮询会补上 */ }
    }, act === "run" ? 2500 : 4000);
  } catch (e) {
    if (typeof window.mmToast === "function") window.mmToast("请求没发出去：" + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

document.addEventListener("click", (ev) => {
  const btn = ev.target.closest && ev.target.closest("[data-tk-act]");
  if (!btn) return;
  // 行本身是个按钮（点开抽屉），行内操作不能冒泡上去
  ev.preventDefault();
  ev.stopPropagation();
  tkRunAction(btn);
}, true);

// ---------------------------------------------------------------- 上半屏入口
function tkTopHalf(data) {
  const head = tkHeadline(data);
  const tz = schTzDiffers(data);
  const nowBj = schTime(new Date().toISOString());
  const stamp = `北京 ${esc(nowBj)}${tz ? ` · 本机 ${esc(schLocalTime(new Date().toISOString()))}` : ""}`;
  // 事故卡之外的失败（定时任务失败、已恢复的）仍然交给原来的失败面板，
  // 它已经按任务合并、带原因、标了已恢复。全部恢复时收进一行，不占半屏。
  const failures = data.failures || [];
  const others = failures.filter((f) => f.state !== "crashloop");
  const allHealed = others.length && others.every((f) => f.recovered);
  const failPanel = !others.length ? ""
    : allHealed && !state.tkShowHealed
      ? `<button type="button" class="tk-fold tk-fold-btn" data-tk-healed="1"><span>近 24 小时 ${others.length} 个任务失败过，都已恢复</span><span>查看原因 →</span></button>`
      : schFailurePanel({ ...data, failures: others });
  return `
  <header class="lg-head">
    <div>
      <div class="lg-eyebrow">任务</div>
      <h1>${head.bad ? head.h1.replace(/(\d+ 个在[^，]+)$/, "<em>$1</em>") : esc(head.h1)}</h1>
      <p class="lg-lead">先看有没有东西在坏，再看哪个项目、几点出的事。</p>
    </div>
    <div class="lg-stamp"><span class="lg-live"></span>${stamp}</div>
  </header>
  ${tkHealth(data, head)}
  ${head.loops.map(tkIncident).join("")}
  ${failPanel}
  ${tkHeat(data)}`;
}

document.addEventListener("click", (ev) => {
  const b = ev.target.closest && ev.target.closest("[data-tk-healed]");
  if (!b) return;
  state.tkShowHealed = true;
  if (typeof render === "function") render();
});

// 任务行从 <button> 改成 div[role=button]（按钮里不能再嵌「立即跑」）。
// 键盘可达性补回来：聚焦后回车 / 空格打开抽屉，跟原来的按钮一样。
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Enter" && ev.key !== " ") return;
  const row = ev.target && ev.target.classList && ev.target.classList.contains("sc-row") ? ev.target : null;
  if (!row) return;
  ev.preventDefault();
  row.click();
});
