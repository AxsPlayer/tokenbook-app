# 示例账本（example ledger）

这个目录里的 JSON **全部是仓库自带的演示数据**，账号用 `demo@example.com` / example.com，账户名是 Example *。它被当成产品模板：尽量覆盖工作台真正会用到的账户种类、到期梯队和界面状态，数字仍是整齐的演示值。

到期时间写成 `example:+3h`、`example:+24h`、`example:-25m` 这种相对记号。服务在读取示例账本时再换成绝对北京时间，所以第一次打开会看到「35 分钟后」「3 小时后」「24 小时后」「48 小时后」以及若干「N 天后」，过几天再打开也不会变成「已过期」（除非记号本身就是 `example:-…` 的已过期演示）。

演示账户概要（数量会随打开时刻换算到期文案，数值本身固定）：

- Example YouNavi：剩余 42%，5 小时池，约 35 分钟后重置
- Example Grok：剩余 88%，约 3 小时后重置；公开目录 Ultra $200/月
- Example WorkBuddy：1,200 积分，约 24 小时后作废；高级版 · 连续包月 ¥140
- Example 即梦：800 积分，约 48 小时后作废；不写公开目录价（价格因人而异）
- Example Video：剩余 36%，约 3 天后重置
- Example Devin：剩余 80%，约 7 天后重置；公开目录 Devin Max $200/月
- Example Gemini / Example Antigravity：70% / 64%，共用 Google AI Pro $19.99；Antigravity 另有 5 小时池与已用尽的每周第三方池
- Example Bilibili：年度大会员，公开目录 ¥148/年（2026-11 购入），约 18 天后到期
- Example OpenRouter：按量钱包 $20.00；Example Wallet：已透支 -$4.50
- Example Expired：75 积分，演示「已过期」
- Example Unverified / Offline / Pending / History：未核验、未登录、未接入、历史记录（350 积分，不当成今日余额）
- Example LibTV：分桶 1,200 / 2,000 + 400，总余额 1,600（演示，不是公开目录价）
- Example Fish / ListenHub / DeepSeek / OpenAI / MiniMax / Edge：语音积分、按量人民币、周配额、tokens、流量 GB

`spend-history.json` 是同一份示例账本自带的演示采集序列（4 轮），只在本机还没有真实采集时用来画出额度趋势；有真实采集时不会混入。其中 Example Fish 是上升趋势（演示充值），其余多为消耗。

它们**不是**任何真实用户的余额、花销或技能测试结果。首次运行、尚未配置 `~/.config/tokenbook/config.json` 或 `--data-dir` 时，工作台会读取这里，并在页面上标明「示例账本」。

请把你自己的账本放到仓库以外的目录，然后用下面任一方式指向它（第一种是在页面里点两下，最省事）：

0. 打开工作台 → 新手导引第一步「建你自己的账本」→ 填方向（默认 `~/Documents/tokenbook-ledger`）→ 点一下，目录、账本骨架和归属标记都会建好
1. `python3 server.py --data-dir /path/to/your/ledger`
2. 环境变量 `MODEL_DATA_DIR`
3. `~/.config/tokenbook/config.json`（用户级配置）：`{"data_dir": "/path/to/your/ledger", "display_name": "你的名字"}`

不要把真实的 `billing.json`、采集结果或密钥拷进本目录。
