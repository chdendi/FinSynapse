# Equibles 数据目录与美国经济页

## Equibles 原始数据

Equibles [官方 OpenAPI](https://api.equibles.com/openapi/v1.json) 在 2026-11-23 提供 61 类、211 个 REST GET。客户端在运行时读取该目录。定时轮转覆盖 59 类中有默认参数的 188 个端点，按每日 10 次请求分摊。组合、共享组合、Tracker、自定义数据集，以及需要文件 ID、会议 ID、具体财年和财季的详情通过显式请求归档。账户权限与计划授权由 Equibles 判定。

| 数据 | 可归档内容 |
|---|---|
| 宏观与市场 | 经济序列字典、美国及加拿大经济观测、最新值、发布日历、CFTC 仓位和合约、市场交易状态和日历、VIX、看跌／看涨成交量比率 |
| 行情与指数 | 上市证券及交易所目录、公司资料、日线、盘中 K 线及报价、成交量、股息拆股、技术指标、相关性、指数成分与变动、指数预测、指数基金流 |
| 衍生品、外汇、加密资产 | 期权到期日、期权链、摘要、合约、历史 K 线、成交、期限结构、隐含波动率、策略、外汇和加密资产报价和行情 |
| 公司财务与估值 | 财务报表、XBRL 财务事实、收入结构、KPI、非 GAAP 调节、估值倍数及历史、客户集中度、持续经营、债务及债券明细 |
| 披露与预期 | SEC 和区域披露、文件正文和附件、加拿大及欧洲财报、业绩会纪要和问答、IR 事件及幻灯片、投票、分析师预期、管理层指引、IPO、私募发行和 FDA 事件 |
| 基金、ETF 与所有权 | ETF、共同基金及巴西基金、基金持仓、投顾、机构 13F、机构画像和流向、共同持有、受益所有权、股东信号、巴西和欧洲股权披露 |
| 交易活动与公司行动 | 内部人员和国会交易、机构交易、FINRA 空头持仓、卖空成交、场外成交、交割失败、空头挤压评分、回购、ATM 发行、高管变更和薪酬 |
| 外部实体与账户 | 政府采购、供应链和供应链重叠、组织及人物搜索、组合、Tracker、自定义数据集 |

常规研究数据写入 `data/bronze/equibles/YYYY-MM-DD.json`。轮转和显式拉取写入 `data/bronze/equibles/catalog/`。每条归档记录保留类别、请求路线和参数、UTC 采集时间、HTTP 状态、配额头和原始响应。二进制文件以 Base64 保留。列表返回的分页与权限字段会随原始响应归档，后续页用该端点声明的参数显式拉取。响应超过 16 MiB 时保留状态并提示缩小查询范围。

```bash
uv run finsynapse ingest equibles catalog
uv run finsynapse ingest equibles catalog Fred
uv run finsynapse ingest equibles pull '/v1/fred/series/{seriesId}/observations' --path seriesId=CPIAUCSL --query limit=100
uv run finsynapse ingest equibles rotate --budget 10
```

默认股票池下，常规定时采集每次约 43 次，晚间轮转最多 10 次。两个定时窗口共约 96 次。Free 账户每日 100 次，REST 与 MCP 共用配额。Actions 可通过 `EQUIBLES_ARTIFACT_PASSPHRASE` 保留加密私有快照。[Equibles 配额](https://equibles.com/docs/rate-limits) · [使用条款](https://equibles.com/legal/terms)

## 美国经济页

| 层 | 数据与位置 |
|---|---|
| 公开 Raw | `data/bronze/us_economy/YYYY-MM-DD.json` 保存直接从 FRED 下载的 CSV 或 ZIP 原文、请求 URL、指标 ID、起始日期、采集时间 |
| 公开清洗 | `data/silver/us_economy/observations.parquet` 按序列和观察期保存 21 个原始序列的数值。过滤空值、重复和未来记录 |
| 公开展示 | `data/silver/us_economy/display.json` 统一单位，计算同比、环比、非农就业增量及初请四周均值。缺少同口径基期时保留空值。GitHub Pages 生成 `us-economy.html` 和 `us-economy.en.html` |
| Equibles 私有 | 另存其美国宏观观察期、数值、单位、频率、季节调整、上游来源及 UTC 采集时间。结果在 `data/equibles_private/us_economy/`，本地 Streamlit 可切换数据源。指标覆盖随 Equibles 返回的序列而定 |

页面共 22 个指标。每个指标提供最新可用值、观察期、单位、更新状态和 FRED 入口。交互折线图展示历史走势。

| 页面板块 | 展示指标 |
|---|---|
| 增长与需求 | 实际 GDP 和 GDP 环比年率、实际个人消费环比、名义零售销售环比、工业产出环比 |
| 通胀 | CPI／核心 CPI 同比和季调环比、PCE／核心 PCE 同比 |
| 就业 | 失业率、非农就业月增量、初请失业金人数和四周均值 |
| 货币政策与金融条件 | 有效联邦基金利率、联邦基金目标区间的上下限、2 年和 10 年期美债收益率、期限利差、美联储总资产 |

```bash
uv run finsynapse ingest us-economy
uv run finsynapse transform us-economy
uv run finsynapse dashboard render --out-dir dist
uv run finsynapse transform us-economy --equibles
```

公开页使用 FRED 官方分发的观察值，私有页使用账户从 Equibles 获得的观察值。当前快照可包含源机构的修订，采集时间和观察期分别保存。
