# 数据格式与目录

工作台不存数据库，只读一组 JSON 文件。这一页说清：文件放哪、各管什么、读不到时会怎样。

## 目录解析顺序

实现见 [`tools/data_path.py`](../tools/data_path.py)，`server.py` 与 `tools/` 下的校验脚本共用同一套规则：

1. 命令行 `--data-dir /路径`
2. 环境变量 `MODEL_DATA_DIR`
3. `~/.config/tokenbook/config.json` 里的 `data_dir`（用户级配置，不在仓库里）
4. 回退到仓库 `data/`（**示例账本**，用于首次运行、测试与 CI）

本机配置示例（不要提交）：

```json
{
  "data_dir": "/path/to/your/ledger",
  "display_name": "你的名字",
  "avatar_initial": "你"
}
```

头像字留空则取显示名的第一个字。这两项也可以在设置页改。

## 归属标记

建库（导引第一步，或 `tools/init_ledger.py`）会在目录里写一个 `.tokenbook.json`：

```json
{
  "schema": "tokenbook-ledger/v1",
  "created_at": "2026-11-01T09:00:00+08:00",
  "owner": { "user": "you", "host": "Your-Mac.local", "name": "你的称呼" }
}
```

它说明「这个库是谁建的」。界面据此显示「归属 你的称呼 · Your-Mac.local」；拷来的、同事发来的库也会如实显示别人的归属，不会被当成你自己的余额。已有 `owner` 不会被一次「保存」改写——真要接管，先删掉这个文件再建。

`accounts.json`（采集清单）也放在这个目录里，由导引或设置页写入。

## 七个文件

| 文件 | 内容 |
|---|---|
| `snapshot.json` | 模型目录、调用通道、能力路由的 dated 快照 |
| `software.json` | 软件与桌面工具的核验摘要 |
| `billing.json` | 付费与额度账本。没核验过的余额必须标「未核验」，禁止编造 |
| `spend-history.json` | 演示用采集序列；仅在本机还没有真实采集时用来画额度趋势 |
| `comparisons.json` | 有证据的对比记录。没有并排评测就不打分 |
| `canonical.json` | 由 `build_canonical.py` 从快照派生的展示用型号表 |
| `requests.json` | 本地待办：「申请接入 / 申请改默认 / 申请补一次对比」。按钮只追加一条，不执行副作用 |

`billing.json` 是核心：每个账户一条，记余额、单位、核验时刻、套餐、重置周期、积分批次到期。页面上的每个数字都能追到这里的某条记录。

## 示例账本

仓库 `data/` 是从真实账本脱敏出来的示例，账户名统一带 `Example`，说明见 [`data/README.md`](../data/README.md)。

服务端会识别两种标记：

- `data_source.source === "repo"`：页面顶部挂「当前显示的是仓库自带的示例账本，数字均为演示」。
- 到期时间写成相对 token `example:+3h` / `example:+24h` / `example:-25m`：渲染时按当前时刻换算成绝对时间。这样示例里的「3 小时后到期」永远是 3 小时后，不会因为放久了变成过期条目。真实账本里一律写 ISO 绝对时间。

## 未核验与降级

- **没有核验时间的余额**标「未核验」，不参与「本月消费」的确定性断言。
- **配置的目录不存在或缺少账本**：`/api/billing` 返回 `503` 并写明原因，页面显示「读不到账本」。**故意不显示上一次的数字**——过期额度比没有额度更容易让人付错钱。
- **单个文件坏了**：`/api/meta` 会给出每个文件的时间、大小、哈希、记录数与校验结果，页面在侧栏与设置页如实显示，不静默跳过。

## 账本之外的本机文件

这两个文件不属于账本目录，但会影响页面，且都不该进仓库：

`~/.config/tokenbook/monthly-costs.json` —— 你在页面上录入的套餐实付价：

