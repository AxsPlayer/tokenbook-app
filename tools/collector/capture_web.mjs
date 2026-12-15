// 网页额度采集器（模板）
// 由 collect.py 填入 ACCOUNTS / OUTDIR 后通过 `ego-browser nodejs` 执行。
// 输出：<OUTDIR>/<id>.txt（页面快照）、<OUTDIR>/<id>.png（截图）、<OUTDIR>/_manifest.jsonl
const ACCOUNTS = __ACCOUNTS__;
const OUTDIR = "__OUTDIR__";
// 截图只在证据轮开。小时级轮次不截图：一轮 5MB 里 4.7MB 是 png，
// 而排查「为什么读到 0」时看的是 .txt 里的数字，不是图。
const SHOTS = __SHOTS__;

const fs = await import("node:fs/promises");

// 采集空间必须是「代理自己拿着」的。登录交接会把「model-management 登录」空间
// 交给用户；一旦这个代理的浏览器控制被用户接管（交接后没交还，或用户点了这个
// 空间），taskSpace() 返回的句柄下面所有命令都直接抛错：
//   task.listTabs: Control of this task space is with the user ...
// 结果是整轮 web 通道 0 个账户、账本停在旧值，而界面上只是「没变化」。
// 这个空间是采集专用的，用户不会在里面干活，所以明确收回控制；拿不回来就报错，
// 不要静默当作采过了。
const SPACE_NAME = "Tokenbook 额度采集";
const spaces = await listTaskSpaces();
const entry = spaces.find((s) => s.name === SPACE_NAME);
let task;
if (!entry) {
  task = await taskSpace(SPACE_NAME);
} else if (entry.ownership === "user" || entry.ownership === "agentDelegatedToUser") {
  console.log(JSON.stringify({ space: SPACE_NAME, took_back: true, from: entry.ownership }));
  task = await takeOverTaskSpace(entry.id);
} else {
  task = await taskSpace(entry.id);
}

const manifest = [];

const hostOk = (actual, target) => {
  try {
    const a = new URL(actual), t = new URL(target);
    return a.protocol === "https:" && a.origin === t.origin;
  } catch { return false; }
};

