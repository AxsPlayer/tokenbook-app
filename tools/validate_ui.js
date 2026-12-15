const fs = require('fs'), vm = require('vm'), assert = require('assert'), path = require('path'), os = require('os');

// 可通过 MODEL_DATA_DIR 显式指定其他测试数据。
function resolveDataDir() {
  if (process.env.MODEL_DATA_DIR) return process.env.MODEL_DATA_DIR;
  // 默认只读取合成样本，避免把用户的账本字段写入测试日志。
  return path.join(__dirname, '..', 'tests', 'fixtures', 'ui');
}
const DATA = resolveDataDir();
const NEEDED = ['snapshot', 'software', 'billing', 'comparisons', 'canonical'];
const missing = NEEDED.filter((n) => !fs.existsSync(path.join(DATA, n + '.json')));
if (missing.length) {
  console.log(`跳过界面回归：${DATA} 缺少 ${missing.join(', ')}。`);
  console.log('（数据目录未就绪或本机配置未写入时属预期；数据目录就绪后重跑即可。）');
  process.exit(0);
}

const nodes = new Map();
function el(id) {
  if (!nodes.has(id)) {
    // classList 得是真的：侧栏「目录快照」靠 toggle 标旧，桩缺了它整页渲染会抛错，
    // 而抛错被 render 的 try/catch 吞掉后，断言拿到的是上一页的 HTML——测试就假绿了。
    const classes = new Set();
    nodes.set(id, {
      innerHTML: '', hidden: true, style: {}, textContent: '', title: '',
      focus() {}, querySelector() { return { focus() {} }; },
      classList: {
        add(c) { classes.add(c); },
        remove(c) { classes.delete(c); },
        contains(c) { return classes.has(c); },
        toggle(c, on) { if (on === undefined ? !classes.has(c) : on) classes.add(c); else classes.delete(c); },
      },
    });
  }
  return nodes.get(id);
}
const document = {
  title: '',
  getElementById: el,
  documentElement: { setAttribute() {}, removeAttribute() {} },
  querySelectorAll() { return []; },
  querySelector() { return null; },
  addEventListener() {},
  dispatchEvent() { return true; },
  body: { addEventListener() {}, style: {}, dataset: {}, setAttribute() {} },
  activeElement: null,
};
// replaceState 必须真的改 hash：旧链接的重定向是靠它完成的，桩成空函数
// 等于「重定向测试」什么都没测。
const loc = { hash: '#/overview', search: '' };
const hist = { replaceState(_state, _title, url) { const i = String(url).indexOf('#'); loc.hash = i >= 0 ? String(url).slice(i) : ''; } };
const context = vm.createContext({
  document, console,
  localStorage: { getItem() { return 'light'; }, setItem() {} },
  location: loc,
  history: hist,
  window: { scrollTo() {}, scrollY: 0, addEventListener() {} },
  setTimeout, clearTimeout, setInterval: () => ({ unref() {} }), clearInterval() {},
  URLSearchParams, Intl, Map, Set,
  // boot() 会拉 /api/meta；没有 fetch 时它拒在 async 里变成 unhandled rejection，
  // 断言全过、进程却 exit 1——那种「绿着退失败」最容易被忽略成噪音。
  // 给一个永不落地的 Promise：这里测的是同步渲染，boot 让它挂着就行（挂着的 Promise 不占事件循环）。
  fetch: () => new Promise(() => {}),
  CustomEvent: class { constructor(type, init) { this.type = type; this.detail = (init || {}).detail; } },
});
vm.runInContext(fs.readFileSync('web/app.js', 'utf8'), context);
// 免费额度目录是独立文件，页面没加载它只会渲染成空壳——所以这里必须一起喂进去，
// 否则「羊毛页有内容」的断言会因为 offers.js 没被加载而假绿。
vm.runInContext(fs.readFileSync('web/offers.js', 'utf8'), context);
// 定时任务页是独立文件；不喂进来，render() 走到 #/schedule 时会少一个函数，
// 而错误会被 render 的 try/catch 吞掉，测试反而看不到。
vm.runInContext(fs.readFileSync('web/schedule.js', 'utf8'), context);
vm.runInContext(fs.readFileSync('web/operate.js', 'utf8').replace(/\nbind\(\);\nboot\(\);\s*$/, ''), context);
// B 方案的总账 / 任务页是独立文件。不喂进来的话 render() 会走回退分支，
// 断言全过，但真实页面上跑的那份代码一行都没测到。
vm.runInContext(fs.readFileSync('web/ledger.js', 'utf8'), context);
vm.runInContext(fs.readFileSync('web/tasks.js', 'utf8'), context);
vm.runInContext(fs.readFileSync('web/perks.js', 'utf8'), context);
vm.runInContext(fs.readFileSync('web/models.js', 'utf8'), context);
// 评估页也是独立文件；不喂进来 render() 会走回退分支，测的就不是真页面。
vm.runInContext(fs.readFileSync('web/eval.js', 'utf8'), context);
// 运维三页（今天 / 服务 / 任务页上半屏）。不喂进来，任务页会退回旧的上半屏，断言测的就不是真页面。
vm.runInContext(fs.readFileSync('web/ops.js', 'utf8'), context);
// 仓库自带的示例账本把时间写成相对记号（example:-90m / example:+90d），服务端
// 打开时会改写成绝对北京时间；这里没有服务端，得自己换算，否则「积分分批到期」
// 这类按时刻算的渲染在示例账本上整块不出现，断言就成了「结构不存在」的假红。
// 只动时间字段，真实账本里的 ISO 原样保留（与 server.py 的 materialize_example_dues 同义）。
const EXAMPLE_DUE_RE = /^example:([+-])(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?$/;
const TIME_KEYS = new Set([
  'expires_at', 'reset_at', 'starts_at', 'verified_at', 'as_of', 'checked_at',
  'verification_checked_at', 'auto_renew_checked_at',
]);
function materializeExampleDues(node) {
  if (Array.isArray(node)) return node.forEach(materializeExampleDues);
  if (!node || typeof node !== 'object') return;
  for (const [k, v] of Object.entries(node)) {
    if (typeof v === 'string' && TIME_KEYS.has(k)) {
      const m = EXAMPLE_DUE_RE.exec(v.trim());
      if (m) {
        const days = Number(m[2] || 0), hours = Number(m[3] || 0), minutes = Number(m[4] || 0);
        if (days || hours || minutes) {
          const sign = m[1] === '-' ? -1 : 1;
          const delta = sign * ((days * 24 + hours) * 60 + minutes) * 60000;
          const bj = new Date(Date.now() + delta + 8 * 3600000).toISOString().slice(0, 19).replace('T', ' ');
          node[k] = bj.replace(' ', 'T') + '+08:00';
        }
      }
    } else if (typeof v === 'object' && v !== null) {
      materializeExampleDues(v);
    }
  }
  return node;
}
vm.runInContext('__materialize = (o) => o;', context);
for (const name of ['snapshot', 'software', 'billing', 'comparisons', 'canonical']) {
  const parsed = JSON.parse(fs.readFileSync(path.join(DATA, name + '.json'), 'utf8'));
  materializeExampleDues(parsed);
  vm.runInContext(`state.${name}=${JSON.stringify(parsed)};`, context);
}
// 仓库自带的示例账本把时间写成相对记号（example:-90m），没有绝对时刻可格式化，
// 侧栏会如实显示「—」。这里要验的是「有绝对时间时的显示格式」，所以给一个固定时刻；
// 真实账本本身带绝对时间，不会走到这一步。
const sampleStamp = vm.runInContext('(state.billing||{}).verified_at', context);
if (typeof sampleStamp === 'string' && sampleStamp.startsWith('example:')) {
  vm.runInContext('state.billing.verified_at="2026-10-06T01:48:00-08:00"', context);
}

// 两个正式一级页（额度 / 模型）加上旧链接都要能渲染出 h1，且不泄露内部机器/环境名。
for (const page of ['overview', 'models', 'billing', 'skills']) {
  context.location.hash = '#/' + page;
  vm.runInContext('render()', context);
  const html = el('view').innerHTML;
  assert(html.includes('<h1>'), page + ' rendered h1');
  // 页面上不该出现本机绝对路径（/Users/xxx/...）：泄漏的是「谁在什么机器上跑」。
  assert(!/\/Users\/[A-Za-z0-9._-]+/.test(html), page + ' leaked an absolute home path');
  console.log(page, 'rendered', html.length, 'chars');
}

// 定时任务监控：必须同时给出曲线、最近结果、失败明细，缺一条就等于让用户自己猜。
const scheduleFixture = {
  ok: true,
  summary: {
    jobs: 2, timers: 2, services: 0, cron: 0, runs_24h: 7, fails_24h: 1,
    failing_jobs: 1, overdue_jobs: 0, running_jobs: 0, events_recorded: 9,
    history_since: new Date(Date.now() - 20 * 3600000).toISOString(),
    last_fail_at: new Date(Date.now() - 3600000).toISOString(),
  },
  tz: { system: 'America/Los_Angeles', beijing: 'Asia/Shanghai', differs: true },
  series: {
    '24h': Array.from({ length: 24 }, (_, i) => ({
      t: new Date(Date.now() - (23 - i) * 3600000).toISOString(),
      ok: i === 18 ? 2 : 3, fail: i === 18 ? 1 : 0, aborted: 0, total: i === 18 ? 3 : 3,
    })),
    '7d': [],
  },
  failures: [{
    id: 'launchd:com.example.app.sync', name: '示例同步任务',
    project: 'app', module: 'app.sync',
    at: new Date(Date.now() - 3600000).toISOString(), code: 1, signal: null,
    duration_text: '1.9s', err_path: '/tmp/a.err',
  }],
  // 两层归属：项目里嵌子模块。页面按「项目块 → 子模块 → 任务行」画，
  // 这里两种粒度都给，缺一层就该断言失败。
  projects: [
    { key: 'workbench', label: '本工作台', note: '额度与账单采集', jobs: 1, timers: 1, services: 0, runs_24h: 4, fails_24h: 0, failing: 0,
      repos: [{ name: 'example-app', title: '本工作台', path: '/tmp/example-app', url: 'https://github.com/example/example-app', local: false }],
      modules: [
        { key: 'workbench.collect', project: 'workbench', label: '额度与账单采集', note: '网页、CLI 与桌面 App 的额度', jobs: 1, timers: 1, services: 0, runs_24h: 4, fails_24h: 0, failing: 0,
          repos: [{ name: 'example-app', title: '本工作台', path: '/tmp/example-app', url: 'https://github.com/example/example-app', local: false }] },
      ] },
    { key: 'app', label: '示例产品', note: '示例产品：数据同步与本地服务', jobs: 1, timers: 1, services: 0, runs_24h: 3, fails_24h: 3, failing: 1,
      repos: [{ name: 'example-app', title: '示例产品', path: '/tmp/example-app', url: 'https://github.com/example/example-app', local: false }],
      modules: [
        { key: 'app.sync', project: 'app', label: '数据同步', note: '按小时把增量写进本地库', jobs: 1, timers: 1, services: 0, runs_24h: 3, fails_24h: 3, failing: 1,
          repos: [{ name: 'example-app', title: '示例产品', path: '/tmp/example-app', url: 'https://github.com/example/example-app', local: false }] },
      ] },
    { key: 'vendor', label: '第三方软件', note: '跟安装包一起进来的更新器', jobs: 1, timers: 1, services: 0, runs_24h: 0, fails_24h: 0, failing: 0,
      repos: [],
      modules: [
        { key: 'vendor.update', project: 'vendor', label: '自动更新器', note: '只负责检查更新', jobs: 1, timers: 1, services: 0, runs_24h: 0, fails_24h: 0, failing: 0, repos: [] },
      ] },
  ],
  categories: [
    { key: 'workbench.collect', project: 'workbench', label: '额度与账单采集', note: '网页、CLI 与桌面 App 的额度', jobs: 1, timers: 1, services: 0, runs_24h: 4, fails_24h: 0, failing: 0 },
    { key: 'app.sync', project: 'app', label: '数据同步', note: '按小时把增量写进本地库', jobs: 1, timers: 1, services: 0, runs_24h: 3, fails_24h: 3, failing: 1,
      repos: [{ name: 'example-app', title: '示例产品', path: '/tmp/example-app', url: 'https://github.com/example/example-app', local: false }] },
    { key: 'vendor.update', project: 'vendor', label: '自动更新器', note: '只负责检查更新', jobs: 1, timers: 1, services: 0, runs_24h: 0, fails_24h: 0, failing: 0 },
  ],
  jobs: [
    {
      id: 'launchd:com.google.GoogleUpdater.wake', name: 'google · GoogleUpdater · wake', label: 'com.google.GoogleUpdater.wake',
      kind: 'launchd', job_kind: 'timer', group: 'vendor', project: 'vendor', module: 'vendor.update', category: 'vendor.update', state: 'unloaded', high_freq: false,
      schedule: { text: '每 1 小时', next_label: null, next_estimated: false, next_at: null, clocks: [] },
      stats: { last_at: null, last_status: null, last_code: null, last_duration_text: '', runs_24h: 0, fails_24h: 0, spark: [], success_rate_7d: null, streak_fail: 0, runs_total: null },
    },
    {
      id: 'launchd:com.example.app.sync', name: '示例同步任务', label: 'com.example.app.sync',
      kind: 'launchd', job_kind: 'timer', group: 'mine', project: 'app', module: 'app.sync', category: 'app.sync', state: 'failing', high_freq: false,
      schedule: { text: '03:45 / 06:45', beijing_text: '每天 19:45 / 22:45', next_label: '12-04 19:45', next_estimated: false, next_at: new Date(Date.now() + 3600000).toISOString(),
        clocks: [{ local: '03:45', beijing: '19:45', label: '03:45' }] },
      repo: { name: 'example-app', title: '示例产品', path: '/tmp/example-app', url: 'https://github.com/example/example-app', local: false },
      stats: { last_at: new Date(Date.now() - 3600000).toISOString(), last_status: 'fail', last_code: 1,
        last_duration_text: '1.9s', runs_24h: 3, fails_24h: 3, spark: [{n:0,fail:0},{n:0,fail:0},{n:1,fail:1},{n:0,fail:0},{n:1,fail:1},{n:1,fail:1},{n:0,fail:0},{n:0,fail:0}], success_rate_7d: 0, streak_fail: 3, runs_total: 1 },
      verdict: { triage: 'human', health: 'failing', category: 'code', category_label: '代码错误',
        reason: "KeyError: 'balance'", hint: '脚本本身报错', since: new Date(Date.now() - 3600000).toISOString(), contract_defined: false },
    },
    {
      id: 'launchd:com.tokenbook.collect-hourly', name: '额度采集 · 每小时额度档', label: 'com.tokenbook.collect-hourly',
      kind: 'launchd', job_kind: 'timer', group: 'project', project: 'workbench', module: 'workbench.collect', category: 'workbench.collect', state: 'ok', high_freq: false,
      schedule: { text: '每 1 小时', next_label: '12-04 02:18', next_estimated: true, next_at: new Date(Date.now() + 1800000).toISOString(), clocks: [] },
      stats: { last_at: new Date(Date.now() - 900000).toISOString(), last_status: 'ok', last_code: 0,
        last_duration_text: '1分19秒', runs_24h: 4, fails_24h: 0, spark: [{n:1,fail:0},{n:1,fail:0},{n:1,fail:0},{n:1,fail:0}], success_rate_7d: 1, streak_fail: 0, runs_total: 25 },
      verdict: { triage: 'ok', health: 'ok' },
    },
  ],
  sync: { last_sync_at: new Date().toISOString(), running: false, error: null, backfilled_at: new Date().toISOString() },
  sources: { scanned: 42, skipped: 6, launchd: 2, cron: 0 },
};
context.scheduleFixture = scheduleFixture;
vm.runInContext('state.schedule = scheduleFixture', context);
context.location.hash = '#/schedule';
vm.runInContext('render()', context);
const schedHtml = el('view').innerHTML;
assert(/<h1[\s>]/.test(schedHtml), 'schedule rendered h1');
// 上半屏是三分法：要你处理 / 自动修复中 / 待确认 / 正常，每个失败带归因与下一步。
assert(schedHtml.includes('class="op-board"') && schedHtml.includes('op-lamp k-job t-red'), '任务页顶部要有信号板，坏的那盏是红灯');
assert(/1 个要你处理/.test(schedHtml) && /个正常/.test(schedHtml), '标题要直接说几个要你处理，导语给出其余分布');
assert(schedHtml.includes('class="op-card is-red"') && schedHtml.includes('代码错误'), '要你处理的任务要出卡片并写清归因');
assert(schedHtml.includes("KeyError: &#39;balance&#39;") || schedHtml.includes("KeyError"), '卡片要写日志里的原因');
assert(schedHtml.includes('示例同步任务'), '缺少有问题的任务');
assert(schedHtml.includes('近 7 天的失败、恢复与自动处理') && schedHtml.includes('失败中'), '失败要进近 7 天事件时间线');
assert(schedHtml.includes('data-sched-open="launchd:com.example.app.sync"'), '任务行不可点');
// 默认只看「需关注」：34 行全展开是原来最乱的地方。
assert(schedHtml.includes('aria-pressed="true">需关注'), '默认筛选应为「需关注」');
assert((schedHtml.match(/class="sc-proj[ "]/g) || []).length === 1, '需关注视图下只剩有问题的项目');
assert(!schedHtml.includes('GoogleUpdater'), '第三方软件默认不进清单');
assert(schedHtml.includes('另有 1 个第三方软件任务'), '不展示也要留一行交代数量');
// 「全部」视图：项目块都在；没问题的项目默认折叠，只露健康点，点开才看子模块。
vm.runInContext("state.schedFilter = 'all'; render()", context);
const allHtml = el('view').innerHTML;
assert((allHtml.match(/class="sc-proj[ "]/g) || []).length === 2, '全部视图应有 2 个项目块');
assert(allHtml.includes('sc-proj is-folded') && allHtml.includes('data-sched-proj="workbench"'), '没问题的项目默认折叠');
vm.runInContext("state.schedOpenProj = { workbench: true }; render()", context);
const openHtml = el('view').innerHTML;
assert(openHtml.includes('class="sc-mod'), '项目内部要再分子模块');
assert(openHtml.includes('本工作台') && openHtml.includes('示例产品'), '项目标题要出现');
assert(openHtml.includes('额度与账单采集') && openHtml.includes('数据同步'),
  '子模块标题要出现（项目 → 子模块两层都要有名字）');
