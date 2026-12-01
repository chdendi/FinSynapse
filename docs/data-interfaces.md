# 数据接口与访问状态

本次检查以 2026-12-01 的 Daily #377 和公开站点为准。HTTP 成功后还要看观测日、覆盖范围和字段值。 [Daily #377](https://github.com/chdendi/FinSynapse/actions/runs/46666650714)

## 公开 API

| 路径 | 内容 |
|---|---|
| `/api/manifest.json` | 接口清单、页面生成时间和各市场温度日期 |
| `/api/temperature_latest.json` | 市场综合温度、分项、覆盖度、质量状态 |
| `/api/temperature_history.json.gz` | 压缩的温度序列，下载后解压 JSON |
| `/api/indicators_latest.json` | 因子的最新有效观测、分位、观测日和来源 |
| `/api/divergence_latest.json` | 最近背离信号 |

五个公开接口均返回 HTTP 200。宽基 ETF 明细目前展示在看板，摘要进入日报。 [接口清单](https://chdendi.github.io/FinSynapse/api/manifest.json) · [ETF 板块](https://chdendi.github.io/FinSynapse/#cn-etf)

## 上游接口

| 数据 | 接口与访问情况 |
|---|---|
| ETF 行情与份额 | ETFTrack `/api/dashboard`、`/api/live-flow`、`/api/flow-overview` 和 `/api/flow-detail`。#377 成功，报价和披露日期各自标注。 |
| 沪深融资和流通市值 | 上交所 `queryMargin.do`、`commonQuery.do`，深交所 `ShowReport/data`。#377 深交所一个历史日期连接失败，最新匹配日为 11 月 30 日。已核实的旧数据继续按原日期保留。 |
| 沪深 300 估值 | AkShare 的乐咕乐股估值接口。整体和成分股中位数均取得 12 月 1 日。历史分位覆盖另行判断。 |
| CPI、非农、首发和修订 | BLS `publicAPI/v2/timeseries/data`，FRED/ALFRED 的 `series/vintagedates`、`series/observations`。BLS 公开读取，ALFRED 使用仓库的 FRED 密钥。 |
| 国债收益率、财政资金与美元宏观 | 美国财政部年度利率 CSV、FiscalData DTS、FRED API 与 FRED Graph CSV。#377 成功。后续运行中 Graph CSV 曾超时，美国经济页现独立限时采集并保留上一次成功的数据。 |
| 港股资金和估值 | HKMA 货币基础 API、恒生月报 PDF、Yahoo 的 EWH。PDF 单独限时处理。 |
| 港股 HIBOR 与 VHSI | 原 AkShare 任务连接中断。HIBOR 接 HKMA 官方历史定盘价和每日流动性报告，两个指标独立采集。VHSI 优先东方财富，失败时用新浪同指数收盘价。新浪实测可取 12 月 1 日收盘，历史覆盖比东方财富短。 |
| 美国估值 | Multpl 的 CAPE 与滚动 P/E 均无法连通。分开尝试两张表。CAPE 缺失时用 Yale Shiller 同口径序列并保留来源。滚动 P/E 仍缺少已验证的替代接口，依赖它的 ERP 也可能缺失。 |
| Equibles 研究数据 | 现有密钥返回 HTTP 401。处理需要更新 GitHub 的 `EQUIBLES_API_KEY` secret。公开日报独立发布。 |

来源与字段说明。 [数据目录](../config/data_sources.yaml) · [长期观察口径](./market-observations.md) · [HKMA HIBOR 说明](https://apidocs.hkma.gov.hk/documentation/market-data-and-statistics/monthly-statistical-bulletin/er-ir/hk-interbank-ir-daily/) · [Yale Shiller](https://shillerdata.com/)
