// 模型评估台（CodeBuddy CLI 多模型实测 × 积分性价比 × 四维能力矩阵）。
//
// 回答一个核心决策问题：在 CodeBuddy 积分池里，20 个模型价格差 20 倍，
// 不同任务到底该用哪个最准、哪个性价比最高、哪个免费能兜底？
//
// 三条硬规矩：
//   1. 只认机器能复核的客观判分（单元测试 / JSON+原文引证 / 字数+禁套话）。
//   2. 报错与超时单列可用性，不污染正确率分母。
//   3. 样本不够就不排榜，只标「样本不足」。
/* global state, esc, show, fmtMs, toast */

const EV_PRESETS = {
  balanced5: ["codebuddy:hy4flash-free", "codebuddy:glm-5.3-flash", "codebuddy:deepseek-v4.1-flash", "codebuddy:minimax-m4", "codebuddy:deepseek-v4-pro"],
  budget4: ["codebuddy:hy4flash-free", "codebuddy:glm-5.3-flash", "codebuddy:space-bunny", "codebuddy:deepseek-v4.1-flash"],
  flagship4: ["codebuddy:minimax-m4", "codebuddy:deepseek-v4-pro", "codebuddy:glm-5.4", "codebuddy:kimi-k3.1-pro"],
};

const EV_DIM_ORDER = ["ui-aesthetic", "writing-taste", "code-debug", "logic-hard", "invest-deep", "product-arch"];

function evOrderSuites(suites) {
  const rank = (id) => {
    const idx = EV_DIM_ORDER.indexOf(id);
    return idx < 0 ? 99 : idx;
  };
  return [...(suites || [])].sort((a, b) => rank(a.id) - rank(b.id));
}

