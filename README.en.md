<div align="center">

<img src="docs/images/logo.svg" width="84" height="84" alt="Tokenbook logo">

# Tokenbook

**Your local AI subscription ledger, 6-dimension model evaluation bench, and personal machine ops dashboard.**

What you spent · what's left · which model is worth its credits · whether local services and cron jobs are alive — all on one screen.

`Zero Dependencies (Python stdlib)` · `127.0.0.1 Only` · `No Credential Uploads` · `Strict Code/Data Isolation`

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)
![Runtime](https://img.shields.io/badge/runtime-stdlib%20only-2ea043)
![Collector](https://img.shields.io/badge/collector-macOS-111111?logo=apple&logoColor=white)
[![License](https://img.shields.io/badge/license-MIT-D41F35)](LICENSE)
[![Stars](https://img.shields.io/github/stars/AxsPlayer/tokenbook-app?style=social)](https://github.com/AxsPlayer/tokenbook-app/stargazers)

[中文](README.md) · **English**

[Quick Start](#quick-start) · [Highlights](#highlights) · [Pages](#pages) · [Code & Data Isolation](#code--data-isolation) · [Zero-Secret Migration](#zero-secret-machine-migration) · [Checks & Dev](#checks--development)

</div>

<br>

<p align="center">
  <img src="docs/images/overview-light.png" alt="Tokenbook Ledger page (light mode): monthly spend, history and per-product quota" width="100%">
</p>
<p align="center"><sub>Ledger page (light mode, running on the sanitized example ledger shipped with the repo; supports Light / Dark / System themes; UI is in Chinese) · <a href="docs/images/overview-light-full.png">View full-length screenshot</a></sub></p>

---

## Why Tokenbook

The more AI subscriptions and local services you run, the harder four questions get:

| Pain Point | Reality | Tokenbook's Answer |
|---|---|---|
| **Scattered quotas & expirations** | Jumping across a dozen vendor dashboards; the expiring credit is always noticed last | **Ledger + 30-day expiry radar**: monthly/annual amortization, balance history, and honest "unverified" status when unreadable |
| **Missed daily/monthly freebies** | Free credits and check-ins hide across websites and desktop clients | **Freebies checklist**: what to claim today, verified cash value only, and claim tracking |
| **Model selection by vibes** | Public leaderboards rarely match your real workload or actual credit cost | **6-dim Model Eval Bench**: machine-gradable tasks, 0–100 continuous scores, Pareto cost-quality frontier, and side-by-side UI blind test |
| **Silent local service / cron failures** | Scripts crash, ports collide, or external disks unmount days before you notice | **Local discovery + Ops dashboard**: auto-scans local services and scheduled jobs, checkbox opt-in monitoring, and root-cause triage |

---

## Highlights

- **Ledger & Spend**: actual monthly spend, currency breakdown, 12-month trend, and renewal/expiry alerts. Never fabricates numbers or substitutes stale caches.
- **6-Dimension Model Eval Bench (`#/eval`)**: dispatches local CLI models across **UI Aesthetics / Deep Writing / Hardcore Debugging / High-Order Logic / Deep Research / Product Architecture** with 0–100 continuous scoring, exact credit cost & latency, Pareto frontier scatter plot, 6-dim heatmap, and sandboxed `<iframe>` side-by-side blind UI comparison.
- **Point-and-Click Local Discovery**: the onboarding wizard scans installed AI CLIs, listening local HTTP services, and `launchd` / `crontab` jobs — check the boxes to monitor, zero hand-edited JSON required.
- **Zero-Secret Machine Migration**: export a single `tokenbook-profile.json` (strictly stripped of API keys, cookies, and webhooks) and import it on a new computer to restore all product lists, service probes, and job groupings.
- **Zero Dependencies & Privacy First**: pure Python 3.9+ stdlib (`python3 server.py`), binds strictly to `127.0.0.1`, no cloud backend, no telemetry.

---

## Quick Start

Requires **Python 3.9+** only — no `pip install` or `npm install`:

```bash
git clone https://github.com/AxsPlayer/tokenbook-app.git
cd tokenbook-app
python3 server.py
```

Open **<http://127.0.0.1:8770/>**. First run loads the shipped **example ledger** and opens the **6-step onboarding wizard (`#/welcome`)**:

```text
1. Your name       →  2. Create your ledger folder  →  3. Pick AI products
4. Login & probe   →  5. Scan local services & jobs →  6. Run first sync & schedule
```

CLI / AI-agent shortcuts:

```bash
python3 tools/setup.py --discover                     # Print local CLI / service / cron scan report
python3 tools/discover.py --export profile.json       # Export zero-secret portable profile
python3 tools/discover.py --import profile.json       # Import profile on a new machine
```

---

## Pages

| Sidebar | Purpose | Route |
|---|---|---|
| **Today (`今天`)** | Action items right now: expiring quotas, pending claims, broken jobs/services | `#/today` |
| **Jobs (`任务`)** | `launchd` / `cron` schedule monitor, failure attribution, inline run/restart/free-port | `#/schedule` |
| **Services (`服务`)** | Local HTTP service probes, disk/port/process health checks, crashloop alerts | `#/services` |
| **Ledger (`总账`)** | Monthly spend, 12-month trend, per-product quota & reset countdown | `#/overview` |
| **Freebies (`福利`)** | Daily/monthly free credits checklist with verified cash value | `#/free` |
| **Models (`模型`)** | Industry benchmarks with public sources + live connectivity tests for CLI / API / MCP | `#/models` |
| **Evals (`评估`)** | 6-dim continuous scoring, Pareto cost-quality frontier, heatmap & UI blind test gallery | `#/eval` |
| **Settings (`设置`)** | Ledger directory, re-scan local services/jobs, zero-secret profile export/import | `#/settings` |

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/eval-light.png" alt="6-dim model evaluation bench (light mode)">
      <p align="center"><b>Evals</b> · 6-dim heatmap + Pareto cost-quality frontier + continuous scoring</p>
    </td>
    <td width="50%">
      <img src="docs/images/free-light.png" alt="Freebies page (light mode)">
      <p align="center"><b>Freebies</b> · Only converts items with verifiable unit prices</p>
    </td>
  </tr>
  <tr>
    <td colspan="2">
      <img src="docs/images/welcome-light.png" alt="6-step onboarding wizard (light mode)">
      <p align="center"><b>Onboarding (`#/welcome`)</b> · 6-step point-and-click setup with auto-discovery</p>
    </td>
  </tr>
</table>

---

## Code & Data Isolation

Your personal ledger, credentials, and machine config **never enter the code repository**:

| Layer | Location | Contents | Tracked in Git? |
|---|---|---|---|
| **Code & Examples** | This repo (including `data/`) | Server, UI, eval suites, collector rules, sanitized example ledger | Yes |
| **Local Config** | `~/.config/tokenbook/` | `config.json`, `ops.json`, `services.json`, `schedule-meta.json`, `evals/` | **No** |
| **Your Ledger** | `~/Documents/tokenbook-ledger` (customizable to iCloud / external disk) | `billing.json`, `snapshot.json`, `accounts.json`, `learned_rules.json`, `.tokenbook.json` | **No** |

Resolution priority (see [`tools/data_path.py`](tools/data_path.py)): `--data-dir` → `MODEL_DATA_DIR` → `~/.config/tokenbook/config.json` → fallback to repo `data/`.

---

## Zero-Secret Machine Migration

1. On the old machine, go to **`#/settings`** and click **Export Profile (Zero-Secret)** (or run `python3 tools/discover.py --export tokenbook-profile.json`).
2. Copy `tokenbook-profile.json` to the new machine (strictly contains no API keys, cookies, passwords, or webhooks).
3. Click **Import Profile** (or run `python3 tools/discover.py --import tokenbook-profile.json`) to restore all products, HTTP service probes, and job groups, then sign in locally.

---

## Principles

| Principle | Hard Guarantee |
|---|---|
| **Local-only** | Binds to `127.0.0.1` only; `POST` enforces same-origin and `application/json`; never uploads credentials or ledgers |
| **No fabricated numbers** | Unverified quotas stay "unverified"; unreadable ledgers return `503` instead of serving stale cache |
| **Opt-in monitoring** | Discovery only presents candidates; nothing is written until you check and apply |
| **Read-only on subscriptions** | Never auto-renews, re-routes, or clicks destructive vendor actions |

---

## Checks & Development

```bash
bash tools/check.sh   # Requires Node 20+ (node binary only, no npm packages)
```

Runs 6 verification steps end-to-end: canonical consistency, example ledger schema validation, Python unit tests (`rules`, `setup`, `evals`, `discover`, `service_guard`, `ops`), HTTP security & fallback tests, UI rendering regression, and sandboxed daily collector gate tests.

### Docs

- [Data Format & Path Resolution](docs/data-format.md)
- [Model Evaluation Design](docs/eval.md)
- [Operations & Scheduled Collection](docs/operations.md)
- [HTTP API Reference](docs/api.md)
- [Security Policy](SECURITY.md)

---

## License

[MIT](LICENSE) © 2026 Kexi
