// 免费额度目录：今天该去领什么。
//
// 这份清单是人工维护的，不自动抓取。理由很实在：抓别人的聚合页等于每周修一次
// 解析器，而真正用得上的也就十来条。条目变动时改这里，日期写「核实日」。
//
// 字段说明（都有默认值，能省则省）：
//   id        稳定标识，领取记录挂在它上面，改名可以，改 id 等于清零
//   vendor    厂商 / 产品
//   title     一句话说清领什么
//   give      领取数量的展示文本（"100 积分"、"1 万 Neurons"）
//   worth     折算人民币；null = 不可折算（只限产品内使用的额度一律 null）
//   basis     折算依据，写清单价来源；没有 worth 时写为什么不算
//   cadence   daily | weekly | monthly | once | always
//   resetHour 厂商按北京时间几点翻篇（daily/monthly 用），默认 0
//   mode      signin（要手动点）| auto（脚本可代点）| passive（登录即发、无需动作）| link（去注册/领一次）
//
// auto 目前没有条目在用：代点要能稳定点到客户端的签到按钮，现在还没有可验证的入口，
// 硬写一个「自动签到」标签等于在页面上撒谎。等采集器能点到并回写成功再启。
// 2026-12-03 逐条实测过一遍：13 条 signin 里 5 条（WorkBuddy、豆包、TRAE、Qoder、
// PhanthyWork）只在客户端里发，Qoder 官方原文写「领取渠道仅限桌面端/移动端/IDE」；
// 另外几条的 url 指向的是说明文档，页面上并没有签到控件。所以「一键自动领」这件事
// 现在做不了，别在页面上暗示它做得到——客户端类条目给的是「打开」，不是「去领」。
//   api       能不能当 API 用（能力边界，页面会标出来）
//   reqs      门槛，写厂商原话里最要紧的那几条
//   app       需要打开的客户端名；null = 网页
//   url       官方入口
//   verify    最近一次在厂商官方页核实
//   deadline  厂商写明的截止日；null = 长期
//
// 为什么不换算「限产品内使用」的积分：WorkBuddy 100 积分在他的账本里值 ¥1.56
// （¥140 / 9,000 积分），但只能在这个产品里烧掉，不能当 API 用——折成人民币
// 会让人以为今天白赚了钱。宁可少算，不编数。

