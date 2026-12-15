# 额度采集器（model-management · collector）

把各账户的**余额 / 额度 / 到期日**从官网页面和本机 App 里读出来，写回 `data/billing.json`。
原则来自仓库 OWNER：**只读、未核验不许编**。核不到就写「未核验」，不猜、不补历史值。

## 三条通道

| 通道 | 工具 | 适合 |
| --- | --- | --- |
| `web` | EgoLite（`ego-browser nodejs`） | 有网页控制台的订阅（OpenRouter、CodeBuddy、Fish Audio、B 站…） |
| `desktop` | cua-driver（`~/.local/bin/cua-driver`） | 只有桌面 App 能看到的额度（YouNavi、剪映、ChatGPT、Grok Bot） |
| `cli` | 官方 CLI（`agy`、`dreamina-canvas`） | 页面读不全 / 只给取整值的账户（Antigravity 的实时配额、即梦的积分批次） |

三条都是**只读**：不点登录、不开通会员、不充值、不发消息。

> 第一次配，不要从这份文档开始读。跑 `python3 tools/setup.py`，它会按 `catalog.json`
> 问你要接哪些产品、把 `accounts.json` 写好；`--list` 看支持哪些，`--check` 看本机差什么。
> 下面的字段说明是给「手改 / 加新产品」用的。

### 订阅页（`subscriptions`）

额度和订阅时间是两条时间线：额度天天变，订阅只在续费/升级/取消时变。有些产品的
订阅信息根本不在额度页上（Google AI Pro 的「续订日期」只在 `myaccount.google.com/subscriptions`），
所以 `accounts.json` 里可以单独配一组订阅页，每轮和额度一起抓：

```jsonc
"subscriptions": [
  {"id": "google-one", "url": "https://myaccount.google.com/subscriptions",
   "items": ["gemini", "antigravity"], "balance_kind": "none"}
]
```

- `items`：这张页管哪几个账本条目。一张 Google 订阅页同时更新 Gemini 和 Antigravity，
  免得两边一边有一边没有。
- 订阅页只写 `membership`，**不碰余额**——额度是别的通道读的。
- 页面写「续订日期 / Renews on」记 `renews_at`（下次扣费），写「到期 / Plan ends」记
  `expires_at`（权益结束）。两者混用会让「12-24 扣下个月的钱」显示成「12-24 到期」。

### 账单页（`bills`）

订阅时间回答「哪天到期」，账单回答「哪个月到底付了多少钱」——历史消费趋势只能靠它。
用套餐标价反推会把「本月才升级的套餐」摊到升级前的所有月份里。

```jsonc
"bills": [
  {"id": "workbuddy", "url": "https://www.codebuddy.cn/profile/billing",
   "bills": true, "table": "table", "pages": 3}
]
```

- `bills: true` 时在 DOM 里逐行取 `table tr`（不是解析快照文本），写 `<id>.rows.json`。
- `pages`：一页放不下就点分页「2」「3」继续翻，WorkBuddy 21 条分 3 页。
- `minAmount`：发票页把集成费、credits 充值混在同一张表里时，低于门槛的不记
  （Devin 的 $20 ChatGPT 集成和 $10 credits 就挨着 Max $155.25）。
- 只记**真付出去的钱**：0 元赠送、退费单、Unpaid 一律跳过。
- 解析出 `payments` 落进账本，按订单号去重，只增不改。
- `kind` 区分 `subscription` / `topup`：积分包只记当月现金，不摊到 12 个月。

`web` / `subscriptions` 里的账户还可以声明 `api`，在已登录页面上直接取接口回包，
适合「页面只渲染一个总额、明细只在接口里」的产品（LibTV 就是这样：页面 3,300，
接口才给出「套餐剩 300 + 模型卡剩 3,000」和 2025-04-02→2026-04-02）：

