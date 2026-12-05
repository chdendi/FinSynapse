<div align="right">

[English](./README.en.md) | **中文**

</div>

<h1 align="center">FinSynapse 🌡️</h1>

<p align="center">
  <strong>CN / HK / US 跨市场宏观数据湖仓 + 市场温度计 + 可选 LLM 日报</strong><br/>
  零月费（$0/月）全自动运行的 T+1 投资研究工作台。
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
  <strong>📊 在线双语看板：<a href="https://chdendi.github.io/FinSynapse/">中文版</a> ｜ <a href="https://chdendi.github.io/FinSynapse/en.html">English</a></strong><br/>
  <sub>每日自动更新（北京工作日 17:30 中港收盘后 & 每日 06:00 美股收盘后）：三市场综合温度 · 估值 / 情绪 / 流动性三维分解 · 一周变化归因 · 5 对背离信号 · 宽基 ETF 与长周期观察 · 宏观简评</sub>
</p>

<!-- 📸 建议补充看板实拍截图（保存到 docs/img/ 后取消下方注释）：
<p align="center">
  <img src="docs/img/dashboard-preview.png" alt="FinSynapse 三市场温度看板截图" width="880" />
</p>
-->

---

## 工程亮点（为什么不只是“抓数据脚本”）

| 维度 | 落地设计 |
|------|----------|
| **Medallion 湖仓 + DuckDB** | `Bronze (Parquet) → Silver (清洗/分位/温度/背离/健康检查) → Gold (日报 + 静态站 + JSON API v2)`，增量落仓至独立 `warehouse-data` 分支的 **DuckDB**，全链路幂等可重放 |
| **经真实边界打磨的温度算法** | 针对休市/单因子缺数导致权重重归一化抖动引入 `MIN_SUB_COVERAGE = 0.5` 与有限前向填充；针对极端情绪劫持（如 2022 俄乌冲突）引入极差超阈值中位数兜底与离散度加权（dispersion-weighted overall） |
| **Champion-Challenger CI 门禁** | 改动模型路径的 PR 自动在 25 个历史关键转折点上跑回归并与 `eval/champion.json` 门禁比对；配合 **VCR 离线录制、Hypothesis 性质测试、Mutmut 变异测试、JSON Schema 契约校验与 Diff Coverage** |
| **$0/月 高可用自动运维** | GitHub Actions 定时拉取 10+ 免费/官方源（FRED、U.S. Treasury、AKShare、CSIndex、HKMA、HSI PDF、Yale Shiller、yfinance、Equibles）；上游波动自动回退上次已确认快照继续发布；LLM 简评支持 `Ollama / DeepSeek / Anthropic / 确定性模板` 四级降级 |

---

## 系统架构

```mermaid
flowchart LR
    subgraph Sources["多源数据采集 (Providers)"]
        S1["US: FRED · Treasury · yfinance · Shiller/multpl · Equibles"]
        S2["CN / HK: AKShare · CSIndex · HKMA · HSI PDF"]
    end

    subgraph Lakehouse["Medallion 湖仓与质量门禁"]
        BR["Bronze Layer<br/>原始 Parquet 快照（幂等覆盖）"]
        TR["Transform Pipeline<br/>交易日历对齐 · 5Y/10Y 分位 · 温度 · 背离 · 健康检查"]
        SV["Silver + DuckDB Warehouse<br/>持久化至 warehouse-data 分支"]
        GATE["CI Eval Gate<br/>Champion-Challenger · VCR · Hypothesis · Schema"]
    end

    subgraph Delivery["零成本发布与输出 ($0/月)"]
        LLM["每日简评 (Gold)<br/>Ollama / DeepSeek / Anthropic / 模板降级"]
        PAGES["双语静态看板 + API v2<br/>GitHub Pages (gh-pages)"]
        NOTIFY["状态变化告警<br/>Bark / Telegram / Daily CI Issue Alert"]
    end

    S1 --> BR
    S2 --> BR
    BR --> TR --> SV
    TR -.PR 回归卡口.-> GATE
    SV --> LLM --> PAGES
    SV --> PAGES
    SV --> NOTIFY
```

