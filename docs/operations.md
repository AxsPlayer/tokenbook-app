# 常驻服务与定时采集

这一页是运维细节：怎么让它开机自启、为什么定时任务会「到点没跑」、断了之后怎么补。**只想看页面**的话，`python3 server.py` 就够了，不用读这里。

## 端口

固定 **8770**，只绑定 `127.0.0.1`。端口被占用时**直接报错退出**，不会自己换一个——换了等于别处写死的 `http://127.0.0.1:8770` 全部失效，而且得翻日志才知道漂到哪儿去了。报错里会带占用者的进程名与 pid。

换端口只在一种情况下做：本机另有产品也要 8770。改 `server.py` 的 `--port` 默认值、`tools/restart.sh`、`tools/load-serve.sh` 里的 `PORT` 三处，保持全局一份。

```bash
python3 server.py --port 8770 --data-dir "$HOME/Documents/model-ledger"
```

页面左下角写着 `127.0.0.1:8770`（点一下复制整条地址）；定时任务页「工作台服务（当前页面）」那一行的计划列也写着同样的地址。

端口被别的东西长期占着时，launchd 会每 10 秒重试一次，并把这条错写进 `~/Library/Logs/tokenbook/server.log`——它是在提醒你端口冲突要处理，不是噪音。真冲突了就改端口（上面三处一起改），别去清日志。

## 常驻服务（launchd）

先把模板里的占位符换成你的路径，再加载。**不要直接对仓库里的模板 `launchctl load`**：

```bash
mkdir -p ~/Library/LaunchAgents ~/Library/Logs/tokenbook
sed -e "s#/PATH/TO/model-management#$(pwd)#g" \
    -e "s#/Users/YOU#$HOME#g" \
    tools/launchd/com.tokenbook.serve.example.plist \
    > ~/Library/LaunchAgents/com.tokenbook.serve.plist
bash tools/load-serve.sh
```

`load-serve.sh` 会：腾出 8770（只停本仓库的 `server.py`，别的程序占着就报错退出）→ `plutil -lint` 自检 → `bootstrap` 失败时回退 `load -w` → 等到真的返回 200 才报成功 → 打印 launchd 状态与数据源。

