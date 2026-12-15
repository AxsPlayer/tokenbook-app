// 模型页（B 方案）。
//
// 先回答「现在能调哪些」，再回答「该选哪个」：
//   1. 结论标题：几个直连渠道、几个测通、有没有坏的
//   2. 坏的单独一张卡：报错原文 + 重测按钮（跟任务页的事故卡同一套语言）
//   3. 渠道表：一行一个渠道，状态 · 覆盖模型 · 实测耗时 · 上次测 · 操作
//      原来是 15 张一样高的大卡，要滚三屏；现在一屏看完，细节点行展开
//   4. 业内标杆：保留原表（展开行、接入状态），只换外观
//
// 交互复用 app.js 的委托事件：data-skill-test / data-skill-test-all / data-copy-text /
// data-filter，标杆行展开用 operate.js 的 data-bench-toggle。
/* global state, esc, show, formatNum, chips, skillLatestTest, fmtMs, renderBenchmarksSection */

const MD_CATS = ["官方 CLI", "直连 API", "云 MCP", "本地开源"];

function mdStatus(st, item) {
  if (st && st.loading) return { cls: "is-warn", text: "测试中…" };
  // 已停用的渠道（agy 地区不合格、Claude 没官方账号）不参与「通/不通」的判定：
  // 它们最后一次测试永远是红的，挂在「N 个调不通」里等于让这个数字永远清不掉。
  if (item && item.retired) return { cls: "is-off", text: "已停用" };
  if (!st) return { cls: "is-idle", text: "未测试" };
  return st.ok ? { cls: "is-ok", text: "已通" } : { cls: "is-fail", text: "未通" };
}

function mdShortTime(st) {
  if (!st || st.loading || !st.tested_at_label) return "";
  return String(st.tested_at_label).slice(5, 16);
}

function mdRow(x) {
  const st = skillLatestTest(x);
  const s = mdStatus(st, x);
  const tested = st && !st.loading;
  const ms = tested && !x.retired ? fmtMs(st.elapsed_ms) : "";
  const models = (x.models || []).slice(0, 2).map((m) => `<span class="md-chip" title="${esc(m.model_id || m.name)}">${show(m.name)}</span>`).join("");
  const more = Math.max(0, (x.models || []).length - 2);
  const open = state.mdOpen === x.id;
  const detail = open ? `<tr class="md-detail"><td colspan="6">
      <div class="md-detail-grid">
        <div>
          <span class="lg-meta">直连调用命令</span>
          <pre class="md-cmd"><code>${esc(x.invoke_cmd || "")}</code></pre>
          ${tested && st.command ? `<span class="lg-meta">上次实测命令</span><pre class="md-cmd"><code>${esc(st.command)}</code></pre>` : ""}
          ${tested && st.output ? `<span class="lg-meta">返回原文</span><pre class="md-cmd is-out">${esc(st.output)}</pre>` : ""}
        </div>
        <div class="md-facts">
          <p><b>认证</b>${show(x.auth_hint || "—")}</p>
          ${x.binary_path ? `<p><b>本机路径</b><code>${esc(x.binary_path)}</code></p>` : ""}
          ${x.endpoint ? `<p><b>官方端点</b><code>${esc(x.endpoint)}</code></p>` : ""}
          <p><b>覆盖</b>${show((x.capabilities || []).join(" / ") || "—")}</p>
          <div class="md-detail-acts">
            <button type="button" class="tk-btn" data-copy-text="${esc(x.invoke_cmd)}" data-copy-label="已复制 ${esc(x.name)} 调用命令">复制命令</button>
            <button type="button" class="tk-btn" data-copy-text="${esc(x.skill_md)}" data-copy-label="已复制 ${esc(x.id)} 的 SKILL.md">复制 SKILL.md</button>
            <a class="tk-btn" href="${esc(x.download_url)}" download="${esc(x.id)}-SKILL.md">下载 SKILL.md</a>
          </div>
        </div>
      </div>
    </td></tr>` : "";
  return `<tr class="md-row${s.cls === "is-fail" ? " is-bad" : ""}${open ? " is-open" : ""}" data-md-toggle="${esc(x.id)}">
      <td class="md-name"><b>${show(x.name)}</b><span>${show(x.category)} · ${show(x.protocol || "")}</span></td>
      <td><span class="tk-pill ${s.cls}">${s.text}${ms ? ` · ${esc(ms)}` : ""}</span></td>
      <td class="md-models">${models}${more ? `<span class="md-more">+${more}</span>` : ""}</td>
      <td class="md-ret" title="${esc(x.retired ? (x.retired_reason || x.ready_label || "") : ((st && st.summary) || x.summary || ""))}">${x.retired ? show(x.retired_short || x.retired_reason || x.ready_label || "已停用") : show((tested && st.summary) || x.summary || "")}</td>
      <td class="md-when">${mdShortTime(st) ? `<b class="num">${esc(mdShortTime(st))}</b><span>${show((st && st.test_method) || x.test_method || "连通性测试")}</span>` : `<span class="is-muted">从没测过</span>`}</td>
      <td class="md-act"><button type="button" class="tk-btn${x.retired ? " is-quiet" : ""}" data-skill-test="${esc(x.id)}" data-mode="live"${st && st.loading ? " disabled" : ""}>${x.retired ? "手动测一次" : tested ? "重测" : "测一下"}</button></td>
    </tr>${detail}`;
}