function evAttr(s) {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function evPct(x) {
  return x === null || x === undefined ? "—" : `${Math.round(x * 100)}%`;
}

function evCredits(x) {
  if (x === null || x === undefined) return "—";
  if (x === 0) return "0";
  return x < 0.01 ? x.toFixed(3) : x < 10 ? x.toFixed(2) : x.toFixed(1);
}

function evTargetMap(payload) {
  const map = {};
  for (const t of (payload && payload.targets) || []) map[t.id] = t;
  return map;
}

function evSuiteMap(payload) {
  const map = {};
  for (const s of (payload && payload.suites) || []) map[s.id] = s;
  return map;
}

function evCalls(sel, payload) {
  let calls = 0;
  for (const s of (payload && payload.suites) || []) {
    if (!sel.suites.includes(s.id)) continue;
    calls += s.tasks.length * (sel.repeat || 1) * sel.targets.length;
  }
  return calls;
}

function evEstCredits(sel, payload) {
  const tmap = evTargetMap(payload);
  let taskCount = 0;
  for (const s of (payload && payload.suites) || []) {
    if (sel.suites.includes(s.id)) taskCount += s.tasks.length;
  }
  const perTarget = taskCount * (sel.repeat || 1);
  let total = 0;
  let known = false;
  for (const tid of sel.targets) {
    const t = tmap[tid];
    if (t && typeof t.credits_rate === "number") {
      // 经验系数：单次短题 CLI 调用约 1.4x 基准倍率积分
      total += perTarget * t.credits_rate * 1.4;
      known = true;
    }
  }
  return known ? total : null;
}

function evSelection(payload) {
  if (!state.evSel) {
    const ready = ((payload && payload.targets) || []).filter((t) => t.key_ready && t.bin_ready && !t.quota_paused);
    const readyIds = new Set(ready.map((t) => t.id));
    let picked = EV_PRESETS.balanced5.filter((id) => readyIds.has(id));
    if (!picked.length) picked = ready.slice(0, 4).map((t) => t.id);
    state.evSel = {
      targets: picked,
      suites: ((payload && payload.suites) || []).map((s) => s.id),
      repeat: 1,
    };
  }
  return state.evSel;
}

function evRunStamp(runId) {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(String(runId || ""));
  return m ? `${m[2]}-${m[3]} ${m[4]}:${m[5]}` : String(runId || "");
}

function evStatusText(run) {
  if (!run) return "尚未运行";
  if (run.status === "running") return `正在跑 ${run.done} / ${run.total}`;
  if (run.status === "interrupted") return `上次跑到 ${run.done} / ${run.total} 中断`;
  if (run.status === "error") return "上次运行出错";
  return run.finished_at ? `跑完于 ${String(run.finished_at).slice(5, 16).replace("T", " ")}` : "已跑完";
}

function evModelTitle(r, tmap) {
  const t = tmap[r.target] || {};
  return t.name || r.model || r.target;
}

function evScoreTone(acc) {
  if (acc === null || acc === undefined) return "is-na";
  if (acc >= 0.88) return "is-hi";
  if (acc >= 0.65) return "is-mid";
  return "is-lo";
}

// ── 1. 顶部状态与四维决策卡 ─────────────────────────────────────────────
function evDecisionSection(payload, run, rows) {
  const tmap = evTargetMap(payload);
  const judged = rows.reduce((n, r) => n + (r.graded || 0), 0);
  const errs = rows.reduce((n, r) => n + (r.errors || 0), 0);
  const totalCredits = rows.reduce((n, r) => n + (r.credits_total || 0), 0);
  const enough = rows.filter((r) => r.enough && r.accuracy !== null);

  // 运行中 / 空态 / 异常态横幅
  if (run && run.status === "running") {
    const pct = run.total ? Math.round((run.done / run.total) * 100) : 0;
    return `<section class="tk-health ev-hero">
      <div class="tk-ring" aria-hidden="true">…</div>
      <div style="flex:1;min-width:0">
        <h2>正在实测第 ${run.done} / ${run.total} 次调用（${pct}%）</h2>
        <p>每完成一题自动落盘并刷新图表与榜单，中途中断也会保留已完成部分。</p>
        <div class="ev-prog"><i style="width:${pct}%"></i></div>
      </div>
      <div class="tk-stats">
        <div><b class="num">${rows.length}</b><span>已测模型</span></div>
        <div><b class="num">${judged}</b><span>有效判分</span></div>
        <div><b class="num">${evCredits(totalCredits)}</b><span>已耗积分</span></div>
      </div>
    </section>`;
  }

  if (!run || !rows.length || !enough.length) {
    let title = "还没有跑过一次基线";
    let sub = "下方已按价格档位预选 5 款 CodeBuddy 代表模型与 4 大维度共 14 道真题，点「开始评估」即可产出性价比前沿与能力矩阵。";
    let bad = false;
    if (run && run.status === "interrupted") {
      title = `上次跑到 ${run.done} / ${run.total} 被中断`;
      sub = "已完成的部分已保留在下方；点击测试台的「补跑剩下」即可接着跑完。";
      bad = true;
    } else if (run && !rows.length) {
      title = "这批调用全部未成功，暂无分数";
      sub = "请检查下方报错原文或确认 CodeBuddy CLI 登录状态（终端运行 codebuddy 后 /login）。";
      bad = true;
    } else if (run && !enough.length) {
      title = `有效判分不足（当前最高 ${rows[0] ? rows[0].graded : 0} 次，门槛 ${payload.min_samples} 次）`;
      sub = `样本不够时不强行排名，以免被单次抖动误导。请多选套题或增加重复次数。`;
    }
    return `<section class="tk-health ev-hero${bad ? " is-bad" : ""}">
      <div class="tk-ring" aria-hidden="true">!</div>
      <div><h2>${title}</h2><p>${sub}</p></div>
      <div class="tk-stats">
        <div><b class="num">${rows.length}</b><span>通道×模型</span></div>
        <div><b class="num">${judged}</b><span>有效判分</span></div>
        <div><b class="num${errs ? " is-red" : ""}">${errs}</b><span>报错/超时</span></div>
      </div>
    </section>`;
  }

  // 四维决策赢家计算
  // 1) 综合最准（同分优先更省积分）
  const bestAcc = [...enough].sort((a, b) =>
    (b.accuracy - a.accuracy) || ((a.credits_avg ?? 999) - (b.credits_avg ?? 999))
  )[0];
  const tiedTop = enough.filter((r) => Math.abs(r.accuracy - bestAcc.accuracy) < 0.005);

  // 2) 性价比之王（在正确率 >= 最高分-15% 或 >=70% 的模型里取 value_index 最高）
  const valuePool = enough.filter((r) => r.credits_avg !== null && r.accuracy >= Math.max(0.6, bestAcc.accuracy - 0.18));
  const bestValue = [...(valuePool.length ? valuePool : enough)]
    .sort((a, b) => ((b.value_index ?? -1) - (a.value_index ?? -1)) || (b.accuracy - a.accuracy))[0];

  // 3) 极速主力（在正确率 >= 65% 的模型里取中位耗时最短）
  const fastPool = enough.filter((r) => r.latency_median_ms && r.accuracy >= Math.max(0.6, bestAcc.accuracy - 0.2));
  const bestFast = [...(fastPool.length ? fastPool : enough.filter((r) => r.latency_median_ms))]
    .sort((a, b) => (a.latency_median_ms || 999999) - (b.latency_median_ms || 999999))[0];

  // 4) 零成本/超低价兜底（费率 <= 0.11 或均耗积分 <= 0.25）
  const cheapPool = enough.filter((r) => {
    const t = tmap[r.target] || {};
    return (typeof t.credits_rate === "number" && t.credits_rate <= 0.11) || (r.credits_avg !== null && r.credits_avg <= 0.25);
  });
  const bestCheap = [...cheapPool].sort((a, b) =>
    (b.accuracy - a.accuracy) || ((a.credits_avg ?? 999) - (b.credits_avg ?? 999))
  )[0];

  const card = (tag, tone, m, metric, foot) => {
    if (!m) {
      return `<div class="ev-dcard">
        <div class="ev-dcard-top"><span class="ev-dtag">${tag}</span></div>
        <b class="ev-dname is-muted">暂无样本</b>
        <span class="ev-dfoot">${foot}</span>
      </div>`;
    }
    const t = tmap[m.target] || {};
    return `<button type="button" class="ev-dcard is-${tone}" data-ev-open="${esc(m.target)}">
      <div class="ev-dcard-top">
        <span class="ev-dtag">${tag}</span>
        ${t.credits_label ? `<span class="ev-drate">${esc(t.credits_label)}</span>` : ""}
      </div>
      <b class="ev-dname">${esc(evModelTitle(m, tmap))}</b>
      <div class="ev-dmetric num">${metric}</div>
      <span class="ev-dfoot">${foot}</span>
    </button>`;
  };

  return `<section class="ev-decisions">
    <div class="ev-summary-bar">
      <div class="ev-summary-title">
        <strong>本轮结论</strong>
        <span>${tiedTop.length > 1
          ? `${tiedTop.map((r) => esc(evModelTitle(r, tmap))).join(" / ")} 并列最准（${evPct(bestAcc.accuracy)}），优先选更省积分的。`
          : `${esc(evModelTitle(bestAcc, tmap))} 综合最准（${evPct(bestAcc.accuracy)}）；日常高性价比首选 ${esc(evModelTitle(bestValue, tmap))}。`}</span>
      </div>
      <div class="ev-summary-nums num">
        <span><b>${rows.length}</b> 模型</span>
        <span><b>${judged}</b> 有效判分</span>
        <span><b>${evCredits(totalCredits)}</b> 实耗积分</span>
        <span class="${errs ? "is-red" : ""}"><b>${errs}</b> 报错</span>
      </div>
    </div>
    <div class="ev-bento">
      ${card("综合最准", "green", bestAcc, evPct(bestAcc.accuracy),
        `${bestAcc.passed}/${bestAcc.graded} 题通过 · 均耗 ${evCredits(bestAcc.credits_avg)} 积分`)}
      ${card("性价比之王", "accent", bestValue,
        bestValue.credits_avg === 0 ? `${evPct(bestValue.accuracy)} · 免费` : `${evPct(bestValue.accuracy)} · ${evCredits(bestValue.credits_avg)}分/次`,
        `${bestValue.is_pareto ? "位于帕累托前沿" : "综合最优解"} · 每通过题 ${evCredits(bestValue.credits_per_pass)} 积分`)}
      ${card("极速主力", "blue", bestFast,
        bestFast ? fmtMs(bestFast.latency_median_ms) : "—",
        bestFast ? `正确率 ${evPct(bestFast.accuracy)}${bestFast.ttft_median_ms ? ` · 首字 ${fmtMs(bestFast.ttft_median_ms)}` : ""}` : "无延迟数据")}
      ${card("低成本兜底", "amber", bestCheap,
        bestCheap ? `${evPct(bestCheap.accuracy)}` : "—",
        bestCheap ? `均耗 ${evCredits(bestCheap.credits_avg)} 积分 · 适合高频批处理` : "本轮未勾选免费/经济档模型")}
    </div>
  </section>`;
}

// ── 2. 双可视化面板：帕累托散点图 + 四维热力矩阵 ───────────────────────
function evParetoSvg(rows, tmap) {
  const pts = rows.filter((r) => r.accuracy !== null && r.credits_avg !== null);
  if (!pts.length) {
    return `<div class="ev-chart-empty">跑完一轮含积分记录的评估后，这里会画出「正确率 × 积分成本」帕累托前沿图。</div>`;
  }
  const W = 540, H = 286;
  const pad = { t: 28, r: 30, b: 40, l: 48 };
  const pw = W - pad.l - pad.r;
  const ph = H - pad.t - pad.b;

  const maxC = Math.max(0.2, ...pts.map((p) => p.credits_avg || 0)) * 1.15;
  const minY = Math.max(0, Math.floor((Math.min(...pts.map((p) => p.accuracy)) * 100 - 15) / 10) * 10);
  const maxY = 100;
  const spanY = Math.max(20, maxY - minY);

  const sx = (c) => pad.l + (c / maxC) * pw;
  const sy = (acc) => pad.t + (1 - ((acc * 100 - minY) / spanY)) * ph;

  // 帕累托前沿连线（按成本升序）
  const paretoPts = pts.filter((p) => p.is_pareto).sort((a, b) => a.credits_avg - b.credits_avg);
  const poly = paretoPts.length > 1
    ? `<polyline class="ev-svg-frontier" points="${paretoPts.map((p) => `${sx(p.credits_avg).toFixed(1)},${sy(p.accuracy).toFixed(1)}`).join(" ")}" />`
    : "";

  // Y 轴网格线
  const yTicks = [minY, Math.round((minY + maxY) / 2), maxY];
  const gridY = yTicks.map((v) => {
    const y = pad.t + (1 - (v - minY) / spanY) * ph;
    return `<line class="ev-svg-grid" x1="${pad.l}" y1="${y.toFixed(1)}" x2="${W - pad.r}" y2="${y.toFixed(1)}" />
      <text class="ev-svg-tick" x="${pad.l - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end">${v}%</text>`;
  }).join("");

  // X 轴刻度
  const xTicks = [0, maxC * 0.5, maxC * 0.92];
  const gridX = xTicks.map((v) => {
    const x = sx(v);
    return `<line class="ev-svg-grid" x1="${x.toFixed(1)}" y1="${pad.t}" x2="${x.toFixed(1)}" y2="${H - pad.b}" />
      <text class="ev-svg-tick" x="${x.toFixed(1)}" y="${H - pad.b + 16}" text-anchor="middle">${evCredits(v)}</text>`;
  }).join("");

  // 黄金性价比区（左上角）
  const sweetW = pw * 0.42;
  const sweetH = ph * 0.46;

  // 点与严格防重叠标签（按 X 排序，碰撞时向下错开并画细引导线）
  const ordered = [...pts].sort((a, b) => (a.credits_avg - b.credits_avg) || (b.accuracy - a.accuracy));
  const placed = [];
  const dots = ordered.map((p) => {
    const x = sx(p.credits_avg);
    const y = sy(p.accuracy);
    const name = evModelTitle(p, tmap);
    const shortName = name.length > 16 ? name.slice(0, 15) + "…" : name;
    const anchor = x > W - 155 ? "end" : "start";
    const lx = anchor === "end" ? x - 10 : x + 10;
    const labelW = shortName.length * 7.5 + 10;
    const x0 = anchor === "end" ? lx - labelW : lx;
    const x1 = anchor === "end" ? lx : lx + labelW;
    let ly = y + (y < pad.t + 18 ? 20 : 4);
    for (let guard = 0; guard < 12; guard += 1) {
      const clash = placed.some((q) => Math.abs(q.ly - ly) < 16 && !(x1 < q.x0 - 6 || x0 > q.x1 + 6));
      if (!clash) break;
      ly += 18;
    }
    ly = Math.min(H - pad.b - 8, ly);
    placed.push({ x0, x1, ly });
    const needLeader = Math.abs(ly - y) > 10;
    const cls = p.is_pareto ? "is-pareto" : "is-normal";
    return `<g class="ev-svg-pt ${cls}" data-ev-open="${esc(p.target)}">
      <title>${esc(name)} · 正确率 ${evPct(p.accuracy)} · 均耗 ${evCredits(p.credits_avg)} 积分 · 耗时 ${p.latency_median_ms ? fmtMs(p.latency_median_ms) : "—"}</title>
      ${needLeader ? `<line class="ev-svg-leader" x1="${x.toFixed(1)}" y1="${y.toFixed(1)}" x2="${(anchor === "end" ? lx + 3 : lx - 3).toFixed(1)}" y2="${(ly - 3).toFixed(1)}" />` : ""}
      ${p.is_pareto ? `<circle class="ev-svg-halo" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="10" />` : ""}
      <circle class="ev-svg-dot" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${p.is_pareto ? 5.5 : 4.5}" />
      <text class="ev-svg-label" x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="${anchor}">${esc(shortName)}</text>
    </g>`;
  }).join("");

  return `<svg class="ev-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="性价比帕累托前沿散点图">
    <rect class="ev-svg-sweet" x="${pad.l}" y="${pad.t}" width="${sweetW.toFixed(1)}" height="${sweetH.toFixed(1)}" rx="6" />
    <text class="ev-svg-zone" x="${pad.l + 8}" y="${(pad.t + sweetH - 8).toFixed(1)}">高性价比甜区（准且省）</text>
    ${gridY}
    ${gridX}
    ${poly}
    ${dots}
    <text class="ev-svg-axis" x="${W / 2}" y="${H - 6}" text-anchor="middle">单次调用均耗积分（越左越省）</text>
  </svg>`;
}

function evHeatmap(payload, rows, tmap) {
  const suites = evOrderSuites(payload.suites || []);
  if (!rows.length || !suites.length) {
    return `<div class="ev-chart-empty">跑完评估后，这里会按六大维度展开每个模型的强弱热力图。</div>`;
  }
  const activeSuites = suites.filter((s) => rows.some((r) => r.by_suite && r.by_suite[s.id]));
  const cols = activeSuites.length ? activeSuites : suites;
  const head = cols.map((s) => `<th>${esc(s.short || s.name)}</th>`).join("");
  const body = rows.map((r) => {
    const cells = cols.map((s) => {
      const m = (r.by_suite || {})[s.id];
      if (!m || m.accuracy === null || m.accuracy === undefined) {
        return `<td><span class="ev-cell is-na">—</span></td>`;
      }
      return `<td><span class="ev-cell ${evScoreTone(m.accuracy)}" title="${esc(s.name)}：均分 ${evPct(m.accuracy)}（满分 ${m.passed}/${m.graded}）">
        <b>${evPct(m.accuracy)}</b><i>${m.passed}/${m.graded}满</i></span></td>`;
    }).join("");
    return `<tr data-ev-open="${esc(r.target)}">
      <td class="ev-hm-name">${esc(evModelTitle(r, tmap))}</td>
      ${cells}
      <td><span class="ev-cell is-total ${evScoreTone(r.accuracy)}"><b>${evPct(r.accuracy)}</b></span></td>
    </tr>`;
  }).join("");
  return `<div class="ev-hm-wrap"><table class="ev-hm">
    <thead><tr><th>模型</th>${head}<th>综合</th></tr></thead>
    <tbody>${body}</tbody>
  </table></div>`;
}

function evVisuals(payload, rows) {
  if (!rows.length) return "";
  const tmap = evTargetMap(payload);
  return `<section class="ev-viz-grid">
    <div class="lg-card ev-viz-card">
      <div class="lg-card-h">
        <div>
          <h2>性价比帕累托前沿</h2>
          <span class="lg-meta">绿圈模型位于帕累托前沿（没有既更准又更省的对手），点圆点看逐题证据。</span>
        </div>
      </div>
      ${evParetoSvg(rows, tmap)}
    </div>
    <div class="lg-card ev-viz-card">
      <div class="lg-card-h">
        <div>
          <h2>六维能力热力矩阵</h2>
          <span class="lg-meta">审美 / 写作 / 代码 / 逻辑 / 投研 / 架构一屏看穿偏科，0–100 连续计分。</span>
        </div>
      </div>
      ${evHeatmap(payload, rows, tmap)}
    </div>
  </section>`;
}

// ── 2.5 审美与前端实景并排画廊（支持盲测）─────────────────────────────
function evUiGallery(payload) {
  const results = (payload.latest && payload.latest.results) || [];
  const uiItems = results.filter((r) => r.ok && r.preview_html);
  if (!uiItems.length) return "";
  const tmap = evTargetMap(payload);
  const smap = evSuiteMap(payload);
  const uiSuite = smap["ui-aesthetic"] || {};
  const titleMap = {};
  for (const tk of (uiSuite.tasks || [])) titleMap[tk.id] = tk.title;

  const taskIds = [...new Set(uiItems.map((r) => r.task))];
  const curTask = (state.evUiTask && taskIds.includes(state.evUiTask)) ? state.evUiTask : taskIds[0];
  const blind = !!state.evBlind;

  // 每个模型取该题最新一条有效渲染
  const byTarget = {};
  for (const r of uiItems) {
    if (r.task === curTask) byTarget[r.target] = r;
  }
  const cards = Object.values(byTarget).map((r, idx) => {
    const label = blind ? `匿名模型 ${String.fromCharCode(65 + idx)}` : evModelTitle(r, tmap);
    const cred = r.usage && r.usage.credits !== null && r.usage.credits !== undefined ? `${evCredits(r.usage.credits)} 分` : "";
    const sc = r.score !== null && r.score !== undefined ? `${Math.round(r.score * 100)}分` : "—";
    const doc = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body{margin:0;padding:12px;box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang SC',sans-serif;}</style></head><body>${r.preview_html}</body></html>`;
    return `<div class="ev-ui-card">
      <div class="ev-ui-card-h">
        <div>
          <b>${esc(label)}</b>
          <span>审计 ${sc}${r.elapsed_ms ? ` · ${fmtMs(r.elapsed_ms)}` : ""}${cred ? ` · ${cred}` : ""}</span>
        </div>
        ${!blind ? `<button type="button" class="ev-link-btn" data-ev-open="${esc(r.target)}">看代码</button>` : ""}
      </div>
      <iframe class="ev-ui-frame" sandbox="allow-scripts" loading="lazy" srcdoc="${evAttr(doc)}" title="${esc(label)}"></iframe>
      <div class="ev-ui-foot">${esc(r.reason || "")}</div>
    </div>`;
  }).join("");

  return `<section class="lg-card ev-ui-gallery">
    <div class="lg-card-h">
      <div>
        <h2>审美实景画廊 · 多模型 UI 并排对比</h2>
        <span class="lg-meta">机器审计只看下限，审美高下直接看真渲染（iframe 沙箱内可点击交互）。开「盲测模式」遮蔽模型名，看完再揭晓。</span>
      </div>
      <div class="lg-tools">
        ${taskIds.length > 1 ? `<div class="lg-seg">${taskIds.map((tid) =>
          `<button type="button" data-ev-ui-task="${esc(tid)}" aria-pressed="${curTask === tid}">${esc(titleMap[tid] || tid)}</button>`).join("")}</div>` : ""}
        <button type="button" class="tk-btn${blind ? " is-primary" : ""}" data-ev-blind="1">${blind ? "揭晓模型名" : "开启盲测"}</button>
      </div>
    </div>
    <div class="ev-ui-grid">${cards}</div>
  </section>`;
}

// ── 3. 多视图详细榜单 + 逐题证据抽屉 ───────────────────────────────────
function evSortedRows(rows) {
  const mode = state.evSort || "accuracy";
  let list = [...rows];
  if (mode === "pareto") {
    const p = list.filter((r) => r.is_pareto);
    if (p.length) list = p;
  }
  if (mode === "value") {
    list.sort((a, b) => ((b.value_index ?? -1) - (a.value_index ?? -1)) || ((b.accuracy ?? -1) - (a.accuracy ?? -1)));
  } else if (mode === "speed") {
    list.sort((a, b) => ((a.latency_median_ms || 999999) - (b.latency_median_ms || 999999)) || ((b.accuracy ?? -1) - (a.accuracy ?? -1)));
  } else {
    list.sort((a, b) => ((b.accuracy ?? -1) - (a.accuracy ?? -1)) || ((a.credits_avg ?? 999) - (b.credits_avg ?? 999)));
  }
  return list;
}

function evDetail(r, payload) {
  const tmap = evTargetMap(payload);
  const smap = evSuiteMap(payload);
  const t = tmap[r.target] || {};
  const runs = ((payload.latest && payload.latest.results) || []).filter((x) => x.target === r.target);
  if (!runs.length) return `<tr class="ev-detail"><td colspan="7"><p class="lg-empty">这次评估没有留下逐题记录。</p></td></tr>`;

  const bySuite = {};
  for (const x of runs) (bySuite[x.suite || "default"] = bySuite[x.suite || "default"] || []).push(x);

  const suiteBlocks = Object.entries(bySuite).map(([sid, list]) => {
    const sInfo = smap[sid] || {};
    const taskTitleMap = {};
    for (const tk of (sInfo.tasks || [])) taskTitleMap[tk.id] = tk.title;
    const byTask = {};
    for (const x of list) (byTask[x.task] = byTask[x.task] || []).push(x);
    const items = Object.entries(byTask).map(([tid, attempts]) => {
      const rowsHtml = attempts.map((x, i) => {
        const scNum = (x.score === null || x.score === undefined) ? null : Math.round(x.score * 100);
        const badge = scNum === null ? `<span class="tk-pill is-warn">未判分</span>`
          : scNum >= 100 ? `<span class="tk-pill is-ok">100 分</span>`
            : scNum >= 60 ? `<span class="tk-pill is-warn">${scNum} 分</span>`
              : `<span class="tk-pill is-fail">${scNum} 分</span>`;
        const cred = x.usage && x.usage.credits !== null && x.usage.credits !== undefined ? ` · ${evCredits(x.usage.credits)} 积分` : "";
        return `<div class="ev-attempt">
          <div class="ev-attempt-h">
            ${badge}
            <span class="ev-attempt-k">第 ${i + 1} 次${x.elapsed_ms ? ` · ${fmtMs(x.elapsed_ms)}` : ""}${cred}</span>
            <span class="ev-attempt-r">${esc(x.reason || "")}</span>
          </div>
          ${x.text ? `<details class="ev-raw-wrap"><summary>查看原始回答（${x.text.length} 字符）</summary><pre class="ev-raw">${esc(x.text)}</pre></details>` : ""}
        </div>`;
      }).join("");
      return `<div class="ev-task">
        <div class="ev-task-h"><b>${esc(taskTitleMap[tid] || tid)}</b><span>${esc(tid)}</span></div>
        ${rowsHtml}
      </div>`;
    }).join("");
    return `<div class="ev-detail-suite">
      <div class="ev-detail-suite-h">${esc(sInfo.name || sid)}</div>
      ${items}
    </div>`;
  }).join("");

  return `<tr class="ev-detail"><td colspan="7"><div class="ev-detail-body">
    <div class="ev-detail-head">
      <b>${esc(t.name || r.model || r.target)} · 逐题判分证据</b>
      <span class="lg-meta">点击任意题目的「查看原始回答」可核对原文；报错与超时不计入正确率分母。</span>
    </div>
    ${suiteBlocks}
  </div></td></tr>`;
}

function evLeaderboard(payload, rows) {
  if (!rows.length) return "";
  const tmap = evTargetMap(payload);
  const mode = state.evSort || "accuracy";
  const sorted = evSortedRows(rows);
  const tabs = [
    ["accuracy", "综合最准"],
    ["value", "性价比优先"],
    ["speed", "速度优先"],
    ["pareto", "帕累托前沿"],
  ];

  const body = sorted.map((r) => {
    const t = tmap[r.target] || {};
    const open = state.evOpen === r.target;
    const rankable = r.enough && r.accuracy !== null;
    const bar = rankable ? `<div class="ev-bar"><i class="${evScoreTone(r.accuracy)}" style="width:${Math.round((r.accuracy || 0) * 100)}%"></i></div>` : "";
    const badges = [
      r.is_pareto ? `<span class="ev-badge is-pareto">帕累托</span>` : "",
      t.tier ? `<span class="ev-badge">${esc(t.tier)}</span>` : "",
      t.credits_label && t.credits_label !== t.tier ? `<span class="ev-badge num">${esc(t.credits_label)}</span>` : "",
    ].filter(Boolean).join("");
    const detail = open ? evDetail(r, payload) : "";
    return `<tr class="ev-row${open ? " is-open" : ""}" data-ev-open="${esc(r.target)}">
      <td class="ev-name">
        <div class="ev-name-top"><b>${esc(evModelTitle(r, tmap))}</b>${badges}</div>
        <span>${esc(t.model || r.model || "")} · ${esc(t.protocol || "CLI")}</span>
      </td>
      <td class="ev-acc">${rankable ? `<b class="num">${evPct(r.accuracy)}</b>${bar}` : `<span class="tk-pill is-idle">样本不足</span>`}</td>
      <td class="num">${r.credits_avg !== null && r.credits_avg !== undefined ? `${evCredits(r.credits_avg)} <span class="ev-unit">分/次</span>` : `<span class="is-muted">—</span>`}</td>
      <td class="num">${r.credits_per_pass !== null && r.credits_per_pass !== undefined ? `${evCredits(r.credits_per_pass)} <span class="ev-unit">分/题</span>` : `<span class="is-muted">—</span>`}</td>
      <td class="num">${r.latency_median_ms ? fmtMs(r.latency_median_ms) : `<span class="is-muted">—</span>`}${r.ttft_median_ms ? `<span class="ev-sub">首字 ${fmtMs(r.ttft_median_ms)}</span>` : ""}</td>
      <td class="num">${evPct(r.availability)}${r.timeouts ? `<span class="ev-sub">含 ${r.timeouts} 超时</span>` : ""}</td>
      <td class="num">${r.graded}<span class="ev-sub">/${r.attempts}</span></td>
    </tr>${detail}`;
  }).join("");

  return `<section class="lg-card">
    <div class="lg-card-h">
      <div>
        <h2>模型明细榜单</h2>
        <span class="lg-meta">点击任意行展开逐题判分理由与原始回答；少于 ${payload.min_samples} 次有效判分只标「样本不足」。</span>
      </div>
      <div class="lg-seg">${tabs.map(([k, lb]) =>
        `<button type="button" data-ev-sort="${k}" aria-pressed="${mode === k}">${lb}</button>`).join("")}</div>
    </div>
    <table class="lg-table ev-table">
      <thead><tr><th>通道 × 模型</th><th>正确率</th><th>均耗积分</th><th>每通过题成本</th><th>中位耗时</th><th>可用性</th><th>判分/调用</th></tr></thead>
      <tbody>${body}</tbody>
    </table>
  </section>`;
}

// ── 4. 交互式测试台（分层选模型 + 题库预览 + 积分预估）──────────────────
function evWorkbench(payload, run) {
  const sel = evSelection(payload);
  const calls = evCalls(sel, payload);
  const estCredits = evEstCredits(sel, payload);
  const budget = payload.max_calls || 140;
  const over = calls > budget;
  const running = run && run.status === "running";
  const targets = payload.targets || [];

  const activeTargets = targets.filter((t) => !t.quota_paused);
  const pausedTargets = targets.filter((t) => t.quota_paused);
  const groups = [
    { label: "免费 & 经济档（≤ x0.15）", items: activeTargets.filter((t) => t.tier === "免费" || t.tier === "经济") },
    { label: "主力档（x0.16 – x0.55）", items: activeTargets.filter((t) => t.tier === "主力") },
    { label: "旗舰档（> x0.55）", items: activeTargets.filter((t) => t.tier === "旗舰" || t.tier === "待定") },
  ].filter((g) => g.items.length);

  const renderChip = (t) => {
    const ready = t.key_ready && t.bin_ready;
    const on = sel.targets.includes(t.id);
    return `<button type="button" class="ev-chip ev-chip-t${on ? " is-on" : ""}${ready ? "" : " is-off"}"
      data-ev-target="${esc(t.id)}" title="${esc(t.description || t.model)}">
      <div class="ev-chip-top">
        <b>${esc(t.name)}</b>
        ${t.credits_label ? `<i class="ev-chip-rate${t.tier === "免费" ? " is-free" : ""}">${esc(t.credits_label)}</i>` : ""}
      </div>
      <span>${esc(t.model)}${t.context_k ? ` · ${t.context_k >= 1000 ? "1M" : `${t.context_k}K`}` : ""}</span>
    </button>`;
  };

  const suiteCards = evOrderSuites(payload.suites || []).map((s) => {
    const on = sel.suites.includes(s.id);
    const expanded = state.evPreviewSuite === s.id;
    const tasksHtml = expanded ? `<div class="ev-suite-tasks">
      ${(s.tasks || []).map((tk, idx) => `<div class="ev-suite-task">
        <div class="ev-suite-task-h">
          <b>${idx + 1}. ${esc(tk.title)}</b>
          <span>${esc(tk.difficulty || "")} · ${esc(tk.rules || "")}</span>
        </div>
        <p>${esc(tk.prompt || "")}</p>
      </div>`).join("")}
    </div>` : "";
    return `<div class="ev-suite-card${on ? " is-on" : ""}">
      <div class="ev-suite-main" data-ev-suite="${esc(s.id)}">
        <div class="ev-suite-top">
          <span class="ev-suite-dim">${esc(s.dimension || s.short)}</span>
          <span class="ev-suite-diff">难度 ${esc(s.difficulty || "中")} · ${(s.tasks || []).length} 题</span>
        </div>
        <b>${esc(s.name)}</b>
        <p>${esc(s.why || "")}</p>
      </div>
      <div class="ev-suite-foot">
        <span class="ev-suite-state">${on ? "✓ 已纳入本轮" : "点击卡片选中"}</span>
        <button type="button" class="ev-link-btn" data-ev-preview="${esc(s.id)}">${expanded ? "收起题目" : "查看题目"}</button>
      </div>
      ${tasksHtml}
    </div>`;
  }).join("");

  const bal = payload.balance || {};
  const balText = bal.workbuddy_credits !== undefined && bal.workbuddy_credits !== null
    ? `当前 WorkBuddy 可用 ${Math.round(bal.workbuddy_credits).toLocaleString()} 积分`
    : "走 CodeBuddy CLI 本地积分池";

  const pausedHtml = pausedTargets.length ? `<div class="ev-paused-row">
    ${pausedTargets.map((t) => `<span class="ev-paused-pill" title="${esc(t.quota_note || t.description)}">
      <b>${esc(t.name)}</b> · ${esc(t.credits_label || "暂缓")}（已接好 CLI，额度恢复后即可勾选）
    </span>`).join("")}
  </div>` : "";

  return `<section class="lg-card ev-console" id="eval-console">
    <div class="lg-card-h">
      <div>
        <h2>配置一轮实测</h2>
        <span class="lg-meta">已选 ${sel.targets.length} 模型 × ${sel.suites.length} 套题 × ${sel.repeat} 次 = <b class="num">${calls}</b> 次调用${estCredits !== null ? ` · 预估消耗约 <b class="num">${evCredits(estCredits)}</b> 积分` : ""}（${balText}）</span>
      </div>
      <div class="lg-tools">
        <div class="lg-seg ev-rep">${[1, 2, 3].map((n) => `<button type="button" data-ev-repeat="${n}" aria-pressed="${sel.repeat === n}">${n} 次</button>`).join("")}</div>
        ${run && run.status === "interrupted" && run.run_id ? `<button type="button" class="tk-btn" data-ev-resume="${esc(run.run_id)}">补跑剩下 ${Math.max(0, (run.total || 0) - (run.done || 0))} 次</button>` : ""}
        <button type="button" class="tk-btn${over || running || !calls ? "" : " is-primary"}" data-ev-run="1"${over || running || !calls ? " disabled" : ""}>
          ${running ? `运行中 ${run.done}/${run.total}` : "开始评估"}</button>
      </div>
    </div>

    <div class="ev-block">
      <div class="ev-block-h">
        <span class="lg-meta">六大维度题库（审美 / 写作 / 代码 / 逻辑 / 投研 / 架构 · 0–100 连续计分，点「查看题目」核对完整题面与判分规则）</span>
      </div>
      <div class="ev-suite-grid">${suiteCards}</div>
    </div>

    <div class="ev-block">
      <div class="ev-block-h">
        <span class="lg-meta">CodeBuddy CLI 可选模型（按积分倍率分层，直接通过 --model 调度实测）</span>
        <div class="ev-presets">
          <button type="button" class="ev-preset-btn" data-ev-preset="balanced5">主力 5 强横评</button>
          <button type="button" class="ev-preset-btn" data-ev-preset="budget4">高性价比 4 强</button>
          <button type="button" class="ev-preset-btn" data-ev-preset="flagship4">旗舰对决</button>
          <button type="button" class="ev-preset-btn" data-ev-preset="clear">清空</button>
        </div>
      </div>
      ${groups.map((g) => `<div class="ev-tier">
        <div class="ev-tier-label">${esc(g.label)}</div>
        <div class="ev-chips">${g.items.map(renderChip).join("")}</div>
      </div>`).join("")}
      ${pausedHtml}
    </div>

    ${over ? `<p class="ev-warn">预计 ${calls} 次调用超过单次上限 ${budget} 次。请减少模型数、套题数或把重复降到 1 次。</p>` : ""}
    <p class="ev-note">每次调用均使用 <code>--output-format json --tools ""</code> 禁用工具干扰，记录真实 API 耗时、首字延迟 TTFT 与精确积分消耗。${payload.archived_runs ? `另有 ${payload.archived_runs} 个旧版批次已归档留证，不混入当前榜单。` : ""}</p>
  </section>`;
}

// ── 5. 历史批次（可点击切换）────────────────────────────────────────────
function evHistory(payload) {
  const runs = payload.runs || [];
  if (runs.length < 2) return "";
  const curId = payload.latest && payload.latest.run_id;
  const items = runs.map((r) => {
    const active = r.run_id === curId;
    const statusText = r.status === "error" ? "中途出错" : r.status === "interrupted" ? "中途中断" : "完成";
    const bad = r.status === "error" || r.status === "interrupted";
    const best = (r.rows || []).find((x) => x.enough) || (r.rows || [])[0];
    return `<button type="button" class="ev-run${active ? " is-active" : ""}" data-ev-load-run="${esc(r.run_id)}">
      <b class="num">${esc(evRunStamp(r.run_id))}</b>
      <span>${(r.rows || []).length} 模型 · ${r.done || 0}/${r.total || 0} 次调用</span>
      <span class="num">${best && best.accuracy !== null ? `最高 ${evPct(best.accuracy)}` : "样本不足"}</span>
      <span class="${bad ? "is-red" : ""}">${statusText}${active ? " · 当前" : ""}</span>
    </button>`;
  }).join("");
  return `<section class="lg-card ev-history">
    <div class="lg-card-h"><div><h2>历史批次</h2><span class="lg-meta">点击任意批次切换查看当时的榜单与逐题原文。结果存于 ~/.config/tokenbook/evals/runs/。</span></div></div>
    <div class="ev-runs">${items}</div>
  </section>`;
}

// ── 主入口 ──────────────────────────────────────────────────────────────
function renderEvalPage() {
  evApplyDeepLink();
  const payload = state.evals;
  if (!payload) {
    return `<div class="lg-page"><div class="lg-card"><p class="lg-empty">评估还没加载，稍等一秒或刷新。</p></div></div>`;
  }
  const run = payload.running || payload.latest;
  const rows = (payload.latest && payload.latest.rows) || [];
  evSelection(payload);
  if (payload.running) setTimeout(evPoll, 0);
  return `<div class="lg-page ev-page">
    <header class="lg-head">
      <div>
        <h1>模型评估台 · 六维真题与性价比横评</h1>
        <p class="lg-lead">直连 CodeBuddy CLI 调度各模型，覆盖审美、写作、代码、逻辑、投研、架构 6 大维度，0–100 连续计分并记录精确积分成本。</p>
      </div>
      <div class="lg-stamp"><i class="lg-live"></i>${esc(evStatusText(run))}</div>
    </header>
    ${evDecisionSection(payload, run, rows)}
    ${evVisuals(payload, rows)}
    ${evUiGallery(payload)}
    ${evLeaderboard(payload, rows)}
    ${evWorkbench(payload, run)}
    ${evHistory(payload)}
  </div>`;
}

// ── 交互 ────────────────────────────────────────────────────────────────
function evRerender() {
  if (typeof render === "function") render();
}

async function evStartRun(resume) {
  const payload = state.evals;
  if (!payload) return;
  const sel = evSelection(payload);
  if (!resume && (!sel.targets.length || !sel.suites.length)) {
    toast("先选至少一个模型和一套题");
    return;
  }
  const btn = document.querySelector("[data-ev-run]");
  if (btn) btn.setAttribute("disabled", "");
  try {
    const res = await fetch("/api/evals/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channels: sel.targets, suites: sel.suites, repeat: sel.repeat, resume: resume || null }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) throw new Error(data.error || "启动失败");
    toast(resume ? `接着跑，补 ${data.total - (data.carried || 0)} 次调用` : `开始评估，共 ${data.total} 次调用`);
    evPoll();
  } catch (err) {
    toast(String(err.message || err));
    evRerender();
  }
}

async function evLoadRun(runId) {
  if (!runId || !state.evals) return;
  try {
    const res = await fetch(`/api/evals/${encodeURIComponent(runId)}/detail`);
    if (!res.ok) throw new Error("读取批次失败");
    const detail = await res.json();
    state.evals.latest = detail;
    state.evOpen = null;
    evRerender();
  } catch (err) {
    toast(String(err.message || err));
  }
}

let evTimer = null;
function evPoll() {
  if (evTimer) return;
  evTimer = setTimeout(async function tick() {
    evTimer = null;
    if (state.page !== "eval") return;
    try {
      const res = await fetch("/api/evals");
      if (res.ok) state.evals = await res.json();
    } catch (err) { /* ignore transient network blip */ }
    evRerender();
    if (state.evals && state.evals.running) evPoll();
  }, 2500);
}

document.addEventListener("click", (ev) => {
  if (state.page !== "eval") return;

  const previewBtn = ev.target.closest && ev.target.closest("[data-ev-preview]");
  if (previewBtn) {
    ev.stopPropagation();
    const sid = previewBtn.getAttribute("data-ev-preview");
    state.evPreviewSuite = state.evPreviewSuite === sid ? null : sid;
    evRerender();
    return;
  }

  const suite = ev.target.closest && ev.target.closest("[data-ev-suite]");
  if (suite && state.evals) {
    const id = suite.getAttribute("data-ev-suite");
    const sel = evSelection(state.evals);
    sel.suites = sel.suites.includes(id) ? sel.suites.filter((x) => x !== id) : [...sel.suites, id];
    evRerender();
    return;
  }

  const target = ev.target.closest && ev.target.closest("[data-ev-target]");
  if (target && state.evals) {
    const id = target.getAttribute("data-ev-target");
    const sel = evSelection(state.evals);
    sel.targets = sel.targets.includes(id) ? sel.targets.filter((x) => x !== id) : [...sel.targets, id];
    evRerender();
    return;
  }

  const preset = ev.target.closest && ev.target.closest("[data-ev-preset]");
  if (preset && state.evals) {
    const key = preset.getAttribute("data-ev-preset");
    const sel = evSelection(state.evals);
    if (key === "clear") {
      sel.targets = [];
    } else {
      const readyIds = new Set((state.evals.targets || []).filter((t) => !t.quota_paused && t.bin_ready).map((t) => t.id));
      sel.targets = (EV_PRESETS[key] || []).filter((id) => readyIds.has(id));
    }
    evRerender();
    return;
  }

  const rep = ev.target.closest && ev.target.closest("[data-ev-repeat]");
  if (rep && state.evals) {
    evSelection(state.evals).repeat = Number(rep.getAttribute("data-ev-repeat")) || 1;
    evRerender();
    return;
  }

  const uiTaskBtn = ev.target.closest && ev.target.closest("[data-ev-ui-task]");
  if (uiTaskBtn) {
    state.evUiTask = uiTaskBtn.getAttribute("data-ev-ui-task");
    evRerender();
    return;
  }

  const blindBtn = ev.target.closest && ev.target.closest("[data-ev-blind]");
  if (blindBtn) {
    state.evBlind = !state.evBlind;
    evRerender();
    return;
  }

  const sortBtn = ev.target.closest && ev.target.closest("[data-ev-sort]");
  if (sortBtn) {
    state.evSort = sortBtn.getAttribute("data-ev-sort");
    evRerender();
    return;
  }

  const runBtn = ev.target.closest && ev.target.closest("[data-ev-run]");
  if (runBtn) {
    evStartRun(null);
    return;
  }

  const resumeBtn = ev.target.closest && ev.target.closest("[data-ev-resume]");
  if (resumeBtn) {
    evStartRun(resumeBtn.getAttribute("data-ev-resume"));
    return;
  }

  const loadRun = ev.target.closest && ev.target.closest("[data-ev-load-run]");
  if (loadRun) {
    evLoadRun(loadRun.getAttribute("data-ev-load-run"));
    return;
  }

  const row = ev.target.closest && ev.target.closest("[data-ev-open]");
  if (row) {
    if (ev.target.closest("pre, a, summary, details")) return;
    const id = row.getAttribute("data-ev-open");
    state.evOpen = state.evOpen === id ? null : id;
    evRerender();
  }
});

let evDeepLinkDone = false;
function evApplyDeepLink() {
  if (evDeepLinkDone) return;
  const m = /#\/eval\?[^#]*open=([A-Za-z0-9.:_-]+)/.exec(location.hash || "");
  evDeepLinkDone = true;
  if (m) state.evOpen = decodeURIComponent(m[1]);
}
document.addEventListener("hashchange", evApplyDeepLink);

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && state.page === "eval" && state.evals && state.evals.running) evPoll();
});