```jsonc
{"id": "libtv-vip", "url": "https://www.liblib.tv/", "unit": "积分",
 "api": {"url": "https://api2.liblib.art/api/www/member/account?isApp=false",
          "auth": {"header": "token", "fromCookie": "usertoken"}}}
```

回包会以 `API-RESPONSE: {...}` 追加在 `<id>.txt` 末尾，规则按前缀解析；凭据只从页面
自己的 cookie 读，不落盘、不进日志。

本仓库不代装采集依赖。可执行文件放 PATH 或 `~/.local/bin/`，采集器两处都找：

- 网页通道默认用本机 Chrome（Edge / Chromium 也行）；换 `ego-browser` 的方式是把配置里的 `web_driver` 写成 `ego`。
- 桌面通道用本机的桌面自动化组件，驱动没启动时采集器会提示怎么起。
- 规则读不到时才会调用可选的模型兜底（会消耗额度）；可用 `--rules-only` 或 `--no-llm` 关掉。

`cli` 通道按 `provider` 分发：

- `agy_statusline`：Antigravity，PTY 里读 statusLine 的 quota JSON。
- `dreamina_account`：即梦，`dreamina-canvas auth account --format json --non-interactive`。
  官网只显示「1.2万」，批次明细和会员到期只有 CLI 给；而且旧配置靠点「1.2万」进明细，
  余额一变就点不到——这类「点击目标会随数据变化」的入口不能用来采数。

**给 `cli` 条目加 `account` 可以钉死账号。** 同一台机器上登着两个 Google 账号很常见
（CLI 一个、桌面 App 一个），而 statusLine 的 JSON 里带 `email`。配了 `account` 之后，
读到别的邮箱这一轮直接拒收（`account mismatch`），账本保留上一次的余额，不会把别人的额度
记成你的；邮箱读不到（老版本 CLI 不带这个字段）就放行。`account` 只写在本机
`accounts.json` 里，不进仓库。

### 网页只许开在 ego lite

`tools/collector/bin/open` 是一个 `open` 代理，采集器所有子进程（含兜底 agent）的 `PATH` 都以它开头：

- `open <http(s) url>` → `open -a "ego lite" <url>`
- `open -a "Google Chrome" / "Safari" / …` → 改成 ego lite，并记一行到 `~/Library/Logs/tokenbook/open-shim.log`
- 普通 App（`open -a YouNavi`）与自定义 scheme（`grokbot://…`）原样透传

所以即使模型或脚本写错了 `open -a "Google Chrome"`，页面也只会出现在 ego lite；日志里能查到是谁尝试开的。

## 用法

```bash
cd /path/to/model-management

python3 tools/collector/collect.py                 # 全量：抓证据 → 抽取 → 写回 billing.json
python3 tools/collector/collect.py --only openrouter,workbuddy
python3 tools/collector/collect.py --skip-desktop  # 只跑网页
python3 tools/collector/collect.py --extract-only --run-dir scratch/collect/<时间戳>  # 用上次证据重抽
python3 tools/collector/collect.py --rules-only    # 只用规则，完全不调用模型
python3 tools/collector/collect.py --no-llm        # 只抓证据，不抽取
```

账本与 `accounts.json` 的路径由 `tools/data_path.py` 解析（读 `~/.config/tokenbook/config.json`，未配置时回退到仓库示例账本），
写回目标是 `<数据目录>/billing.json`，不是仓库里的 `data/`。采集不再提交 git ——
数据不在仓库里，没有可提交的东西。

每次运行产出一个目录 `scratch/collect/<YYYYMMDD-HHMMSS>/`（已被 gitignore）：

- `<id>.txt`：页面/AX 树的文本证据
- `<id>.png`：截图证据（只有每日档生成，48 小时后自动清）
- `_manifest.jsonl`：网页采集的逐条结果
- `extracted.json`：本轮抽取结果（每条带 `source`: rule / llm / rule-miss）
- `_prompt.txt`：只在模型兜底时生成，是送给模型的证据
- `capture-summary.json`：本轮的采集概况