function mdBroken(items) {
  const bad = items.filter((x) => {
    if (x.retired) return false;
    const t = skillLatestTest(x); return t && !t.loading && t.ok === false;
  });
  if (!bad.length) return "";
  return `<section class="tk-incident md-broken">
    <div class="tk-incident-h"><span class="tk-pill is-fail">${bad.length} 个未通</span><h3>这些渠道现在调不通</h3><span class="tk-since">报错原文照抄，不改写</span></div>
    <div class="md-broken-list">${bad.map((x) => {
      const t = skillLatestTest(x);
      return `<div class="md-broken-row">
        <div><b>${show(x.name)}</b><div class="tk-reason">${esc(t.summary || "(无返回)")}</div></div>
        <button type="button" class="tk-btn is-primary" data-skill-test="${esc(x.id)}" data-mode="live">修好了，重测</button>
      </div>`;
    }).join("")}</div>
  </section>`;
}

function renderModelsPage() {
  const payload = state.skills;
  const all = (payload && payload.items) || [];
  // 停用的渠道不算「直连渠道」：它们不参与通/不通的分子分母，只在表尾带着原因列着。
  const items = all.filter((x) => !x.retired);
  const retired = all.filter((x) => x.retired);
  const passed = items.filter((x) => { const t = skillLatestTest(x); return t && !t.loading && t.ok === true; });
  const failed = items.filter((x) => { const t = skillLatestTest(x); return t && !t.loading && t.ok === false; });
  const untested = items.length - passed.length - failed.length;
  let latest = "";
  for (const x of all) { const t = skillLatestTest(x); if (t && t.tested_at && String(t.tested_at) > latest) latest = String(t.tested_at); }
  const latestTxt = latest ? (all.map(skillLatestTest).find((t) => t && t.tested_at === latest) || {}).tested_at_label || latest : "";

  const h1 = !all.length
    ? "还没有接入任何直连渠道"
    : failed.length
      ? `${items.length} 个直连渠道，<em>${failed.length} 个调不通</em>`
      : untested
        ? `${items.length} 个直连渠道，${passed.length} 个测通、${untested} 个没测`
        : `${items.length} 个直连渠道，全部测通`;

  const filter = state.skillFilter || "全部";
  const query = (state.skillQuery || "").trim().toLowerCase();
  const filters = [["全部", `全部 ${all.length}`], ["已测通", `已通 ${passed.length}`], ["未通", `未通 ${failed.length}`],
    ...MD_CATS.map((c) => [c, `${c} ${all.filter((x) => x.category === c).length}`]).filter(([, l]) => !/ 0$/.test(l))];
  const match = (x) => {
    const t = skillLatestTest(x);
    if (filter === "已测通" && !(t && !t.loading && t.ok === true && !x.retired)) return false;
    if (filter === "未通" && !(t && !t.loading && t.ok === false && !x.retired)) return false;
    if (MD_CATS.includes(filter) && x.category !== filter) return false;
    if (!query) return true;
    return [x.id, x.name, x.category, x.protocol, x.summary, ...(x.models || []).map((m) => `${m.name} ${m.model_id || ""}`)].join(" ").toLowerCase().includes(query);
  };
  const rank = (x) => { const t = skillLatestTest(x); return t && !t.loading ? (t.ok ? 1 : 0) : 2; };
  const shown = all.filter(match).sort((a, b) =>
    (Number(!!a.retired) - Number(!!b.retired)) || rank(a) - rank(b) || MD_CATS.indexOf(a.category) - MD_CATS.indexOf(b.category));

  const table = all.length ? `<section class="lg-card" id="overview-skills">
      <div class="lg-card-h">
        <div><h2>本机直连渠道</h2><span class="lg-meta">官方 CLI / API / MCP / 本地模型的真实连通测试 · 点一行看命令和返回原文</span></div>
        <div class="lg-tools">
          <button type="button" class="tk-btn" data-nav="eval" title="拿自己的题跑一遍，看谁更准">去评估</button>
          <button type="button" class="tk-btn" data-skill-test-all="1" title="只测在用的渠道，已停用的不测">全部重测（${items.length}）</button>
          ${payload && payload.bundle_url ? `<a class="tk-btn" href="${esc(payload.bundle_url)}" download="model-invoke-skills.zip">打包下载 Skills</a>` : ""}
        </div>
      </div>
      <div class="md-toolbar">
        <input id="skill-search" class="md-search" type="search" data-search="skillQuery" value="${esc(state.skillQuery || "")}" placeholder="搜渠道或模型">
        <div class="lg-seg md-seg">${chips("skillFilter", filters, filter)}</div>
      </div>
      <div class="lg-table-wrap"><table class="lg-table md-table">
        <thead><tr><th>渠道</th><th>状态</th><th>覆盖模型</th><th>上次返回</th><th>上次测</th><th></th></tr></thead>
        <tbody>${shown.map(mdRow).join("") || `<tr><td colspan="6" class="is-muted">当前筛选下没有匹配的渠道。</td></tr>`}</tbody>
      </table></div>
    </section>` : `<section class="lg-card"><p class="lg-empty">未能加载 /api/skills，请确认服务已重启到最新版本。</p></section>`;

  const bench = typeof renderBenchmarksSection === "function" ? renderBenchmarksSection() : "";

  return `<div class="lg-page md-page">
    <header class="lg-head">
      <div>
        <div class="lg-eyebrow">模型</div>
        <h1>${h1}</h1>
        <p class="lg-lead">先看现在能调哪些、调不通的卡在哪；再看各领域的业内标杆，和你接入了没有。</p>
      </div>
      <div class="lg-stamp"><span class="lg-live"></span>${latestTxt ? `最近实测 ${esc(String(latestTxt).slice(5, 16))} 北京` : "还没实测过"}</div>
    </header>
    <section class="tk-health md-hero${failed.length ? " is-bad" : ""}">
      <div class="tk-ring" aria-hidden="true">${failed.length ? "!" : "✓"}</div>
      <div>
        <h2>${failed.length ? `${failed.length} 个渠道调不通` : untested ? `${untested} 个渠道还没测` : "全部渠道都能调"}</h2>
        <p>${MD_CATS.map((c) => { const n = items.filter((x) => x.category === c).length; return n ? `${c} ${n}` : ""; }).filter(Boolean).join(" · ")}。测试是真问答 / 真合成，不只是看命令在不在。${retired.length ? `另 ${retired.length} 个已停用（地区限制 / 无官方账号），不计入通断，列在表尾。` : ""}</p>
      </div>
      <div class="tk-stats">
        <div><b class="num">${passed.length}</b><span>已通</span></div>
        <div><b class="num${failed.length ? " is-red" : ""}">${failed.length}</b><span>未通</span></div>
        <div><b class="num">${untested}</b><span>没测</span></div>
      </div>
    </section>
    ${mdBroken(items)}
    ${table}
    <div class="md-bench">${bench}</div>
  </div>`;
}

document.addEventListener("click", (ev) => {
  const row = ev.target.closest && ev.target.closest("[data-md-toggle]");
  if (!row) return;
  // 行里的按钮、链接、代码块自己处理，不触发展开
  if (ev.target.closest("button, a, pre, input")) return;
  const id = row.getAttribute("data-md-toggle");
  state.mdOpen = state.mdOpen === id ? null : id;
  if (typeof render === "function") render();
});