vm.runInContext("state.schedFilter = ''; state.schedOpenProj = {}; render()", context);
const detailHtml = vm.runInContext(
  "renderScheduleDetail({job: scheduleFixture.jobs.find(j => j.id === 'launchd:com.example.app.sync'), events: [], log: {lines: []}})",
  context);
assert(detailHtml.includes('项目') && detailHtml.includes('子模块'),
  '抽屉要写清这条任务属于哪个项目、哪块子模块');
assert(detailHtml.includes('示例产品') && detailHtml.includes('数据同步'),
  '抽屉里的项目/子模块名要与清单一致');
vm.runInContext("state.schedShowVendor = true; state.schedFilter = 'all'", context);
vm.runInContext('render()', context);
assert(el('view').innerHTML.includes('GoogleUpdater'), '点「查看」后第三方任务要出现');
assert((el('view').innerHTML.match(/class="sc-proj[ "]/g) || []).length === 3,
  '展开第三方后应有 3 个项目块');
vm.runInContext("state.schedFilter = ''", context);
vm.runInContext('state.schedShowVendor = false', context);
vm.runInContext('render()', context);
assert(schedHtml.includes('每天 19:45 / 22:45'), '计划主行给北京时间（人在这边想的是 19:45）');
assert(schedHtml.includes('本机 03:45'), '本机钟点要留在悬停里（盘上写的是 03:45）');
assert(!/<span class="sc-clock">本机/.test(schedHtml), '本机时间不再占一整行');
assert(schedHtml.includes('sc-repo') && schedHtml.includes('example/example-app'), '项目标题要能点进仓库');
assert(/失败/.test(schedHtml), '失败需要显式展示');
// 页面不该出现本机绝对路径：泄漏的是「谁在什么机器上跑」。
assert(!/\/Users\/[A-Za-z0-9._-]+/.test(schedHtml), 'schedule 泄露绝对路径');

// 崩溃循环：顶部出事故卡，原因、端口占用者、一键处理都在卡里。
vm.runInContext(`state.schedule = JSON.parse(JSON.stringify(scheduleFixture));
  const svc = { id:'launchd:com.example.web', name:'示例本地服务', label:'com.example.web', kind:'launchd', job_kind:'service',
    project:'app', module:'app.sync', category:'app.sync', state:'crashloop', listen:'127.0.0.1:8765',
    actions:['restart','free_port'], reason:'OSError: [Errno 48] Address already in use', err_path:'/tmp/x/logs/web.err.log',
    diagnose:{ port:8765, holder:{ pid:4242, command:'python -m example.server --port 8765' }, same_program:true, own:false },
    status:{ loaded:true, state:'spawn scheduled' }, schedule:{ text:'开机启动', clocks:[] },
    stats:{ fails_24h:2339, runs_24h:2339, spark:[], last_status:'fail', last_at:new Date().toISOString() } };
  state.schedule.jobs.push(svc);
  state.schedule.summary = Object.assign({}, state.schedule.summary, { failing_jobs: 2, crashloop_jobs: 1 });`, context);
vm.runInContext('render()', context);
const loopHtml = el('view').innerHTML;
assert(loopHtml.includes('tk-incident'), '崩溃循环要在顶部出事故卡');
assert(loopHtml.includes('Address already in use'), '事故卡要直接写日志里的错误原因');
assert(loopHtml.includes('pid 4242'), '事故卡要写出占端口的进程');
assert(loopHtml.includes('data-tk-act="free_port"'), '同一程序占端口时要给「停掉占用进程」');
assert(/1 个服务在崩溃循环/.test(loopHtml), '标题要直接说有服务在崩溃循环');
// 别的程序占端口：只报告，不给一键停
vm.runInContext("state.schedule.jobs.find(j=>j.id==='launchd:com.example.web').diagnose.same_program=false; render()", context);
assert(!el('view').innerHTML.includes('data-tk-act="free_port"'), '端口被别的程序占着时不能给一键停');
assert(el('view').innerHTML.includes('不替你停'), '要说清为什么不替用户停');
// 行内操作：按后端给的 actions 画，不多画
vm.runInContext("state.schedule.jobs.find(j=>j.id==='launchd:com.tokenbook.collect-hourly').actions=['run']; state.schedFilter='all'; state.schedOpenProj={workbench:true}; render()", context);
assert(el('view').innerHTML.includes('data-tk-act="run" data-tk-id="launchd:com.tokenbook.collect-hourly"'), '有 run 权限的任务要出「立即跑」');
assert(!el('view').innerHTML.includes('data-tk-id="launchd:com.google.GoogleUpdater.wake"'), '第三方任务不能出操作按钮');
vm.runInContext("state.schedFilter=''; state.schedOpenProj={}; state.schedule = scheduleFixture; render()", context);
assert(vm.runInContext("NAV_ITEMS.some(i => i.to === 'schedule')", context), '侧栏要有定时任务入口');
assert(el('nav').innerHTML.includes('nav-badge'), '有要你处理的任务时侧栏要挂红色计数');
console.log('schedule rendered', schedHtml.length, 'chars');

// 今天 / 服务：只放要动手的事；全部正常时要明确说「没有」，不留白。
const opsFixture = {
  ok: true, generated_at: new Date().toISOString(),
  counts: { human: 1, auto: 1, watch: 1, ok: 30 },
  items: {
    human: [{ id: 'job:com.example.app.sync', job_id: 'launchd:com.example.app.sync', source: 'job', name: '示例同步任务', project: 'app',
      triage: 'human', category_label: '权限', reason: 'PermissionError: [Errno 13] Permission denied', hint: '文件或系统权限不够',
      since: new Date(Date.now() - 3600000).toISOString(), href: '#/schedule?job=launchd:com.example.app.sync', actions: ['run'] }],
    auto: [{ id: 'job:com.example.fetch', source: 'job', name: '示例抓取', project: 'app', triage: 'auto', category_label: '网络',
      reason: 'ConnectionError', hint: '自动重试中（第 1/2 次）', href: '#/schedule' }],
    watch: [{ id: 'check:ports:', source: 'check', name: '监听端口', project: 'machine', triage: 'watch', category_label: '端口',
      reason: '1 个端口对局域网开放', href: '#/services?s=machine' }],
  },
  services: [
    { id: 'launchd:com.example.web', label: 'com.example.web', name: '示例页面', project: 'app', state: 'running', pid: 4321, uptime: 7200,
      restarts_24h: 0, verdict: { triage: 'ok', health: 'ok' }, probe: { verdict: 'ok', note: '8765 正常（HTTP 200）', ms: 12, target: '127.0.0.1:8765/' },
      version: { head: 'abc1234', head_at: new Date().toISOString(), started_at: new Date(Date.now() - 7200000).toISOString(), behind: true, subject: 'fix' }, actions: ['restart'] },
    { id: 'launchd:com.example.api', label: 'com.example.api', name: '示例接口', project: 'app', state: 'stopped', pid: null,
      restarts_24h: 3, verdict: { triage: 'human', health: 'offline', category_label: '崩溃', hint: '守护连拉 3 次都没起来，先看日志' },
      probe: { verdict: 'dead', note: '8781 没有监听' }, version: null, actions: ['restart'] },
  ],
  checks: [
    { id: 'check:disk:/', type: 'disk', name: '系统盘', status: 'ok', triage: 'ok', summary: '剩 80 GB（40%）', detail: '' },
    { id: 'check:volume:/Volumes/example-data', type: 'volume', name: '数据盘', status: 'fail', triage: 'human', summary: '没挂载', detail: '/Volumes/example-data 不存在' },
  ],
  actions: [{ t: new Date().toISOString(), kind: 'retry', label: 'com.example.fetch', name: '示例抓取', ok: true, message: '已触发', source: 'sentinel' }],
  heartbeat: { configured: false }, notify: { configured: false, escalate_after_minutes: 60, quiet: [] },
  contracts: { defined: 1, timers: 2, undefined: [{ label: 'com.example.app.sync', name: '示例同步任务' }] },
  config: { local: 'ops.local.json', home: '~/.config/tokenbook/ops.json', errors: [] },
};
context.opsFixture = opsFixture;
vm.runInContext('state.ops = opsFixture', context);
context.location.hash = '#/today';
vm.runInContext('render()', context);
const todayHtml = el('view').innerHTML;
assert(document.title === '今天 · Tokenbook', '今天页标题，实际：' + document.title);
assert(/今天有 \d+ 件事要你处理/.test(todayHtml) && todayHtml.includes('class="op-board"'), '今天页标题要直接说几件事要你处理，并有信号板');
assert(todayHtml.includes('需要处理<span>') && todayHtml.includes('下一步'), '需要处理的事要成组，每张卡写下一步');
assert(['今日 Token','今日实付','本月摊销','服务探活'].every(k => todayHtml.includes(k)));
assert(vm.runInContext(`opsUsageTile({enabled:true,rows:[{today:1234},{today:null},{today:2345}]}).includes('3,579') && opsUsageTile({enabled:false}).includes('未开启') && opsUsageTile({enabled:true,rows:[]}).includes('暂无用量')`, context));
assert(vm.runInContext(`(() => {
  const payments = [{paid_at:'2026-01-01T16:00:00Z',amount:3,currency:'USD'}, {paid_at:'2026-01-02',amount:2,currency:'SGD'}, {paid_at:'2026-01-01T15:59:59Z',amount:100}, {paid_at:'2026-01-02',amount:42,type:'refund'}, {paid_at:'2026-01-02',amount:2,currency:'XYZ'}];
  const p = opsPaidToday([{payments}, {hidden:true,payments}], {rate:7,sgd:5}, shDay('2026-01-02'));
  const detail = lgReceipts(p);
  return p.amount===31 && p.count===2 && p.unknown===1 && p.rows.length===3
    && detail.includes('¥31.00') && detail.includes('USD 3.00') && detail.includes('SGD 2.00')
    && detail.includes('待核验 · 未计入') && !detail.includes('¥42.00') && !detail.includes('¥100.00')
    && lgReceipts(opsPaidToday([], {rate:7,sgd:5})).includes('今日暂无付款记录');
})()`,context), '实付按北京时间和币种计算，排除退款和隐藏账户，未知币种不计入');
assert(vm.runInContext(`(() => {
  const prev = [state.ops, state.billing, state.skills];
  try {
    state.billing={items:[]}; state.skills=null;
    state.ops={config:{heal_enabled:false},items:{watch:[{triage:'watch',health:'unloaded',name:'待确认任务'}]}};
    const html=renderTodayPage(), jobs=opsTaskTop({jobs:[{id:'launchd:com.example.pending',label:'com.example.pending',project:'app',job_kind:'timer',name:'未检查'}]});
    return html.includes('今日暂无付款记录') && !html.includes('已检查项正常') && !jobs.includes('都正常') && jobs.includes('自动修复已关闭') && jobs.includes('1 个待确认') && opsLevel({triage:'watch',health:'flapping'})==='attention' && opsLevel({triage:'watch',type:'disk',status:'warn'})==='attention' && opsLevel({triage:'ok',status:'skip'})==='watch' && opsLevel({status:'warn',type:'logins'})==='watch' && opsLevel(null)==='watch' && navBadgeCount('today')===0;
  } finally { [state.ops, state.billing, state.skills]=prev; }
})()`,context), '未知项不算正常，不承诺自动重试，无付款不显示零元');
assert(todayHtml.includes('示例同步任务') && todayHtml.includes('权限'), '要你处理的任务要上卡片并带归因');
assert(todayHtml.includes('data-op-snooze='), '卡片要能「稍后提醒」');
assert(todayHtml.includes('建议关注<span>') && todayHtml.includes('自动修复中') && todayHtml.includes('示例抓取'), '修复进度和风险分级分开显示');
assert(todayHtml.includes('待确认') && todayHtml.includes('监听端口'), '待确认折叠在下面');
assert(todayHtml.includes('今天还有') && todayHtml.includes('项福利可以领'), '例行事项：今天的福利要汇进来');
assert(todayHtml.includes('告警只在本页提示'), '页脚要写告警方式');
assert(todayHtml.includes('系统已自动处理') && todayHtml.includes('自动重试'), '今天页要列出系统自己处理掉的事');
vm.runInContext("__keep = { billing: state.billing, skills: state.skills }; state.ops = Object.assign({}, opsFixture, { counts: {human:0,auto:0,watch:0,ok:30}, items: {human:[],auto:[],watch:[]} }); state.billing = null; state.skills = null; render()", context);
assert(/今天没有要你处理的事/.test(el('view').innerHTML), '全部正常时要明确说没有');
vm.runInContext('state.billing = __keep.billing; state.skills = __keep.skills; state.ops = opsFixture', context);
context.location.hash = '#/services';
vm.runInContext('render()', context);
const svcHtml = el('view').innerHTML;
assert(/2 个服务，1 个不在线/.test(svcHtml), '服务页标题要说几个不在线');
assert(svcHtml.includes('探不通') && svcHtml.includes('12 ms'), '有问题的服务出卡片写探活结论，在线的进表格写响应时间');
assert(svcHtml.includes('class="op-svc-row"'), '在线的服务收成表格行');
assert(svcHtml.includes('有新代码'), '进程早于最新提交要提示没部署');
assert(svcHtml.includes('这台机器') && svcHtml.includes('没挂载'), '机器体检要列出来');
const unloadedHtml = vm.runInContext(`(() => { const before = state.ops; try {
  state.ops = {...before, services:[{name:'临时运行',state:'unloaded',verdict:{triage:'watch',health:'unloaded'},probe:{verdict:'ok'}}]};
  return renderServicesPage();
} finally { state.ops=before; } })()`,context);
assert(unloadedHtml.includes('未加载') && unloadedHtml.includes('服务待确认') && !unloadedHtml.includes('进程不在') && !unloadedHtml.includes('个不在线'));
assert(svcHtml.includes('告警与心跳') && svcHtml.includes('只在本页'), '告警方式要如实写');
assert(svcHtml.includes('自动处理记录') && svcHtml.includes('自动重试'), '自动处理要留记录');
assert(!/\/Users\/[A-Za-z0-9._-]+/.test(todayHtml + svcHtml), '今天/服务页泄露绝对路径');
assert(el('nav').innerHTML.includes('nav-badge'), '今天/服务有要你处理的事时侧栏要挂计数');
console.log('today rendered', todayHtml.length, 'chars; services rendered', svcHtml.length, 'chars');

// 设置页与新手导引是整页，不是侧栏里的弹窗：账本路径要能看全，
// 接入清单十几行，依赖状态要并排看。放在卡片里这三件事都做不到。
for (const page of ['settings', 'welcome']) {
  context.location.hash = '#/' + page;
  vm.runInContext('render()', context);
  const html = el('view').innerHTML;
  assert(html.includes('<h1>'), page + ' rendered h1');
  assert(html.includes('page-heading'), page + ' 要用整页页头，不是弹窗');
  console.log(page, 'rendered', html.length, 'chars');
}
context.location.hash = '#/settings';
vm.runInContext('render()', context);
const settingsHtml = el('view').innerHTML;
assert((settingsHtml.match(/class="set-card"/g) || []).length >= 3,
  '设置页要有身份、账本、接入三段以上的卡片');
for (const hook of ['id="setup-page"', 'id="discover-page"', 'id="profile-transfer-root"', 'id="settings-dir"', 'data-nav="welcome"']) {
  assert(settingsHtml.includes(hook), '设置页缺 ' + hook);
}

// 侧栏只保留一行「数据更新时间」：账本 verified_at，显示为北京时间。
context.location.hash = '#/overview';
vm.runInContext('render()', context);
const stampHtml = el('side-stamp').textContent;
assert(/\d{2}-\d{2} \d{2}:\d{2} 北京/.test(stampHtml), '侧栏数据更新时间要「日期 时刻 北京」，实际：' + stampHtml);
assert(!/PST|PDT/.test(stampHtml), '侧栏更新时间不得以 PST/PDT 作为主显示');
console.log('Side stamp: 数据更新时间', stampHtml);

// 空账本也要跑上面的真实路由。下半段需要非空软件、模型和多来源样本，另起隔离进程跑完整断言。
const fixtureDir = path.resolve(__dirname, '..', 'tests', 'fixtures', 'ui');
const emptyCatalog = vm.runInContext('!(state.software.items || []).length || !canon().models.length', context);
const demoCatalog = path.resolve(DATA) === path.resolve(__dirname, '..', 'data');
if ((emptyCatalog || demoCatalog) && path.resolve(DATA) !== fixtureDir) {
  assert(el('view').innerHTML.includes('lg-local-usage'), '新账本总账缺少本机用量位置');
  console.log('新账本路由检查通过。使用固定样本继续验证软件、模型、账单和筛选。');
  const test = require('child_process').spawnSync(process.execPath, [__filename], {
    env: { ...process.env, MODEL_DATA_DIR: fixtureDir }, stdio: 'inherit'
  });
  if (test.error) throw test.error;
  process.exit(test.status === 0 ? 0 : 1);
}

// 软件名不能被 sanitize 清空。拿数据里真实存在的第一个名字来验，
// 不写死某个产品：本机读的是真实清单，clone 下来读的是仓库自带的示例清单。
const swName = vm.runInContext(
  '((state.software && state.software.items) || []).map(function (x) { return x && x.name; }).filter(Boolean)[0] || ""',
  context
);
assert(swName && vm.runInContext('renderSoftware()', context).includes(swName),
  'software name preserved: ' + swName);
console.log('Software: name preserved (' + swName + ')');