## accounts.json

在**数据目录**里（跟 `billing.json` 同级），不在仓库里——它含采集地址与本机可执行文件路径，
有时还带组织 ID。旧版本放在 `tools/collector/accounts.json`，首次启动会自动搬过去。
仓库只保留 `accounts.example.json` 作模板。

```jsonc
{
  "web": [
    {"id": "openrouter", "name": "OpenRouter", "url": "https://openrouter.ai/settings/credits",
     "unit": "美元", "hint": ["credits", "balance"]}
  ],
  "desktop": [
    {"id": "younavi", "name": "YouNavi", "app": "YouNavi", "unit": "积分",
     "clicks": ["订阅与积分"]},
    {"id": "openai-pending", "name": "OpenAI / Codex", "app": "ChatGPT", "unit": "百分比",
     "hint": ["套餐", "使用情况", "剩余"], "expect": "每月使用限额",
     "menu": ["ChatGPT", "设置"], "clicks": [{"role": "button", "name": "使用情况"}]}
  ]
}
```

- `hint`：证据修剪时优先保留的关键词；也是「没读到时预期能读到什么」的提示。
- `clicks`：进入额度页需要点的侧栏项，按顺序点击（cua `run_steps` 定位）。
  写字符串默认按 `statictext` 找；写 `{"role": "button", "name": "..."}` 才能点到按钮。
  界面改版会换入口名字（YouNavi 2026-11-23 起侧栏的「订阅与积分」没了，得先点左下
  账号块弹菜单），所以每一步可以写成**候选列表**：`["Account", "Free Plan"]` 会按顺序试，
  走不到目标页就换下一个候选——写死一个名字，改版那天就静默采不到余额。
- `menu`：额度藏在 App 菜单里的账户（ChatGPT 的「设置 → 使用情况」），先按这条
  路径唤起菜单再点进去。菜单项是**开关**——已经开着再点一次会关掉，所以采集器
  会先看页面上有没有 `expect` 那句话，没有才点，最多点两次。
- `expect`：只在目标页才出现的短语，用来判断「真的进到额度页了没有」。
  缺省取 `hint` 第一条。缺失时 `capture-summary.json` 里 `reached_expect=false`。
- `balance_kind: "none"`：订阅制账户（没有余额字段，只有到期日）。落库时记
  `不适用`，不参与覆盖率，也不会天天黄着。
- 桌面账户要求 App 已安装、已登录；窗口在别的 Space 也没关系，采集器会先 `open -a` 并轮询等窗口。
  同一个 App 名可能对应多个进程（ChatGPT 还有 Codex CLI 辅助进程，永远没有窗口），
  采集器会排除 `.cli` 并逐个试，不会再一直报 `no layer-0 window`。

## 需要登录时（自动交接 + 通知）

某天网页被踢回登录页、或桌面 App 显示「点击登录」时：

1. 本轮该账户记为 **「未登录」**（不改历史数值、不送模型）；
2. 采集器在 ego lite 的专用空间 **「model-management 登录」** 里打开对应登录页，并把控制权交给用户；
   桌面 App 则直接 `open -a` 唤醒到前台；
3. 系统通知中心弹出「额度采集：需要登录」，列出是哪几个账户；
4. 下次例行采集会自动重试，登录态还在就能正常读到（钟点见下方「时区」说明）。

登录流程脚本是 `tools/collector/login_flow.mjs`（由 `collect.py` 注入账户列表后执行）。

## 暂停采集的账户

`accounts.json` 里 `enabled: false` 的账户默认跳过（`--only` 可强制跑）。
恢复时把对应账户的 `enabled` 改回 `true`（或删掉该字段），并确保登录态还在。

## 抽取方式：规则优先 + 模型兜底