已经写好 plist 之后，也可以自己执行：

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.tokenbook.serve.plist
```

### 两个必须知道的坑

- **必须在自己的终端里跑。** 由其他进程（IDE、自动化会话）发起会报 `Bootstrap failed: 5: Input/output error`——换成一个 `/bin/sleep 60` 的最小 plist 也一样，这是 launchd 的 GUI 域限制，不是 plist 写错。
- **plist 经 `/bin/bash` 启动而不是直接拉 `python3`**：macOS TCC 不允许 launchd 直接启动的 `/usr/bin/python3` 读 `~/Documents`。所以走 `tools/serve.sh`。

加载过一次就够了，之后登录自动带起。

```bash
launchctl kickstart -k gui/$(id -u)/com.tokenbook.serve   # 重启
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.tokenbook.serve.plist   # 卸载
bash tools/restart.sh                                            # 改完代码后重启并校验
```

### 改了代码为什么界面没变

服务进程是常驻的，`.js` / `.css` 会被浏览器重新拉，但 **`server.py` 不会自动重载**。`/api/costs` 的 `server.stale` 会在「进程启动时间早于 `server.py` 修改时间」时为 `true`，页面底部据此挂一条黄条提示。

改完 `server.py` 后跑：

```bash
bash tools/restart.sh
```

它重启服务、轮询接口，确认返回的汇率与 `stale: false` 才算完。

## 服务没起来：端口守护

`KeepAlive` 只管「进程退出了」。下面三种情况它一样救不了，重启后看到的「服务停了」多半就是其中之一：

1. **进程活着，端口没开**——启动时卡住、死锁、读不到数据就不吭声地停在那儿。launchd 看着「还在跑」，什么也不做。
2. **开机时依赖没就绪**——外接数据盘挂载晚于 launchd，依赖外接盘的服务第一次启动就失败；`ThrottleInterval` 到点放弃，之后不再试。
3. **plist 没被加载**——重启后 LaunchAgents 偶尔漏加载，这时候 `kickstart` 会报「找不到服务」，得先 `bootstrap`。

所以另起一路旁路，每 3 分钟按**固定端口**探一次：

```bash
python3 tools/service_guard.py              # 探一轮，该拉就拉
python3 tools/service_guard.py --dry-run    # 只看结论
python3 tools/service_guard.py --list       # 打印守的是谁
bash tools/load-service-guard.sh            # 装/重装（要在自己的终端里跑）
```

默认只守本工作台自己（`com.tokenbook.serve`，端口 `8770`）。要把其它本机常驻服务也纳入端口守护，在用户级配置 `~/.config/tokenbook/services.json` 里登记（不在仓库里）：

```json
{
  "schema": "tokenbook-services/v1",
  "services": [
    {"label": "com.example.web", "name": "示例站点", "port": 8080, "path": "/", "expect": "示例"},
    {"label": "com.example.api", "name": "示例接口", "port": 8081, "path": "/health", "expect": "", "needs": "/Volumes/example-disk"}
  ]
}
```

只守「有固定端口、常驻监听」的服务；走 unix socket 或按需起停的进程仍由各自的 `KeepAlive` 管理。

判定与动作分三档，**没有「端口通了就算好」这一说**：

- `ok`：端口在听，且认得出是我们的人（响应体含 `expect` 门牌字样）→ 不动。
- `dead`：端口没人听 → `launchctl kickstart`；进程还在 `running` 就用 `-k` 重建，不在就普通 kickstart，`not-loaded` 再兜底 `bootstrap`。
- `foreign`：端口在听但门牌不对（别的程序占了）→ **绝不杀**，只报警。「端口被占」和「服务挂了」是两件事，杀错进程比服务停着更贵。

两个防抖：

- **拉起后要复检**：`launchctl` 返回 0 不算成功，两秒后端口真开了才算。
- **30 分钟最多拉 3 次**：超过就停手，日志写「等人工看」。代码改坏的时候，无限重启只会把日志刷爆，还掩盖掉真正的原因。

依赖外接盘的服务可配置 `needs: "/Volumes/example-disk"`：盘没挂时判 `waiting` 直接跳过——这时候拉起来它也会立刻退出，不算服务的错，也不占重试配额；盘挂上后下一轮自然接上。

日志在 `~/Library/Logs/tokenbook/service-guard.log`，**只写有动作的轮次**（被拉起、拉起失败、停止重试、等依赖），全好的轮次一个字都不写。

退出码只有两种：`0` 全好（包括「刚被自动拉起、现在已经好了」——这不需要你动手，
标成失败只会让你习惯性忽略告警）；`2` 端口被别人占着，或有服务反复拉不起来。
救过几次在日志里逐条可查，不用靠退出码统计。

## 其它本地产品的常驻服务

如果你本机还有其它独立仓库的本地 Web 服务需要开机自启，不该往别人仓库里塞 plist，
可以把清单写在 `~/.config/tokenbook/product-services.json`，由脚本统一生成包装脚本与 plist 到
`~/Library/Application Support/tokenbook/services/` 和 `~/Library/LaunchAgents/`：

```json
{
  "schema": "tokenbook-product-services/v1",
  "products": [
    {
      "key": "demo",
      "label": "com.example.demo.web",
      "name": "示例服务",
      "port": 8080,
      "cwd": "~/code/example-demo",
      "command": ["/usr/bin/python3", "server.py"],
      "signature": ["server.py"]
    }
  ]
}
```

```bash
python3 tools/install_product_services.py --status    # 现在什么状态
python3 tools/install_product_services.py --dry-run   # 只看会写什么、端口归谁
python3 tools/install_product_services.py             # 装/修复，幂等
python3 tools/install_product_services.py --only demo
```

两条原则：

- **一个端口只能有一个 supervisor**：如果某个项目自己已经装了 launchd 常驻，只把它放进 `services.json` 探活，不要在这里再装一份同端口任务，否则两个 supervisor 会互相撞 `Errno 48`。
- **只装长期服务，不装纯前端 dev server**：开发期临时预览随 `npm run dev` 起即可；端口被占时脚本只会在确认占着的是同一个服务时才停掉重装，对不上直接中止并报告占用者。

## 定时采集

```bash
bash tools/collector/install_launchagent.sh
```

细节见 [`tools/collector/README.md`](../tools/collector/README.md)。下面只记那些「不看就会踩」的部分。

### 时区

- `StartCalendarInterval` 的钟点是**本机时区**，不是北京时间。
- 工作台展示一律按 **Asia/Shanghai**。
- 采集状态卡同时显示「下次触发（北京）」和「本机钟点 · 时区」，两者不一致时明确写出来。
- 采集目录名 `scratch/collect/YYYYmmdd-HHMMSS` 里的时间戳是 `datetime.now()`（本机时区）；服务端解析时必须按本机时区还原，按北京时间解析会凭空多算一个时差。

### 准点的三个前提

launchd 到点会触发，但要真跑起来还要求：① 机器不睡 ② 数据目录已就绪 ③ 断电后能自启。采集状态卡读 `pmset -g custom` 如实分开说：

- `sleep 0`（常开台式机）→ 显示「本机不休眠，常开即可」。**只在 `sleep > 0` 时**才建议 `sudo pmset repeat wakeorpoweron MTWRFSU 08:55:00`。
- `autorestart 0` → 显示「断电后不自启」。常开机器真正的失败模式是停电，不是休眠；要自启：`sudo pmset autorestart 1`。
- 读不到电源策略 → 一律按「未知」展示，不默认成 0，也不默认成「不会睡」。

另外，launchd 的用户级代理需要**已登录的 GUI 会话**：锁屏没事，注销或停在登录窗口就不会跑。

### 断电/重启后的补跑

plist 里 `RunAtLoad=true`，登录或加载时会跑一次 `run_daily.sh`。它不无条件采集，先过一道守门：

- 只认 `scratch/collect/*/run-complete.json` 且 `complete: true` 的轮次。目录名只代表开始时刻；`capture-summary.json` 在抽取之前就写了，都不能当完成证据。
- `complete` 由采集器自己算：`attempted >= configured`（真正该采的启用账户数）。**「跑完」不等于「采全」**——只覆盖两三个账户的残缺轮次不会顶掉一整天的例行。
- 判据不是「过了几小时」，而是「**今天这次该做的采集做过了没有**」：拿最近一次完整采集的时刻，和「最近一次应触发时刻」比，比它早就得跑。
- 超期按「最近一次应触发时间 + 45 分钟宽限」判断，不是固定 26 小时。
- 强制跑：`tools/collector/run_daily.sh --force` 或 `COLLECT_FORCE=1`。

判定实现在 [`tools/collector/should_run.py`](../tools/collector/should_run.py)，可用 `COLLECT_NOW` / `COLLECT_SCHEDULE` 固定时钟与调度时刻来验算。回归测试是 `bash tools/test_run_daily.sh`（已并入 `tools/check.sh`，在假仓库里跑，不会真开浏览器）。

### 登录交接之后，采集为什么会整段停

交接登录页用的是 EgoLite 的另一个空间（`model-management 登录`），`handOff()` 之后浏览器控制权归用户。只要这个控制权没回到代理手里，**下一个定时轮**就会在 `task.listTabs` 处直接抛错退出：

```
Control of this task space is with the user ... so browser commands are paused
```

以前的表现是「web 记 0 个账户、账本停在旧值、界面只是没变化」，看起来像「登录没生效」。现在两处都收敛了：

- `tools/collector/capture_web.mjs` 在建页之前检查 `model-management 额度采集` 空间的归属，`user` / `agentDelegatedToUser` 就 `takeOverTaskSpace()` 收回。这个空间是采集专用的，用户不会在里面干活，收回是安全的；登录空间不碰。
- 整段没跑起来时写 `_web-error.txt` 并在日志里说明，不再和「真的没变化」混在一起。

自查：`scratch/collect/<最近一轮>/_ego.stderr.log` 里若有 `took_back`，说明那一轮是从用户手里收回后才跑的。

### 手动验一次登录态（登完马上消报警）

登录完不用等整点。导引页第 4 步「逐个登录并试读」里，单行「试读」只跑那一个产品，几秒到十几秒；「试读全部」会四个一批跑完。只跑规则、不调模型，也不写月费。

试读结果落在 `scratch/probe/<时间>/`，运维面板把它和正式采集轮次放在一起当登录态证据（按时间排序）。所以**登好、点一次试读，那条「N 个账户掉登录」会自己消失**，不用等两分钟的哨兵循环。

命令行等价：

```bash
python3 tools/collector/collect.py --only openrouter,workbuddy \
  --channels web --rules-only --no-shot --no-login-prompt --probe
```

`--probe` 把结果写进 `scratch/probe/<时间>/`，不写 `scratch/collect/`。别省这个参数：省掉就落进采集轮次池，多出一个只读了两个账户的 daily 轮，界面「最近一次采集」会显示成 `1/15 未跑完`，还会掺进补跑守门的判断。试读不进轮次池就是为了不制造这种假象。

结果看 `_manifest.jsonl` 的 `login_required` 和 `extracted.json` 里的读数。`--no-login-prompt` 只压弹窗，`login-required.json` 照写——所以「试读」能明确区分「要登录」和「规则没命中」。

**试读只解决登录态。** 面板上另一条「采集过期」它碰不到：那要一轮 `tier=daily` 且 `complete=true` 的采集，走导引页第 5 步「跑一轮」（`run_daily.sh --force --no-llm`）或等每天 13:00 自动跑。

CLI 渠道的「掉登录」也不靠试读：`claude-code-cli` 是 `cli_chat`，一测就是一次真实问答，哨兵不自动探。要么在终端登一次让下一轮采集恢复，要么去模型页手动测一次。




`#/schedule` 不靠任何自建埋点，只读系统已有的两处事实：

- **状态**：`launchctl list` + `launchctl print <domain>/<label>`（pid、`runs`、`last exit code`、是否载入）。8 秒缓存，页面请求不会打爆 launchd。
- **执行史**：统一日志里 launchd 自己打的那行 `exited due to exit(N) / SIGxxx, ran for Nms`。`log show` 把 24 小时扫一遍要二三十秒，所以只在后台线程做一次回溯（`MM_SCHEDULE_MONITOR=0` 可关），之后按游标增量拉；结果落在 `scratch/schedule/events.jsonl`（已被 `.gitignore` 排除）。

清单先按项目分块，项目内部再分子模块。这意味着**得先告诉它「你的项目叫什么」**：

```bash
python3 tools/schedule_meta.py            # 看现状：配了几个项目、几条任务、哪里对不上
python3 tools/schedule_meta.py --init     # 按本机实际任务生成待填模板
```

模板写到 `~/.config/tokenbook/schedule-meta.json`（权限 600，不进仓库），里面列着本机每条任务的 label，`name` 留空——填上名字、把 `module` 指到你的项目即可，页面按文件 mtime 自动换，不用重启服务。完整字段见 [`data-format.md`](data-format.md#任务元数据)。

不填也能用：任务照常列出、照常监控，按 label 自动命名，分组只有「本工作台 / 第三方软件」，页面顶部会有一句提示说这件事。仓库里没有留任何人的项目名——那些属于机器，不属于代码。

项目块各带边框与页头，块之间是真隔离——A 产品的备份和 B 产品的采集没有关系，混在一片里只会让人以为是同一套东西的两步；子模块头是一条铺满宽度的浅灰分节带：名字前一道竖标、名字回到墨色、比项目名小一档（16px / 14px），它们同属一个产品，所以不做成第二张卡。三级灰阶依次是 卡片白 → 子模块带 → 项目页头（页头最深），深浅本身就是层级，不再靠虚线。定时任务和常驻服务混在同一块里：同一套东西本来就既有按点跑的、也有一直挂着的，按运行方式切开会把同一件事拆成两半。有失败的项目/子模块，标题与左侧竖条变红。

第三方软件（更新器、远程控制服务）**默认不进清单**：它们不参与本机任何工作，却占了三分之一的条目。但它必须留下痕迹——清单底部一行写明「另有 N 个第三方软件任务未列出，其中 M 次失败」，带「查看」入口（也可用 `#/schedule?vendor=1` 直接展开）。顶部的「在册任务」是全量，「全部」筛选项只数可见的，两者差的就是这一行。

几条必须保持一致的口径：

- `SIGTERM / SIGKILL / SIGINT / SIGHUP` 记「被终止」（amber），不算失败。改配置重启每次都会留一条 SIGTERM，全算失败的话失败面板永远清不空。其余信号和 `exit(N≠0)` 才算失败。
- 每 3 秒级的高频守护任务（如 SogouServices）不进聚合曲线，否则纵轴被它一个人占满；它仍在清单里单独标「高频」。
- 第一格只覆盖回溯窗口的一半时会丢掉，不画一个从 10 爬到 22 的假斜坡。
- 读不到统一日志时，状态照常显示，曲线只从监控启动后开始，页面在 `sync.error` 里写明原因。

## 运维哨兵：判定、归因、自愈、升级

工作台服务里有一个后台线程（`tools/ops_sentinel.py`），两分钟一轮：

1. **探活**：常驻服务逐个打 HTTP（端口守护的清单 + 契约里写了 `health` 的），不只看进程在不在。
2. **判定**：每个任务归进四桶之一——要你处理 / 自动修复中 / 待确认 / 正常（规则在 `tools/ops_rules.py`，有单元测试）。
3. **归因**：从日志尾部挑出原因并分类。网络、限流、超时会自动重试（退避 1 / 5 / 15 分钟，每任务每小时最多 3 次）；权限、文件缺失、外接盘、登录过期、代码错误不重试，直接交给人。失败却一个字没留的单独算 `silent`——那本身就是要修的问题。
4. **自愈留痕**：每次重试、补跑都写进 `scratch/schedule/actions.jsonl`；端口守护拉起服务的记录也读进同一条时间线。服务的拉起只归端口守护，哨兵不重复拉。
5. **升级**：要你处理的事持续超过 `escalate_after_minutes`（默认 60）才推飞书，同一件事只推一次，恢复再推一次；安静时段只攒不推。
6. **外部心跳**：每 N 分钟向机器外的地址报平安。Mac 睡了、断网了、这个服务挂了，报平安就停，外面那一头会通知你——本机无法报告自己的死亡。
7. **每日摘要**：每天一次（默认北京 09:00），汇总要你处理的、自动处理过的、待确认的。

### 配置

`~/.config/tokenbook/ops.json`，或仓库根的 `ops.local.json`（不入库，后者覆盖前者）。模板：`tools/ops.example.json`。改完两分钟内生效，不用重启。

- `notify.feishu_webhook` / `feishu_secret`：飞书自定义机器人
- `heartbeat.url`：外部心跳地址（如 Healthchecks.io 的 ping URL）
- `checks`：机器体检项，类型有 `disk` `volume` `http` `file_fresh` `expires` `ports` `sleep` `spend`
- `jobs.<label>`：任务改名（`name`）与契约（`contract`）

### 任务契约

没写契约的任务按默认规则判：退出码 0 算成功，网络类失败重试 2 次，「近 24 小时 ≥4 次、每次都不到 300ms」标为疑似空跑（待确认，不打扰）。写了契约可以说得更准：

```json
"com.example.etl.daily": {
  "name": "每日增量同步",
  "contract": {
    "success": {
      "alert_exit_codes": [1],
      "min_duration_ms": 500,
      "freshness": { "path": "~/data/etl/last-run.json", "max_age_minutes": 1500 }
    },
    "on_failure": { "retry": { "max": 2, "only": ["network", "rate_limit", "timeout"] }, "catch_up": true, "escalate_after_minutes": 60 }
  }
}
```

- `alert_exit_codes`：故意用非 0 退出表示「发出了告警」的脚本，写在这里就不算故障。
- `freshness`：跑完之后产出文件多久没更新算有问题——这是判断「真的在干活」最可靠的一条。
- `catch_up`：漏跑（Mac 睡过头）时自动补跑一次。默认关，因为不是每个任务都适合在非计划时间跑。
- 只做门禁判断、本来就跑得快的任务，写一个非空契约（如 `{"gate": true}`）就不会被猜成空跑。

### 「计划时点过了没跑」什么时候才算数

不是到点没看到运行记录就算漏跑。判定给三种情况留了余地：

1. **正在跑**：launchd 说 `running` 或 pid 在。
2. **刚过点 10 分钟内**：launchd 触发到这一笔写进日志有一两分钟；机器从睡眠唤醒后补跑的那一次也落在里面。
3. **当天还有后续槽位**：一天多格的任务，后面那几格本来就是为「上一格没跑成」准备的兜底。在最后一格到点之前报漏跑，等于把冗余设计当成故障。

所以只有「当天最后一格过了宽限还没跑」才判漏跑。多槽位任务可以放心用冗余时刻表，
不必怕 17:30 那格被周末门禁跳过就红一片。

## 每日体检

```bash
python3 tools/healthcheck.py          # 人看的报告
python3 tools/healthcheck.py --json   # 机器读
python3 tools/healthcheck.py --days 14 --skip-validate
```

只读，不改账本、不触发采集。按顺序回答三件事：

1. **在采集吗**：最近一次**完整**轮次的时刻与距今时长；今天该触发的那一轮有没有落地；`attempted/configured` 是否采全；launchd 是否注册、上次退出码。
2. **同步到页面了吗**：账本 `verified_at`、`/api/billing` 返回的 `verified_at`、磁盘 mtime 是否同一份；8770 端口上是不是本仓库的服务。
3. **数据对不对、连不连**：可见账户数、未核验账户、逐日是否有完整轮（今天还没到点不算断档）、字段校验、可疑余额（值为 0、或连续几个采集日一个数没动）。

退出码：

| 码 | 含义 |
|---|---|
| `0` | 正常 |
| `1` | 有需要注意的项（某账户未核验、余额长期不动） |
| `2` | 有必须处理的问题（断档、超期、页面与账本不同步） |

断档与超期都以「完成证据」为准——`run-complete.json` 里 `complete: true` 的轮次，残缺轮和定向采集不算。

它只报告，不修。真要补跑当前这一轮：`tools/collector/run_daily.sh --force`。

## 日志

| 路径 | 内容 |
|---|---|
| `~/Library/Logs/tokenbook/server.log` | 常驻服务 stdout |
| `~/Library/Logs/tokenbook/server.err.log` | 常驻服务 stderr |
| `scratch/collect/<时间戳>/` | 每轮采集的截图、证据文本、`run-complete.json` |

## label 为什么叫 `com.tokenbook.*`

launchd 的任务名（label）只在一处定义：`tools/labels.py`。以前它散在十几个脚本和 plist 里，改一次名要动十几处，漏一处就是「任务在跑、监控看不见」。

早期版本用的是 `com.model-management.*`（仓库目录还是那个名字）。改名之后：

- **旧名字仍然被识别**：`labels.py` 先看机器上实际装的是哪个 plist，装了旧的就用旧的。所以升级不会让已有任务从页面上消失。
- **重跑安装脚本会把旧任务收掉**：`install_*.sh` 在装新名字之前先 `bootout` 旧 label，把旧 plist 改名成 `*.plist.retired` 留存（不删，新任务跑过一轮确认正常后再手动删）。
- **别两个都留着**：新旧同时挂着会让采集一小时跑两遍、账本里多出一批重复记录。页面上看不出异常，只有浏览器被多开几次。
- 日志目录同步迁到 `~/Library/Logs/tokenbook`；旧机器上还留着 `model-management` 目录时，`labels.py --log-dir` 会继续指旧目录，历史日志不会断在半路。

自己查现在叫什么：

```bash
python3 tools/labels.py all          # 这台机器实际生效的五个 label
python3 tools/labels.py all --new    # 新名字
python3 tools/labels.py --log-dir    # 日志目录
```