```json
{
  "usd_to_cny": 7.10,
  "items": {
    "example-buddy": { "amount": 49, "currency": "CNY", "cycle": "monthly" },
    "example-libtv": { "amount": 688, "currency": "CNY", "cycle": "yearly" }
  },
  "history": { "2026-11": { "usd_to_cny": 7.2, "items": { } } }
}
```

- 年付写周期原价，`cycle` 标 `yearly`，页面按月摊（`amount / 12`），避免把一整笔年费算进当月。
- 只有正数才算已录入；`0` 或空值表示「还没录」，不会被当成免费。
- `history` 保存每月快照，改汇率不会篡改历史月份。

`~/.config/tokenbook/claims.json` —— 免费额度领没领：

```json
{
  "items": {
    "workbuddy-daily": { "at": "2026-12-03T22:30:01+08:00", "by": "manual", "ok": true }
  },
  "log": [{ "id": "workbuddy-daily", "at": "2026-12-03T22:30:01+08:00", "by": "manual", "ok": true }]
}
```

只记「谁、什么时候、以什么方式、成没成」。**翻篇由前端按厂商钟点算**（每天 / 每周一 / 每月 1 号，可配 `resetHour`），服务端不猜时区。

## 任务元数据

`~/.config/tokenbook/schedule-meta.json` —— `#/schedule` 那一页的「谁叫什么、属于哪」：

```json
{
  "schema": "tokenbook-schedule/v1",
  "prefixes": ["com.yourco."],
  "serve_label": "com.tokenbook.serve",
  "projects": [
    { "key": "app", "label": "我的产品", "note": "一句话说这是干什么的" },
    { "key": "upkeep", "label": "本机维护", "note": "机器自己的事", "machine": true }
  ],
  "modules": [
    { "key": "app.etl", "project": "app", "label": "数据同步", "note": "每小时一次" }
  ],
  "repos": { "app": { "path": "~/code/app", "title": "我的产品" } },
  "repo_titles": { "app-repo": "我的产品" },
  "module_prefixes": { "com.yourco.etl.": "app.etl" },
  "jobs": {
    "com.yourco.etl.daily": {
      "name": "每日增量同步", "note": "拉昨天的订单", "module": "app.etl",
      "repo": "app", "order": 10, "local": "代码在本机，没进仓库"
    }
  }
}
```

- **为什么在配置里而不在代码里**：任务名、项目归属、仓库位置是这台机器的事实。写进仓库等于把使用者的产品路线图一起开源，换个人用还一条都对不上。
- `projects` / `modules` 的**数组顺序就是页面顺序**；`other`（兜底组）永远排最后。
- `module_prefixes` 按前缀批量归属，长前缀优先；`jobs[label].module` 精度更高，会盖过前缀规则。
- `jobs[label]` 里的 `local` 一写，页面就显示「本机脚本」，不会去猜某个仓库。
- 项目上加 `"machine": true` 表示这是**机器级项目**：跨仓库的基础设施（仓库同步、重启守护这类），不归任何产品。页面就不在这个项目的页头挂仓库链接——「本机维护 → 某个产品的仓库」只会让人以为这一块属于那个产品。每条任务自己的仓库/本机脚本说明照旧保留，抽屉里还能看到脚本从哪来。
- 字段缺省一律当没有：写错一个字段只是那一项不生效，不会整页报错；整个文件 JSON 写坏时退回内置兜底，页面顶部说明「配置读不了」。
- 权限 600。改完不用重启服务——读取按文件 mtime 自动换。

生成与体检：

```bash
python3 tools/schedule_meta.py            # 现状：项目数、任务数、指向不存在项的条目
python3 tools/schedule_meta.py --init     # 按本机实际任务生成待填模板（不覆盖已有文件）
```

## 写出规范

- 写入一律走临时文件 + `os.replace`，避免半截 JSON。
- `canonical.json` 只能由 `python3 tools/build_canonical.py` 生成，不要手改；`--check` 会在校验里比对它与 `snapshot.json` 是否一致。
- 原始行与字段不删除、不改名：同名同版本才归为同一展示身份，Flash/Pro、不同量化、不同运行档位不合并，等价关系未确认的不合并。