1. **规则**（`tools/collector/rules.py`）：每个账户一条站点规则，直接从证据文本里读数字。
   规则只做「看到什么读什么」，读不到就返回空，不给默认值。
2. **一致性校验**（`rules.sanity`）：单位要和账户声明一致（元/人民币、美元/USD、积分/大积分视为同一单位），
   百分比必须在 0–100，绝对值不得超过 1e8；不通过就当没命中。
3. **模型兜底（Agent）**：规则没命中的账户会交给 `dsh --profile headless` 的 agent 处理。
   它拿到的是「账户清单 + 本轮证据目录 + 工具说明」：
   - 证据里能读到就直接用；
   - 读不到（页面改版、需要点击/滚动/展开明细）就自己用 `ego-browser nodejs` 打开网页操作，
     桌面 App 用 `cua-driver` 读窗口；
   - 全程只读，不登录、不充值、不改设置；
   - 最后只输出 JSON 数组，写回 `billing.json`。
   如果 agent 报告「需要登录」，会自动转入登录交接（打开登录页 + 通知）。
   想彻底不依赖模型，用 `--rules-only`。

   > 兜底 agent 以 `--permission-mode danger-full-access` 运行，才能调用浏览器/桌面工具；
   > 它只做只读操作，prompt 里写死了禁止项。

## 规则自学习（尽量不调用模型）

兜底 agent 成功读到数后，采集器会把这次成功**固化成规则**，下次同样的页面直接用代码读：

1. agent 把实际读到的页面文本写进证据目录的 `<id>.agent.txt`；
2. 程序用它的 `quote` 反推一条正则：取数字两侧各 12 个字符做锚点，数字位置换成捕获组，
   空白用 `\s*` 连接（页面换行/多空格也能匹配）；
3. 用 `agent.txt` 校验：正则命中、换算后与 agent 报的数字一致、且全页命中不超过 3 次，才落盘；
4. 写入**数据目录**的 `learned_rules.json`（与 `billing.json` 同目录，不在仓库里），下次 `collect.py` 启动时自动加载；
   仓库里的 `tools/collector/learned_rules.seed.json` 只是首次运行的种子，运行期不写它；
5. 人工规则优先，人工规则没命中才用自学习规则；
6. 自学习规则连续 3 次失配会被标记 `disabled: true`，等待重新学习或人工补规则。

> 为什么不放仓库：这个文件每次采集都会改 hits/misses，放在仓库里等于每轮都弄脏工作区，
> 也容易把运行期计数提交进版本库。

日常运行里，同一个页面只需要模型兜底一次。想临时关掉学习：`--no-learn`；
想完全不调模型：`--rules-only`。

规则单测：

```bash
python3 -m unittest discover -s tests -v
```

## 写回规则

- 余额写 `balance` 与 `verification_checked_at`。
- **到期日与积分批次现在也自动写**（2026-11-27 起）：抽取结果带 `renewal`
  （`{label, at, kind}`）就落 `renewal_label`；`kind=membership` 同时落
  `membership.expires_at`，`kind=refresh`（Free 套餐积分回满）只写标签、不冒充会员到期。
  页面上的日期多数不标时区，落库时按北京时间解释并写 `renewal_tz_assumed`，
  别让「没标时区」变成默认常识。
- `credit_batches` 按到期日做**并集**：新读到的覆盖旧的，过期 90 天以上的清掉。
  写入前先对账——**批次合计与余额差 2% 以内才收**。页面分桶常因折叠/懒加载渲染不全，
  半截数据一旦落库，界面就会把差额当异常写出来；对不上时只记
  `credit_batches_unreconciled`，不改批次。
- **自动续费也自动写**：页面出现「1 自动续期」（B 站计数瓷砖）、「到期自动续费」（WorkBuddy）、
  或「关闭自动续费」按钮（只在生效时才有）时落 `membership.auto_renew`。
  读不到就整项不写，**不默认 false**——把「没读到」当「没开」，用户就会以为要去手动续。
  有了这个字段，界面才不会把「到期日」一律当成「待办」。