// 来源筛选只显示匹配来源，抽屉仍显示全部来源。
// 来源名从数据里取，不写死某个厂商：本机读真实账本，clone 下来读的是
// 已脱敏的示例账本（provider 都带 Example 前缀），写死就会在别人机器上假红。
const sourceName = vm.runInContext(
  '((canon().models.find(m => m.offerings.length) || {}).offerings || [{}])[0].provider || ""',
  context
);
assert(sourceName, '至少有一个带来源的型号');
vm.runInContext(`state.source=${JSON.stringify(sourceName)};state.cap='全部';`, context);
const filtered = vm.runInContext('filteredCanonical()', context);
assert(filtered.length > 0, '按来源 ' + sourceName + ' 筛选应有结果');
assert(filtered.every((m) => m.matching.every((o) => o.provider === sourceName)));
console.log(`Source filter: ${filtered.length} canonical models, matching ${sourceName} only`);
// 抽屉要能撑住「一个型号挂多个来源」：找一个来源数最多的型号来验，别写死型号名。
const full = vm.runInContext(
  'canon().models.slice().sort((a,b)=>b.offerings.length-a.offerings.length)[0]',
  context
);
assert(full.offerings.length >= 1, '至少要有一个型号带来源，否则抽屉无内容可验');
context.testId = full.id;
vm.runInContext('openDrawer(testId)', context);
for (const o of full.offerings) {
  assert(el('drawer-body').innerHTML.includes(o.provider), 'drawer 缺来源 ' + o.provider);
}
console.log(`Drawer: all ${full.offerings.length} source offerings preserved despite ${sourceName} filter`);

// 对比页口径：必须同时给出「记录数」和「真样本数」，并且不能编排名。
// 只看记录数会把路由建议、目录可见也算成样本，让页面显得比实际有料。
vm.runInContext("state.compareCap='asr'", context);
const compareAll = vm.runInContext('renderCompare()', context);
assert(compareAll.includes('尚无任何样本'), 'asr 空态要说清没有样本');
assert(compareAll.includes('条真样本') && compareAll.includes('条记录'), '要同时显示真样本数与记录数');
assert(compareAll.includes('条并排评测'), '要说清有几条同题并排评测');
assert(compareAll.includes('还不算样本') || compareAll.includes('没产出过东西'), '要解释非样本记录');
console.log('Compare: 记录数与真样本数分开计，空态可解释');

// 有记录的能力要标出证据等级，不能只堆 result 文案。
vm.runInContext("state.compareCap='image'", context);
const compareImage = vm.runInContext('renderCompare()', context);
assert(/E[0-4] · /.test(compareImage), '每条记录要带证据等级');
assert(compareImage.includes('目录可见'), '目录可见要如实标出');
// 用全局替换：原来只 replace 第一处，页面每多写一次「不评分」就会把正文里
// 真正的「评分」放过去，断言自己失效。
const compareClean = compareImage.replace(/不评分/g, '').replace(/不排名次?/g, '').replace(/不出分数/g, '');
assert(!/评分|排名第|第 ?1 ?名/.test(compareClean), '不得出现评分或名次');
console.log('Compare: 证据等级已标注，无评分无排名');

// 额度页：数字格式化、时区、未知不为零、真实用量条、非模型分类。
const bill = vm.runInContext('renderBilling()', context);
const expectedBalance = vm.runInContext(`(() => { const row = state.billing.items.find(i => typeof i.balance?.value === 'number' && i.balance.value >= 1000); return row ? row.balance.value.toLocaleString('en-US') : ''; })()`, context);
assert(expectedBalance && bill.includes(expectedBalance), `formatted balance ${expectedBalance} rendered`);
// 官方页的 PST 时间要换算成北京时间再显示；页面别处全是北京时间，混着两种时区会看错日期。
assert(!/PST|PDT/.test(bill), 'PST/PDT 时间要换算成北京时间显示');
assert(!bill.includes('非零余额'));
assert(bill.includes('class="meter-track"'), 'usage windows render as meters');
assert(/class="meter-val num">\d+%/.test(bill), 'meter shows a percent value, not just a bar');
assert(bill.includes('非模型订阅'), 'non-model subscriptions labelled');
// 用户要求删除的条目只是「不显示」，不能在页面上残留名字。
// 只认账户标题那种写法：别处（比如额度窗口说明）提到同一个厂商名不算残留，
// 拿整段 HTML 做 includes 会被这些说明文案误判成「没删掉」。
const hiddenNames = vm.runInContext("state.billing.items.filter(i=>i.hidden).map(i=>i.name)", context);
for (const name of hiddenNames) assert(!bill.includes(`<b>${name}</b>`), `hidden account ${name} must not render`);
// 仓库自带的示例账本可能一条 hidden 都没有。这时临时把第一个账户标成隐藏再渲染，
// 验的是「标了就不出现」这个行为，而不是「这份数据里恰好有隐藏项」。
if (hiddenNames.length) {
  console.log(`Billing: ${hiddenNames.length} hidden account(s) kept off the page`);
} else {
  const probe = vm.runInContext(`(() => {
    const saved = JSON.parse(JSON.stringify(state.billing));
    const first = state.billing.items.find(i => !i.hidden);
    if (!first) return null;
    state.billing = JSON.parse(JSON.stringify(state.billing));
    state.billing.items.find(i => i.id === first.id).hidden = true;
    const html = renderBilling();
    state.billing = saved;
    return { name: first.name, html };
  })()`, context);
  assert(probe, '账本里至少要有一个账户才能验隐藏行为');
  assert(!probe.html.includes(`<b>${probe.name}</b>`), `${probe.name} 标成 hidden 后不得渲染`);
  console.log(`Billing: hidden probe on ${probe.name} (示例账本无隐藏项)`);
}
// 付费与非付费混排在同一张网格：不允许再出现「其他账户」分组，也不允许留
// 一套专门给非付费账户的小卡片——同一批东西长两副样子，扫起来要切换版式。
assert(!bill.includes('其他账户'), '不再有「其他账户」分组');
assert(!bill.includes('class="other-card"'), '旧的 other-card 已并入统一卡片');
const freeName = vm.runInContext("((state.billing.items.find(i=>i.paying!==true&&!i.hidden))||{}).name", context);
assert(freeName && bill.includes(freeName), `非付费账户 ${freeName} 要渲染成卡片`);
// 必须落在同一个 .ledger-list 统一账本表里，而不是另起一块。
const gridStart = bill.indexOf('class="ledger-list"');
const gridEnd = bill.indexOf('expiry-board');
assert(gridStart >= 0 && bill.slice(gridStart, gridEnd > gridStart ? gridEnd : undefined).includes(freeName), '非付费账户要排在同一个账本列表里');
const freeRow = bill.split('<div class="ledger-row').find(seg => seg.includes(`<b>${freeName}</b>`)) || '';
assert(freeRow && !freeRow.includes('会员至'), '非付费账户不显示会员到期');
assert(!/<dt>套餐<\/dt>/.test(bill), '套餐名不重复出现在 kv 行（右上角标签已有）');
assert(!bill.includes('class="reference-line"'), '旧的参考行列表已换成卡片');
// 到期时间轴：三种事件必须分开标；用量窗口的「约 17 小时后重置」基准是核验时刻，
// 不是今天，硬解析会造出早就过期的假事件，所以不许进时间轴。
assert(bill.includes('到期与重置'), '到期时间轴要渲染');
assert(!/额度重置<\/span>/.test(bill), '用量窗口的重置说明不能进时间轴');
assert(/积分失效|套餐刷新/.test(bill), '批次事件要标明类型');
assert(bill.includes('套餐刷新'), '「刷新回满」不能和「积分失效」共用一个标签');
// 「百分比」是单位名，跟在数字后面要写成 %，不然成了「100 百分比」。
assert(!/<small>百分比<\/small>/.test(bill), '百分比单位应渲染成 % 而不是「百分比」');
const paidCount = vm.runInContext("state.billing.items.filter(i=>i.paying===true&&!i.hidden).length", context);
const modelPaidCount = vm.runInContext("state.billing.items.filter(i=>i.paying===true&&i.category!=='非模型'&&!i.hidden).length", context);
const shownCount = vm.runInContext("state.billing.items.filter(i=>!i.hidden).length", context);
assert(bill.includes(`${shownCount}</b> 个账户`) && bill.includes(`${paidCount} 个付费 · ${modelPaidCount} 个与模型相关`));
// 指挥舱：必须存在，且花销栏必须显式写「缺数据」——账本里没有价格字段，
// 这里一旦出现像模像样的花销数字，就是编的。
assert(bill.includes('指挥舱'), '指挥舱要渲染');
assert(bill.includes('存量结构') && bill.includes('消耗与见底'), '指挥舱分存量与消耗两栏');
assert(bill.includes('花销') && /缺数据|没有订阅价格/.test(bill), '花销必须标注缺数据而不是给一个数');
// 同单位也不通用（WorkBuddy 积分 ≠ 即梦积分），存量结构不给「合计」。
assert(!/个账户 · 合计/.test(bill), '存量结构不得写合计（跨平台积分不通用）');
// 条长是这栏唯一的信息：名称与数值一行、条通栏，不能再退回三段挤压的写法。
assert(bill.includes('stock-line'), '存量结构用「名称+数值一行、条通栏」的排版');
assert(!bill.includes('stock-track is-solo'), '独苗单位不画条（永远满格，没有信息量）');
// 官方页的英文日期（November 24, 2026）在中文页面里要换成 ISO 写法。
assert(!/January|February|March|April|May|June|July|August|September|October|November|December/.test(bill), '英文月份要换成 ISO 日期');
assert(!/\d{2}:\d{2} (PST|PDT)/.test(bill), '带 PST 的时间要换算成北京时间');
// 周柱状图的日期标签按 UTC 取会整体早一天。
const weekLabel = /exp-week[\s\S]{0,200}?<b>(\d{2}-\d{2})<\/b>/.exec(bill);
if (weekLabel) assert(weekLabel[1] === vm.runInContext("shDay(new Date().toISOString()).slice(5)", context), '周标签必须从今天起算，不能早一天');
// 筛选只留「谁在付钱」+ 搜索，不再有死按钮。
assert(bill.includes('billing-search') && bill.includes('付费') && bill.includes('免费'), '筛选含搜索与付费/免费');
console.log(`Billing: formatted ${expectedBalance}; usage meters; ${paidCount} paid / ${modelPaidCount} model-related`);

// 总览：告警由数据计算，不再写死；非模型订阅不进模型账户区。
const overview = vm.runInContext('renderOverview(state.snapshot,state.requests)', context);
assert(!overview.includes('3 个订阅余额仍待核验'), 'stale hardcoded alert removed');
const pendingBalance = vm.runInContext("state.billing.items.filter(i=>i.paying===true&&i.category!=='非模型'&&i.balance.status!=='已核验').length", context);
assert(!overview.includes('个订阅余额待补'), '总览不再展示余额待补告警条');
assert(!overview.includes('本地开源') && !overview.includes('认证失败'), '总览不再展示本地开源暂禁用 / 认证失败告警条');
assert(!overview.includes('数据口径与本地记录'), '总览不再展示数据口径披露');
assert(!overview.includes('alert-line'), '总览不再渲染告警条');
const qbAt = overview.indexOf('quota-board');
assert(qbAt >= 0, 'quota board present');
const quotaOnly = overview.slice(qbAt);
// 非模型账户名同样从数据取：示例账本里厂商名都带 Example 前缀，写死名字就验不到。
const nonModelNames = vm.runInContext(
  "state.billing.items.filter(i=>i.category==='非模型'&&!i.hidden).map(i=>i.name)",
  context
);
for (const n of nonModelNames) {
  assert(!quotaOnly.includes(n), `非模型账户 ${n} 不得出现在模型额度趋势里`);
}
assert(!quotaOnly.includes('quota-domain-head') && !quotaOnly.includes('QUOTA BY DOMAIN') && !quotaOnly.includes('按模型领域切分'), '额度趋势不再按领域切块');
assert(overview.includes('月度总消费'), 'non-model paid subscriptions may still be priced in total monthly spend');
console.log(`Overview: alerts and disclose removed; ${pendingBalance} pending balance (not shown); non-model accounts excluded`);

// 透支样式用合成数据验证，不依赖当天余额是否为负。
context.__savedBilling = JSON.parse(vm.runInContext('JSON.stringify(state.billing)', context));
// 拿一个「付费且与模型相关」的账户当样本，不写死 id：示例账本与真实账本的 id 不同。
const sampleId = vm.runInContext(
  "(()=>{const i=state.billing.items.find(x=>x.paying===true&&x.category!=='非模型'&&!x.hidden);return i?i.id:''})()",
  context
);
assert(sampleId, '至少要有一个付费的模型相关账户');
vm.runInContext(`state.billing.items.find(i=>i.id===${JSON.stringify(sampleId)}).balance={status:'已核验',value:-2.50,unit:'美元按需余额',as_of:'2026-01-01T12:00:00+08:00'}`, context);
assert(vm.runInContext('renderBilling()', context).includes('已透支'), 'negative balance labelled as overdrawn');
assert(vm.runInContext('renderOverview(state.snapshot,state.requests)', context).includes('已透支'), 'overview marks overdrawn account');
vm.runInContext('state.billing=__savedBilling', context);
console.log('Overdraft: negative balance rendered as overdrawn');

// 两道撤页都靠同一套机制兜底：入口从侧栏消失，旧链接重定向，内容并进别处。
// 1) 「申请队列」并进总览待办；2) 「对比」并进资产的证据 tab。
// 趋势图的断言需要一条「连续」的序列：单点不再画图（画出来只有一条直线和
// 两个叠在一起的刻度），而实时值一旦与最后一点相差过大就会被判成新周期、
// 只剩一个点。所以这里把 devin 的余额一起钉死成 11，别让夹具跟着当天账本漂。
vm.runInContext(`state.requests=[{id:'abcdef1234567890',type:'compare',model_name:'语音识别',status:'queued',note:'需要一个模型跑出可留档的转写样本',created_at:'2026-01-15T12:00:00+08:00',created_at_label:'2026-01-15 12:00 Asia/Shanghai',executed:false,effects:'none'}];state.meta={files:new Array(6),validation:{ok:true,issues:[]}};state.costs={ok:true,current_month:'2026-11',usd_to_cny:7.25,items:{'${sampleId}':{amount:20,currency:'USD'}},history:{'2026-10':{total_cny:120},'2026-11':{total_cny:175}}};state.billing.items.find(i=>i.id==='${sampleId}').balance={status:'已核验',value:11,unit:'百分比',as_of:'2026-11-27T09:00:00+08:00'};state.spend={window:{hours:48},runs:5,series:[{id:'${sampleId}',unit:'百分比',points:[['2026-11-25T09:00+08:00',50],['2026-11-26T09:00+08:00',28],['2026-11-27T09:00+08:00',11]],delta:-39,hours:48,per_day:-19.5}]};`, context);
context.location.hash = '#/overview';
vm.runInContext('render()', context);
const ledgerHtml = el('view').innerHTML;
const trendData = {as_of:'2026-03-01T12:00:00',rows:[
  {name:'WorkBuddy',daily:[{date:'2026-02-28',model:'model-a',tokens:50},{date:'2026-03-01',model:'model-b',tokens:150}]},
  {name:'Codex',daily:[{date:'2026-03-01',model:'model-c',tokens:200}]}]};