// 即梦的个人订单在首页的会员弹窗中。只进入订阅管理和购买记录，不点击套餐或支付按钮。
async function jimengCredits(page) {
  const click = async (selector, label) => {
    await page.waitForFunction(({selector,label})=>[...document.querySelectorAll(selector)].some(n=>
      n.getClientRects().length && new RegExp(label).test(n.innerText.trim())), {selector,label}, {timeout:18000})
      .catch(()=>{throw Error(`timeout 即梦积分入口 ${selector}`)});
    await page.evaluate(({selector,label})=>{
      if (location.origin !== 'https://jimeng.jianying.com' || !/^\/ai-tool\/home\/?$/.test(location.pathname)) throw Error('即梦地址不符');
      const nodes=[...document.querySelectorAll(selector)].filter(n=>n.getClientRects().length && new RegExp(label).test(n.innerText.trim()));
      if(nodes.length!==1) throw Error('无法确认个人积分入口');
      nodes[0].click();
    },{selector,label});
  };
  const entry = '[class*=personal-credit-action-] [class*=credit-amount-text-]';
  await page.waitForSelector(entry, {timeout:18000});
  // 首屏数字可能早于绑定弹层的事件处理器出现。
  await page.waitForTimeout(1800);
  await click(entry, '^[0-9,.万]+$');
  await click('[class*=balance-row-]', '^积分余额[：:]');
  await click('[role=tab]', '^获得$');
  await page.waitForFunction(()=>document.querySelector('[class*=credit-info-section-] [class*=balance-sources-]'),null,{timeout:10000});
  const balances = await page.evaluate(()=>{
    if (location.origin !== 'https://jimeng.jianying.com') throw Error('即梦地址不符');
    const number=t=>/^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(t) ? Number(t.replaceAll(',','')) : null;
    const box=document.querySelector('[class*=credit-info-section-]');
    const lines=box?.innerText.trim().split('\n') || [];
    const total=number(lines[lines.indexOf('个人剩余积分')-1]);
    const amounts={};
    for(const card of box?.querySelectorAll('[class*=balance-sources-] > div') || []) {
      const [v,k]=card.innerText.trim().split('\n');
      if(['订阅积分','充值积分','赠送积分'].includes(k)) amounts[k]=number(v);
    }
    return {total,remaining:amounts['订阅积分'],gift:amounts['赠送积分'],recharge:amounts['充值积分']};
  });
  const packages = {};
  for (const [key, label] of [['remaining','订阅积分'],['gift','赠送积分'],['recharge','充值积分']]) {
    if (!(balances[key] > 0)) continue;
    const selector = 'button[class*=balance-source-trigger-]';
    if (!await page.evaluate(({selector,label})=>[...document.querySelectorAll(selector)].some(n=>n.getClientRects().length && n.innerText.trim()===label),{selector,label})) continue;
    await click(selector, `^${label}$`);
    // 上个弹层可能仍留在 DOM。按来源标题定位余额明细，避免串用日期。
    await page.waitForFunction(k=>[...document.querySelectorAll('[class*=balance-package-list-]')].some(n=>
      n.getClientRects().length && n.innerText.trim().split('\n')[0]===k && n.querySelector('dl')),label,{timeout:4500}).catch(()=>{});
    packages[key] = await page.evaluate(k=>{
      if (location.origin !== 'https://jimeng.jianying.com') throw Error('即梦地址不符');
      const lists = [...document.querySelectorAll('[class*=balance-package-list-]')].filter(n=>n.getClientRects().length && n.innerText.trim().split('\n')[0]===k);
      if (lists.length !== 1) return [];
      return [...lists[0].querySelectorAll('dl')].map(dl=>{
        const parts=dl.innerText.trim().split('\n').map(s=>s.trim());
        if (parts.length!==4 || parts[0]!=='剩余积分' || parts[2]!=='积分有效期' || !/^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(parts[1]) || !/^\d{4}-\d\d-\d\d \d\d:\d\d$/.test(parts[3])) return null;
        return [Number(parts[1].replaceAll(',','')),parts[3]];
      });
    },label);
  }
  const sub = packages.remaining;
  const until = sub?.length===1 && sub[0]?.[0]===balances.remaining ? sub[0][1] : '';
  const grants = [];
  if (until) {
    await page.waitForFunction(()=>[...document.querySelectorAll('tr')].some(n=>n.innerText.includes('商品明细') && n.innerText.includes('积分有效期')) && document.querySelector('tr td'),null,{timeout:8000}).catch(()=>{});
    grants.push(...await page.evaluate(end=>{
      if (location.origin !== 'https://jimeng.jianying.com') throw Error('即梦地址不符');
      const rows=[];
      for(const tr of document.querySelectorAll('tr')) {
        const [at,kind,product,expires,n]=tr.innerText.trim().split('\t');
        if(kind==='订阅积分' && product==='订阅积分' && expires===end && /^\+(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(n)) rows.push([at,expires,Number(n.slice(1).replaceAll(',',''))]);
      }
      return rows;
    },until));
  }
  return {...balances,packages,grants};
}

async function jimengMemberRows(page) {
  const modal = '[class*=subscriptionManageModal-]';
  const clickEntry = async (selector, label) => {
    const spec = {selector, label};
    await page.waitForFunction(({selector,label}) => [...document.querySelectorAll(selector)].some(n =>
      n.getClientRects().length && (n.getAttribute('aria-label') || n.innerText).trim() === label), spec, {timeout:18000});
    await page.evaluate(({selector,label}) => {
      if (location.origin !== 'https://jimeng.jianying.com' || !/^\/ai-tool\/home\/?$/.test(location.pathname)) throw Error('即梦会员页面地址不符');
      const targets = [...document.querySelectorAll(selector)].filter(n => n.getClientRects().length && (n.getAttribute('aria-label') || n.innerText).trim() === label);
      if (targets.length !== 1) throw Error('无法确认即梦会员入口');
      targets[0].click();
    }, spec);
  };
  await clickEntry('button[aria-haspopup=dialog][aria-label="升级会员"]','升级会员');
  await clickEntry('[class*=textManageButton-]','订阅管理');
  await page.waitForFunction(s => /有效期至|你还没有开通自动续费项目|暂无订阅/.test(document.querySelector(s)?.innerText || ''), modal, {timeout:6000}).catch(()=>{});
  const membership = await page.evaluate(s => {
    const text = document.querySelector(s)?.innerText || '';
    return {until:text.match(/有效期至\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})/)?.[1] || '', off:text.includes('你还没有开通自动续费项目')};
  }, modal);
  await clickEntry(`${modal} [role=tab]`,'购买记录');
  await page.waitForFunction(s => /订单编号|暂无购买记录|没有内容了/.test(document.querySelector(s)?.innerText || ''), modal, {timeout:12000});
  const rows = await page.evaluate(s => {
    if (location.origin !== 'https://jimeng.jianying.com' || !/^\/ai-tool\/home\/?$/.test(location.pathname)) throw Error('即梦账单页面地址不符');
    const root = document.querySelector(s);
    if (root?.querySelector('[role=tab][aria-selected=true]')?.innerText.trim() !== '购买记录') throw Error('未打开即梦购买记录');
    const rows = [];
    for (const card of root.querySelectorAll('[class*=record-card-]')) {
      const f = card.innerText.trim().split(/[\n\t]+/).map(x=>x.trim());
      if (f.length!==13 || f.filter((_,i)=>i%2).join('|')!=='订阅类型|价格|购买时间|订单编号|支付方式|退款状态') continue;
      const [plan,,cycle,,amount,,date,,id,,method,,status] = f;
      if (!/^即梦.{1,10}会员/.test(plan) || !/^(?:支付宝支付|微信支付|Apple Pay|银行卡支付)$/.test(method) || !/^[a-zA-Z0-9_-]{15,64}$/.test(id)) continue;
      if (!['-','未退款','已全额退款','全额退款'].includes(status) || !/^[¥￥][\d,.]+$/.test(amount)) continue;
      rows.push([plan,cycle,amount,date,id,status]);
    }
    return rows;
  }, modal);
  const {createHash} = await import('node:crypto');
  return rows.map(([plan,cycle,amount,date,id,status]) => [plan,cycle,amount,date,
    'JM_'+createHash('sha256').update(id).digest('hex'),status,membership.until,membership.off]);
}