const OFFERS = [
  // ---------- 每天 ----------
  {
    id: 'workbuddy-daily',
    vendor: 'WorkBuddy',
    title: '每天领 100 积分',
    give: '100 积分',
    worth: 1.56,
    basis: '按高级版 ¥140 / 9,000 积分折算',
    cadence: 'daily',
    mode: 'signin',
    app: 'WorkBuddy',
    // 有这个字段 = 服务端能用 cua-driver 走完前面几步，把「成长计划」面板推到前台。
    // 面板里那颗「领取礼物」不暴露可访问元素，所以不代点，见 tools/claim_driver.py。
    summon: 'WorkBuddy',
    api: false,
    reqs: ['仅客户端', '限产品内使用'],
    url: 'https://www.codebuddy.cn/profile/plans-usage',
    verify: '2026-12-03',
  },
  {
    id: 'doubao-daily',
    vendor: '豆包电脑版',
    title: '签到领 200 额度，周一翻倍',
    give: '200 额度',
    worth: null,
    basis: '只能在该客户端里用，不能当 API',
    cadence: 'daily',
    mode: 'signin',
    app: '豆包',
    api: false,
    reqs: ['仅客户端', '不含 Pro', '不含视频生成'],
    url: 'https://www.doubao.com/download',
    verify: '2026-11-28',
  },
  {
    id: 'trae-daily',
    vendor: 'TRAE',
    title: '签到领 100 积分',
    give: '100 积分',
    worth: null,
    basis: '积分不可单独购买，不折算',
    cadence: 'daily',
    mode: 'signin',
    app: 'TRAE',
    api: false,
    reqs: ['仅客户端', '限产品内使用'],
    url: 'https://www.trae.cn/pricing',
    verify: '2026-11-27',
  },
  {
    id: 'modelscope-daily',
    vendor: '魔搭社区',
    title: '每日送 200 魔粒，可调 API',
    give: '200 魔粒',
    worth: null,
    basis: '魔粒无单独售价，不折算',
    cadence: 'daily',
    mode: 'signin',
    api: true,
    reqs: ['要实名', '要绑阿里云账号', '需验证邮箱'],
    url: 'https://www.modelscope.cn/magicube/usage',
    verify: '2026-12-03',
  },
  {
    id: 'cloudflare-daily',
    vendor: 'Cloudflare Workers AI',
    title: '每天 1 万 Neurons，早 8 点重置',
    give: '1 万 Neurons',
    worth: null,
    basis: '免费计划超额即停，不折现',
    cadence: 'daily',
    resetHour: 8,
    mode: 'passive',
    api: true,
    reqs: ['免费计划超额即停', '需绑定 Cloudflare 账号'],
    url: 'https://dash.cloudflare.com/?to=/:account/ai/workers-ai',
    verify: '2026-12-03',
  },
  {
    id: 'qoder-daily',
    vendor: 'Qoder 国内版',
    title: '每天 10 点领 100 Credits',
    give: '100 Credits',
    worth: null,
    basis: 'Credits 限产品内使用，不折算',
    cadence: 'daily',
    resetHour: 10,
    mode: 'signin',
    app: 'Qoder',
    api: false,
    // 官方原文：「领取渠道仅限 Qoder CN 桌面端、Qoder CN 移动端、Qoder CN IDE」。
    // 之前只把它当网页签到，点「去领」跳到一份说明文档，人会在那页上找一颗
    // 根本不存在的按钮。
    reqs: ['仅客户端', '需在试用期或会员有效期', '限产品内使用'],
    url: 'https://docs.qoder.cn/events/100credits',
    verify: '2026-12-03',
  },
  {
    id: 'phanthywork-daily',
    vendor: 'PhanthyWork',
    title: '签到领 300 积分',
    give: '300 积分',
    worth: null,
    basis: '限产品内使用，不折算',
    cadence: 'daily',
    mode: 'signin',
    app: 'PhanthyWork',
    api: false,
    reqs: ['仅客户端', '联网自动签到'],
    url: 'https://code.phanthy.com/work/daily',
    verify: '2026-11-28',
  },
  {
    id: 'monkeycode-daily',
    vendor: '长亭 MonkeyCode',
    title: '每日签到领 100 积分',
    give: '100 积分',
    worth: null,
    basis: '限产品内使用，不折算',
    cadence: 'daily',
    mode: 'signin',
    api: false,
    reqs: ['需手动签到', '限 DeepSeek V4 Pro / GLM-5.1 等'],
    url: 'https://monkeycode-ai.com/console',
    verify: '2026-12-03',
  },
  {
    id: 'haimian-daily',
    vendor: '海绵音乐',
    title: '每天登录领 100 积分',
    give: '100 积分',
    worth: null,
    basis: '限产品内写歌，不折算',
    cadence: 'daily',
    mode: 'passive',
    api: false,
    reqs: ['登录自动发放', '限产品内使用'],
    url: 'https://www.haimian.com/',
    verify: '2026-12-03',
  },

  // ---------- 每周 ----------
  {
    id: 'unisound-weekly',
    vendor: '云知声 U Plan',
    title: '免费档每周 2,500 积分',
    give: '2,500 积分',
    worth: null,
    basis: '积分限平台使用，不折算',
    cadence: 'weekly',
    mode: 'signin',
    api: true,
    reqs: ['要实名', '5 小时 500 积分'],
    url: 'https://maas.unisound.com/',
    verify: '2026-12-03',
  },

  // ---------- 每月 ----------
  {
    id: 'antling-monthly',
    vendor: '蚂蚁百灵',
    title: '每月 1 日送 ¥10 抵扣券',
    give: '¥10 券',
    worth: 10,
    basis: '赠金按面值',
    cadence: 'monthly',
    // 官方口径是「每月 1 日发放」，券自动进账户，没有可点的领取控件：
    // 标成待领会把 ¥10 一直挂在「今天还能领」里，等于虚报。
    mode: 'passive',
    api: true,
    reqs: ['新计费平台', '每月 1 日自动到账', '月中升级不补发'],
    url: 'https://chat.ant-ling.com/chat',
    verify: '2026-12-03',
  },
  {
    id: 'edgeone-monthly',
    vendor: 'EdgeOne Makers',
    title: '每月 50 万 Token',
    give: '50 万 Token',
    worth: 0.3,
    basis: '按官方价与常见用量比例折算',
    cadence: 'monthly',
    mode: 'signin',
    api: true,
    reqs: ['仅限技术验证', '账号共享额度', '自接密钥另收费'],
    url: 'https://edgeone.ai/register?s_url=https://console.tencentcloud.com/edgeone/makers',
    verify: '2026-12-03',
  },
  {
    id: 'drex-monthly',
    vendor: 'Drex（Nace AI）',
    title: '每月 $5 模型调用额度',
    give: '$5',
    worth: 33,
    basis: '美元按 6.65 折算',
    cadence: 'monthly',
    mode: 'signin',
    api: true,
    reqs: ['注册满一个月', '真人账号认证', '可免绑卡'],
    url: 'https://console.nace.ai/',
    verify: '2026-12-03',
  },
  {
    id: 'rime-monthly',
    vendor: 'Rime',
    title: '每月 $50 语音模型额度',
    give: '$50',
    worth: 333,
    basis: '美元按 6.65 折算',
    cadence: 'monthly',
    mode: 'signin',
    api: true,
    reqs: ['无需绑卡', '限商业用途评估', '年满 18 岁'],
    url: 'https://app.rime.ai/',
    verify: '2026-12-03',
  },
  {
    id: 'elevenlabs-monthly',
    vendor: 'ElevenLabs',
    title: '免费档每月 1 万积分',
    give: '1 万积分',
    worth: null,
    basis: '不可商用、须署名，不折现',
    cadence: 'monthly',
    mode: 'passive',
    api: true,
    reqs: ['不可商用', '公开发布须署名', '不含视频生成'],
    url: 'https://elevenlabs.io/app/subscription',
    verify: '2026-12-03',
  },
  {
    id: 'shlab-monthly',
    vendor: '书生·端砚',
    title: '测试期每月送墨点',
    give: '免费墨点',
    worth: null,
    basis: '额度以账户为准，不折现',
    cadence: 'monthly',
    mode: 'signin',
    api: true,
    reqs: ['测试期福利', '额度以账户为准'],
    url: 'https://discovery.intern-ai.org.cn/token-plan/home?tabIndex=0',
    verify: '2026-12-03',
  },

  // ---------- 一次性 ----------
  {
    id: 'siliconflow-once',
    vendor: '硅基流动',
    title: '实名认证送 ¥16 代金券',
    give: '¥16 券',
    worth: 16,
    basis: '代金券按面值',
    cadence: 'once',
    mode: 'link',
    api: true,
    reqs: ['要实名'],
    url: 'https://cloud.siliconflow.cn/',
    verify: '2026-12-03',
    deadline: '2026-12-31',
  },
  {
    id: 'zhipu-trial-once',
    vendor: '智谱 GLM Coding Plan',
    title: '免费领 7 天体验卡',
    give: '7 天体验',
    worth: null,
    basis: '限产品内使用，不折算',
    cadence: 'once',
    mode: 'link',
    api: false,
    reqs: ['从未订阅用户', '每人限领一次'],
    url: 'https://bigmodel.cn/activity/trial-card/PU9MTWG0PM',
    verify: '2026-11-28',
  },
  {
    id: 'bailian-once',
    vendor: '阿里云百炼',
    title: '新人每个模型各 100 万 Token',
    give: '100 万 Token / 模型',
    worth: null,
    basis: '逐模型给量，不合并成一个数',
    cadence: 'once',
    mode: 'link',
    api: true,
    reqs: ['要实名', '只限北京地域', '用完自动转付费'],
    url: 'https://bailian.console.aliyun.com/',
    verify: '2026-12-03',
  },

  // ---------- 长期免费（不用领，随时可用） ----------
  {
    id: 'ernie-free',
    vendor: 'OpenRouter · ERNIE 5.5 Flash',
    title: '预览版限免，每天 50 次',
    give: '50 次/天',
    worth: null,
    basis: '共享额度，按次限流，不折现',
    cadence: 'always',
    mode: 'passive',
    api: true,
    reqs: ['每天 50 次', '每分钟 20 次'],
    url: 'https://openrouter.ai/settings/credits',
    verify: '2026-12-02',
  },
  {
    id: 'bilibili-translate',
    vendor: '哔哩哔哩',
    title: 'Index-Translate 图文翻译免费',
    give: '免费调用',
    worth: null,
    basis: '无需注册，按次限流',
    cadence: 'always',
    mode: 'passive',
    api: true,
    reqs: ['无需注册', '仅图文翻译'],
    url: 'https://index-translate.bilibili.com/site/home.html',
    verify: '2026-11-29',
  },
];
