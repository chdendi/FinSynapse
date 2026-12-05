<div align="right">

**English** | [中文](./README.md)

</div>

<h1 align="center">FinSynapse 🌡️</h1>

<p align="center">
  <strong>Multi-Market Macro Lakehouse (US / CN / HK) + Market Thermometer + Optional LLM Briefs</strong><br/>
  A zero-cost ($0/mo), fully automated T+1 investment research workbench.
</p>

<p align="center">
  <a href="https://github.com/chdendi/FinSynapse/actions/workflows/ci.yml">
    <img src="https://github.com/chdendi/FinSynapse/actions/workflows/ci.yml/badge.svg" alt="CI">
  </a>
  <a href="https://github.com/chdendi/FinSynapse/actions/workflows/daily.yml">
    <img src="https://github.com/chdendi/FinSynapse/actions/workflows/daily.yml/badge.svg" alt="Daily">
  </a>
  <a href="https://github.com/chdendi/FinSynapse/actions/workflows/codeql.yml">
    <img src="https://github.com/chdendi/FinSynapse/actions/workflows/codeql.yml/badge.svg" alt="CodeQL">
  </a>
  <a href="./LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="License: MIT">
  </a>
</p>

<p align="center">
  <strong>📊 Live Bilingual Dashboard: <a href="https://chdendi.github.io/FinSynapse/en.html">English</a> ｜ <a href="https://chdendi.github.io/FinSynapse/">中文</a></strong><br/>
  <sub>Refreshed twice daily via GitHub Actions (after CN/HK close & US close): composite thermometers · valuation / sentiment / liquidity sub-scores · weekly attribution · 5 divergence pairs · ETF & long-term observations · daily macro brief</sub>
</p>

<!-- 📸 Add a dashboard screenshot under docs/img/ and uncomment:
<p align="center">
  <img src="docs/img/dashboard-preview.png" alt="FinSynapse multi-market temperature dashboard" width="880" />
</p>
-->

<a name="external-resources"></a>

## Sponsor