// 共享账单页在浏览器内筛选。只返回单笔交易的套餐、日期、金额、状态和可选订单号。
function scopedInvoiceRows(scope) {
  const chat = scope === 'chatgpt';
  const billing = /^\/settings\/billing\/?$/i.test(location.pathname) || (location.pathname === '/' && /^#settings\/billing(?:[/?]|$)/i.test(location.hash));
  if (chat ? location.origin !== 'https://chatgpt.com' || !billing
           : scope !== 'google-ai' || location.origin !== 'https://play.google.com' || !/^\/store\/account\/orderhistory\/?$/.test(location.pathname)) {
    throw new Error('请在官方账单页核对');
  }
  const product = chat ? /\bChatGPT\s+(?:Go|Plus|Pro|Business|Team)\b/i : /\bGoogle\s+(?:One\s+)?AI\s+(?:Plus|Pro|Ultra)\b/i;
  const selector = 'tr,[role=row],li,[role=listitem],article,[data-testid*=invoice],[data-testid*=order]';
  const rows = [];
  // Play 用无角色的 div 组合商品和日期。只认一个商品、一个日期和一笔金额的最小订单块。
  if (!chat) {
    for (const a of document.querySelectorAll('a')) {
      const plan = (a.innerText || '').trim();
      if (!/^Google AI (?:Ultra|Pro|Plus)(?: \(\d+\s*(?:TB|GB)\))?$/i.test(plan)) continue;
      let box = a.parentElement;
      for (let depth=0; box && depth<6; depth++, box=box.parentElement) {
        const fields = (box.innerText || '').trim().split(/[\n\t]+/).map(x=>x.trim().replace(/\s+/g,' ')).filter(Boolean);
        if (fields.length>4) break;
        if (fields.length!==4 || fields[0]!==plan || !/^(?:报告问题|Report a problem)$/i.test(fields[3])) continue;
        if (!/^\d{4}年\d{1,2}月\d{1,2}日$|^[a-z]{3,9} \d{1,2}, \d{4}$/i.test(fields[1]) || !/^(?:US\$|S\$|SGD|USD|CNY|CLP)\s*\d[\d,.]*$/.test(fields[2])) break;
        rows.push([plan,fields[1],fields[2],'play-order','','']);
        break;
      }
    }
  }
  const expiry = chat && document.querySelector?.('main')?.innerText?.match(/套餐已取消[^\n]{0,100}?直至\s*(\d{4})年(\d{1,2})月(\d{1,2})日/);
  for (const node of document.querySelectorAll(selector)) {
    if (!node.getClientRects().length || node.querySelector(selector)) continue;
    const raw = (node.innerText || '').trim();
    if (!raw || raw.length > 700 || !product.test(raw) || /退款|退费|赠送|奖励|待付|未付|取消|失败|积分|充值|点数|贷项|refund|credit|unpaid|pending|cancel|failed|void|youtube|top[ -]?up|chargeback/i.test(raw)) continue;
    const fields = raw.split(/[\t\n]+/).map(v=>v.trim().replace(/\s+/g,' ')).filter(Boolean);
    const plans = fields.map(v=>v.match(product)?.[0]).filter(Boolean);
    const dates = fields.filter(v=>/^(?:\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(?: \d\d:\d\d(?::\d\d)?)?|[a-z]{3,9} \d{1,2}, \d{4})$/i.test(v));
    const amounts = fields.filter(v=>/^(?:(?:CNY|RMB|SGD|USD|CLP|US\$|S\$|CN¥|[¥￥$])\s*\d[\d,.]*|\$?\d[\d,.]*\s*(?:CNY|RMB|SGD|USD|CLP))$/i.test(v));
    const paid = fields.filter(v=>/^(?:paid|completed|succeeded|已完成|已付款|已支付|支付成功|交易成功|成功)$/i.test(v));
    if ([plans, dates, amounts, paid].some(a=>a.length !== 1)) continue;
    const order = fields.find(v=>/^(?:GPA\.|in_|INV-)[\w.-]{5,80}$/.test(v));
    const cycle = raw.match(/\b(?:monthly|annual(?:ly)?|yearly|per month|per year)\b|包年|包月|月付|年付|\/年|\/月/i)?.[0];
    const plan = fields.find(v=>/^ChatGPT (?:Go|Plus|Pro|Team|Business)(?: \d+)?$/i.test(v)) || plans[0];
    const until = expiry && expiry[0].includes(plan) ? `end:${expiry[1]}${expiry[2].padStart(2,'0')}${expiry[3].padStart(2,'0')}` : '';
    rows.push([plan, dates[0], amounts[0], paid[0], order || '', cycle || '', until]);
  }
  return rows;
}

for (const account of ACCOUNTS) {
  const startedAt = new Date().toISOString();
  // 每个账户开新页。task.page(label) 只引用已有页；共用 p1 时，若上次
  // 「Tokenbook 额度采集」空间还停在 grok.com，ChatGPT 的 goto 可能
  // 没换走，就会把 Grok 仪表盘写进 openai-pending。
  const page = await task.newPage();
  const requireTarget = async () => {
    const url = await page.url();
    if (isLoginUrl(url)) throw Object.assign(new Error("需要登录"), { loginRequired: true });
    if (!hostOk(url, account.url)) throw new Error("页面已离开目标站点");
  };
  const isLoginUrl = (u) => /\/(login|signin|sign-in|log-in|auth|unified-login)(\b|\/|\?)/i.test(u)
    || /^(accounts\.google\.com|auth\.openai\.com|accounts\.x\.ai|login\.x\.com|login\.openai\.com)$/i.test(new URL(u).hostname);
  try {
    if (!hostOk(account.url, account.url)) throw new Error("需要 HTTPS 目标地址");
    await page.goto(account.url, { waitUntil: "domcontentloaded" }).catch(async (err) => {
      if (account.scope === 'jimeng-member' && hostOk(await page.url(), account.url)) return;
      // 有些站点会一直加载不完成，退回简单导航
      await page.goto(account.url);
    });
    await page.waitForTimeout(account.waitMs ?? 2500);

    // 有些站点的余额要等接口回来才渲染：Fish Audio 先显示「剩余—积分」，
    // 数字到了才变成「剩余1,000积分」。给了 waitFor 就轮询页面文字，
    // 最多等到 waitTimeout；等不到也照常往下走，只是日志里记一笔。
    if (account.waitFor && !isLoginUrl(await page.url())) {
      const readyRe = new RegExp(account.waitFor, "i");
      const deadline = Date.now() + (account.waitTimeout ?? 12000);
      let matched = false;
      while (Date.now() < deadline) {
        await requireTarget();
        const txt = String(await page.evaluate(() => (document.body ? document.body.innerText : "")).catch(() => ""));
        if (readyRe.test(txt)) { matched = true; break; }
        await page.waitForTimeout(600);
      }
      console.log(JSON.stringify({ id: account.id, waitFor: account.waitFor, matched }));
    }

    for (const label of account.clicks || []) {
      if (isLoginUrl(await page.url())) break;
      await requireTarget();
      const ok = await page.evaluate((t) => {
        const all = [...document.querySelectorAll("a,button,[role=button],li,span,div")];
        const hit = all.find((e) => (e.textContent || "").trim() === t && e.offsetParent !== null);
        if (hit) { hit.click(); return true; }
        return false;
      }, label);
      console.log(JSON.stringify({ id: account.id, click: label, ok }));
      await page.waitForTimeout(1800);
    }

    // Cloudflare 的 __cf_bm 只有 30 分钟寿命：闲置一阵后第一跳常被挑战、
    // 被打到 sign-in 上，而登录态其实没丢。这种情况重进原地址就能回来，
    // 不要直接判「需要登录」。
    //
    // 一天的第一次采集（09:00）恰好就是「闲置一整夜后的第一跳」，所以给三次机会、
    // 间隔递增。只重试一次不够：那天早上有 4 个账户因首跳被挑战而误判成未登录。
    let currentUrl = await page.url();
    for (const waitMs of [3000, 8000, 15000]) {
      if (!isLoginUrl(currentUrl)) break;
      await page.waitForTimeout(waitMs);
      currentUrl = await page.url();
      if (!isLoginUrl(currentUrl)) break;
      try {
        await page.goto(account.url, { waitUntil: "domcontentloaded" });
      } catch (err) {
        await page.goto(account.url).catch(() => {});
      }
      await page.waitForTimeout(account.waitMs ?? 2500);
      currentUrl = await page.url();
      console.log(JSON.stringify({ id: account.id, retried: true, url: account.scope ? account.url : currentUrl }));
    }

    if (account.id === 'jimeng-vip' && account.scope === 'jimeng-credits' && !account.bills) {
      await requireTarget();
      let credits;
      try {
        credits = await jimengCredits(page);
      } catch (err) {
        if (!/timeout|timed out/i.test(String(err))) throw err;
        await requireTarget();
        await page.goto(account.url,{waitUntil:'domcontentloaded'});
        await requireTarget();
        credits = await jimengCredits(page);
      }
      await requireTarget();
      if (!Number.isSafeInteger(credits.total)) throw Error('未确认个人积分');
      await fs.writeFile(`${OUTDIR}/jimeng-vip.credits.json`, JSON.stringify(credits), {mode:0o600});
      manifest.push({id:account.id,ok:true,url:account.url,login_required:false,startedAt});
      await page.close().catch(()=>{});
      continue;
    }
    if (account.bills && account.scope) {
      await requireTarget();
      const rows = account.scope === 'jimeng-member' && account.id === 'jimeng-vip'
        ? await jimengMemberRows(page) : await page.evaluate(scopedInvoiceRows, account.scope);
      await requireTarget();
      await fs.writeFile(`${OUTDIR}/${account.id}.rows.json`, JSON.stringify(rows), {mode:0o600});
      manifest.push({id:account.id, ok:true, url:account.url, rows:rows.length, login_required:false, startedAt});
      await page.close().catch(()=>{});
      continue; // 不保留整页快照、标题、截图或其他商品。
    }

    // 账单页：快照文本里表格边界靠缩进，翻页还会互相覆盖；直接在 DOM 里取
    // 「一行一个数组」，金额、币种、日期、订单号各归各位，写账本时才不会串行。
    // WorkBuddy 这种一页 10 条、共 21 条的，要连翻到底才能拿到完整付款历史。
    let billRows = null;
    if (account.bills) {
      // 「购买记录」是 tab，点了才会渲染表格；留一点时间等它出来。
      if (account.billsWait) await page.waitForTimeout(account.billsWait);
      billRows = [];
      const pageCount = Math.max(1, Number(account.pages) || 1);
      for (let p = 1; p <= pageCount; p++) {
        await requireTarget();
        const rows = await page.evaluate((sel) => {
          const out = [];
          const tables = [...document.querySelectorAll(sel || "table")];
          for (const t of tables) {
            for (const tr of t.querySelectorAll("tr")) {
              const cells = [...tr.querySelectorAll("th,td")].map((c) => (c.innerText || "").trim());
              if (cells.length) out.push(cells);
            }
          }
          return out;
        }, account.table || "table").catch(() => []);
        await requireTarget();
        billRows.push(...rows);
        console.log(JSON.stringify({ id: account.id, bill_page: p, rows: rows.length }));
        if (p >= pageCount) break;
        const ok = await page.evaluate((n) => {
          const lis = [...document.querySelectorAll("li,a,button")]
            .filter((e) => e.offsetParent !== null && (e.textContent || "").trim() === String(n));
          if (lis.length) { lis[0].click(); return true; }
          return false;
        }, p + 1).catch(() => false);
        if (!ok) break;
        await page.waitForTimeout(2200);
      }
    }

    await requireTarget();
    const snap = await page.snapshot({ scope: "full_page" });
    const url = await page.url();
    const title = await page.title().catch(() => "");
    const body = String(snap);
    await requireTarget();
    // 登录页识别：URL 直接是登录路由，就是登录页——这条不受 hint 影响。
    // hint 只用来判断「页面里那段文字是不是账余额」，不能拿来否决登录判定。
    const lower = body.toLowerCase();
    const hints = (account.hint || []).map((h) => String(h).toLowerCase());
    const hasHint = hints.length === 0 ? true : hints.some((h) => lower.includes(h));
    // 强信号：页面明确要求登录（弹登录框、写着「登录以继续」、URL 带 auth_required）。
    // 这类不能被 hint 否决——中转站掉登录时会退回官网首页，首页价目表里全是 "$"，
    // 一问 hint 就命中，于是「要登录」被判成「登录了但读不到余额」，面板上只能说
    // 「余额没读到」，没人知道其实是要重新登录。
    // 强信号：页面明确要求登录（弹登录框、写着「登录以继续」、URL 带 auth_required、
    // 或者接口直接回 401 未登录）。
    // 这类不能被 hint 否决——中转站掉登录时会退回官网首页，首页价目表里全是 "$"，
    // 一问 hint 就命中，于是「要登录」被判成「登录了但读不到余额」，面板上只能说
    // 「余额没读到」，没人知道其实是要重新登录。ListenHub 掉登录时也一样：页面上那句
    // 「充值积分加赠 20%」里的「积分」把 hint 喂饱了，真正该看的是导航里那个 href=/login。
    const strongLoginRe = /(登录以继续|登录后继续|请先登录|立即登录|扫码登录|sign in to continue|log in to continue|dashboard_auth_required|auth_required|dialog\s+"[^"]*登录|API-RESPONSE[^\n]*未登录|"msg"\s*:\s*"未登录"|href:\s*\/?[^"\s]*\/login\b|url=https?:\/\/[^"\s]*\/login\b)/i;
    // 弱信号：导航/页脚里常年挂着「登录 / 注册」，登录态下也在，必须配合 hint 一起看。
    const weakLoginRe = /(登录\s*\/\s*注册|登录后|点击登录)/i;
    const loginUrl = isLoginUrl(url);
    const strongLogin = strongLoginRe.test(body);
    const loginRequired = loginUrl || strongLogin || (!hasHint && weakLoginRe.test(body));
    if (loginRequired) {
      console.log(JSON.stringify({ id: account.id, login_required: true, url, via: loginUrl ? "url" : strongLogin ? "strong" : "weak" }));
    }
    // 有些产品的订阅起止和积分分桶只在登录态接口里给，页面只渲染一个总额
    // （LibTV：页面 3,300，接口才给出「套餐剩 300 + 模型卡剩 3,000」和 2025-04-02→2026-04-02）。
    // 在已登录页面上直接 fetch，凭据用页面自己的 cookie，不落盘、不进日志。
    let apiBody = null;
    if (loginRequired) throw Object.assign(new Error("需要登录"), { loginRequired: true });
    if (account.api && account.api.url) {
      await requireTarget();
      const api = new URL(account.api.url, account.url);
      if (api.origin !== new URL(account.url).origin && !(new URL(account.url).origin === "https://www.liblib.art" && api.origin === "https://api2.liblib.art")) {
        throw new Error("接口不属于目标站点");
      }
      try {
        apiBody = await page.evaluate(async (cfg) => {
          if (location.origin !== cfg.expectedOrigin) throw new Error("接口调用前页面已跳转");
          const headers = {};
          const auth = cfg.auth || {};
          if (auth.header && auth.fromCookie) {
            const m = document.cookie.match(new RegExp("(?:^|; )" + auth.fromCookie + "=([^;]*)"));
            if (m) headers[auth.header] = decodeURIComponent(m[1]);
          }
          const r = await fetch(cfg.url, { headers, credentials: "include", redirect: "error" });
          return await r.text();
        }, { ...account.api, url: api.href, expectedOrigin: new URL(account.url).origin });
      } catch (err) {
        apiBody = `ERROR ${String(err && err.message ? err.message : err)}`;
      }
    }
    if (account.id === 'libtv-vip' && !account.bills && account.url === 'https://www.liblib.art/calculation') {
      // 不保存任务列表、作品名和完整会员接口。网页余额必须等于所有积分分项之和。
      const pageQuota = await page.evaluate(()=>{
        const lines=document.body.innerText.split('\n').map(x=>x.trim());
        const read=(key,offset)=>{
          const i=lines.indexOf(key), s=lines[i+offset];
          return i>=0 && /^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/.test(s) ? Number(s.replaceAll(',','')) : null;
        };
        const start=lines.indexOf('会员订阅积分');
        return {total:read('当前账户总余额',-1),member:read('会员订阅积分',2),reset:lines[start+3]};
      });
      const data=JSON.parse(apiBody || '{}');
      if (data.code===401) throw Object.assign(new Error('需要登录'),{loginRequired:true});
      const {name,startTime,endTime,effective,attr} = data.data || {};
      const {usablePower,totalPower,freeUsablePower,rechargeUsablePower,exPowerSummary} = attr || {};
      const list=(exPowerSummary?.list || []).map(({sourceName,usablePower})=>({sourceName,usablePower}));
      if(data.code!==0 || ![usablePower,pageQuota.total,...list.map(x=>x.usablePower)].every(v=>Number.isFinite(v)&&v>=0) ||
         Math.abs(usablePower+list.reduce((a,b)=>a+b.usablePower,0)-pageQuota.total)>0.001) throw Error('积分分项与页面余额未能核对');
      if(!Number.isFinite(pageQuota.member) || pageQuota.member!==usablePower-freeUsablePower-rechargeUsablePower) pageQuota.reset='';
      const reset=/^\d{4}\/\d{2}\/\d{2} \d{2}:\d{2} 重置$/.test(pageQuota.reset) ? pageQuota.reset : '';
      const safe={code:0,data:{name,startTime,endTime,effective,attr:{usablePower,totalPower,freeUsablePower,rechargeUsablePower,exPowerSummary:{list}}}};
      await requireTarget();
      await fs.writeFile(`${OUTDIR}/libtv-vip.txt`, `text "会员订阅积分"\ntext "${reset}"\nAPI-RESPONSE: ${JSON.stringify(safe)}\n`,{mode:0o600});
      manifest.push({id:account.id,ok:true,url:account.url,login_required:false,startedAt});
      await page.close().catch(()=>{});
      continue;
    }
    const apiNote = apiBody && !String(apiBody).startsWith("ERROR") && String(apiBody).length < 400000
      ? `\nAPI-RESPONSE: ${apiBody}\n`
      : apiBody ? `\nAPI-RESPONSE: ${String(apiBody).slice(0, 300)}\n` : "";
    await requireTarget();
    if (billRows) await fs.writeFile(`${OUTDIR}/${account.id}.rows.json`, JSON.stringify(billRows, null, 1));
    await fs.writeFile(`${OUTDIR}/${account.id}.txt`, `URL: ${url}\nTITLE: ${title}\n\n${body}${apiNote}`);
    let screenshot = null;
    if (SHOTS) {
      try {
        screenshot = await page.screenshot({ path: `${OUTDIR}/${account.id}.png` });
      } catch (err) {
        screenshot = `ERROR: ${String(err)}`;
      }
    }
    manifest.push({ id: account.id, ok: true, url, title, chars: body.length, screenshot, login_required: false, startedAt });
  } catch (err) {
    manifest.push({ id: account.id, ok: false, url: account.url, login_required: Boolean(err.loginRequired), error: String(err && err.message ? err.message : err), startedAt });
  }
  console.log(JSON.stringify(manifest[manifest.length - 1]));
  await page.close().catch(() => {});
}

await fs.writeFile(`${OUTDIR}/_manifest.jsonl`, manifest.map((m) => JSON.stringify(m)).join("\n") + "\n");
await task.finish({ keep: [] }).catch(() => {});
