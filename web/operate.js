/* Operate-mode views. Identity lives in canonical.json; quotas live once in billing pools. */
function canon() { return state.canonical || {models:[],references:[],counts:{}}; }
function totalOfferings() { return canon().models.flatMap(m => m.offerings); }
function compactLead(title,text,num) {
 const n=num||({ '模型与选型':'02','额度与账本':'03','调用方式 · Skills':'04' }[title]||'');
 return `<header class="overview-heading page-heading"><div>${n?`<div class="eyebrow">TOKENBOOK / ${esc(n)}</div>`:''}<h1>${esc(title)}</h1>${text?`<p class="lead">${esc(text)}</p>`:''}</div></header>`;
}
function disclose(title,body,open=false) { return `<details class="disclosure" ${open?'open':''}><summary>${title}</summary><div class="disclosure-body">${body}</div></details>`; }
function shDate(s){ if(!s) return null; const d=new Date(s); return Number.isNaN(+d)?null:d; }
function shDay(s){ const d=shDate(s); if(!d) return ''; return new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(d); }
function knownDate(s){ const d=shDate(s); if(!d) return '日期未核验'; const f=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(d); return f+' 北京时间'; }
function verifiedStamp(s){ if(!s) return '日期未核验'; const today=shDay(new Date().toISOString()); return shDay(s)===today ? knownDate(s) : knownDate(s)+' · 非今日'; }
function pad2(n){ return String(n).padStart(2,'0'); }
// 北京时间 ISO 串（+08:00）。写「已领」这种乐观更新时用它——
// new Date().toISOString() 是 UTC，展示时切字符串会差 8 小时。
function bjIsoNow(){
  return new Date(Date.now()+8*3600e3).toISOString().replace(/\.\d{3}Z$/,'+08:00');
}
function parseLooseDate(text){
 if(!text) return null;
 const s=String(text);
 let m=/(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/.exec(s);
 if(m) return `${m[1]}-${pad2(m[2])}-${pad2(m[3])}`;
 m=/(\d{4})年(\d{1,2})月(\d{1,2})日/.exec(s);
 if(m) return `${m[1]}-${pad2(m[2])}-${pad2(m[3])}`;
 const MON={january:1,february:2,march:3,april:4,may:5,june:6,july:7,august:8,september:9,october:10,november:11,december:12,jan:1,feb:2,mar:3,apr:4,may:5,jun:6,jul:7,aug:8,sep:9,sept:9,oct:10,nov:11,dec:12};
 {
  const re=/([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:,\s*(\d{4}))?/g;
  let m;
  while((m=re.exec(s))){
   const mo=MON[m[1].toLowerCase()];
   if(!mo) continue;
   let y=m[3]?+m[3]:Number(shDay(new Date().toISOString()).slice(0,4));
   let iso=`${y}-${pad2(mo)}-${pad2(m[2])}`;
   if(!m[3]&&Date.parse(iso+'T00:00:00+08:00')<Date.now()-90*864e5){
    y+=1; iso=`${y}-${pad2(mo)}-${pad2(m[2])}`;
   }
   return iso;
  }
 }
 m=/(\d{1,2})月(\d{1,2})日/.exec(s);
 if(m) return `${new Date().getFullYear()}-${pad2(m[1])}-${pad2(m[2])}`;
 return null;
}
function daysUntil(iso){
 if(!iso) return null;
 const target=Date.parse(iso+'T00:00:00+08:00');
 const today=Date.parse(shDay(new Date().toISOString())+'T00:00:00+08:00');
 if(Number.isNaN(target)||Number.isNaN(today)) return null;
 return Math.round((target-today)/86400000);
}
function membershipExpiry(b){
 const mem=b.membership||{};
 // 月付连续订阅页面写的是「续订日期 / Renews on」——那不是权益结束，是下次扣款。
 // 两个字段分开存，展示时也不能混：一个继续用，一个要停。
 const sem=mem.date_semantics||(mem.renews_at&&!mem.expires_at?'renews':'expires');
 const raw=mem.expires_at||mem.renews_at||null;
 const label=mem.expires_label||mem.renews_label||null;
 if(raw){ const iso=String(raw).slice(0,10); return { iso, days:daysUntil(iso), label:label||iso, derived:false, semantics:sem }; }
 if(!label||/重置|刷新|每周|每月|reset/i.test(label)) return null;
 const iso=parseLooseDate(label);
 if(!iso) return null;
 return { iso, days:daysUntil(iso), label, derived:true, semantics:sem };
}
function tabStrip(tabs){
 return `<nav class="tabs" aria-label="分区">${tabs.map(([k,label])=>`<a class="tab" href="#/${k}"${state.page===k?' aria-current="page"':''}>${esc(label)}</a>`).join('')}</nav>`;
}
const MONEY_UNIT=/美元|元|USD|CNY|RMB/;
// 量纲必须先分清：百分比 / 货币 / 积分三者的「低」完全不是一个量级。
// 原来用统一的 v<500 兜底，导致「剩余 76%」「剩余 100%」都被报成余额偏低。
function unitKind(unit){
 const u=String(unit||'');
 if(/百分|%/.test(u)) return 'pct';
 if(MONEY_UNIT.test(u)) return 'money';
 if(/积分|点数|额度/.test(u)) return 'credit';
 return 'other';
}
function balanceIssue(b){
 const a=b.balance||{};
 const v=a.status==='已核验'&&Number.isFinite(Number(a.value))?Number(a.value):null;
 const unit=a.unit||'';
 if(v==null) return a.status==='历史记录'?null:{tone:'low',text:'余额未核验'};
 const kind=unitKind(unit);
 if(v<0) return {tone:'high',text:`已透支 ${formatNum(v)} ${unit}`};
 if(kind==='pct'){
  // 百分比要按「剩余率」判：个位数才是真的快没了，70%+ 属于充裕。
  if(v<=3) return {tone:'high',text:`额度只剩 ${formatNum(v)}%`};
  if(v<=10) return {tone:'low',text:`额度剩 ${formatNum(v)}%`};
  return null;
 }
 if(kind==='money'){
  const usd=/美元|USD|\$/.test(unit);
  const floor=usd?5:20;
  return v<floor?{tone:'low',text:`余额剩 ${formatNum(v)} ${unit}`}:null;
 }
 // 积分没有统一刻度：26,216 积分和 8,000 积分没法用同一条线说「低」。
 // 「积分快用不完」交给到期提醒判断，这里不乱报。
 return null;
}
function todoItems(opts){
 const skipExpiry=!!(opts&&opts.skipExpiry);
 const out=[];
 // Attention 已覆盖的账户、无到期日的余额偏低（如 DeepSeek 9.5 元）、即将到来的会员续费，都不进待办。
 const attnIds=new Set(attentionEvents(state.billing.items||[]).map(e=>e.itemId||e.name));
 const subs=state.billing.items.filter(b=>b.paying===true&&b.category!=='非模型');
 subs.forEach(b=>{
  const notes=[];
  const bi=balanceIssue(b);
  const inAttn=attnIds.has(b.id)||attnIds.has(b.name);
  const noDeadline=!quotaDeadline(b);
  if(bi){
   const overdrawn=/已透支/.test(bi.text||'');
   if(overdrawn) notes.push(bi);
   else if(inAttn){ /* Devin 1% 等已在 Attention，不重复 */ }
   else if(noDeadline&&(unitKind((b.balance||{}).unit)==='money'||/^余额剩/.test(bi.text||''))){ /* 无到期日的余额-only，不进待办 */ }
   else notes.push(bi);
  }
  const ex=membershipExpiry(b);
  const auto=b.membership?.auto_renew===true;
  // 续费可以再看（Grok plan ends Dec 1 已在 Attention 作次要说明）。只保留已过期/自动续费没扣上，且不在 Attention 里的。
  if(!skipExpiry&&ex&&ex.days!=null&&ex.days<0&&!inAttn){
   notes.push({tone:'high',text:auto?`自动续费没扣上，已过期 ${Math.abs(ex.days)} 天（${zhDate(ex.label)}）`:`会员已过期 ${Math.abs(ex.days)} 天（${zhDate(ex.label)}）`});
  }
  if(!notes.length) return;
  const worst=notes.some(n=>n.tone==='high')?'high':notes.some(n=>n.tone==='mid')?'mid':'low';
  out.push({tone:worst,id:b.id,title:b.name,detail:notes.map(n=>n.text).join(' · '),href:'#/overview?s=quota'});
 });
 const c=state.collector;
 if(c&&c.ok&&c.launchd&&(c.launchd.runs===0||c.launchd.last_exit==='(never exited)')) out.push({tone:'high',title:'每日采集还没被自动触发过',detail:'launchd 已加载但从未运行过（runs = 0），现在页面上的数字来自手动运行',href:'#/overview?s=quota'});
// 最近一轮是「每日档 + 没跑完整 + 6 小时内结束」——用户刚点过「跑一轮」，只是没算数。
// 这条信息必须单独说：不区分的话，用户点完回来看到的还是同一句「采集已经超期」，
// 只会得出「点了没用」，而真实原因是那一轮只试了 5/16 个账户、够不上完整采集。
const missAt=c&&c.finished_at?Date.parse(c.finished_at):NaN;
const dailyMiss=!!(c&&c.ok&&c.tier==='daily'&&c.complete===false&&Number.isFinite(missAt)&&Date.now()-missAt<6*3600e3);
if(c&&c.ok&&c.freshness&&c.freshness.stale===true){
 const h=c.freshness.age_hours;
 const age=h==null?'很久以前':h<48?`${Math.round(h)} 小时`:`${Math.round(h/24)} 天`;
 const due=c.freshness.due_label?`应跑 ${c.freshness.due_label}，`:'';
 // 时间一律用北京口径（run_label_bj）。目录名是本机时区，而「多久前」是按北京算的，
 // 两个钟点挨着写就会拼出「2026-12-09 13:00（44 小时前）」——用户会以为算错了。
 const basis=c.last_complete_label
  ?`上次完整采集是 ${c.last_complete_label_bj||c.last_complete_label} 北京（${age}前）`
  :`还没跑过完整的每日采集（最近 ${age}前才有记录）`;
 const partial=(c.configured>0&&c.attempted!=null&&c.attempted<c.configured)
  ?`；最近一轮 ${c.run_label_bj||c.run_label||c.run_dir} 只试了 ${c.attempted}/${c.configured} 个账户`
  :'';
 // 三种状态分开说，否则「已经解决却还挂在上面」会一直被读成没生效：
 // 正在补跑（自己会消）／刚跑过但没算数（要说清为什么）／真没人管。
 if(c.in_progress===true){
  // 起点只能是锁文件里记的开跑时刻（running_since_bj）。拿 run_label 顶替会说成
  // 「这一轮从 6 小时前开始」——那是上一轮目录的时刻，新一轮的目录还没建。
  const when=c.running_since_bj?`从 ${c.running_since_bj} 北京开始`:'刚刚开始';
  out.push({tone:'mid',title:'采集正在补跑',detail:`这一轮${when}，跑完这条自己消失，不用再点一次。${basis}`,href:'#/overview?s=quota'});
 } else if(dailyMiss){
  const gap=c.configured>0?`${c.attempted??0}/${c.configured}`:'没数清';
  out.push({tone:'high',title:'刚跑过一轮，但没算成完整采集',detail:`这一轮只试了 ${gap} 个账户，不够 ${c.configured||'应采'} 个，所以基准还停在 ${c.last_complete_label_bj||c.last_complete_label||'（无）'} 北京。再跑一轮会补上没试到的账户`,href:'#/overview?s=quota'});
 } else {
  out.push({tone:'high',title:'采集已经超期',detail:`${due}${basis}${partial}`,href:'#/overview?s=quota'});
 }
}
 if(c&&c.ok&&c.launchd&&c.launchd.trigger===false) out.push({tone:'mid',title:'采集任务没有日历触发器',detail:'launchd 里没有 calendarinterval，到点不会自己跑；重新装一次任务',href:'#/overview?s=quota'});
// 只有「这一档该试的账户没试全」才是真的断在半路。小时/慢变档天生不是完整轮
// （complete 只给每日档），拿它判会每小时喊一次「只试了 15/15 就结束了」。
// 正在跑的那一轮还没有 run-complete.json，天然会被判成 short——那不是中断，是没跑完，
// 所以 in_progress 时闭嘴。超期那条已经写明「正在补跑/刚跑过没算数」，也不重复喊。
if(c&&c.ok&&c.scope==='short'&&c.in_progress!==true&&!(c.freshness&&c.freshness.stale===true)){
 const tierName=c.tier&&c.tier!=='daily'?`${c.tier_label||c.tier}档`:'每日那轮';
 const num=c.configured>0?`${Math.min(c.attempted??0,c.configured)}/${c.configured} 个账户`:`${c.attempted??'?'} 个账户`;
 out.push({tone:'mid',title:'最近一轮采集中断',detail:`${tierName}只试了 ${num} 就结束了（${c.run_label||c.run_dir}）；${c.last_complete_label?`最近一次完整采集是 ${c.last_complete_label}。`:'还没有完整采集过。'}守门会在下一轮补采`,href:'#/overview?s=quota'});
}
// 「想做」申请不再进总览待办，避免和 Attention / 需要你动手抢视线。
 // 睡眠不唤醒 = 「到点」只是理想状态。但如果本机压根不休眠（常开的台式机），
 // 这条就是纯假警报——先看 sleep 分钟数，再决定要不要提。
 const pw=(c&&c.launchd&&c.launchd.power)||{};
 if(c&&c.ok&&c.launchd&&pw.sleeps===true&&c.launchd.wake_scheduled===false) out.push({tone:'low',title:'没有定时唤醒，睡眠时不会准点跑',detail:`本机 ${pw.system_sleep_minutes} 分钟后会休眠，而启动台没有唤醒计划。想准点可执行：sudo pmset repeat wakeorpoweron MTWRFSU 08:55:00（本机 08:55 唤醒，比 09:00 早 5 分钟）`,href:'#/overview?s=quota'});
 // 常开机器真正剩下的失败模式是断电：autorestart=0 时停电后要人按电源键。
 if(c&&c.ok&&c.launchd&&pw.autorestart===0) out.push({tone:'low',title:'断电后不会自动开机',detail:'本机常开，但停电或误拔电源后要人工按电源键；一次断电就等于漏掉当天的采集。要自启可执行：sudo pmset autorestart 1',href:'#/overview?s=quota'});
 // 登录态过期和「页面读不懂」是两件事：前者你点一下就能解决，后者才需要改规则。
 // 混在「余额没读到」里，等于让人去查一件根本不用查的事。
 if(c&&c.ok&&c.not_logged) out.push({tone:'mid',title:`${c.not_logged} 个账户需要重新登录`,detail:'采集时被弹到登录框，余额停在上一轮；登录后下一轮自动恢复',href:'#/overview?s=quota'});
 if(c&&c.ok&&c.unverified) out.push({tone:'low',title:`${c.unverified} 个账户余额没读到`,detail:'按「未核验」展示，不当成 0 或历史值',href:'#/overview?s=quota'});
 const rank={high:0,mid:1,low:2};
 return out.sort((x,y)=>rank[x.tone]-rank[y.tone]);
}
function todoCard(){
 const list=todoItems();
 if(!list.length) return '';
 return `<section class="card todo-card" id="overview-todo"><div class="head-split"><h2>需要你动手</h2><span class="tiny">${list.length} 项 · 按紧急度排序 · 都不自动执行</span></div><ul class="todo-list">${list.map(x=>`<li class="todo-item ${x.tone}"><span class="todo-dot" aria-hidden="true"></span><div class="todo-body"><b>${show(x.title)}</b><span class="tiny">${show(x.detail)}</span></div><a class="quiet-link" href="${x.href}">${show(x.link||'去处理')}</a></li>`).join('')}</ul></section>`;
}
function sourcePill(o) { return `<span class="source-name">${show(o.provider)}</span>`; }
function poolLink(o) { const b=billingById(o.pool_id);return b?`<a class="pool-link" href="#/overview?s=quota">${show(b.name)} · ${b.balance.status==='已核验'?'共享积分池':show(b.balance.status)}</a>`:'额度未登记'; }
function offeringState(o) { return o.policy==='暂禁用'?'暂禁用':o.status==='已接入'?'可按请求核验':'待授权'; }
function availabilityMatrix() {
 const providers=[...new Set(totalOfferings().map(o=>o.provider))];
 const caps=CAP_ORDER.filter(c=>canon().models.some(m=>m.capabilities.includes(c)));
 return `<div class="matrix-scroll"><table class="availability"><caption>能力 × 来源 · 历史策略，不是实时在线</caption><thead><tr><th scope="col">能力</th>${providers.map(p=>`<th scope="col">${show(p)}</th>`).join('')}</tr></thead><tbody>${caps.map(c=>`<tr><th scope="row">${show(c)}</th>${providers.map(p=>{
  const os=canon().models.filter(m=>m.capabilities.includes(c)).flatMap(m=>m.offerings.filter(o=>o.provider===p));
  const ready=os.filter(o=>o.status==='已接入').length;
  const disabled=os.length&&os.every(o=>o.policy==='暂禁用');
  const label=ready?`可核验 ${ready}`:disabled?'暂禁用':os.length?`待授权 ${os.length}`:'—';
  return `<td><span class="matrix-cell ${ready?'known':disabled?'disabled':os.length?'pending':'absent'}" title="${show(p)} · ${show(c)}：${label}">${label}</span></td>`;
 }).join('')}</tr>`).join('')}</tbody></table></div>`;
}
function capabilityChart() {
 const ms=canon().models; const total=ms.length||1;
 const values=CAP_ORDER.map(c=>[c,ms.filter(m=>m.capabilities.includes(c)).length]);
 return `<div class="distribution" role="img" aria-label="按能力的独立模型数量，多能力模型可重复计入">${values.map(([c,n])=>`<div class="dist-row"><span>${show(c)}</span><div class="dist-track" title="${n} / ${total} 个独立型号"><span style="width:${n/total*100}%"></span></div><b class="num">${n}<em> / ${total}</em></b></div>`).join('')}</div><p class="tiny">条长 = 该能力的型号数 ÷ 全部 ${total} 个独立型号。一个型号可计入多种能力，所以不是「可用模型数」。</p>`;
}
function poolSummary(b) {
 const a=b.balance||{};const verified=a.status==='已核验';const overdrawn=verified&&Number(a.value)<0;
 return `<div class="pool-mini"><span>${show(b.vendor)}</span><strong class="${verified?(overdrawn?'negative':''):'unknown'}">${verified?`${formatNum(a.value)} <small>${show(a.unit)}</small>`:a.status==='历史记录'?`上次 ${formatNum(a.value)}`:'剩余未核验'}</strong><span class="tiny">${overdrawn?'已透支 · 按需余额为负':verified?knownDate(a.as_of):show(b.membership?.active?'会员有效 · 余额缺口':a.status)}</span></div>`;
}
function reqTypeLabel(t){return {access:'申请接入',change_default:'申请改默认',compare:'申请补对比'}[t]||t;}
function reqStatusLabel(status){return {queued:'待处理',accepted:'已接受 · 待落地',rejected:'已拒绝',done:'已完成'}[status||'queued']||status;}
function reqStatusTone(status){const s=status||'queued';return s==='queued'?'pill-amber':s==='rejected'?'pill-gray':'pill-green';}
function requestTarget(r){return r.model_name||r.route_name||r.model_id||r.route_id||r.note||'—';}
function overviewAlerts(snap) {
 const alerts=[];
 const local=canon().models.filter(m=>m.offerings.length&&m.offerings.every(o=>o.policy==='暂禁用'));
 if(local.length) alerts.push(`本地开源 ${local.length} 个型号暂禁用`);
 const gpt=canon().models.find(m=>/^GPT/.test(m.name));
 if(gpt&&!gpt.offerings.some(o=>o.status==='已接入')) alerts.push('GPT 未登录');
 const failed=(snap.channels||[]).filter(c=>c.callable_status==='认证失败').map(c=>sanitize(c.name).replace(/（认证失败）/g,''));
 if(failed.length) alerts.push(`${failed.join(' / ')} 认证失败`);
 const subs=state.billing.items.filter(b=>b.paying===true&&b.category!=='非模型');
 const pending=subs.filter(b=>b.balance?.status!=='已核验').length;
 if(pending) alerts.push(`${pending} 个订阅余额待补`);
 return alerts;
}
function rollingCycleMeta(name){
 const s=String(name||'');
 if(/5\s*小时|5h|当前用量|日额度|1\s*day/i.test(s)) return {kind:'short',label:'5h / 短周期',tone:'pill-violet',rank:0};
 if(/周|weekly|7\s*day/i.test(s)) return {kind:'week',label:'周重置',tone:'pill-accent',rank:1};
 if(/30\s*天|月|month/i.test(s)) return {kind:'month',label:'30天滚动',tone:'pill-green',rank:2};
 return {kind:'other',label:'滚动池',tone:'pill-gray',rank:3};
}
function rollingPools(items){
 const out=[];
 for(const b of (items||[])){
  if(b.hidden) continue;
  const wins=b.usage_windows||[];
  // 余额和窗口列表常常不是同一次读的：Grok 21:36 读到「剩 76%」，窗口里还留着
  // 13:04 的「已用 17.3%」。同一个账户在一张卡上写 76%、另一张写 82.7%，
  // 看的人只会觉得数字不可信。余额更新，就用余额覆盖「同一个池」的窗口——
  // 靠「已用 ≈ 100 − 剩余」认亲，差值太大的窗口属于另一个池，不动它。
  const bal=b.balance||{};
  const pct=unitKind(bal.unit)==='pct'&&bal.status==='已核验'?Number(bal.value):null;
  let primary=-1,bestScore=Infinity;
  if(Number.isFinite(pct)){
   wins.forEach((w,i)=>{
    const u=Number(w.used_percent);
    if(!Number.isFinite(u)) return;
    const s=Math.abs(u-(100-pct));
    if(s<bestScore){bestScore=s;primary=i;}
   });
  }
  wins.forEach((w,i)=>{
   if(/按需超额/.test(String(w.name||''))) return;
   const raw=Number(w.used_percent);
   if(!Number.isFinite(raw)) return;
   const used=Math.max(0,Math.min(100,i===primary&&Number.isFinite(pct)&&bestScore<=30?100-pct:raw));
   const rem=Math.max(0,Math.min(100,Math.round((100-used)*10)/10));
   const cyc=rollingCycleMeta(w.name);
   out.push({id:b.id,account:b.name,plan:planLabel(b),window:w.name,used,rem,reset:cnClock(zhDate(w.reset_label||'')),...cyc});
  });
 }
 return out.sort((a,b)=>a.rank-b.rank||a.rem-b.rem||a.account.localeCompare(b.account));
}
function rollingPoolsBoard(items,compact=false){
 const pools=rollingPools(items);
 if(!pools.length) return '';
 // 按账户聚合：避免 Google Antigravity（4 窗口）+ Google Gemini（2 窗口）各自占满整屏。
 const groups=[];
 const byAcct=new Map();
 for(const p of pools){
  let g=byAcct.get(p.id);
  if(!g){ g={id:p.id,account:p.account,plan:p.plan,minRem:p.rem,minRank:p.rank,windows:[]}; byAcct.set(p.id,g); groups.push(g); }
  g.windows.push(p);
  if(p.rem<g.minRem) g.minRem=p.rem;
  if(p.rank<g.minRank) g.minRank=p.rank;
 }
 groups.sort((a,b)=>a.minRank-b.minRank||a.minRem-b.minRem);
 const shown=compact?groups.slice(0,5):groups;
 const winChips=g=>g.windows.map(w=>{
  const tone=meterTone(w.used);
  const shortWin=String(w.window||'').replace(/Google\s*/i,'').replace(/（.*?）/g,'').replace(/池$/,'').trim();
  const resetShort=w.reset?w.reset.split(/[（(；;]/)[0].trim():'';
  return `<div class="rg-chip is-${w.kind}" title="${show(w.window)} · 已用 ${w.used}% · 剩余 ${w.rem}% · ${show(w.reset||'')}">
   <div class="rg-chip-top"><span class="tiny">${show(shortWin)}</span><b class="num ${tone==='lv-risk'?'up':tone==='lv-warn'?'warn':''}">剩余 ${w.rem}%</b></div>
   <span class="meter-track"><i class="${tone}" style="width:${Math.max(2,w.used)}%"></i></span>
   ${resetShort?`<span class="tiny rg-reset">${show(resetShort)}</span>`:''}
  </div>`;
 }).join('');
  return `<section class="card rolling-board${compact?' is-compact':''}">
  ${compact?'':'<div class="section-kicker">01 / ROLLING POOLS</div>'}
  <div class="head-split"><div><h2>滚动配额池</h2><p class="tiny">按账户聚合 5h / 周 / 30 天池，同账号多窗口并排紧凑展示</p></div><span class="tiny">${groups.length} 个账户 · ${pools.length} 个窗口</span></div>
  <div class="rolling-groups">${shown.map(g=>{
   const tight=g.windows.reduce((a,b)=>b.rem<a.rem?b:a,g.windows[0]);
   const tone=meterTone(tight.used);
   return `<div class="rg-row">
    <div class="rg-head">
     <div class="rg-who"><b>${show(g.account)}</b><span class="tiny">${g.windows.length>1?`${g.windows.length} 个独立池`:show(tight.label)}</span></div>
     <span class="rg-min num ${tone==='lv-risk'?'up':tone==='lv-warn'?'warn':''}">最紧 <b>${g.minRem}%</b></span>
    </div>
    <div class="rg-chips">${winChips(g)}</div>
   </div>`;
  }).join('')}</div>
 </section>`;
}
function expiring30dByAccount(items){
 const now=Date.now();
 const today=Date.parse(shDay(new Date().toISOString())+'T00:00:00+08:00');
 const out=[];
 for(const b of (items||[])){
  if(b.hidden) continue;
  const cap=Number(b.balance?.value);
  let expireSum=0,resetSum=0,unit=b.balance?.unit||'积分',nearest=null,nearestDays=9999,batches=0,kind='';
  const stale=[];
  // 每一批单独留一条：即梦是 50 / 2,450 / 3,500 分三批到期，只报一个合计
  // 会让人以为 6,000 分明天就全没了。
  const list=[];
  const consider=(iso,val,isReset,u,dl,lbl)=>{
   if(!iso) return;
   const at=dl&&Number.isFinite(dl.at)?dl.at:null;
   // 官方页把「本期重置」写得像未来事件，但那一刻已经过去、余额也没回满——
   // 说明页面停在旧周期（LibTV 的 12-02 08:00 就是这样，过了 15 小时还是这行字）。
   // 这种不并进「将失效/将重置」的合计，单独列出来让人核对，否则数字会天天虚高。
   if(at!=null&&dl.precise&&at<now-3600e3){
    if(isReset&&at>now-7*864e5) stale.push({iso,value:Number(val)||0,unit:u||b.balance?.unit||'积分',label:lbl||iso,at});
    return;
   }
   // iso 可能是纯日期，也可能带时刻（2026-12-10T08:00:00+08:00）；只取日期部分，
   // 否则拼出来的串解析成 NaN，后面按天分组会取到空数组直接白屏。
   const d=Math.round((Date.parse(String(iso).slice(0,10)+'T00:00:00+08:00')-today)/86400000);
   if(!Number.isFinite(d)||d<0||d>30) return;
   // 桶里的数比账户总余额还大，只能是上一轮留下的旧桶（LibTV 4,000 > 3,300）。
   // 拿它当「将要失效的积分」，会报出一个根本不存在、还大于总余额的量。
   if(Number.isFinite(cap)&&cap>0&&Number.isFinite(Number(val))&&Number(val)>cap+0.01) return;
   if(d<nearestDays){ nearestDays=d; nearest=iso; }
   if(Number.isFinite(Number(val))&&Number(val)>0){
    if(isReset) resetSum+=Number(val); else expireSum+=Number(val);
    if(u) unit=u;
    batches++;
    list.push({iso,days:d,value:Number(val),kind:isReset?'重置':'失效'});
    kind=isReset?(kind==='积分失效'?'失效+刷新':'当期重置'):'积分失效';
   }
  };
  for(const q of quotaBatches(b)){
   // 重置时刻优先于到期日：LibTV 的桶写着「随会员到期」，但真正会动的是
   // 页面那句「2026/12/02 08:00 重置」——那才是要不要提醒的依据。
   const lbl=String(q.reset_label||q.expires_label||'');
   const iso=q.expires_at?String(q.expires_at).slice(0,10):parseLooseDate(lbl);
   consider(iso,q.value,/刷新|重置/.test(lbl),q.unit,
    deadlineFromText(q.reset_label)||deadlineFromText(q.expires_at)||deadlineFromText(q.expires_label), lbl);
  }
  for(const q of (b.credit_buckets||[])){
   const lbl=String(q.reset_label||q.expires_label||'');
   const iso=parseLooseDate(lbl);
   if(iso) consider(iso,q.value,/刷新|重置/.test(lbl),q.unit,deadlineFromText(lbl));
  }
  if(!batches){
   const lbl=String(b.membership?.expires_label||b.renewal_label||'');
   if(/重置|刷新/.test(lbl)&&!/每周|5\s*小时|当前用量/.test(lbl)){
    const iso=parseLooseDate(lbl);
    const val=b.balance?.status==='已核验'?Number(b.balance.value):null;
    if(iso&&Number.isFinite(val)&&val>0) consider(iso,val,true,b.balance?.unit);
   }
  }
  if(expireSum>0||resetSum>0||stale.length){
   // 同一天到期的多批合成一条，图上和卡片上都是「这一天会失去多少」。
   const days=[...new Set(list.map(x=>x.days))].sort((a,b)=>a-b);
   const byDay=days.map(d=>{
    const xs=list.filter(x=>x.days===d);
    return {days:d,iso:xs[0].iso,value:xs.reduce((a,x)=>a+x.value,0),kind:xs.every(x=>x.kind==='重置')?'重置':xs.every(x=>x.kind==='失效')?'失效':'失效+重置',n:xs.length};
   });
   out.push({id:b.id,name:b.name,expireSum,resetSum,total:expireSum+resetSum,unit,nearest,days:nearestDays,batches,kind,stale,byDay});
  }
 }
 return out.sort((a,b)=>a.days-b.days||b.total-a.total);
}
function expiry30dRadar(items,compact=false){
 const credits=expiring30dByAccount(items);
 const members=[];
 for(const b of (items||[])){
  if(b.hidden) continue;
  const ex=membershipExpiry(b);
  if(ex&&ex.days!=null&&ex.days>=-7) members.push({name:b.name,iso:ex.iso,days:ex.days,plan:planLabel(b),auto:b.membership?.auto_renew===true});
 }
 members.sort((a,b)=>a.days-b.days);
 const nearMem=members.filter(m=>m.days<=30);
 const farMem=members.filter(m=>m.days>30);
 // 自动续费的日期不加「临期」样式、并写明「自动扣款」：视觉上的紧迫感只留给
 // 真的要人动手的那几条，否则整排都在报警，等于没报警。
 const chip=m=>`<span class="member-chip${m.days<=30&&!m.auto?' is-soon':''}"><b>${show(m.name)}</b><span class="num">${m.days<=30?m.iso.slice(5):m.iso}</span><em>${m.days<0?`已过 ${-m.days} 天`:m.auto?`${m.days} 天后自动扣款`:`${m.days} 天后`}</em></span>`;
  return `<section class="card radar-board${compact?' is-compact':''}">
  ${compact?'':'<div class="section-kicker">02 / EXPIRY RADAR</div>'}
  <div class="head-split"><div><h2>30 天积分过期 &amp; 会员到期</h2><p class="tiny">按账户分列，不把不同平台积分混加；先花掉快作废或快重置的</p></div></div>
  ${credits.length?`<div class="radar-list">${credits.flatMap(c=>{
   const rows=[];
   if(c.total>0){
    // 一天一批：右侧写清「那天会动多少」。原来挂一个合计在最近的日期后面，
    // 即梦（50 / 2,450 / 3,500 三批）看上去就像 6,000 明天全到期。
    const when=c.days===0?'今天':c.days===1?'明天':`${c.days} 天后`;
    const mixed=c.expireSum>0&&c.resetSum>0;
    const pills=(c.byDay||[]).map(d=>{
     const tone=d.days<=7?'pill-red':d.kind==='重置'?'pill-accent':'pill-amber';
     const k=mixed||d.kind==='失效+重置'?`${d.kind} `:'';
     return pill(`${shortIsoDay(d.iso)} ${k}${formatNum(d.value)}`,tone);
    }).join('');
    rows.push(`<div class="radar-row"><div class="radar-main"><b>${show(c.name)}</b><span class="tiny">${when}${c.batches>1?` · ${c.batches} 批`:''} · 合计 ${formatNum(c.total)} ${esc(c.unit)}</span></div><div class="radar-val radar-batches">${pills}</div></div>`);
   }
   // 官方页停在上一期的重置时刻：不是「30 天内要到期」，但也不能装作没这回事。
   for(const st of (c.stale||[])){
    rows.push(`<div class="radar-row is-stale"><div class="radar-main"><b>${show(c.name)}</b><span class="tiny">官方页仍写 ${esc(st.label.replace(/\s*重置$/,''))} 重置 · 已过 · 余额未回满，周期待核对</span></div><div class="radar-val">${pill(`${formatNum(st.value)} ${st.unit} 待核对`,'pill-amber')}</div></div>`);
   }
   return rows;
  }).join('')}</div>`:'<p class="small">未来 30 天没有可核验的积分作废或月度重置。</p>'}
  ${(nearMem.length||farMem.length)?`<div class="radar-members"><div class="tiny radar-subhead">会员到期日</div><div class="member-chips">${[...nearMem,...farMem].map(chip).join('')}</div></div>`:''}
 </section>`;
}
function cashPoolSummary(items){
 let usd=0,cny=0;const usdList=[],cnyList=[];
 for(const b of (items||[])){
  if(b.hidden) continue;
  const a=b.balance||{};
  if(a.status!=='已核验'||!Number.isFinite(Number(a.value))||Number(a.value)<=0) continue;
  const v=Number(a.value),u=String(a.unit||'');
  if(/美元|USD/i.test(u)){ usd+=v; usdList.push(`${b.name} $${formatNum(v)}`); }
  else if(/^元$|CNY|RMB/i.test(u)){ cny+=v; cnyList.push(`${b.name} ¥${formatNum(v)}`); }
 }
 return {usd:Math.round(usd*100)/100,cny:Math.round(cny*100)/100,usdList,cnyList};
}
const DOMAIN_MATRIX = [
 { id:'text', cap:'文本大模型', title:'文本与代码工程', primary:'Claude Opus 5.5 / DeepSeek V4.1', backup:'GPT-6 Luna · Gemini 4', skillIds:['devin-cli','deepseek-api','codex-cli'], billingIds:['devin-pro','deepseek-api'] },
 { id:'image', cap:'生图', title:'图像生成与设计', primary:'Seedream 5.5 / 5.0 Flash', backup:'GPT Image 2.5 · 本地 Qwen-Image', skillIds:['dreamina-canvas-cli','jimeng-novel-cli','libtv-mcp'], billingIds:['jimeng-vip','libtv-vip'] },
 { id:'video', cap:'视频', title:'视频生成与分镜', primary:'Seedance 2.5 / Flash', backup:'LibTV 工作流', skillIds:['libtv-mcp','jimeng-novel-cli'], billingIds:['libtv-vip','jimeng-vip'] },
 { id:'tts', cap:'语音合成', title:'语音合成 (TTS)', primary:'Fish Audio S2.1', backup:'Seed Audio 1.0 · Qwen TTS', skillIds:['fish-audio-api','libtv-mcp'], billingIds:['fish-audio','libtv-vip'] },
 { id:'music', cap:'音乐', title:'音乐与配乐', primary:'Mureka V9 / ElevenMusic V3', backup:'LibTV 云 MCP', skillIds:['libtv-mcp'], billingIds:['libtv-vip'] },
 { id:'asr', cap:'语音识别', title:'语音识别 (ASR)', primary:'Qwen3-ASR 1.7B', backup:'本机 MLX 离线零费用', skillIds:['local-mlx'], billingIds:['local-mlx'] },
];
function skillById(id){ return ((state.skills&&state.skills.items)||[]).find(x=>x.id===id)||null; }
function domainOverviewGrid(){
 return `<section class="card domain-board">
  <div class="head-split"><div><h2>按领域干活速查</h2><p class="tiny">每个方向直接看：首选模型、已通渠道与当前余量</p></div><div class="btns"><a class="quiet-link" href="#/models">标杆对比表 →</a><a class="quiet-link" href="#/models?s=skills">全部调用 →</a></div></div>
  <div class="domain-grid">${DOMAIN_MATRIX.map(d=>{
   const sk=d.skillIds.map(skillById).find(x=>x&&skillLatestTest(x)?.ok)||d.skillIds.map(skillById).find(Boolean)||null;
   const st=sk?skillLatestTest(sk):null;
   const tested=!!(st&&!st.loading);
   const ms=tested?fmtMs(st.elapsed_ms):'';
   const dotClass=tested?(st.ok?'is-ok':'is-fail'):'is-idle';
   const dotText=tested?(st.ok?(ms||'已通'):'未通'):'待测';
   const bill=d.billingIds.map(billingById).find(b=>b&&!b.hidden&&b.balance?.status==='已核验')||d.billingIds.map(billingById).find(b=>b&&!b.hidden)||null;
   const balTxt=bill&&bill.balance?.status==='已核验'&&bill.balance?.value!=null?`${formatNum(bill.balance.value)} ${unitText(bill.balance.unit)}`:(bill?(bill.balance?.status||'离线/免费'):'离线免费');
   return `<div class="domain-card">
    <div class="domain-top"><span class="domain-tag">${show(d.title)}</span><span class="status-dot ${dotClass}"><i></i>${esc(dotText)}</span></div>
    <div class="domain-model">${show(d.primary)}</div>
    <div class="domain-line"><span class="tiny">${show(sk?sk.name:'—')}</span><b class="num domain-bal">${show(balTxt)}</b></div>
    <div class="domain-foot">
     <a class="quiet-link" href="#/models" data-filter="modelDomain" data-value="${esc(d.id)}">对比标杆</a>
     <a class="quiet-link" href="#/models?s=skills">复制调用 →</a>
    </div>
   </div>`;
  }).join('')}</div>
 </section>`;
}
function buildAreaCurveSvg(points, w=520, h=148, color='var(--accent)'){
 if(!points||points.length<2) return '';
 const vals=points.map(p=>Number(p[1])).filter(Number.isFinite);
 if(vals.length<2) return '';
 const min=Math.min(...vals), max=Math.max(...vals);
 const padY=16, padX=12, plotW=w-padX*2, plotH=h-padY*2;
 const span=max-min||Math.max(1,Math.abs(max)*0.1);
 const lo=min-span*0.12, hi=max+span*0.12;
 const coords=points.map((p,i)=>{
  const x=padX+(points.length===1?0:(i/(points.length-1))*plotW);
  const y=padY+(1-(Number(p[1])-lo)/(hi-lo||1))*plotH;
  return [x,y,p[0],Number(p[1])];
 });
 // Catmull-Rom / cubic smooth path
 let lineD=`M ${coords[0][0].toFixed(1)} ${coords[0][1].toFixed(1)}`;
 for(let i=0;i<coords.length-1;i++){
  const p0=coords[Math.max(0,i-1)], p1=coords[i], p2=coords[i+1], p3=coords[Math.min(coords.length-1,i+2)];
  const cp1x=p1[0]+(p2[0]-p0[0])/6, cp1y=p1[1]+(p2[1]-p0[1])/6;
  const cp2x=p2[0]-(p3[0]-p1[0])/6, cp2y=p2[1]-(p3[1]-p1[1])/6;
  lineD+=` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
 }
 const areaD=`${lineD} L ${coords[coords.length-1][0].toFixed(1)} ${(h-padY).toFixed(1)} L ${coords[0][0].toFixed(1)} ${(h-padY).toFixed(1)} Z`;
 const last=coords[coords.length-1];
 const gridYs=[padY, padY+plotH/2, h-padY];
 return `<svg class="trend-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
  ${gridYs.map(y=>`<line x1="${padX}" y1="${y.toFixed(1)}" x2="${w-padX}" y2="${y.toFixed(1)}" stroke="var(--line)" stroke-dasharray="3 4" stroke-width="1"/>`).join('')}
  <path d="${areaD}" fill="${color}" fill-opacity="0.07"/>
  <path d="${lineD}" fill="none" stroke="${color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
  ${coords.map((pt,idx)=>`<circle cx="${pt[0].toFixed(1)}" cy="${pt[1].toFixed(1)}" r="${idx===coords.length-1?4:2.2}" fill="${idx===coords.length-1?color:'var(--surface)'}" stroke="${color}" stroke-width="${idx===coords.length-1?2:1.6}"><title>${esc(fmtChartTime(pt[2]))}: ${formatNum(pt[3])}</title></circle>`).join('')}
 </svg>`;
}
function overviewAnalyticsSplit(modelItems){
 const sp=state.spend||{};
 // 非模型订阅（流量套餐、视频会员）的余额不是「模型额度」，不画进模型趋势。
 // 按分类判，不按 id 判：写死 id 等于把「谁订了什么」钉进代码，换账本就失效。
 const nonModelIds=new Set(((state.billing||{}).items||[]).filter(i=>i&&i.category==='非模型').map(i=>i.id));
 const rawSeries=(sp.series||[]).filter(s=>s.points&&s.points.length>=2&&!nonModelIds.has(s.id));
 const movers=rawSeries.filter(s=>Math.abs(Number(s.delta))>0.004);
 const chartList=(movers.length?movers:rawSeries).slice(0,5);
 const active=chartList.find(s=>s.id===state.spendChartId)||chartList[0]||null;
 const win=sp.window||{};
 const curveCard=(()=>{
  if(!active){
   return `<section class="card trend-card"><div class="head-split"><div><h2>动态用量趋势</h2><p class="tiny">采集至少 2 轮快照后自动生成余额消耗曲线</p></div><a class="quiet-link" href="#/overview?s=quota">查看额度趋势 →</a></div><p class="small">当前尚无足够的历史采样点。</p></section>`;
  }
  const pts=active.points;
  const latestVal=pts[pts.length-1][1];
  const deltaNum=Number(active.delta||0);
  const deltaStr=`${deltaNum>0?'+':''}${formatNum(deltaNum)} ${unitText(active.unit)}`;
  const fromLbl=fmtChartTime(pts[0][0]);
  const toLbl=fmtChartTime(pts[pts.length-1][0]);
  const tabs=chartList.map(s=>[s.id,s.name.replace(/ maestro VIP| 至尊版 VIP| 官方 API|Google /g,'')]);
  return `<section class="card trend-card">
   <div class="head-split">
    <div><h2>动态用量趋势</h2><p class="tiny">${win.hours?`近 ${win.hours} 小时 · ${sp.runs||0} 轮${sp.example?'示例采集':'快照实采'}`:'基于本机历史采集快照'}</p></div>
    <div class="chips trend-chips">${chips('spendChartId',tabs,active.id)}</div>
   </div>
   <div class="trend-headline">
    <div class="trend-val"><b class="num">${formatNum(latestVal)}</b><span class="small">${show(unitText(active.unit))}</span></div>
    <span class="pill ${deltaNum<0?'pill-amber':deltaNum>0?'pill-green':'pill-gray'}">窗口变化 ${esc(deltaStr)}</span>
   </div>
   <div class="trend-stage">
    ${buildAreaCurveSvg(pts,520,146,'var(--accent)')}
    <div class="trend-axis tiny num"><span>${esc(fromLbl)}</span><span>${pts.length} 个采样点</span><span>${esc(toLbl)}</span></div>
   </div>
   ${chartList.length>1?`<div class="trend-mini-list">${chartList.map(s=>{
    const d=Number(s.delta||0);
    const v=s.points[s.points.length-1][1];
    return `<button type="button" class="trend-mini-row${s.id===active.id?' is-active':''}" data-filter="spendChartId" data-value="${esc(s.id)}">
     <span class="tm-name">${show(s.name)}</span>
     <span class="tm-spark">${buildAreaCurveSvg(s.points,76,22,d<0?'var(--amber)':'var(--accent)')}</span>
     <b class="num tm-val">${formatNum(v)} <small>${show(unitText(s.unit))}</small></b>
     <span class="tiny num ${d<0?'warn':''}">${d>0?'+':''}${formatNum(d)}</span>
    </button>`;
   }).join('')}</div>`:''}
  </section>`;
 })();

 // 右栏：积分与现金存量可视化
 const creditAccounts=modelItems.filter(b=>b.balance?.status==='已核验'&&Number(b.balance?.value)>0&&/积分/.test(String(b.balance?.unit||'')))
  .sort((a,b)=>Number(b.balance.value)-Number(a.balance.value));
 const cashAccounts=modelItems.filter(b=>b.balance?.status==='已核验'&&Number(b.balance?.value)>0&&/美元|USD|^元$|CNY|RMB/i.test(String(b.balance?.unit||'')))
  .sort((a,b)=>Number(b.balance.value)-Number(a.balance.value));
 const maxCredit=Math.max(1,...creditAccounts.map(b=>Number(b.balance.value)));
 const expMap=new Map(expiring30dByAccount(modelItems).map(e=>[e.id,e]));
 const creditsCard=`<section class="card stock-card">
  <div class="head-split"><div><h2>积分与现金存量</h2><p class="tiny">按平台分列余额（跨平台积分不混加）</p></div></div>
  ${cashAccounts.length?`<div class="cash-chips">${cashAccounts.map(b=>{
   const sym=/美元|USD/i.test(String(b.balance.unit||''))?'$':'¥';
   return `<div class="cash-chip"><span class="tiny">${show(b.name.replace(/ 官方 API| Ultra/g,''))}</span><b class="num">${sym}${formatNum(b.balance.value)}</b></div>`;
  }).join('')}</div>`:''}
  <div class="credit-bars">${creditAccounts.map(b=>{
   const v=Number(b.balance.value);
   const pct=Math.max(6,Math.round(v*100/maxCredit));
   const exp=expMap.get(b.id);
   return `<div class="credit-bar-row">
    <div class="cb-top"><b>${show(b.name)}</b><span class="num cb-val">${formatNum(v)} <small class="tiny">积分</small></span></div>
    <div class="cb-track"><i style="width:${pct}%"></i></div>
    ${exp?`<span class="tiny">30 天内${exp.batches>1?` ${exp.batches} 批共`:'有'} ${formatNum(exp.total)} 积分${exp.expireSum&&exp.resetSum?'失效 / 重置':exp.expireSum?'失效':'重置'}（最近 ${exp.nearest.slice(5)}）</span>`:`<span class="tiny">${show(planLabel(b))}</span>`}
   </div>`;
  }).join('')||'<p class="small">暂无已核验的积分账户。</p>'}</div>
 </section>`;

 return `<div class="analytics-split">${curveCard}${creditsCard}</div>`;
}
// 套餐定价目录：按账本里已选的套餐自动算月费，不再要求手动逐条录入。
// 价格来源为官方定价页/公开快照（2026-11 核验），在「录入 / 修改月费」里可随时覆盖。
const PLAN_PRICING = [
  { id: 'devin-pro', amount: 200, currency: 'USD', cycle: 'monthly', source: 'Devin Max 官方 $200/月' },
  { id: 'grok-bot-ultra', amount: 200, currency: 'USD', cycle: 'monthly', source: 'xAI Ultra（X Subscription）$200/月' },
  // 即梦 / LibTV 的促销价和首年价因人而异，不写进仓库目录。本机实付在
  // 「录入 / 修改月费」里保存到 ~/.config/tokenbook/monthly-costs.json。
  // 流量套餐同样不进公开目录（个人网络加速，不是模型订阅；价格因人而异）。
  // 本机实付同样写入上述 monthly-costs.json。
  { id: 'bilibili-vip', amount: 148, currency: 'CNY', cycle: 'yearly', source: 'B站年度大会员 ¥148/年' },
  // 免费 / 体验版账户明确记一笔 0 元，而不是让它从消费卡里凭空消失。
  // 「没查到账单」和「确认免费」是两件事，页面上得说清楚是哪一件。
  // WorkBuddy 不在这里写死：它随套餐档位变化（见 WB_PRICE），写死 0 会让
  // 「升级到高级版」这件事永远算不进月费。
];

// WorkBuddy / CodeBuddy 个人版官方定价（2026-07 起的「标准 / 高级 / 旗舰」三档）。
// 按「版本 + 续费方式」现算，而不是把 140 写死——用户改成年付或月付时，
// 月费要跟着变，不能继续按 7 折算。数值口径：[月付, 连续包月, 年付, 连续包年]。
const WB_PRICE = {
  '体验版': [0, 0, 0, 0],
  '标准版': [99, 70, 840, 672],
  '高级版': [199, 140, 1680, 1344],
  '旗舰版': [999, 700, 8400, 6720],
};
function workbuddyPrice(b) {
  const plan = String(b.plan || '');
  const ver = Object.keys(WB_PRICE).find(v => plan.includes(v));
  if (!ver) return null;
  const p = WB_PRICE[ver];
  if (/连续包年/.test(plan)) return { ver, amount: p[3], cycle: 'yearly', label: '连续包年' };
  if (/连续包月/.test(plan)) return { ver, amount: p[1], cycle: 'monthly', label: '连续包月' };
  if (/付.*年|年付|包年/.test(plan)) return { ver, amount: p[2], cycle: 'yearly', label: '年付' };
  // 只写了版本没写续费方式：按官方标价（月付）算。宁可高估，也不能把一笔
  // 正在扣的钱显示成 0——低估月费比高估危险得多。
  return { ver, amount: p[0], cycle: 'monthly', label: '月付' };
}
// Google 一档一价，而且档位是会变的：2026-12 从 AI Pro($19.99) 升到 AI Ultra
// 20TB($99.99)。订阅页已经把档位写进 plan，这里按档位取价——写死 19.99 会让
// 「升级」这件事永远不进月费。价格取自 one.google.com 美国区标价（2026-12 核验）；
// 别的地区币种不同，实付请在「改月费」里覆盖。
const GOOGLE_PRICE = {
  'Plus': [4.99, 'Google AI Plus'],
  'Pro': [19.99, 'Google AI Pro'],
  'Ultra (20 TB)': [99.99, 'Google AI Ultra 5x（20 TB）'],
  'Ultra (30 TB)': [199.99, 'Google AI Ultra 20x（30 TB）'],
};
function googlePrice(b) {
  const plan = String(b.plan || '');
  const key = /Ultra/.test(plan) ? (/30\s*TB/.test(plan) ? 'Ultra (30 TB)' : 'Ultra (20 TB)')
    : /Plus/.test(plan) ? 'Plus' : /Pro/.test(plan) ? 'Pro' : null;
  if (!key) return null;
  const [amount, label] = GOOGLE_PRICE[key];
  return { amount, currency: 'USD', cycle: 'monthly', source: `${label} 官方 $${amount}/月` };
}
// Fish Audio 四档：Free 8,000 / Plus 250,000 / Pro 2,000,000 / Max 25,000,000 积分。
// 月付与年付是两个价（年付省 3 个月），按 plan 里写的计费方式取，别拿年价当月底实付。
const FISH_PRICE = { Free: [0, 0], Plus: [15, 132], Pro: [100, 900], Max: [999, 8988] };
function fishPrice(b) {
  const plan = String(b.plan || '');
  const tier = ['Max', 'Pro', 'Plus', 'Free'].find(k => new RegExp(`\\b${k}\\b`).test(plan));
  if (!tier) return null;
  const [m, y] = FISH_PRICE[tier];
  if (m <= 0) return { amount: 0, currency: 'USD', cycle: 'free', source: 'Fish Audio Free 档', exempt: true };
  if (/年付|按年|年度|yearly/i.test(plan)) return { amount: y, currency: 'USD', cycle: 'yearly', source: `Fish Audio ${tier} 官方 $${y}/年` };
  return { amount: m, currency: 'USD', cycle: 'monthly', source: `Fish Audio ${tier} 官方 $${m}/月` };
}
function planPricing(b) {
  const manual = (state.costs && state.costs.items && state.costs.items[b.id]) || null;
  const mAmt = manual ? Number(manual.amount) : NaN;
  if (Number.isFinite(mAmt) && mAmt > 0) {
    const cycle = manual.cycle === 'yearly' ? 'yearly' : 'monthly';
    const src = String(manual.source || '').trim() || '手动录入';
    return { amount: mAmt, currency: manual.currency === 'USD' ? 'USD' : 'CNY', cycle, source: src, manual: true, startMonth:manual.start_month };
  }
  if (b.id === 'workbuddy') {
    const w = workbuddyPrice(b);
    if (w) {
      const src = `WorkBuddy ${w.ver} · ${w.label} ¥${formatNum(w.amount)}`;
      if (w.amount <= 0) return { amount: 0, currency: 'CNY', cycle: 'free', source: `${w.ver}，未开通付费套餐`, exempt: true };
      return { amount: w.amount, currency: 'CNY', cycle: w.cycle, source: src, wb: true };
    }
  }
  // Google 这笔钱只记一次：Antigravity 是账本里能看见、paying=true 的那一条，
  // Gemini 那条已停采并 hidden（网页用量对「还剩多少」没有信息量）。以前反过来
  // 把价挂在隐藏的 gemini 上、把 antigravity 标成「共用不重复计费」，
  // 于是 $19.99→$99.99 的订阅从来没进过月费表。
  if (b.id === 'antigravity') {
    const g = googlePrice(b);
    if (g) return g;
  }
  if (b.id === 'gemini') return { amount: 0, currency: 'USD', cycle: 'shared', source: '与 Antigravity 同一份 Google 订阅，不重复计费', exempt: true };
  if (b.id === 'fish-audio') {
    const f = fishPrice(b);
    if (f) return f;
  }
  const cat = PLAN_PRICING.find(x => x.id === b.id);
  if (cat && cat.cycle === 'free') return { ...cat, amount: 0, exempt: true };
  if (cat && cat.cycle === 'shared') return { ...cat, amount: 0, exempt: true };
  if (cat && Number(cat.amount) > 0) return { ...cat, manual: false };
  // 按量充值（DeepSeek / OpenRouter / 某中转站）没有固定月费，不进定价分母。
  if (/按量|Pay-as-you-go|钱包/.test(String(b.plan || ''))) return { amount: 0, currency: 'CNY', cycle: 'usage', source: '按量充值 · 无固定月费', exempt: true };
  return null;
}
// 购入月推算：优先 membership.starts_at；否则用到期/续费日回推一个周期。
function purchaseMonth(b, cycle) {
  const m = b.membership || {};
  if (m.starts_at) return String(m.starts_at).slice(0, 7);
  const exp = m.expires_at ? parseLooseDate(String(m.expires_at)) : parseLooseDate(m.expires_label || b.renewal_label || '');
  if (!exp) return null;
  const d = new Date(exp + 'T00:00:00+08:00');
  if (Number.isNaN(+d)) return null;
  if (cycle === 'yearly') d.setFullYear(d.getFullYear() - 1); else d.setMonth(d.getMonth() - 1);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}`;
}
function last12Months(month = state.costs?.current_month || shDay(new Date()).slice(0, 7)) {
  const [year, index] = month.split('-').map(Number);
  const out = [], now = new Date(year, index - 1, 1);
  for (let i = 11; i >= 0; i--) {
    const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
    out.push(`${d.getFullYear()}-${pad2(d.getMonth() + 1)}`);
  }
  return out;
}
// 汇率兜底值：只在后端没返回 usd_to_cny 时用（正常路径永远走文件里的数）。
// 2026-11-28 银行现汇价 6.64–6.67，取 6.65。写死会过时，界面上可手动改。
const USD_CNY_FALLBACK = 6.65;
// 新加坡元按独立汇率折算。
// 和美元一样给个兜底值，真实值可在 costs.json 的 sgd_to_cny 里覆盖。
const SGD_CNY_FALLBACK = 5.15;
const fxToCny = (cur, rate, sgdRate) => cur === 'USD' ? rate : cur === 'SGD' ? sgdRate : 1;
const CUR_SIGN = { CNY: '¥', USD: 'US$', SGD: 'S$', CLP: 'CLP ' };
function paymentRate(p,rate,sgdRate) {
  if (p.currency==='CNY') return 1;
  if (Number.isFinite(p.fx_cny) && p.fx_cny>0) return p.fx_cny;
  return p.currency==='CLP' ? NaN : fxToCny(p.currency || 'CNY',rate,sgdRate);
}
// 账单驱动：一笔付款 = 一段服务期，按天摊到覆盖的自然月。
// 月付的覆盖期会被同一订阅的下一笔截断（例如升级前的套餐只服务到
// 升级当天之前）；年付照 12 个月摊，升级补差不截断——那是同一份权益的追加款。
// 全部按北京时间的年月算，不用浏览器本地时区，否则月初/月末会差一个月。
function scopedBill(b) { return ['antigravity','openai-pending'].includes(b.id); }
function canAmortizePayment(b,p) {
  return !scopedBill(b) || ['yearly','monthly'].includes(p.cycle);
}
function billPaymentSeries(b, months, rate, sgdRate) {
  const ps = (b.payments || []).filter(p => p && Number.isFinite(Number(p.amount)) && Number(p.amount)>0 && p.type !== 'refund' &&
    ['CNY','USD','SGD','CLP'].includes(p.currency || (scopedBill(b) ? '' : 'CNY')) && Number.isFinite(paymentRate(p,rate,sgdRate)) && p.paid_at && shDay(p.paid_at))
    .map(p=>({...p,paid_at:shDay(p.paid_at)})).sort((a,b)=>a.paid_at.localeCompare(b.paid_at));
  if (!ps.length) return null;
  const series = new Map(months.map(m => [m, 0]));
  const cash = new Map(months.map(m => [m, 0]));
  const original = new Map(months.map(m => [m, new Map()]));
  function allocate(mk, p, share) {
    if (!series.has(mk)) return;
    const portion = Number(p.amount) * share;
    const currency = p.currency || 'CNY';
    const parts = original.get(mk);
    parts.set(currency, (parts.get(currency) || 0) + portion);
    series.set(mk, series.get(mk) + portion * paymentRate(p, rate, sgdRate));
  }
  let yearlyCash = 0, purchases = 0;
  const dayOf = (iso) => {
    const [d] = String(iso).split('T');
    const [Y, M, D] = d.split('-').map(Number);
    return Date.UTC(Y, M - 1, D, 12);
  };
  for (let i = 0; i < ps.length; i++) {
    const p = ps[i];
    const amt = Number(p.amount) * paymentRate(p, rate, sgdRate);
    const startMs = dayOf(p.paid_at);
    const startMk = String(p.paid_at).slice(0, 7);
    if (cash.has(startMk)) cash.set(startMk, cash.get(startMk) + amt);
    purchases++;
    // 一次性充值（积分包、模型卡）买断的是一批用量，不是「每月都在扣」：
    // 只记当月现金，不摊到 12 个月，也不进月费分母。
    if (p.kind === 'topup' || !canAmortizePayment(b,p)) continue;
    // 年费按 12 等分，不按天：一年就是一年，不该因为 2 月少三天就变成 ¥807。
    // 月费才按天摊——它覆盖的是「付款日到下一期」的 30 天，本来就会跨月。
    if (p.cycle === 'yearly') {
      yearlyCash += amt;
      const d0 = new Date(startMs);
      d0.setUTCDate(1); // 月末付款也要连续覆盖十二个月，避免 1 月 31 日跳过 2 月。
      for (let k = 0; k < 12; k++) {
        const mk = `${d0.getUTCFullYear()}-${pad2(d0.getUTCMonth() + 1)}`;
        allocate(mk, p, 1 / 12);
        d0.setUTCMonth(d0.getUTCMonth() + 1);
      }
      continue;
    }
    let endMs;
    {
      const d = new Date(startMs);
      const lastDay = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth()+2, 0)).getUTCDate();
      d.setUTCMonth(d.getUTCMonth()+1, Math.min(d.getUTCDate(), lastDay));
      endMs = +d;
      const nx = ps.slice(i + 1).filter(q=>q.kind !== 'topup').map(q => dayOf(q.paid_at)).filter(t => t > startMs).sort((a, b) => a - b)[0];
      if (nx && nx < endMs) endMs = nx;
    }
    const span = Math.max(1, endMs - startMs);
    let cur = startMs;
    while (cur < endMs) {
      const d = new Date(cur);
      const next = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1, 12);
      const segEnd = Math.min(next, endMs);
      const mk = `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}`;
      allocate(mk, p, (segEnd - cur) / span);
      cur = next;
    }
  }
  const first = String(ps[0].paid_at).slice(0, 7), last = String(ps[ps.length - 1].paid_at).slice(0, 7);
  const lastP = ps.filter(p=>p.kind !== 'topup').at(-1) || ps.at(-1);
  return { series, original, cash, purchases, yearlyCash, first, last, cycle: lastP.cycle === 'yearly' ? 'yearly' : 'monthly', currency: lastP.currency || 'CNY', list: ps };
}
function monthlyCostSummary(items) {
  const data = state.costs || { items: {}, usd_to_cny: USD_CNY_FALLBACK, history: {} };
  const all = (items || []).filter(b => !b.hidden && (b.paying === true || (b.paying == null && (
    Number(data.items?.[b.id]?.amount) > 0 || (Array.isArray(b.payments) && b.payments.some(p =>
      p && p.type !== 'refund' && p.kind !== 'topup' && Number(p.amount) > 0 && shDay(p.paid_at)))))));
  const rate = Number(data.usd_to_cny) || USD_CNY_FALLBACK;
  const sgdRate = Number(data.sgd_to_cny) || SGD_CNY_FALLBACK;
  const month = data.current_month || shDay(new Date().toISOString()).slice(0, 7);
  const months = last12Months();
  const series = new Map(months.map(m => [m, 0]));
  const cashSeries = new Map(months.map(m => [m, 0]));
  let priced = 0, bills = 0;
  const rows = all.map(b => {
    const candidate = planPricing(b);
    const paymentData = billPaymentSeries(b, months, rate, sgdRate);
    // 新发票缺少周期时只展示实付，不能用套餐标价代替当月摊销。
    const hasReversal = b.payments?.some(p=>p?.type==='refund' && p.refund_confirmed_at);
    const price = (hasReversal || (scopedBill(b) && b.payments?.length)) && !candidate?.manual ? null : candidate;
    const pay = paymentData?.list.some(p=>p.kind!=='topup' && canAmortizePayment(b,p)) ? paymentData : null;
    // byMonth / cashByMonth 是「点柱子看构成」的数据源：每一行都要能回答
    // 「我某个月在这个账户上摊了多少、当月实付了多少」，而不只是本月。
    const row = { bill: b, price, monthlyCny: 0, cashCny: 0, purchase: null, byBill: !!pay, pay, byMonth: new Map(), cashByMonth: new Map(), payList: [] };
    if (pay) {
      // 有账单就以账单为准：金额、周期、起始月都不再靠套餐标价猜。
      bills++;
      priced++;
      row.monthlyCny = pay.series.get(month) || 0;
      row.cashCny = pay.cash.get(month) || 0;
      row.purchase = pay.last;
      row.cycle = pay.cycle;
      row.currency = pay.currency;
      row.byMonth = pay.series;
      row.cashByMonth = pay.cash;
      row.payList = pay.list;
      for (const [k, v] of pay.series) series.set(k, series.get(k) + v);
      for (const [k, v] of pay.cash) cashSeries.set(k, cashSeries.get(k) + v);
      return row;
    }
    if (price && !price.exempt) {
      priced++;
      const toCny = v => v * fxToCny(price.currency, rate, sgdRate);
      const monthly = price.cycle === 'yearly' ? toCny(price.amount) / 12 : toCny(price.amount);
      row.monthlyCny = monthly;
      row.cashCny = 0;
      row.purchase = price.manual ? (price.startMonth || null) : purchaseMonth(b, price.cycle);
      row.cycle = price.cycle;
      row.currency = price.currency;
      // 价格生效前只采用该账户当时的快照，避免续订日期或当前价格污染历史。
      const start = price.manual ? (price.startMonth || month) : month;
      for (const mk of months) {
        const snapshot = data.history?.[mk];
        const old = snapshot?.items?.[b.id];
        let amount = mk >= start ? monthly : 0;
        if (mk < month && old && Number(old.amount)>0 && (mk < start || !price.manual)) {
          amount = Number(old.amount) * fxToCny(old.currency,Number(snapshot.usd_to_cny)||rate,sgdRate) / (old.cycle==='yearly'?12:1);
        }
        if (amount>0) {
          series.set(mk, series.get(mk) + amount);
          row.byMonth.set(mk, amount);
        }
      }
    }
    // 只有充值时仍保留实付记录，不能让充值覆盖手填的订阅价格。
    if (paymentData) {
      row.payList = paymentData.list;
      row.cashByMonth = paymentData.cash;
      row.cashCny = paymentData.cash.get(month) || 0;
      for (const [k,v] of paymentData.cash) cashSeries.set(k, cashSeries.get(k)+v);
    }
    return row;
  });
  // 月费分母只算订阅制账户：共用订阅（Antigravity）与按量充值不参与定价完整性。
  const paid = rows.filter(r => r.byBill || !r.price || !r.price.exempt).map(r => r.bill);
  // 快照只包含手填价格，不能用其总额覆盖同月已经核实的其他产品账单。
  const history = months.map(mk => {
    const snapshot = data.history?.[mk];
    const legacy = !snapshot?.items && Number(snapshot?.total_cny)>0;
    return [mk, legacy ? Number(snapshot.total_cny) : Math.round(series.get(mk)*100)/100];
  }).filter(([,v])=>v>0);
  return {
    data, paid, rows, rate, sgd: sgdRate, priced, history, bills,
    cashCny: Math.round((cashSeries.get(month) || 0) * 100) / 100,
    totalCny: Math.round((series.get(month) || 0) * 100) / 100,
    month,
  };
}
// 月度总额是离散的：一个月一个数，中间没有数据。用平滑曲线连起来等于在月份之间
// 插值，会让人以为 11 月是「慢慢涨上来」的，其实是「跳上来」的。柱状图才诚实：
// 每根柱子 = 一个月的账单，当前月实心，历史月淡化。
function niceStep(raw) {
  if (!(raw > 0)) return 1;
  const pow = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / pow;
  const mult = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10;
  return mult * pow;
}
function buildMonthlyCostChart(points, selected, w = 680, h = 196) {
  if (!points || points.length < 2) return '';
  const vals = points.map(p => Math.max(0, Number(p[1]) || 0));
  const max = Math.max(...vals, 1);
  const step = niceStep(max / 3);
  const top = Math.max(step, Math.ceil(max / step) * step);
  const padL = 46, padR = 14, padT = 24, padB = 30;
  const plotW = w - padL - padR, plotH = h - padT - padB;
  const yOf = v => padT + (1 - v / top) * plotH;
  const slot = plotW / points.length;
  const barW = Math.min(30, slot * 0.52);
  const baseY = padT + plotH;
  // 选中的月份＝当前正在看构成的那个月。默认跟本月走；点别的柱子就换过去。
  const selIdx = Math.max(0, points.findIndex(p => p[0] === selected));
  const lastIdx = points.length - 1;

  const ticks = [];
  for (let v = 0; v <= top + 1e-6; v += step) ticks.push(v);
  const grid = ticks.map((v, i) => {
    const y = yOf(v).toFixed(1);
    const label = i === ticks.length - 1 ? `¥${formatNum(v)}` : formatNum(v);
    return `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" class="${i === 0 ? 'cost-base-line' : 'cost-grid-line'}"/>`
      + `<text x="${padL - 9}" y="${(Number(y) + 3.5).toFixed(1)}" text-anchor="end" class="cost-axis-label">${esc(label)}</text>`;
  }).join('');

  // 每个月一整格都能点：早期月份柱子只有 2.5px 高，按柱子本身点根本点不到。
  // 命中区覆盖整格全高，鼠标过去就有高亮，键盘也能 Tab 进来。
  const bars = points.map((p, i) => {
    const cx = padL + slot * (i + 0.5);
    const v = vals[i];
    const yTop = yOf(v);
    const hgt = Math.max(v > 0 ? 2.5 : 0, baseY - yTop);
    const on = i === selIdx;
    const cls = `cost-bar${on ? ' is-selected' : ''}${i === lastIdx ? ' is-current' : ''}`;
    const band = on ? `<rect class="cost-sel-band" x="${(padL + slot * i + 3).toFixed(1)}" y="${(padT - 6).toFixed(1)}" width="${Math.max(4, slot - 6).toFixed(1)}" height="${(plotH + 7).toFixed(1)}" rx="7"/>` : '';
    return `<g class="${cls}" data-cost-month="${esc(p[0])}" tabindex="0" role="button" aria-pressed="${on ? 'true' : 'false'}" aria-label="${esc(p[0])} 消费 ${formatNum(v)} 元，回车查看构成">`
      + `<title>${esc(p[0])}：¥${formatNum(v)}</title>`
      + band
      + `<rect class="cost-bar-hit" x="${(padL + slot * i).toFixed(1)}" y="${(padT - 6).toFixed(1)}" width="${slot.toFixed(1)}" height="${(plotH + 7).toFixed(1)}" fill="transparent"/>`
      + `<rect class="cost-bar-fill" x="${(cx - barW / 2).toFixed(1)}" y="${yTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${hgt.toFixed(1)}" rx="3"/></g>`;
  }).join('');

  const xLabels = points.map((p, i) => {
    const cx = padL + slot * (i + 0.5);
    // 第一根柱子带上年份（跨年那根），否则「12 … 11」看不出是两年。
    const mm = String(p[0]).slice(5, 7) || String(p[0]);
    const text = i === 0 ? `${String(p[0]).slice(2, 4)}/${mm}` : mm;
    const cls = `cost-axis-label${i === lastIdx ? ' is-current' : ''}${i === selIdx ? ' is-selected' : ''}`;
    return `<text x="${cx.toFixed(1)}" y="${h - 9}" text-anchor="middle" class="${cls}">${esc(text)}</text>`;
  }).join('');

  // 金额标签跟着选中的柱子走，而不是死钉在最后一个月：点了 10 月就该看到
  // 10 月那个数，而不是继续读本月。
  const selCx = padL + slot * (selIdx + 0.5);
  const selTop = yOf(vals[selIdx]);
  const selLabel = `<text x="${Math.min(Math.max(selCx, padL + 26), w - padR - 26).toFixed(1)}" y="${Math.max(13, selTop - 8).toFixed(1)}" text-anchor="middle" class="cost-last-label">¥${formatNum(vals[selIdx])}</text>`;

  return `<svg class="cost-history-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="历史月度消费：${points.map(p => `${p[0]} ${p[1]} 元`).join('，')}。点柱子查看当月构成">
   ${grid}${bars}${xLabels}${selLabel}</svg>`;
}
// 某一自然月的构成：每个账户摊到多少、当月真的付了多少。
// 摊到多少回答「这个月的月费水平」，实付多少回答「这个月银行卡被扣了多少」——
// 年费和充值只落在实付那一列，不会被摊进 12 个月里假装成月费。
function costMonthSummary(s, mk) {
  const rows = [];
  for (const r of s.rows) {
    const amount = Number((r.byMonth && r.byMonth.get(mk)) || 0);
    const pays = (r.payList || []).filter(p => String(p.paid_at).slice(0, 7) === mk && Number(p.amount) > 0 && p.type !== 'refund');
    const cash = pays.reduce((a, p) => a + Number(p.amount) * paymentRate(p, s.rate, s.sgd), 0);
    if (amount > 0.005 || cash > 0.005) rows.push({ name: r.bill.name, amount, cash, byBill: r.byBill, est: !r.byBill, payList: pays, currency: r.currency });
  }
  rows.sort((a, b) => b.amount - a.amount || b.cash - a.cash);
  return {
    month: mk, rows,
    total: rows.reduce((a, x) => a + x.amount, 0),
    cash: rows.reduce((a, x) => a + x.cash, 0),
  };
}
function costSelectedMonth(s, history) {
  const mk = state.costMonth;
  if (mk && history.some(h => h[0] === mk)) return mk;
  return history.length ? history[history.length - 1][0] : s.month;
}
// 点柱子只换这一块的内容，不整页重渲染：整页重渲染会把滚动条拉回顶部，
// 而人正看到半截的图会被甩走。
function selectCostMonth(mk) {
  const host = document.getElementById('overview-cost-history');
  if (!host || !mk) return;
  const months = last12Months();
  if (!months.includes(mk)) return;
  state.costMonth = mk;
  // 换月份不该顺手把「购入时间轴」收起来——那是人自己展开的。
  const opened = !!host.querySelector('.cost-buy-disc[open]');
  host.innerHTML = costHistoryPanel(monthlyCostSummary((state.billing || {}).items || []));
  if (opened) {
    const disc = host.querySelector('.cost-buy-disc');
    if (disc) disc.open = true;
  }
  const again = host.querySelector(`[data-cost-month="${mk}"]`);
  if (again && again.focus) again.focus({ preventScroll: true });
}
function stepCostMonth(dir) {
  const s = monthlyCostSummary((state.billing || {}).items || []);
  const history = s.history.length ? s.history : [[s.month, s.totalCny]].filter(([, v]) => v > 0);
  const at = history.findIndex(h => h[0] === costSelectedMonth(s, history));
  if (at < 0) return;
  const next = history[Math.min(history.length - 1, Math.max(0, at + dir))];
  if (next && next[0] !== history[at][0]) selectCostMonth(next[0]);
}
function costHistoryEvents(s) {
  const events = [];
  for (const r of s.rows) {
    if (r.byBill && r.pay) {
      for (const p of r.pay.list) {
        events.push({
          name: r.bill.name, when: String(p.paid_at).slice(0, 10),
          plan: p.plan || planLabel(r.bill) || '', cycle: p.kind === 'topup' ? '充值' : p.cycle === 'yearly' ? '年付' : p.cycle === 'monthly' ? '月付' : '周期待确认',
          amount: Number(p.amount), currency: p.currency || 'CNY', billed: true,
          at: Date.parse(p.paid_at) || 0,
        });
      }
      continue;
    }
    if (!r.purchase) continue;
    const b = r.bill, start = (b.membership || {}).starts_at;
    const plan = planLabel(b) || (r.price && r.price.source) || '';
    const cycle = r.price && r.price.cycle === 'yearly' ? '年付' : r.price && r.price.cycle === 'monthly' ? '月付' : '';
    // 有 starts_at 才写到日；回推出来的只有购入月，不编一个假日子。
    const when = start ? shDay(start) : r.purchase;
    const at = start ? Date.parse(start) : Date.parse(r.purchase + '-01T00:00:00+08:00');
    events.push({ name: b.name, when, plan, cycle, at: Number.isFinite(at) ? at : 0 });
  }
  return events.sort((a, b) => a.at - b.at || a.name.localeCompare(b.name, 'zh'));
}
const costMoney = (v, cur) => `${CUR_SIGN[cur] || '¥'}${formatNum(Math.round(v * 100) / 100)}`;
function costMonthTitle(mk, nowMk) {
  const [y, m] = String(mk).split('-').map(Number);
  return mk === nowMk ? '本月' : `${y} 年 ${m} 月`;
}
// 所选月份的构成。这一块是「点柱子」的落点：柱子只告诉你花了多少，
// 这里才告诉你钱花在谁身上、其中多少是当月真被扣走的现金。
function costMonthDetail(s, det, history) {
  const isNow = det.month === s.month;
  const head = `<div class="cost-mix-head"><span class="cm-title">${esc(costMonthTitle(det.month, s.month))}构成</span><b class="num">¥${formatNum(Math.round(det.total * 100) / 100)}</b>${isNow ? '' : `<button type="button" class="cm-now" data-cost-month="${esc(s.month)}">回到本月</button>`}</div>`;
  if (!det.rows.length) {
    return `<div class="cost-mix is-empty">${head}<span class="cost-mix-note">这个月没有可计入的消费：账本里最早的账单还没有覆盖到这里。</span></div>`;
  }
  const chips = det.rows.map(r => {
    const share = det.total > 0 ? Math.round(r.amount / det.total * 100) : 0;
    return `<span class="cost-mix-chip${r.byBill ? ' is-bill' : ''}" title="${show(r.name)}：摊到本月 ¥${formatNum(Math.round(r.amount * 100) / 100)}${det.total > 0 ? `，占 ${share}%` : ''}${r.byBill ? '（按账单实付摊销）' : '（按套餐标价推算）'}">${show(r.name)}<b class="num">¥${formatNum(Math.round(r.amount * 100) / 100)}</b>${r.byBill ? '' : '<i>估</i>'}</span>`;
  }).join('');
  // 现金和摊销不是一回事：例如年费 ¥600，首月摊销 ¥50。
  // 两者差得多时把当月流水列出来，否则「这个月到底被扣了什么」永远看不到。
  const pays = det.rows.flatMap(r => r.payList.map(p => ({ name: r.name, ...p })))
    .sort((a, b) => (Date.parse(b.paid_at) || 0) - (Date.parse(a.paid_at) || 0));
  const cashLine = pays.length && Math.abs(det.cash - det.total) > 1
    ? `<div class="cost-cash-line"><span class="cc-total">当月实付 <b class="num">¥${formatNum(Math.round(det.cash * 100) / 100)}</b></span>${pays.map(p => `<span class="cc-chip">${show(p.name)}<i class="num">${costMoney(Number(p.amount), p.currency || 'CNY')}</i><em>${esc(String(p.paid_at).slice(5, 10))}</em></span>`).join('')}</div>`
    : '';
  const hint = history.length > 1 ? '点柱状图切换月份 · 标「估」的还没读到账单' : '标「估」的还没读到账单';
  return `<div class="cost-mix">${head}${chips}${cashLine}<span class="cost-mix-note">${esc(hint)}</span></div>`;
}
function costHistoryPanel(s) {
  const history = s.history.length ? s.history : [[s.month, s.totalCny]].filter(([, v]) => v > 0);
  let delta = '首月基线';
  if (history.length > 1) {
    const prev = history[history.length - 2][1], cur = history[history.length - 1][1];
    const d = prev ? ((cur - prev) / prev * 100) : 0;
    delta = `较上月 ${d > 0 ? '+' : ''}${formatNum(Math.round(d * 10) / 10)}%`;
  }
  const selected = costSelectedMonth(s, history);
  const det = costMonthSummary(s, selected);
  const events = costHistoryEvents(s);
  const sub = s.bills
    ? `${s.bills} 个账户有真实账单，按实际付款月摊销；其余按套餐标价推算`
    : '按购买时间推算：月付逐月、年付自购买月起按月摊';
  return `<div class="head-split"><div><h2>历史消费趋势</h2><p class="tiny">${sub} · 最多 12 个月</p></div><span class="cost-delta num">${history.length > 1 ? esc(delta) : `${history.length} 个月`}</span></div>
    ${history.length ? buildMonthlyCostChart(history, selected) : '<div class="chart-empty"><b>还没有消费历史</b><span>识别到套餐定价后，这里会按购买时间推算出 12 个月曲线。</span></div>'}
    ${(() => {
      // 前几个月柱子几乎贴地，不解释会被当成「漏算了」。拿账单里最早一笔月付说话：
      // 在那之前确实只有年费在摊，图上那点高度就是两家非模型会员的年费月摊。
      // 只取落在图里、且前面还有 3 个月以上的那个起点：例如某项月费能追到两年前，
      // 用它会得到 idx=-1，整句就不显示了。
      const starts = s.rows.filter(r => r.byBill && r.pay && r.pay.cycle === 'monthly').map(r => r.pay.first).sort();
      const first = starts.find(m => s.history.findIndex(x => x[0] === m) >= 3);
      if (!first) return '';
      const idx = s.history.findIndex(x => x[0] === first);
      const avg = Math.round(s.history.slice(0, idx).reduce((a, x) => a + x[1], 0) / idx);
      return `<p class="tiny cost-history-note">${first.slice(2).replace('-', '/')} 起才有月付订阅；在此之前的 ${idx} 个月平均 ¥${formatNum(avg)}/月，只有年费在按月摊。</p>`;
    })()}
    ${history.length ? costMonthDetail(s, det, history) : ''}
    ${events.length ? `<details class="disclosure cost-buy-disc"><summary>购入时间轴<span class="tiny">${events.length} 笔${events.some(e => e.billed) ? ' · 含真实账单' : ''}</span></summary><ol class="buy-timeline">${events.map(e => {
      const rel = [e.plan, e.cycle].filter(Boolean).filter(x => String(x) !== String(e.name)).join(' · ');
      const money = e.billed ? `<b class="num">${costMoney(e.amount, e.currency)}</b>` : '';
      return `<li><span class="buy-timeline-dot" aria-hidden="true"></span><time class="num" datetime="${esc(e.when)}">${esc(e.when)}</time><div><b>${show(e.name)}</b>${rel ? `<span class="tiny">${show(rel)}</span>` : ''}</div>${money}</li>`;
    }).join('')}</ol></details>` : ''}`;
}
function monthlyCostBoard(items) {
  const s = monthlyCostSummary(items);
  const monthLabel = s.month.replace('-', '年') + '月';
  const complete = s.priced === s.paid.length && s.paid.length > 0;
  const has = s.priced > 0;
  // 原币构成按「本月实际计入」的金额拆，不按套餐标价：WorkBuddy 标价 700 但
  // 账单 12-01 才生效、Devin 标价 $200 但这一期只摊到 24 天，标价直接加会虚高。
  const originOf = (cur) => s.rows.reduce((a, r) => {
    if (r.byBill) return a + (r.pay.original.get(s.month)?.get(cur) || 0);
    if ((r.currency || 'CNY') !== cur || !r.price || r.price.exempt) return a;
    return a + r.monthlyCny / paymentRate({currency:cur},s.rate,s.sgd);
  }, 0);
  const origin = [originOf('CNY'), originOf('USD'), originOf('SGD')];
  // 三个币种拼一行，用「·」而不是「+」：加号会把「新加坡元」挤到下一行只剩一个「元」。
  const originStr = [origin[0] ? `¥${formatNum(Math.round(origin[0] * 100) / 100)} 人民币` : null, origin[1] ? `$${formatNum(Math.round(origin[1] * 100) / 100)} 美元` : null, origin[2] ? `S$${formatNum(Math.round(origin[2] * 100) / 100)} 新元` : null, originOf('CLP') ? `CLP ${formatNum(Math.round(originOf('CLP')))} 智利比索` : null].filter(Boolean).join(' · ') || '—';
  // 一年砍一刀的大额支出单独点名。做成一个个 nowrap 胶囊，而不是一整串用「 · 」
  // 拼起来的字符串——否则「Example Plus ¥100」会在名字和金额之间断开，
  // 读起来像两个不同的条目。
  const cashItems = s.rows
    .filter(r => r.byBill ? (r.cycle === 'yearly' && r.cashCny > 0) : (r.price && r.price.cycle === 'yearly' && r.purchase === s.month))
    .map(r => ({ name: r.bill.name, amount: Math.round(r.cashCny * 100) / 100 }));
  // 免费 / 体验版账户：不产生月费，但要在同一张卡里点名，免得「WorkBuddy 怎么没算钱」
  // 变成每次都要重新查一遍的问题。
  // 排版上分成「标签行 + 胶囊行」：之前名称、套餐、说明全平铺在一个 flex 里，
  // 换行后「YouNavi Free OpenAI / Codex」会读成一家公司的名字，分不清哪儿断开。
  const freeAccts = (items || []).filter(b => !b.hidden && b.paying === false && b.category !== '非模型');
  const freeChips = freeAccts.slice(0, 4)
    .map(b => `<span class="cost-free-chip"><b>${show(b.name)}</b><em>${show(shortPlan(b))}</em></span>`).join('')
    + (freeAccts.length > 4 ? `<span class="cost-free-chip is-more">另 ${freeAccts.length - 4} 个</span>` : '');
  const unknownPay = (items || []).filter(b => !b.hidden && b.paying == null && b.category !== '非模型' && !s.rows.some(r => r.bill.id === b.id));
  const freeLine = (freeAccts.length || unknownPay.length)
    ? `<div class="cost-free">
    ${freeAccts.length ? `<div class="cost-free-head"><span class="cost-free-label">不计月费</span><i>额度消耗照常进趋势</i></div>
    <div class="cost-free-chips">${freeChips}</div>` : ''}
    ${unknownPay.length ? `<p class="tiny">付费状态待核验（${unknownPay.length} 个）：${show(unknownPay.slice(0, 6).map(b => b.name).join('、'))}。可以在下方手动填写月费，留空时不计入成本。</p>` : ''}
   </div>`
    : '';
  const editor = `<details class="cost-editor"><summary>录入 / 修改月费 <span>${s.priced}/${s.paid.length} 已定价</span></summary><div class="cost-editor-body">
  <div class="cost-rate-row"><label>美元换算人民币汇率 <input class="inp" type="number" min="1" max="20" step="0.01" data-cost-rate value="${s.rate}"></label><span class="tiny">仅用于汇总展示，原币种金额会一并保留</span></div>
  <div class="cost-input-list">${s.rows.concat(unknownPay.map(bill => ({bill, price:null}))).map(({ bill, price, byBill, monthlyCny }) => {
   // 有账单的账户，输入框里放「按账单摊到本月的数」，不是套餐目录价——
   // 手填年费和账单实付可能不同，优先按付款记录计算。
   const val = byBill ? Math.round(monthlyCny * 100) / 100 : (price && !price.exempt && price.amount > 0 ? Math.round((price.cycle === 'yearly' ? price.amount / 12 : price.amount) * 100) / 100 : '');
   const yearly = !!(price && !price.exempt && price.cycle === 'yearly' && price.amount > 0);
   const periodAttr = yearly ? ` data-cost-cycle="yearly" data-cost-period="${esc(String(price.amount))}"` : '';
   const sourceAttr = price && price.manual && price.source ? ` data-cost-source="${esc(price.source)}"` : '';
   return `<div class="cost-input-row"><div><b>${show(bill.name)}</b><span class="tiny">${show(byBill ? `按账单实付 · 本月摊 ¥${formatNum(Math.round(monthlyCny * 100) / 100)}` : price ? (price.exempt ? price.source : price.cycle === 'yearly' ? `${price.source} · 按月摊 ${formatNum(Math.round(price.amount / 12 * 100) / 100)}` : price.source) : '未收录定价 · 可手动补充')}</span></div><div class="cost-input-controls"><input class="inp" type="number" min="0" step="0.01" inputmode="decimal" data-cost-id="${esc(bill.id)}"${periodAttr}${sourceAttr} value="${val}" placeholder="未录入" aria-label="${show(bill.name)}月费"><select class="inp" data-cost-currency="${esc(bill.id)}" aria-label="${show(bill.name)}币种"><option value="CNY"${price?.currency !== 'USD' ? ' selected' : ''}>CNY</option><option value="USD"${price?.currency === 'USD' ? ' selected' : ''}>USD</option></select></div></div>`;
  }).join('')}</div>
  <div class="cost-editor-foot"><span class="tiny">留空 = 按套餐目录价；年付已自动折算到月。</span><button type="button" class="btn btn-sm" data-cost-save="1">保存并更新图表</button></div>
 </div></details>`;
  // 后端跑着旧代码时，界面上的数字就是旧的。它自己会发现（比较 server.py 的
  // 修改时间与进程启动时刻），这里只负责把话说明白——不然又要从「是不是缓存」查起。
  const stale = (state.costs && state.costs.server && state.costs.server.stale) ? state.costs.server : null;
  const staleLine = stale
    ? `<div class="cost-stale">后端进程启动于 ${show(String(stale.booted_at || '').slice(11, 16))}，之后 server.py 又改过（${show(String(stale.code_mtime || '').slice(0, 16))}）。界面上的数字可能还是旧值，重启服务后生效。</div>`
    : '';
  // 左卡原来只有四行字，被右栏那张 12 个月的图拉成同高，中间空出近 170px。
  // 补两块真信息把它填满：上月对比（差多少钱）和近 12 个月概况（总共多少、平均多少、最高哪个月）。
  const hist = s.history || [];
  const monthTag = mk => `${Number(String(mk).slice(5, 7))} 月`;
  const prevPt = hist.length > 1 ? hist[hist.length - 2] : null;
  const curPt = hist.length ? hist[hist.length - 1] : null;
  const diff = prevPt && curPt ? curPt[1] - prevPt[1] : 0;
  const barMax = Math.max(...hist.map(x => x[1]), 1);
  const compare = (prevPt && curPt && prevPt[1] > 0) ? `<div class="cost-compare">
     <div class="cc-head"><span>上月对比</span><b class="num ${diff < 0 ? 'is-down' : ''}">${diff > 0 ? '+' : diff < 0 ? '−' : '±'}¥${formatNum(Math.abs(Math.round(diff * 100) / 100))}</b></div>
     <div class="cc-row"><span>${esc(monthTag(prevPt[0]))}</span><i><b style="width:${(prevPt[1] / barMax * 100).toFixed(1)}%"></b></i><em class="num">¥${formatNum(prevPt[1])}</em></div>
     <div class="cc-row is-current"><span>${esc(monthTag(curPt[0]))}</span><i><b style="width:${(curPt[1] / barMax * 100).toFixed(1)}%"></b></i><em class="num">¥${formatNum(curPt[1])}</em></div>
    </div>` : '';
  const histSum = hist.reduce((a, x) => a + x[1], 0);
  const histAvg = hist.length ? histSum / hist.length : 0;
  const peakPt = hist.reduce((a, x) => (x[1] > a[1] ? x : a), hist[0] || [s.month, 0]);
  const stats = hist.length > 1 ? `<div class="cost-stats">
     <div><span>近 ${hist.length} 个月</span><b class="num">¥${formatNum(Math.round(histSum))}</b></div>
     <div><span>月均</span><b class="num">¥${formatNum(Math.round(histAvg))}</b></div>
     <div><span>最高</span><p><b class="num">¥${formatNum(Math.round(peakPt[1]))}</b><em>${esc(monthTag(peakPt[0]))}</em></p></div>
    </div>` : '';
  return `<section class="card cost-board" id="overview-spend">
  <div class="section-kicker">01 / MONTHLY SPEND</div>
  <div class="cost-layout">
   <div class="cost-total-panel"><div class="head-split"><span class="cost-label">${esc(monthLabel)} · 月度总消费</span>${pill(complete ? '已完整定价' : `${s.priced}/${s.paid.length} 已定价`, complete ? 'pill-green' : 'pill-amber')}</div>
    <div class="cost-total num">${has ? `¥${formatNum(s.totalCny)}` : '—'}</div>
    ${has ? `<div class="cost-origin">
     <div class="cost-origin-row"><span>原币构成</span><b>${esc(originStr)}</b></div>
     <div class="cost-origin-row"><span>汇率</span><b>1 USD = ${s.rate} CNY<i class="cost-rate-hint">可在下方修改</i></b></div>
     ${cashItems.length ? `<div class="cost-origin-row"><span>本月购入年费</span><b class="cost-cash-note">${cashItems.map(x => `<span class="cost-cash-chip">${show(x.name)}<i>¥${formatNum(x.amount)}</i></span>`).join('')}</b></div>` : ''}
    </div>` : `<p class="cost-origin-empty">账本里的套餐还没有可识别的定价。</p>`}
    ${compare}
    ${stats}
    <div class="cost-total-foot"><span>年付已按月摊 · ${s.priced}/${s.paid.length} 个付费账户计入</span></div>
    ${freeLine}
    ${staleLine}
   </div>
   <div class="cost-history-panel" id="overview-cost-history">${costHistoryPanel(s)}</div>
  </div>
  ${editor}
 </section>`;
}
// 这里只列「还在用、且余额有意义」的账户。Google Gemini 已不再放进来：
// 它的网页用量长期是 100%（重置即回满），画在图上是一条没有信息量的直线，
// 还会和真正在下降的 Antigravity 周池混在一起看。它的账本记录仍然保留（hidden）。
// 迷你趋势图：单调查分插值（Fritsch–Carlson）。原来的通用 Catmull-Rom 会在采样点
// 之间过冲，画出一个数据里没有的「鼓包」——余额明明是平的，看着像先冲高又回落。
function monotonePath(coords) {
 const n = coords.length;
 if (n < 2) return '';
 const dx = [], slope = [];
 for (let i = 0; i < n - 1; i++) { dx[i] = coords[i + 1][0] - coords[i][0] || 1e-6; slope[i] = (coords[i + 1][1] - coords[i][1]) / dx[i]; }
 const tan = [slope[0]];
 for (let i = 1; i < n - 1; i++) {
  if (slope[i - 1] * slope[i] <= 0) { tan[i] = 0; continue; }
  const w1 = 2 * dx[i] + dx[i - 1], w2 = dx[i] + 2 * dx[i - 1];
  tan[i] = (w1 + w2) / (w1 / slope[i - 1] + w2 / slope[i]);
 }
 tan[n - 1] = slope[n - 2];
 let d = `M ${coords[0][0].toFixed(1)} ${coords[0][1].toFixed(1)}`;
 for (let i = 0; i < n - 1; i++) {
  const [x1, y1] = coords[i], [x2, y2] = coords[i + 1], h = dx[i];
  d += ` C ${(x1 + h / 3).toFixed(1)} ${(y1 + tan[i] * h / 3).toFixed(1)}, ${(x2 - h / 3).toFixed(1)} ${(y2 - tan[i + 1] * h / 3).toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
 }
 return d;
}
// 迷你趋势图 = 一张带刻度的正经小图：横向网格线、左侧纵轴数值、底部时间轴、
// 日均速率。原来的纯 sparkline 只能看出「涨还是跌」，看不出「这一刻到底是多少」。
// 两条硬约束：
//  1. 纵向至少留 10% 的值域——4% 的波动被拉成满屏暴跌，图就在骗人；
//     有了刻度之后可以放宽到 10%，因为刻度本身就写着「这一段只动了多少」。
//  2. 纵轴刻度取本窗口的实测最高/中位/最低，不做四舍五入的「漂亮刻度」，
//     因为余额本来就不是整数，刻度一旦取整，读数就对不上曲线。
// 画布按 preserveAspectRatio="none" 横向拉伸，所以文字全部放在 HTML 层、
// 只有线和面进 SVG——SVG 里的字会被拉变形，圆点会被压成椭圆。
function tickText(v,unit){
 const a=Math.abs(Number(v));
 const digits=a>=1000?0:a>=10?1:2;
 const s=Number(v).toLocaleString('zh-Hans',{maximumFractionDigits:digits});
 return unit==='%'?`${s}%`:s;
}
function seriesWithLive(points,live,unit,asOf){
 const rows=(points||[]).filter(p=>Array.isArray(p)&&Number.isFinite(Number(p[1]))).map(p=>[p[0],Number(p[1])]);
 const liveV=Number(live);
 if(!Number.isFinite(liveV)) return {points:rows,broke:false};
 const u=String(unit||'');
 const isPct=u==='%'||/百分/.test(u);
 const last=rows[rows.length-1];
 const stamp=asOf||(last&&last[0])||'';
 if(!last) return {points:[[stamp,liveV]],broke:false};
 if(last[1]===liveV) return {points:rows,broke:false};
 // 百分比向上跳超过 5 点 = 周窗口回满，不能把旧周的 9 连到新周的 99.9。
 const jumped=isPct?liveV>last[1]+5:(last[1]>0&&liveV>last[1]*1.25);
 if(jumped) return {points:[[stamp,liveV]],broke:true};
 const lastMs=Date.parse(last[0]), liveMs=Date.parse(asOf);
 if(Number.isFinite(liveMs)&&Number.isFinite(lastMs)&&liveMs>lastMs&&liveV!==last[1])
  return {points:rows.concat([[stamp,liveV]]),broke:false};
 return {points:rows,broke:false};
}
function fmtChartTime(iso){
 const d=new Date(iso);
 if(Number.isNaN(+d)){
  const s=String(iso||'');
  return s.length>=16?`${s.slice(5,10)} ${s.slice(11,16)}`:s;
 }
 const parts=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(d);
 const g=tp=>parts.find(p=>p.type===tp)?.value||'';
 return `${g('month')}-${g('day')} ${g('hour')}:${g('minute')}`;
}
function quotaChart(points,id,unit){
 const rows=(points||[]).filter(p=>Array.isArray(p)&&Number.isFinite(Number(p[1])));
 const vals=rows.map(p=>Number(p[1]));
 if(!vals.length) return '';
 const w=320,h=64,padX=6,padTop=9,padBot=9;
 const u=unit==='%'?'%':String(unit||'');
 if(vals.length===1){
  const v=vals[0];
  const isPct=u==='%'||/百分/.test(u);
  const pad=isPct?10:Math.max(Math.abs(v)*0.1,1);
  const lo=isPct?Math.max(0,v-pad):v-pad;
  const hi=isPct?Math.min(100,v+pad):v+pad;
  const yOf=val=>padTop+(1-(val-lo)/Math.max(hi-lo,1e-6))*(h-padTop-padBot);
  const x=w-padX,y=yOf(v);
  const pct=val=>`${(val*100).toFixed(2)}%`;
  // 值贴着上界时 hi 和 v 会落在同一个像素上（剩余 99% / 100% 叠字）。
  // 真实值优先保留，其余按 12px 最小间距去重——宁可少一条刻度，也不要一团墨。
  const cand=[{v:v,y},{v:hi,y:yOf(hi)},{v:lo,y:yOf(lo)}];
  const ticks=cand.filter((tk,i)=>cand.findIndex(o=>Math.abs(o.y-tk.y)<12)===i).sort((a,b)=>a.y-b.y);
  const payload={u,t:rows.map(r=>fmtChartTime(r[0])),v:[formatNum(v)],x:[pct(x/w)],y:[pct(y/h)]};
  return `<div class="qchart" data-spark="${esc(JSON.stringify(payload))}">
  <div class="qchart-y">${ticks.map(tk=>`<span style="top:${pct(tk.y/h)}">${esc(tickText(tk.v,u))}</span>`).join('')}</div>
  <div class="qchart-plot">
   <svg class="quota-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">${ticks.map(tk=>`<line class="qchart-grid" x1="0" y1="${tk.y.toFixed(1)}" x2="${w}" y2="${tk.y.toFixed(1)}"/>`).join('')}</svg>
   <i class="spark-guide"></i><i class="spark-dot"></i>
   <i class="quota-end" style="left:${pct(x/w)};top:${pct(y/h)}"></i>
  </div>
  <div class="qchart-x"><span>${esc(fmtChartTime(rows[0][0]))}</span><span class="qchart-n">当前值</span><span>${esc(fmtChartTime(rows[0][0]))}</span></div>
 </div>`;
 }
 const min=Math.min(...vals),max=Math.max(...vals);
 const peak=Math.max(Math.abs(min),Math.abs(max),1);
 const span=Math.max(max-min,peak*.1,1e-6);
 const midValue=(min+max)/2,lo=midValue-span/2,hi=midValue+span/2;
 const yOf=v=>padTop+(1-(v-lo)/(hi-lo))*(h-padTop-padBot);
 const step=(w-padX*2)/(vals.length-1);
 const coords=vals.map((v,i)=>[padX+i*step,yOf(v)]);
 const d=monotonePath(coords);
 const last=coords[coords.length-1];
 const pct=v=>`${(v*100).toFixed(2)}%`;
 // 三条线挤在一起时（波动本来就只有 1%）标签会叠字，按间距逐级减到两条、一条。
 const yMax=yOf(max),yMin=yOf(min),gap=yMin-yMax;
 const ticks=gap<1e-6?[{v:max,y:yMax}]
  :gap>=26?[{v:max,y:yMax},{v:midValue,y:yOf(midValue)},{v:min,y:yMin}]
  :gap>=11?[{v:max,y:yMax},{v:min,y:yMin}]
  :[{v:max,y:yMax}];
 const fmtT=fmtChartTime;
 const payload={u,t:rows.map(r=>fmtT(r[0])),v:rows.map(r=>formatNum(Number(r[1]))),x:coords.map(c=>pct(c[0]/w)),y:coords.map(c=>pct(c[1]/h))};
 return `<div class="qchart" data-spark="${esc(JSON.stringify(payload))}">
  <div class="qchart-y">${ticks.map(t=>`<span style="top:${pct(t.y/h)}">${esc(tickText(t.v,u))}</span>`).join('')}</div>
  <div class="qchart-plot">
   <svg class="quota-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">${ticks.map(t=>`<line class="qchart-grid" x1="0" y1="${t.y.toFixed(1)}" x2="${w}" y2="${t.y.toFixed(1)}"/>`).join('')}<path d="${d}" class="quota-line"/></svg>
   <i class="spark-guide"></i><i class="spark-dot"></i>
   <i class="quota-end" style="left:${pct(last[0]/w)};top:${pct(last[1]/h)}"></i>
  </div>
  <div class="qchart-x"><span>${esc(fmtT(rows[0][0]))}</span><span class="qchart-n">${rows.length} 点</span><span>${esc(fmtT(rows[rows.length-1][0]))}</span></div>
 </div>`;
}
// 悬停读数：指针在图上移动时，把卡片底部的「日均速率」临时换成该时刻的真实值。
// 用事件委托 —— 每次 render 都会重建 DOM，逐卡绑监听必然会漏。
let liveSpark=null;
function sparkRestore(){
 if(!liveSpark) return;
 if(!liveSpark.isConnected){liveSpark=null;return;}
 const out=liveSpark.parentElement&&liveSpark.parentElement.querySelector('[data-spark-readout]');
 if(out&&out.dataset.restore!=null){out.textContent=out.dataset.restore;delete out.dataset.restore;}
 liveSpark.classList.remove('is-live');
 liveSpark=null;
}
function sparkTrack(e){
 const wrap=e.target&&e.target.closest?e.target.closest('.qchart'):null;
 if(!wrap){sparkRestore();return;}
 const rect=wrap.getBoundingClientRect();
 if(!rect.width) return;
 if(!wrap.__spark){try{wrap.__spark=JSON.parse(wrap.dataset.spark||'{}');}catch{wrap.__spark={};}}
 const data=wrap.__spark;
 if(!data.t||data.t.length<2) return;
 const frac=Math.min(1,Math.max(0,(e.clientX-rect.left)/rect.width));
 const idx=Math.round(frac*(data.t.length-1));
 if(liveSpark&&liveSpark!==wrap) sparkRestore();
 liveSpark=wrap;
 const guide=wrap.querySelector('.spark-guide'),dot=wrap.querySelector('.spark-dot');
 guide.style.left=data.x[idx];dot.style.left=data.x[idx];dot.style.top=data.y[idx];
 wrap.classList.add('is-live');
 const out=wrap.parentElement&&wrap.parentElement.querySelector('[data-spark-readout]');
 if(out){
  if(out.dataset.restore==null) out.dataset.restore=out.textContent;
  out.textContent=`${data.t[idx]} · ${data.v[idx]}${data.u==='%'?'%':` ${data.u}`}`;
 }
}
document.addEventListener('pointermove',sparkTrack,{passive:true});
document.addEventListener('pointerdown',sparkTrack,{passive:true});
// pointerleave 不冒泡，挂在 document 上再捕获会随每个后代元素反复触发；
// 用 document 的 mouseleave（指针整页离开）+ blur 复位就够。
document.addEventListener('mouseleave',sparkRestore);
window.addEventListener('blur',sparkRestore);

// ── 手动采集 ────────────────────────────────────────────────────────────────
// 定时采集在每天固定时刻跑一次，白天用掉的额度得等到下一轮才反映。
// 这个按钮直接起一轮：真实打开浏览器/App 读一遍，约 4 分钟，结束后自动重读账本。
// 它做的事和定时任务完全一样（同一支 run_daily.sh），不存在「页面自己编数字」的路径。
const COLLECT={running:false,startedAt:0,ok:null,doneAt:0,error:''};
let collectPoll=null,collectClock=null;

function collectElapsed(){
 const s=Math.max(0,Math.floor((Date.now()-COLLECT.startedAt)/1000));
 return `${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`;
}

function collectButton(){
 if(COLLECT.running)
  return `<button class="btn-collect is-busy" data-collect disabled><i class="bc-spin" aria-hidden="true"></i><span>采集中</span><em class="bc-clock" data-collect-clock>${collectElapsed()}</em></button>`;
 if(COLLECT.ok===true&&Date.now()-COLLECT.doneAt<6000)
  return `<button class="btn-collect is-done" data-collect><svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true"><path d="M3 8.4l3.2 3.2L13 4.8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg><span>已更新</span></button>`;
 if(COLLECT.error)
  return `<button class="btn-collect is-error" data-collect title="${esc(COLLECT.error)}"><svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true"><path d="M8 4.1v4.5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><circle cx="8" cy="11.4" r="1" fill="currentColor"/></svg><span>采集失败 · 重试</span></button>`;
 return `<button class="btn-collect" data-collect><svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true"><path d="M13 8a5 5 0 1 1-1.6-3.7M13 2.6V5.4h-2.8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg><span>立即采集</span></button>`;
}

function collectRepaint(){
 // 按钮和标题下面那行「额度数据 X 分钟前更新」是同一个状态的两种说法：
 // 采集一开始按钮转圈、那行也同步改成「正在采集」，结束后一起收回。
 const slot=document.querySelector('[data-collect]');
 if(slot){
  const holder=document.createElement('span');
  holder.innerHTML=collectButton();
  slot.replaceWith(holder.firstElementChild);
 }
 const fresh=document.querySelector('[data-fresh]');
 if(fresh){
  const holder=document.createElement('span');
  holder.innerHTML=freshnessLine();
  fresh.replaceWith(holder.firstElementChild);
 }
}

async function collectStart(){
 if(COLLECT.running) return;
 COLLECT.running=true;COLLECT.ok=null;COLLECT.error='';COLLECT.startedAt=Date.now();
 collectRepaint();
 startCollectClock();
 try{
  const res=await fetch('/api/collect',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  const data=await res.json().catch(()=>({}));
  // 已经在跑也算成功进入采集态：接着轮询那一个，不要另起一个进程去抢账本。
  if(!data.started&&data.reason!=='already running') throw new Error(data.reason||`HTTP ${res.status}`);
  collectPollStatus();
 }catch(err){
  clearInterval(collectClock);
  COLLECT.running=false;COLLECT.error=String(err&&err.message||err);COLLECT.doneAt=Date.now();
  collectRepaint();
 }
}

function startCollectClock(){
 // 秒表只在「采集中」这一屏有意义：一轮四分钟，没有进度条至少要让人看见它在走。
 clearInterval(collectClock);
 collectClock=setInterval(()=>{
  const el=document.querySelector('[data-collect-clock]');
  if(!el){clearInterval(collectClock);return;}
  el.textContent=collectElapsed();
 },1000);
}

// 刷新页面时后台可能正跑着一轮——按钮要接着显示「采集中」并继续轮询，
// 否则用户会对着一个「立即采集」的按钮点下去，然后等一个已经在跑的进程。
async function collectResume(){
 if(COLLECT.running) return;
 try{
  const s=await fetch('/api/collect/status').then(r=>r.json());
  if(!s||!s.running) return;
  COLLECT.running=true;
  COLLECT.startedAt=s.started_at?Date.parse(s.started_at)||Date.now():Date.now();
  startCollectClock();collectRepaint();collectPollStatus();
 }catch(_){/* 状态接口不通就先不管，点按钮时会自己报错 */}
}

function collectPollStatus(){
 clearTimeout(collectPoll);
 collectPoll=setTimeout(async()=>{
  let s=null;
  try{ s=await fetch('/api/collect/status').then(r=>r.json()); }catch(_){}
  if(!s){ collectPollStatus(); return; }          // 服务抖一下不算失败，继续问
  if(s.running){ collectPollStatus(); return; }
  clearInterval(collectClock);
  COLLECT.running=false;
  COLLECT.ok=s.ok!==false;
  COLLECT.error=COLLECT.ok?'':collectFailure(s);
  COLLECT.doneAt=Date.now();
  collectRepaint();
  // 采完立刻重读账本，别等那 5 分钟的静默刷新。
  if(COLLECT.ok&&typeof softRefresh==='function') softRefresh();
  // 成功是「过一会儿就忘」的状态，6 秒后收回按钮；失败不是——它得留在那儿，
  // 直到人看见并决定重试，否则一次失败就这样悄悄消失在黑暗里。
  if(COLLECT.ok)
   setTimeout(()=>{ COLLECT.ok=null;COLLECT.doneAt=0; collectRepaint(); },6000);
 },2200);
}

// 失败时按钮会静止在「采集失败 · 重试」上，鼠标悬停要能说清到底哪一步崩了。
// 服务端把日志尾巴一起返回了，取最后一行有内容的即可——比「看采集日志」这种
// 指向不存在页面的提示有用得多。
function collectFailure(s){
 const tail=String((s&&s.tail)||'').trim();
 const last=tail.split('\n').map(t=>t.trim()).filter(Boolean).pop();
 return last||'采集没有正常结束';
}

document.addEventListener('click',ev=>{
 const btn=ev.target&&ev.target.closest?ev.target.closest('[data-collect]'):null;
 if(btn){ ev.preventDefault(); collectStart(); return; }
 const row=ev.target&&ev.target.closest?ev.target.closest('[data-bench-toggle]'):null;
 if(!row) return;
 if(ev.target.closest('a,button')) return;
 const open=row.classList.toggle('is-open');
 row.setAttribute('aria-expanded', open?'true':'false');
 const detail=row.nextElementSibling;
 if(detail&&detail.classList.contains('bench-detail')) detail.hidden=!open;
});

function quotaCycleLabel(name, extraText){
 const s=`${name||''} ${extraText||''}`;
 if(/5\s*小时|5h/i.test(s)) return '5h 额度';
 if(/每日|每天|日额度|天额度|daily|24\s*h|1\s*day/i.test(s)) return '日额度';
 if(/每周|周额度|周池|周用量|weekly|7\s*day/i.test(s)) return '周额度';
 if(/每月|月额度|本月|月度|30\s*天|monthly/i.test(s)) return '月额度';
 if(/流量/.test(s)) return '套餐流量';
 if(/套餐积分/.test(s)) return '套餐积分';
 return '';
}

// 旧版即梦只写了订阅池。用其有效期补足缺失的订阅批次，会员日期独立展示。
function quotaBatches(b) {
 const rows=Array.isArray(b.credit_batches)?b.credit_batches:[];
 if(b.id!=='jimeng-vip') return rows;
 const pool=b.subscription_quota;
 const active=rows.filter(q=>q.value>0 && Date.parse(q.expires_at)>Date.now());
 if(!pool || !Number.isFinite(pool.remaining) || pool.remaining<=0 || !(Date.parse(pool.until)>Date.now()) ||
    active.some(q=>q.bucket==='订阅积分') || !(active.reduce((sum,q)=>sum+Number(q.value),0)+pool.remaining<=Number(b.balance?.value))) return active;
 return [...active,{bucket:'订阅积分',value:pool.remaining,expires_at:pool.until}];
}
function quotaDeadline(b){
 // 排序与卡片上的到期行：只认余额/额度窗口，不把会员续费日当成额度到期。
 // 即梦看仍有剩余的积分批次到期，不看更远的会员日；LibTV 看有剩余且有日期的桶；
 // Grok 看周窗口重置，不看套餐计划结束日。
 let best=null;
 const consider=(at,iso,precise,kind,label,hint,cycle)=>{
  if(!Number.isFinite(at)) return;
  if(!best||at<best.at) best={at,iso,precise:!!precise,kind,label,hint:hint||'',cycle:cycle||''};
 };
 // 积分可能分好几批到期：卡片上写「积分到期 12-03」时，上面的总额还停在
 // 6,000，读起来就是「这 6,000 明天全没了」。这里记住最近一批的量与合计，
 // 好把标签改成「首批」并注明 50 / 6,000。
 let batchCount=0,batchTotal=0,batchFirstAt=Infinity,batchFirstVal=0,batchFirstReset=false;
 for(const q of quotaBatches(b)){
  if(!(Number(q.value)>0)) continue;
  // 重置时刻优先：LibTV 的桶写着「随会员到期」，但真正会动的是页面那句
  // 「2026/12/02 08:00 重置」。只看到期日的话，这张卡永远显示「无到期日」。
  const raw=String(q.reset_label||'');
  const dl=deadlineFromText(raw)||deadlineFromText(q.expires_at)||deadlineFromText(q.expires_label);
  const iso=(dl&&dl.iso)||(q.expires_at?String(q.expires_at).slice(0,10):parseLooseDate(q.expires_label||''));
  if(!iso) continue;
  const at=(dl&&dl.at)||Date.parse(iso+'T23:59:59+08:00');
  batchCount++;
  batchTotal+=Number(q.value);
  if(at<batchFirstAt){ batchFirstAt=at; batchFirstVal=Number(q.value); batchFirstReset=/重置/.test(raw); }
  const label=(dl&&dl.precise)?`${shortIsoDay(dl.iso||iso)} ${shClock(dl.at)} 北京`:shortIsoDay(iso);
  // 「到期」两个字太重：即梦的会员是 2028-05-01 到期，这里说的是最早一批积分
  // 什么时候烧完。两者挤在同一个标签上，读起来就像会员到期日错了。
  const unitNow=String(((b.balance||{}).unit)||'');
  const cyc=quotaCycleLabel(q.bucket||q.name, raw);
  const kind=/重置/.test(raw)?(cyc?`${cyc}重置`:'额度重置'):(/积分/.test(unitNow)?'积分到期':'额度到期');
  consider(at,iso,dl&&dl.precise,kind,label,'',cyc);
 }
 // 记住批次是不是最终答案：后面桶和窗口的重置可能更早，那就不该按批次写「首批」。
 const bestFromBatch=best;
 for(const q of (b.credit_buckets||[])){
  if(!(Number(q.value)>0)) continue;
  const raw=String(q.reset_label||q.expires_label||'');
  const dl=deadlineFromText(q.reset_label)||deadlineFromText(q.expires_at)||deadlineFromText(raw);
  const iso=(dl&&dl.iso)||(q.expires_at?String(q.expires_at).slice(0,10):parseLooseDate(raw));
  if(!iso) continue;
  const at=(dl&&dl.at)||Date.parse(iso+'T23:59:59+08:00');
  const cyc=quotaCycleLabel(q.name, raw);
  const kind=/重置/.test(raw)?(cyc?`${cyc}重置`:'重置'):(cyc?`${cyc}到期`:'到期');
  const label=(dl&&dl.precise)?`${shortIsoDay(dl.iso||iso)} ${shClock(dl.at)} 北京`:shortIsoDay(iso);
  const den=Number(q.denominator);
  // 桶明细是上一轮读到的，余额是这一轮读到的：桶里的数比总余额还大就是过期了
  //（LibTV 的桶停在 4,000，而这一轮余额已经只剩 3,300）。这种时候留着提示
  // 只会让人怀疑主数字，不如不显示，等下一轮真的读到桶再说。
  const balNow=Number((b.balance||{}).value);
  const staleBucket=Number.isFinite(balNow)&&Number(q.value)>balNow+1;
  const hint=staleBucket?'':`${formatNum(q.value)}${Number.isFinite(den)&&den>0?` / ${formatNum(den)}`:''}`;
  consider(at,iso,dl&&dl.precise,kind,label,hint,cyc);
 }
 const win=usageResetDeadline(b);
 if(win){
  const label=win.precise?`${String(win.iso).slice(5)} ${win.clock||shClock(win.at)} 北京`:String(win.iso).slice(5);
  const cyc=quotaCycleLabel(win.name, `${win.resetLabel||''} ${b.expiry_title||''}`);
  const kind=cyc?`${cyc}重置`:'重置';
  consider(win.at,win.iso,win.precise,kind,label,'',cyc);
 }
 if(best&&best===bestFromBatch&&batchCount>1){
  best.kind=batchFirstReset?'首批积分重置':'首批积分到期';
  if(!best.cycle) best.cycle='批次积分';
  // 分母用已核验总额（就是卡片上那个大数字），批次数相加只是兜底：
  // 批次是上一轮读到的，总额是这一轮读到的，两边不一致时以总额为准，
  // 否则卡片会写成「527 / 2,527」，而上面明明写着 1,800.25。
  const capNow=Number((b.balance||{}).value);
  best.hint=`${formatNum(batchFirstVal)} / ${formatNum(Number.isFinite(capNow)&&capNow>=batchFirstVal?capNow:batchTotal)}`;
 }
 return best;
}
// 分批明细：卡片上把每一批的量和日期排出来。只有一批时不画——
// 一行「12-03 6,000」和上面的总额重复，纯噪声。
function quotaBatchStrip(b){
 const qs=(b.credit_batches||[]).filter(q=>Number(q.value)>0);
 if(qs.length<2) return '';
 const items=qs.map(q=>{
  const raw=String(q.reset_label||q.expires_label||'');
  const iso=q.expires_at?String(q.expires_at).slice(0,10):parseLooseDate(raw);
  if(!iso) return null;
  return {iso,days:daysUntil(iso),value:Number(q.value),reset:/重置/.test(raw)};
 }).filter(Boolean);
 if(items.length<2) return '';
 // 同一天到期的多批合成一格：WorkBuddy 在 01-01 有两批 20,000 + 30,000，
 // 排成两格只会让人以为日期不同；合成「50,000 01-01」才是那天会没掉的量。
 const groups=[];
 for(const x of items.slice().sort((a,c)=>a.iso.localeCompare(c.iso))){
  const hit=groups.find(g=>g.iso===x.iso);
  if(hit){ hit.value+=x.value; hit.reset=hit.reset&&x.reset; }
  else groups.push({...x});
 }
 if(groups.length<2) return '';
 const unit=String((b.balance||{}).unit||'积分');
 return `<div class="quota-batches"><span class="qb-label">分批</span>${groups.map(x=>{
  const when=x.days==null?x.iso.slice(5):x.days<=0?'今天':x.days===1?'明天':x.days<=7?`${x.days} 天后`:`${x.iso.slice(5)}`;
  return `<span class="qb-item${x.days!=null&&x.days<=7?' is-soon':''}" title="${formatNum(x.value)} ${esc(unit)} · ${esc(x.iso)} ${x.reset?'重置':'到期'}"><b class="num">${formatNum(x.value)}</b><i>${esc(when)}</i></span>`;
 }).join('')}</div>`;
}
function domainQuotaBoard(items){
 const series=new Map(((state.spend||{}).series||[]).map(s=>[s.id,s]));
 // 额度趋势跟着「用量」走，不跟「付没付钱」走。原来只收 paying===true，结果
 // WorkBuddy 这种主力账户（体验版、不产生月费）在额度趋势里彻底消失——
 // 月费是 0，但积分是实打实在掉的，那才是要盯的曲线。
 const tracked=(items||[]).filter(b=>!b.hidden&&(b.paying===true||(b.balance&&b.balance.status==='已核验'&&Number(b.balance.value)!==0)));
 const paid=new Map(tracked.map(b=>[b.id,b]));
 const win=(state.spend||{}).window||{};
 // 不再按领域切块，也不再照一份写死的账户名单取——名单会把「谁在用哪些产品」
 // 钉进代码里，换个账本就整页空白。有余额在掉、或付了钱的都在榜上，再按到期排序。
 const bills=Array.from(paid.values());
 // 排序也认「已经过去的重置时间」不算截止：否则一个昨天的桶会把整张榜顶住。
 const soonest=x=>{const d=quotaDeadline(x); return d&&Number.isFinite(d.at)&&d.at>=Date.now()-3600e3?d:null;};
 bills.sort((a,c)=>{
  const da=soonest(a), dc=soonest(c);
  if(da&&dc) return da.at-dc.at||a.name.localeCompare(c.name,'zh');
  if(da) return -1;
  if(dc) return 1;
  return a.name.localeCompare(c.name,'zh');
 });
 return `<section class="card quota-board" id="overview-quota"><div class="section-kicker">02 / QUOTA</div><div class="head-split"><div><h2>不同产品的额度与积分趋势</h2><p class="tiny">每个产品独立绘制，跨平台积分与百分比绝不混加 · 按余额到期或重置时间排列 · 纵轴是本窗口的实测区间</p></div><div class="quota-meta"><span class="tiny">${win.hours?`近 ${win.hours} 小时 · ${(state.spend||{}).runs||0} 轮${(state.spend||{}).example?'示例采集':'真实采集'}`:'等待历史采集'}</span>${collectButton()}</div></div>
 <div class="quota-product-grid">${bills.map(b=>{
  const s=series.get(b.id),pts=s?.points||[],a=b.balance||{};
  // 当前数字以已核验账本为准。周窗口一重置，spend 曲线的最后一点还停在旧周期
  //（Grok 21:32 的 9%），若优先用它，总览会在重置后仍显示已作废的额度。
  const live=a.status==='已核验'?Number(a.value):NaN;
  const current=Number.isFinite(live)?live:(pts.length?Number(pts[pts.length-1][1]):null);
  const unit=unitText(s?.unit||a.unit),delta=Number(s?.delta||0);
  // 副标题别再重复产品名（「Devin Max / Devin Max」）；只在套餐名或厂商真的不同时才写。
  const sub=[planLabel(b),b.vendor].filter(Boolean).find(x=>String(x)!==String(b.name))||'';
  // 一个账户可能有多个周池（Antigravity：Gemini 池 + 第三方模型池分开计数）。
  // 主数字只取其中一个，另一个池见底时就会被盖住——「还剩 25%」听着还有余量，
  // 实际上第三方模型已经一点不剩。用周池口径统一判断，见底就明说，不做账户特判。
  const drained=(b.usage_windows||[]).filter(w=>/每周/.test(String(w.name))&&Number(w.used_percent)>=99.5);
  const drainedTag=drained.length&&Number(current)>0.5
   ?`<em class="quota-share is-alert" title="${esc(drained.map(w=>`${w.name}已用 ${formatNum(Number(w.used_percent))}%${w.reset_label?`，${w.reset_label} 重置`:''}`).join('；'))}">${esc(String(drained[0].name).replace('每周池',''))}池已用尽</em>`
   :'';
  // 免费账户也画，但得标明「不计月费」——否则「额度在掉」和「每月花多少」会被读成两件事。
  const freeTag=b.paying===true?'':(b.paying==null
   ?'<em class="quota-share is-free" title="还没读到套餐页：既不算月费，也不当成免费账户">付费待核验</em>'
   :'<em class="quota-share is-free" title="免费 / 体验版账户：不产生月费，但额度消耗属实，仍计入趋势">不计月费</em>');
  const liveAt=a.as_of||a.verified_at||b.as_of||b.verified_at||'';
  const liveSeries=seriesWithLive(pts,current,unit,liveAt);
  const chartPts=liveSeries.points;
  const broke=!!liveSeries.broke;
  const canRate=!broke&&s&&(s.comparable===true||(s.comparable==null&&Number.isFinite(Number(s.per_day))&&Number(s.hours)>0));
  const perDay=canRate?Math.round(Number(s.per_day)*10)/10:NaN;
  const isPct=unit==='%';
  // 只有一个点画不出趋势，只会画出一条横线和两个撞在一起的刻度
  //（Antigravity 99% 时纵轴 "100%" 和 "99%" 直接叠成一团墨）。
  // 与其画一张看不出东西的图，不如老实说「还差一次读数」。
  const drawable=chartPts.length>=2&&new Set(chartPts.map(p=>String(p[0]))).size>=2;
  const noHistory=drawable?'':`<div class="quota-no-history">${(()=>{
   if(isPct&&((s&&s.jumps>0)||broke)) return '新周期刚开始，等下一轮采集再画曲线';
   if(chartPts.length<2) return '只采集到 1 次读数，下一轮才有趋势';
   return '读数跳变过大，曲线从下一轮重新起算';
  })()}</div>`;
  const rate=Number.isFinite(perDay)
   ?`≈ ${perDay>0?'+':''}${formatNum(perDay)}${isPct?'':' '}${show(unit)}<span class="qrate-unit">/天</span>`
   : ((broke||(s&&s.jumps>0&&s.comparable===false))
      ? (isPct?'新周期（上一窗口已重置）':'读数跳变过大，暂不计算速率')
      : '速率待定（样本不足）');
  const showDelta=canRate;
  const due=quotaDeadline(b);
  // 过去的时刻不能当「即将到期」写。LibTV 那个桶的重置时间是上一轮读到的，
  // 现在已经过去了十几个小时，卡片还在说「重置 08:00」——看上去就是「没刷新」。
  // 已经过去就明说「已重置」，并把它的排序权降到「无到期日」那一档。
  const duePast=!!due&&Number.isFinite(due.at)&&due.at<Date.now()-3600e3;
  const dueLine=due
   ?`<div class="quota-due${duePast?' is-past':''}"><span>${esc(duePast?'已重置':due.kind)}</span><time class="num">${esc(due.label)}</time>${shEta(due.at)?`<em class="tiny">${esc(shEta(due.at))}</em>`:''}${due.hint?`<i class="num">${esc(due.hint)}</i>`:''}</div>`
   :`<div class="quota-due is-none">无到期日</div>`;
  // 分批到期：即梦 6,000 分是 50 / 2,450 / 3,500 三批，只写一个到期日会让人
  // 以为总额当天全灭。有几批就排几个「量 + 日期」的小格，一眼看出是分批。
  const batchLine=quotaBatchStrip(b);
  // 订阅时间单独一行：额度那行回答「哪天回满」，这行回答「哪天再扣钱」。
  // 只让额度重置占位，用户就只能看到额度，永远看不到自己真正在付的那笔订阅。
  const mem=membershipExpiry(b);
  const memLine=mem&&mem.iso
   ?`<div class="quota-plan"><span>${mem.semantics==='renews'?'续订':'会员到期'}</span><time class="num">${esc(mem.iso)}</time>${mem.days!=null?`<em class="tiny">${mem.days>=0?`还有 ${mem.days} 天`:`已过 ${-mem.days} 天`}</em>`:''}${b.membership?.auto_renew===true?`<i>${mem.semantics==='renews'?'自动扣款':'已开自动续费'}</i>`:''}</div>`
   :'';
  return `<article class="quota-product"><div class="quota-product-head"><div><b>${show(b.name)}</b>${sub?`<span class="tiny">${show(sub)}</span>`:''}${freeTag}${drainedTag}</div><strong class="num">${current==null||!Number.isFinite(current)?'—':formatNum(current)}<small>${show(unit)}</small></strong></div>
   ${dueLine}
   ${batchLine}
   ${memLine}
   ${drawable?quotaChart(chartPts,b.id,unit):noHistory}
   <div class="quota-product-foot"><span class="tiny qrate" data-spark-readout>${rate}</span><span class="tiny num ${showDelta&&delta<0?'is-down':showDelta&&delta>0?'is-up':''}">${showDelta?`窗口 ${delta>0?'+':''}${formatNum(delta)}${unit==='%'?'':' '}${show(unit)}`:'暂无变化量'}</span></div></article>`;
 }).join('')}</div></section>`;
}

// ———— 到期时刻：日期只是标签，「还剩多久」才是要回答的问题 ————
// 页面展示时区固定北京时间；数据里标了时区的按它自己的时区换算成同一个瞬间。
const SH_OFFSET_MIN=480;
function shClock(ms){
 const d=new Date(ms);
 if(Number.isNaN(+d)) return '';
 return new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hour12:false}).format(d);
}
// 距离某个时刻还有多久：明细卡与到期行都用它，别让人对着日期自己减。
function shEta(at){
 if(!Number.isFinite(at)) return '';
 const ms=at-Date.now(), abs=Math.abs(ms);
 let span;
 if(abs<36e5) span=`${Math.max(1,Math.round(abs/6e4))} 分钟`;
 else if(abs<864e5) span=`${Math.max(1,Math.round(abs/36e5))} 小时`;
 else span=`${Math.round(abs/864e5)} 天`;
 return ms>=0?`还有 ${span}`:`已过 ${span}`;
}
function tzMinutes(tail){
 const s=String(tail||'');
 if(/PDT/i.test(s)) return -420;
 if(/PST/i.test(s)) return -480;
 if(/北京时间|UTC\+8|GMT\+8|CST|Asia\/Shanghai|亚洲\/上海/i.test(s)) return SH_OFFSET_MIN;
 if(/\bUTC\b/.test(s)) return 0;
 return SH_OFFSET_MIN;   // 未标时区：按仓库约定解释成北京时间
}
// Date.UTC 给的是「这串数字当成 UTC」的时刻，减去偏移才是真实瞬间。
function epochOf(y,mo,d,hh,mi,ss,off){ return Date.UTC(y,mo-1,d,hh,mi,ss||0)-(Number.isFinite(off)?off:SH_OFFSET_MIN)*60000; }
// 把某个时区的墙钟换成绝对瞬间（处理夏令时）。先按 UTC 读墙钟，再对时差修正一次。
function zonedEpoch(y,mo,d,hh,mi,ss,zone){
 const naive=Date.UTC(y,mo-1,d,hh,mi,ss||0);
 const parts=new Intl.DateTimeFormat('en-US',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(new Date(naive));
 const g=tp=>+((parts.find(p=>p.type===tp)||{}).value||0);
 const asIf=Date.UTC(g('year'),g('month')-1,g('day'),g('hour'),g('minute'),g('second'));
 return naive-(asIf-naive);
}
// grok.com 用量页只写 “Resets Dec 5”，日期是美国日历日、没有钟点。
// 已核验的周重置瞬间是每周六 21:56 America/Los_Angeles
// （2026-12-05 21:56 PST = 2026-12-06 13:56 北京）。无钟点时用这个时刻，
// 绝不能把 Dec 5 当成北京日期（否则会错显示成 12-05）。
const US_WEEKLY_RESET_HOUR=21, US_WEEKLY_RESET_MIN=56;
function parseResetsUsDate(text){
 const s=String(text||'');
 const m=/Resets?\s+([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:,\s*(\d{4}))?/i.exec(s);
 if(!m) return null;
 const MON={january:1,february:2,march:3,april:4,may:5,june:6,july:7,august:8,september:9,october:10,november:11,december:12,jan:1,feb:2,mar:3,apr:4,may:5,jun:6,jul:7,aug:8,sep:9,sept:9,oct:10,nov:11,dec:12};
 const mo=MON[m[1].toLowerCase()];
 if(!mo) return null;
 let y=m[3]?+m[3]:Number(shDay(new Date().toISOString()).slice(0,4));
 let at=zonedEpoch(y,mo,+m[2],US_WEEKLY_RESET_HOUR,US_WEEKLY_RESET_MIN,0,'America/Los_Angeles');
 if(!m[3]&&at<Date.now()-90*864e5){
  y+=1;
  at=zonedEpoch(y,mo,+m[2],US_WEEKLY_RESET_HOUR,US_WEEKLY_RESET_MIN,0,'America/Los_Angeles');
 }
 if(!Number.isFinite(at)) return null;
 return {at,iso:shDay(new Date(at).toISOString()),clock:shClock(at),precise:true};
}
// 只认「日期 + 时钟」的写法；只有日期没有钟点的不算精确到期时刻（那是整天）。
// 支持：2026/12/01 00:00:00、2026-11-29T13:56+08:00、2025-05-02 09:00 PST、
// 11月29日 13:56（北京时间）。相对说法（2 天后）由 resetWindow 单独处理。
function deadlineFromText(text){
 const s=String(text||'');
 if(!s) return null;
 const us=parseResetsUsDate(s);
 if(us) return us;
 let y=null,mo,d,hh,mi,ss=0,off=SH_OFFSET_MIN;
 // 毫秒 / 微秒必须放过：Python 的 isoformat() 会写成 2026-12-06T10:08:56.789012+00:00，
 // 老正则停在小数点前，时区没读到就退回北京时间，整条时刻偏 8 小时。
 let m=/(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})[T\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:[.,]\d+)?(?:\s*(Z|[+-]\d{2}:?\d{2}))?/.exec(s);
 if(m){
  y=+m[1];mo=+m[2];d=+m[3];hh=+m[4];mi=+m[5];ss=+(m[6]||0);
  const z=m[7];
  if(z==='Z') off=0;
  else if(z){ const sign=z[0]==='-'?-1:1; off=sign*(+z.slice(1,3)*60+ +z.slice(-2)); }
  else off=tzMinutes(s.slice(m.index+m[0].length,m.index+m[0].length+14));
 }else{
  m=/(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日[^\d]{0,3}(\d{1,2})[:：](\d{2})(?::(\d{2}))?/.exec(s);
  if(!m) return null;
  y=m[1]?+m[1]:null;mo=+m[2];d=+m[3];hh=+m[4];mi=+m[5];ss=+(m[6]||0);
  off=tzMinutes(s.slice(m.index+m[0].length,m.index+m[0].length+14));
  if(!y){
   // 没写年：先按今年算；已经过去三个月以上，写成「1月1日」那种就是明年的窗口。
   y=Number(shDay(new Date().toISOString()).slice(0,4));
   if(epochOf(y,mo,d,hh,mi,ss,off)<Date.now()-90*864e5) y+=1;
  }
 }
 if(!y||mo<1||mo>12||d<1||d>31||hh>23||mi>59) return null;
 const at=epochOf(y,mo,d,hh,mi,ss,off);
 if(!Number.isFinite(at)) return null;
 return {at,iso:shDay(new Date(at).toISOString()),clock:shClock(at),precise:true};
}
// 「还剩多久」统一口径：一天以内说分钟，三天以内说小时，再远说天。
function humanLeft(ms){
 if(!Number.isFinite(ms)) return '';
 if(ms<0) return '已过期';
 if(ms<3600e3) return `${Math.max(1,Math.ceil(ms/60000))} 分钟后`;
 if(ms<72*3600e3) return `${Math.max(1,Math.round(ms/3600e3))} 小时后`;
 return `${Math.max(1,Math.round(ms/864e5))} 天后`;
}
// ———— Attention：只回答「什么快到期了，得赶紧用掉」 ————
// 不是账单提醒，也不是「余额低了」。用户真正会亏钱的是：
// 花钱买的积分到期作废、订阅到期、以及「还剩一大半额度但窗口马上重置」。
const EXPIRY_HORIZON_DAYS=30;
const CREDIT_MIN_VALUE=1;     // 有剩余就进看板（阈值若设成几百，只剩少量积分的卡会被藏掉）
const RESET_MIN_PCT=20;       // 剩余不足 20% 说明额度已经用掉了，重置不是损失

function isoOfMs(ms){ const d=new Date(ms); return Number.isNaN(+d)?null:shDay(d.toISOString()); }
// 到期文案里两种写法都有：绝对日期（12月3日 16:58）和相对天数（约 2 天后重置）。
// 相对写法必须基于采集时间推算，不能拿「现在」当锚点，否则隔天看就漂了。
function parseDueText(text,refMs){
 const s=String(text||'');
 if(!s) return null;
 const us=parseResetsUsDate(s);
 if(us) return {iso:us.iso,days:daysUntil(us.iso),at:us.at,clock:us.clock,precise:true};
 const anchor=Number.isFinite(refMs)?refMs:Date.now();
 let m=/已用流量将在\s*(\d+)\s*日后重置/.exec(s);
 if(m){
  const at=anchor+Number(m[1])*864e5;
  const iso=isoOfMs(at);
  return iso?{iso,days:daysUntil(iso),at,precise:false}:null;
 }
 m=/Resets?\s+in\s+(\d+)\s*(hours?|days?|minutes?)/i.exec(s);
 if(m){
  const n=Number(m[1]),u=m[2].toLowerCase();
  const at=anchor+(u.startsWith('day')?n*864e5:u.startsWith('hour')?n*3600e3:n*60e3);
  const iso=isoOfMs(at);
  return iso?{iso,days:daysUntil(iso),at,precise:true}:null;
 }
 const rel=/(\d+)\s*天\s*(?:(\d+)\s*小时)?\s*后/.exec(s);
 if(rel){
  const at=anchor+(Number(rel[1])*24+Number(rel[2]||0))*3600e3;
  const iso=isoOfMs(at);
  return iso?{iso,days:daysUntil(iso),at,precise:false}:null;
 }
 const hr=/(\d+)\s*小时后/.exec(s);
 if(hr){
  const at=anchor+Number(hr[1])*3600e3;
  const iso=isoOfMs(at);
  return iso?{iso,days:daysUntil(iso),at,precise:true}:null;
 }
 const iso=parseLooseDate(s);
 if(!iso) return null;
 const at=Date.parse(/\d{1,2}:\d{2}/.test(s)?(iso+'T00:00:00+08:00'):(iso+'T00:00:00+08:00'));
 return {iso,days:daysUntil(iso),at:Number.isFinite(at)?at:undefined,precise:false};
}
function trafficUsage(b){
 const a=b&&b.balance||{};
 const den=Number(b&&b.quota_denominator);
 const rem=a.status==='已核验'?Number(a.value):NaN;
 if(!/GB/i.test(String(a.unit||''))||!Number.isFinite(den)||den<=0||!Number.isFinite(rem)) return null;
 const used=Math.round((den-rem)*100)/100;
 return {used,rem,den,unit:a.unit||'GB'};
}
function usageResetDeadline(b){
 const asOf=Date.parse((b.balance||{}).as_of||'');
 const anchor=Number.isFinite(asOf)?asOf:Date.now();
 const balV=Number((b.balance||{}).value);
 // 卡片上那个大数字属于哪个池，重置时间就得取哪个池的。
 // 原来一律取「最早的那个未来时刻」，结果 Antigravity 的周池数字（88.1%，
 // 12-08 回满）被贴上了 5 小时池的 23:32——看上去像「今晚就回满」，完全误导。
 const wantPct=Number.isFinite(balV)&&String((b.balance||{}).unit||'').includes('百分')?100-balV:null;
 const cands=[];
 for(const w of (b.usage_windows||[])){
  if(!w) continue;
  const dl=deadlineFromText(w.reset_label)||parseDueText(w.reset_label,anchor)||(
   w.reset_at?(()=>{ const iso=parseLooseDate(String(w.reset_at))||String(w.reset_at).slice(0,10); const at=Date.parse(iso+'T00:00:00+08:00'); return Number.isFinite(at)?{iso,at,precise:false}:null; })():null
  );
  if(!dl) continue;
  const at=Number.isFinite(dl.at)?dl.at:Date.parse((dl.iso||'')+'T00:00:00+08:00');
  if(!Number.isFinite(at)||at<Date.now()-3600e3) continue;
  cands.push({w,at,dl,used:Number(w.used_percent)});
 }
 if(!cands.length) return null;
 const pick=c=>({iso:c.dl.iso||shDay(new Date(c.at).toISOString()),at:c.at,clock:c.dl.clock||shClock(c.at),precise:!!c.dl.precise,name:(c.w&&c.w.name)||'',resetLabel:(c.w&&c.w.reset_label)||''});
 // 同账户同时有周/月池和 5 小时短池时（如 Antigravity），主口径永远看长周期池；
 // 否则两个池同为 0%（刚重置）或同为 100% 时按时间排序会误挑中 5 小时池。
 const primary=cands.filter(c=>!/5\s*小时|5h/i.test(String(c.w&&c.w.name)));
 const pool=primary.length?primary:cands;
 if(wantPct!=null){
  const hit=pool.filter(c=>Number.isFinite(c.used)&&Math.abs(c.used-wantPct)<=2)
   .sort((x,y)=>Math.abs(x.used-wantPct)-Math.abs(y.used-wantPct)||x.at-y.at)[0];
  if(hit) return pick(hit);
 }
 // 对不上号时，周池比其他池更能代表「这张卡的额度什么时候回满」。
 const weekly=pool.filter(c=>/每周|周额度|weekly/i.test(String(c.w&&c.w.name)));
 return pick((weekly.length?weekly:pool).sort((x,y)=>x.at-y.at)[0]);
}
function resetWindow(b,refMs){
 const cands=[b.membership?.expires_label,b.membership?.note,b.balance?.note].filter(Boolean);
 for(const t of cands){
  const r=parseDueText(t,refMs);
  if(r&&r.days!=null&&r.days>=0&&r.days<=14) return r;
 }
 return null;
}
// 官方用量页给的窗口重置时刻是绝对的（「11月29日 13:56（北京时间）」），
// 比账户 note 里「2 天后重置」这种相对说法可靠得多——后者是按某个墙钟记的，
// 拿 as_of 当锚点再加天数，跨时区就会多算出一天。有绝对时刻就用绝对的。
// 一个账户可能有多个窗口（Antigravity 的 Gemini 池 / 第三方模型池），
// 用「已用百分比」和主余额对上号，别把另一条池的重置时间贴到这张卡上。
function resetWindowAt(b,pct){
 const wins=b.usage_windows||[];
 const primary=wins.filter(w=>w&&!/5\s*小时|5h/i.test(String(w.name)));
 const pool=primary.length?primary:wins;
 let best=null,score=Infinity;
 for(const w of pool){
  const dl=deadlineFromText(w&&w.reset_label);
  if(!dl) continue;
  const used=Number(w.used_percent);
  const s=Number.isFinite(used)?Math.abs(used-(100-pct)):60;
  if(s<score){score=s;best=dl;}
 }
 return best;
}
// Attention 只认三类损失：积分作废、额度重置、订阅结束。
// 「套餐刷新」「自动扣款」不进看板——前者是回满，后者系统已经替你做了。
const ATTENTION_KIND={ '积分失效':'credit', '额度重置':'reset', '积分重置':'reset', '会员到期':'member' };
function bucketRemainders(b){
 const parts=[];
 for(const q of (b&&b.credit_buckets)||[]){
  if(q.value==null||!(Number(q.value)>0)) continue;
  const den=Number(q.denominator);
  const unit=q.unit||b.balance?.unit||'积分';
  const qty=Number.isFinite(den)&&den>0?`${formatNum(q.value)} / ${formatNum(den)} ${unit}`:`${formatNum(q.value)} ${unit}`;
  const raw=String(q.reset_label||q.expires_label||'').replace(/（官方页未标时区）/g,'').trim();
  parts.push(`${q.name} ${qty}（${raw||'到期日未核验'}）`);
 }
 return parts;
}
function remaindersText(b){
 const parts=bucketRemainders(b);
 if(!parts.length) return '';
 const bal=(b&&b.balance)||{};
 if(bal.status==='已核验'&&Number(bal.value)>0) parts.push(`总余额 ${formatNum(bal.value)} ${bal.unit||'积分'}`);
 return parts.join('；');
}
function remainingAmount(b){
 if(!b) return '';
 const packed=remaindersText(b);
 if(packed) return packed;
 const traffic=trafficUsage(b);
 if(traffic) return `剩余 ${formatNum(traffic.rem)} ${traffic.unit}（已用 ${formatNum(traffic.used)} / ${formatNum(traffic.cap)}）`;
 const a=b.balance||{};
 if(a.status!=='已核验'||a.value==null||!Number.isFinite(Number(a.value))) return '';
 const unit=a.unit||'';
 if(/百分|%/.test(unit)||unit==='%') return `还剩 ${formatNum(a.value)}%`;
 return `剩余 ${formatNum(a.value)} ${unit}`.trim();
}
function shortIsoDay(iso){
 const s=String(iso||'');
 return s.length>=10?s.slice(5,10):s;
}
function creditBatchClock(e){
 const day=shortIsoDay(e.iso);
 if(e.precise&&Number.isFinite(e.at)) return `${day} ${shClock(e.at)}`;
 return day;
}
function creditBatchMeta(events){
 const rows=(events||[]).filter(e=>e.kind==='credit'&&Number(e.num)>0)
  .sort((a,b)=>(Number(a.at)||0)-(Number(b.at)||0)||String(a.iso).localeCompare(String(b.iso)));
 return rows.map(e=>`${formatNum(e.num)} 于 ${creditBatchClock(e)}`).join('、');
}
function mergeAttentionByAccount(events,list){
 // Attention 一张卡对应一个账户：同一 billing id 的多笔积分批次要合并。
 // 余额以已核验数为准，绝不用批次相加冒充总额（多笔批次相加可能得到 150，已核验总额是 100）。
 const buckets=new Map();
 const order=[];
 for(const e of events||[]){
  const owner=(list||[]).find(x=>x.id===e.itemId||x.name===e.name);
  const k=e.itemId||(owner&&owner.id)||e.name;
  if(!buckets.has(k)){ buckets.set(k,[]); order.push(k); }
  buckets.get(k).push({...e,itemId:e.itemId||(owner&&owner.id)||null});
 }
 const whenOf=e=>e.precise&&Number.isFinite(e.at)?e.at:Date.parse(String(e.iso)+'T00:00:00+08:00');
 const out=[];
 for(const k of order){
  const group=buckets.get(k).sort((a,b)=>whenOf(a)-whenOf(b));
  const head={...group[0]};
  const owner=(list||[]).find(x=>x.id===k||x.id===head.itemId||x.name===head.name);
  if(owner&&owner.id) head.itemId=owner.id;
  const credits=group.filter(e=>e.kind==='credit'&&Number(e.num)>0);
  const creditHead=head.kind==='credit';
  if(credits.length>1&&creditHead){
   const bal=owner&&owner.balance;
   const total=bal&&bal.status==='已核验'&&Number.isFinite(Number(bal.value))?Number(bal.value):credits.reduce((a,e)=>a+Number(e.num||0),0);
   const unit=(bal&&bal.unit)||'积分';
   // 同一天到期的多批先合成一批：WorkBuddy 四笔全落在 01-01，逐条列会得到
   // 四颗都写「01-01」的胶囊——看着很满，信息量是零。
   const groups=[];
   for(const e of credits.slice().sort((a,b)=>String(a.iso).localeCompare(String(b.iso)))){
    const hit=groups.find(g=>g.iso===e.iso);
    if(hit) hit.num+=Number(e.num)||0;
    else groups.push({iso:e.iso,num:Number(e.num)||0,precise:!!e.precise,at:e.at});
   }
   if(groups.length<2){
    // 全压在同一天：那天会一次性没掉这么多，写「首批」反而像还有下一批。
    head.amount=`到期 ${formatNum(groups[0].num)} ${unit}`.trim();
    head.num=groups[0].num;
    head.note=Math.abs(total-groups[0].num)>0.009?`总额 ${formatNum(total)} ${unit}`:'';
   }else{
    // 主数字只放「最近一批」——那一天真的会没掉的量。把已核验总额顶在这里，
    // 即梦的 6,000 就会读成「明天全到期」，而明天只过期 50 分。
    head.amount=`首批 ${formatNum(groups[0].num)} ${unit}`.trim();
    head.num=total;
    // 只写「最晚 01-01」等于把第二批的量藏起来：即梦 2,450 之后 3 天还有
    // 3,500，比第一批大 1.4 倍。看到日期却看不到量，等它到期就来不及用。
    // 每批都给「量 + 日期」，交给卡片按胶囊排（和额度卡的「分批」小格同一套语言）。
    head.batches=groups;
    head.batchUnit=unit;
    head.note='';
   }
  }else if(credits.length===1&&creditHead){
   // 窗口内只有即将到期的那一笔，但已核验总额还含更晚到期的批次（例如到期批次 200，总额 1,200）。
   const bal=owner&&owner.balance;
   const soon=credits[0];
   if(bal&&bal.status==='已核验'&&Number.isFinite(Number(bal.value))&&Math.abs(Number(bal.value)-Number(soon.num))>0.009){
    const unit=bal.unit||'积分';
    head.amount=`到期批次 ${formatNum(soon.num)} ${unit}`.trim();
    head.num=Number(soon.num);
    head.note=`总额 ${formatNum(bal.value)} ${unit}`.trim();
   }
  }else if(credits.length){
   const meta=creditBatchMeta(credits);
   if(meta) head.note=meta;
  }
  out.push(head);
 }
 return out;
}
function attentionEvents(items,nowMs){
 const list=items||[];
 const now=Number.isFinite(nowMs)?nowMs:Date.now();
 const out=[];
 const push=(ev)=>{
  const left=(ev.precise&&Number.isFinite(ev.at))?ev.at-now:null;
  if(left!=null){
   // 已经过去的精确时刻要挡掉（LibTV 那个 15 小时前的重置）；
   // 但上限不能按毫秒比——「30 天后 08:00」会多出 8 小时，被 720 小时的门槛
   // 挡在门外，而用户按日历数就是 30 天。上限统一用日历日。
   if(left<-3600e3) return;
   const d=daysUntil(ev.iso);
   if(d==null||d>EXPIRY_HORIZON_DAYS) return;
  }else if(ev.days==null||ev.days<0||ev.days>EXPIRY_HORIZON_DAYS) return;
  out.push(ev);
 };
 for(const e of expiryEvents(list)){
  const kind=ATTENTION_KIND[e.kind];
  if(!kind) continue;
  const base={kind,iso:e.iso,days:daysUntil(e.iso),at:e.at,precise:!!e.precise,name:e.name};
  const owner=list.find(x=>x.id===e.itemId||x.name===e.name);
  if(kind==='credit'){
   if(!(Number(e.value)>=CREDIT_MIN_VALUE)) continue;
   const den=Number(e.denominator);
   let amt=Number.isFinite(den)&&den>0?`${formatNum(e.value)} / ${formatNum(den)} ${e.unit||'积分'}`:`${formatNum(e.value)} ${e.unit||'积分'}`;
   if(e.bucket) amt=`${e.bucket} ${amt}`;
   push({...base,num:Number(e.value),amount:amt,note:'到期作废',itemId:e.itemId||(owner&&owner.id)});
  }else if(kind==='reset'){
   const unit=String(e.unit||'');
   const isPct=/百分|%/.test(unit)||(Number(e.value)<=100 && !unit);
   const den=Number(e.denominator);
   let amt;
   if(isPct && !Number.isFinite(den)) amt=`还剩 ${formatNum(Number(e.value))}%`;
   else if(Number.isFinite(den)&&den>0) amt=`${formatNum(e.value)} / ${formatNum(den)} ${unit||'积分'}`;
   else amt=`${formatNum(e.value)} ${unit||''}`.trim();
   if(e.bucket) amt=`${e.bucket} ${amt}`;
   // 官方写「重置」的是窗口刷新，不是作废清零；日期已经在 meta 里，这里不再加长句。
   const official=String(e.detail||'');
   const note=/重置/.test(official)?'重置':/刷新/.test(official)?'刷新':'重置后清零';
   push({...base,num:Number(e.value),amount:amt,note,itemId:e.itemId||(owner&&owner.id)});
  }else{
   // 「让位」的判据必须是「另一张卡真的把计划到期日写出来了」，而不是
   // 「这个账户有额度窗口」。原来只看 usageResetDeadline 是否存在，于是
   // Grok（周额度已用满 0%，额度卡根本不画）的「Plan ends Jan 1」被静默吞掉，
   // 全站找不到任何一行提醒它 30 天后会降级成 Free。让位统一在下面去重。
   const owner=list.find(x=>x.name===e.name);
   // 只写「需确认续费」会把额度已经见底这件事盖掉——Grok 周额度已用满 0%，
   // 额度卡不画，这张续费卡就是它唯一的露面机会。
   const ob=owner&&owner.balance;
   const pct=ob&&unitKind(ob.unit)==='pct'?Number(ob.value):null;
   const note=Number.isFinite(pct)&&pct<=3?'额度已用尽，到期前决定是否续':'到期前决定是否续';
   push({...base,amount:'需确认续费',note,itemId:e.itemId||(owner&&owner.id)});
  }
 }
 // 额度窗口重置：还剩一大半却要清零，等于白买，必须提醒「先花掉」。
 // 优先用官方窗口里的绝对时刻；只有相对说法（约 2 天后 / Resets in 2 hours）时才退回 as_of 当锚点。
 // 窗口还没到、额度还在显示时，即使剩余不足 20% 也不能提前把卡片挪出 Attention。
 for(const b of list){
  const a=b.balance||{};
  if(a.status!=='已核验') continue;
  const win=usageResetDeadline(b);
  const traffic=trafficUsage(b);
  if(traffic&&win){
   push({kind:'reset',iso:win.iso,days:daysUntil(win.iso),at:win.at,precise:!!win.precise,name:b.name,itemId:b.id,num:traffic.rem,
    amount:`剩余 ${formatNum(traffic.rem)} ${traffic.unit}（已用 ${formatNum(traffic.used)} / ${formatNum(traffic.den)}）`,note:'流量重置'});
   continue;
  }
  if(unitKind(a.unit)!=='pct') continue;
  const pct=Number(a.value);
  if(!Number.isFinite(pct)||pct<0) continue;
  const asOf=a.as_of?Date.parse(a.as_of):NaN;
  const abs=win||resetWindowAt(b,pct);
  const imminent=abs&&Number.isFinite(abs.at)&&abs.at-now<24*3600e3&&abs.at>now-3600e3;
  // 20% 这条线是「剩这么点，重置也浪费不了多少」——但它把一个更严重的事实挡在外面：
  // 用尽 0% 意味着「在回满之前一次都用不了」，这是硬约束，不是浪费。原来 0% 被这条
  // 一并挡掉，账户于是从看板上消失（Grok 只剩一张「需确认续费」，看不到还剩多少、几号回满）。
  const exhausted=pct<=0;
  if(pct<RESET_MIN_PCT&&!imminent&&!exhausted) continue;
  if(abs){
   const plan=membershipExpiry(b);
   const planNote=plan&&plan.days!=null&&plan.days>=0&&plan.days<=30?(plan.semantics==='renews'?`计划 ${shortIsoDay(plan.iso)} 续订`:`计划 ${shortIsoDay(plan.iso)} 到期（已取消续费）`):'';
   const note=planNote||'重置后清零';
   push({kind:'reset',iso:abs.iso,days:daysUntil(abs.iso),at:abs.at,precise:true,name:b.name,itemId:b.id,num:pct,
    amount:`还剩 ${formatNum(pct)}%`,note});
   continue;
  }
  if(!Number.isFinite(asOf)) continue;
  const rw=resetWindow(b,asOf)||parseDueText((b.usage_windows||[]).map(w=>w.reset_label).filter(Boolean)[0],asOf);
  if(!rw||rw.days==null||rw.days<0||rw.days>30) continue;
  if(pct<RESET_MIN_PCT&&!exhausted&&!(rw.at&&rw.at-now<24*3600e3)) continue;
  const plan=membershipExpiry(b);
  const planNote=plan&&plan.days!=null&&plan.days>=0&&plan.days<=30?(plan.semantics==='renews'?`计划 ${shortIsoDay(plan.iso)} 续订`:`计划 ${shortIsoDay(plan.iso)} 到期（已取消续费）`):'';
  const note2=[exhausted?'额度已用尽':null,planNote].filter(Boolean).join(' · ')||'重置后清零';
  push({kind:'reset',iso:rw.iso,days:rw.days,at:rw.at||null,precise:!!rw.precise,name:b.name,itemId:b.id,num:pct,
   amount:`还剩 ${formatNum(pct)}%`,note:note2});
 }
 const rank=k=>k==='credit'?0:k==='reset'?1:2;
 const key=e=>e.precise&&Number.isFinite(e.at)?e.at-now:e.days*864e5;
 // 续费提醒让位给同一账户的额度/积分卡：那张卡才是真要动手的事，日期往往
 // 只是同一件事换个说法。但让位必须以「那张卡真的存在」为前提——
 // Grok 周额度已用满 0%，额度卡不画，于是这一条成了它唯一的提醒，必须留下。
 const withQuota=new Set(out.filter(e=>e.kind!=='member'&&e.itemId).map(e=>e.itemId));
 const trimmed=out.filter(e=>!(e.kind==='member'&&e.itemId&&withQuota.has(e.itemId)));
 const merged=mergeAttentionByAccount(trimmed, list).sort((x,y)=>key(x)-key(y)||rank(x.kind)-rank(y.kind)||x.name.localeCompare(y.name));
 // 「周期待核对」在最后追加：官方页停在上一期的重置时刻（LibTV 12-02 08:00），
 // 不进 30 天倒计时——那不是未来的截止，是页面没滚动。但它也不该在看板上消失，
 // 否则「LibTV 的积分到底怎么滚」永远没人看见。
 const reviews=[];
 for(const c of expiring30dByAccount(list)){
  for(const st of (c.stale||[])){
   if(merged.some(e=>e.itemId===c.id)) continue;
   reviews.push({kind:'review',iso:st.iso,days:daysUntil(st.iso),at:st.at,precise:true,
    name:c.name,itemId:c.id,num:Number(st.value)||0,
    amount:`${formatNum(st.value)} ${st.unit}`,note:'官方页仍停在上一期重置时刻',stale:true});
  }
 }
 return reviews.length?[...merged,...reviews]:merged;
}
// 大数字块回答「还剩多久」：三天以内说到小时，一天以内说到分钟。
function attentionWhen(ev){
 const days=Number(ev&&ev.days)||0;
 const precise=!!(ev&&ev.precise&&Number.isFinite(ev.at));
 const left=precise?ev.at-Date.now():null;
 if(precise&&left!=null&&left<72*3600e3){
  if(left<0) return {top:'已过期',unit:'',tone:'is-today',left:'已过期'};
  const h=left/3600e3;
  if(h<1) return {top:String(Math.max(1,Math.ceil(left/60000))),unit:'分钟后',tone:'is-today',left:humanLeft(left)};
  return {top:String(Math.max(1,Math.round(h))),unit:'小时后',tone:h<=24?'is-today':h<=48?'is-urgent':'is-soon',left:humanLeft(left)};
 }
 if(days<=0) return {top:'今天',unit:'到期',tone:'is-today',left:'今天到期'};
 if(days===1) return {top:'明天',unit:'到期',tone:'is-urgent',left:'明天到期'};
 const tone=days<=3?'is-urgent':days<=7?'is-soon':'is-normal';
 return {top:String(days),unit:'天后',tone,left:`${days} 天后`};
}
// 卡片上写绝对时刻（可核对），大数字块写剩余时间（可行动）。
function attentionMoment(e){
 if(e.precise&&Number.isFinite(e.at)) return `${String(e.iso).slice(5)} ${shClock(e.at)} 北京`;
 return String(e.iso).slice(5);
}
const EXPIRY_KIND_LABEL={credit:'积分到期',reset:'额度重置',member:'订阅到期'};
function attentionKindLabel(e){
 if(e.kind==='reset'&&(e.note==='重置'||e.note==='刷新'||e.note==='流量重置')) return e.note;
 return EXPIRY_KIND_LABEL[e.kind]||'';
}
function attentionBatches(e){
 // 一张小卡片里排「每批多少、哪天没」。合计放在最右，用 auto margin 顶过去，
 // 免得和最后一颗胶囊黏在一起读成一个数。
 const list=(e.batches||[]).filter(b=>Number(b.num)>0)
  .slice().sort((a,b)=>String(a.iso).localeCompare(String(b.iso)));
 if(list.length<2) return '';
 const shown=list.slice(0,3);
 const rest=list.length-shown.length;
 const unit=e.batchUnit||'积分';
 const title=list.map(b=>`${formatNum(b.num)} ${unit} 于 ${esc(shortIsoDay(b.iso))}${b.precise&&Number.isFinite(b.at)?` ${shClock(b.at)} 北京`:''}`).join('；');
 // 先到期的那颗用琥珀描边：它不是最大的，但它是「最先没」的，视线该先落这里。
 return `<div class="attention-batches" title="${show(title)}">
   <span class="ab-label">分批</span>${shown.map((b,i)=>`<span class="ab-item${i===0?' is-first':''}"><b class="num">${formatNum(b.num)}</b><i>${esc(shortIsoDay(b.iso))}</i></span>`).join('')}${rest>0?`<span class="ab-more" title="${show(title)}">+${rest}</span>`:''}<span class="ab-total num">共 ${formatNum(e.num)}</span>
  </div>`;
}
function attentionMeta(e){
 const when=attentionMoment(e);
 const kind=attentionKindLabel(e);
 const bits=[kind,when].filter(Boolean);
 return bits.join(' · ');
}
// 说明另起一行：一行能放下的字放不下「共 6,000 积分 · 3 批，最晚 01-01」，
// 挤在「积分到期 · 12-03 23:59 北京」后面只会被省略号吃掉后半句。
function attentionNote(e){
 const raw=String(e.note||'');
 if(!raw) return '';
 // 和类型标签重复的说法不再重复一遍（到期作废 / 重置后清零 / 流量重置）。
 if(raw===attentionKindLabel(e)) return '';
 if(/^(到期作废|重置后清零|重置|刷新|流量重置|到期)$/.test(raw)) return '';
 return raw;
}
function attentionBoard(items){
 const allEv=attentionEvents(items);
 // 「待核对」不算「30 天内到期」：标题里的数字必须能对着日历核。
 const reviews=allEv.filter(e=>e.stale);
 const ev=allEv.filter(e=>!e.stale);
 const credits=ev.filter(e=>e.kind==='credit');
 const creditSum=credits.reduce((s,e)=>s+(Number(e.num)||0),0);
 const resets=ev.filter(e=>e.kind==='reset').length;
 const members=ev.length-credits.length-resets;
 const sums=[];
 const soonest=ev.length?attentionWhen(ev[0]):null;
 if(soonest) sums.push(`<span>最近一项 <b>${show(soonest.left)}</b></span>`);
 if(creditSum>0) sums.push(`<span><b>${formatNum(Math.round(creditSum))}</b> 积分待用</span>`);
 if(resets) sums.push(`<span><b>${resets}</b> 份额度将重置</span>`);
 if(members>0) sums.push(`<span><b>${members}</b> 个订阅到期</span>`);
 const head=`<div class="attention-head"><div><div class="attention-kicker">ATTENTION<span>·</span>快到期，别浪费</div>
  <h2>${ev.length?`${ev.length} 项将在 30 天内到期`:'30 天内没有要到期的东西'}</h2>
  ${sums.length?`<div class="attention-sum">${sums.join('')}</div>`:''}</div>
  </div>`;
 if(!ev.length){
  // 一个账户都没核验过时，「都还在有效期内」是句凭空的好话：没有数字可算，
  // 也就谈不上「还在有效期内」。新初始化的账本正好是这种状态。
  const unverified=items.filter(b=>!b.hidden&&b.balance?.status!=='已核验'&&b.balance?.status!=='不适用');
  if(unverified.length){
   return `<section class="attention-board is-clear is-unverified" id="overview-attention"><span class="attention-status">未核验</span><b>还没有核验过任何额度，算不出到期</b><a href="#/welcome">${unverified.length} 个账户在等第一轮采集 ›</a></section>`;
  }
  return `<section class="attention-board is-clear" id="overview-attention"><span class="attention-status">ALL CLEAR</span><b>积分、额度和订阅都还在有效期内</b></section>`;
 }
 const cards=ev.map(e=>{
  const w=attentionWhen(e);
  const meta=attentionMeta(e);
  const note=attentionNote(e);
  const batches=attentionBatches(e);
  return `<a class="attention-card ${w.tone} kind-${e.kind}" href="#/overview?s=quota" title="${show(e.name)} · ${show(meta)}${note?` · ${show(note)}`:''}（${show(w.left)}）">
   <div class="attention-when"><b>${w.top}</b><span>${w.unit}</span></div>
   <div class="attention-body"><div class="attention-name">${show(e.name)}</div>
    <div class="attention-amount num">${show(e.amount)}</div>
    <div class="attention-meta">${show(meta)}</div>${batches||(note?`<div class="attention-note" title="${show(note)}">${show(note)}</div>`:'')}</div>
  </a>`;
 }).join('');
 const reviewCards=reviews.map(e=>`<a class="attention-card is-stale kind-review" href="#/overview?s=quota" title="${show(e.name)} · ${show(e.note)}">
   <div class="attention-when"><b>已过</b><span>待核对</span></div>
   <div class="attention-body"><div class="attention-name">${show(e.name)}</div>
    <div class="attention-amount num">${show(e.amount)}</div>
    <div class="attention-meta">官方页仍停在 ${esc(String(e.iso).slice(5))} 的重置时刻，余额未回满</div></div>
  </a>`).join('');
 return `<section class="attention-board" id="overview-attention">${head}<div class="attention-grid">${cards}${reviewCards}</div></section>`;
}
// 总览顶部那三个数字（直连测通 / 最紧滚动池 / 付费账户）算的都是「订阅与状态」，
// 采集一轮不会让它们动——于是「刚采完」和「三天没采」在这一屏上长得一模一样。
// 这行专门回答那个问题：账本是什么时候写的，动没动一眼可见。
function freshnessLine(){
 const d=shDate((state.billing||{}).verified_at);
 if(COLLECT.running)
  return `<p class="freshness is-live" data-fresh><i class="live-dot"></i>正在采集一轮，账本还没写完</p>`;
 if(!d) return `<p class="freshness is-stale" data-fresh><i class="live-dot is-stale"></i>还没有完成过一次采集</p>`;
 const mins=Math.floor((Date.now()-d.getTime())/60000);
 const ago=mins<1?'刚刚':mins<60?`${mins} 分钟前`:mins<1440?`${Math.floor(mins/60)} 小时前`:`${Math.floor(mins/1440)} 天前`;
 const exact=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(d);
 const runs=(state.spend||{}).runs||0;
 // 定时采集一天一轮，超过 26 小时没写账本就是真的漏了，别再用中性的灰字糊过去。
 const stale=mins>=26*60;
 return `<p class="freshness${stale?' is-stale':''}" data-fresh title="最近一次采集写完账本：北京时间 ${exact}。定时采集按本机 launchd 安排。"><i class="live-dot${stale?' is-stale':''}"></i>额度数据 ${ago}更新${runs?`<em>第 ${runs} 轮采集</em>`:''}</p>`;
}
function renderOverview(snap,reqs) {
 const allItems=state.billing.items.filter(b=>!b.hidden);
 const modelItems=allItems.filter(b=>b.category!=='非模型');
 const pools=rollingPools(modelItems),tightPool=pools[0]||null;
 const skItems=(state.skills&&state.skills.items)||[],skPass=skItems.filter(x=>skillLatestTest(x)?.ok===true).length;
 return `<header class="overview-heading"><div><div class="eyebrow">TOKENBOOK / 总账</div><h1>消费与额度，<em>一屏看清。</em></h1><p class="lead">先知道每月花多少，再看各产品的额度走向；所有数字都有真实录入或采集来源。</p>${freshnessLine()}</div><div class="overview-signals"><a href="#/models?s=skills"><span>直连测通</span><b class="num">${skItems.length?`${skPass}/${skItems.length}`:'—'}</b></a><a href="#/overview?s=quota"><span>最紧滚动池</span><b class="num">${tightPool?`${tightPool.rem}%`:'—'}</b></a><a href="#/overview?s=spend"><span>付费账户</span><b class="num">${allItems.filter(b=>b.paying===true).length}</b></a><a href="#/schedule"><span>定时在失败</span><b class="num">${(state.schedule&&state.schedule.summary&&state.schedule.summary.failing_jobs)||0}</b></a></div></header>
 ${monthlyCostBoard(allItems)}
 ${attentionBoard(allItems)}
 ${todoCard()}
 ${domainQuotaBoard(modelItems)}`;
}
function linkedCanonical(sw) {
 const billingId=sw.billing_id||null;
 return canon().models.filter(m=>m.offerings.some(o=>(billingId&&o.pool_id===billingId)||o.channel_ids.some(id=>matchSoftwareForChannel(byId(state.snapshot.channels,id))?.id===sw.id)));
}
function softwareGroups() {
 const groups=[];
 state.software.items.forEach(s=>{
  const key=[s.product||s.name,s.machine||'',s.account||'',s.billing_id||'',s.kind||''].join('|');
  let g=groups.find(x=>x.key===key);
  if(!g){g={key,items:[]};groups.push(g);}
  g.items.push(s);
 });
 return groups;
}
function softwarePills(s){
 const raw=String(s.status||'');
 const parts=raw.split('·');
 const head=(parts[0]||'').trim();
 const tail=parts.slice(1).join('·').replace(/^[，,\s]+|[，,\s]+$/g,'').trim();
 const out=[pill(head, /^(已安装|已连接)$/.test(head)?'pill-green':'pill-gray')];
 if(tail){
  const tone=/未登录|失败/.test(tail)?'pill-red':/暂禁用|未核验|未记录/.test(tail)?'pill-gray':/历史/.test(tail)?'pill-amber':'pill-green';
  out.push(pill(tail,tone));
 }
 return out.join(' ');
}
function accountText(s){
 if(s.account) return s.account;
 const raw=String(s.status||'');
 if(/已登录|未登录/.test(raw)) return '账号未登记';
 if(/暂禁用|不适用/.test(raw)) return '不适用';
 return '无需账号';
}
function renderSoftware() {
 const groups=softwareGroups();
 return `${compactLead('软件管理','查看安装、账号与模型关系；同账号同产品的多个命令行合并成一条。')}
 ${tabStrip([['models','模型'],['software','软件'],['apis','API'],['compare','证据']])}
 <div class="software-map">${groups.map(g=>{
  const s=g.items[0];const names=g.items.map(x=>x.name);const ms=[...new Map(g.items.flatMap(linkedCanonical).map(m=>[m.id,m])).values()];const b=billingForSoftware(s);
  const cmds=g.items.map(x=>x.command).filter(Boolean);
  const vers=g.items.map(x=>`${x.command||x.name} ${x.version||'版本未核验'}`).join(' · ');
  const caps=[...new Set(g.items.flatMap(x=>x.capabilities||[]))];
  const notes=g.items.map(x=>`${x.command||x.name}：${x.notes||''}`).join(' ');
  return `<article class="software-line"><div><h2>${show(names.join(' · '))}</h2><span class="tiny">${show(s.machine)}</span></div><div>${softwarePills(s)}<br><span class="small">${show(accountText(s))}</span></div><div class="model-links">${ms.slice(0,3).map(m=>`<button class="text-button" data-open="${m.id}">${show(m.name)}</button>`).join('')}${ms.length>3?`<span class="tiny">另 ${ms.length-3} 型号</span>`:''}${!ms.length?'<span class="tiny" title="未登记型号关系">—</span>':''}</div><div>${s.manage_url?extLink(s.manage_url,s.manage_label):'<span class="tiny">本地计算</span>'}</div>${disclose('详情',facts([['命令',show(cmds.join(' / ')||'未登记')],['历史版本',show(vers)],['额度账户',b?`<a href="#/overview?s=quota">${show(b.name)}</a>`:'无订阅 / 未登记'],['能力',show(caps.join(' / '))],['说明',show(notes)]]))}</article>`;
 }).join('')}</div><p class="tiny">版本与安装记录截至 ${show(state.software.as_of)}；不是实时扫描。本地开源不调用、不卸载；不安装 Ollama。同账号同产品的多条 CLI 已合并为一条。</p>`;
}
function filteredCanonical() {
 const q=state.q.trim().toLowerCase();
 return canon().models.map(m=>({...m,matching:m.offerings.filter(o=>{
  if(state.localOnly&&o.provider!=='本地 MLX') return false;
  if(state.source!=='全部'&&o.provider!==state.source) return false;
  if(state.bucket==='全部') return true;
  if(state.bucket==='暂禁用') return o.policy==='暂禁用';
  return o.status===state.bucket;
 })})).filter(m=>m.matching.length&&(state.cap==='全部'||m.capabilities.includes(state.cap))&&(!q||[m.name,...m.offerings.map(o=>o.provider+' '+(o.model_id||''))].join(' ').toLowerCase().includes(q)));
}
const ARCHIVED_PROVIDERS = new Set(['火山方舟','即梦视觉 API']);
function liveStateForOffering(o){
 if(o.provider==='本地 MLX'){
  const sk=skillById('local-mlx');
  const st=sk?skillLatestTest(sk):null;
  if(st&&!st.loading&&st.ok) return '本机在线（MLX）';
 }
 if(o.provider==='LibTV'){
  const sk=skillById('libtv-mcp');
  const st=sk?skillLatestTest(sk):null;
  if(st&&!st.loading&&st.ok) return '云 MCP 已注册（需 OAuth）';
 }
 return offeringState(o);
}
function renderBenchmarksSection(){
 const comp=state.comparisons||{};
 const caps=comp.capabilities||[];
 if(!caps.length) return '';
 const curId=state.modelDomain||'text';
 const cur=caps.find(c=>c.id===curId)||caps[0];
 const list=cur.benchmarks||[];
 const tabs=caps.map(c=>[c.id,`${c.name} ${(c.benchmarks||[]).length}`]);
 const note=comp.benchmarks_note||'整理自外部权威榜单与社区实测口碑，不冒充本地盲测评分。';
 const updated=comp.benchmarks_updated_at?`（更新 ${comp.benchmarks_updated_at}）`:'';
 const benchRow=b=>{
  const sk=b.skill_id?skillById(b.skill_id):null;
  const st=sk?skillLatestTest(sk):null;
  const ms=st&&!st.loading?fmtMs(st.elapsed_ms):'';
  const liveTag=st&&!st.loading?(st.ok?`<span class="status-dot is-ok"><i></i>已通</span>`:`<span class="status-dot is-fail"><i></i>未通</span>`):'';
  const fullPros=[b.pros,b.best_for?`适合：${b.best_for}`:''].filter(Boolean).join('\n');
  const fullCons=[b.cons,b.source||'外部参考'].filter(Boolean).join(' · ');
  const accessBits=[b.access_via, ms?`实测 ${ms}`:''].filter(Boolean).join(' · ');
  return `<tr class="bench-row ${b.owned?'is-owned':''}" data-bench-toggle="1" aria-expanded="false">
   <td class="bt-model" title="${esc(`${b.model} · ${b.vendor} · ${b.tier}`)}"><b>${show(b.model)}</b><span class="tiny">${show(b.vendor)} · ${show(b.tier)}</span></td>
   <td class="bt-pros" title="${esc(fullPros)}"><span class="bt-clip">${show(b.pros)}</span></td>
   <td class="bt-cons" title="${esc(fullCons)}"><span class="bt-clip">${show(b.cons)}</span><span class="tiny"> · ${show(b.source||'外部参考')}</span></td>
   <td class="bt-state">${b.owned?`<div class="bt-access">${pill('你已接入','pill-accent')}${liveTag}<a class="quiet-link" href="#/models?s=skills">去调用 →</a></div>`:`${pill('未接入 · 关注','pill-gray')}`}</td>
  </tr>
  <tr class="bench-detail" hidden><td colspan="4">
   <p><b>强项</b>${show(b.pros)}</p>
   ${b.best_for?`<p><b>适合</b>${show(b.best_for)}</p>`:''}
   <p><b>短板</b>${show(b.cons)} · ${show(b.source||'外部参考')}</p>
   <p><b>接入</b>${show(b.access_via||'—')}${ms?` · 实测 ${esc(ms)}`:''}</p>
  </td></tr>`;
 };
 return `<section class="card bench-board is-compact" title="${esc(note+updated)}">
  <div class="bench-head"><h2>业内标杆</h2><div class="chips bench-chips">${chips('modelDomain',tabs,cur.id)}</div></div>
  ${list.length?`<div class="table-wrap"><table class="bench-table"><colgroup><col class="bt-col-model"><col class="bt-col-pros"><col class="bt-col-cons"><col class="bt-col-state"></colgroup><thead><tr><th>模型</th><th>强项</th><th>短板与来源</th><th>我的接入状态</th></tr></thead><tbody>${list.map(benchRow).join('')}</tbody></table></div>`:'<p class="small">该领域暂未收录标杆对比。</p>'}
 </section>`;
}
function renderModels() {
 return `${compactLead('模型','先按能力看目录里能做什么、来源和证据在哪；下半页是直连测试，跑通了才算真能调。','模型')}
 ${renderBenchmarksSection()}
 ${renderSkills({embedded:true})}`;
}
function openDrawer(id) {
 const m=canon().models.find(m=>m.id===id||m.offerings.some(o=>o.record_id===id));
 if(!m) return;
 state.drawerId=m.id; state.drawerReturn=document.activeElement;
 $('drawer-title').textContent=m.name;
 $('drawer-body').innerHTML=`<p class="small">${show(m.capabilities.join(' / '))} · ${m.offerings.length} 个来源方案</p><p class="tiny">${show(m.identity_note)}</p>${m.offerings.map(o=>{
 const b=billingById(o.pool_id);const chs=o.channel_ids.map(id=>byId(state.snapshot.channels,id)).filter(Boolean);
 return `<section class="offering-detail"><div class="head-split"><h3>${show(o.provider)}</h3>${pill(offeringState(o))}</div><div class="model-id num">${show(o.model_id||'来源未披露具体模型 ID')}</div>${facts([['登录 / 接口',chs.map(ch=>`<p><b>${show(ch.name)}</b> · ${show(ch.callable_status||'账本未填')}</p><p class="tiny">${show(ch.auth_status)}</p>`).join('')],['共享额度',poolLink(o)],['管理网站',b?.manage_url?extLink(b.manage_url,b.manage_label):'本地 / 未登记']])}${disclose('证据、计费与许可',`<p class="small">${show(o.identity_certainty)}</p><p class="small">${show(o.evidence)}</p><p class="small">${show(o.config)}</p><p class="small">${show(o.license)}</p>${chs.map(ch=>`<p class="small">${show(ch.cost_basis)}</p><p class="small">${show(ch.privacy)}</p>`).join('')}<p class="tiny num">原始记录 ${show(o.record_id)} · ${show(o.verified_on)}</p>`)}<button class="btn-ghost" data-request="access" data-model="${esc(o.record_id)}" data-name="${esc(m.name+' / '+o.provider)}">申请此来源接入</button></section>`;
 }).join('')}<p class="tiny">只追加本地申请；不生成、不下载、不登录、不改路由。</p>`;
 $('drawer').hidden=false;document.body.style.overflow='hidden';$('drawer').querySelector('[data-close-drawer="1"].icon-btn').focus();
}
function renderApis(snap) {
 const rows=snap.channels.filter(c=>state.channelType==='全部'||state.channelType==='未填写类型'&&!c.type||c.type===state.channelType);
 return `${compactLead('API 管理','按通道看认证、入口与计费；展开查看隐私边界。')}
 ${tabStrip([['models','模型'],['software','软件'],['apis','API'],['compare','证据']])}
 <div class="toolbar"><div class="chips">${chips('channelType',CHANNEL_TYPE_FILTERS,state.channelType)}</div></div>
 <div class="api-list">${rows.map(c=>{
 const ms=canon().models.filter(m=>m.offerings.some(o=>o.channel_ids.includes(c.id)));
 const b=billingForChannel(c);
 return disclose(`<span class="api-summary"><b>${show(c.name)}</b><span class="small">${show(typeLabel(c.type)||'类型留空')} · ${ms.length} 型号</span>${c.callable_status?pill(c.callable_status):'<span class="tiny">可调用状态未记录</span>'}</span>`,facts([['认证',show(c.auth_status)],['入口',show(c.entry)],['模型',ms.map(m=>`<button class="text-button" data-open="${m.id}">${show(m.name)}</button>`).join(' / ')||'目录 / 未登记'],['计费',show(c.cost_basis)],['额度账户',b?`<a href="#/overview?s=quota">${show(b.name)}</a>`:'未登记'],['管理网站',b?.manage_url?extLink(b.manage_url,b.manage_label):'—'],['隐私',show(c.privacy)],['阻塞',show(c.blocker)]]));
 }).join('')}</div>`;
}
// 额度图：一个账户只画一次。原来的问题是「已用比例」和「剩余比例」各自成条、
// 上面还压一行孤立说明，看起来像三个不同的额度。
// 现在每条一行三件：名称+百分比、轨道、时间注。轨道一律从卡片左边缘起算，
// 天然对齐；长说明按「（」「；」切开只留前半句，全文进 title，不然标签被挤成省略号。
function meterNote(label) {
 const text=String(label||'');
 const brief=text.split(/[（(；;]/)[0].trim();
 return `<span class="meter-note" title="${show(text)}">${show(brief||text)}</span>`;
}
// 用量条的着色分三档：用得少是数据色，过半转琥珀，接近上限才转红。
// 以前一律红——红色同时表示「正常进度」和「危险」，等于没有警示。
function meterTone(used){return used>=85?'lv-risk':used>=60?'lv-warn':'lv-ok';}
function quotaFigure(b) {
 const a=b.balance||{}; const den=Number(b.quota_denominator);
 const parts=[];
 for(const w of (b.usage_windows||[])){
  const used=Number(w.used_percent); const ok=Number.isFinite(used);
  const w2=ok?Math.min(100,Math.max(0,used)):0;
  parts.push(`<div class="meter"><div class="meter-head"><span class="meter-name">${show(w.name)}</span><span class="meter-val num">${ok?`${used}%`:'—'}</span></div><span class="meter-track" role="meter" aria-label="${show(w.name)}已用比例" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${w2}">${ok?`<i class="${meterTone(w2)}" style="width:${w2}%"></i>`:''}</span>${w.reset_label?meterNote(w.reset_label):''}</div>`);
 }
 if(a.status==='已核验'&&Number.isFinite(den)&&den>0&&Number(a.value)<=den){
  const pct=100*Number(a.value)/den;
  parts.push(`<div class="meter"><div class="meter-head"><span class="meter-name">剩余</span><span class="meter-val num">${pct.toFixed(0)}%</span></div><span class="meter-track" role="meter" aria-label="剩余额度" aria-valuemin="0" aria-valuemax="${den}" aria-valuenow="${a.value}"><i class="${meterTone(100-pct)}" style="width:${Math.max(1.5,pct).toFixed(1)}%"></i></span><span class="meter-note">配额 ${formatNum(den)} ${show(a.unit)}，已核验分母</span></div>`);
 }
 return parts.length?`<div class="meters">${parts.join('')}</div>`:'';
}
// 官方页的日期常常是英文写法（November 24, 2026）。中文页面里混一串英文月份
// 既不好扫，也容易被当成没核验过。只换写法、不改日期本身。
function zhDate(text){
 const s=String(text||'');
 const re=/[A-Za-z]{3,9}\.?\s+\d{1,2},\s*\d{4}/;
 if(!re.test(s)) return s;
 const iso=parseLooseDate(s);
 return iso?s.replace(re,iso):s;
}
// 页面别处都是北京时间，只有少数原始文本带 PST。带时区标签的才换算——
// 没标时区的照原样（「官方页未标时区」是证据，不能靠猜补上）。
function cnClock(text){
 // 把文案里每一处 PST/PDT 时刻换成北京时间。只换第一处会漏：同一句里常有
 // 「21:34 PST → 23:34 PST / 15:34 北京时间」这种对照。
 let s=String(text||'');
 const re=/(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?\s*(PST|PDT)/gi;
 s=s.replace(re,(all,y,mo,d,hh,mi,ss,z)=>{
  const off=/PDT/i.test(z)?-7:-8;
  const utc=Date.UTC(+y,+mo-1,+d,+hh,+mi,+(ss||0))-off*3600000;
  const f=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(utc));
  return f.replace(/\//g,'-')+' 北京时间';
 });
 return s.replace(/北京时间\s+/g,'北京时间');
}
function expiryChip(b) {
 const ex=membershipExpiry(b);
 const tail=ex&&ex.days!=null?` · ${ex.days>=0?`还有 ${ex.days} 天`:`已过 ${-ex.days} 天`}`:'';
 // 周额度 / 流量重置优先于订阅到期。membership.expires_at 若先被读到，
 // 这类账户会显示续费日期、「需确认续费」，而不是用户要的重置倒计时。
 const winNow=usageResetDeadline(b);
 if(winNow){
  const traffic=trafficUsage(b);
  const days=daysUntil(winNow.iso);
  const left=(!winNow.precise||!Number.isFinite(winNow.at)||winNow.at-Date.now()>=72*3600e3)
   ?(days==null?'':days<=0?'今天':days===1?'明天':`${days} 天后`)
   :humanLeft(winNow.at-Date.now());
  const when=`${winNow.iso}${winNow.clock?` ${winNow.clock}`:''} 北京时间 · ${left}重置`;
  return traffic?`已用 ${formatNum(traffic.used)} / ${formatNum(traffic.den)} ${traffic.unit}，剩余 ${formatNum(traffic.rem)} · ${when}`:when;
 }
 const memRaw=b.membership?.expires_at||b.membership?.renews_at;
 if(memRaw) return `${b.membership?.expires_at?'':'续订 '}${knownDate(memRaw)}${tail}`;
 if(b.membership?.expires_label||b.membership?.renews_label) return show(cnClock(zhDate(b.membership.expires_label||b.membership.renews_label)))+tail;
 const label=b.renewal_label;
 if(label&&label!=='未核验到期日'&&label!=='—'&&!label.startsWith('按量')) return show(cnClock(zhDate(label)));
 return '未核验';
}
// 分桶明细：原来一行里塞「名称 / 数字 / 日期」三列两端对齐，日期被挤到右边成了两行。
// 改成两栏：左边名称+时间（上下排），右边数字（右对齐）；有分母时底下补一条细水位。
// 到期值常常长这样：「2026-04-02（官方页日历日期，未标时区） · 还有 351 天」。
// 整串塞进右对齐的一列会被挤断，所以把括注拆出来当第二行小字，主值只剩日期和剩余天数。
function splitNote(text) {
 const raw=String(text||'');
 const m=/^(.*?)（([^）]*)）(.*)$/.exec(raw);
 if(!m) return [raw,null];
 const main=(m[1]+' '+m[3]).replace(/\s+/g,' ').replace(/\s*·\s*/g,' · ').trim();
 return [main,m[2].trim()];
}
function bucketsBlock(b) {
 const buckets=b.credit_buckets||[];
 if(!buckets.length) return '';
 return `<ul class="credit-buckets">${buckets.map(q=>{
  const den=Number(q.denominator);
  const hasDen=Number.isFinite(den)&&den>0;
  const note=String(q.note||'');
  const detail=/^当期剩余/.test(note)?(q.reset_label||q.expires_label||''):(note||q.reset_label||q.expires_label||'');
  // 单位必须和数字同一行：拆成块级小字后「积分」会自己掉到第二行，右侧就散成两截。
  const unitTxt=show(q.unit||b.balance?.unit||'积分');
  const tail=hasDen?` / ${formatNum(den)} ${unitTxt}`:` ${unitTxt}`;
  return `<li><div class="bucket-text"><b>${show(q.name)}</b>${detail?`<span class="tiny">${show(detail)}</span>`:''}</div><div class="bucket-value"><span class="num">${formatNum(q.value)}<small>${tail}</small></span></div></li>`;
 }).join('')}</ul>`;
}
function bucketReconcile(b){
 const buckets=b.credit_buckets||[];
 if(buckets.length<2) return '';
 const cur=Number(b.balance?.value);
 if(!Number.isFinite(cur)) return '';
 const sum=buckets.reduce((a,q)=>a+(Number(q.value)||0),0);
 const diff=cur-sum;
 if(Math.abs(diff)<0.5) return `<p class="tiny bucket-note">总积分 = 各分桶合计（${formatNum(sum)}）。能花的只有「会员订阅积分」那一行。</p>`;
 return `<p class="tiny bucket-note warn">总积分 <b>${formatNum(cur)}</b> ≠ 分桶合计 <b>${formatNum(sum)}</b>（相差 ${diff>0?'+':''}${formatNum(diff)}）。差额不并入任何一行；能花的只有「会员订阅积分」当期剩余。</p>`;
}
function collectorCard() {
 const c=state.collector;
 if(!c||!c.ok) return `<section class="card collector-card"><div class="head-split"><h2>采集状态</h2><span class="pill pill-gray">暂无记录</span></div><p class="small">还没有找到采集证据目录（scratch/collect）。</p></section>`;
 const ld=c.launchd||{};
 const fr=c.freshness||{};
 const stale=fr.stale===true;
 const stateLabel={running:'运行中','not running':'空闲（等待下次触发）'}[ld.state]||ld.state||'状态未知';
 const fmtAge=h=>h==null?'—':h<1?'不到 1 小时前':h<48?`${Math.round(h)} 小时前`:`${Math.round(h/24)} 天前`;
 const runAge=dir=>{
  if(!dir||dir.length<15) return '—';
  const t=new Date(+dir.slice(0,4),+dir.slice(4,6)-1,+dir.slice(6,8),+dir.slice(9,11),+dir.slice(11,13),+dir.slice(13,15)).getTime();
  if(!Number.isFinite(t)) return '—';
  return fmtAge((Date.now()-t)/3600000);
 };
 const triggerText=ld.trigger===true?'触发器已注册':ld.trigger===false?'触发器未注册':'触发器状态未知';
 const sch=ld.schedule||null;
 const nextLabel=sch?`下次 ${sch.next_fire_label}`:`每天 ${ld.next_run||'未注册'}`;
 const tzNote=sch&&sch.tz_differs?`本机 ${sch.local} · ${esc(sch.local_tz)}，等于北京 ${sch.beijing}`:null;
 // 「按点跑」有个前提：机器得醒着。但常开的台式机 sleep=0，本来就不会睡，
 // 这时要说的是「不休眠」，而不是去提醒一个不存在的风险。
 const pw=ld.power||{};
 const wakeText=pw.sleeps===false?'本机不休眠，常开即可':
   ld.wake_scheduled===true?'已设定时唤醒':ld.wake_scheduled===false?`本机 ${pw.system_sleep_minutes??'若干'} 分钟后休眠，无唤醒计划`:'唤醒计划未知';
 const powerNote=pw.autorestart===0?'断电后不自启':null;
 // 正在跑的这一轮账户数会一路涨，此时报「N 项待补」是误报。
 const running=c.in_progress===true;

 // 主位永远报「最近一次完整采集」：新鲜度、守门、账户覆盖全以它为准。
 // 一轮 `--only workbuddy` 的冒烟如果占了主位，界面会显示「1/15」，
 // 看起来像例行采集坏了——而 16/16 的那轮其实还在，只是被挤到了脚注。
 const lc=c.last_complete||null;
 const showComplete=!!(lc&&lc.dir&&lc.dir!==c.run_dir);
 const headLabel=lc?(lc.label||lc.dir):(c.run_label||c.run_dir||'—');
 const headAge=lc?fmtAge(fr.age_hours):runAge(c.run_dir);
 const headAccounts=lc?(lc.accounts==null?'—':lc.accounts):c.accounts;
 const headVerified=lc?(lc.verified==null?'—':lc.verified):c.verified;
 const headUnverified=lc?((lc.accounts||0)-(lc.verified||0)):c.unverified;
 // 每日轮的 attempted 还数了账单页和订阅页（+5），分母却只数额度账户，
 // 直接印会得到「21/16 已尝试」——看起来像账算错了。封顶到分母。
 const headCov=lc&&lc.attempted!=null&&lc.configured?`（${Math.min(lc.attempted,lc.configured)}/${lc.configured} 已尝试）`:'';

 // 最新那轮是否残缺，以及残缺的原因。冒烟测试和真断在半路要分开说。
 const partial=c.complete===false&&!running;
 const smoke=Array.isArray(c.only)&&c.only.length?`--only ${c.only.join(',')}`:null;
 // 三种口径分开写，别让「1/15」被读成「额度只采到一个」：
 //   partial（定向采集）→ 本来就只跑这几个账户；
 //   single（只有一个账户的证据）→ 单账户试跑或旧轮次没记 --only；
 //   short（试了多个却没试全）→ 才是真的断在半路。
 const tierName=c.tier&&c.tier!=='daily'?`${c.tier_label||c.tier}轮`:'分档轮';
 // 分档轮不是残缺：它本来只跑自己那几档（额度页 / 账单页），complete 恒为 false。
 // 说成「不算一次完整采集」会被读成「又断了一轮」，每小时重建一次焦虑。
 const tierCov=c.configured>0?`${Math.min(c.attempted??0,c.configured)}/${c.configured} 个账户`:`${c.attempted??'—'} 个账户`;
 const partialNote=partial?(c.scope==='tiered'
   ?`最近一轮 ${esc(c.run_label||c.run_dir||'—')} 跑的是${esc(tierName)}（${esc(tierCov)}，只刷余额、不读账单和桌面 App）；完整采集与新鲜度仍以上面那行为准。`
   :c.scope==='single'
   ?`${showComplete?'之后 ':''}${esc(c.run_label||c.run_dir||'这一轮')} 只有 1 个账户的采集证据${smoke?`（${esc(smoke)}）`:''}，不是一轮完整采集。其余 ${Math.max(0,(c.configured||0)-1)} 个账户的余额沿用 ${esc(c.last_complete_label||'上一次完整采集')}，没有失效；守门不会把它当成「今天已采过」，下次照常跑。`
   :`${showComplete?'之后 ':'最近 '}${esc(c.run_label||c.run_dir||'这一轮')} 只跑了 ${tierCov}${smoke?`（${esc(smoke)}）`:''}，不算一次完整采集；守门不会把它当成「今天已采过」，下次照常跑。`):null;

 // 覆盖率才是「所有账号是否都在采集」的答案：尝试过 ≠ 读到了。
 const cover=c.coverage||{};
 const pendingAcc=cover.pending||[];
 const coverText=cover.total?`${cover.verified}/${cover.total} 个账户有余额`:'账户覆盖未知';
 // 停用/新增账户后，上一轮的分母和当前配置对不上，这两个数字摆在一起必须解释，
 // 否则「16 个账户」和「15/15」看起来像自相矛盾。
 // 漂移要拿**卡片主位那个数**比：主位是「最近一次完整采集」，它的分母是
 // 当时启用的账户数（16）；拿最新那轮（--only 冒烟，configured 也是 15）去比，
 // 永远相等，于是「16 个账户」和「覆盖 15/15」就这么并排放着没人解释。
 const headCfg=lc?(lc.configured??null):(c.configured??null);
 const cfgDrift=headCfg&&cover.total&&headCfg!==cover.total
  ?`当时按 ${headCfg} 个启用账户跑，现在启用 ${cover.total} 个：配置在这之后改过，下一轮按新的算。`:null;
 const holes=c.unfinished||[];
 const fullAgeText=fmtAge(fr.age_hours);
 // 残缺轮不改 pill：只要最近一次完整采集还是新鲜的、账户都读到了，状态就是绿的。
// 「有一轮没采全」是过程信息，写在下面一行小字里，不该顶掉「全部账户已核验」。
 const headPill=running?pill('采集中','pill-gray'):stale?pill('数据超期','pill-red'):pendingAcc.length?pill(`${pendingAcc.length} 个账户没读到余额`,'pill-amber'):pill('全部账户已核验','pill-green');
 return `<section class="card collector-card"><div class="head-split"><h2>采集状态</h2>${headPill}</div>
 <div class="collector-grid">
  <div><span class="tiny">${showComplete?'最近一次完整采集':'最近一次采集'}</span><b class="num">${esc(headLabel)}</b><span class="tiny">${esc(headAge)} · ${headAccounts} 个账户${headCov} · 已核验 ${headVerified}${headUnverified?` · 未核验 ${headUnverified}`:''}${c.not_logged&&!lc?` · 未登录 ${c.not_logged}`:''}</span></div>
  <div><span class="tiny">抽取方式</span><b>${c.used_agent?'规则 + 模型兜底':'纯规则'}</b><span class="tiny">${c.learned_rules?`已固化 ${c.learned_rules} 条自学习规则`:'暂无自学习规则'}</span></div>
  <div><span class="tiny">每天例行</span><b>${esc(nextLabel)}</b><span class="tiny">${tzNote?esc(tzNote)+'<br>':''}launchd ${ld.loaded?'已加载':'未加载'} · ${esc(triggerText)} · ${esc(stateLabel)}${ld.last_exit?` · 上次退出 ${esc(ld.last_exit==='(never exited)'?'从未运行':ld.last_exit==='0'?'0（正常）':ld.last_exit)}`:''}<br>${esc(wakeText)}${powerNote?` · ${esc(powerNote)}`:''}</span></div>
 </div>${running?`<p class="small">这一轮正在跑，${c.accounts} 个账户的数字会一路变；跑完再看待补清单更准。</p>`:''}${partialNote?`<p class="tiny">${partialNote}</p>`:''}${!running&&stale?`<p class="small stale-note">本应 ${esc(fr.due_label||'')} 前完成一轮采集，但最近一次完整采集是 ${esc(c.last_complete_label||c.run_label||'—')}（${esc(fullAgeText)}）。下面的余额可能已经变了，按「未核验」看待更稳妥。</p>`:''}${!running&&holes.length?`<p class="tiny">另有 ${holes.length} 轮没跑完、未计入：${esc(holes.map(h=>`${h.run_dir.slice(9,11)}:${h.run_dir.slice(11,13)}（${h.accounts} 个账户）`).join(' / '))}</p>`:''}${!running&&cover.total?`<p class="tiny">账户覆盖：${esc(coverText)}${pendingAcc.length?` · 待处理：${esc(pendingAcc.map(a=>a.name).join(' / '))}`:' · 每个启用账户都有余额数字'}${cfgDrift?` · ${esc(cfgDrift)}`:''}</p>`:''}</section>`;
}

// 「百分比」是个单位名，不是能跟在数字后面的词：`100 百分比` 不成立，写 `100%`。
function pctUnit(b){return String(b?.balance?.unit||'').indexOf('百分比')>=0;}
// 套餐名去掉括注：`Free（购买积分页标注为当前套餐）` 后半截是证据，不是名字。
// `已登录，套餐与额度未核验` 这类是状态不是套餐，宁可不写。
function planLabel(b){
 const raw=String(b.plan||'').replace(/[（(][^）)]*[）)]/g,'').trim();
 if(!raw||/未核验|未在|已登录/.test(raw)) return null;
 // 11 个字符会把「Google AI Pro」切成「Google AI P…」。宽一点点，超长的
 // 交给 CSS 的 ellipsis——那边至少不会切在词中间。
 return raw.length>18?raw.slice(0,18)+'…':raw;
}
// 消费卡里的套餐名只是脚注，短一点；解析不出来的直接说「免费」，别把
// 「已登录，套餐名未在积分侧栏写明」这种采集备注塞进一行小结里。
function shortPlan(b){
  let raw=String(b.plan||'').replace(/[（(][^）)]*[）)]/g,'').trim();
  if(!raw||/未核验|未在|已登录/.test(raw)) return '免费';
  // 「Google AI Ultra」按 12 字硬切会变成「Google AI Ul…」——切在最关键的那一档上。
  // 少一个词反而全丢：这里先按「品牌 + 档位」压成短名，再考虑省略号。
  raw=raw.replace(/^Google AI (Plus|Pro|Ultra)$/,'Google $1');
  return raw.length>12?raw.slice(0,12)+'…':raw;
}
// 非付费账户没有「会员到期」这回事，只有套餐名和额度刷新日。所以付费卡那一行
// 换成「套餐 / 额度刷新」两行，其余结构完全一样——整页只留一种卡片，
// 不必再单开一块「其他账户」。日期照官方页原样，未标时区的不换算。
function freeFacts(b){
 const src=String(b.membership?.expires_at||b.membership?.renews_at||b.membership?.expires_label||b.membership?.renews_label||b.renewal_label||'');
 const iso=b.membership?.expires_at?String(b.membership.expires_at).slice(0,10):b.membership?.renews_at?String(b.membership.renews_at).slice(0,10):parseLooseDate(src);
 const isReset=/刷新|重置|reset/i.test(src);
 const isRenew=!b.membership?.expires_at&&!!b.membership?.renews_at;
 const d=iso?daysUntil(iso):null;
 // 套餐名已经在右上角标签里，不再占一行；没有日期就整块不渲染——
 // 「到期：未标注」这种空行既不提供信息，还把卡片撑高。
 if(!iso) return '';
 return `<dl class="sub-facts"><div><dt>${isRenew?'续订':isReset?'额度刷新':'到期'}</dt><dd><b>${show(iso)}</b><small>${d==null?'':`${d>=0?`还有 ${d} 天`:`已过 ${-d} 天`}${isReset?' · 官方页原样刷新日':''}`}</small></dd></div></dl>`;
}
// 到期与重置：原来只有「有积分批次」的账户各占一张全宽卡，即梦和 WorkBuddy 之外的
// 账户完全进不来。现在合成一条时间轴，谁有**可靠日期**谁就进来。
//
// 可靠性门槛（这里最容易造假，宁可少一条）：
//   - 积分批次：有 expires_at，或 label 里能解析出具体日期；
//   - 会员到期：membershipExpiry() 能解析，且不是「重置 / 刷新 / 每周 / 每月」；
//   - 用量窗口的 reset_label **不进时间轴**：那是「约 17 小时后」这种相对说法，
//     基准是核验那一刻而不是今天，硬解析会得出早就过期的假事件。
function expiryEvents(items) {
 const events=[];
 // t 是排序/时间轴锚点（只有日期的事件落在当天 00:00），at 才是真正的到期瞬间
 // （只有日期时取当天 23:59：那天的额度当天都还能用）。precise 表示 at 有钟点。
 const add=(iso,kind,name,detail,value,unit,dl,extra)=>{
  const t=dl?dl.at:Date.parse(iso+'T00:00:00+08:00');
  if(!Number.isFinite(t)) return;
  const at=dl?dl.at:Date.parse(iso+'T23:59:59+08:00');
  events.push({t,iso:iso||shDay(new Date(t).toISOString()),kind,name,detail,value,unit,
   at:Number.isFinite(at)?at:t,precise:!!(dl&&dl.precise),...(extra||{})});
 };
 for(const b of items||[]){
  const ex=membershipExpiry(b);
  // 自动续费开着的到期日不是「到期」，是「扣款日」。同一个日期用错标签，
  // 时间轴上就会多出一条根本不需要处理的「会员到期」。
  const auto=b.membership?.auto_renew===true;
  if(ex&&ex.iso){
   const dl=deadlineFromText(b.membership?.expires_at)||deadlineFromText(b.membership?.expires_label);
   add(ex.iso,auto?'自动扣款':'会员到期',b.name,ex.label,null,null,dl,{itemId:b.id});
  }
  for(const q of quotaBatches(b)){
   // 剩 0 的桶没有「作废」可言：套餐基础积分常常已用满、余额 0，
   // 照原样列出会变成一行「0 积分到期」，只是噪声。
   if(q.value!=null && Number(q.value)<=0) continue;
   // 重置时刻优先：LibTV 的桶写着「随会员到期」（2026-04-02），但真正会动的是
   // 页面那句「会员订阅积分 60,520 · 2027/01/02 08:00 重置」。只看到期日，
   // 这条就会从 Attention 里彻底消失——用户问「为什么 30 天内没有 LibTV」就是它。
   const reset=String(q.reset_label||'');
   const label=String(reset||q.expires_label||'');
   const iso=q.expires_at?String(q.expires_at).slice(0,10):parseLooseDate(label);
   // 「套餐刷新」是回满，不是作废——用同一个「积分失效」标签会把两件事说成一件事。
   const dl=deadlineFromText(reset)||deadlineFromText(q.expires_at)||deadlineFromText(q.expires_label);
   const kind=reset?'积分重置':(/刷新|重置/.test(label)?'套餐刷新':'积分失效');
   add(iso,kind,b.name,label,q.value,q.unit||b.balance?.unit||'积分',dl,{itemId:b.id,bucket:q.bucket});
  }
  for(const q of (b.credit_buckets||[])){
   if(q.value!=null && Number(q.value)<=0) continue;
   const label=String(q.reset_label||q.expires_label||'');
   const iso=q.expires_at?String(q.expires_at).slice(0,10):parseLooseDate(label);
   if(!iso) continue;
   const dl=deadlineFromText(q.reset_label)||deadlineFromText(q.expires_at)||deadlineFromText(label);
   // 当期剩余积分的「重置」是窗口到期清零，不是套餐回满。例如「1000 / 2000 于某日重置」
   // 必须进 Attention，不能标成刷新而漏掉。
   // 不用「额度重置」这个词：时间轴校验把用量窗口的「额度重置」排除在外，
   // 以免相对重置说明被硬解析成假事件。有绝对日期的积分桶用「积分重置」。
   const kind=/重置/.test(label)?'积分重置':/刷新/.test(label)?'套餐刷新':'积分失效';
   const den=Number(q.denominator);
   const val=Number(q.value);
   const extra={itemId:b.id,bucket:q.name};
   if(Number.isFinite(den)&&den>0) extra.denominator=den;
   add(iso,kind,b.name,label,val,q.unit||b.balance?.unit||'积分',dl,extra);
  }
 // 额度窗口重置故意不在这里生成：时间轴只收「可核验的绝对日期」，而重置说明
 // 常常是「约 2 天后」这种相对说法。它归 Attention 管（见 attentionEvents），
 // 因为那边有采集时刻 as_of 当锚点，能算准。
 }
 return events.sort((x,y)=>x.t-y.t||x.name.localeCompare(y.name));
}
function expiryTimeline(items) {
 const HORIZON=30, WEEKS=5;
 const events=expiryEvents(items);
 if(!events.length) return '';
 const today=Date.parse(shDay(new Date().toISOString())+'T00:00:00+08:00');
 const day=86400000;
 // 「还有几天」按日期算，不按时刻算：今天 13:56 到期的那条，四舍五入不该变成明天。
 const rel=e=>{ const d=daysUntil(e.iso); return d==null?0:d; };
 const past=events.filter(e=>rel(e)<0);
 const near=events.filter(e=>rel(e)>=0&&rel(e)<=HORIZON);
 const far=events.filter(e=>rel(e)>HORIZON);
 const tone={'积分失效':'pill-amber','额度重置':'pill-amber','积分重置':'pill-amber','套餐刷新':'pill-gray','会员到期':'pill-gray','自动扣款':'pill-accent'};
 const row=e=>{
  const d=rel(e);
  const when=d===0?'今天':d===1?'明天':d>0?`${d} 天后`:`${-d} 天前`;
  // 有钟点的连时刻一起写（11-29 / 13:56），只有日期的就只写日期——不编一个假钟点。
  const clock=e.precise&&Number.isFinite(e.at)?shClock(e.at):'';
  return `<div class="exp-row${d<0?' is-past':''}"><span class="exp-date num">${e.iso.slice(5)}${clock?`<i>${clock}</i>`:''}</span><span class="exp-when tiny">${when}</span><span class="exp-name" title="${show(zhDate(cnClock(e.detail||'')))}">${show(e.name)}</span>${pill(e.kind,tone[e.kind])}<span class="exp-val num">${e.value!=null?`${formatNum(e.value)}<small> ${show(e.unit)}</small>`:''}</span></div>`;
 };
 const buckets=Array.from({length:WEEKS},(_,i)=>near.filter(e=>Math.floor(rel(e)/7)===i).length);
 const maxN=Math.max(1,...buckets);
 const bars=buckets.map((n,i)=>{
  const start=new Date(today+i*7*day);
  // 周标签要按北京时间取，toISOString 是 UTC——会整体早一天（11-22 显示成 11-21）。
  return `<div class="exp-week"><span class="exp-week-n num${n?'':' zero'}">${n||''}</span><i style="height:${n?Math.max(10,Math.round(100*n/maxN)):2}%"></i><b>${shDay(start.toISOString()).slice(5)}</b></div>`;
 }).join('');
 const head=[`未来 ${HORIZON} 天 ${near.length} 件`,far.length?`更远 ${far.length} 件`:null,past.length?`已过期 ${past.length} 件`:null].filter(Boolean).join(' · ');
 return `<section class="card expiry-board">
 <div class="head-split"><h2>到期与重置</h2><span class="tiny">${head}</span></div>
 <p class="tiny">五件事分开标：<b>积分失效</b>是分批作废、<b>额度重置</b>是窗口到期清零（还剩多少会一起标出）、<b>套餐刷新</b>是积分回满、<b>会员到期</b>是订阅结束、<b>自动扣款</b>是已开自动续费（那天扣钱，不用手动续）。日期照官方页原样，未标时区的不换算。</p>
 ${near.length?`<div class="exp-weeks" role="img" aria-label="未来 ${WEEKS} 周每周件数：${buckets.map((n,i)=>`第 ${i+1} 周 ${n} 件`).join('，')}">${bars}</div>`:''}
 ${near.length?`<div class="exp-list">${near.map(row).join('')}</div>`:'<p class="small">未来 30 天没有可核验的到期事件。</p>'}
 ${far.length?`<details class="disclosure"><summary>更远 ${far.length} 件（30 天以外）</summary><div class="disclosure-body"><div class="exp-list">${far.map(row).join('')}</div></div></details>`:''}
 ${past.length?`<details class="disclosure"><summary>已过期 ${past.length} 件（积分已作废或已刷新）</summary><div class="disclosure-body"><div class="exp-list">${past.map(row).join('')}</div></div></details>`:''}
 </section>`;
}
// ── 指挥舱 ─────────────────────────────────────────────────────────
// 这里只放能核对的东西：采集窗口里真实存在过的余额快照、按单位的存量结构、
// 以及「有变化」的账户消耗速率。
//
// 「花销曲线」故意留空：账本里没有任何订阅价格或账单金额字段，余额下跌不等于
// 花了多少钱（订阅额度月底回满、按量账户会充值）。缺数据就写缺，不画一根
// 看起来很像那么回事的假曲线。
function sparkline(points){
 const vals=(points||[]).map(p=>Number(p[1])).filter(Number.isFinite);
 if(vals.length<2) return '';
 const w=132,h=30,pad=3;
 const min=Math.min(...vals),max=Math.max(...vals),span=(max-min)||1;
 const step=(w-pad*2)/(vals.length-1);
 const d=vals.map((v,i)=>`${i?'L':'M'}${(pad+i*step).toFixed(1)},${(h-pad-(v-min)/span*(h-pad*2)).toFixed(1)}`).join(' ');
 return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><path d="${d}"/></svg>`;
}
function unitText(u){return String(u||'').indexOf('百分比')>=0?'%':String(u||'');}
// 同一单位才画在一起，而且**不写合计**：WorkBuddy 的积分和即梦的积分不通用，
// 把 27,000 + 8,745 加成一个「总积分」是假的。条长只在组内可比。
//
// 只有一个账户的单位（%、GB、大积分）不画条：独苗永远满格，没有信息量，
// 还白白占掉三行高度。它们并成一句话，把位置留给真正能比较的两组。
function stockGroups(items){
 const groups=new Map();
 for(const b of items||[]){
  const a=b.balance||{};
  if(a.status!=='已核验') continue;
  const v=Number(a.value);
  if(!Number.isFinite(v)) continue;
  const unit=unitText(a.unit)||'未标单位';
  if(!groups.has(unit)) groups.set(unit,[]);
  groups.get(unit).push({name:b.name,value:v});
 }
 if(!groups.size) return '<p class="small">没有已核验的余额可画。</p>';
 const multi=[...groups.entries()].filter(([,list])=>list.length>1);
 const solo=[...groups.entries()].filter(([,list])=>list.length===1);
 const blocks=multi.map(([unit,list])=>{
  const sorted=list.slice().sort((x,y)=>y.value-x.value);
  const max=Math.max(...sorted.map(x=>Math.abs(x.value)),1);
  return `<div class="stock-group">
   <div class="stock-head"><b>${show(unit)}</b><span class="tiny">${sorted.length} 个账户 · 组内可比，不与其他单位换算</span></div>
   ${sorted.map(x=>{
    const neg=x.value<0;
    const w=neg?0:Math.max(1.5,100*x.value/max);
    return `<div class="stock-row">
     <span class="stock-line"><span class="stock-name" title="${show(x.name)}">${show(x.name)}</span><span class="stock-val num${neg?' neg':''}">${formatNum(x.value)}</span></span>
     <span class="stock-track">${neg?'<i class="neg"></i>':`<i style="width:${w.toFixed(1)}%"></i>`}</span>
    </div>`;
   }).join('')}
  </div>`;
 }).join('');
 const soloLine=solo.length?`<p class="stock-solo tiny">另有 ${solo.length} 个账户各占一种单位，彼此不可比、不画条：${solo.map(([unit,list])=>`${show(list[0].name)} ${formatNum(list[0].value)}${unit==='%'?'%':' '+show(unit)}`).join('、')}。</p>`:'';
 return blocks+soloLine;
}
// 只列窗口内真的变过的账户。其余账户余额一动不动，说明页面显示的是套餐固定额度，
// 不按用量递减——那不是「没有消耗」，是「这个工作台看不到它的消耗」。
function spendList(series){
 const movers=(series||[]).filter(s=>Math.abs(Number(s.delta))>0.004);
 if(!movers.length) return '<p class="small">窗口内没有账户余额发生变化。</p>';
 const byId=new Map(((state.billing||{}).items||[]).map(b=>[b.id,b]));
 const rows=movers.map(s=>{
  const first=Number(s.points[0][1]);
  const rel=Math.abs(first)>0?Math.abs(Number(s.delta))/Math.abs(first):0;
  const b=byId.get(s.id)||{};
  const a=b.balance||{};
  const cur=a.status==='已核验'?Number(a.value):Number(s.points[s.points.length-1][1]);
  const rate=Number(s.per_day);
  const days=rate<0&&cur>0?Math.round(cur/-rate):null;
  const u=unitText(s.unit);
  const down=Number(s.delta)<0;
  return {rel,html:`<div class="spend-row">
   <span class="spend-name" title="${show(s.name)}">${show(s.name)}</span>
   ${sparkline(s.points)}
   <span class="spend-delta num ${down?'':'gain'}">${down?'':'+'}${formatNum(s.delta)}<small>${show(u)}</small></span>
   <span class="spend-eta tiny">${days!=null?`<b class="${days<=30?'warn':''}">约 ${days} 天见底</b>`:rate>0?'额度在增加':'—'}</span>
  </div>`};
 }).sort((x,y)=>y.rel-x.rel);
 return `<div class="spend-list">${rows.map(r=>r.html).join('')}</div>`;
}
function cockpitCard(){
 const items=((state.billing||{}).items||[]).filter(b=>!b.hidden);
 const sp=state.spend||{};
 const known=items.filter(b=>b.balance?.status==='已核验');
 const overdrawn=known.filter(b=>Number(b.balance.value)<0);
 const events=expiryEvents(items);
 const today=Date.parse(shDay(new Date().toISOString())+'T00:00:00+08:00');
 const soon=events.filter(e=>{const d=Math.round((e.t-today)/86400000);return d>=0&&d<=30;});
 // 30 天内的积分批次失效有 10 件，但那是「什么时候回满/作废」的说明，不是要动手的事。
 // 「需要处理」只数透支和会员到期——把批次也算进去，KPI 就变成噪音。
 // 自动扣款（kind='自动扣款'）同样不算：那天的事是银行扣钱，不是我给你发任务。
 const memberDue=soon.filter(e=>e.kind==='会员到期');
 const series=sp.series||[];
 const movers=series.filter(s=>Math.abs(Number(s.delta))>0.004);
 const win=sp.window||{};
 const cost=sp.cost||{};
 const unpriced=cost.unpriced_accounts||[];
 const kpi=(label,num,note,tone)=>`<div class="kpi${tone?` is-${tone}`:''}"><span class="kpi-label">${show(label)}</span><b class="kpi-num num">${num}</b><span class="kpi-note">${note}</span></div>`;
 return `<section class="card cockpit">
 <div class="head-split"><h2>指挥舱</h2><span class="tiny">${win.hours?`数据窗口 ${show(String(win.from).slice(5,16).replace('T',' '))} → ${show(String(win.to).slice(5,16).replace('T',' '))}（${win.hours} 小时 · ${sp.runs||0} 轮${sp.example?'示例':'快照'}）`:'还没有采集历史，只能看当前快照'}</span></div>
 <div class="cockpit-kpi">
  ${kpi('账户',items.length,`${known.length} 个余额已核验`,known.length===items.length?'ok':null)}
  ${kpi('需要处理',overdrawn.length+memberDue.length,`${overdrawn.length} 个透支 · ${memberDue.length} 个会员 30 天内到期`,(overdrawn.length+memberDue.length)?'warn':'ok')}
  ${kpi('窗口内余额在变',`${movers.length}<em>/${items.length}</em>`,movers.length?'其余显示的是套餐固定额度，不按用量递减':'没有账户在减少')}
  ${kpi('采集窗口',`${win.hours||0}<em>h</em>`,`${sp.runs||0} 轮快照，单账户最多 ${Math.max(0,...series.map(s=>s.points.length))} 个采样点`)}
 </div>
 <div class="cockpit-body">
  <div class="cockpit-col"><div class="col-head"><h3>存量结构</h3><span class="tiny">按单位分组</span></div><div class="stock-groups">${stockGroups(items)}</div></div>
  <div class="cockpit-col"><div class="col-head"><h3>消耗与见底</h3><span class="tiny">只列窗口内真的动过的账户</span></div>${spendList(series)}<p class="tiny cockpit-note">其余 ${Math.max(0,items.length-movers.length)} 个账户在这个窗口里余额一动不动——它们显示的是套餐固定额度或月度上限，不按用量递减，所以这里看不出真实消耗。「约 N 天见底」是按窗口内日均速度线性外推，不是预测。</p>
   <div class="cockpit-cost">
    <div class="cost-head"><b>月度花销与现金池</b>${pill('缺数据','pill-amber')}</div>
    ${(()=>{const cash=cashPoolSummary(items);return `<p class="small"><b>按量现金余额</b>：${cash.usd?`$${formatNum(cash.usd)}`:''}${cash.usd&&cash.cny?' + ':''}${cash.cny?`¥${formatNum(cash.cny)}`:''}（${show([...cash.usdList,...cash.cnyList].join(' · ')||'暂无')}）</p>`;})()}
    <p class="small">${show(cost.reason||'账本里没有订阅价格字段，算不出固定月费花销。')}</p>
    <p class="tiny">待补价格的付费订阅（${unpriced.length} 个）：${unpriced.length?show(unpriced.join('、')):'无'}。</p>
   </div>
  </div>
 </div>
</section>`;
}

function billingLedgerRow(b){
 const a=b.balance||{};const verified=a.status==='已核验';const overdrawn=verified&&Number(a.value)<0;
 const mem=membershipExpiry(b);
 const plan=planLabel(b);
 // 到期日只是日期；「到期」还是「自动扣款」是两件事。不标出来，用户看到
 // 「会员至 12-08」只能自己猜那天要不要动手。
 const autoRenew=b.membership?.auto_renew===true;
 const nonModelTag=b.category==='非模型'?pill('非模型订阅','pill-gray'):'';
 const payTag=b.paying===true?pill('付费','pill-accent')
  :(b.paying==null?pill('付费待核验','pill-gray'):pill('免费/按量','pill-gray'));
 const traffic=trafficUsage(b);
 const winNow=usageResetDeadline(b);
 const balMain=verified
  ? (traffic
   ? `<b class="num ledger-bal">已用 ${formatNum(traffic.used)}</b> <span class="tiny">/ ${formatNum(traffic.den)} ${show(traffic.unit)}</span><span class="tiny"> · 剩余 ${formatNum(traffic.rem)}</span>`
   : `<b class="num ledger-bal${overdrawn?' negative':''}">${formatNum(a.value)}</b> <span class="tiny">${show(unitText(a.unit))}</span>${overdrawn?` ${pill('已透支','pill-red')}`:''}`)
  :`<span class="tiny">${a.status==='历史记录'?`上次 ${formatNum(a.value)} ${show(unitText(a.unit))}`:show(a.status||'余额待核验')}</span>`;
 const memIso=mem&&(typeof mem==='string'?mem:mem.iso||mem.date||'');
 const cycleDays=winNow?daysUntil(winNow.iso):null;
 const cycleLeft=winNow && (!winNow.precise||!Number.isFinite(winNow.at)||winNow.at-Date.now()>=72*3600e3)
  ?(cycleDays==null?'':cycleDays<=0?'今天':cycleDays===1?'明天':`${cycleDays} 天后`)
  :(winNow?humanLeft(winNow.at-Date.now()):'');
 // 有额度窗口时行首留给「还剩几天重置」，但订阅时间不能被挤掉——
 // 用户要的是「这笔钱什么时候再扣」，和额度回满是两件事。
 const planTag=memIso?` · ${mem&&mem.semantics==='renews'?'续订':'到期'} ${String(memIso).slice(5)}`:'';
 const cycleTxt=winNow
  ? `${cycleLeft}${traffic?'流量重置':'重置'}${planTag}`
  : (memIso?`${mem&&mem.semantics==='renews'?'续订':'会员至'} ${String(memIso).slice(0,10)}${autoRenew?' · 自动扣款':''}`:(b.renewal_label?cnClock(zhDate(String(b.renewal_label))).split(/[（(；;]/)[0]:'—'));
 const meterHtml=quotaFigure(b);
 // 核验来源原来只在废弃的卡片组件里渲染，账本表根本没显示——「未核验」的账户
 // 到底为什么没核出来，页面上无处可查。这里补上，且规则和卡片一致：
 // 已核验读 live_source_reason，未核验读当前 note（旧说明可能说的是上次的事）。
 const reason=verified?b.live_source_reason:(a.note||b.live_source_reason||'');
 const detailHtml=`<div class="ledger-detail">
  ${b.credit_buckets?.length?`<div class="bucket-list">${b.credit_buckets.map(q=>`<div class="bucket-row"><b>${show(q.name)}</b><span class="num">${formatNum(q.value)} ${show(q.unit||'')}</span><span class="tiny">${show(cnClock(zhDate(q.reset_label||q.expires_label||'')))}</span></div>`).join('')}</div>`:''}
  ${a.note&&reason!==a.note?`<p class="small">${show(cnClock(zhDate(a.note)))}</p>`:''}
  ${reason?`<p class="small">${show(cnClock(zhDate(reason)))}</p>`:''}
  ${memIso?`<p class="tiny">${mem.semantics==='renews'?'续订日':'到期日'}：${show(zhDate(String(memIso).slice(0,10)))}${mem.semantics==='renews'?(autoRenew?' · 自动扣款，服务继续':' · 页面未写自动续费，扣款前确认'):(autoRenew?' · 已开自动续费，那天自动扣款，不用手动续':' · 未读到自动续费，到期前需人工处理')}</p>`:''}
  <div class="ledger-detail-foot tiny"><span>账号：${show(b.account||'—')}</span><span>核验：${verifiedStamp(b.verification_checked_at||a.as_of)}</span>${b.manage_url?extLink(b.manage_url,b.manage_label||'管理页'):''}</div>
 </div>`;
 return `<div class="ledger-row${overdrawn?' is-overdrawn':''}">
  <div class="lr-main">
   <div class="lr-who"><div class="lr-name"><b>${show(b.name)}</b>${payTag}${nonModelTag}</div><span class="tiny">${show(plan)}</span></div>
   <div class="lr-bal">${balMain}</div>
   <div class="lr-meter">${meterHtml||'<span class="tiny">—</span>'}</div>
   <div class="lr-cycle tiny">${show(cycleTxt)}</div>
  </div>
  ${disclose('明细', detailHtml)}
 </div>`;
}
// ———— 领额度：今天该去领什么 ————
// 清单在 web/offers.js（人工维护），领取事实在 ~/.config/tokenbook/claims.json。
// 「翻篇」不存服务器：每个条目自己带 resetHour，按北京时间算当期键，算出来不同
// 就是没领。这样改钟点只动一行配置，不用迁数据。
const OFFER_CADENCE={
 daily:{label:'每天',rank:1},
 weekly:{label:'每周',rank:2},
 monthly:{label:'每月',rank:3},
 once:{label:'一次性',rank:4},
 always:{label:'长期免费',rank:5},
};

function bjShift(d){
 const t=d instanceof Date?d:new Date(d);
 return new Date(t.getTime()+8*3600e3);
}
function offerPeriodKey(o,when){
 const now=when instanceof Date?when:new Date(when);
 if(!Number.isFinite(+now)) return 'invalid';
 const cad=o.cadence||'daily';
 if(cad==='always') return 'always';
 if(cad==='once') return 'once';
 const shift=Number(o.resetHour)||0;
 // 厂商按自己的钟点翻篇：10 点重置的账户，早上 9 点还属于「昨天」。
 const x=bjShift(new Date(now.getTime()-shift*3600e3));
 const y=x.getUTCFullYear(), m=x.getUTCMonth()+1, d=x.getUTCDate();
 if(cad==='daily') return `d:${y}-${pad2(m)}-${pad2(d)}`;
 if(cad==='monthly') return `m:${y}-${pad2(m)}`;
 // 周按周一起算，用周一那天当键，比 ISO 周号好读也好算。
 const back=(x.getUTCDay()+6)%7;
 const mon=new Date(Date.UTC(y,m-1,d-back));
 return `w:${mon.getUTCFullYear()}-${pad2(mon.getUTCMonth()+1)}-${pad2(mon.getUTCDate())}`;
}
function claimOf(o){
 const items=(state.claims&&state.claims.items)||{};
 const rec=items[o.id];
 if(!rec) return {done:false,rec:null};
 if(o.cadence==='once'||o.cadence==='always') return {done:true,rec};
 return {done:offerPeriodKey(o,rec.at)===offerPeriodKey(o,new Date()),rec};
}
function offerNextReset(o,now){
 const cad=o.cadence;
 if(cad!=='daily'&&cad!=='weekly'&&cad!=='monthly') return null;
 const shift=Number(o.resetHour)||0;
 const x=bjShift(new Date((now instanceof Date?now:new Date()).getTime()-shift*3600e3));
 if(cad==='daily'){
  const next=Date.UTC(x.getUTCFullYear(),x.getUTCMonth(),x.getUTCDate()+1)+shift*3600e3-8*3600e3;
  return next;
 }
 if(cad==='weekly'){
  const back=(x.getUTCDay()+6)%7;
  const next=Date.UTC(x.getUTCFullYear(),x.getUTCMonth(),x.getUTCDate()-back+7)+shift*3600e3-8*3600e3;
  return next;
 }
 const next=Date.UTC(x.getUTCFullYear(),x.getUTCMonth()+1,1)+shift*3600e3-8*3600e3;
 return next;
}
function hoursUntil(ms,now){
 const diff=ms-(now instanceof Date?+now:Number(now));
 if(!Number.isFinite(diff)||diff<=0) return null;
 const h=Math.floor(diff/3600e3), m=Math.round((diff%3600e3)/60000);
 if(h>=24) return `${Math.floor(h/24)} 天后`;
 if(h>=1) return `${h} 小时${m?` ${m} 分`:''}后`;
 return `${m} 分钟后`;
}
function offerModeTag(o){
 // 被动发放不挂标签：那一行的「状态」列已经写着「自动发放 · 无需操作」，
 // 标题后面再挂一个同样的胶囊只是重复。
 if(o.mode==='auto') return {text:'自动签到',tone:'is-auto'};
 return null;
}
function renderFree(){
 // 金额统一两位小数：376.3 和 1.56 并排会显得一个没算完，一个算了。
 const yuan=n=>{const v=Math.round(n*100)/100;const i=Math.floor(v);const f=Math.round((v-i)*100);
  return formatNum(i)+(f?'.'+String(f).padStart(2,'0'):'');};
 const all=(typeof OFFERS!=='undefined'?OFFERS:[]).slice();
 const now=new Date();
 // 厂商写明的截止日过了，这一条就领不到了：不能还挂在「待领」里虚增金额，
 // 也不该给一颗点了也没用的勾选框。按北京时间的日期比，和翻篇用同一套钟。
 const todayKey=(()=>{const x=bjShift(now);return `${x.getUTCFullYear()}-${pad2(x.getUTCMonth()+1)}-${pad2(x.getUTCDate())}`;})();
 const isExpired=o=>!!o.deadline&&String(o.deadline)<todayKey;
 const groups=new Map();
 for(const o of all){
  const key=o.cadence||'daily';
  if(!groups.has(key)) groups.set(key,[]);
  groups.get(key).push(o);
 }
 const actionable=all.filter(o=>o.mode!=='passive'&&!isExpired(o));
 const pending=actionable.filter(o=>!claimOf(o).done);
 const waited=pending.filter(o=>o.worth!=null).reduce((s,o)=>s+Number(o.worth),0);
 const pendingWorth=pending.filter(o=>o.worth!=null).length;
 // 一个总数字会把「每月 ¥333」和「每天 ¥1.56」混成一句「今天白赚了 ¥393」。
 // 所以按翻篇节奏拆开写：大数字仍是待领合计，底下三格说清它由什么组成。
 const byCad={};
 for(const o of pending){ if(o.worth==null) continue; byCad[o.cadence||'daily']=(byCad[o.cadence||'daily']||0)+Number(o.worth); }
 const splitOrder=['daily','weekly','monthly','once'];
 const splitLine=splitOrder.filter(k=>byCad[k]>0).map(k=>`<span><i>${esc(OFFER_CADENCE[k].label)}</i><b class="num">≈¥${yuan(byCad[k])}</b></span>`).join('');
 const doneThis=actionable.filter(o=>claimOf(o).done);
 const autoOnes=all.filter(o=>o.mode==='auto');
 const appOnes=pending.filter(o=>o.mode!=='auto'&&o.app);
 // 下次翻篇只看「要领的」：被动发放的那几条（Cloudflare 早 8 点）也会重置，
 // 但重置了也不用你动手，把它的钟点当「下次翻篇」等于催人白跑一趟。
 const resetAt=Math.min(...actionable.map(o=>offerNextReset(o,now)).filter(v=>v!=null&&v>+now));
 const resetTxt=Number.isFinite(resetAt)?hoursUntil(resetAt,now):null;

 const row=(o)=>{
  const c=claimOf(o);
  const tag=offerModeTag(o);
  const worth=o.worth!=null?`≈¥${yuan(o.worth)}`:'—';
  const expired=isExpired(o);
  // 截止日原来算出来就没用了（`due` 从头到尾没进模板），于是「到 12-31」从来不显示。
  // 截止日只在门槛那一行说一次：过了就划掉，状态列只说「已过期」，不重复日期。
  const deadline=o.deadline
   ?`<span class="is-deadline${expired?' is-past':''}">到 ${esc(String(o.deadline).slice(5))}</span>`
   :'';
  const check=o.mode==='passive'
   ?`<span class="offer-check is-static" title="登录即发放，不需要点">·</span>`
   :expired
   ?`<span class="offer-check is-static" title="过了厂商写的截止日，现在领不到了">·</span>`
   :`<button type="button" class="offer-check${c.done?' is-done':''}${state.undoArm===o.id?' is-confirm':''}" data-claim="${esc(o.id)}" data-claim-done="${c.done?'1':'0'}" aria-pressed="${c.done?'true':'false'}" aria-label="${state.undoArm===o.id?'确认撤销':(c.done?'撤销':'标记已领')}">${state.undoArm===o.id?'?':(c.done?'✓':'')}</button>`;
  const when=o.mode==='passive'
   ?`<b>自动发放</b><span>无需操作</span>`
   :expired
    ?`<b class="is-expired">已过期</b><span>领不到了</span>`
    :c.done&&state.undoArm===o.id
     ?`<b class="is-undo">撤销？</b><span>再点一次确认</span>`
    :c.done&&c.rec
     ?`<b>${esc(c.rec.by==='auto'?'已自动领到':'已领')}</b><span>${esc(String(c.rec.at).slice(5,16).replace('T',' '))}</span>`
     :`<b class="is-pending">待领</b><span>${esc(OFFER_CADENCE[o.cadence||'daily'].label)}</span>`;
  return `<li class="offer-row${c.done?' is-done':''}${expired?' is-expired':''}">
   ${check}
   <div class="offer-main">
    <div class="offer-title"><b>${esc(o.vendor)}</b><span>${esc(o.title)}</span>${tag?`<em class="offer-flag ${tag.tone}">${esc(tag.text)}</em>`:''}</div>
    <div class="offer-meta">${(o.reqs||[]).map(r=>`<span>${esc(r)}</span>`).join('')}${o.api?`<span class="is-api">可当 API</span>`:''}${deadline}<span class="is-verify">${esc(o.verify||'')} 核实</span></div>
   </div>
   <div class="offer-when">${when}</div>
   <div class="offer-worth num${o.worth==null?' is-none':''}" title="${esc(o.basis||'')}">${worth}</div>
   ${o.app&&o.mode!=='passive'
     ?(o.summon
       ?`<button type="button" class="offer-go is-app" data-summon="${esc(o.summon)}" data-offer="${esc(o.id)}" title="替你走完前面几步，把${esc(o.app)}的签到面板推到前台">打开签到</button>`
       :`<button type="button" class="offer-go is-app" data-open-app="${esc(o.app)}" title="在 ${esc(o.app)} 客户端里领，网页上点不到">打开</button>`)
     :`<a class="offer-go" href="${esc(o.url)}" target="_blank" rel="noopener noreferrer">${o.mode==='passive'?'看额度':'去领'}</a>`}
  </li>`;
 };

 const section=(key)=>{
  const list=groups.get(key)||[];
  if(!list.length) return '';
  const meta=OFFER_CADENCE[key];
  const open=list.filter(o=>o.mode!=='passive'&&!isExpired(o)&&!claimOf(o).done).length;
  const sum=list.filter(o=>o.worth!=null&&o.mode!=='passive'&&!isExpired(o)&&!claimOf(o).done).reduce((s,o)=>s+Number(o.worth),0);
  // 一组一次点完：每天那组有 7 颗要领，一颗颗点是这个页面最重复的动作。
  // 被动发放与过期的行本来就没有勾选框，所以这里数出来的 open 就是能一起标的数量。
  const bulk=open>1
   ?`<button type="button" class="offer-bulk" data-claim-all="${esc(key)}">${open} 项一起标为已领</button>`
   :'';
  return `<section class="offer-group"><div class="offer-group-head"><h2>${esc(meta.label)}</h2><div class="offer-group-tail"><span class="tiny">${list.length} 项${open?` · ${open} 项待领`:''}${sum>0?` · 折算 ≈¥${yuan(sum)}`:''}</span>${bulk}</div></div><ul class="offer-list">${list.map(row).join('')}</ul></section>`;
 };

 const autoLine=autoOnes.length
  ?`<div class="offer-auto-note"><b>自动签到</b>${autoOnes.map(o=>`<span>${esc(o.vendor)}</span>`).join('')}<i>由采集器在每天 09:00 代点，结果写回本页；没成功就退回手动。</i></div>`
  :'';

 return `${compactLead('福利','厂商每天送的额度散在十几个后台里。这页只收用得上的：今天该领哪几个、折算多少钱、门槛是什么。','福利')}
 <div class="free-board">
  <div class="free-hero">
   <div class="free-hero-main">
    <div class="cost-label">今天还能领</div>
    <div class="free-total num"><span class="tilde">≈</span>¥${yuan(waited)}</div>
    <div class="free-sub">${pending.length?`<b>${pending.length}</b> 项待领`:''}${pendingWorth?` · 其中 ${pendingWorth} 项可折算`:''}${appOnes.length?` · ${appOnes.length} 项要开客户端`:''}</div>
    ${splitLine?`<div class="free-split">${splitLine}</div>`:''}
   </div>
   <div class="free-hero-side">
    <div><span>已领</span><b class="num">${doneThis.length}<i>项</i></b></div>
    <div><span>全部收录</span><b class="num">${all.length}<i>条</i></b></div>
    <div><span>下次翻篇</span><b class="num is-text">${resetTxt?esc(resetTxt):'—'}</b></div>
   </div>
  </div>
  ${autoLine}
  ${pending.length?'':`<div class="free-clear"><b>今天都领完了</b><span>下一个翻篇 ${resetTxt||'明天'}，不用再管。</span></div>`}
  ${['daily','weekly','monthly','once','always'].map(section).join('')}
  <p class="tiny free-foot">金额只算能说清单价的：只限产品内使用的积分不折成人民币，免得把「今天白赚了钱」当真。核实日是从厂商官方页读到的日期；过了厂商写的截止日就变灰、不再计入待领，条目本身留在清单里方便回看。</p>
 </div>`;
}
function renderBilling() {
 const all=state.billing.items||[];
 const items=all.filter(b=>!b.hidden);
 const hiddenCount=all.length-items.length;
 const subscribed=items.filter(b=>b.paying===true);
 const freebies=items.filter(b=>b.paying===false);
 // paying 为 null 是「还没读到套餐页」：既不能算付费，也不能算免费。
 // 初始化生成的账本条目全是这一种，混进「免费」就是替用户下结论。
 const unverifiedPay=items.filter(b=>b.paying==null);
 const modelSubs=subscribed.filter(b=>b.category!=='非模型');
 const nonModel=items.filter(b=>b.category==='非模型');
 const checked=verifiedStamp(state.billing.verified_at);
 const known=items.filter(b=>b.balance?.status==='已核验');
 const pending=items.filter(b=>b.balance?.status!=='已核验');
 const rollingIds=new Set(rollingPools(items).map(p=>p.id));
 const exp30List=expiring30dByAccount(items);
 const exp30Ids=new Set(exp30List.map(e=>e.id));
 const cash=cashPoolSummary(items);
 const cashStr=[cash.usd?`$${formatNum(cash.usd)}`:null,cash.cny?`¥${formatNum(cash.cny)}`:null].filter(Boolean).join(' + ')||'—';
 const filter=state.billingFilter||'全部';
 const query=(state.billingQuery||'').trim().toLowerCase();
 const infoScore=b=>(b.credit_buckets?.length||0)*3
   +(b.usage_windows?.length||0)*2+(b.quota_denominator?1:0)+(membershipExpiry(b)?1:0);
 const matchFilter=b=>
  filter==='付费'?b.paying===true:
  filter==='滚动池'?rollingIds.has(b.id):
  filter==='30天过期'?exp30Ids.has(b.id):
  filter==='免费'?b.paying===false:
  filter==='付费未核验'?b.paying==null:
  filter==='非模型'?b.category==='非模型':
  filter==='待补'?b.balance?.status!=='已核验':true;
 const haystack=b=>[b.name,b.vendor,b.account,b.plan,b.payment_status].filter(Boolean).join(' ').toLowerCase();
 const cards=items.filter(b=>matchFilter(b)&&(!query||haystack(b).includes(query)))
  .slice().sort((x,y)=>infoScore(y)-infoScore(x));
 const pendingNames=pending.map(b=>b.name).join('、');
 const filters=[['全部',`全部 ${items.length}`],['付费',`付费 ${subscribed.length}`],['滚动池',`5h/周滚动 ${rollingIds.size}`],['30天过期',`30天有过期 ${exp30Ids.size}`],['免费',`免费 ${freebies.length}`],['非模型',`非模型 ${nonModel.length}`]];
 if(pending.length) filters.push(['待补',`待补 ${pending.length}`]);
 if(unverifiedPay.length) filters.push(['付费未核验',`付费未核验 ${unverifiedPay.length}`]);
 const col=state.collector;
 const staleCol=col&&col.freshness&&col.freshness.stale;
 return `${compactLead('额度与账本','上层看 5 小时/周滚动池与 30 天到期雷达，下层一张表扫完所有账户余额与重置周期。')}
 <div class="status-ribbon">
  <div class="ribbon-cell"><span class="tiny">账户与核验</span><b class="num">${items.length} 个</b><span class="tiny">${subscribed.length} 个付费 · ${modelSubs.length} 个与模型相关 · ${known.length} 已核验</span></div>
  <div class="ribbon-cell"><span class="tiny">按量现金池</span><b class="num">${cashStr}</b><span class="tiny">跨平台余额已分币种汇总</span></div>
  <div class="ribbon-cell"><span class="tiny">30 天有过期/重置</span><b class="num">${exp30List.length} 账户</b><span class="tiny">${exp30List[0]?`最近 ${show(exp30List[0].name)} ${exp30List[0].nearest.slice(5)}`:'未来 30 天无过期'}</span></div>
  <div class="ribbon-cell"><span class="tiny">数据核验</span><b class="num ${staleCol?'tone-fail':''}">${staleCol?'数据超期':'正常'}</b><span class="tiny">核验 ${checked}</span></div>
 </div>
 <div class="summary-line" style="display:none"><span><b class="num">${items.length}</b> 个账户</span><span>${subscribed.length} 个付费 · ${modelSubs.length} 个与模型相关</span><span>${known.length} 个余额已核验</span><span class="summary-link" data-filter="billingFilter" data-value="待补" title="${esc(pendingNames||'无')}">${pending.length} 个余额待补</span></div>
 <div class="exec-split">
  ${rollingPoolsBoard(items,false)}
  ${expiry30dRadar(items,false)}
 </div>
 <section class="card ledger-card">
  <div class="section-kicker">03 / FULL LEDGER</div>
  <div class="head-split"><div><h2>全量账户账本</h2><p class="tiny">当前 ${cards.length} / ${items.length} 个账户 · 点右侧「明细」查看积分分桶与官网入口</p></div><span class="tiny">跨平台积分不混加</span></div>
  <div class="billing-tools">
   <input id="billing-search" class="inp billing-search" type="search" data-search="billingQuery" value="${esc(state.billingQuery||'')}" placeholder="搜账户、厂商或套餐">
   <div class="chips billing-chips">${chips('billingFilter',filters,filter)}</div>
  </div>
  <div class="ledger-list">
   <div class="ledger-head"><span>账户与套餐</span><span>当前余额</span><span>用量进度</span><span>重置 / 到期</span></div>
   ${cards.map(billingLedgerRow).join('')||'<p class="sub">这个筛选下没有账户，点上面的「全部」恢复，或清空搜索框。</p>'}
  </div>
 </section>
 ${disclose('指挥舱分析（存量结构 · 消耗外推 · 月度花销缺口）', cockpitCard())}
 ${disclose('完整到期时间轴与定时采集状态', `${expiryTimeline(items)}${collectorCard()}`)}
 <p class="tiny">暂无已核验的按模型独立余额。模型来源只链接上面的共享账户；不会把同一余额重复相加。${hiddenCount?`另有 ${hiddenCount} 个账户已从本页移除（数据仍留在账本里，需要时可恢复）。`:''}</p>`;
}
// 证据分五档。只有「烟测 / 单次样本 / 并排评测」算真的跑出过东西；
// 路由建议、目录可见、通道未打通都只是"知道有这么个东西"，不是样本。
// 把这两类混在一起数，会让「9 条记录」听起来比实际强很多。
const EVIDENCE_RANK={'通道未打通':0,'目录可见':1,'路由建议':2,'烟测':3,'单次样本':4,'并排评测':5};
const EVIDENCE_META={
 '并排评测':{grade:'E4',label:'并排评测',tone:'pill-green',hint:'同题、同条件、多模型各出一份结果'},
 '单次样本':{grade:'E3',label:'单次样本',tone:'pill-green',hint:'跑出过完整产出并留了档，但没有对照'},
 '烟测':{grade:'E3',label:'烟测',tone:'pill-amber',hint:'只验证通道能出结果，没留可比较的细节'},
 '路由建议':{grade:'E2',label:'路由建议',tone:'pill-amber',hint:'按能力与成本的默认分工，不是实测'},
 '目录可见':{grade:'E1',label:'目录可见',tone:'pill-gray',hint:'只确认在列表里，没付费生成过'},
 '通道未打通':{grade:'E0',label:'通道未打通',tone:'pill-red',hint:'没装、没登录或不可用，无样本'}
};
const isEvidence=e=>e&&(e.kind==='并排评测'||e.kind==='单次样本'||e.kind==='烟测');
function capGrade(c){
 const es=(c.entries||[]).filter(isEvidence);
 if(!es.length) return null;
 return es.reduce((a,e)=>(EVIDENCE_RANK[e.kind]||0)>(EVIDENCE_RANK[a.kind]||0)?e:a);
}
// 差什么才能升到「并排评测」——写清楚，比一句「样本不足」有用。
function gapText(c){
 const es=(c.entries||[]).filter(isEvidence);
 if(!es.length) return '还差：先让一个模型跑出可留档的产出。';
 if(es.length<2) return `还差：再有一个模型跑同一道题，才有对照。现在只有 ${es.length} 个模型有产出。`;
 return '还差：把已有的单方结果换成同题、同条件的一次对打。现在各跑各的，不能比。';
}
function renderCompare() {
 const caps=state.comparisons.capabilities,current=caps.find(c=>c.id===state.compareCap)||caps[0];
 const list=current.entries||[];
 const all=caps.flatMap(c=>c.entries||[]);
 const total=all.length;
 const samples=all.filter(isEvidence).length;
 const headToHead=all.filter(e=>e.kind==='并排评测').length;
 // 「有能力记录」和「有真样本」是两件事：前者只说明知道这个能力存在。
 const withRecords=caps.filter(c=>((c.entries||[]).length)>0);
 const withSamples=caps.filter(c=>((c.entries||[]).filter(isEvidence).length)>0);
 const noSampleCaps=caps.filter(c=>!capGrade(c)).map(c=>c.name);
 const curGrade=capGrade(current);
 return `${compactLead('能力证据','按能力看已留档的样本；目录可见不算跑过，也不评分不排名。')}
 ${tabStrip([['models','模型'],['software','软件'],['apis','API'],['compare','证据']])}
 <div class="summary-line evidence-line"><span><b class="num">${samples}</b> 条真样本</span><span><b class="num">${total}</b> 条记录</span><span><b class="num">${withSamples.length}</b>/${caps.length} 个能力有样本</span><span><b class="num">${headToHead}</b> 条并排评测</span></div>
 <p class="tiny">${esc(String(total-samples))} 条记录只是路由建议、目录可见或通道未打通，没产出过东西，不算样本。${noSampleCaps.length?`${esc(noSampleCaps.join('、'))} 目前连样本都没有。`:''}</p>
 <div class="toolbar"><div class="chips">${caps.map(c=>{const n=(c.entries||[]).filter(isEvidence).length,t=(c.entries||[]).length;return `<button class="chip" data-filter="compareCap" data-value="${esc(c.id)}" aria-pressed="${c.id===current.id}" title="${esc(c.status||'')}">${show(c.name)}<b class="chip-count${n?'':' zero'}">${n}<span class="tiny">/${t}</span></b></button>`;}).join('')}</div></div>
 <div class="review-verdict"><b>${curGrade?`当前最强证据：${esc(EVIDENCE_META[curGrade.kind].label)}`:'尚无任何样本'}</b><span class="small">${show(current.status)} · 不评分 / 不排名</span></div>
 ${list.length?`<div class="review-board">${list.map(e=>{const m=EVIDENCE_META[e.kind]||{grade:'—',label:e.kind||'未标注',tone:'pill-gray',hint:'没有标注证据类型'};return `<article class="review-card"><div class="head-split"><h2>${show(e.model)}</h2><span class="pill ${m.tone}" title="${esc(m.hint)}">${esc(m.grade)} · ${esc(m.label)}</span></div><span class="small">${show(e.channel)}</span>${e.workflow||/工作流/.test(e.kind||'')?'<span class="pill pill-gray">工作流样本 · 非模型</span>':''}<p class="result">${show(e.result)}</p>${disclose('证据',`<p class="small">${show(e.evidence)}</p>`)}</article>`;}).join('')}</div>`:`<div class="review-empty"><h2>${esc(current.name)}还没有样本</h2><p class="small">${esc(gapText(current))}</p><p><a class="quiet-link" href="#/models">去挑型号 →</a></p></div>`}
 ${disclose('这个能力还差什么',`<p class="small">${esc(gapText(current))}</p>${curGrade?`<p class="tiny">最强证据：${esc(EVIDENCE_META[curGrade.kind].label)}（${esc(EVIDENCE_META[curGrade.kind].grade)}）· ${esc(EVIDENCE_META[curGrade.kind].hint)}</p>`:''}`)}
 ${disclose('证据分档口径',`<p class="small">E4 并排评测 &gt; E3 单次样本 / 烟测 &gt; E2 路由建议 &gt; E1 目录可见 &gt; E0 通道未打通。只有 E3 及以上算「真的跑出过东西」。本项目不出分数、不排名次——同一道题都没跑过，谈不上谁更好。</p>`)}
 ${disclose('样本边界',`<p class="small">${show(current.notes||'没有同题、同条件的评测，不能据此比较质量。')}</p>`)}
 <div><button class="btn-ghost" data-request="compare" data-name="${show(current.name)}" data-model="${show(current.id)}">申请补一次对比</button><span class="tiny inline-note">只记一条待办（总览可见），不启动生成</span></div>`;
}
function skillLatestTest(item){
 return state.skillTests[item.id] || item.last_test || null;
}
function fmtMs(ms){
 if(ms==null||!Number.isFinite(Number(ms))) return '';
 const n=Math.round(Number(ms));
 return n>=1000?`${(n/1000).toFixed(2)}s`:`${n}ms`;
}
async function runSkillTest(id, mode='probe'){
 if(!id) return;
 state.skillTests[id]={loading:true,mode};
 render();
 try{
  const res=await fetch('/api/skills/test',{
   method:'POST',
   headers:{'Content-Type':'application/json'},
   body:JSON.stringify({id,mode}),
  });
  const data=await res.json();
  const rec={loading:false,mode,...data};
  state.skillTests[id]=rec;
  const item=(state.skills&&state.skills.items||[]).find(x=>x.id===id);
  if(item) item.last_test=rec;
  render();
  toast(data.ok?`${id} 已通（${fmtMs(data.elapsed_ms)||'OK'}）`:`${id} 未通`);
 }catch(err){
  state.skillTests[id]={loading:false,mode,ok:false,summary:err.message||'请求失败',output:''};
  render();
  toast('本地测试请求失败');
 }
}
async function runAllReadySkillTests(){
 const all=(state.skills&&state.skills.items)||[];
 // 已停用的渠道不测：它们是「已放弃」，再跑一遍只会多两条注定的红字，还占掉 45 秒超时。
 const items=all.filter(x=>!x.retired);
 if(!items.length){ toast('当前没有可测试的 Skill'); return; }
 toast(`开始全量连通性测试（共 ${items.length} 个）…`);
 for(const item of items){
  await runSkillTest(item.id,'probe');
 }
 const passed=items.filter(x=>skillLatestTest(x)?.ok).length;
 toast(`全量测试完成：${passed}/${items.length} 已通`);
}
function renderSkills(){
 const payload=state.skills;
 if(!payload||!Array.isArray(payload.items)){
  return `<section class="card skills-board" id="overview-skills"><div class="section-kicker">LOCAL INVOKE</div><div class="head-split"><div><h2>本地已联通调用</h2></div></div><p class="small">未能加载 /api/skills，请确认服务已重启到最新版本。</p></section>`;
 }
 const items=payload.items;
 const filter=state.skillFilter||'全部';
 const query=(state.skillQuery||'').trim().toLowerCase();
 const byCat=cat=>items.filter(x=>x.category===cat);
 const passedItems=items.filter(x=>{const t=skillLatestTest(x);return t&&!t.loading&&t.ok===true;});
 const failedItems=items.filter(x=>{const t=skillLatestTest(x);return t&&!t.loading&&t.ok===false;});
 const untestedCount=items.length-passedItems.length-failedItems.length;
 let latestLabel=payload.last_tested_at_label||null;
 let latestIso=payload.last_tested_at||'';
 for(const x of items){
  const t=skillLatestTest(x);
  if(t&&t.tested_at&&String(t.tested_at)>String(latestIso)){
   latestIso=t.tested_at;
   latestLabel=t.tested_at_label||t.tested_at;
  }
 }
 const filters=[
  ['全部',`全部 ${items.length}`],
  ['已测通',`已测通 ${passedItems.length}`],
  ['未通',`未通 ${failedItems.length}`],
  ['官方 CLI',`官方 CLI ${byCat('官方 CLI').length}`],
  ['直连 API',`直连 API ${byCat('直连 API').length}`],
  ['云 MCP',`云 MCP ${byCat('云 MCP').length}`],
  ['本地开源',`本地开源 ${byCat('本地开源').length}`],
 ];
 const match=x=>{
  const t=skillLatestTest(x);
  if(filter==='已测通'&&!(t&&!t.loading&&t.ok===true)) return false;
  if(filter==='未通'&&!(t&&!t.loading&&t.ok===false)) return false;
  if(filter==='已就绪'&&!x.ready) return false;
  if(!['全部','已测通','未通','已就绪'].includes(filter)&&x.category!==filter) return false;
  if(!query) return true;
  const hay=[x.id,x.name,x.category,x.protocol,x.summary,x.test_method||'',...(x.capabilities||[]),...(x.models||[]).map(m=>`${m.name} ${m.model_id||''}`)].join(' ').toLowerCase();
  return hay.includes(query);
 };
 const shown=items.filter(match).slice().sort((a,b)=>{
  const rank=x=>{const t=skillLatestTest(x);return t&&!t.loading?(t.ok?0:1):2;};
  return rank(a)-rank(b);
 });
 const card=x=>{
  const st=skillLatestTest(x);
  const tested=!!(st&&!st.loading);
  const isOk=tested&&st.ok===true;
  const isFail=tested&&st.ok===false;
  const msText=tested?fmtMs(st.elapsed_ms):'';
  const statusPill=st&&st.loading
   ?pill('测试中…','pill-amber')
   :isOk?pill(`✓ 已通${msText?` · ${msText}`:''}`,'pill-green')
   :isFail?pill(`✕ 未通${msText?` · ${msText}`:''}`,'pill-red')
   :pill('未测试','pill-gray');
  const bill=x.billing;
  const billShort=bill&&bill.status==='已核验'&&bill.value!=null?`${formatNum(bill.value)} ${unitText(bill.unit)}`:'';
  const metaBits=[x.category,x.protocol,billShort].filter(Boolean).join(' · ');
  const models=(x.models||[]).slice(0,3);
  const moreModels=Math.max(0,(x.models||[]).length-models.length);
  const methodLabel=(st&&st.test_method)||x.test_method||'连通性测试';
  const shortTime=tested&&st.tested_at_label?String(st.tested_at_label).slice(5,16):'';
  const resultStrip=st?(st.loading
   ?`<div class="skill-strip is-loading"><span class="skill-method">${show(methodLabel)}</span><span class="small">正在执行真实连通性测试…</span></div>`
   // 通过的只留一行：状态胶囊已经说了「已通 · 耗时」，回答原文是给不信的人看的，
   // 放进下面的详情里。15 张卡每张都摊一个大绿框，选模型要看的东西全被挤下去了。
   // 失败的保留完整一段：那句报错就是要人读的。
   :st.ok
    ?`<div class="skill-strip is-ok is-compact" title="${esc(st.summary||'')}"><span class="skill-method">${show(methodLabel)}</span><span class="skill-strip-one">${show(st.summary||'已通过')}</span>${shortTime?`<span class="tiny num">上次 ${esc(shortTime)}</span>`:''}</div>`
    :`<div class="skill-strip is-fail"><div class="skill-strip-top"><span class="skill-method">${show(methodLabel)}</span>${shortTime?`<span class="tiny num">上次 ${esc(shortTime)}</span>`:''}</div><p class="skill-strip-msg" title="${esc(st.summary||'')}">${show(st.summary||'(无返回)')}</p></div>`)
   :`<div class="skill-strip is-idle"><div class="skill-strip-top"><span class="skill-method">${show(methodLabel)}</span><span class="tiny">未测试</span></div><p class="skill-strip-msg">点击下方「测试连通」执行真实检测。</p></div>`;
  const detailBody=`<div class="skill-drawer">
   <div class="skill-cmd-box"><div class="skill-cmd-bar"><span class="tiny">直连调用命令</span><button type="button" class="quiet-btn" data-copy-text="${esc(x.invoke_cmd)}" data-copy-label="已复制调用命令">复制命令</button></div><pre class="cmd"><code>${esc(x.invoke_cmd)}</code></pre></div>
   ${tested?`<div class="skill-drawer-test"><span class="tiny">上次实测（${show(st.tested_at_label||'刚刚')}${msText?` · ${esc(msText)}`:''}）</span>${st.command?`<code class="skill-result-cmd">${esc(st.command)}</code>`:''}${st.output?`<pre class="skill-result-out">${esc(st.output)}</pre>`:''}</div>`:''}
   <p class="small"><b>认证要求：</b>${show(x.auth_hint)}</p>
   ${x.binary_path?`<p class="tiny">本机路径：<code>${esc(x.binary_path)}</code></p>`:''}
   ${x.endpoint?`<p class="tiny">官方端点：<code>${esc(x.endpoint)}</code></p>`:''}
   <div class="skill-cmd-bar"><span class="tiny">完整 SKILL.md</span><button type="button" class="quiet-btn" data-copy-text="${esc(x.skill_md)}" data-copy-label="已复制 ${esc(x.id)} 的 SKILL.md">复制全文</button></div>
   <pre class="cmd skill-md-pre">${esc(x.skill_md)}</pre>
  </div>`;
  const cardStateClass=isOk?' is-ready':isFail?' is-fail':'';
  return `<article class="card skill-card${cardStateClass}">
   <header class="skill-head">
    <div class="skill-title">
     <h2 title="${esc(x.name)}">${show(x.name)}</h2>
     ${statusPill}
    </div>
    <span class="tiny skill-meta">${show(metaBits)}</span>
   </header>
   <p class="small skill-summary" title="${esc(x.summary)}">${show(x.summary)}</p>
   <div class="skill-models">${models.map(m=>`<span class="skill-model-chip" title="${esc(m.model_id||m.name)}">${show(m.name)}</span>`).join('')}${moreModels?`<span class="tiny">+${moreModels}</span>`:''}</div>
   ${resultStrip}
   <footer class="skill-foot">
    <div class="skill-actions">
     <button type="button" class="btn btn-sm" data-skill-test="${esc(x.id)}" data-mode="live"${st&&st.loading?' disabled':''}>连通性测试</button>
     <button type="button" class="btn-ghost btn-sm" data-copy-text="${esc(x.invoke_cmd)}" data-copy-label="已复制 ${esc(x.name)} 调用命令">复制命令</button>
     <a class="btn-ghost btn-sm" href="${esc(x.download_url)}" download="${esc(x.id)}-SKILL.md">下载 SKILL.md</a>
    </div>
    ${disclose('展开详情 / 测试输出 / SKILL.md', detailBody)}
   </footer>
  </article>`;
 };
 const splitMode=filter==='全部'&&!query;
 const shownOk=shown.filter(x=>skillLatestTest(x)?.ok===true);
 const shownOther=shown.filter(x=>skillLatestTest(x)?.ok!==true);
 const gridHtml=splitMode
  ?`${shownOk.length?`<div class="skills-group-head"><h2>✓ 已测通可用</h2><span class="tiny">${shownOk.length} 个直连渠道</span></div><div class="skills-grid">${shownOk.map(card).join('')}</div>`:''}${shownOther.length?`<div class="skills-group-head is-warn"><h2>✕ 未通 / 待处理</h2><span class="tiny">${shownOther.length} 个（见卡片内真实报错）</span></div><div class="skills-grid">${shownOther.map(card).join('')}</div>`:''}`
  :`<div class="skills-grid">${shown.map(card).join('')}${shown.length?'':'<p class="sub">当前筛选下没有匹配的 Skill。</p>'}</div>`;
 return `<section class="card skills-board" id="overview-skills">
 <div class="section-kicker">LOCAL INVOKE</div>
 <div class="head-split"><div><h2>本地已联通调用</h2><p class="tiny">本机直连 CLI / API / MCP 的实测状态；可单独或一键测试，并保留命令复制与 SKILL.md 下载。</p></div></div>
 <div class="status-ribbon">
  <div class="ribbon-cell"><span class="tiny">直连渠道</span><b class="num">${items.length} 个</b><span class="tiny">${byCat('官方 CLI').length} CLI · ${byCat('直连 API').length} API · ${byCat('云 MCP').length} MCP · ${byCat('本地开源').length} 本地</span></div>
  <div class="ribbon-cell"><span class="tiny">已测通可用</span><b class="num tone-ok">${passedItems.length}/${items.length}</b><span class="tiny">实测占比 ${Math.round(passedItems.length*100/Math.max(1,items.length))}%</span></div>
  <div class="ribbon-cell"><span class="tiny">未通 / 待处理</span><b class="num ${failedItems.length?'tone-fail':''}">${failedItems.length} 个</b><span class="tiny">${failedItems.length?'已归入下方待处理区':'全部在线'}</span></div>
  <div class="ribbon-cell"><span class="tiny">最近实测</span><b class="num">${latestLabel?esc(String(latestLabel).slice(11,16)):'—'}</b><span class="tiny">${latestLabel?`${show(String(latestLabel).slice(0,10))} 北京时间`:'尚无测试记录'}</span></div>
 </div>
 <div class="skills-toolbar">
  <input id="skill-search" class="inp billing-search" type="search" data-search="skillQuery" value="${esc(state.skillQuery||'')}" placeholder="搜渠道、模型或测试方式">
  <div class="chips billing-chips">${chips('skillFilter',filters,filter)}</div>
  <div class="skills-toolbar-actions">
   <button type="button" class="btn btn-sm" data-skill-test-all="1">一键实测全部（${items.length}）</button>
   <a class="btn-ghost btn-sm" href="${esc(payload.bundle_url)}" download="model-invoke-skills.zip">打包下载全部 Skills (.zip)</a>
  </div>
 </div>
 ${gridHtml}
</section>`;
}
// Preserve focus and scroll while editing filters, and avoid rendering detail walls by default.
const baseRender=render;
render=function(){
 const active=document.activeElement,editing=active?.matches('[data-search]'),pos=editing?active.selectionStart:null,sy=window.scrollY;
 baseRender();
 if(editing){const input=document.querySelector('[data-search]');input?.focus();if(input&&pos!=null)input.setSelectionRange(pos,pos);window.scrollTo(0,sy);}
};
document.addEventListener('change',e=>{if(e.target.matches('[data-select-filter]')){state[e.target.dataset.selectFilter]=e.target.value;render();}});
document.addEventListener('keydown',e=>{
 if(e.key!=='Tab'||$('drawer').hidden)return;
 const fs=[...$('drawer').querySelectorAll('button,a,summary,input,select')].filter(el=>el.getClientRects().length);
 if(!fs.length)return;const first=fs[0],last=fs[fs.length-1];
 if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();}
 else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}
});
bind();
boot().then(()=>collectResume()).catch(()=>{});