- 不碰 `manage_url`、`scope`、`live_source_reason` 这类人工编写字段。
- 写前备份 `data/billing.json.bak-<时间戳>`。
- `status` 取值只能是 schema 允许的：不适用、历史记录、已核验、未接入、未核验、未登录；暂停的账户记为「未接入」并在 note 说明；未核验时 `value=null`，`note` 写原因。

## 每日例行

任务定义在仓库里：`tools/collector/launchd/com.tokenbook.collect.example.plist`。
安装脚本会按本机路径渲染 plist、注册 launchd，按 plist 里写的钟点跑全量（默认本机 `13:00`，**本机时区**；请用 `--at` 改成你自己的钟点）：

```bash
./tools/collector/install_launchagent.sh                 # 安装（已装则覆盖后重载）
./tools/collector/install_launchagent.sh --at 13:00      # 换钟点（本机时区）
./tools/collector/install_launchagent.sh --uninstall     # 卸载（保留日志）
```

> **时区**：launchd 的 `StartCalendarInterval` 只认本机时区，不是北京时间。
> 请用 `--at` 设你自己方便的本机钟点。额度页会同时显示「下次触发（北京）」
> 和「本机钟点 · 时区」，两者不一致时会明确标注（本机若有夏令时，相对北京
> 一年里会漂一小时）。想核对本机当前调度：
>
> ```bash
> curl -s http://127.0.0.1:8770/api/collector | python3 -m json.tool | grep -A8 schedule
> ```

任务用 `/bin/bash` 启动 `tools/collector/run_daily.sh`，脚本内部再
`exec /usr/bin/python3 tools/collector/collect.py`。这样做的原因是 macOS TCC：
launchd 直接以 `/usr/bin/python3` 为 ProgramArguments 时读不了 `~/Documents` 下的仓库，
而 `/bin/bash` 已获「完全磁盘访问权限」，由它启动的 python 才能正常读仓库、写回账本。
换新机器时要先给 `/bin/bash` 开这个权限。

同名 plist 模板在 `tools/collector/launchd/`，渲染前记得同步 `run_daily.sh` 的参数。

日志：`~/Library/Logs/tokenbook/collector.log`（安装脚本会创建目录）。

```bash
launchctl kickstart -k gui/$(id -u)/com.tokenbook.collect   # 立刻跑一次
launchctl print gui/$(id -u)/com.tokenbook.collect | head -20
```

## 分档例行（小时 / 慢变）

每天一轮不够看额度，但把所有通道都改成每小时既费磁盘、又会把模型兜底变成一天 24 次。
所以按「数据多久会变」分三档，各跑各的：

| 档 | 通道 | 间隔 | 备注 |
|---|---|---|---|
| `daily` | 全部（含桌面 App） | 每天 13:00 | 唯一带截图、唯一允许模型兜底的轮次 |
| `hourly` | `web,cli` | 60 分钟 | `--rules-only --no-shot --no-login-prompt` |
| `slow` | `bills,subscriptions` | 6 小时 | 账单/订阅只有买东西那天才变 |

```bash
./tools/collector/install_schedule.sh              # 安装 hourly + slow
./tools/collector/install_schedule.sh --status     # 看状态
./tools/collector/install_schedule.sh --uninstall  # 卸载（每日任务不动）
./tools/collector/run_interval.sh hourly --force   # 手动跑一轮小时档
```

守门在 `should_run.py --tier hourly --window 60`：按「上一轮**开始**时刻」算间隔，
不是按结束（一轮 1~2 分钟，按结束算会把自己挡掉），留 5 分钟余量。
两档都不要求 `complete=true`——它们本来就是部分通道；每日档仍然只认完整轮，
残缺轮不会顶掉当天例行。