---

## 这是什么 / 不是什么

- **是**：CN / HK / US 跨市场 T+1 宏观数据流水线、三维市场温度计（0–100°）、机器可读 JSON API v2、可选 LLM 宏观简评，以及 GitHub Actions + Pages 全自动发布的个人投资工作台。
- **不是**：Bloomberg / Wind 替代、实时行情交易系统，或通用回测框架。

**专题文档索引**：
[数据接口清单](./docs/data-interfaces.md) ·
[温度权重配置](./config/weights.yaml) ·
[投资指数回测](./docs/investment-index-backtest.md) ·
[长周期市场观察](./docs/market-observations.md) ·
[Equibles 与美国经济页](./docs/equibles-us-economy.md) ·
[Champion 演进记录](./eval/CHAMPION.md)

---

## 5 分钟快速上手

```bash
git clone https://github.com/chdendi/FinSynapse.git
cd FinSynapse

# uv 比 pip 快 10-100x
uv sync --all-extras

cp .env.example .env
# 推荐填 FRED_API_KEY（免费注册）；不填也能跑，仅美股流动性少 DFII10 因子

uv run finsynapse ingest all                  # 拉取 15 年历史数据 → bronze（首次 ~5 分钟）
uv run finsynapse transform run --layer all   # bronze → silver（分位 / 健康检查 / 温度 / 背离）
uv run finsynapse dashboard render            # 渲染双语静态看板到 dist/

open dist/index.html                          # 或运行 `uv run finsynapse dashboard serve` 启动 Streamlit
```

可选：本地生成 LLM 宏观简评（支持 `deepseek` / `ollama` / `anthropic`）：

```bash
uv run finsynapse report brief --provider deepseek
```

---

## 看板核心设计概览

### 三市场温度计（0–100°：`❄️ <30°` · `🌤 30–70°` · `🔥 ≥70°`）

慢变量（PE / CAPE / M2 / 社融 / 实际利率）取 10 年滚动分位，快变量（VIX / 信用利差 / 资金流 / DXY / 短端利率）取 5 年滚动分位；权重改完只需重跑 `transform run --layer temperature`，无需重抓 bronze。

| 市场 | Valuation | Sentiment | Liquidity | 核心因子（完整映射见 [`config/weights.yaml`](./config/weights.yaml)） |
|------|----------:|----------:|----------:|------|
| **CN** | `0.65` | `0.20` | `0.15` | 沪深 300 PE/PB；北向/成交额/两融/汇率压力；M2/社融/信用脉冲/SHIBOR-1W |
| **HK** | `0.60` | `0.25` | `0.15` | EWH 股息率（另采集 HSI 官方月报 PDF 候选）；南向/VHSI；HIBOR-1M + US 利率/DXY |
| **US** | `0.35` | `0.45` | `0.20` | S&P500 PE/CAPE/ERP；VIX/HY OAS/UMich；实际利率/DXY/NFCI/WALCL |

