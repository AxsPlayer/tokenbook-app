# HTTP 接口

服务只监听 `127.0.0.1`。所有响应是 JSON（静态资源除外），带 `Cache-Control: no-store`、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`。

## 守卫

| 检查 | 规则 | 失败返回 |
|---|---|---|
| Host | 只接受 `127.0.0.1` / `localhost`（含端口；缺 Host 头时放行，留给本机工具） | `403 host not allowed` |
| Origin（仅 POST） | 必须同源 | `403 origin not allowed` |
| Content-Type（仅 POST） | 必须 `application/json` | `415 expected application/json` |
| Body 大小 | 上限 32 KiB | `413 payload too large` |
| 路径 | 静态资源只能落在 `web/` 内 | `404` |

未知的 `/api/*` 一律 404，不会回落到静态文件。

## 只读

| 接口 | 返回 |
|---|---|
| `GET /api/snapshot` | 模型目录与通道快照 |
| `GET /api/software` | 软件与桌面工具核验摘要 |
| `GET /api/billing` | 额度账本；数据目录不可用时 `503` 并带 `reason` 与 `data_source` |
| `GET /api/comparisons` | 对比记录 |
| `GET /api/canonical` | 派生型号表；缺失时 `500` |
| `GET /api/requests` | 本地待办列表 |
| `GET /api/meta` | 每个数据文件的时间、大小、哈希、记录数、校验结果，以及本机设置与 `data_source` |
| `GET /api/settings` | 显示名、头像字、当前数据目录（不含密钥） |
| `GET /api/collector` | 最近一次全量采集：账户数、已核验/未核验、是否模型兜底、自学习规则数、launchd 状态与下次运行时间 |
| `GET /api/collect/status` | 采集进度（前端轮询用） |
| `GET /api/spend` | 额度趋势序列（来自采集历史） |
| `GET /api/schedule` | 定时任务清单（含 `project` / `module` 两层归属，顶层 `projects` 与 `categories`）、执行史与 24 小时失败摘要（子进程查询在服务端缓存，不让页面等 `log show`） |
| `POST /api/schedule/sync` | 排队补拉一次日志，立刻返回 `202`，页面随后自己轮询 `/api/schedule` |
| `GET /api/schedule/job?id=…` | 单个任务的详情与失败片段；未知 id 返回 `404` |
| `GET /api/ops` | 运维总览：四桶计数 `counts`（human 要你处理 / auto 自动修复中 / watch 待确认 / ok）、分桶条目 `items`、常驻服务探活与版本 `services`、机器体检 `checks`、自愈与通知记录 `actions`、告警通道与心跳状态。探活和体检在哨兵后台线程里做，这里拿缓存 |
| `POST /api/ops/refresh` | 立刻跑一轮哨兵（含机器体检），返回 `202` |
| `POST /api/ops/test-notify` | 往配置的飞书机器人发一条测试消息 |
| `POST /api/ops/test-heartbeat` | 立刻向外部心跳地址报一次平安 |
| `GET /api/costs` | 本月月费、原币构成、历史快照、汇率，以及 `server: {stale, booted_at, code_mtime}` |
| `GET /api/claims` | 免费额度领取记录 `{items, log}` |
| `GET /api/skills` | 本机 CLI / API / MCP 通道与最近测试结果 |
| `GET /api/skills/bundle.zip` | 下载全部 Skills 打包 |
| `GET /api/skills/<id>/download` | 下载单个 Skill |

### 项目与子模块

归属分两层：**项目**回答「这是哪个产品 / 哪份代码」，**子模块**回答「产品里的哪一块」。只分一层会两头不讨好——按用途分的「生活记录」会把录音和自媒体采集塞进同一堆；只按仓库分，十几个任务又平铺在一个名字下，看不出哪几步是一条流水线。

这两层**不写在代码里**，全部来自本机配置 `~/.config/tokenbook/schedule-meta.json`（格式见 [`data-format.md`](data-format.md#任务元数据)）。开源版里只有三组内置兜底，对任何机器都成立：

| 项目 | 子模块 | 收什么 |
|---|---|---|
| `workbench` 本工作台 | `workbench.collect` / `workbench.runtime` | 额度与账单采集；这一页自己的服务与浏览器驱动 |
| `vendor` 第三方软件 | `vendor.update` / `vendor.proxy` / `vendor.input` / `vendor.remote` / `vendor.other` | 安装包自带的更新器与后台服务（按 bundle id 认） |
| `other` 其他任务 | `other.custom` | 配了自己的前缀、但还没配子模块的任务 |

自己的项目写在配置里，`projects` / `modules` 数组的顺序就是页面顺序（兜底的 `other` 永远排最后）。每条任务带 `project` 与 `module`（`category` 保留为 `module` 的别名，旧客户端仍可读）。顶层 `projects` 是页面用的两层结构，`categories` 是同一批子模块的平铺视图。

`projects[]` 与 `modules[]` 的 `runs_24h` / `fails_24h` 只累计**定时任务**。常驻服务的 `runs_24h` 是「重启了几次」，和「跑了多少轮」不是一回事，混进来会让分组数字虚高，也对不上只画定时任务的曲线。

归属判定四层，越靠前越具体：配置里逐条写的 `module` → 配置里的 `module_prefixes`（长前缀优先）→ 本工作台自己的 label（服务归「常驻服务」、按点跑的归「采集」）→ 第三方 bundle id。全都不中时，带你自己前缀的任务进 `other.custom`，其余兜到 `vendor.other`——任务不会消失，也不会被强行塞进某个产品。

`GET /api/schedule` 的顶层还有 `profile: {configured, path, projects, modules, jobs, error, dangling_modules}`。`configured: false` 表示还没有配置文件（页面会提示怎么生成模板）；`error` 非空表示文件读不了或 JSON 写坏了——两种情况任务照样列出来，只是名字按 label 自动生成。

界面默认不展示 `vendor`，只在清单底部留一行数量与失败数；`?vendor=1` 可展开。已停用的任务同理（`?disabled=1` 展开，见下文）。排序是三层：项目 → 子模块 → 任务；任务层先定时后常驻，再按状态（还没好的排前面）、配置里的 `order`，最后按名字。`order` 是**模块内名次**，每块都从 10 起，换项目不会互相挤。

顶层还有 `server: {host, port, url}`——这一页自己的地址（默认 8770）。`serve_label` 指定的那条会多两个字段 `listen`（`127.0.0.1:8770`）与 `url`，页面就靠它在「工作台服务」那一行写出端口，不用人翻日志。

`listen` 不是只给 serve 用的：任何常驻服务的 `ProgramArguments` 里带 `--port N`，都会自动解析成 `listen: 127.0.0.1:N` 与对应 `url`。

每条任务的 `desc` 是一句「它在做什么」，来自配置里那条任务的 `note`。抽屉里单独一行「它在做什么」，鼠标悬停在任务名上也能看到；没有说明的任务这个字段是空串，页面不渲染那一行。

仓库不是「一个项目一个」：同一个模块里，有的任务在仓库里，有的只是本机脚本，还有的来自第三方。所以每条任务单独下发 `repo`，项目与子模块各自汇总成 `repos` 数组：

- `repo` 形如 `{name, title, path, url, local}`。`name` 以 `git remote` 为准（本机目录名可能还是改名前的旧名字）；`title` 是给人看的产品名，来自配置的 `repo_titles`；`local: true` 表示代码在本机但不属于任何仓库（此时 `url` 为 `null`，页面画虚线「本机脚本」，不冒充某个仓库）。
- 归属顺序：配置里那条任务的 `local` → 配置里 `repos[key].path`（且那个目录真的是 git 仓库）→ `ProgramArguments` 里第一个绝对路径向上找 `.git`。三条都不成立就不显示仓库，宁缺毋滥。
- `projects[].repos` / `modules[].repos` 是该层出现过的仓库（按任务数排序），`repo` 只在唯一仓库时保留，方便旧客户端。
- 页面在项目页头挂仓库链接；一块里混了别的仓库时，只在**例外的那一行**标「这条代码在哪」——主流仓库页头已经写了，每行重复一遍等于噪音。
- `projects[].machine: true` 表示这是**机器级项目**（如「本机维护」）：任务是这台机器的维护，不属于任何产品仓库。此时 `repos` 恒为空数组、项目页头不挂仓库标签，但每条任务自己的 `repo` 照常下发——抽屉里那行「代码在哪」还得说清脚本从哪个仓库装进来。

**已停用的任务**（plist 写 `Disabled`，或 `launchctl disable` 过，且当前没在跑）会带 `hidden: true`：它们不进 `summary` 的计数，也不占清单里的位置，页面只在底部留一行「另有 N 个已停用的任务未列出」，点开才出现（`?disabled=1` 直接展开）。数据本身照常下发，因为「停过什么」也是审计信息。两个边界：还在跑的（进程活着、只是挡了自启）不算 `hidden`；`vendor` 也不参与——那一块本来就整块收在脚注后面，里面写「已停用」反而是有用的事实。

### 执行史怎么来

**状态**读 `launchctl list/print`（pid、runs、last exit code，实时）；**时间线**读统一日志里的 `exited due to …`（时间、退出码、耗时），首轮回溯 24 小时，之后按游标增量拉。读不到统一日志时状态照常，曲线只从监控启动后开始——`sync.error` 会写明原因，页面不会画一条假曲线。

需要重新回溯时调用 `POST /api/schedule/sync`（空对象 `{}`）：排队执行 `log show`（约 20 秒），立刻返回 `202 {queued: true}`，页面随后自己轮询。它只把 launchd 自己打的记录并进 `scratch/schedule/events.jsonl`，不写账本、不触发任何任务。用 POST 是为了走同源校验——一次 `log show` 要吃掉几十秒 CPU，不能让别的网页挂张图片就反复触发。

## 写入

所有写入都是本机文件的追加或覆盖，没有副作用执行。

### `POST /api/requests`

```json
{ "type": "access" | "change_default" | "compare",
  "model_id": "…", "model_name": "…",
  "route_id": "…?", "route_name": "…?", "note": "…?" }
```

同样类型且指向同一型号/路由的待处理申请不会重复追加：返回 `200` 与 `duplicate: true`。

### `POST /api/claims`

```json
{ "id": "workbuddy-daily", "by": "manual", "note": "" }
{ "ids": ["workbuddy-daily", "doubao-daily"], "by": "manual" }
{ "id": "workbuddy-daily", "clear": true }
```

`ids` 用来一次记一组（页面上「本组全部已领」）：**先验完全部 id 再写盘**，其中一条不合法就整组不写，不会出现「点了一次只领到一半」。单次上限 200 条。

`clear: true` 撤销领取记录（同样支持 `ids`）。`by` 只接受 `manual` / `auto`；`ok: false` 记一条「点了但没成功」，用于留痕。

### `POST /api/claims/summon`

```json
{ "id": "workbuddy-daily" }
```

用本机的桌面自动化组件走完客户端里前面几步（账号菜单 → 成长计划），把签到面板推到前台。返回 `{ok, app, panel, steps, then, verified: "panel-opened"}`。

**它不代点最后一颗按钮，也不写领取记录**：WorkBuddy 的成长计划弹窗打开后整棵可访问元素树从 395 条掉到 15 条（只剩窗口外壳），「领取礼物」在辅助功能里不存在；按截图坐标点会偏到旁边的「购买积分」上。所以这里只做到「按钮出现在眼前」。失败时 `ok: false` 并带 `reason`：`no-driver`（本机没有可用的桌面自动化组件）、`no-daemon`（守护进程没起）、`app-not-running`、`step-failed`（带第几步、哪个元素）。只有实测过的条目在白名单里，其余返回 `404`。

### `POST /api/claims/open-app`

```json
{ "app": "Qoder" }
```

把某个客户端唤到前台，返回 `{ok, installed, app, note}`。有些额度官方写明只能在客户端领（Qoder、WorkBuddy、豆包、TRAE），网页替不了，服务只负责把 App 打开，签到那一颗仍要人按。客户端名先按白名单正则校验再交给 `open -a`；本机没装返回 `installed: false`，不算错误。

### `POST /api/costs`

```json
{ "usd_to_cny": 7.10,
  "items": { "example-buddy": { "amount": 49, "currency": "CNY", "cycle": "monthly" } } }
```

写入 `~/.config/tokenbook/monthly-costs.json`，同时把本月快照并进 `history`。年付标 `cycle: "yearly"`，按月摊。

### `POST /api/settings`

```json
{ "display_name": "…", "avatar_initial": "…", "data_dir": "/path/to/ledger" }
```

写入 `~/.config/tokenbook/config.json`（用户级目录，不在仓库里）。

### `POST /api/collect`

触发一轮采集，返回进度流或最终摘要（按实现）。`GET /api/collect/status` 用于轮询。

### `POST /api/skills/test`

```json
{ "id": "claude-code", "mode": "probe" }
```

测一条本机通道（CLI / API / MCP）能不能真调通。`mode: "probe"` 零消耗，只查登录态与鉴权；`mode: "live"` 发一次最小真实调用（会消耗额度）。结果写进 `~/.config/tokenbook/skill-tests.json`，下次打开页面直接显示「上次什么时候测的」。

### 接入向导

| 接口 | 用途 |
|---|---|
| `POST /api/setup` | 勾选哪些产品、写数据目录下的 `accounts.json`（保存前自动备份旧清单） |
| `POST /api/setup/ledger` | 生成账本骨架（等价于 `tools/init_ledger.py`，只补空结构） |
| `POST /api/setup/login` | 打开某产品的登录页 |
| `POST /api/setup/probe` | 试读一个产品：只跑规则、不调模型，把这次结果原样报回 |

## 降级约定

| 情况 | 行为 |
|---|---|
| 数据目录不存在 / 缺账本 | `/api/billing` → `503` + `reason`；页面显示「读不到账本」，**不回退到上一次的数字** |
| 单个文件缺失 | `/api/meta` 标记该文件 `ok: false`；依赖它的页面局部空态，不整页崩 |
| `server.py` 比进程新 | `/api/costs` 的 `server.stale = true`，页面挂黄条提示重启 |


### 任务的 `verdict`

`/api/schedule` 的每个任务都带 `verdict`（由 `tools/ops_rules.py` 判定）：

| 字段 | 含义 |
|---|---|
| `triage` | `human` 要你动手 / `auto` 系统在修 / `watch` 待确认 / `ok` |
| `health` | `ok` `alert` `hollow`（疑似空跑）`stale`（产出过期）`failing` `overdue` `flapping` `offline` `unloaded` `idle` |
| `category` / `category_label` | 失败归因：`network` `rate_limit` `timeout` `auth` `permission` `volume` `missing_path` `port` `crash` `code` `silent`（失败却没有任何输出）`missed` `stale` `hollow` `unknown` |
| `reason` / `hint` | 日志里那句原因 / 下一步该做什么 |
| `contract_defined` | 这个任务有没有写契约 |
| `heal` | 自愈预算：`{used, limit, tries, last_at}` |

`summary.triage` 是这四桶的计数（第三方与已停用的任务不计）。