const weekTrend = context.lgTrendHtml(trendData, {range:'7'});
assert(weekTrend.includes('400') && weekTrend.includes('50.0%') && weekTrend.includes('model-a'));
const dayTrend = context.lgTrendHtml(trendData, {range:'30', client:'WorkBuddy', date:'2026-03-01'});
assert(dayTrend.includes('model-b') && !dayTrend.includes('model-a') && !dayTrend.includes('model-c') && dayTrend.includes('100.0%'));
assert(!context.lgTrendHtml(trendData, {range:'month'}).includes('model-a'));
{
  const date = '2026-12-15';
  const names = ['codex','agy-cli','devin'].map(p => p+'/model-a');
  const rows = [...names,'model-a','hy4flash-free','hy4-flash-free','devin/model-a-fast','model-a-v2','other/model-a'].map(model => ({date,model,tokens:10}));
  const data = {as_of:date,rows:[{name:'A',daily:rows},{name:'B',daily:[{date:'2026-12-14',model:'model-a',tokens:30}]}]};
  const original = JSON.stringify(data);
  for (const filter of [{},{client:'A'},{date},{client:'A',date}]) {
    const html = context.lgTrendHtml(data,{range:'7',...filter});
    const all = !filter.date && !filter.client;
    assert(html.includes(`<b>${context.lgTokenValue(all ? 120 : 90)}</b> Token`));
    assert(html.includes(`<b>model-a</b><span>${context.lgTokenValue(all ? 70 : 40)} · ${all ? '58.3%' : '44.4%'}`));
    assert(html.includes(`<b>hy4-flash-free</b><span>${context.lgTokenValue(20)} · `));
    assert.strictEqual((html.match(/class="lg-model"/g)||[]).length,5);
    for (const m of ['model-a-fast','model-a-v2','other/model-a']) assert(html.includes('<b>'+m+'</b>'));
  }
  assert.strictEqual(JSON.stringify(data),original,'合并不修改原始路由记录');
}
const quotaRate = (status, value, unit, quota_denominator) => context.lgUsageRate({balance:{status,value,unit},quota_denominator}).pct;
assert.strictEqual(quotaRate('已核验',0,'积分',100),100);
assert.strictEqual(quotaRate('已核验',25,'%',null),75);
assert.strictEqual(quotaRate('未核验',0,'积分',100),undefined);
assert.strictEqual(quotaRate('已核验',null,'积分',100),undefined);
assert.strictEqual(quotaRate('已核验',10,'积分',null),undefined);
assert.strictEqual(quotaRate('已核验',110,'积分',100),undefined);
{
  const quota = (value, unit='积分') => ({status:'已核验',value,unit});
  const sample = [
    {id:'points',name:'积分账户',plan:'月付测试',quota_denominator:10000,balance:quota(8200.75)},
    {id:'cli',name:'仅余额',balance:quota(3456)},
    {id:'weekly',name:'周额度',plan:'测试套餐',balance:quota(64,'百分比'),usage_windows:[{name:'每周限额',used_percent:36,reset_label:'周五 10:00'}]},
    {id:'antigravity',name:'订阅账户',plan:'订阅测试',balance:{status:'未核验',value:null,unit:'%'},membership:{verified:true,renews_at:'2027-01-10'}},
    {id:'secret',name:'隐藏账户',hidden:true,balance:quota(42)}
  ];
  const cards = context.lgQuotaCards(sample);
  assert(cards.includes('8,200.75 积分') && cards.includes('总额 10,000 积分') && cards.includes('已用 18.0%'));
  assert(cards.includes('3,456 积分') && cards.includes('未提供总额度'));
  assert(cards.includes('64%') && cards.includes('每周限额') && cards.includes('重置 周五 10:00'));
  assert(cards.includes('仅同步订阅') && cards.includes('agy') && cards.includes('续订 2027-01-10'));
  assert(!cards.includes('隐藏账户') && (cards.match(/role="meter"/g)||[]).length===2);
  const none = context.lgUsageCard({name:'Claude Code',month:1234,activity:'no_log',today:null,last:'12-09 15:17'});
  assert(none.includes('暂无用量记录') && none.includes('title="1,234 Token"') && none.includes('0.001M') && none.includes('12-09 15:17') && none.includes('~/.claude/projects'));
  assert.strictEqual(context.lgTokenText(0),'0M');
  assert.strictEqual(context.lgTokenText(10),'<0.001M');
  assert.strictEqual(context.lgTokenText(40001),'0.04M');
  assert.strictEqual(context.lgTokenText(123456789),'123.46M');
  assert.strictEqual(context.lgTokenText(9876543210),'9,876.54M');
  assert.strictEqual(context.lgTokenText(null),'—');
  assert(context.lgUsageCard({today:1200000,skipped:3}).includes('3 项未计入'));
  assert(context.lgUsageCard({name:'Claude Code',today:null,skipped:1}).includes('部分记录未读取'));
  assert(context.lgUsageCard({name:'CodeBuddy',today:2222}).includes('2,222'));
  const usageDay = {date:'2026-12-09',model:'sample',tokens:150};
  const cc = {name:'Claude Code',today:150,month:150,daily:[usageDay],desktop:{today:50,month:50,recent:50,last:'12-09 13:00',encrypted:true,daily:[{...usageDay,tokens:50}]}};
  const ccCard = context.lgUsageCard(cc);
  assert(ccCard.includes('桌面 Code') && ccCard.includes(`今天 ${context.lgTokenValue(50)}`) && ccCard.includes('加密') && ccCard.includes('12-09 13:00'));
  const subset = client => context.lgTrendHtml({as_of:'2026-12-09',rows:[cc,{name:'Other',daily:[{...usageDay,tokens:60}]}]}, {range:'7', client});
  assert(subset('').includes(`<b>${context.lgTokenValue(210)}</b>`) && subset('Claude Code').includes(`<b>${context.lgTokenValue(150)}</b>`));
  assert(subset('仅桌面 Code').includes(`<b>${context.lgTokenValue(50)}</b>`) && subset('仅桌面 Code').includes('<option selected>仅桌面 Code</option>'));
  const unpriced = context.lgMoney(sample).html;
  assert(unpriced.includes('订阅金额趋势') && unpriced.includes('data-lg-price-open="points"'));
  assert(!/Token|lg-usage-preview|用量趋势|¥0\.00/.test(unpriced));
  assert.strictEqual((unpriced.match(/data-lg-month=/g)||[]).length,6);
  assert.strictEqual((unpriced.match(/id="lg-bill-actions"/g)||[]).length,1);
  assert(unpriced.includes('价格生效月') && unpriced.includes('订阅实付'));
  const series = {unit:'百分比',points:[['2026-12-14T08:00:00+08:00',70],['2026-12-14T09:00:00+08:00',64]]};
  const history = context.lgQuotaHistory(sample[2],series);
  assert.strictEqual(history.change,'减少 6 个百分点');
  assert(context.lgBalancePlot(history).includes('polyline'));
  assert.strictEqual(context.lgQuotaHistory(sample[2],{...series,unit:'积分'}),null);
  assert.strictEqual(context.lgQuotaHistory(sample[4],series),null);
  assert.strictEqual(context.lgQuotaHistory(sample[2],{...series,points:series.points.slice(1)}),null);
  const flat = context.lgQuotaHistory(sample[2],{...series,points:series.points.map(([t])=>[t,64])});
  assert(flat.change==='余额持平' && !context.lgBalancePlot(flat).includes('NaN'));
  assert(context.lgQuotaCards([{id:'zero',name:'零',balance:quota(0,'%')}]).includes('>0%</strong>'));
  for (const value of [null, '', ' ', false, undefined, NaN]) assert(!context.lgHasQuota({balance:quota(value)}));
  assert(!context.lgHasQuota({balance:{status:'未核验',value:0}}));
  const nextReset = {at:Date.now()+86400000,kind:'重置'};
  assert.strictEqual(context.lgWasteInfo(sample[0],{runway:{rate_per_day:-500,basis_hours:12}},nextReset).projectedLeft,77);
  for (const series of [undefined, {}, {points:[[new Date().toISOString(),64]]},
    {runway:{rate_per_day:null,basis_hours:12}}, {runway:{rate_per_day:0,basis_hours:5.9}},
    {runway:{rate_per_day:-5}}, {runway:{rate_per_day:0,basis_hours:12,confidence:'low'}}]) {
    assert.strictEqual(context.lgWasteInfo(sample[2],series,nextReset),null,'缺少可靠速度时不能把当前余额当作重置时的剩余');
  }
  assert.strictEqual(context.lgWasteInfo(sample[2],{runway:{rate_per_day:0,basis_hours:6}},nextReset).projectedLeft,64);
  const firstReading = context.lgRunwayTable([{...sample[2],id:'no-history-yet'}]);
  assert(firstReading.includes('等待更多采样') && !firstReading.includes('不会用完'));
  const p = {id:'points',name:'示例',configured:true,channels:['web','bills'],enabled_channels:['web'],urls:{bills:'https://example.org/orders'}};
  const actions = (extra={},flags={}) => context.lgBillActions({ego_ready:true,products:[{...p,...extra}],...flags},sample);
  assert(actions().includes('授权并同步 示例 账单') && actions().includes('example.org'));
  assert(unpriced.indexOf('lg-amount-plot') < unpriced.indexOf('id="lg-bill-actions"'));
  const connected = actions({enabled_channels:['bills'],connection:{phase:'ok'},payment_count:2});
  assert(connected.includes('<details class="lg-sync-panel">') && connected.includes('1 个账户已同步'));
  assert(connected.includes('>同步</button>') && !connected.includes('>重新同步 示例 账单</button>'));
  assert(actions().includes('1 个待核对') && actions({connection:{phase:'waiting'}}).includes('1 个同步中'));
  assert(actions({enabled_channels:['web','bills'],connection:{phase:'ok',note:'额度已同步'}}).includes('尚未同步到付款记录'));
  assert(actions({enabled_channels:['bills'],payment_count:5,connection:{phase:'error',note:'登录失效'}}).includes('登录失效'));
  assert(!actions({connection:{phase:'waiting'}}).includes('data-lg-bills'));
  assert(!actions({id:'secret'}) && !actions({retired:true}) && !actions({channels:['web']}) && !actions({},{repo_data:true}));
  const sections = ['overview-money','overview-balances','lg-local-usage','overview-quota','overview-detail'].map(id=>ledgerHtml.indexOf(`id="${id}"`));
  assert(sections.every((at,i)=>at>=0 && (!i || at>sections[i-1])), '总账按金额、额度、用量、预测、明细依次展示');
  assert(ledgerHtml.includes('lg-wheel') && ledgerHtml.includes('data-lg-account='),'费用构成图关联到额度账户');
  let jumps = 0;
  el('overview-balances').scrollIntoView = () => { jumps++; };
  context.location.hash='#/overview?s=balances';
  vm.runInContext('render(); render()',context);
  assert.strictEqual(jumps,1,'更新额度时保持当前阅读位置');
  delete el('overview-balances').scrollIntoView;
  context.location.hash='#/overview';
  vm.runInContext('render()',context);
}
{
  const prevCosts = vm.runInContext('state.costs',context);
  const sample = [{id:'manual',name:'年费测试',paying:null,membership:{starts_at:'2024-01-01'}},
    {id:'bill',name:'订阅测试',payments:[{amount:2400,paid_at:'2026-01-31',currency:'CNY',cycle:'yearly'},
      {amount:20,paid_at:'2026-02-06',kind:'topup'}, {amount:22,paid_at:'2026-02-07',type:'refund'}]}];
  context.sampleCosts = {current_month:'2026-03',items:{manual:{amount:1200,cycle:'yearly',start_month:'2026-02'}},history:{'2026-02':{items:{manual:{amount:1200,cycle:'yearly'}},total_cny:100}}};
  vm.runInContext('state.costs=sampleCosts',context);
  const costs = context.monthlyCostSummary(sample);
  const invoice = [{id:'antigravity', name:'订阅', paying:true,plan:'Google AI Ultra (20 TB)',payments:[
    {amount:300, currency:'CNY', paid_at:'2026-03-01', cycle:null}, {amount:123456, paid_at:'2026-03-02'}]}];
  const reversed = context.monthlyCostSummary([{id:'workbuddy', paying:true, plan:'高级版 · 连续包月', payments:[
    {amount:140, paid_at:'2026-03-01', currency:'CNY', type:'refund', refund_confirmed_at:'2026-03-02'}]}]);
  assert.strictEqual(reversed.totalCny,0);
  assert.strictEqual(reversed.cashCny,0);
  const cashOnly = context.monthlyCostSummary(invoice);
  assert.strictEqual(cashOnly.totalCny,0);
  assert.strictEqual(cashOnly.cashCny,300);
  assert(context.lgAmountTrend(cashOnly,'paid').includes('¥300.00'));
  assert(context.lgMoney(invoice).html.includes('周期待确认'));
  const foreign = context.monthlyCostSummary([{id:'openai-pending',name:'外币月付',paying:true,payments:[
    {amount:12000,currency:'CLP',fx_cny:0.007,paid_at:'2026-03-13',cycle:'monthly'},
    {amount:9900,currency:'CLP',paid_at:'2026-02-13',cycle:'monthly'}]},
    {id:'antigravity',name:'外币订阅',paying:true,payments:[{amount:10,currency:'USD',fx_cny:7,paid_at:'2026-03-12',cycle:'monthly'},
    {amount:50,currency:'USD',type:'refund',paid_at:'2026-03-01',cycle:'monthly'}]}]);
  assert.strictEqual(foreign.cashCny,154);
  assert.strictEqual(foreign.totalCny,Math.round((84*19+70*20)/31*100)/100);
  assert(context.lgAmountTrend(foreign,'paid').includes('¥154.00'));
  const mixed = context.billPaymentSeries({payments:[{currency:'USD',amount:120,fx_cny:6,paid_at:'2026-02-01',cycle:'yearly'},
    {currency:'USD',amount:240,fx_cny:7,paid_at:'2026-03-01',cycle:'yearly'}, {currency:'CNY',amount:499,kind:'topup',paid_at:'2026-03-02'}]},['2026-03'],7,5);
  assert.strictEqual(mixed.original.get('2026-03').get('USD'),30);
  assert.strictEqual(mixed.series.get('2026-03'),200);
  assert.strictEqual(mixed.cycle,'yearly');
  assert.strictEqual(costs.totalCny,300);
  assert.strictEqual(new Map(costs.history).get('2026-01'),200);
  assert.strictEqual(new Map(costs.history).get('2026-02'),300);
  assert(!new Map(costs.history).has('2025-12'));
  assert(context.lgAmountTrend(costs,'monthly','2026-02').includes('¥300.00'));
  const paid = context.lgAmountTrend(costs,'paid','2026-01');
  assert(paid.includes('¥2,400.00') && !paid.includes('¥20.00') && !paid.includes('¥22.00') && !paid.includes('年费测试'));
  assert(paid.includes('<div class="lg-big num">¥2,400.00</div>') && paid.includes('1 月订阅实付'));
  assert(context.lgAmountTrend(costs,'monthly','2026-02').includes('<div class="lg-big num">¥300.00</div>'));
  assert(context.lgAmountTrend(costs,'paid','2026-02').includes('<div class="lg-big num">—</div>'),'无实付记录时不可沿用月摊金额');
  assert(context.lgAmountTrend(costs,'paid','2026-02').includes('暂无记录'));
  context.prevCosts = prevCosts;
  vm.runInContext('state.costs=prevCosts',context);
}
const blankAccount = [{name:'待补账户', id:'tb-unknown', paying:null, balance:{}}];
assert(context.monthlyCostBoard(blankAccount).includes('data-cost-id="tb-unknown"'));
assert(context.lgMoney(blankAccount).subscriptions.includes('余额待同步'));
{
  const sub = {id:'jimeng-vip',name:'测试会员',balance:{status:'已核验',unit:'积分',value:3290},subscription_quota:{remaining:3250,total:10000,until:'2099-03-07T08:30:00+08:00'}};
  assert.strictEqual(context.lgUsageRate(sub).pct.toFixed(1),'67.5');
  assert(context.lgQuotaCards([sub]).includes('订阅剩余 3,250 / 10,000'));
  assert(!context.lgQuotaCards([sub]).includes('总额 0'));
  assert.strictEqual(context.quotaDeadline(sub).at,Date.parse(sub.subscription_quota.until));
  const batches = [{bucket:'赠送积分',value:40,expires_at:'2099-02-20T23:59:00+08:00'}, {bucket:'订阅积分',value:3250,expires_at:sub.subscription_quota.until}];
  const j = {...sub,credit_batches:batches,membership:{verified:true,expires_at:'2099-09-07T08:15:00+08:00',auto_renew:false}};
  const card = context.lgQuotaCards([j]);
  assert(card.includes('赠送积分 40 · 02-20 23:59 到期') && card.includes('订阅积分 3,250 · 03-07 08:30 到期'));
  assert(card.includes('会员到期 2099-09-07 08:15') && card.includes('已关闭续订'));
  assert.strictEqual(context.quotaBatches(j).length,2);
  assert.strictEqual(context.quotaDeadline(j).at,Date.parse(batches[0].expires_at));
  assert.strictEqual(context.expiryEvents([j]).filter(e=>e.kind==='积分失效').length,2);
  const afterGift = {...j,credit_batches:[{...batches[0],expires_at:'2001-01-01T00:00:00+08:00'},batches[1]]};
  assert.strictEqual(context.quotaDeadline(afterGift).at,Date.parse(sub.subscription_quota.until));
  assert(!context.lgRunwayTable([j]).includes('无到期'));
  assert.strictEqual(context.lgUsageRate({...sub,subscription_quota:{...sub.subscription_quota,until:'2000-01-01'}}).pct,undefined);
  assert.strictEqual(context.lgUsageRate({...sub,subscription_quota:{...sub.subscription_quota,remaining:7000}}).pct,undefined);
}
const emptyMoney = context.lgMoney(blankAccount).html;
assert(emptyMoney.includes('待补账户') && emptyMoney.includes('1 个待补价格') && emptyMoney.includes('保存订阅价'));
assert(!emptyMoney.includes('0 个付费账户') && !emptyMoney.includes('lg-bars'));
const costRow = (id,value,cycle) => ({dataset:{priceFor:id},querySelector:q=>({value:q==='input'?value:q==='[name=cycle]'?cycle:'CNY'})});
const costInput = context.lgCostPayload({querySelectorAll:()=>[costRow('tb-unknown','1200','yearly'),costRow('skip','','monthly')]});
assert.deepStrictEqual(Object.keys(costInput),['tb-unknown']);
assert.throws(()=>context.lgCostPayload({querySelectorAll:()=>[costRow('skip','0','monthly')]}));
context.tempPrice=costInput['tb-unknown'];
vm.runInContext(`state.costs.items['tb-unknown']=tempPrice`,context);
assert.strictEqual(context.monthlyCostSummary(blankAccount).totalCny,100);
assert(!context.lgMoney(blankAccount).html.includes('data-price-for="tb-unknown"'));
assert(context.lgMoney(blankAccount).html.includes('id="lg-bill-actions"'), '已手填月费仍可同步账单');
assert.strictEqual(context.monthlyCostSummary(blankAccount).rows[0].byMonth.size,1);
assert(context.monthlyCostSummary([{id:'unknown-verified',paying:null,payments:[{paid_at:'2026-01-01',amount:30,cycle:'monthly'}]}]).rows[0].byBill);
vm.runInContext(`state.costs.items['tb-unknown'] = {amount:99,currency:'CNY'}`,context);
assert.strictEqual(context.monthlyCostSummary(blankAccount).totalCny,99);
vm.runInContext(`delete state.costs.items['tb-unknown']`,context);
// B 方案：总账页本身是「结论 → 待办 → 钱 → 额度跑道表」，旧的月费卡收进底部
// 「账单明细与编辑」。下面那批老断言验的是月费卡、额度趋势图、提醒条这些组件本身
// ——它们还在（编辑、点柱看构成都靠它们），所以把旧版整页拼出来接着验，不删覆盖。
const todoHtml = vm.runInContext('renderOverview(state.snapshot, state.requests)', context);
assert(ledgerHtml.includes('class="lg-page"'), '总账要走 B 方案的新页');
assert(/本月 ¥[\d,]+，/.test(ledgerHtml), '总账标题要直接给本月花费和结论');
assert(ledgerHtml.includes('class="lg-table"') && ledgerHtml.includes('按现在速度'), '额度要收成一张「按现在速度还能撑多久」的表');
assert(ledgerHtml.includes('lg-mix-row'), '钱花在哪要按账户列出构成');
assert(ledgerHtml.includes('id="overview-detail"') && ledgerHtml.includes('cost-board'), '每月构成与月费编辑在账单明细内');
{
  const details = el('overview-detail');
  let jumps = 0;
  details.scrollIntoView = () => { assert(details.open, '先展开明细再定位'); jumps++; };
  assert(todayHtml.includes('href="#/overview?s=detail"'));
  assert(!ledgerHtml.includes('id="overview-detail" open'), '普通总账默认收起明细');
  context.location.hash = '#/overview?s=detail';
  vm.runInContext('render()', context);
  assert(details.open && jumps === 1 && el('view').innerHTML.includes('今日实付明细'));
  details.open = false;
  vm.runInContext('state.lgDetailOpen=false; render()', context);
  assert(!details.open && jumps === 1, '刷新时不重新展开用户收起的明细');
  context.location.hash = '#/overview';
  vm.runInContext('render()', context);
  delete details.scrollIntoView;
}
assert(!/font-size:\s*(10|11)(\.\d+)?px/.test(ledgerHtml), '新页不得出现小于 12px 的内联字号');
// 标题里的待办件数与实际卡片数在 ≤6 件时必须完全一致，不能出现「写 4 件只画 3 张卡」。
const todoCountM = ledgerHtml.match(/(\d+) 件事要处理/);
if (todoCountM) {
  const n = Number(todoCountM[1]);
  const qM = ledgerHtml.match(/(\d+) 件小批次到期/);
  const q = qM ? Number(qM[1]) : 0;
  const cards = (ledgerHtml.match(/class="lg-todo is-/g) || []).length;
  const inline = (ledgerHtml.match(/class="lg-quota-risk is-/g) || []).length;
  assert.strictEqual(cards, Math.min(n + q - inline, 6), '余额卡内已展示的额度提醒不重复占用待办位');
}
// 待办卡的时间要能一眼看到：每张卡右上角都要有胶囊标签，文案只能是「剩 X 天/小时/分钟」「已用完」「今天」「距重置 X」。
const etaBadges = [...ledgerHtml.matchAll(/class="lg-todo-eta">([\s\S]*?)<\/span>\s*<\/span>/g)]
  .map((m) => m[1].replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim());
const todoCards = (ledgerHtml.match(/class="lg-todo is-/g) || []).length;
assert(etaBadges.length >= todoCards - 2, `待办卡必须带时间标签：${todoCards} 张卡只有 ${etaBadges.length} 个标签`);
assert(etaBadges.every((t) => /^(剩 )?(\d+ (分钟|小时|天)|已用完|已过期|今天|距重置 \d+ (分钟|小时|天))$/.test(t)),
  `时间标签文案不符合约定：${etaBadges.filter((t) => !/^(剩 )?(\d+ (分钟|小时|天)|已用完|已过期|今天|距重置 \d+ (分钟|小时|天))$/.test(t)).join('、')}`);

// 重置浪费预警：5 天内重置且按现速度预计还剩 ≥30%，进待办（琥珀）且在额度表里标「重置前预计剩」。
const wasteTest = vm.runInContext(`(() => {
  const soon = new Date(Date.now() + 3 * 86400000).toISOString();
  const fakeItem = { id: '__waste_demo__', name: 'Demo 重置账户', balance: { status: '已核验', value: 78, unit: '百分比' },
    quota: { reset_at: soon, reset_label: '3 天后' } };
  const fakeSpend = { id: '__waste_demo__', points: [[new Date(Date.now()-86400000).toISOString(),83],[new Date().toISOString(),78]], runway: { rate_per_day: -5, days_left: 15.6, basis_hours: 24 } };
  const w = lgWasteInfo(fakeItem, fakeSpend, { kind: '重置', at: Date.parse(soon), label: '12-08' });
  const noW = lgWasteInfo({ ...fakeItem, balance: { ...fakeItem.balance, value: 15 } }, fakeSpend, { kind: '重置', at: Date.parse(soon), label: '12-08' });
  const unverified = lgWasteInfo({ ...fakeItem, balance: { ...fakeItem.balance, status:'未核验' } }, fakeSpend, {kind:'重置',at:Date.parse(soon)});
  return { w, noW, unverified };
})()`, context);
assert.strictEqual(wasteTest.unverified,null,'未核验的历史余额不产生额度浪费提醒');
assert.strictEqual(wasteTest.w?.projectedLeft,63);
assert(wasteTest.w && wasteTest.w.projectedLeft >= 30 && wasteTest.w.needPerDay > 0, '5 天内重置且预计剩 ≥30% 必须触发浪费预警');
assert(wasteTest.noW === null, '剩余不多（<30%）时不应误报浪费预警');

{
  const at = Date.parse('2026-12-22T09:58+08:00');
  const series = {points:[['2026-12-15T04:09+08:00',100],['2026-12-15T10:10+08:00',100],['2026-12-15T12:58+08:00',93]],runway:{confidence:'ok',basis_hours:8.8,days_left:4.9,rate_per_day:-19.05}};
  const dl = {at,cycle:'周额度'};
  assert.strictEqual(context.lgCycleSpend(series,dl).runway.days_left,null,'跨周样本本期不足六小时');
  assert.strictEqual(context.lgCycleSpend({...series,points:series.points.slice(1)},dl).runway.days_left,null);
  const later = context.lgCycleSpend({...series,points:[...series.points,['2026-12-15T18:10+08:00',60]]},dl);
  assert.strictEqual(later.runway.days_left,0.5,'仅用本期八小时内的消耗率');
  const result = vm.runInContext(`(() => {
    const billing = state.billing, spend = state.spend;
    try {
      const items = [0,12,93].map((value,i)=>({id:'test-'+i,name:'账户'+i,balance:{status:'已核验',unit:'百分比',value}}));
      state.billing = {items};
      state.spend = {series:items.map(({id},i)=>({id, runway:{days_left:[0,1,4.9][i],confidence:i===0?'low':'ok',basis_hours:[1,12,2][i]}}))};
      const risks = lgTodos().filter(t=>t.quotaId);
      return {cards:lgQuotaCards(items,risks), board:lgTodoBoard(risks), mixed:lgTodoBoard([...risks,{title:'采集异常',tone:'red',href:'#',key:'系统',detail:'检查',act:'查看'}])};
    } finally {state.billing=billing; state.spend=spend;}
  })()`,context);
  assert.strictEqual((result.cards.match(/class="lg-quota-risk/g)||[]).length,2);
  assert(result.cards.includes('额度已用完') && result.cards.includes('预计 24 小时后用完'));
  assert(!result.cards.split('data-quota-id="test-2"')[1].includes('lg-quota-risk'));
  assert.strictEqual(result.board,'');
  assert(result.mixed.includes('采集异常') && !result.mixed.includes('账户'));
}
// 带毫秒 / 微秒的 ISO 时刻：必须按它自带的时区算，不能当成北京时间（差 8 小时）。
const fracTz = vm.runInContext(`(() => {
  const dl = deadlineFromText('2026-12-06T10:08:56.789012+00:00');
  return dl && Math.abs(dl.at - Date.parse('2026-12-06T10:08:56.789Z')) < 1000;
})()`, context);
assert(fracTz, '带小数秒的 ISO 时刻要按自带时区解析');

// 分批积分：只到期一小批时必须写清「这一批多少 + 占几成」，并降为中性，不能按整笔报警。
const batchTest = vm.runInContext(`(() => {
  const soon = new Date(Date.now() + 6 * 3600e3).toISOString();
  const fake = { id: '__batch_demo__', name: 'Demo 分批账户', balance: { value: 10000, unit: '积分', status: '已核验' },
    credit_batches: [
      { value: 20, expires_at: soon, expires_label: 'soon' },
      { value: 9980, expires_at: new Date(Date.now() + 40 * 864e5).toISOString(), expires_label: 'later' },
    ] };
  const prev = state.billing;
  state.billing = { items: [fake] };
  const todos = lgTodos();
  const dl = quotaDeadline(fake);
  const board = lgTodoBoard(todos);
  state.billing = prev;
  return { share: lgShare(20, 10000, '积分'), batchShare: lgBatchShare(fake, dl), cyc: lgCycleBadge(fake, dl),
    tone: todos[0] && todos[0].tone, key: todos[0] && todos[0].key, scope: todos[0] && todos[0].scope, board };
})()`, context);
assert(batchTest.share && Math.abs(batchTest.share.pct - 0.2) < 0.01, '占比必须按「这一批 / 总额」算');
assert(batchTest.batchShare && batchTest.batchShare.pct < 1, '额度表要能解析 hint 里的「这一批 / 总额」');
assert(batchTest.cyc && batchTest.cyc.label === '小批次', '不到一成的批次在周期列要标「小批次」');
assert(batchTest.tone === 'quiet', '小批次到期必须降为中性，不能按整笔变红或琥珀');
assert(batchTest.key === '小批次到期' && /不到 1%/.test(batchTest.scope || ''), '卡片要写明「小批次」与占比');
assert(/is-quiet/.test(batchTest.board) && /仅 20 积分/.test(batchTest.board), '小批次卡片要渲染中性样式并给出这一批的数量');

// 两天以内说到小时：说「1 天」等于没说，今天还是明天差很多。
assert(vm.runInContext('lgSpan(1.5)', context) === '36 小时', '1 天半必须说成 36 小时');
assert(vm.runInContext('lgSpan(3)', context) === '3 天', '三天以上才按天说');
assert(vm.runInContext('lgSpan(0.02)', context) === '29 分钟', '不到一小时按分钟');

// 分批积分要按行排：每批的量、到期时刻、还剩多久；不到 5 天的行标红。
const batchRowsTest = vm.runInContext(`(() => {
  const mk = (days) => new Date(Date.now() + days * 864e5).toISOString();
  const b = { id: '__bl__', name: 'Demo 分批', balance: { value: 1000, unit: '积分' },
    credit_batches: [
      { value: 300, expires_at: mk(3) }, { value: 700, expires_at: mk(30) },
    ] };
  const rows = lgBatchRows(b);
  const html = lgBatchBlock(rows);
  return { n: rows && rows.groups.length, html, red: (html.match(/is-red/g) || []).length, unit: rows && rows.unit };
})()`, context);
assert(batchRowsTest.n === 2, '两批积分要出两行明细');
assert(batchRowsTest.red === 1, '3 天后到期的那一行要标红，30 天后那行不标');
assert(/300 积分/.test(batchRowsTest.html) && /700 积分/.test(batchRowsTest.html), '每行要写出这一批有多少');
assert(/3 天后/.test(batchRowsTest.html) && /30 天后/.test(batchRowsTest.html), '每行要有还剩多久');
// 周期标签：周额度、月额度、日额度、5h 额度要写进 quotaDeadline.kind，不能只写笼统的「重置」。
const cycTest = vm.runInContext(`(() => {
  const future = new Date(Date.now() + 4 * 86400000).toISOString().slice(0, 10);
  const mk = (name, reset) => quotaDeadline({ balance: { value: 50, unit: '百分比' }, usage_windows: [{ name, used_percent: 50, reset_label: reset }] });
  return {
    week: mk('每周用量限制', future + ' 14:00（北京时间）'),
    month: mk('每月使用限额', future + ' 14:00（北京时间）'),
    day: mk('每日免费额度', future + ' 00:00（北京时间）'),
    h5: mk('Gemini 5 小时池', future + ' 18:00（北京时间）'),
  };
})()`, context);
assert(cycTest.week && cycTest.week.kind === '周额度重置', '周池要标「周额度重置」，实际：' + JSON.stringify(cycTest.week));
assert(cycTest.month && cycTest.month.kind === '月额度重置', '月池要标「月额度重置」，实际：' + JSON.stringify(cycTest.month));
assert(cycTest.day && cycTest.day.kind === '日额度重置', '日池要标「日额度重置」，实际：' + JSON.stringify(cycTest.day));
assert(cycTest.h5 && cycTest.h5.kind === '5h 额度重置', '5h 池要标「5h 额度重置」，实际：' + JSON.stringify(cycTest.h5));
assert(ledgerHtml.includes('<th>周期</th>') && ledgerHtml.includes('class="lg-cyc '), '额度表必须单独设「周期」列并渲染周期胶囊');
// 同时有周池和 5h 池且用量相同时（如刚重置同为 0%），主口径必须选周池，不能被更早重置的 5h 池抢走。
const tieTest = vm.runInContext(`(() => {
  const soon = new Date(Date.now() + 1 * 86400000).toISOString().slice(0, 10);
  const week = new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10);
  return quotaDeadline({
    balance: { value: 100, unit: '百分比' },
    usage_windows: [
      { name: 'Gemini 每周池', used_percent: 0, reset_label: week + ' 10:23（北京时间）' },
      { name: 'Gemini 5 小时池', used_percent: 0, reset_label: soon + ' 15:23（北京时间）' },
      { name: '第三方模型每周池', used_percent: 2.2, reset_label: week + ' 16:34（北京时间）' },
    ],
  });
})()`, context);
assert(tieTest && tieTest.kind === '周额度重置' && tieTest.cycle === '周额度', '周池与 5h 池同为 0% 时必须选周池，实际：' + JSON.stringify(tieTest));
// 跑道表默认过滤掉现金充值（元/美元）和非模型无周期会员，保留全部积分/百分比/流量额度账户。
// 屏蔽名单现在来自本机配置（state.settings.runway_muted），不是代码里的固定表；
// 这里先按「配置里写了这两个」注入，验证配置真的生效。
vm.runInContext("state.settings = { runway_muted: ['listenhub', 'openai'] }", context);
const filterTest = vm.runInContext(`(() => {
  return {
    cny: lgIsRunwayExcluded({ balance: { value: 5, unit: '元' } }, null),
    usd: lgIsRunwayExcluded({ balance: { value: 11, unit: '美元' } }, null),
    bili: lgIsRunwayExcluded({ category: '非模型', balance: { value: 0, unit: '大积分' } }, null),
    pts: lgIsRunwayExcluded({ balance: { value: 100, unit: '积分' } }, null),
    pct: lgIsRunwayExcluded({ balance: { value: 70, unit: '百分比' } }, { kind: '周额度重置' }),
    gb: lgIsRunwayExcluded({ category: '非模型', balance: { value: 38, unit: 'GB' } }, { kind: '套餐流量重置' }),
    listen: lgIsRunwayExcluded({ id: 'listenhub', name: 'ListenHub', balance: { value: 100, unit: '积分' } }, null),
    openai: lgIsRunwayExcluded({ id: 'openai-pending', name: 'OpenAI / Codex', balance: { value: 67, unit: '百分比' } }, { kind: '月额度重置' }),
  };
})()`, context);
assert(filterTest.cny && filterTest.usd && filterTest.bili, '现金充值与非模型无周期会员默认必须隐藏');
assert(filterTest.listen && filterTest.openai, 'ListenHub 与 OpenAI 默认必须从跑道表隐藏');
assert(!filterTest.pts && !filterTest.pct && !filterTest.gb, '积分、百分比、流量重置账户默认必须展示');
// 反过来也要锁住：配置里没写这两个，它们就必须出现。
// 这条防的是「把某个人的常用/不常用账户当成产品默认」——公开仓库里不该有这种隐藏。
vm.runInContext("state.settings = { runway_muted: [] }", context);
const noMute = vm.runInContext(`(() => ({
  listen: lgIsRunwayExcluded({ id: 'listenhub', name: 'ListenHub', balance: { value: 100, unit: '积分' } }, null),
  openai: lgIsRunwayExcluded({ id: 'openai-pending', name: 'OpenAI / Codex', balance: { value: 67, unit: '百分比' } }, { kind: '月额度重置' }),
}))()`, context);
assert(!noMute.listen && !noMute.openai, '未配置 runway_muted 时不得屏蔽任何账户');
vm.runInContext("state.settings = { runway_muted: ['listenhub', 'openai'] }", context);
// 渲染层面再验一次：默认视图文本里不该再出现这两个产品名。
const runwayHtml = vm.runInContext("lgRunwayTable(state.billing.items.filter(i=>!i.hidden))", context);
assert(/每个额度还能撑多久/.test(runwayHtml), '额度跑道表应正常渲染');
assert(!/listenhub|openai/i.test(runwayHtml.replace(/<[^>]+>/g, '')), '默认视图不得出现 ListenHub / OpenAI');
// 被排除的账户（充值现金 / 非模型会员 / 手动屏蔽）一律不进这张表，也不留「查看已隐藏」入口。
const excludedNames = vm.runInContext(`state.billing.items
  .filter(i => !i.hidden && i.balance && Number.isFinite(Number(i.balance.value)))
  .filter(i => lgIsRunwayExcluded(i, quotaDeadline(i)))
  .map(i => i.name).filter(Boolean)`, context);
assert(excludedNames.length > 0, '夹具里应存在被排除的账户，否则这条断言没意义');
assert(excludedNames.every(n => !runwayHtml.includes(n)), `被排除的账户不得出现在额度表：${excludedNames.join('、')}`);
assert(!/查看已隐藏/.test(runwayHtml), '额度表不再保留「查看已隐藏」入口');
assert(!/data-lg-sort="all"/.test(runwayHtml), '额度表只保留最紧的在前 / 按花费两种排序');

// 分批明细必须待在「重置 / 到期」这一格里。跨列子行会落在「剩余」下面，看着像把到期时间塞进了余额。
assert(!/lg-sub/.test(runwayHtml), '分批明细不得再用跨列子行');
// 示例账本里可能一个多批账户都没有，那就没有分批明细可验——这条只在数据具备时才是硬要求。
const blHosts = vm.runInContext(
  "state.billing.items.filter(i=>!i.hidden&&(i.credit_batches||[]).length>1).length",
  context
);
if (blHosts) {
  assert(/<td class="lg-r">(?:(?!<\/td>)[\s\S])*?lg-bl-row/.test(runwayHtml), '分批明细要渲染在「重置 / 到期」单元格内');
  assert(/lg-bl-cap/.test(runwayHtml) && /北京时间/.test(runwayHtml), '分批明细要标「共 N 批 · 北京时间」');
} else {
  console.log('Runway: 账本里没有多批账户，分批明细断言跳过');
}

// 「今天 / 明天」按北京日历说：标签写 12-06 但其实是今天下午时，人按自己日历会算成明天。
const dayWordTest = vm.runInContext(`(() => ({
  today: lgDayWord(Date.now()),
  far: lgDayWord(Date.now() + 40 * 864e5),
  soon: lgWhenLabel({ at: Date.now() + 4 * 3600e3, label: '12-06 16:25 北京' }),
  dateOnly: lgWhenLabel({ at: Date.now() + 4 * 3600e3, label: '12-24' }),
}))()`, context);
assert(dayWordTest.today === '今天', '当天到期的要说「今天」');
assert(dayWordTest.far === '', '远处的日期不该硬套今天 / 明天');
assert(/^(今天|明天) \d{2}:\d{2} 北京$/.test(dayWordTest.soon), `带时刻的到期标签要换成今天 / 明天：${dayWordTest.soon}`);
assert(dayWordTest.dateOnly === '12-24', '只有日期没有时刻的标签不能被改成「今天」');
// 时间口径：UTC 输入的历史领取记录也要按北京时间显示，不得早 8 小时；
// 乐观更新写出去的时刻必须是 +08:00，而不是 Z。
const whenTest = vm.runInContext(`({
  utc: pkWhen('2026-12-05T20:00:00.000Z'),
  bj: pkWhen('2026-12-06T04:00:00+08:00'),
  now: bjIsoNow(),
})`, context);
assert(whenTest.utc === '12-06 04:00', `UTC 领取时间必须换算成北京时间，实际：${whenTest.utc}`);
assert(whenTest.utc === whenTest.bj, `同一时刻的 UTC 与 +08:00 写法必须显示一致：${whenTest.utc} / ${whenTest.bj}`);
assert(/\+08:00$/.test(whenTest.now), `乐观更新必须写 +08:00，实际：${whenTest.now}`);
// 到期标签口径：只要带时刻，就必须写明「北京」，否则读者分不清是哪个时区的几点。
const dlLabels = vm.runInContext(`state.billing.items.filter(i=>!i.hidden)
  .map(i => (quotaDeadline(i) || {}).label).filter(Boolean)`, context);
const clockLabels = dlLabels.filter(l => /\d{1,2}:\d{2}/.test(l));
assert(clockLabels.length > 0, '夹具里应存在时刻型到期标签，否则这条断言没意义');
assert(clockLabels.every(l => /北京/.test(l)),
  `时刻型到期标签必须标北京：${clockLabels.filter(l => !/北京/.test(l)).join('、')}`);
// 到期列要能一眼看出还剩几天，不能只有日期让人自己换算。
const etaTest = vm.runInContext(`(() => {
  const H = 3600e3, D = 86400e3, now = Date.now();
  return {
    in3d: lgEta(now + 3 * D).text,
    in5h: lgEta(now + 5 * H).text,
    past2d: lgEta(now - 2 * D).text,
    soonTone: lgEta(now + 1 * D).tone,
    calmTone: lgEta(now + 20 * D).tone,
    text: lgDeadlineText({ at: now + 3 * D, label: '12-09 08:00 北京', kind: '周额度重置' }),
  };
})()`, context);
assert(etaTest.in3d === '还有 3 天', `未来 3 天应显示「还有 3 天」，实际：${etaTest.in3d}`);
assert(etaTest.in5h === '还有 5 小时', `不到一天应按小时说，实际：${etaTest.in5h}`);
assert(etaTest.past2d === '已过 2 天', `过期应显示「已过」，实际：${etaTest.past2d}`);
assert(etaTest.soonTone === 'now' && etaTest.calmTone === '', '临近到期才着色：1 天红、20 天不着色');
assert(/12-09 08:00 北京 · 还有 3 天/.test(etaTest.text), `到期文案应带相对量，实际：${etaTest.text}`);
const etaRow = /<td class="lg-r">[^<]*(?:<b>)?12-/.test(runwayHtml) || /lg-eta/.test(runwayHtml);
assert(etaRow, '额度表到期列必须渲染相对剩余时间');
assert((runwayHtml.match(/lg-eta/g) || []).length >= 2, '多个账户有到期时刻时必须都带相对量');
assert(!todoHtml.includes('想做：') && !todoHtml.includes('想做：申请补对比'), '想做申请不再出现在总览待办或口径条');
assert(!todoHtml.includes('待处理</b>'), '总览不该再渲染队列状态机');
assert(!todoHtml.includes('href="#/billing"') && !todoHtml.includes("#/billing"), '总览不再链到已下线的额度页');

// 侧栏：今天 + 运行（任务 / 服务）+ 账本（总账 / 福利 / 模型 / 评估）。
// 名字要能看出点进去干嘛。不恢复完整账本入口。
const navHtml = el('nav').innerHTML;
const navLabels = [...navHtml.matchAll(/<span class="label">([^<]+)<\/span>/g)].map(m => m[1]);
assert(JSON.stringify(navLabels) === JSON.stringify(['今天', '任务', '服务', '总账', '福利', '模型', '评估']),
  `侧栏应为（今天/任务/服务/总账/福利/模型/评估），实际是 ${JSON.stringify(navLabels)}`);
assert(navHtml.includes('class="nav-title">运行') && navHtml.includes('class="nav-title">账本'), '侧栏要分「运行」「账本」两组');
assert(!navHtml.includes('总览') && !navHtml.includes('选型') && !navHtml.includes('调用'), '侧栏不再使用总览/选型/调用作一级入口');
assert(!navHtml.includes('资产') && !navHtml.includes('对比'), '「资产」与「对比」不得再占侧栏入口');

// 评估页：没有数据时必须明说「还没跑」，有数据时只给样本够的排名。
// 这条最容易做错：样本不足还硬排名，等于编数字。
context.location.hash = '#/eval';
vm.runInContext('state.evals=null;render()', context);
const evEmpty = el('view').innerHTML;
assert(evEmpty.includes('评估还没加载') || evEmpty.includes('还没有跑过一次基线'), '评估页无数据时要给明确空态');

const evFixture = {
  ok: true, min_samples: 8, max_calls: 60,
  suites: [{ id: 'code-stdlib', name: '代码 · 纯标准库', why: '', repeat: 3, tasks: [{ id: 't1', title: 't1' }, { id: 't2', title: 't2' }, { id: 't3', title: 't3' }] }],
  targets: [
    { id: 'a', name: '通道甲', model: 'model-a', protocol: 'HTTP API', key_ready: true, bin_ready: true },
    { id: 'b', name: '通道乙', model: '默认模型', protocol: 'CLI', key_ready: true, bin_ready: true },
  ],
  runs: [],
  latest: {
    run_id: '20261211-100000-abcd', status: 'done', total: 9, done: 9,
    targets: [], suites: [],
    rows: [
      { target: 'a', model: 'model-a', attempts: 9, graded: 9, accuracy: 0.889, stability: 0.667, availability: 1, latency_median_ms: 3200, errors: 0, timeouts: 0, enough: true },
      { target: 'b', model: '默认模型', attempts: 3, graded: 3, accuracy: 0.667, stability: null, availability: 1, latency_median_ms: 9000, errors: 0, timeouts: 0, enough: false },
    ],
    results: [{ target: 'a', task: 't1', ok: true, score: 1, reason: '测试全通过', text: 'def solve(): pass', elapsed_ms: 3000 }],
  },
};
vm.runInContext('state.evals=' + JSON.stringify(evFixture) + ';state.evSel=null;state.evOpen=null;render()', context);
const evHtml = el('view').innerHTML;
assert(evHtml.includes('通道甲') && evHtml.includes('model-a'), '评估页要写清是「哪条通道上的哪个模型」');
assert(evHtml.includes('89%'), '正确率要按百分数渲染');
assert(evHtml.includes('样本不足'), '判分次数不够的行必须写「样本不足」，不能参与排名');
assert(evHtml.includes('判分') && evHtml.includes('有效判分'), '要给出有效判分的样本量');
assert(evHtml.includes('data-ev-run'), '评估页要有「开始评估」入口');
assert(document.title === '评估 · Tokenbook', '评估页标签页标题应随页面变化，实际：' + document.title);

// 羊毛页：条目来自 offers.js，页面必须真的把它们渲染出来，而不是一个空壳。
context.location.hash = '#/free';
vm.runInContext('state.claims={items:{},log:[]};render()', context);
const freeHtml = el('view').innerHTML;
const offerCount = vm.runInContext('OFFERS.length', context);
assert(offerCount >= 8, '免费额度目录至少要有 8 条，实际 ' + offerCount);
assert(freeHtml.includes('<h1>') && freeHtml.includes('今天还能领'), '领额度页要有标题与「今天还能领」');
// 标签页标题得跟着页面走，否则三个窗口开着分不清哪个是哪个。
assert(document.title === '福利 · Tokenbook', '标签页标题应随页面变化，实际：' + document.title);
// B 方案：待领的每条一行（pk-row），已领 / 自动发放 / 过期收进「不用你动手的」（pk-quiet-row）。
// 两边加起来必须正好是全部条目——一条都不能丢，也不能重复。
const pkRows = (freeHtml.match(/class="pk-row"/g) || []).length;
const pkQuiet = (freeHtml.match(/class="pk-quiet-row/g) || []).length;
assert(pkRows + pkQuiet === offerCount, `每条目都要渲染且只渲染一次：待领 ${pkRows} + 不用管 ${pkQuiet} ≠ ${offerCount}`);
assert(pkRows === vm.runInContext("OFFERS.filter(o=>o.mode!=='passive'&&!(o.deadline&&o.deadline<new Date(Date.now()+8*3600e3).toISOString().slice(0,10))).length", context),
  '待领区只放需要动手、没过期、没领过的条目');
assert((freeHtml.match(/data-claim="/g) || []).length === pkRows, '只有需要动手的条目才给勾选框，被动发放的不给');
assert(freeHtml.includes('登录即发放') && freeHtml.includes('不用你动手的'), '被动发放要收进「不用你动手的」并写明登录即发放');
assert(freeHtml.includes('offer-group') && freeHtml.includes('每天') && freeHtml.includes('每月'), '待领按节奏分组');
assert(/今天还有 \d+ 项要领/.test(freeHtml), '标题要直接说今天还有几项要领');
// 折算只算有单价的：给一个不可能出现在目录里的额外数，确认合计不是「条目数 × 某个值」。
const worthSum = vm.runInContext("OFFERS.filter(o=>o.mode!=='passive'&&o.worth!=null&&!(o.deadline&&o.deadline<new Date(Date.now()+8*3600e3).toISOString().slice(0,10))).reduce((s,o)=>s+o.worth,0)", context);
const worthTxt = vm.runInContext(`formatNum(Math.round(${worthSum}*100)/100)`, context);
assert(freeHtml.includes('¥' + worthTxt) && freeHtml.includes('free-total'),
  '今天还能领的合计只累加有单价的条目，实际要找 ¥' + worthTxt);
const dailyWorth = vm.runInContext("OFFERS.filter(o=>o.cadence==='daily'&&o.mode!=='passive'&&o.worth!=null).reduce((s,o)=>s+o.worth,0)", context);
assert(freeHtml.includes('free-split') && freeHtml.includes('每天') && freeHtml.includes('每月'),
  '合计旁要按每天/每月/一次性拆开，不能让月度额度看起来像每天都能拿');
assert(worthSum > dailyWorth, '夹具要能体现「合计远大于每天」，否则这条断言没意义');
// 勾上一条之后：它从待领里消失、出现在「已领」里，勾选框按下态，合计随之减少。
vm.runInContext("state.claims={items:{'workbuddy-daily':{at:new Date().toISOString(),by:'manual',ok:true}},log:[]};render()", context);
const freeAfter = el('view').innerHTML;
const wbPending = freeAfter.split('<li class="pk-row">').some(seg => seg.includes('<b>WorkBuddy</b>') && seg.indexOf('</li>') > seg.indexOf('<b>WorkBuddy</b>'));
assert(!wbPending, '勾过的条目要离开待领区');
const wbRow = freeAfter.split('<li class="pk-quiet-row').find(seg => seg.includes('<b>WorkBuddy</b>')) || '';
assert(wbRow.includes('is-done') && wbRow.includes('已领'), '勾过的条目要在「不用你动手的」里显示已领，实际：' + wbRow.slice(0, 120));
assert(wbRow.includes('aria-pressed="true"'), '已领的勾选框要按下态（再点可撤销）');
assert(!freeAfter.includes('¥' + worthTxt), '领完之后合计要减掉这一条');
// 撤销要能回到待领，不能留下「已领但没有记录」。
vm.runInContext("state.claims={items:{},log:[]};render()", context);
assert(el('view').innerHTML.split('<li class="pk-row">').some(seg => seg.includes('<b>WorkBuddy</b>')), '清空记录后回到待领');
console.log('Free: ' + offerCount + ' 条目渲染，勾选与合计联动');
// 下面的断言都基于总览页：hash 不还回去，后面拿到的就是羊毛页的 HTML。
context.location.hash = '#/overview';
vm.runInContext('render()', context);

// 总览首屏是「月度消费 → 历史消费 → 额度趋势」，不再让选型速查抢占核心位置。
assert(todoHtml.includes('月度总消费') && todoHtml.includes('历史消费趋势'), '总览必须展示月度消费与历史趋势');
assert(todoHtml.includes('cost-history-svg') && todoHtml.includes('原币构成') && todoHtml.includes('cost-bar') && !todoHtml.includes('>待录入<'), '月费按套餐目录自动计价并用柱状图绘制历史消费');
assert(todoHtml.includes('购入时间轴') && todoHtml.includes('buy-timeline') && !todoHtml.includes('cost-events'), '购入明细收进可折叠时间轴，不写在图下方');
assert(todoHtml.includes('¥175'), '手动历史快照优先覆盖推算值');
// 历史消费不只是一张图：每根柱子都要能点，点完图下换出那个月的构成。
// 「只能看到本月的钱花在谁身上」是这轮要修的问题，所以按交互验，不只看文案。
assert(/data-cost-month="\d{4}-\d{2}"/.test(todoHtml), '柱状图每根柱子都要带可点的月份');
assert(todoHtml.includes('cost-sel-band') && todoHtml.includes('is-selected'), '选中的月份要有底色带与高亮');
assert(todoHtml.includes('cost-mix-head'), '图下要有「所选月份构成」的表头');
vm.runInContext("selectCostMonth('2026-10')", context);
const pickedCost = el('overview-cost-history').innerHTML;
assert(pickedCost.includes('2026 年 10 月构成'), '点 10 月要换成 10 月的构成，实际：' + pickedCost.slice(0, 160));
assert(/data-cost-month="2026-11"[^>]*>回到本月/.test(pickedCost) || pickedCost.includes('回到本月'), '看历史月份时要能一键回到本月');
vm.runInContext("selectCostMonth('2026-11')", context);
assert(el('overview-cost-history').innerHTML.includes('本月构成'), '回到本月后表头要写回「本月构成」');
// 左卡原来只有四行字，被右栏拉高后中间空出近 170px。补的两块必须是真数据，
// 不能是装饰：「上月对比」给差额，「近 N 个月」给总计与均值。
assert(todoHtml.includes('cost-compare') && todoHtml.includes('上月对比'), '左卡要有上月对比（两条轨道 + 差额）');
assert(todoHtml.includes('cost-stats') && /近 \d+ 个月/.test(todoHtml) && todoHtml.includes('月均') && todoHtml.includes('最高'), '左卡要有近 N 个月的总计、月均与最高月');
assert(!/¥NaN|¥undefined|undefined%/.test(todoHtml), '统计块不得出现 NaN/undefined');
// 汇率必须来自 state.costs（这条 fixture 设的是 7.25）。如果模板绕过数据直接印
// 兜底常量，美元账户的汇总就会跟着某个写死的数字漂。
assert(todoHtml.includes('1 USD = 7.25'), '汇率要读 state.costs.usd_to_cny，不能在模板里写死');
assert(todoHtml.includes('不同产品的额度与积分趋势') && !todoHtml.includes('按模型领域切分') && !todoHtml.includes('QUOTA BY DOMAIN'), '额度趋势按到期排列，不再按领域切块');
// 额度趋势要覆盖所有在消耗的账户，付费与否都画。WorkBuddy 现在是高级版
// （¥140/月连续包月），照样要出现在趋势里——「买了会员」不该让它从图上消失。
const quotaHtml = todoHtml.slice(todoHtml.indexOf('quota-board'));
// 账户名从 spend 序列里取：有消耗的那个账户必须在图里，与它叫什么都无关。
const trendName = vm.runInContext(
  "(()=>{const s=(state.spend&&state.spend.series||[])[0];if(!s)return '';const b=state.billing.items.find(i=>i.id===s.id);return b?b.name:''})()",
  context
);
assert(trendName && quotaHtml.includes(trendName), `有消耗的账户 ${trendName} 必须进额度趋势`);
const freeTrendNames = vm.runInContext(
  "state.billing.items.filter(i=>i.paying!==true&&!i.hidden&&i.balance).map(i=>i.name)",
  context
);
if (freeTrendNames.length) assert(quotaHtml.includes('不计月费'), '免费账户的趋势卡要标「不计月费」');
// 积分分批到期：一批一个日期一个量。只写「积分到期 12-03」而总额 6,000 在上面，
// 会读成「6,000 明天全没了」。有 ≥2 批的账户必须把批次量和日期排出来。
const multiBatch = vm.runInContext("state.billing.items.filter(i=>!i.hidden&&(i.credit_batches||[]).filter(q=>Number(q.value)>0).length>1).map(i=>i.id)", context);
if (multiBatch.length) {
  assert(quotaHtml.includes('quota-batches'), '多批积分账户要画出分批明细');
  assert(/首批积分(到期|重置)/.test(quotaHtml), '多批时到期标签要写「首批」，不能暗示总额当天全到期');
}
const jmDue = vm.runInContext("(()=>{const b=state.billing.items.find(i=>i.id==='jimeng-vip');if(!b)return null;const d=quotaDeadline(b);return d?{kind:d.kind,hint:d.hint}:null})()", context);
if (jmDue) {
  assert(/首批/.test(jmDue.kind) && /\d \/ /.test(jmDue.hint), '即梦的到期行要写「首批 50 / 6,000」，实际：' + JSON.stringify(jmDue));
}
assert(todoHtml.includes('额度消耗照常进趋势'), '消费卡要点名不产生月费的账户，别把「额度在掉」读成「在花钱」');

// 套餐档位 → 月费。WorkBuddy 一度被写死成 0 元免费，于是「升级到高级版」
// 这件事永远算不进月费。价格必须按账本里的 plan 现算。
const wbCase = (plan) => JSON.parse(vm.runInContext(`JSON.stringify(planPricing({id:'workbuddy',plan:${JSON.stringify(plan)}}))`, context));
const wbAdv = wbCase('高级版 · 连续包月');
assert(wbAdv && wbAdv.amount === 140 && wbAdv.currency === 'CNY' && wbAdv.cycle === 'monthly',
  `高级版连续包月必须按 ¥140/月计价，实际 ${JSON.stringify(wbAdv)}`);
assert(wbCase('高级版 · 月付').amount === 199, '月付要按官方标价 ¥199，不能继续用 7 折价');
assert(wbCase('标准版 · 连续包年').amount === 672 && wbCase('标准版 · 连续包年').cycle === 'yearly',
  '连续包年要按年价 ¥672 并标记 yearly（月费表按月摊）');
assert(wbCase('体验版').amount === 0, '体验版必须计 0 元，不能按付费档算');
assert(wbCase('旗舰版 · 连续包月').amount === 700, '旗舰版连续包月是 ¥700');
// 有账单之后，月费表写的是「账单实付摊到本月」，不是套餐目录价——
// 会员升级后应优先采用已核验的付款记录。
// 有账单之后月费表要按「实付摊到本月」写，不能退回目录价。具体金额随账本变，
// 只锁写法与币种，别把某个月的 ¥140 钉进来。示例账本没有账单明细，这条只在有账单时生效。
const hasBillRow = vm.runInContext(
  "(()=>{const s=monthlyCostSummary((state.billing||{}).items||[]);return (s.bills||0)>0})()",
  context
);
if (hasBillRow) {
  assert(/按账单实付 · 本月摊 ¥[\d,]+/.test(todoHtml), '有账单时月费表要按账单实付写，实际未见「按账单实付 · 本月摊 ¥…」');
} else {
  console.log('Cost: 账本里没有账单明细，按账单实付的文案断言跳过');
}
// 迷你趋势图：中性曲线 + 极淡面积 + 端点红点 + 悬停读数（data-spark 承载采样点）。
assert(todoHtml.includes('class="qchart"') && todoHtml.includes('data-spark=') && todoHtml.includes('quota-end'), '额度趋势要画成带端点与悬停读数的网格图');
assert(todoHtml.includes('qchart-grid') && todoHtml.includes('qchart-y') && todoHtml.includes('qchart-x'), '趋势图必须有网格线、纵轴刻度和时间轴');
assert(todoHtml.includes('data-spark-readout') && todoHtml.includes('/天'), '趋势图底部要给出日均速率，并留出被悬停读数替换的格子');
// 一个读数画不出趋势，画出来只有一条横线加两个撞在一起的刻度
//（Antigravity 剩余 99% 时纵轴 "100%" 和 "99%" 直接叠成一团墨，横轴同一个时间印两遍）。
vm.runInContext(`state.spend.series=[{id:'${sampleId}',unit:'百分比',points:[['2026-11-27T09:00+08:00',11]],delta:0,hours:0}]`, context);
const onePtHtml = vm.runInContext('renderOverview(state.snapshot, state.requests)', context);
const onePtQuota = onePtHtml.slice(onePtHtml.indexOf('quota-board'));
assert(!onePtQuota.includes('class="qchart"'), '只有一个读数时不该画趋势图');
assert(onePtQuota.includes('quota-no-history') && onePtQuota.includes('下一轮才有趋势'), '只有一个读数时要给「下一轮才有趋势」的占位');
assert(todoHtml.includes('attention-board') && !todoHtml.includes('按领域干活速查'), '待办压缩为提醒条，旧选型速查不再占用总览');

// Attention 是「快到期的去用掉」，不是「余额低」。两条都要锁住：
// 1) 剩余 76% 这类充裕余额不得被判成低；2) 积分批次到期必须进看板。
context.__bAttn = JSON.parse(vm.runInContext('JSON.stringify(state.billing)', context));
vm.runInContext(`
const inDays=n=>shDay(new Date(Date.now()+n*864e5).toISOString());
state.billing.items=[
 {id:'attn-credit',name:'积分将到期账户',paying:true,membership:{},
  balance:{status:'已核验',value:9000,unit:'积分',as_of:new Date().toISOString()},
  credit_batches:[{value:6000,expires_at:inDays(2)+'T15:59:59+00:00'},{value:3000,expires_at:inDays(9)+'T15:59:59+00:00'}]},
 {id:'attn-pct',name:'还剩七成的账户',paying:true,membership:{},
  balance:{status:'已核验',value:76,unit:'百分比',as_of:new Date().toISOString(),note:'2 天后重置'}}
];`, context);
const attn = JSON.parse(vm.runInContext('JSON.stringify({ev:attentionEvents(state.billing.items),ops:todoItems({skipExpiry:true})})', context));
assert(attn.ev.filter(e => e.name === '积分将到期账户').length === 1, '同一账户在 Attention 只占一张卡');
// 主数字是「最近一批」，合计写在说明里。把已核验总额 9,000 顶在「2 天后」旁边，
// 会读成「9,000 两天后全没了」——而两天后只过期 6,000。即梦的 6,000 / 50 就是这个问题。
assert(attn.ev.some(e => e.kind === 'credit' && e.days === 2 && /首批\s*6,?000/.test(e.amount)), '主数字用最近一批的量，不把总额顶在最近日期旁边');
const creditEv = attn.ev.find(e => e.kind === 'credit');
// 「最晚 01-01」这种写法把第二批的量藏了起来：即梦 2,450 之后 3 天还有 3,500，
// 比第一批大 1.4 倍，看到日期看不到量，等它到期就来不及用。
assert(Array.isArray(creditEv.batches) && creditEv.batches.length === 2, '多批账户要带每一批的量，不能只留一句「最晚哪天」，实际：' + JSON.stringify(creditEv.batches));
assert(creditEv.batches[0].num === 6000 && creditEv.batches[1].num === 3000, '批次按日期排序，最先到期的那批在前');
assert(!attn.ev.some(e => e.kind === 'credit' && e.days === 2 && /^剩余\s*9,?000/.test(e.amount)), '不得再把账户总额当成即将到期的量');
assert(attn.ev.some(e => e.kind === 'reset' && /76%/.test(e.amount)), '还剩 76% 且要重置时，提醒的是「快去用」而不是「余额偏低」');
assert(!JSON.stringify(attn.ops).includes('额度剩'), '76% / 100% 这类充裕余额不得被判成低余额');
const attnHtml = vm.runInContext('attentionBoard(state.billing.items)', context);
assert(attnHtml.includes('天后') && attnHtml.includes('额度重置'), 'Attention 卡片必须显示剩余天数与到期类型');
assert(attnHtml.includes('attention-batches'), '多批账户要画分批胶囊，而不是「共 X · N 批，最晚 …」一句带过');
assert((attnHtml.match(/ab-item/g) || []).length === 2, '两批就两颗胶囊，每颗自己带日期');
assert(/ab-total[^>]*>共 9,000/.test(attnHtml), '合计放在胶囊行末尾，不跟最后一颗黏在一起');

// 同一天到期的多批必须先合成一批：WorkBuddy 四笔全落在 01-01，逐条画会得到
// 四颗都写「01-01」的胶囊，看着很满，信息量是零；写「首批 30,000」还会
// 暗示后面还有更晚的一批，而它们其实是同一天一起没。
{
  const savedItems = vm.runInContext('JSON.stringify(state.billing.items)', context);
  vm.runInContext(`
state.billing.items=[{id:'same-day',name:'同日多批账户',paying:true,membership:{},
  balance:{status:'已核验',value:50000,unit:'积分',as_of:new Date().toISOString()},
  credit_batches:[{value:30000,expires_at:inDays(5)+'T10:00:00+00:00'},{value:20000,expires_at:inDays(5)+'T10:00:00+00:00'}]}];`, context);
  const sameDay = JSON.parse(vm.runInContext('JSON.stringify(attentionEvents(state.billing.items))', context));
  assert(sameDay.length === 1 && /^到期\s*50,000/.test(sameDay[0].amount), '同一天的多批要合成一个量，不能写「首批 30,000」，实际：' + JSON.stringify(sameDay[0] && sameDay[0].amount));
  assert(!sameDay[0].batches, '合成一批后不再画胶囊');
  const sameDayHtml = vm.runInContext('attentionBoard(state.billing.items)', context);
  assert(!sameDayHtml.includes('attention-batches'), '当天全到期时不该出现「分批」行');
  vm.runInContext(`state.billing.items=${savedItems}`, context);
}

// 到期时刻：官方窗口给了绝对时刻（11月29日 13:56（北京时间））时，必须按它算，
// 不能再拿 note 里「2 天后重置」这种相对说法加天数——锚点一错就多算一天，
// Grok 的重置日就被显示成 11-30，而它实际是 11-29 13:56。
vm.runInContext('state.billing.items=[]', context);
const soon = vm.runInContext('shDay(new Date(Date.now()+18*3600e3).toISOString())', context);
vm.runInContext(`state.billing.items=[{id:'win-abs',name:'周窗口账户',paying:true,
 membership:{expires_label:'每周用量限制于 2020-01-01 21:56 PST 重置'},
 balance:{status:'已核验',value:76,unit:'百分比',as_of:new Date().toISOString(),note:'每周用量剩余 76%；2 天后重置'},
 usage_windows:[{name:'每周用量限制',used_percent:24,reset_label:'${soon} 09:00（北京时间）'}]}];`, context);
const absEv = JSON.parse(vm.runInContext('JSON.stringify(attentionEvents(state.billing.items))', context));
assert(absEv.length === 1 && absEv[0].precise === true, '有绝对重置时刻时必须算到小时，不能只给日期');
assert.equal(absEv[0].iso, soon, '重置日必须取窗口的绝对日期，不能按 note 的「2 天后」漂一天');
const absHtml = vm.runInContext('attentionBoard(state.billing.items)', context);
assert(absHtml.includes('小时后'), '三天以内要说到小时，而不是笼统的「天后」');
assert(absHtml.includes('09:00 北京'), '卡片上要写出可核对的重置时刻（北京时间）');
vm.runInContext('state.billing=__bAttn', context);
console.log('Attention: expiry-first, percentage balances no longer mis-flagged, absolute reset wins');

// YouNavi 型：窗口内到期批次不是已核验总额。主数字标到期批次，同时写出总额。
context.__bYn = JSON.parse(vm.runInContext('JSON.stringify(state.billing)', context));
vm.runInContext(`
const ynDay=n=>shDay(new Date(Date.now()+n*864e5).toISOString());
state.billing.items=[{id:'younavi-like',name:'分批积分账户',paying:false,membership:{},
  balance:{status:'已核验',value:1200,unit:'积分'},
  credit_batches:[{value:200,expires_at:ynDay(9)+'T00:01:00+08:00'},{value:1000,expires_at:ynDay(70)+'T00:01:00+08:00'}]}];
`, context);
const yn = vm.runInContext('attentionBoard(state.billing.items)', context);
assert(/到期批次\s*200/.test(yn) && /总额\s*1,?200/.test(yn), 'Attention 要同时标明即将到期批次与已核验总额，实际：'+yn.replace(/<[^>]+>/g,' ').replace(/\s+/g,' ').slice(0,300));
assert(!/到期批次\s*1,?200/.test(yn), '主数字不能改成总额冒充即将到期批次');
vm.runInContext('state.billing=__bYn', context);

// 需要你动手：无到期日余额、Attention 重复项、即将到来的会员续费都不进待办。
context.__bTodo = JSON.parse(vm.runInContext('JSON.stringify(state.billing)', context));
vm.runInContext(`
// 重置时刻要真的落在「即将到期」的窗口里。以前写死 +18h 再配一个固定钟点
// 15:34，白天跑测试时算出来是 27 小时后，Attention 合理地不收它，断言就假报错。
const devinAt=new Date(Date.now()+3*3600e3);
const devinClock=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hour12:false}).format(devinAt);
const devinReset=shDay(devinAt.toISOString())+' '+devinClock+'（北京时间）';
state.billing.items=[
 {id:'deepseek-like',name:'DeepSeek 官方 API',paying:true,category:'模型',membership:{},
  balance:{status:'已核验',value:9.5,unit:'元'}},
 {id:'devin-like',name:'Devin Max',paying:true,category:'模型',membership:{},
  balance:{status:'已核验',value:1,unit:'百分比',note:'约 '+devinReset+'重置'},
  usage_windows:[{name:'每周额度',used_percent:99,reset_label:devinReset}]},
 {id:'grok-like',name:'Grok Bot Ultra',paying:true,category:'模型',
  membership:{expires_at:'2027-12-31T00:00:00+08:00',expires_label:'Your plan ends on Dec 31, 2027',auto_renew:false},
  balance:{status:'已核验',value:99,unit:'百分比'},
  usage_windows:[{name:'每周用量限制',used_percent:1,reset_label:'Resets Dec 5'}]}
];
`, context);
const todoOnly = vm.runInContext('todoCard()', context);
assert(!todoOnly.includes('DeepSeek') && !todoOnly.includes('9.5'), '无到期日的 DeepSeek 9.5 不得进需要你动手');
assert(!/Devin Max/.test(todoOnly) || !/额度只剩/.test(todoOnly), '已在 Attention 的 Devin 1% 不得重复进待办');
assert(!/会员 .+天后到期|Your plan ends on/.test(todoOnly), 'Grok 会员到期不得作为显眼待办');
assert(!todoOnly.includes('想做'), '想做不得回到待办');
vm.runInContext('state.billing=__bTodo', context);


// 一个账户可能有多个周池（Antigravity：Gemini 池与第三方模型池分开计数）。
// 主数字只取其中一个，另一个见底时必须单独标出来——「还剩 25%」会把
// 「第三方模型已经一点不剩」盖住，而那正是「我还剩多少额度」的答案。
context.__b2 = JSON.parse(vm.runInContext('JSON.stringify(state.billing)', context));
vm.runInContext(`state.billing.items.push({id:'antigravity',name:'Google Antigravity',vendor:'Google',paying:true,plan:'Google AI Pro',balance:{status:'已核验',value:25,unit:'百分比'},usage_windows:[{name:'Gemini 每周池',used_percent:75,reset_label:'12月3日 16:58（北京时间）'},{name:'第三方模型每周池',used_percent:100},{name:'Gemini 5 小时池',used_percent:0}]});
state.spend.series.push({id:'antigravity',unit:'百分比',points:[['2026-11-25T09:00+08:00',89],['2026-11-27T09:00+08:00',25]],delta:-64,hours:48,per_day:-32});`, context);
const drainedHtml = vm.runInContext('renderOverview(state.snapshot,state.requests)', context);
assert(drainedHtml.includes('quota-share is-alert'), '某个周池见底时要在卡片上标出来');
assert(drainedHtml.includes('第三方模型池已用尽'), '见底标签要指名是哪个池，不能只说「额度不足」');
assert(!drainedHtml.includes('5 小时池已用尽'), '5 小时池不参与周池判断');
vm.runInContext('state.billing=__b2;state.spend.series.pop();', context);
context.__b2 = null;

// 调用方式（Skills）页渲染校验。
vm.runInContext(`state.skills={ok:true,total:2,ready_count:1,passed_count:1,failed_count:0,untested_count:1,last_tested_at:'2026-11-26T23:18:00+08:00',last_tested_at_label:'2026-11-26 23:18:00',bundle_url:'/api/skills/bundle.zip',items:[{id:'devin-cli',name:'Devin CLI',category:'官方 CLI',protocol:'CLI',test_method:'真实问答',capabilities:['文本大模型'],summary:'直连官方 Devin CLI',auth_hint:'已登录',invoke_cmd:'devin -p "hi"',ready:true,ready_label:'本机 CLI 已就绪',supports_live:true,models:[{name:'Claude Opus 5.5 Max'}],billing:null,notes:[],skill_md:'---\\nname: devin-cli\\n---',download_url:'/api/skills/devin-cli/download',last_test:{ok:true,test_method:'真实问答',elapsed_ms:420,summary:'真问答通过：大气散射蓝光',tested_at:'2026-11-26T23:18:00+08:00',tested_at_label:'2026-11-26 23:18:00'}}]};`, context);
context.location.hash = '#/skills';
vm.runInContext('render()', context);
const skillsHtml = el('view').innerHTML;
assert(context.location.hash === '#/models?s=skills', `#/skills 应进入模型页并定位到本地调用，实际 ${context.location.hash}`);
// B 方案：渠道收成一张表（一行一个），命令 / SKILL.md / 返回原文在点开的那一行里。
assert(skillsHtml.includes('本机直连渠道') && skillsHtml.includes('打包下载 Skills') && skillsHtml.includes('data-skill-test="devin-cli"')
  && skillsHtml.includes('11-26 23:18') && skillsHtml.includes('420ms') && skillsHtml.includes('真实问答'),
  '模型页渠道表必须含打包下载、单条测试、延时、测试方式与上次测试时间');
assert(skillsHtml.includes('class="lg-table md-table"') && skillsHtml.includes('data-md-toggle="devin-cli"'), '渠道要收成一张表，行可点开');
vm.runInContext("state.mdOpen='devin-cli'; render()", context);
const mdOpenHtml = el('view').innerHTML;
assert(mdOpenHtml.includes('md-detail') && mdOpenHtml.includes('下载 SKILL.md') && mdOpenHtml.includes('devin -p'), '点开一行要能看到调用命令、复制与下载 SKILL.md');
vm.runInContext("state.mdOpen=null", context);
// 未通的渠道要单独一张卡，报错原文照抄。
vm.runInContext(`state.skills.items.push({id:'claude-code-cli',name:'Claude Code CLI',category:'官方 CLI',protocol:'CLI',summary:'',models:[],invoke_cmd:'claude -p hi',skill_md:'x',download_url:'/x',last_test:{ok:false,summary:'鉴权/限制未通过：Not logged in',elapsed_ms:1310,tested_at:'2026-11-26T23:54:00+08:00',tested_at_label:'2026-11-26 23:54:00'}}); render()`, context);
const mdBadHtml = el('view').innerHTML;
assert(mdBadHtml.includes('md-broken') && mdBadHtml.includes('Not logged in'), '未通的渠道要单独一张卡，写出报错原文');
assert(/个直连渠道，<em>1 个调不通<\/em>/.test(mdBadHtml), '标题要直接说几个调不通');
vm.runInContext("state.skills.items.pop(); render()", context);
assert(skillsHtml.includes('业内标杆') && skillsHtml.includes('bench-table'), '#/skills 也要渲染上方标杆表，不能空白');
console.log('Skills section: rendered on merged 模型 page with download + test controls + latency');

// 模型页：业内标杆在上，本地已联通调用在下（已去掉我已接入的模型清单）。
context.location.hash = '#/models';
vm.runInContext('render()', context);
const modelsPage = el('view').innerHTML;
assert(modelsPage.includes('模型') && modelsPage.includes('业内标杆'), '模型页展示业内标杆对比');
assert(modelsPage.includes('bench-table') && modelsPage.includes('我的接入状态'), '标杆表与接入状态保留');
assert(modelsPage.includes('本机直连渠道') && modelsPage.includes('data-skill-test-all'), '模型页保留渠道表与一键重测');
assert(!modelsPage.includes('本地历史证据记录'), '业内标杆下不再附本地联通测试条');
assert(!modelsPage.includes('我已接入的模型清单') && !modelsPage.includes('MY INVENTORY') && !modelsPage.includes('canonical-list'), '模型页已去掉我已接入的模型清单');
const curModelsNav = /<button[^>]*aria-current="page"[^>]*>(?:<svg[\s\S]*?<\/svg>)?<span class="label">([^<]+)</.exec(el('nav').innerHTML);
assert(curModelsNav && curModelsNav[1] === '模型', `模型页侧栏高亮应是「模型」，实际 ${curModelsNav && curModelsNav[1]}`);

// 旧链接无缝重定向：software/apis → skills；compare/requests → models。
for (const [oldHash, expectedHash] of [['#/software', '#/models?s=skills'], ['#/apis', '#/models?s=skills'], ['#/skills', '#/models?s=skills'], ['#/compare', '#/models'], ['#/requests', '#/models'], ['#/billing', '#/overview']]) {
  context.location.hash = oldHash;
  vm.runInContext('render()', context);
  assert(context.location.hash === expectedHash, `旧链接 ${oldHash} 应重定向到 ${expectedHash}，实际 ${context.location.hash}`);
}
assert(el('view').innerHTML.includes('lg-page') && el('view').innerHTML.includes('lg-table'), '#/billing 必须渲染总账页（含额度表）而不是空白页');
console.log('IA verified: 总账 / 福利 / 模型 / 任务 + legacy redirects');

// 采集超期必须显形：定时任务没跑，页面不能装作数字还新鲜。
const collectorMock = {
  ok: true, run_dir: '20261119-090000', run_label: '2026-11-19 09:00',
  accounts: 15, verified: 14, unverified: 1, unverified_ids: [],
  used_agent: false, rule_only: true, learned_rules: 0,
  launchd: {
    loaded: true, state: 'not running', last_exit: '0', next_run: '09:00', runs: 2, trigger: true,
    schedule: { local: '09:00', local_tz: 'America/Los_Angeles', beijing: '01:00', next_fire_label: '11-22 01:00', tz_differs: true },
  },
  freshness: { last_run_at: '2026-11-19T09:00:00+08:00', age_hours: 63.5, stale: true, stale_after_hours: 26 },
};
vm.runInContext(`state.__savedCollector=state.collector;state.collector=${JSON.stringify(collectorMock)};`, context);
context.location.hash = '#/overview';
vm.runInContext('render()', context);
assert(/采集已经超期/.test(el('view').innerHTML), '超期采集必须在总览待办里出现');

// 额度页已从 UI 下线；采集卡文案仍通过保留的 renderBilling() 校验。#/billing 只验证会落到总览。
context.location.hash = '#/billing';
vm.runInContext('render()', context);
assert(context.location.hash === '#/overview', '超期采集场景下 #/billing 仍重定向到总览');
assert(el('view').innerHTML.includes('采集已经超期') || el('view').innerHTML.includes('需要你动手'), '总览待办仍要提示采集超期');
const staleHtml = vm.runInContext('renderBilling()', context);
assert(staleHtml.includes('数据超期'), '采集卡要标「数据超期」');
assert(/小时前|天前/.test(staleHtml), '要给出「距今多久」而不是只给日期');
assert(staleHtml.includes('America/Los_Angeles'), '要写清本机时区，不能只说 09:00');
assert(staleHtml.includes('北京 01:00'), '要给出北京时间等价钟点');

// 同一份数据只要不超期，就不该出现红色告警（避免常年噪声）。
vm.runInContext('state.collector.freshness={last_run_at:"2026-01-15T12:00:00+08:00",age_hours:3.0,stale:false,stale_after_hours:26};', context);
vm.runInContext('render()', context);
assert(!el('view').innerHTML.includes('数据超期'), '未超期时不得报警');
vm.runInContext('state.collector=state.__savedCollector;', context);
console.log('Collector: stale schedule surfaced, fresh state stays quiet');

// 残缺轮不能占主位：一轮 `--only` 冒烟会把「8/8」盖成「1/8」，
// 看上去像例行采集坏了。主位永远报最近一次完整采集，残缺轮降级成一行小字。
const partialMock = {
  ok: true, run_label: '2026-01-16 01:16', run_dir: '20260116-011600',
  accounts: 1, verified: 1, unverified: 0, attempted: 1, configured: 8,
  complete: false, only: null, in_progress: false,
  launchd: { loaded: true, state: 'not running', trigger: true, power: {}, schedule: null },
  freshness: { age_hours: 4.2, stale: false },
  coverage: { total: 8, verified: 8, pending: [] },
  last_complete: { dir: '20260115-210000', label: '2026-01-15 21:00', accounts: 8, verified: 8, attempted: 8, configured: 8 },
  last_complete_dir: '20260115-210000', last_complete_label: '2026-01-15 21:00',
};
vm.runInContext(`state.collector=${JSON.stringify(partialMock)};`, context);
const partHtml = vm.runInContext('renderBilling()', context);
assert(partHtml.includes('最近一次完整采集'), '残缺轮时主位要报完整采集');
assert(partHtml.includes('2026-01-15 21:00'), '主位要显示完整那一轮的时刻');
assert(partHtml.includes('8/8 已尝试'), '主位要用完整轮的分母');
assert(!/本轮未采全|上一轮中断/.test(partHtml), '残缺轮不该用告警口吻');
assert(partHtml.includes('不算一次完整采集'), '残缺轮要说明它不算完整一轮');
console.log('Collector: 残缺轮不占主位，完整采集与冒烟分开说');

// 分档轮（小时 / 6 小时账单档）不是残缺轮：complete 只给每日档，所以这两档恒为
// false。拿 complete 判会得到「只试了 15/15 个账户就结束了」——数字自己都在说
// 没少试，句子却在喊中断，每小时一条假警报。
const tieredMock = {
  ...partialMock, tier: 'hourly', tier_label: '每小时额度', scope: 'tiered',
  run_label: '2026-01-16 05:12', run_dir: '20260116-051200',
  accounts: 15, verified: 15, attempted: 15, configured: 15,
};
vm.runInContext(`state.collector=${JSON.stringify(tieredMock)};`, context);
context.location.hash = '#/overview';
vm.runInContext('render()', context);
assert(!/最近一轮采集中断/.test(el('view').innerHTML), '分档轮跑完自己那档不算中断，不能进待办');
const tierHtml = vm.runInContext('renderBilling()', context);
assert(tierHtml.includes('每小时额度轮'), '分档轮要说清是哪一档，别让人以为是每日那轮');
assert(!/只试了 15\/15/.test(tierHtml), '数字没说少试，文案就不能喊「只试了 15/15」');

// 但分档轮真断在半路必须报，而且要写清哪一档、试了几个。
vm.runInContext(`state.collector=${JSON.stringify({ ...tieredMock, scope: 'short', attempted: 3 })};`, context);
context.location.hash = '#/overview';
vm.runInContext('render()', context);
assert(/最近一轮采集中断/.test(el('view').innerHTML), '分档轮真断了要报');
assert(/每小时额度档只试了 3\/15/.test(el('view').innerHTML), '要说清是哪一档、试了几个账户');
console.log('Collector: 分档轮不再被当成中断，真断了仍会点名');

// 用户点过「跑一轮」之后，这条不能还顶着同一句「采集已经超期」：点完回来看到的
// 文案一模一样，只能得出「点了没用」。三个状态各说各的：正在补跑 / 跑过没算数 / 真超期。
const runningMock = {
  ...collectorMock, in_progress: true, running: true,
  run_label_bj: '12-12 00:00', last_complete_label: '2026-12-09 13:00', last_complete_label_bj: '12-10 05:00',
  attempted: 5, configured: 16,
};
vm.runInContext(`state.collector=${JSON.stringify(runningMock)};`, context);
context.location.hash = '#/overview';
vm.runInContext('render()', context);
const runHtml = el('view').innerHTML;
assert(runHtml.includes('采集正在补跑'), '正在补跑时要说「正在补跑」，不能还喊超期');
assert(runHtml.includes('跑完这条自己消失'), '要说明它会自己消失，别让人以为还得再点一次');
assert(!runHtml.includes('采集已经超期'), '正在补跑时不得同时出现「已经超期」');

const missMock = {
  ...collectorMock, in_progress: false, running: false, tier: 'daily', complete: false,
  finished_at: new Date().toISOString(), attempted: 5, configured: 16,
  run_label_bj: '12-12 00:00', last_complete_label: '2026-12-09 13:00', last_complete_label_bj: '12-10 05:00',
};
vm.runInContext(`state.collector=${JSON.stringify(missMock)};`, context);
vm.runInContext('render()', context);
const missHtml = el('view').innerHTML;
assert(missHtml.includes('刚跑过一轮，但没算成完整采集'), '跑过但没算数要说清，而不是照旧喊超期');
assert(/只试了 5\/16/.test(missHtml), '要说清那一轮试了几个、差多少');
assert(!missHtml.includes('采集已经超期'), '刚跑过没算数时不该再用「已经超期」这句');

// 换回纯超期（没在跑、最近也没试过）时，才用「采集已经超期」这句。
vm.runInContext(`state.collector=${JSON.stringify({ ...collectorMock, in_progress: false, tier: 'hourly', complete: false, finished_at: '2026-12-08T09:00:00-08:00' })};`, context);
vm.runInContext('render()', context);
assert(el('view').innerHTML.includes('采集已经超期'), '真没人管时仍要喊超期');
vm.runInContext('state.collector=state.__savedCollector;', context);
console.log('Collector: 补跑中 / 跑过没算数 / 真超期 三种口径分开说');

// 归一数据完整性。
const raw = JSON.parse(fs.readFileSync(path.join(DATA, 'snapshot.json'), 'utf8'));
const canon = JSON.parse(fs.readFileSync(path.join(DATA, 'canonical.json'), 'utf8'));
assert.deepEqual(new Set(Object.keys(canon.record_mapping)), new Set(raw.models.map((m) => m.id)));
assert.equal(new Set(canon.models.map((m) => m.name)).size, canon.models.length);
// 来源条目数按 canonical 自己的统计对账，不写死 37：示例账本只有两条记录，
// 写死数字就只在作者本机成立。
assert.equal(canon.models.flatMap((m) => m.offerings).length, canon.counts.source_offerings);
assert(!canon.models.some((m) => /目录|产品入口/.test(m.name)));
console.log('Canonical:', canon.counts, 'PASS');

// 独立页面与请求桩，只检查将要提交的通道，绝不向本机服务发送授权请求。
// 用浏览器内执行的同一段代码检查筛选范围。无网络、无登录态。
{
  const src = fs.readFileSync('tools/collector/capture_web.mjs','utf8');
  const fn = src.slice(src.indexOf('function scopedInvoiceRows('),src.indexOf('for (const account of ACCOUNTS)'));
  for (const [scope,url,name] of [['chatgpt','https://chatgpt.com/#settings/Billing','ChatGPT Pro'],['google-ai','https://play.google.com/store/account/orderhistory','Google AI Ultra']]) {
    const raw = [name+' monthly','Dec 1, 2026','Paid','SGD 32.50','private@example.org'].join('\n');
    const nodes = [raw,raw.replace(name,'YouTube Premium'),raw.replace('Paid','Refunded'),raw+'\nUSD 20',raw.replace('Paid','Pending'),raw.replace(name,'Google One 100 GB')]
      .map(innerText=>({innerText,getClientRects:()=>[{}],querySelector:()=>null}));
    const ctx = vm.createContext({location:new URL(url),document:{querySelectorAll:s=>s==='a'?[]:nodes}});
    vm.runInContext(fn,ctx);
    const rows = ctx.scopedInvoiceRows(scope);
    assert.strictEqual(rows.length,1);
    assert(!JSON.stringify(rows).includes('private@'));
    assert.strictEqual(rows[0][0],name);
    if (scope==='google-ai') {
      const order = {innerText:'Google AI Ultra (20 TB)',parentElement:{innerText:'Google AI Ultra (20 TB)\n2026年3月8日\nUS$9.99\n报告问题'}};
      const refund = {innerText:'Google AI Pro (5 TB)',parentElement:{innerText:'Google AI Pro (5 TB)\n已退款\n2026年3月1日\nUS$4.99\n报告问题'}};
      ctx.document.querySelectorAll=s=>s==='a'?[order,refund]:[];
      assert.strictEqual(ctx.scopedInvoiceRows(scope).length,1);
      assert.strictEqual(ctx.scopedInvoiceRows(scope)[0][3],'play-order');
    } else {
      ctx.location=new URL('https://chatgpt.com/settings/billing');
      nodes[0].innerText='ChatGPT Pro 100\n\t2026/3/8\t已支付\tCLP 12,345\t报销';
      ctx.document.querySelector=()=>({innerText:'你的套餐已取消，可以使用 ChatGPT Pro 100，直至 2026年4月8日'});
      assert.strictEqual(ctx.scopedInvoiceRows(scope)[0][6],'end:20260408');
    }
    ctx.location=new URL('https://example.org/');
    assert.throws(()=>ctx.scopedInvoiceRows(scope));
  }
}

async function checkLedgerSync() {
  const host = {isConnected:true,dataset:{}}, root = {isConnected:true};
  const button = {isConnected:true,dataset:{lgBills:'sample'},closest:()=>host};
  const p = {id:'sample',name:'示例',configured:true,channels:['web','bills'],enabled_channels:['web'],payment_count:0,connection:{phase:'ok'}};
  const state = {billing:{items:[{id:p.id}]}};
  const submitted = [], timers = new Set();
  let onClick, dirty = true, renders = 0;
  const ctx = vm.createContext({state,show:String,esc:String,toast(){},render(){renders++;},canSoftRefresh:()=>!dirty,
    document:{getElementById:id=>id==='overview-money'?root:host,querySelectorAll:()=>[],querySelector:()=>dirty,
      addEventListener(type,fn){ if(type==='click' && !onClick) onClick=fn; }},
    setTimeout(fn){timers.add(fn);return fn;},clearTimeout(fn){timers.delete(fn);},
    async fetch(path,opts){
      if(path==='/api/setup/connect') submitted.push(JSON.parse(opts.body));
      return {ok:true,json:async()=>path==='/api/setup'?{ego_ready:true,products:[p]}:
        path==='/api/billing'?{items:[{id:p.id,balance:p.balance,payments_checked_at:p.payments_checked_at}]}:{ok:true}};
    }
  });
  vm.runInContext(fs.readFileSync('web/ledger.js','utf8'),ctx);
  const ev = {target:{closest:()=>button}};
  await onClick(ev);
  assert.strictEqual(submitted.length,0);
  dirty=false;
  await Promise.all([onClick(ev),onClick(ev)]);
  assert.deepStrictEqual(submitted,[{products:['sample'],channels:['web','bills']}]);
  p.connection.phase='waiting';
  await ctx.lgRefreshConnections();
  await ctx.lgRefreshConnections();
  assert.strictEqual(timers.size,1);
  p.balance={value:0,status:'已核验',unit:'积分'};
  p.connection.phase='ok';
  dirty=true;
  await ctx.lgRefreshConnections();
  assert.strictEqual(renders,0);
  dirty=false;
  await ctx.lgRefreshConnections();
  assert.strictEqual(state.billing.items[0].balance.value,0);
  await ctx.lgRefreshConnections();
  assert.strictEqual(renders,1);
  assert.strictEqual(timers.size,0);
  p.payments_checked_at='2026-05-09T10:00:00+08:00';
  await ctx.lgRefreshConnections();
  await ctx.lgRefreshConnections();
  assert.strictEqual(renders,2,'付款笔数不变也要根据核验时间刷新一次');
  const actions=ctx.lgBillActions({ego_ready:true,products:[{...p,last_payment:{paid_at:'2026-05-09',amount:250,currency:'CNY'},bill_hint:'试用范围'}]},state.billing.items);
  assert(actions.includes('2026-05-09') && actions.includes('CNY 250.00') && actions.includes('试用范围'));
  console.log('总账额度刷新、编辑保护、账单独立授权与重复点击检查通过');
}
checkLedgerSync().catch(err=>{console.error(err);process.exitCode=1;});