看板同时提供 **宽基 ETF 动向**（参考 [ETFTrack](https://dog.etftrack.cc.cd/)）、**长期市场观察**（[口径说明](./docs/market-observations.md)）与 **五对跨市场背离信号**。

### 机器可读 JSON API v2（供 Agent / 外部工具直接消费）

线上入口：`https://chdendi.github.io/FinSynapse/api/manifest.json`（契约见 [`schemas/api/v2/`](./schemas/api/v2/)）

| 端点 | 内容 |
|------|------|
| `/api/manifest.json` | Schema 版本（`2.0.0`）、分市场 `asof` 与全量端点清单 |
| `/api/temperature_latest.json` | 三市场综合温度、子温度、一周变化归因与 `conf_ok` / 完整性标记 |
| `/api/temperature_history.json.gz` | 全量历史时间序列（gzip） |
| `/api/indicators_latest.json` | 各底层因子最新可用行（含 `last_seen` 与 `days_stale`）与 5y/10y 百分位 |
| `/api/divergence_latest.json` | 90 天内活跃背离信号 |

---

<details>
<summary><strong>📐 Champion-Challenger 评估门禁与离线测试规范（点击展开）</strong></summary>

- **历史转折点回测**：从 [`scripts/backtest_pivots.yaml`](./scripts/backtest_pivots.yaml) 加载 25 个历史关键时点（US 9 / CN 8 / HK 8），Gate 要求多因子在 ≥ 2/3 市场击败单 PE 基准且前瞻 Spearman ρ 为负（均值回归信号）。
- **门禁规则**（[`src/finsynapse/eval/champion.py`](./src/finsynapse/eval/champion.py)）：`pivot_directional_rate`（block, tol=0）、三市场 `mean_reversion_strength.3m`（block, tol=0.02）、`pivot_strict_rate`（warn, tol=0）。
- **离线测试原则**：所有 CI 测试基于 VCR 录制与本地 fixture，零真实联网请求。

```bash
uv sync --all-extras
uv run pytest -q                                       # 离线测试套件
uv run ruff check src tests && uv run ruff format --check src tests
uv run python -m finsynapse.eval.gate --champion eval/champion.json --challenger /tmp/latest.json
```

</details>

<details>
<summary><strong>⚙️ GitHub Actions、分支策略、Secrets 与 Equibles 研究数据（点击展开）</strong></summary>

### 三个 Workflow 与分支职责

| Workflow | 触发 | 职责 |
|----------|------|------|
| [`ci.yml`](./.github/workflows/ci.yml) | push `main` / PR | Node 告警脚本单测 + ruff lint/format + py3.11/3.12 pytest + diff-cover + Champion-Challenger Eval Gate |
| [`daily.yml`](./.github/workflows/daily.yml) | 北京工作日 17:30 & 每日 06:00 + 手动 | ingest → transform → 回测 → brief → render → 推 `gh-pages` + DuckDB 落 `warehouse-data` + 失败自动开/关告警 Issue |
| [`codeql.yml`](./.github/workflows/codeql.yml) | push / PR / 每周一 | Python `security-and-quality` 静态安全与质量扫描 |

- **`main`**：源码、配置、测试、公开文档与 `data/gold/brief/*.md`。
- **`gh-pages`**：静态看板与 API v2（`daily.yml` 独占写入）。
- **`warehouse-data`**：持久化 DuckDB 数据仓（`daily.yml` 增量追加）。

### 可选 Secrets

| Secret | 必需？ | 用途 |
|--------|--------|------|
| `FRED_API_KEY` | 推荐 | US 实际利率（DFII10）、HY 利差、NFCI、收益率曲线与联储流动性序列 |
| `EQUIBLES_API_KEY` | 可选 | 美加宏观、CFTC 持仓与美股个股研究数据（[数据目录](https://equibles.com/docs/data) · [配额](https://equibles.com/docs/rate-limits) · [条款](https://equibles.com/legal/terms)） |
| `EQUIBLES_ARTIFACT_PASSPHRASE` | 可选 | GPG 加密保留 30 天私有 Equibles 研究快照（详见 [docs/equibles-us-economy.md](./docs/equibles-us-economy.md)） |
| `DEEPSEEK_API_KEY` | 可选 | CI 生成 LLM 简评（未配置时自动降级为确定性模板） |
| `BARK_DEVICE_KEY` / `TELEGRAM_*` | 可选 | 温度区间切换与背离通知推送 |

</details>

---

## License & 致谢

[MIT](./LICENSE) © 2026 hg.dendi

数据与生态致谢：**AkShare** · **yfinance** · **FRED** · **U.S. Treasury / HKMA / Hang Seng Indexes** · **Robert Shiller online data** · **multpl.com** · **[Equibles](https://equibles.com)** · **DeepSeek / Anthropic / Ollama** · **uv / ruff / pytest**
