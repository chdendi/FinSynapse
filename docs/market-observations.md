# 长期市场观察

温度计下方同时显示宽基 ETF 动向和长期观察表。各行标注自己的观测期，最新值可与上一条有效观测比较。指标用于解释市场结构，独立于温度权重。

| 观察 | 口径 |
|---|---|
| 沪深融资余额 | 上交所融资余额由元换算到亿元，再加深交所同日披露的亿元值。深交所回报日期必须与请求日期一致。 |
| 融资余额近 5 日变动 | 同一序列与上交所融资报告中五个交易日前的余额相减。两端必须同时有沪深数据。 |
| 融资余额 / 流通市值 | 分母为同日沪深主板 A 股、科创板和创业板的流通市值。分子覆盖沪深合资格融资标的，也可能包括 ETF，所以这是市场杠杆强度的近似。 |
| 沪深 300 滚动市盈率 | 并列显示乐咕乐股的指数整体值和成分股中位数，保留供应商口径。 |
| 美国 CPI、非农就业 | 使用 BLS 当前版本的季调序列。CPI 环比从指数计算，非农就业为相邻月份的千人差值。月度日期代表参考期。 |
| CPI、非农首发及前值修订 | 用现有 FRED API Key 查询 ALFRED 数据版本。某参考月首次出现在历史版本时，计算其首发月度读数，并与前次版本比较上月的月度读数。日期为版本日。 |
| 恒指、人民币 | 比较两条行情序列最近两个共同日期。人民币涨跌经美元兑人民币取倒数计算，交易时区和收盘时点仍有差异。 |
| 美国首发版本日行情 | 首发版本日本身有美债 10 年期收益率、美元指数和标普 500 三项记录时，计算相对前一个共同观测日的变化。美债用基点，另两项用百分比。以此记录整日市场表现。 |

来源：[上交所融资融券](https://www.sse.com.cn/market/othersdata/margin/sum/) · [上交所每日成交概况](https://www.sse.com.cn/market/stockdata/overview/day/) · [深交所融资融券](https://www.szse.cn/disclosure/margin/margin/index.html) · [深交所市场总貌](https://www.szse.cn/market/overview/index.html) · [乐咕乐股](https://legulegu.com/stockdata/sz50-ttm-lyr) · [BLS CPI](https://www.bls.gov/cpi/) · [BLS 就业](https://www.bls.gov/ces/)

Daily 会在转换前采集融资数据和 BLS 序列。指数估值沿用现有 AkShare 采集。日常融资采集回看最近七个上交所融资报告日期，比例取最新可匹配日期。成功发布的观测随现有 warehouse 逐日积累。

当 Actions 的网络无法访问交易所时，采用上一次确认的融资记录，保留原观测日。首次缓存可从 2026 年 11 月 30 日本地对照沪深披露生成的快照恢复。 [融资参考快照](../data/reference/cn_financing.csv)

目前已有趋势、首发和前值修订。发布前共识、指数盈利预期修正仍需有使用权限的历史数据和可得时间。未来用同一发布时点的预期和首发值计算预期差，价格反应按实际发布时间对齐。 [ALFRED 非农就业](https://alfred.stlouisfed.org/series?seid=PAYEMS) · [ALFRED CPI](https://alfred.stlouisfed.org/series?seid=CPIAUCSL)
