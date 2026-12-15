# Tokenbook 安全说明

Tokenbook 面向单人使用。工作台默认监听 `127.0.0.1:8770`，仅允许绑定本机回环地址。服务没有独立登录和多用户隔离，同机程序也可能访问。请勿通过反向代理或端口转发对外开放。

## 本机数据与导出

- 账本、账户采集清单 `accounts.json` 和学习到的规则保存在所选数据目录。仓库的 `data/` 提供示例账本。
- 用户配置目录默认是 `~/.config/tokenbook/`，可包含 `config.json`、明文密钥文件 `api-keys.env` 和评测记录。浏览器或命令行工具另行管理登录态。
- 本机 Token 统计需开启后才会汇总支持的客户端日志。网页展示用量和模型等统计信息。关闭此功能不会清除对应客户端保存的日志。
- `scratch/collect/` 和 `scratch/probe/` 下的采集与试读记录可能包含页面文本、截图或命令输出。请限制上述目录及备份的访问权限，避免提交到仓库或同步到共享空间。
- `tokenbook-profile.json` 用于迁移配置。导出时不专门复制密钥文件、Cookie 或飞书通知凭据，但会保留显示名、产品清单、服务地址、磁盘路径和调度信息。分享前请检查完整文件，尤其是网址参数和自定义字段。

## 账户授权与联网

- **账户采集**会按启用的渠道使用浏览器或命令行工具访问对应服务。接入时请分别确认额度、账单和订阅的读取范围。暂停会停用该账户的后续自动采集，保留历史记录。若要撤销登录或授权，还需在相应工具或服务中操作。
- **模型兜底**可能在规则未命中时调用 `dsh`。代理可操作浏览器或应用，也可能将任务和采集证据发送给模型服务。采集命令加 `--rules-only` 或 `--no-llm` 可禁用本次兜底。工作台手动采集和账户试读已禁用兜底。
- **模型评测和连通性测试**独立于采集开关。运行时会通过所选 API 或命令行工具发送题目或测试请求，可能消耗额度。请勿在题目中放入敏感数据。
- **监控**会访问配置的检查目标。告警默认在页面显示，启用飞书推送后会向指定 Webhook 发送告警或摘要。配置心跳地址且未禁用心跳时，监控会定期请求该地址。请保护通知和心跳地址。

## 私密报告安全问题

请在 GitHub 仓库的 **Security → Report a vulnerability** 提交版本号或提交号、影响范围和最小复现步骤。请使用模拟数据，勿在公开 Issue 中披露漏洞细节，也不要附上真实账本、凭据或未经脱敏的日志和截图。

## English summary

Tokenbook is a single-user, loopback-only service without separate sign-in. Protect local records and review exports before sharing. Collection, model fallback, evaluations and monitoring can contact external services. Report vulnerabilities privately via **Security → Report a vulnerability** on GitHub using synthetic data.