这几档不调模型兜底，规则没命中时**保留上次核验值**（`live_source_reason` 写清原因），
不会因为一条规则一小时没认出页面，就把早上读到的数打回「未核验」。真变了，
每日那轮的兜底会重读并纠正。

## 临时产物清理

每轮写回、写完 `run-complete.json` 后就地清理 `scratch/collect`：

- 非每日档本轮自己的截图：删（这些档默认也不截图）
- 48 小时前的 `*.png`：删（一轮 5MB 里 94% 是截图）
- 整轮目录：`hourly`/`slow` 留 7 天，`daily` 留 90 天
  （每日轮是唯一带桌面 App 证据、可被 `reparse_weekly_usage.py` 重读的轮次）
- `_reparse/` 这类下划线目录不动

想保留现场排查：`collect.py --no-prune`。

## 并发：同一份账本只允许一轮

锁文件是与 `billing.json` 同目录的 `collector.lock`（在数据目录里，不在仓库里）。
`collect.py` 启动第一件事就是非阻塞抢锁：

- 抢到 → 正常跑，锁文件里写进 `pid + 开始时间`，跑完显式释放；
- 抢不到 → 打印 `[skip] 已有采集在跑（pid=… 始于 …），本次退出，不动账本`，退出码 0。

为什么必须有这把锁：`writeback()` 是「整份读 → 改 → 整份写」。两轮重叠时，
先读的一方如果后写，会把自己那份旧快照盖回去，对方刚更新的账户退回旧值，
而 `as_of` 看起来仍然正常 —— 事后查不出来。宁可明确跳过一轮，也不要静默回滚。

确认没有别的采集在跑、确实要强行跑：`--ignore-lock`（或 `run_daily.sh --force`
走的是守门那一层，两回事）。账本写入改成 `.tmp` + `os.replace` 原子替换，
`server.py` 不会读到半个 JSON。

## 已知限制

- **Fish Audio**：账单页余额位置只渲染「剩余—积分」，需要登录后展开明细才有数字，目前标「未核验」。
- **Grok Bot / ChatGPT**：桌面端用量页需要先登录且窗口在前台；`clicks` 里写的是页面上的可见标签，改版后要跟着改。
- 模型只做兜底：规则覆盖的账户不会再送给模型；只有规则失配时才调用 `dsh --profile headless`（会消耗额度）。
- 规则是跟着页面结构写的，官网改版后可能失效——失效时会自动落到模型兜底，日志里会打 `[rules] ... 校验未通过` / `[llm] 兜底`。
- 自动更新 / 重新登录会让某些页面回到登录页，那几项就会标「未核验」——这是预期行为，不是故障。

## 该配哪些：按这三条判断

不要因为「有这个产品」就配。多配一个就多一份要维护的登录态。

1. **你在为它付钱** → 必配，并且带上它的**账单页**。否则「每个月花了多少」永远缺一块，只能手填。
2. **它会到期或重置，而且金额不小** → 必配。额度页的 30 天到期雷达就是把这类事提前摆出来。
3. **只是免费额度、随时能查** → 可以不配。

已经意义不大的别配：`gemini` 网页用量（长期满格、重置即回满，没有信息量），以及走桌面 App 的 `openai-pending` / `grok-bot-ultra` 路径（已改走网页，留着只作备份）。

## 三个最容易踩的坑

- **在 Chrome 里登录了，采集器里还是未登录。** 采集器只用 EgoLite 的会话；换 Chrome 登录，它照样读不到，还会把该账户记成「未登录」。
- **装了 `cua-driver` 不等于能读窗口。** 守护进程要先起来（`cua-driver serve`）；没起时错误是「守护进程没启动」，不是「App 没开」。
- **Devin 的 URL 里带组织 ID。** 复制官方地址时要把 `app.devin.ai/org/<your-org>/…` 换成你自己的那一段；`setup.py` 会提示 `<your-org>` 还没替换。
