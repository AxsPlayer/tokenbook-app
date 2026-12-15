<div align="center">

<img src="docs/images/logo.svg" width="84" height="84" alt="Tokenbook logo">

# Tokenbook

**你的本地 AI 订阅账本、模型评估台与本机运维面板。**

花了多少 · 还剩多少 · 哪个模型最值 · 服务与定时任务有没有挂，一屏看清。

`零依赖（纯 Python 标准库）` · `只绑 127.0.0.1` · `不上传任何凭据` · `数据与代码彻底隔离`

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)
![Runtime](https://img.shields.io/badge/runtime-stdlib%20only-2ea043)
![Collector](https://img.shields.io/badge/collector-macOS-111111?logo=apple&logoColor=white)
[![License](https://img.shields.io/badge/license-MIT-D41F35)](LICENSE)
[![Stars](https://img.shields.io/github/stars/AxsPlayer/tokenbook-app?style=social)](https://github.com/AxsPlayer/tokenbook-app/stargazers)

**中文** · [English](README.en.md)

[三分钟上手](#-三分钟上手) · [核心能力](#-核心能力) · [页面一览](#-页面一览) · [代码与数据隔离](#-代码与数据隔离) · [换机迁移](#-换机迁移零密钥) · [校验与发布](#-校验与开发)

</div>

<br>

<p align="center">
  <img src="docs/images/overview-light.png" alt="Tokenbook 总账页（明亮模式）：本月消费、历史趋势与各产品额度" width="100%">
</p>
<p align="center"><sub>总账页（明亮模式，运行在仓库自带的示例账本上，自带浅色 / 深色 / 跟随系统三种主题）· <a href="docs/images/overview-light-full.png">查看完整长图</a></sub></p>

---

## 为什么做 Tokenbook

订阅的 AI 产品和本地跑的服务越多，四个问题越难回答：

| 痛点 | 现实 | Tokenbook 的解法 |
|---|---|---|
| **额度与到期散落各处** | 十几个后台切来切去，快到期的那笔永远最后才知道 | **总账 + 30 天到期雷达**：月付/年付自动摊销、独立余额曲线，读不到就诚实写「未核验」 |
| **免费福利天天漏领** | 各家每日/每月白送的额度和签到散在网页与客户端 | **福利清单**：算清今天该领哪几个、折算多少钱、领没领一眼确认 |
| **选模型靠感觉和玄学** | 公开榜单和自己实际干活的体验差很远，积分性价比更是黑盒 | **6 维模型评估台**：用真题 + 0–100 连续计分 + 帕累托性价比前沿 + 前端审美并排盲测 |
| **本地服务与定时任务静默挂掉** | 脚本崩了、端口被占、外接盘掉了，三天后才发现 | **本机扫描 + 运维面板**：自动扫出本机服务与定时任务，勾选即监控，失败带归因 |

---

## 核心能力

- **账本与总账**：本月实付、原币构成、12 个月消费趋势、即将到期/重置提醒，不编数字、不拿旧数顶替。
- **6 维硬核模型评估台（`#/eval`）**：直连本地 CLI 调度多模型，覆盖**审美与前端 / 深度写作 / 硬核代码 / 高阶逻辑 / 投研深水区 / 产品架构** 6 大维度；输出 **0–100 连续分、帕累托性价比散点图、6 维热力矩阵**，以及**实景沙箱 iframe 并排审美盲测画廊**。
- **傻瓜式本机自动发现**：首次打开导引页，自动扫描本机已装 AI CLI、监听中的本地 HTTP 服务、以及 `launchd` / `crontab` 定时任务；**打勾确认即写配置**，不用手改一行 JSON。
- **零密钥换机迁移**：一键导出单一 `tokenbook-profile.json`（严格不含 API Key、Cookie、Webhook），换电脑直接导入即可恢复全部监控项。
- **零依赖 & 隐私优先**：纯 Python 3.9+ 标准库，`python3 server.py` 直接起；只绑 `127.0.0.1`，无云端、无埋点、不上传任何登录态。

---

## 三分钟上手

只需要 **Python 3.9+**，无需 `pip install` 或 `npm install`：

```bash
git clone https://github.com/AxsPlayer/tokenbook-app.git
cd tokenbook-app
python3 server.py
```

**macOS 用户可直接双击项目根目录的「启动 Tokenbook.command」**，支持 Git 工作副本和解压后的源码。首次启动会尝试安装当前用户的登录项。只想临时运行，可用上面的 `python3 server.py`。如果启动文件缺少执行权限，在项目根目录运行 `bash "启动 Tokenbook.command"`。

浏览器打开 **<http://127.0.0.1:8770/>**。首次使用会显示引导页。点击「建个人账本并开启统计」即可用本机日志查看真实用量，无需填写名字或登录订阅账户。默认位置 `~/tokenbook-ledger` 已存在时不会自动接管，请在「建你自己的账本」核对位置。想自选目录、核验余额或监控服务，可以继续使用下方六步向导。

```text
1. 写下你的名字  →  2. 一键建你自己的账本目录  →  3. 勾选要采的 AI 产品
4. 登录并试读    →  5. 扫一扫本机服务与定时任务（勾选纳管）  →  6. 跑一轮 & 装定时采集
```

如果你习惯命令行，或者直接交给 AI 编程助手部署：

```bash
python3 tools/setup.py --discover    # 只读扫描：本机 CLI、监听中的 HTTP 服务、定时任务
python3 tools/setup.py               # 交互式接入向导（只加不删）
python3 tools/init_ledger.py         # 初始化空账本骨架（余额一律「未核验」）
```

> [!IMPORTANT]
> 工作台本体与本机扫描跨平台。macOS 登录项和小时采集彼此独立，实际状态可在「设置」查看。新安装默认不创建付费模型任务或订阅定时采集。

---

### macOS 桌面预览版

Apple 芯片 Mac 可使用本地构建的磁盘映像。打开 DMG，将 Tokenbook 拖到「应用程序」并启动，默认浏览器会打开本机页面。应用复用已经运行的面板，退出时仅停止自己启动的服务。应用不会创建登录项，默认关闭自动修复、渠道试调用和外部通知。

构建机需要 macOS 12 或更高版本、Apple 芯片、Xcode 命令行工具、Git 工作副本及装有 Pillow 的 Python 3.11。在仓库根目录执行 `python3.11 packaging/build_macos.py build/preview --local-python`，输出目录需要是新目录。此模式在使用者的 Mac 上查找 Python 3.9 或更新版本。构建过程会检查应用签名、隔离启动和镜像完整性。本地临时签名供测试，公开分发前还需开发者签名和公证。

### macOS 后台运行与本机 Token 用量

如果源码放在「文稿」或「桌面」，后台任务可能报 `Operation not permitted`。在 Git 工作副本中运行 `python3 tools/stage_macos.py`，把运行文件复制到当前用户的应用支持目录。首次安装会生成用户级服务配置。先关闭手动启动的 Tokenbook，再在本机终端执行脚本打印的加载命令。已有配置会保留，升级时请核对生成的新模板。新账本可放在 `~/tokenbook-ledger`。采集任务需要从实际运行目录单独安装。

重复双击会复用已在线的面板。其他程序占用 8770 时不会结束该进程。如果系统拒绝注册，临时模式需要保留终端窗口。遇到「已配置，未加载」可检查系统设置中的登录项与扩展，并查看 `~/Library/Logs/tokenbook/server.log`。使用已有配置时启动器保留其指向的运行版本。

本地用量统计默认关闭，首次只检查已知日志目录是否存在。可在「设置 → 本机 Token 统计」随时开启或关闭。仅在打开总账或页面刷新时读取本机 WorkBuddy、CodeBuddy、Claude Code 和 Codex 的 JSONL 日志，在内存中按本地日期聚合。不把对话、文件路径或消息标识发给网页。各工具可能包含缓存、历史上下文或重复调用，用量不能换算成账户余额、实际支出或其他设备用量。网页积分需在 Tokenbook 专用浏览器里另行登录。

总账支持近 7 天、近 30 天和本月的用量趋势，可切换客户端，点柱形查看当天的模型占比。模型名沿用客户端记录，未能归属的计入「未标注」。缺少核验余额或同单位总额度时，利用率显示为未知。付费状态待确认的账户也可以在「录入月费」中填入实付金额。

「今天」汇总各分区待处理项。登录项未加载时，若没有运行要求、近期执行或连续探活失败的证据，先列入「待确认」。已确认的故障仍会标红。登录项和网址可用性分别展示，小时采集未加载时不会自动更新订阅额度。

## 页面一览

| 侧栏入口 | 解决什么问题 | 路由 |
|---|---|---|
| **今天** | 跨模块收件箱：只显示需要你动手的事（任务报错、服务挂掉、到期提醒、机器体检），全正常时直说「没有」 | `#/today` |
| **总账** | 本月消费与原币构成、12 个月趋势、30 天到期雷达、各产品独立额度曲线 | `#/overview` |
| **福利** | 各家每日/每月免费额度清单：折算价值、门槛与今日领取状态 | `#/free` |
| **模型** | 业内标杆参考 + 本机 CLI / API / MCP 直连实测 + Skills 包导出 | `#/models` |
| **评估** | 6 维真题评估台：连续计分、帕累托性价比散点图、热力矩阵、实景 UI 并排盲测 | `#/eval` |
| **任务** | 定时任务监控（`launchd` / `cron`）：分「要你处理 / 自动修复中 / 待确认 / 正常」，失败带归因 | `#/schedule` |
| **服务** | 常驻 HTTP 服务探活、重启计数、代码新鲜度、磁盘/外接盘/端口体检、告警与心跳 | `#/services` |

另有 **设置页（`#/settings`）**（随时重扫本机服务与任务、增删接入产品、导出/导入换机配置）和 **六步导引（`#/welcome`）**。

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/eval-light.png" alt="6 维模型评估台（明亮模式）">
      <p align="center"><b>评估</b> · 6 维真题连续计分、帕累托性价比前沿与能力热力矩阵</p>
    </td>
    <td width="50%">
      <img src="docs/images/free-light.png" alt="福利页（明亮模式）">
      <p align="center"><b>福利</b> · 只折算有明确单价的条目，站内积分不硬折人民币</p>
    </td>
  </tr>
  <tr>
    <td colspan="2">
      <img src="docs/images/welcome-light.png" alt="六步傻瓜导引（明亮模式）">
      <p align="center"><b>新手导引</b> · 六步点选完成账本初始化、产品接入、本机服务与定时任务自动发现</p>
    </td>
  </tr>
</table>

---

## 代码与数据隔离

Tokenbook 严格区分**代码（开源）**、**本机配置（用户目录）**与**账本数据（你指定的目录）**，三者互不混放：

| 层级 | 存放位置 | 里面放什么 | 是否进 Git |
|---|---|---|---|
| **代码与示例** | 本仓库（含 `data/` 示例账本） | 程序、前端、题库、采集规则、脱敏示例 | 是 |
| **本机配置** | `~/.config/tokenbook/` | `config.json`（账本路径与显示名）、`ops.json`（服务探活与体检）、`schedule-meta.json`（任务分组与别名）、`evals/`（评估记录） | **否** |
| **你的账本** | `~/Documents/tokenbook-ledger`（可自定义到 iCloud / 外接盘） | `billing.json`、`snapshot.json`、`accounts.json`、`learned_rules.json`、`.tokenbook.json`（归属标记） | **否** |

数据目录解析优先级（实现见 [`tools/data_path.py`](tools/data_path.py)）：`--data-dir` 参数 → `MODEL_DATA_DIR` 环境变量 → `~/.config/tokenbook/config.json` → 回退仓库 `data/` 示例账本。

---

## 换机迁移（零密钥）

换一台新电脑时，不用重新一个个配监控项：

1. 在旧电脑的 **`#/settings` → 换机迁移** 点 **「导出配置清单（零密钥）」**（或跑 `python3 tools/discover.py --export tokenbook-profile.json`）。
2. 把 `tokenbook-profile.json` 拷到新电脑（文件严格不含 API Key、Cookie、密码或飞书 Webhook，可安全放网盘/私有库）。
3. 在新电脑点 **「导入配置清单」**（或 `python3 tools/discover.py --import tokenbook-profile.json`），所有产品清单、HTTP 服务探活与定时任务分组一键恢复；再给需要登录的产品登一次即可。

---

## 设计原则

| 原则 | 底线做法 |
|---|---|
| **不上传** | 服务只绑 `127.0.0.1`；`POST` 强制同源且 `Content-Type: application/json`；不上传 Cookie、密钥或账本 |
| **不编数字** | 没核验过的额度写「未核验」；读不到账本返回 503，绝不拿过期缓存顶替 |
| **不擅自监控** | 本机扫描只展示候选清单，必须由你勾选确认才写入配置 |
| **不碰你的订阅** | 只读不写，不自动续费、不改路由、不代点危险按钮 |

---

## 校验与开发

```bash
bash tools/check.sh   # 需 Node 20+（仅用 node 命令，不装 npm 包）
```

依次跑完 6 步全量校验，任一步失败即非零退出：
1. `build_canonical.py --check`：派生模型表与快照一致性
2. `validate_data.py`：示例账本字段、枚举、ID 唯一与时区校验
3. `unittest`：规则、向导、评估判分器、本机发现与配置导入导出全部单元测试
4. `test_server.py`：Host / Origin / Content-Type 安全守卫、路径逃逸与降级测试
5. `validate_ui.js`：全页面渲染、侧栏导航与关键文案回归
6. `test_run_daily.sh`：定时采集守门逻辑（沙箱假仓库，不真开浏览器）

### 目录结构

```text
server.py                 零依赖 HTTP 服务与全部接口（Python 标准库）
web/                      前端：app.js 路由、operate.js 总账、eval.js 评估台、setup.js 六步导引、schedule.js 任务页
tools/
  discover.py             本机自动发现（CLI / HTTP 服务 / 定时任务）+ 零密钥配置导入导出
  evals.py                6 维模型评估引擎（连续计分、积分成本、帕累托前沿）
  eval_suites/            6 套机器可复核硬题库（JSON 数据，加题不改代码）
  setup.py                交互向导与命令行扫描
  collector/              采集器：catalog.json 产品目录、rules.py 规则、collect.py 调度
  schedule_monitor.py     launchd / cron 定时任务监控与日志追踪
  ops_sentinel.py         常驻服务探活、机器体检与告警汇总
  check.sh                6 步全量校验
  publish.sh              仅发布已审核且已同步到 origin/main 的版本
data/                     脱敏示例账本（首次运行与本地检查用）
tools/ci/check.yml.template  可选的 GitHub Actions 模板，默认未启用
docs/                     数据格式、评估设计、运维与接口文档
```

### 相关文档

- [数据格式与目录解析](docs/data-format.md)
- [模型评估体系设计](docs/eval.md)
- [常驻服务与定时采集](docs/operations.md)
- [HTTP 接口说明](docs/api.md)
- [安全说明](SECURITY.md)

---

## 参与贡献与许可证

欢迎提 Issue 与 PR。提交前请先跑 `bash tools/check.sh`，并建议启用仓库防误提交钩子：

```bash
git config core.hooksPath .githooks
```

[MIT](LICENSE) © 2026 Kexi
