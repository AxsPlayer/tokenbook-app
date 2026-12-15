<div align="center">
  <img src="docs/images/logo.svg" width="72" height="72" alt="Tokenbook">
  <h1>Tokenbook</h1>
  <p><strong>Track AI subscriptions, remaining quotas and local token usage in one ledger.</strong></p>
  <p><a href="README.md">中文</a> · English　|　<a href="#quick-start">Quick start</a> · <a href="SECURITY.md">Security</a> · <a href="LICENSE">MIT</a></p>
</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img src="docs/images/overview-light.png" alt="Six months of subscription costs, a breakdown by product and remaining quotas for five accounts" width="100%">
</picture>

<p align="center"><sub>v0.3.0 · Chinese interface. All screenshots use simulated data. Prices are illustrative. <a href="docs/images/overview-light-full.png">Full ledger</a></sub></p>

What does a ¥600 annual subscription cost this month? The payments view records ¥600 in the month of purchase. The amortized view spreads it across twelve months at ¥50 each. Select a month to see its breakdown, then select a product to check its quota and next reset.

## Quick start

On macOS, the example dashboard runs on Python 3.9+ with the standard library.

```bash
git clone https://github.com/AxsPlayer/tokenbook-app.git
cd tokenbook-app
python3 server.py
```

Open [the dashboard](http://127.0.0.1:8770/). Select **总账** to explore the sample ledger. Press `Ctrl+C` in your terminal to stop the server.

| Goal | Steps |
| --- | --- |
| See local token counts | Select **建个人账本并开启统计** in the setup wizard. Check the directory first if you already have a ledger. Reading local logs requires no subscription sign-in. |
| Connect an account | In **设置与接入**, review detected products and choose which available scopes to enable for quotas, invoices or subscriptions. Select **去官网登录并同步** and sign in on the provider's site. Web connections require EgoLite and `ego-browser`. CLI sources require the corresponding client. |
| Check a sync | Return to the dashboard and check each channel's status and timestamp. Retry missing data or pause future collection while preserving history. |
| Run in the background | Check login startup and scheduled collection separately. With the relevant schedules enabled, quota checks can run hourly and billing checks daily. |

You can also download the source ZIP and run `python3 server.py` from the extracted folder. On macOS, double-clicking `启动 Tokenbook.command` attempts to register a user login item. Use the terminal command for a temporary session.

## Reading the ledger

- **Cost** — Switch between actual subscription payments and amortized cost over six months. Monthly charges follow the documented service period when available. Annual charges span twelve months. Top-ups are tracked separately. Confirmed full refunds reverse the charge. Original currencies are retained and missing exchange rates remain unresolved. Manual prices can inform estimates without creating past payments.
- **Quota** — Check remaining credits, reset windows and membership expiry separately. Some providers also expose individual credit batches. Utilization needs a verified capacity for the same pool. Forecasts wait for comparable samples.
- **Usage** — Select seven days, thirty days or the current month. Click a day to see its model mix and hover for exact counts. `1M` means one million tokens. Clients differ in how they count cache and context, so token totals cannot establish actual spending.

![Synthetic daily totals and model distribution across four local clients](docs/images/usage-light.png)

Local usage covers WorkBuddy, CodeBuddy, Claude Code and Codex. Identifiable desktop Code sessions are already included in Claude Code totals. Encrypted records stay encrypted. Sessions without readable counters may be missing. Disable local tracking in **设置** at any time.

## Data and permissions

| Location | Contents |
| --- | --- |
| `data/` and `tests/fixtures/` | Examples and test data distributed with the source. Keep personal records elsewhere. |
| `~/tokenbook-ledger/` | Suggested quick-start directory for accounts, balances and payments. You can choose a different directory outside the repository. |
| `~/.config/tokenbook/` | Local preferences, monitoring settings and optional evaluation records. |
| `scratch/` | Local collection artifacts that may contain page text, screenshots or command output. Keep these private. |

The dashboard listens on `127.0.0.1:8770` by default and is intended for one local user. Do not expose it to the internet. Account sync contacts providers. Model fallback, evaluations, connection tests, notifications and heartbeats can also send network requests. Read the [security policy](SECURITY.md) before enabling them.

Use **设置 → 换机迁移** to transfer product and monitoring settings. Review the exported profile for local paths and service addresses and transfer it privately. Back up the ledger separately and sign in again where needed.

## More features

**今天** gathers items needing attention. **任务** and **服务** monitor selected jobs and services. **福利** tracks available benefits. **模型** and **评估** compare capabilities, latency and costs. Running evaluations may consume paid credits.

[Data format](docs/data-format.md) · [HTTP API](docs/api.md) · [Evaluations](docs/eval.md) · [Operations](docs/operations.md) · [Collector](tools/collector/README.md)

<details>
<summary>macOS background service and desktop preview</summary>

If a background process cannot access Desktop or Documents, run `python3 tools/stage_macos.py` from a Git checkout. Review the generated user service configuration and follow the printed instructions. Install scheduled collection separately.

This release distributes source code. To build a local desktop preview on Apple silicon, use macOS 12+, Xcode Command Line Tools, Git and Python 3.11 with Pillow. Run `python3.11 packaging/build_macos.py build/preview --local-python` with a new output directory. The local signature is for testing only.

</details>

## Contributing

Use Python 3.11 and Node.js 20+ for checks. Unset `MODEL_DATA_DIR` if it points to a personal ledger. UI tests use synthetic fixtures by default.

```bash
python3 -m unittest discover -s tests
bash tools/check.sh
```

Review `.githooks/` and enable the checks with `git config --local core.hooksPath .githooks`. Configure your GitHub noreply address before committing. The optional [GitHub Actions template](tools/ci/check.yml.template) is inactive by default. Use synthetic examples when reporting issues and keep real logs, order IDs and account screenshots private.

Maintained by [AxsPlayer](https://github.com/AxsPlayer) · [MIT license](LICENSE)
