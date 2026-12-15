<div align="center">
  <img src="docs/images/logo.svg" width="72" height="72" alt="Tokenbook">
  <h1>Tokenbook</h1>
  <p><strong>把 AI 订阅、账户额度和本机 Token 用量放进同一本账。</strong></p>
  <p>中文 · <a href="README.en.md">English</a>　|　<a href="#快速开始">快速开始</a> · <a href="SECURITY.md">隐私与安全</a> · <a href="LICENSE">MIT</a></p>
</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img src="docs/images/overview-light.png" alt="总账展示近六个月订阅金额、当月费用构成和五个账户的剩余额度" width="100%">
</picture>

<p align="center"><sub>v0.3.0 · 全部截图使用模拟数据，金额不代表官方定价。<a href="docs/images/overview-light-full.png">查看完整总账</a></sub></p>

年费一次扣了 600 元，这个月该算多少？在「订阅实付」里，付款当月记 600 元。切到「按月摊销」，每个月记 50 元。点选其他月份，右侧的产品构成也会切换。再点一个产品，就能看到它还剩多少额度、何时重置。

## 快速开始

在 macOS 上准备 Python 3.9 或更高版本。查看示例账本只需 Python 标准库。

```bash
git clone https://github.com/AxsPlayer/tokenbook-app.git
cd tokenbook-app
python3 server.py
```

打开 [本机工作台](http://127.0.0.1:8770/)。首次使用可以先进入「总账」查看示例，关闭终端里的服务可按 `Ctrl+C`。

| 想先做什么 | 在页面中操作 |
| --- | --- |
| 查看本机用量 | 在引导页点「建个人账本并开启统计」。已有账本请先核对目录。只看本地日志无需登录订阅账户。 |
| 同步余额或账单 | 在「设置与接入」查看已发现的产品，选择可用的额度、账单或订阅权限，点「去官网登录并同步」。网页接入需要 EgoLite 和 `ego-browser`，命令行渠道需要对应工具。 |
| 确认同步成功 | 完成官网登录后回到工作台，分别核对各渠道状态和更新时间。某项未同步时可单独重试。暂停采集会保留历史。 |
| 后台更新 | 在设置中分别检查登录启动和定时采集。启用相应调度后，额度可以按小时更新，账单与订阅按日核对。 |

下载源码 ZIP 的用户也可以在解压后的目录运行 `python3 server.py`。macOS 双击「启动 Tokenbook.command」会尝试注册用户登录项。仅临时体验时，使用上面的终端命令即可。

## 读懂总账

- **费用**　近六个月可切换摊销与实付。月付按可核实的服务期分摊，年付分十二个月。一次性充值单列，确认的全额退款会冲销。外币保留原币，缺少可用汇率时不强行折算。手填价格仅用于估算，不能补造历史扣款。
- **额度**　分别展示剩余积分、周期重置和会员到期。部分产品支持查看各批次积分的到期时间。缺少同一额度池的总额时，利用率留空。样本不足时，消耗预测会等待更多采样。
- **用量**　可切换近 7 天、近 30 天或本月。点一天查看模型占比，悬停看精确值。`1M` 代表 100 万 Token。不同客户端对缓存和历史上下文的统计口径可能不同，不能据此推算实付金额。

![四个客户端的今日与本月用量、每日趋势和模型占比，使用模拟数据](docs/images/usage-light.png)

本机统计支持 WorkBuddy、CodeBuddy、Claude Code 和 Codex。可识别的桌面 Code 会话已包含在 Claude Code 总量里。加密记录不会被解密，缺少计数的会话可能漏计。可在「设置」中关闭统计。

## 数据与权限

| 位置 | 内容 |
| --- | --- |
| `data/`、`tests/fixtures/` | 随源码分发的示例和测试数据。请勿写入个人账单。 |
| `~/tokenbook-ledger/` | 快速创建时建议的独立账本目录，包含账户清单、余额与付款记录。可以另选仓库外目录。 |
| `~/.config/tokenbook/` | 本机偏好、监控配置和可选评测记录。 |
| `scratch/` | 可能含网页文本、截图及命令输出的本机运行记录。请勿上传。 |

服务默认监听 `127.0.0.1:8770`，面向单人使用。请勿将工作台暴露到公网。账户同步会访问服务商，启用模型兜底、评测、连通性测试、通知或心跳也可能发送外部请求。详见[安全说明](SECURITY.md)。

在「设置 → 换机迁移」导出配置清单，可以迁移产品和监控项。清单可能含本机路径和服务地址，请私下传输。历史账本需单独备份，换机后按需重新登录。

## 更多功能与开发

「今天」汇总待处理事项。「任务」和「服务」监控选中的定时任务及本机服务。「福利」记录可领取的权益。「模型」和「评估」用于比较模型能力、成本与延迟。主动运行评测可能消耗付费额度。

[数据格式](docs/data-format.md) · [接口](docs/api.md) · [模型评估](docs/eval.md) · [后台服务](docs/operations.md) · [采集器](tools/collector/README.md)

<details>
<summary>macOS 后台运行与桌面预览</summary>

后台任务无法访问桌面或文稿目录时，可在 Git 工作副本执行 `python3 tools/stage_macos.py`，核对生成的用户级服务配置，再按脚本提示加载。启动服务和安装采集任务是两个独立步骤。

桌面预览需自行构建。Apple 芯片 Mac 需 macOS 12+、Xcode 命令行工具、Git 和装有 Pillow 的 Python 3.11。使用新输出目录运行 `python3.11 packaging/build_macos.py build/preview --local-python`。本地临时签名仅供测试。本次发布提供源码。

</details>

### 参与贡献

使用 Python 3.11 和 Node.js 20+ 运行检查。请先取消指向个人账本的 `MODEL_DATA_DIR` 覆盖。界面回归默认使用合成数据。

```bash
python3 -m unittest discover -s tests
bash tools/check.sh
```

审阅 `.githooks/` 后可用 `git config --local core.hooksPath .githooks` 启用提交与推送检查。提交前请配置 GitHub 隐私邮箱。可选的 [GitHub Actions 模板](tools/ci/check.yml.template) 默认未启用。反馈问题请使用模拟样本，勿附真实日志、订单号或账户截图。

由 [AxsPlayer](https://github.com/AxsPlayer) 维护 · [MIT 许可证](LICENSE)
