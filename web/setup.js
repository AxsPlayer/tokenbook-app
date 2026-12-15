// 设置与导引共用产品连接卡片，后台负责登录等待、首采和保存同步范围。
(function () {
  "use strict";

  var CH_LABEL = { web: "额度", cli: "命令行", desktop: "桌面 App", bills: "账单", subscriptions: "订阅" };
  var KIND_LABEL = { wallet: "余额", quota: "额度", expiry: "到期" };
  var state = null;          // 最近一次 /api/setup
  var probe = {};            // id -> {phase, text, title}
  // ---------------------------------------------------------------- 小工具
  function h(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function channelText(channels) {
    return channels.map(function (c) { return CH_LABEL[c] || c; }).join("+");
  }

  function fmtNum(v) {
    if (v == null || v === "") return "";
    var n = Number(v);
    return isFinite(n) ? n.toLocaleString("zh-Hans") : String(v);
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text);
    return new Promise(function (resolve, reject) {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); resolve(); } catch (e) { reject(e); }
      ta.remove();
    });
  }

  function copyButton(text, label) {
    var btn = h("button", "setup-copy", "复制");
    btn.type = "button";
    btn.setAttribute("aria-label", label || "复制命令");
    btn.addEventListener("click", function () {
      copyText(text).then(function () {
        btn.textContent = "已复制";
        btn.setAttribute("data-done", "1");
        setTimeout(function () { btn.textContent = "复制"; btn.removeAttribute("data-done"); }, 1400);
      });
    });
    return btn;
  }

  // ---------------------------------------------------------------- 数据
  function load(force) {
    if (state && !force) return Promise.resolve(state);
    return fetch("/api/setup", { headers: { Accept: "application/json" } })
      .then(function (res) {
        if (!res.ok) throw new Error("读取接入状态失败（HTTP " + res.status + "）");
        return res.json();
      })
      .then(function (data) {
        state = data;
        setSidebarCount(data.configured_count);
        return data;
      });
  }

  function configuredProducts() {
    // 已停采的不进导引：读不到数不是「要登录」，列出来只会让人反复点试读。
    return (state.products || []).filter(function (p) { return p.configured && !p.retired; });
  }

  function post(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) throw new Error((data && data.error) || "请求失败（HTTP " + res.status + "）");
        return data;
      });
    });
  }

  function setSidebarCount(n) {
    var el = document.getElementById("me-setup-count");
    if (!el) return;
    el.textContent = n ? "已接 " + n + " 个" : "未配置";
    if (n) el.classList.remove("is-empty");
    else el.classList.add("is-empty");
    var extra = (state && state.custom) ? state.custom.length : 0;
    el.title = n
      ? "清单里有 " + n + " 个内置产品" + (extra ? "，另有 " + extra + " 个手写条目" : "")
      : state && state.repo_data ? "当前为示例账本" : "尚未配置订阅账户";
  }

  var phases = { opening: '正在打开官网', waiting: '等待登录', syncing: '正在同步', ok: '同步成功', partial: '部分同步', error: '同步失败' };
  function running(p) { return ['opening', 'waiting', 'syncing'].includes((p.connection || {}).phase); }
  function found(p) { return p.configured || (p.detected || []).length || running(p); }
  function syncText() {
    return state.auto_sync ? '已开启自动采集。额度每小时更新，账单和订阅每天核对，登录过期时请重新连接。' : '本机定时任务未就绪，首次采集后无法保证持续同步。';
  }
  function overview() {
    location.replace(location.pathname + '#/overview?s=money');
    location.reload();
  }

  function needsLedger() {
    return state.repo_data || (state.ledger_files || []).some(function (f) { return f.name === 'billing.json' && !f.present; });
  }

  function mountPicker(host) {
    host.textContent = '';
    var panel = host.appendChild(h('div'));
    var driver = state.web_driver === 'ego' ? '通过 EgoLite 打开官网' : '连接网页产品将切换至 EgoLite 并打开官网';
    panel.appendChild(h('p', 'tiny', driver + '，登录后自动同步所选数据。账单可选，未启用时不会采集付款记录。'));
    if (!state.ego_ready) panel.appendChild(h('p', 'tb-fix', '未找到 EgoLite，请安装 ego-browser 后刷新。'));
    if (needsLedger()) {
      var create = panel.appendChild(h('a', 'btn btn-ghost btn-sm', '先创建个人账本，再连接产品'));
      create.href = '#/welcome?step=1';
    }
    var schedule = panel.appendChild(h('p', 'tiny', syncText()));
    var warning = panel.appendChild(h('p', 'tb-fix'));
    warning.setAttribute('role', 'status');
    var products = state.products.filter(function (p) { return !p.retired; });
    var first = products.filter(found).sort(function (a, b) { return Number(b.configured) - Number(a.configured); });
    var others = products.filter(function (p) { return !found(p); });
    var updates = new Map();
    var timer, revision = 0;
    function group(parent, list) {
      var grid = parent.appendChild(h('div', 'connect-grid'));
      list.forEach(function (p) { updates.set(p.id, productCard(grid, p, refresh)); });
    }
    if (first.length) group(panel, first);
    if (others.length) {
      var more = panel.appendChild(h('details', 'connect-more'));
      more.open = !first.length;
      more.appendChild(h('summary', null, (first.length ? '其他产品' : '全部产品') + ' · ' + others.length));
      group(more, others);
    }
    (state.custom || []).forEach(function (p) { panel.appendChild(h('p', 'tiny', '自定义 · ' + p.name + ' · ' + channelText(p.channels))); });
    state.products.filter(function (p) { return p.retired; }).forEach(function (p) { panel.appendChild(h('p', 'tiny', '已停采 · ' + p.name)); });

    // 只更新状态和读数，保留其他卡片的勾选、焦点和展开状态。
    function poll() {
      clearTimeout(timer);
      if (state.products.some(running)) timer = setTimeout(refresh, 2200);
    }
    async function refresh() {
      if (!panel.isConnected) return;
      var current = ++revision;
      clearTimeout(timer);
      try {
        var res = await fetch('/api/setup', { cache: 'no-store' });
        if (!res.ok) throw new Error();
        var data = await res.json();
        if (!panel.isConnected || current !== revision) return;
        state = data;
        warning.textContent = '';
        schedule.textContent = syncText();
        setSidebarCount(state.configured_count);
        data.products.forEach(function (p) { if (updates.has(p.id)) updates.get(p.id)(p); });
        poll();
      } catch (err) {
        if (!panel.isConnected || current !== revision) return;
        warning.textContent = '暂时无法获取同步进度，正在重试…';
        timer = setTimeout(refresh, 5000);
      }
    }
    poll();
  }

  function productCard(grid, p, refresh) {
    var card = grid.appendChild(h('article', 'connect-card'));
    card.dataset.product = p.id;
    card.setAttribute('aria-label', p.name);
    var head = card.appendChild(h('div', 'set-head'));
    head.appendChild(h('b', null, p.name));
    var tag = head.appendChild(h('span', 'setup-tag'));
    if ((p.detected || []).length) card.appendChild(h('p', 'tiny', '发现依据 · ' + p.detected.join('、')));
    var options = card.appendChild(h('div', 'connect-options'));
    var suggested = p.channels.includes('web') ? 'web' : p.channels.includes('subscriptions') && !p.ready ? 'subscriptions' : p.channels[0];
    var defaults = p.configured ? p.enabled_channels : [suggested];
    var inputs = p.channels.map(function (channel) {
      var label = options.appendChild(h('label'));
      var input = label.appendChild(h('input'));
      input.type = 'checkbox';
      input.value = channel;
      input.checked = defaults.includes(channel);
      input.addEventListener('change', draw);
      label.appendChild(document.createTextNode(channel === 'web' ? '额度' : CH_LABEL[channel] || channel));
      return input;
    });
    var domain = card.appendChild(h('p', 'tiny'));
    var scope = card.appendChild(h('p', 'tiny'));
    var value = card.appendChild(h('p', 'tiny connect-value'));
    var note = card.appendChild(h('p', 'tiny'));
    note.setAttribute('role', 'status');
    var error = card.appendChild(h('p', 'tiny connect-error'));
    error.setAttribute('role', 'alert');
    var actions = card.appendChild(h('div', 'tb-links'));
    var submit = actions.appendChild(h('button', 'btn btn-sm'));
    var pause = actions.appendChild(h('button', 'btn btn-ghost btn-sm', '暂停自动采集'));
    var view = actions.appendChild(h('button', 'btn btn-ghost btn-sm', '查看总账'));
    view.addEventListener('click', overview);
    var desktop = p.channels.includes('desktop');
    var local = p.channels.includes('cli') || desktop;
    if (local) {
      if (p.binary) {
        var cmd = card.appendChild(h('div', 'tb-links'));
        cmd.appendChild(h('code', 'guide-cmd', p.binary + ' login'));
        cmd.appendChild(copyButton(p.binary + ' login', '复制登录命令'));
      }
      var test = actions.appendChild(h('button', 'btn btn-ghost btn-sm', '试读'));
      test.addEventListener('click', function () { runProbe(p.id, draw); });
      var result = card.appendChild(h('p', 'tiny'));
    }
    var sending = false;
    function chosen() { return inputs.filter(function (i) { return i.checked; }).map(function (i) { return i.value; }); }
    function draw() {
      var c = p.connection || {}, selected = chosen(), active = p.enabled_channels || [];
      var online = selected.filter(function (ch) { return ['web', 'bills', 'subscriptions'].includes(ch); });
      var domains = online.map(function (ch) {
        try { return new URL((p.urls || {})[ch] || p.url).hostname; } catch (err) { return ''; }
      }).filter(Boolean);
      domain.textContent = online.length ? '登录官网 · ' + (Array.from(new Set(domains)).join('、') || '域名待配置') : '';
      var bills = !p.channels.includes('bills') ? '不支持账单' : active.includes('bills') ? '账单已启用' : '账单未启用';
      scope.textContent = bills + ' · 当前同步 ' + (channelText(active) || '无');
      if (selected.length && (selected.length !== active.length || selected.some(function (ch) { return !active.includes(ch); }))) {
        scope.textContent += ' · 提交后同步 ' + channelText(selected);
      }
      var bal = p.balance || {};
      var facts = [p.plan];
      var total = Number(p.quota_denominator) > 0 ? ' / ' + fmtNum(p.quota_denominator) : '';
      if (bal.value != null) facts.push((KIND_LABEL[p.kind] || '额度') + ' ' + fmtNum(bal.value) + total + ' ' + (bal.unit || p.unit || ''), bal.status);
      if (p.payment_count || active.includes('bills')) facts.push('账本已有 ' + (p.payment_count || 0) + ' 笔付款');
      var last = p.last_payment;
      if (last && last.currency && last.amount > 0) facts.push('最近实付 ' + String(last.paid_at).slice(0,10) + '  ' + last.currency + ' ' + Number(last.amount).toFixed(2));
      if (p.bill_hint && selected.includes('bills')) facts.push(p.bill_hint);
      value.textContent = facts.filter(Boolean).join(' · ');
      var pending = sending || running(p);
      tag.textContent = sending ? '提交中' : phases[c.phase] || (p.configured ? active.length ? '已配置' : '已暂停' : '未连接');
      tag.dataset.tone = pending ? 'busy' : c.phase === 'ok' ? 'ok' : ['partial', 'error'].includes(c.phase) ? 'warn' : 'off';
      var stamp = c.updated_at || bal.as_of;
      var reason = p.placeholder ? '请先配置官网地址' : p.why;
      if (p.channels.includes('cli') && !selected.includes('cli')) reason = '';
      note.textContent = [c.note, stamp && stamp.replace('T', ' ').slice(5, 16), reason].filter(Boolean).join(' · ');
      inputs.forEach(function (input) { input.disabled = pending; });
      submit.textContent = pending ? tag.textContent : online.length ? '去官网登录并同步' : desktop ? (p.configured ? '打开 App' : '接入并打开 App') : '保存并同步';
      submit.disabled = needsLedger() || pending || !selected.length || p.placeholder || (online.length && (!domains.length || !state.ego_ready));
      pause.hidden = desktop || !active.length;
      pause.disabled = sending || needsLedger();
      view.hidden = !['ok', 'partial'].includes(c.phase);
      if (local) {
        var r = probe[p.id];
        test.disabled = pending || !active.some(function (ch) { return ch === 'cli' || ch === 'desktop'; }) || (r && r.phase === 'running');
        result.textContent = r ? (r.phase === 'ok' ? r.text : r.title || probeLabel(r).text) : !p.configured ? '保存后可试读本机数据。' : '';
      }
    }
    async function connect(channels) {
      sending = true;
      error.textContent = '';
      draw();
      try {
        if (desktop) {
          if (!p.configured) {
            await post('/api/setup', { products: [p.id], mode: 'append' });
            await refresh();
          }
          var opened = await post('/api/setup/login', { products: [p.id] });
          if (!opened.ok) throw new Error(opened.note || '打开 App 失败');
          return;
        }
        var data = await post('/api/setup/connect', { products: [p.id], channels: channels });
        if (!data.ok) throw new Error(data.error || data.note || '提交失败');
        p.connection = data.connection || {};
        p.configured = true;
        p.enabled_channels = channels;
        inputs.forEach(function (input) { input.checked = channels.includes(input.value); });
        await refresh();
      } catch (err) { error.textContent = err.message; }
      finally { sending = false; draw(); }
    }
    submit.addEventListener('click', function () { connect(chosen()); });
    pause.addEventListener('click', function () { connect([]); });
    draw();
    return function (next) { p = next; draw(); };
  }

  function renderLocal() {
    var host = document.getElementById('quick-local');
    if (!host || !state) return;
    host.textContent = '';
    var names = state.local_clients || [];
    var enabled = state.local_token_usage;
    var fresh = state.repo_data;
    var top = h('div', 'set-head');
    top.appendChild(h('h2', null, '本机 Token 统计'));
    top.appendChild(h('span', 'set-flag ' + (enabled ? 'ok' : ''), enabled ? '已开启' : '未开启'));
    host.appendChild(top);
    var chips = h('div', 'tb-clients');
    names.forEach(function (name) { chips.appendChild(h('span', 'set-flag', name)); });
    host.appendChild(chips);
    host.appendChild(h('p', 'tiny', names.length ? '已发现以上客户端的日志目录。开启后按本月和近 30 天汇总。Claude Code 会在本机匹配桌面 Code 会话标识。网页仅接收用量和来源摘要，不展示会话内容或标识。' : '暂未发现支持的日志目录。使用 WorkBuddy、CodeBuddy、Claude Code 或 Codex 后再来查看。'));
    if (fresh) host.appendChild(h('p', 'tiny', '当前展示示例。继续将在 ' + state.suggested_dir + ' 新建个人账本，不复制示例金额。'));
    var actions = h('div', 'tb-links');
    var status = h('p', 'tiny');
    status.setAttribute('role', 'status');
    function button(label, cls, fn) {
      var b = h('button', cls, label);
      b.type = 'button';
      b.addEventListener('click', fn);
      actions.appendChild(b);
      return b;
    }
    if (enabled) button('查看总账', 'btn', overview);
    var toggle = button(enabled ? '关闭统计' : fresh ? '建个人账本并开启统计' : '开启本机统计', enabled ? 'btn btn-ghost' : 'btn', async function () {
      toggle.disabled = true;
      status.textContent = fresh ? '正在准备个人账本…' : '正在保存本机设置…';
      try {
        if (fresh) {
          var ledger = await post('/api/setup/ledger', {quick_start: true});
          if (!ledger.ledger || !ledger.ledger.ok || ledger.repo_data) throw new Error('请检查账本位置和写入权限，再补齐缺失文件。');
        }
        await post('/api/settings', {local_token_usage: !enabled});
        if (!enabled) { overview(); return; }
        await load(true);
        renderLocal();
      } catch (err) {
        status.textContent = err.message + ' 如已建库，请刷新查看。';
        toggle.disabled = false;
      }
    });
    var extra = h('a', null, '连接产品');
    extra.href = '#/welcome?step=' + (fresh ? 1 : 3);
    extra.textContent = fresh ? '自选账本位置' : extra.textContent;
    actions.appendChild(extra);
    host.appendChild(actions);
    host.appendChild(status);
    var diag = h('div', 'tb-diag', '正在检查登录项…');
    host.appendChild(diag);
    fetch('/api/startup', {cache:'no-store'}).then(function (r) { return r.json(); }).then(function (d) {
      var svc = d.server, col = d.collector;
      var managed = svc.state === 'running' && svc.current;
      var labels = {absent:'未安装', inactive:'已配置，未加载', waiting:'已加载，等待执行', running:'运行中', failed:'上次执行失败', unknown:'无法确认', unsupported:'不适用'};
      diag.textContent = '';
      diag.appendChild(h('b', null, managed ? '面板由 macOS 托管' : '面板在线 · ' + (svc.state === 'running' ? '另有常驻进程' : '登录项' + labels[svc.state])));
      diag.appendChild(h('span', null, '小时采集 · ' + labels[col.state]));
      if (!managed && svc.state !== 'unsupported') diag.appendChild(h('small', null, '当前面板未确认常驻。请保留启动窗口。退出临时实例后，双击「启动 Tokenbook.command」重试。'));
      if (svc.state === 'inactive' || col.state === 'inactive') diag.appendChild(h('small', null, '源码版可在项目目录运行 bash "启动 Tokenbook.command" --repair-login。若提示有旧版配置，请先核对旧版登录项。'));
      if (col.state === 'failed') diag.appendChild(h('small', null, '查看 ~/Library/Logs/tokenbook/collector.log 排查上次失败。'));
    }).catch(function () { diag.textContent = '无法检查登录项，仍可在本机查看用量。'; });
  }

  function mountSettingsPage() {
    var host = document.getElementById("setup-page");
    if (!host) return;
    load(true)
      .then(function () {
        mountPicker(host);
        renderLocal();
        // 账本缺文件/缺条目时，设置页也要能补——导引只有第一次会走，
        // 换机器、加了新产品之后，人更可能回到设置页。
        var ledgerHost = document.getElementById("ledger-state");
        if (ledgerHost) {
          ledgerHost.textContent = "";
          renderLedgerFix(ledgerHost);
        }
        setSidebarCount(state.configured_count);
      })
      .catch(function (err) {
        host.textContent = "";
        var box = h("div", "setup-banner");
        box.textContent = err.message || "读取产品目录失败";
        host.appendChild(box);
      });
    var discHost = document.getElementById("discover-page");
    if (discHost) renderDiscoverPanel(discHost, { autoScan: true });
    var profHost = document.getElementById("profile-transfer-root");
    if (profHost) renderProfileTransfer(profHost);
  }

  // ---------------------------------------------------------------- 本机扫描 & 零密钥换机迁移
  var discCache = null;

  function loadDiscover(force) {
    if (discCache && !force) return Promise.resolve(discCache);
    return fetch("/api/discover", { headers: { Accept: "application/json" } })
      .then(function (res) {
        if (!res.ok) throw new Error("扫描本机失败（HTTP " + res.status + "）");
        return res.json();
      })
      .then(function (data) {
        discCache = data;
        return data;
      });
  }

  function renderDiscoverPanel(host, opts) {
    opts = opts || {};
    var pickedSvc = {};   // url -> {name, url}
    var pickedJob = {};   // label -> {label, name}
    var busyApply = false;

    function drawLoading() {
      host.textContent = "";
      host.appendChild(h("p", "tiny", "正在扫描本机监听端口与系统定时任务（只读，不改动任何文件）…"));
    }

    function draw(data) {
      host.textContent = "";
      var sum = data.summary || {};

      var top = h("div", "disc-top");
      var stats = h("div", "disc-stats");
      stats.appendChild(h("span", "disc-pill", "已监控服务 " + (sum.monitored_services || 0) + " · 新发现 " + Math.max(0, (data.services || []).filter(function (s) { return !s.monitored; }).length)));
      stats.appendChild(h("span", "disc-pill", "已归类任务 " + (sum.configured_jobs || 0) + " · 未归类 " + (data.jobs || []).filter(function (j) { return !j.configured; }).length));
      top.appendChild(stats);

      var rescan = h("button", "btn btn-ghost btn-sm", "重新扫描本机");
      rescan.type = "button";
      rescan.addEventListener("click", function () {
        drawLoading();
        loadDiscover(true).then(draw).catch(drawErr);
      });
      top.appendChild(rescan);
      host.appendChild(top);

      // 1) 本机 HTTP 服务
      var svcBox = h("div", "disc-sec");
      svcBox.appendChild(h("div", "disc-sec-h", "1. 本机 HTTP 服务探活（写入 ops.json）"));
      var svcs = data.services || [];
      var monList = data.configured_services || [];

      if (monList.length) {
        var monWrap = h("div", "disc-mon-list");
        monList.forEach(function (m) {
          var chip = h("span", "disc-mon-chip");
          chip.appendChild(h("b", null, m.name));
          chip.appendChild(h("code", null, m.url));
          var rm = h("button", "disc-mon-rm", "×");
          rm.type = "button";
          rm.title = "停止监控这个服务";
          rm.addEventListener("click", function () {
            post("/api/discover/apply", { remove_service_urls: [m.url] })
              .then(function (r) {
                if (typeof window.mmToast === "function") window.mmToast(r.message || "已移除");
                return loadDiscover(true).then(draw);
              })
              .catch(function (e) {
                if (typeof window.mmToast === "function") window.mmToast(e.message || "移除失败");
              });
          });
          chip.appendChild(rm);
          monWrap.appendChild(chip);
        });
        svcBox.appendChild(monWrap);
      }

      var newSvcs = svcs.filter(function (s) { return !s.monitored; });
      if (newSvcs.length) {
        var list = h("div", "disc-list");
        newSvcs.forEach(function (s) {
          var row = h("label", "disc-row");
          var cb = h("input");
          cb.type = "checkbox";
          cb.checked = !!pickedSvc[s.url];
          cb.addEventListener("change", function () {
            if (cb.checked) pickedSvc[s.url] = { name: s.suggested_name, url: s.url };
            else delete pickedSvc[s.url];
            updateApplyBtn();
          });
          row.appendChild(cb);
          var info = h("span", "disc-info");
          info.appendChild(h("b", null, s.suggested_name));
          info.appendChild(h("code", null, s.url));
          row.appendChild(info);
          var tag = h("span", "setup-tag", "HTTP " + (s.http_code || 200));
          tag.setAttribute("data-tone", (s.http_code >= 200 && s.http_code < 400) ? "ok" : "warn");
          row.appendChild(tag);
          list.appendChild(row);
        });
        svcBox.appendChild(list);
      } else {
        svcBox.appendChild(h("p", "tiny", "本机没有未监控的本地 Web 服务。也可以在下面手动补一条地址。"));
      }

      // 手动加一条服务
      var addRow = h("div", "disc-add");
      var nameIn = h("input");
      nameIn.type = "text";
      nameIn.placeholder = "服务名（如：我的后端）";
      nameIn.maxLength = 40;
      var urlIn = h("input");
      urlIn.type = "url";
      urlIn.placeholder = "http://127.0.0.1:8080/health";
      var addBtn = h("button", "btn btn-ghost btn-sm", "添加服务");
      addBtn.type = "button";
      addBtn.addEventListener("click", function () {
        var u = (urlIn.value || "").trim();
        var n = (nameIn.value || "").trim() || u;
        if (!/^https?:\/\//i.test(u)) {
          if (typeof window.mmToast === "function") window.mmToast("地址需要以 http:// 或 https:// 开头");
          return;
        }
        addBtn.disabled = true;
        post("/api/discover/apply", { services: [{ name: n, url: u }] })
          .then(function (r) {
            if (typeof window.mmToast === "function") window.mmToast(r.message || "已添加服务");
            nameIn.value = "";
            urlIn.value = "";
            return loadDiscover(true).then(draw);
          })
          .catch(function (e) {
            addBtn.disabled = false;
            if (typeof window.mmToast === "function") window.mmToast(e.message || "添加失败");
          });
      });
      addRow.appendChild(nameIn);
      addRow.appendChild(urlIn);
      addRow.appendChild(addBtn);
      svcBox.appendChild(addRow);
      host.appendChild(svcBox);

      // 2) 本机定时任务
      var jobBox = h("div", "disc-sec");
      jobBox.appendChild(h("div", "disc-sec-h", "2. 本机定时任务归类（写入 schedule-meta.json）"));
      var ungrouped = (data.jobs || []).filter(function (j) { return !j.configured; });
      if (ungrouped.length) {
        var jlist = h("div", "disc-list");
        ungrouped.slice(0, 20).forEach(function (j) {
          var row = h("label", "disc-row");
          var cb = h("input");
          cb.type = "checkbox";
          cb.checked = !!pickedJob[j.label];
          cb.addEventListener("change", function () {
            if (cb.checked) pickedJob[j.label] = { label: j.label, name: j.name };
            else delete pickedJob[j.label];
            updateApplyBtn();
          });
          row.appendChild(cb);
          var info = h("span", "disc-info");
          info.appendChild(h("b", null, j.name));
          info.appendChild(h("code", null, j.label));
          row.appendChild(info);
          var tag = h("span", "setup-tag", j.schedule || "定时");
          tag.setAttribute("data-tone", "off");
          row.appendChild(tag);
          jlist.appendChild(row);
        });
        jobBox.appendChild(jlist);
      } else {
        jobBox.appendChild(h("p", "tiny", "本机发现的个人定时任务都已经归类好了，可直接去「任务」页查看。"));
      }
      host.appendChild(jobBox);

      // 底部确认栏
      var foot = h("div", "disc-foot");
      var applyBtn = h("button", "btn", "一键纳入监控");
      applyBtn.type = "button";
      function updateApplyBtn() {
        var n = Object.keys(pickedSvc).length + Object.keys(pickedJob).length;
        applyBtn.disabled = busyApply || n === 0;
        applyBtn.textContent = n ? ("将已选 " + n + " 项纳入监控") : "勾选上方项目即可纳入监控";
      }
      applyBtn.addEventListener("click", function () {
        var svcsOut = Object.keys(pickedSvc).map(function (k) { return pickedSvc[k]; });
        var jobsOut = Object.keys(pickedJob).map(function (k) { return pickedJob[k]; });
        if (!svcsOut.length && !jobsOut.length) return;
        busyApply = true;
        updateApplyBtn();
        post("/api/discover/apply", { services: svcsOut, jobs: jobsOut })
          .then(function (r) {
            busyApply = false;
            pickedSvc = {};
            pickedJob = {};
            if (typeof window.mmToast === "function") window.mmToast(r.message || "已纳入监控");
            return loadDiscover(true).then(draw);
          })
          .catch(function (e) {
            busyApply = false;
            updateApplyBtn();
            if (typeof window.mmToast === "function") window.mmToast(e.message || "保存失败");
          });
      });
      updateApplyBtn();
      foot.appendChild(applyBtn);
      if (opts.onNext) {
        var nextBtn = h("button", "btn btn-ghost", "下一步");
        nextBtn.type = "button";
        nextBtn.addEventListener("click", opts.onNext);
        foot.appendChild(nextBtn);
      }
      host.appendChild(foot);
    }

    function drawErr(err) {
      host.textContent = "";
      var b = h("div", "setup-banner");
      b.textContent = (err && err.message) || "扫描本机失败";
      host.appendChild(b);
    }

    if (opts.autoScan) {
      drawLoading();
      loadDiscover(false).then(draw).catch(drawErr);
    } else {
      host.textContent = "";
      var start = h("button", "btn", "扫描本机服务与定时任务");
      start.type = "button";
      start.addEventListener("click", function () {
        drawLoading();
        loadDiscover(true).then(draw).catch(drawErr);
      });
      host.appendChild(start);
    }
  }

  function renderProfileTransfer(host) {
    host.textContent = "";
    var row = h("div", "disc-transfer");
    var exp = h("a", "btn btn-ghost", "导出配置清单（零密钥）");
    exp.href = "/api/profile/export?download=1";
    exp.download = "tokenbook-profile.json";

    var impBtn = h("button", "btn btn-ghost", "导入配置清单");
    impBtn.type = "button";
    var fileIn = h("input");
    fileIn.type = "file";
    fileIn.accept = ".json,application/json";
    fileIn.style.display = "none";

    var status = h("p", "tiny disc-transfer-msg", "导出的 tokenbook-profile.json 只含产品清单、服务探活地址和任务分组，不含任何 API Key、Cookie 或飞书 Webhook。换电脑时直接导入即可。");

    impBtn.addEventListener("click", function () { fileIn.click(); });
    fileIn.addEventListener("change", function () {
      var f = fileIn.files && fileIn.files[0];
      if (!f) return;
      var reader = new FileReader();
      reader.onload = function () {
        try {
          var parsed = JSON.parse(String(reader.result || "{}"));
          impBtn.disabled = true;
          impBtn.textContent = "导入中…";
          post("/api/profile/import", parsed)
            .then(function (res) {
              impBtn.disabled = false;
              impBtn.textContent = "导入配置清单";
              var im = (res && res.imported) || {};
              var msg = "导入完成：产品 +" + (im.products_added || 0) + "，服务 +" + (im.services_added || 0) + "，定时任务 +" + (im.jobs_added || 0) + "。";
              if (res && res.next_steps && res.next_steps.length) {
                msg += " 下一步：" + res.next_steps[0];
              }
              status.textContent = msg;
              if (typeof window.mmToast === "function") window.mmToast("配置清单已导入");
              discCache = null;
              load(true).then(function () {
                var pHost = document.getElementById("setup-page");
                if (pHost) mountPicker(pHost);
                var dHost = document.getElementById("discover-page");
                if (dHost) renderDiscoverPanel(dHost, { autoScan: true });
              });
            })
            .catch(function (e) {
              impBtn.disabled = false;
              impBtn.textContent = "导入配置清单";
              status.textContent = "导入失败：" + (e.message || "未知错误");
            });
        } catch (err) {
          status.textContent = "不是合法的 JSON 文件：" + err.message;
        }
      };
      reader.readAsText(f);
      fileIn.value = "";
    });

    row.appendChild(exp);
    row.appendChild(impBtn);
    row.appendChild(fileIn);
    host.appendChild(row);
    host.appendChild(status);
  }

  // ---------------------------------------------------------------- 导引
  // 按当前账本与同步状态推断步骤，保留显式步骤链接。
  //
  // 「名字」必须排第一：账本要记「这是谁的库」，界面要显示「谁在看」，
  // 两处都靠它。留空就用占位的「用户」，但那样归属那一行等于没写。
  var STEPS = [
    { key: "who", title: "先写下你的名字", lead: "只存在本机配置里，不上传、不联网。账本靠它认主人。" },
    { key: "ledger", title: "建你自己的账本", lead: "一个目录就是你的数据库：跟代码分开，余额只从这个目录来。" },
    { key: "products", title: "发现产品", lead: "本机线索仅供参考，选择产品后再授权同步。" },
    { key: "login", title: "连接产品", lead: "确认各产品的同步范围，登录后自动进行首次采集。" },
    { key: "monitor", title: "扫服务与定时任务", lead: "自动扫出本机正在跑的 Web 服务和定时任务，打勾确认就纳入监控，不用手改 JSON。" },
    { key: "run", title: "同步状态与备份", lead: "可随时在设置中调整同步范围或暂停自动采集。" },
  ];

  var guide = { step: 0 };

  function stepIndex(key) {
    for (var i = 0; i < STEPS.length; i += 1) if (STEPS[i].key === key) return i;
    return 0;
  }

  function stepDone(i) {
    if (!state) return false;
    var key = STEPS[i] && STEPS[i].key;
    if (key === "who") return !!(state.identity && state.identity.named);
    if (key === "ledger") return !!(state.data_source && state.data_source.ok && state.data_source.source !== "repo");
    if (key === "products") return configuredProducts().length > 0;
    if (key === "login") return configuredProducts().some(function (p) {
      return ['ok', 'partial'].includes((p.connection || {}).phase) || (probe[p.id] || {}).phase === 'ok';
    });
    return false;
  }

  function currentStep() {
    // 首次进来直接落在第一个没做完的步骤；已经配好的人打开导引，落在试读那一步最有用。
    var i = 0;
    while (i < STEPS.length && stepDone(i)) i += 1;
    return Math.min(i, STEPS.length - 1);
  }

  function guideShell(root) {
    root.textContent = "";
    var rail = h("div", "guide-rail");
    root.appendChild(rail);
    // 手机上胶囊要横向拖才看得全，用一行进度字替掉（rail 在窄屏是 display:none）。
    var prog = h("div", "guide-progress");
    root.appendChild(prog);
    var body = h("div", "guide-body");
    root.appendChild(body);

    function paint() {
      if (!root.isConnected) return;
      history.replaceState(null, '', '#/welcome?step=' + guide.step);
      var quick = document.getElementById('quick-local');
      if (quick && guide.step === stepIndex('login')) root.after(quick);
      else if (quick) root.before(quick);
      rail.textContent = "";
      prog.textContent = "";
      prog.appendChild(h("b", null, "第 " + (guide.step + 1) + " 步 / " + STEPS.length));
      prog.appendChild(h("span", null, STEPS[guide.step].title));
      STEPS.forEach(function (s, i) {
        var item = h("button", "guide-pill");
        item.type = "button";
        var done = stepDone(i);
        item.setAttribute("data-state", i === guide.step ? "active" : (done ? "done" : "todo"));
        var num = h("span", "gp-num", done && i !== guide.step ? "✓" : String(i + 1));
        item.appendChild(num);
        item.appendChild(h("span", "gp-title", s.title));
        item.addEventListener("click", function () { guide.step = i; paint(); });
        rail.appendChild(item);
      });
      body.textContent = "";
      var head = h("div", "guide-head");
      head.appendChild(h("h2", null, STEPS[guide.step].title));
      head.appendChild(h("p", null, STEPS[guide.step].lead));
      body.appendChild(head);
      ({ who: stepWho, ledger: stepLedger, products: stepProducts, login: stepLogin, monitor: stepMonitor, run: stepRun })[STEPS[guide.step].key](body, paint);
    }
    paint();
  }

  // ------------------------------------------------------- 账本补全（导引/设置共用）
  // 新人拿到的是一台空机器：目录里什么都没有，页面只会说「读不到账本」。
  // 这里能一键把结构补上——但只补结构，不搬示例数据：示例账本里是别人的余额，
  // 拷过来等于让人对着假数字做决定，对一个账本项目来说是最坏的开局。
  function ledgerPlan() {
    var files = state.ledger_files || [];
    var missing = files.filter(function (f) { return !f.present; });
    var have = typeof state.ledger_items === "number" ? state.ledger_items : 0;
    var want = state.ledger_expected || 0;
    return { files: files, missing: missing, have: have, want: want, short: Math.max(0, want - have) };
  }

  function renderLedgerFix(host) {
    var plan = ledgerPlan();
    if (!plan.missing.length && !plan.short) return false;

    var box = h("div", "guide-block guide-files");
    var title = plan.missing.length
      ? "这个目录里还缺 " + plan.missing.length + " 个文件"
      : "账本里还缺 " + plan.short + " 个账户";
    box.appendChild(h("b", null, title));
    var chips = h("div", "gf-row");
    plan.files.forEach(function (f) {
      var line = h("span", "gf");
      line.setAttribute("data-ok", f.present ? "1" : "0");
      line.appendChild(h("i"));
      line.appendChild(h("code", null, f.name));
      chips.appendChild(line);
    });
    box.appendChild(chips);

    var row = h("div", "guide-fix-row");
    var btn = h("button", "btn", plan.missing.length ? "生成账本骨架" : "补齐账户条目");
    btn.type = "button";
    btn.addEventListener("click", function () {
      btn.disabled = true;
      var label = btn.textContent;
      btn.textContent = "生成中";
      post("/api/setup/ledger", {})
        .then(function (res) {
          var led = (res && res.ledger) || {};
          var made = (led.created || []).length;
          var added = led.items_added || 0;
          var msg = made
            ? "写了 " + made + " 个文件" + (added ? "，登记 " + added + " 个账户" : "")
            : "账本已经是完整的，没有改动";
          if (typeof window.mmToast === "function") window.mmToast(msg);
          // 整个壳子都跟着「账本有没有」变，手工重画容易留一半旧状态，直接重载。
          window.setTimeout(function () { window.location.reload(); }, 700);
        })
        .catch(function (err) {
          btn.disabled = false;
          btn.textContent = label;
          var note = h("p", "tiny");
          note.style.color = "var(--red)";
          note.textContent = err.message || "生成失败";
          row.appendChild(note);
        });
    });
    row.appendChild(btn);
    row.appendChild(h("span", "tiny", plan.missing.length
      ? "只写空结构，不写任何余额：数字要等第一轮采集。"
      : "清单里 " + plan.want + " 个产品、账本里 " + plan.have + " 个；补上的先记「未核验」。"));
    box.appendChild(row);
    host.appendChild(box);
    return true;
  }

  function ownerText(src) {
    var o = (src && src.owner) || {};
    if (!o.user) return "";
    var who = (o.name && o.name !== o.user) ? o.name + "（" + o.user + "）" : o.user;
    return o.host ? who + " · " + o.host : who;
  }

  // 第一步：你是谁。不预填任何人的名字——预填等于把作者的身份发给每个下载的人。
  function stepWho(body, paint) {
    var who = state.identity || {};
    var named = !!who.named;
    var box = h("div", "guide-block guide-who");

    var card = h("div", "who-card");
    var av = h("span", "who-avatar", named ? (who.avatar_initial || "用") : "你");
    card.appendChild(av);

    var field = h("div", "who-field");
    var label = h("label", "who-label", "别人怎么称呼你");
    label.setAttribute("for", "guide-name");
    field.appendChild(label);
    var input = h("input");
    input.type = "text";
    input.id = "guide-name";
    input.maxLength = 40;
    input.autocomplete = "nickname";
    input.spellcheck = false;
    input.placeholder = "比如 阿岚、老王、Lily";
    input.value = named ? (who.display_name || "") : "";
    field.appendChild(input);
    field.appendChild(h("p", "tiny", "用在侧栏头像、账本的归属那一行。想改随时能在设置页改。"));
    card.appendChild(field);
    box.appendChild(card);

    function initialOf(text) {
      var t = String(text || "").trim();
      if (!t) return "你";
      var ch = t.slice(0, 1);
      return /^[A-Za-z]$/.test(ch) ? ch.toUpperCase() : ch;
    }
    function sync() {
      av.textContent = initialOf(input.value);
      var same = named && input.value.trim() === (who.display_name || "");
      save.disabled = !input.value.trim() || same;
      save.textContent = same ? "已保存，下一步" : (named ? "保存新名字" : "保存，下一步");
    }

    var row = h("div", "guide-next");
    var save = h("button", "btn", named ? "保存新名字" : "保存，下一步");
    save.type = "button";
    save.addEventListener("click", function () {
      var name = input.value.trim();
      if (!name) { input.focus(); return; }
      // 名字没变就是「下一步」：别为了走一步写一次配置。
      if (named && name === (who.display_name || "")) { guide.step = stepIndex("ledger"); paint(); return; }
      save.disabled = true;
      save.textContent = "保存中";
      post("/api/settings", { display_name: name, avatar_initial: "" })
        .then(function (data) {
          if (typeof window.mmApplyIdentity === "function") window.mmApplyIdentity(data);
          if (typeof window.mmToast === "function") window.mmToast("记住了：" + name);
          return load(true).then(function () {
            guide.step = stepIndex("ledger");
            paint();
          });
        })
        .catch(function (err) {
          save.disabled = false;
          sync();
          var note = h("p", "tiny");
          note.style.color = "var(--red)";
          note.textContent = err.message || "保存失败";
          box.appendChild(note);
        });
    });
    row.appendChild(save);
    box.appendChild(row);
    box.appendChild(h("p", "tiny", "只写进本机 ~/.config/tokenbook/config.json（权限 600）。没有账号体系，也不会上传到任何服务器。"));

    input.addEventListener("input", sync);
    sync();
    body.appendChild(box);
    setTimeout(function () { try { input.focus(); } catch (e) {} }, 30);
  }

  function stepLedger(body, paint) {
    var src = state.data_source || {};
    var mine = !!(src.ok && src.source !== "repo");
    var typed = (src.dir && src.source !== "repo") ? (src.display_dir || src.dir) : "";
    var suggested = state.suggested_dir || "~/tokenbook-ledger";
    var files = state.ledger_files || [];
    var have = files.filter(function (f) { return f.present; }).length;
    var accounts = typeof state.ledger_items === "number" ? state.ledger_items : 0;

    var box = h("div", "guide-block guide-ledger");
    var flag = h("p", "guide-flag");
    flag.setAttribute("data-tone", mine ? "ok" : "warn");
    flag.textContent = mine
      ? "你的账本：" + typed
      : (src.source === "repo"
        ? "现在读的是仓库里的示例账本——数字都是演示，不是你的。"
        : (src.reason || "账本位置未知"));
    box.appendChild(flag);

    if (mine) {
      var facts = [];
      facts.push(ownerText(src) ? "归属 " + ownerText(src) : "归属未登记");
      facts.push("文件 " + have + "/" + files.length);
      facts.push("账户 " + accounts + " 条");
      box.appendChild(h("p", "guide-owner", facts.join(" · ")));
    }

    var row = h("div", "set-input-row");
    var input = h("input");
    input.type = "text";
    input.id = "guide-dir";
    input.spellcheck = false;
    input.value = mine ? typed : suggested;
    input.placeholder = suggested;
    row.appendChild(input);

    var save = h("button", "btn", mine ? "换到别的目录" : "在这里建我的账本");
    save.type = "button";
    var label = save.textContent;
    // 输入框里还是当前目录时，这个按钮点了也只会重跑一次同样的初始化。
    function syncBtn() {
      if (save.dataset.busy === "1") return;
      var same = mine && input.value.trim() === typed;
      save.disabled = same;
      save.textContent = same ? "就是这个目录" : label;
    }
    input.addEventListener("input", syncBtn);
    syncBtn();
    save.addEventListener("click", function () {
      var dir = input.value.trim();
      if (!dir) { input.focus(); return; }
      save.dataset.busy = "1";
      save.disabled = true;
      save.textContent = "正在建…";
      post("/api/setup/ledger", { data_dir: dir })
        .then(function (res) {
          var led = (res && res.ledger) || {};
          var made = (led.created || []).length;
          if (typeof window.mmToast === "function") {
            window.mmToast(made
              ? "账本已建好：" + ((res.data_source && res.data_source.display_dir) || res.data_dir || dir) + "（" + made + " 个文件）"
              : "已连到这份账本：" + ((res.data_source && res.data_source.display_dir) || res.data_dir || dir));
          }
          load(true).then(function () {
            renderLocal();
            guide.step = stepIndex("products");
            paint();
          });
        })
        .catch(function (err) {
          save.dataset.busy = "0";
          save.disabled = false;
          save.textContent = label;
          flag.setAttribute("data-tone", "bad");
          flag.textContent = err.message || "建库失败";
        });
    });
    row.appendChild(save);
    box.appendChild(row);

    box.appendChild(h("p", "tiny", mine
      ? "换目录只改指向：旧账本原样留在原处，不搬、不删。"
      : "会在这个目录写下 6 个空文件和一句归属标记；余额一律「未核验」，等第一轮采集才填数字。"));
    body.appendChild(box);

    // 目录指对了、文件不全时，页面只会说「读不到账本」——不说缺哪个。
    // 逐项列出来，比让新人对着一片空白猜要好。
    renderLedgerFix(body);

    var next = h("div", "guide-next");
    var skip = h("button", "btn btn-ghost", "已经配好了，下一步");
    skip.type = "button";
    skip.addEventListener("click", function () { guide.step = stepIndex("products"); paint(); });
    next.appendChild(skip);
    body.appendChild(next);
  }

  function probeLabel(r) {
    if (!r) return { tone: "todo", text: "未试读" };
    if (r.phase === "running") return { tone: "busy", text: "正在读…" };
    if (r.phase === "ok") return { tone: "ok", text: r.text };
    if (r.phase === "login") return { tone: "warn", text: "需要登录" };
    if (r.phase === "fail") return { tone: "warn", text: r.text || "没读到" };
    return { tone: "todo", text: "未试读" };
  }

  function applyProbe(id, r) {
    r = r || {};
    if (r.needs_login) {
      probe[id] = { phase: "login", title: r.note || "" };
    } else if (r.status === "已核验" && r.value != null) {
      probe[id] = { phase: "ok", text: "读到 " + fmtNum(r.value) + (r.unit ? " " + r.unit : ""), title: r.note || "" };
    } else {
      probe[id] = { phase: "fail", text: r.note ? String(r.note).slice(0, 18) : "未核验", title: r.note || "" };
    }
  }

  function runProbe(id, done) {
    probe[id] = { phase: "running" };
    if (typeof done === "function") done();
    post("/api/setup/probe", { products: [id] })
      .then(function (data) { applyProbe(id, (data.results || [])[0]); })
      .catch(function (err) { probe[id] = { phase: "fail", text: "试读失败", title: err.message || "" }; })
      .then(function () { if (typeof done === "function") done(); });
  }

  function stepProducts(body, paint) {
    var list = state.products.filter(function (p) { return !p.retired && found(p); });
    var box = body.appendChild(h('div', 'guide-block'));
    if (!list.length) box.appendChild(h('p', 'tiny', '暂未发现产品，可从完整目录中选择。'));
    list.forEach(function (p) {
      box.appendChild(h('p', 'tiny', p.name + ' · ' + ((p.detected || []).join('、') || '已配置')));
    });
    var go = box.appendChild(h('button', 'btn', '选择同步范围并连接'));
    go.addEventListener('click', function () { guide.step = stepIndex('login'); paint(); });
  }

  function stepLogin(body, paint) {
    mountPicker(body.appendChild(h('div')));
    var next = body.appendChild(h('div', 'guide-next'));
    var go = next.appendChild(h('button', 'btn btn-ghost', '下一步 · 服务与定时任务'));
    go.addEventListener('click', function () { guide.step = stepIndex('monitor'); paint(); });
  }

  function stepMonitor(body, paint) {
    var wrap = h("div", "guide-block");
    renderDiscoverPanel(wrap, {
      autoScan: true,
      onNext: function () { guide.step = stepIndex("run"); paint(); },
    });
    body.appendChild(wrap);
  }

  function stepRun(body, paint) {
    var box = body.appendChild(h('div', 'guide-block'));
    box.appendChild(h('b', null, syncText()));
    if (!state.auto_sync) {
      var cmd = 'bash tools/collector/install_schedule.sh';
      var bar = box.appendChild(h('div', 'setup-cmd'));
      bar.appendChild(h('code', null, cmd));
      bar.appendChild(copyButton(cmd, '复制安装命令'));
    }

    var box3 = h("div", "guide-block");
    box3.appendChild(h("b", null, "换电脑一键迁移（可选）"));
    var profWrap = h("div");
    renderProfileTransfer(profWrap);
    box3.appendChild(profWrap);
    body.appendChild(box3);

    var next = h("div", "guide-next");
    var done = h("button", "btn", "回到总账");
    done.type = "button";
    done.addEventListener("click", function () {
      try { localStorage.setItem("mm-guide-done", "1"); } catch (e) { /* 隐私模式：不记也不影响用 */ }
      overview();
    });
    var toSettings = h("button", "btn btn-ghost", "去设置页");
    toSettings.type = "button";
    toSettings.addEventListener("click", function () { location.hash = "#/settings"; });
    next.appendChild(done);
    next.appendChild(toSettings);
    body.appendChild(next);
  }

  function mountGuide() {
    var root = document.getElementById("guide-root");
    if (!root) return;
    load(true)
      .then(function () {
        // ?step=N 可以直接落到第 N 步：排查「他卡在哪一步」时，让对方把这个链接发过来就行。
        renderLocal();
        var _q = new URLSearchParams(location.hash.split('?')[1] || location.search).get('step');
        guide.step = _q != null ? Math.min(STEPS.length - 1, Math.max(0, Number(_q) || 0)) : currentStep();
        guideShell(root);
        setSidebarCount(state.configured_count);
      })
      .catch(function (err) {
        root.textContent = "";
        var box = h("div", "setup-banner");
        box.textContent = err.message || "读取本机状态失败";
        root.appendChild(box);
      });
  }

  // ---------------------------------------------------------------- 启动
  function mount(skipPicker, skipGuide) {
    if (state) setSidebarCount(state.configured_count);
    if (!skipPicker && document.getElementById("setup-page")) mountSettingsPage();
    if (!skipGuide && document.getElementById("guide-root")) mountGuide();
  }

  document.addEventListener("mm:page", function (e) {
    var page = e.detail && e.detail.page;
    if (page === "settings") mount(false, true);
    else if (page === "welcome") mount(true, false);
  });

  function firstRun() {
    // 没配过任何产品、也没走过导引：直接把人放到导引里，不要让他对着示例账本猜。
    var pristine = !location.hash || location.hash === "#/overview" || location.hash === "#/";
    if (!pristine) return;
    load(false).then(function () {
      // 读的是仓库自带示例账本时不要拦：示例本身就是要给人看的东西。
      // 之前 clone 下来先撞一堵导引墙，README 里那张图和实际打开看到的不一样。
      var src = (state && state.data_source) || {};
      if (src.source === "repo") { setSidebarCount(0); return; }
      if (state.local_token_usage || (state.configured_count || 0) > 0) { setSidebarCount(state.configured_count); return; }
      var done = false;
      try { done = localStorage.getItem("mm-guide-done") === "1"; } catch (e) { done = false; }
      if (done) { setSidebarCount(0); return; }
      location.hash = "#/welcome";
    }).catch(function () { /* 读不到就不拦人，页面照常显示 */ });
  }

  function boot() {
    load(false).then(function () { setSidebarCount(state.configured_count); }).catch(function () {});
    // ?setup=1 是旧链接的入口，转到设置页，别让老书签落到 404。
    if (new URLSearchParams(location.search).get("setup") === "1") {
      setTimeout(function () { location.hash = "#/settings"; }, 0);
      return;
    }
    setTimeout(firstRun, 300);
  }

  window.mmSetup = { open: function () { location.hash = "#/settings"; }, state: function () { return state; } };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