[Equibles](https://equibles.com): stock market data API

Thanks to Equibles for supporting FinSynapse and making its API available to developers.

---

## Engineering Highlights

| Area | Design |
|------|--------|
| **Medallion Lakehouse + DuckDB** | Idempotent `Bronze (Parquet) → Silver (normalized, percentile, temperature, divergence, health) → Gold (briefs + static dashboard + JSON API v2)`, incrementally persisted to a DuckDB warehouse on `warehouse-data` |
| **Battle-Tested Thermometer Math** | Guards against holiday/single-indicator weight slingshots (`MIN_SUB_COVERAGE = 0.5`, bounded forward-fill) and single-sub panic hijacking (median fallback + dispersion-weighted composite) |
| **Champion-Challenger CI Eval Gate** | PRs touching model paths automatically run fixed-case backtests against `eval/champion.json`, paired with **VCR offline HTTP replay, Hypothesis property tests, Mutmut mutation testing, JSON Schema v2 contracts, and diff-cover** |
| **$0/mo Fault-Tolerant Operations** | GitHub Actions ingests 10+ free/official sources (FRED, U.S. Treasury, AKShare, CSIndex, HKMA, HSI PDF, Yale Shiller, yfinance, Equibles) with last-confirmed snapshot fallback and 4-tier LLM brief fallback (`Ollama / DeepSeek / Anthropic / deterministic template`) |

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Multi-Source Ingestion (Providers)"]
        S1["US: FRED · Treasury · yfinance · Shiller/multpl · Equibles"]
        S2["CN / HK: AKShare · CSIndex · HKMA · HSI PDF"]
    end

    subgraph Lakehouse["Medallion Lakehouse & Quality Gates"]
        BR["Bronze Layer<br/>Raw Parquet Snapshots (Idempotent)"]
        TR["Transform Pipeline<br/>Calendars · 5Y/10Y Percentiles · Temp · Divergence · Health"]
        SV["Silver + DuckDB Warehouse<br/>Persisted on warehouse-data branch"]
        GATE["CI Eval Gate<br/>Champion-Challenger · VCR · Hypothesis · Schema"]
    end

    subgraph Delivery["Zero-Cost Delivery ($0/mo)"]
        LLM["Daily Brief (Gold)<br/>Ollama / DeepSeek / Anthropic / Template"]
        PAGES["Bilingual Static Dashboard + API v2<br/>GitHub Pages (gh-pages)"]
        NOTIFY["State-Change Alerts<br/>Bark / Telegram / Daily CI Issue Alert"]
    end

    S1 --> BR
    S2 --> BR
    BR --> TR --> SV
    TR -.PR regression gate.-> GATE
    SV --> LLM --> PAGES
    SV --> PAGES
    SV --> NOTIFY
```

---

## What It Is / Isn't

- **Is**: Cross-market (US / CN / HK) T+1 macro pipeline, 3-factor market thermometer (0–100°), machine-readable JSON API v2, optional LLM macro briefs, and zero-cost automated GitHub Pages workbench.
- **Isn't**: A Bloomberg/Wind replacement, real-time trading system, or general backtesting framework.

**Reference docs**:
[Data interfaces](./docs/data-interfaces.md) ·
[Weights config](./config/weights.yaml) ·
[Investment index backtest](./docs/investment-index-backtest.md) ·
[Long-term observations](./docs/market-observations.md) ·
[Equibles & US economy](./docs/equibles-us-economy.md) ·
[Champion history](./eval/CHAMPION.md)

---

## 5-Minute Quickstart

```bash
git clone https://github.com/chdendi/FinSynapse.git
cd FinSynapse

uv sync --all-extras
cp .env.example .env
# Recommended: add a free FRED_API_KEY (still runs without it, omitting only DFII10)

uv run finsynapse ingest all                  # Fetch ~15y history → bronze (~5 min first run)
uv run finsynapse transform run --layer all   # bronze → silver (percentiles, health, temp, divergence)
uv run finsynapse dashboard render            # Render bilingual static site → dist/

open dist/index.html                          # Or run `uv run finsynapse dashboard serve` for Streamlit
```

Optional local LLM macro brief (`deepseek` / `ollama` / `anthropic`):

```bash
uv run finsynapse report brief --provider deepseek
```

---

## Methodology & API Overview

### Three-Market Thermometer (0–100°: `❄️ <30°` · `🌤 30–70°` · `🔥 ≥70°`)

Slow variables (PE / CAPE / M2 / TSF / real yield) use 10-year rolling percentiles; fast variables (VIX / HY OAS / flows / DXY / short rates) use 5-year percentiles. Editing [`config/weights.yaml`](./config/weights.yaml) takes effect immediately via `transform run --layer temperature` without re-fetching bronze.

| Market | Valuation | Sentiment | Liquidity | Core Factors (full mapping in [`config/weights.yaml`](./config/weights.yaml)) |
|--------|----------:|----------:|----------:|------|
| **CN** | `0.65` | `0.20` | `0.15` | CSI300 PE/PB; Northbound/Turnover/Margin/CNY pressure; M2/TSF/Credit impulse/SHIBOR-1W |
| **HK** | `0.60` | `0.25` | `0.15` | EWH yield (plus HSI monthly PDF candidate); Southbound/VHSI; HIBOR-1M + US rates/DXY |
| **US** | `0.35` | `0.45` | `0.20` | S&P500 PE/CAPE/ERP; VIX/HY OAS/UMich; Real yield/DXY/NFCI/WALCL |

Also includes **A-share Broad ETF flows** (inspired by [ETFTrack](https://dog.etftrack.cc.cd/)), **Long-term Market Observations** ([methodology](./docs/market-observations.md)), and **5 cross-market divergence pairs**.

### Machine-Readable JSON API v2

Live entry point: `https://chdendi.github.io/FinSynapse/api/manifest.json` (contracts in [`schemas/api/v2/`](./schemas/api/v2/))

| Endpoint | Contents |
|----------|----------|
| `/api/manifest.json` | Schema version (`2.0.0`), per-market `asof`, and endpoint index |
| `/api/temperature_latest.json` | Latest composite & sub-temperatures, 7d attribution, `conf_ok`, and completeness flags |
| `/api/temperature_history.json.gz` | Full historical time series (gzip) |
| `/api/indicators_latest.json` | Latest available row per factor (`last_seen`, `days_stale`) + 5y/10y percentiles |
| `/api/divergence_latest.json` | Active divergence signals within the past 90 days |

---

<details>
<summary><strong>📐 Champion-Challenger Eval Gate & Offline Testing (click to expand)</strong></summary>

- **Historical pivot backtest**: Evaluates 25 historical inflection points ([`scripts/backtest_pivots.yaml`](./scripts/backtest_pivots.yaml): US 9, CN 8, HK 8); requires beating the single-PE baseline in ≥ 2/3 markets with negative forward Spearman ρ.
- **Gate rules** ([`src/finsynapse/eval/champion.py`](./src/finsynapse/eval/champion.py)): `pivot_directional_rate` (block, tol=0), per-market `mean_reversion_strength.3m` (block, tol=0.02), `pivot_strict_rate` (warn, tol=0).
- **Offline-first CI**: Tests replay VCR cassettes and local fixtures with zero live network calls.

```bash
uv sync --all-extras
uv run pytest -q
uv run ruff check src tests && uv run ruff format --check src tests
uv run python -m finsynapse.eval.gate --champion eval/champion.json --challenger /tmp/latest.json
```

</details>

<details>
<summary><strong>⚙️ GitHub Actions, Branches, Secrets & Equibles Research Data (click to expand)</strong></summary>

### Workflows & Branch Roles

| Workflow | Trigger | Role |
|----------|---------|------|
| [`ci.yml`](./.github/workflows/ci.yml) | push `main` / PR | Node alert tests + ruff lint/format + py3.11/3.12 pytest + diff-cover + Champion-Challenger Eval Gate |
| [`daily.yml`](./.github/workflows/daily.yml) | Weekdays 09:30 UTC & daily 22:00 UTC + manual | ingest → transform → backtest → brief → render → deploy `gh-pages` + persist DuckDB to `warehouse-data` + auto alert issue lifecycle |
| [`codeql.yml`](./.github/workflows/codeql.yml) | push / PR / weekly | Python `security-and-quality` static security & code quality analysis |

- **`main`**: Source, configs, tests, docs, and `data/gold/brief/*.md`.
- **`gh-pages`**: Static dashboard & API v2 (written exclusively by `daily.yml`).
- **`warehouse-data`**: Persistent DuckDB warehouse appended incrementally by `daily.yml`.

### Optional Secrets

| Secret | Required? | Purpose |
|--------|-----------|---------|
| `FRED_API_KEY` | Recommended | US real yield (DFII10), HY OAS, NFCI, yield curves, and Fed liquidity series |
| `EQUIBLES_API_KEY` | Optional | US/Canada macro, CFTC positioning, and US stock research ([coverage](https://equibles.com/docs/data) · [rate limits](https://equibles.com/docs/rate-limits) · [terms](https://equibles.com/legal/terms)) |
| `EQUIBLES_ARTIFACT_PASSPHRASE` | Optional | GPG-encrypted 30-day private Equibles snapshot retention ([docs/equibles-us-economy.md](./docs/equibles-us-economy.md)) |
| `DEEPSEEK_API_KEY` | Optional | CI macro brief generation (falls back to deterministic template when unset) |
| `BARK_DEVICE_KEY` / `TELEGRAM_*` | Optional | State-change and divergence notifications |

</details>

---

## License & Acknowledgements

[MIT](./LICENSE) © 2026 hg.dendi

Data & ecosystem credits: **AkShare** · **yfinance** · **FRED** · **U.S. Treasury / HKMA / Hang Seng Indexes** · **Robert Shiller online data** · **multpl.com** · **[Equibles](https://equibles.com)** · **DeepSeek / Anthropic / Ollama** · **uv / ruff / pytest**
