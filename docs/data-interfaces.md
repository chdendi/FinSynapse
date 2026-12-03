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
| 沪深 300 估值 | 乐咕乐股经 AkShare 提供历史月末 P/E、P/B 和本月最新读数。1、5、10 年分位分别使用 12、60、120 个月，每月一条。本月使用截至观测日的读数，前月使用各自最后一条。观测之间沿用最近结果至多 23 个工作日。综合温度在 10 年历史积累完成前使用 5 年分位。 [乐咕乐股](https://legulegu.com/stockdata/hs300-ttm-lyr) |
| A 股情绪和流动性 | 上交所、深交所按同一交易日发布的融资融券总余额接续旧源。补齐 2026-11-06 至 2026-12-02 的 19 个交易日，金额为亿元。资金利率沿用 1 周 Shibor 作为 DR007 的代理，最近观测由全国银行间同业拆借中心更新。北向净买入保留截至 2024-08-16 的原始历史。 [上交所](https://www.sse.com.cn/market/othersdata/margin/sum/) · [深交所](https://www.szse.cn/disclosure/margin/margin/index.html) · [中国货币网](https://www.chinamoney.com.cn/chinese/bkshibor/) |
| CPI、非农、首发和修订 | BLS `publicAPI/v2/timeseries/data`，FRED/ALFRED 的 `series/vintagedates`、`series/observations`。BLS 公开读取，ALFRED 使用仓库的 FRED 密钥。 |
| 国债收益率、财政资金与美元宏观 | 美国财政部年度利率 CSV、FiscalData DTS、FRED API 与 FRED Graph CSV。#377 成功。后续运行中 Graph CSV 曾超时，美国经济页现独立限时采集并保留上一次成功的数据。 |
| 港股资金和估值 | HKMA 货币基础 API、恒生月报 PDF、Yahoo 的 EWH。PDF 单独限时处理。 |
| 港股 HIBOR 与 VHSI | 原 AkShare 任务连接中断。HIBOR 接 HKMA 官方历史定盘价和每日流动性报告，两个指标独立采集。VHSI 优先东方财富，失败时用新浪同指数收盘价。新浪实测可取 12 月 1 日收盘，历史覆盖比东方财富短。 |
| 沪深 300 指数收盘价 | 中证指数 `/csindex-home/perf/index-perf`，代码 000300，优先使用官方价格指数。2026-12-02 核对了 2011-11-01 至 2026-12-01 的 3,664 个交易日，与新浪日期完全一致，最大点位差为 0.005。 [中证指数](https://www.csindex.com.cn/) |
| 恒指和标普 500 指数收盘价 | Yahoo Finance 的 `^HSI` 和 `^GSPC`。逐日对照交易日历，恒指缺失的 2012-03-19 收盘价用腾讯行情补齐，经另一历史表交叉核对为 21,115.29 点。 [腾讯行情](https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hkHSI,day,2012-03-15,2012-03-21,10,qfq) · [历史表](https://countryeconomy.com/stock-exchange/hong-kong?dr=2012-03) |
| 美国估值 | Multpl 的 CAPE 与滚动 P/E 分开采集。CAPE 缺失时用 Yale Shiller，P/E 缺失时按日期恢复 Multpl 历史快照。快照含 182 条原始观测，日期为 2011-11-01 至 2026-11-17。源文件为 11 月 18 日成功运行的 `macro_daily.parquet`，只取 `us_pe_ttm` 且来源为 `multpl` 的行。ERP 由当期可得 P/E 和实际美债收益率重算。新 P/E 发布前，派生 ERP 仍受现有 90 个工作日填充上限约束。 [历史产物](https://github.com/chdendi/FinSynapse/actions/runs/44229567296) · [P/E 快照](../data/reference/multpl_sp500_pe_2026-11-18.csv) |
| Equibles 研究数据 | 更新 GitHub 的 `EQUIBLES_API_KEY` 后，12 月 2 日的 Daily #382 成功采集 2,394 条记录。公开日报独立发布。 [Daily #382](https://github.com/chdendi/FinSynapse/actions/runs/46797057166) |

来源与字段说明。 [数据目录](../config/data_sources.yaml) · [长期观察口径](./market-observations.md) · [HKMA HIBOR 说明](https://apidocs.hkma.gov.hk/documentation/market-data-and-statistics/monthly-statistical-bulletin/er-ir/hk-interbank-ir-daily/) · [Yale Shiller](https://shillerdata.com/)

## 2026-12-02 历史回刷核对

用 Daily #382 的公开产物重放到 2026-12-01，沪深 300 价格新增 3,664 条，恒指价格新增 1 条，标普 500 滚动 P/E 新增 182 条，ERP 新增 3,927 条。与当时的线上仓库按日期和指标核对，四项均为新增。线上 Daily 将宏观采集窗口延至 5,520 天，覆盖回刷所需的 2011 年 11 月初 P/E。投资指数 v1 的已满 252 个交易日样本覆盖率分别为 A 股 90.6%、港股 91.0%、美股 91.4%。 [重放所用 Daily](https://github.com/chdendi/FinSynapse/actions/runs/46797057166)

- 沪深 300 指数整体和成分股中位数 P/E 各有 182 条，主要为月频，当前 API 未能给出 5 年和 10 年分位。分位应按明确的月度窗口计算，先核对观测期和供应商的汇总口径。
- 恒指官方 P/E 在该轮产物中只有 2026-10-02 一条。融资余额占流通市值也只有两条。适合分别补恒指月报和沪深交易所同日历史记录，再观察其覆盖率。
- Daily #382 的 ALFRED CPI 和非农首发请求因北京时间已跨日而返回 400。查询结束日现以美中时间为上限。历史首发、前值修订和发布前共识需保留各自的可得时间，才能用于事件回测。
