# 投资指数回测技术方案

投资指数用 0–100 分描述某一市场时点的入场吸引力。策略在信号日输出预测分，回测在持有期结束后计算目标分。同等最大回撤下，年化收益越高，目标分越高。同等年化收益下，最大回撤越小，目标分越高。后续策略改动以固定回测样本上的 `rank_ic` 为主指标。

## v1 目标分

- 每个市场每天有有效收盘价时产生一条候选样本。信号日期为 `date`，按该市场下一条收盘价入场，然后持有 252 个交易间隔。持有路径包含入场和退出，共 253 条收盘价。
- 标的沿用现有回测的沪深 300（`csi300`）、恒生指数（`hsi`）和标普 500（`sp500`）。数据来自 `macro_daily.parquet` 中的本币价格指数收盘值，收益口径排除分红再投资、费用和汇兑。
- 年化收益按实际持有天数计算。最大回撤取持有期内每个收盘相对当时持有期峰值的最大跌幅，从入场价开始计，记为 0–1 的正数。

```text
年化收益 r = (退出收盘价 / 入场收盘价)^(365.25 / 持有自然日数) - 1
最大回撤 d = max(1 - 当日收盘价 / 截至当日的持有期最高收盘价)
风险调整值 u = r - 0.5 × d
目标分 = 100 / (1 + 9^(-u / 0.20))
```

最大回撤每增加 10 个百分点，年化收益需提高 5 个百分点才能维持同一目标分。风险调整值为 −20%、0%、+20% 时分别对应 10、50、90 分。分数使用固定刻度，追加行情不会因为样本分布变化而重新排名历史分数。

## 样本数据与 daily

daily 在生成 silver 行情和温度后重建 `data/silver/investment_index_cases.parquet`，并用本轮温度信号生成 `data/silver/investment_index_eval.json`。两个文件随 `silver-<run_id>` artifact 保存，使用本地 silver 文件即可复跑。

| 字段 | 含义 |
| --- | --- |
| `market`, `date`, `indicator` | 市场、信号日期、宽基指数。主键为 `market + date` |
| `entry_date`, `entry_close`, `exit_date`, `exit_close` | 实际使用的入场与退出收盘 |
| `annualized_return`, `max_drawdown`, `utility`, `investment_index_target` | 年化收益、最大回撤、风险调整值和 0–100 目标分 |
| `as_of`, `label_version`, `holding_sessions`, `drawdown_penalty`, `utility_at_90` | 样本截止日及实际采用的口径 |

每个市场使用自己的收盘序列。节假日和行情缺口按源数据实际可用的观测处理。默认截止日是输入中的最新指数收盘日期，`--as-of` 可锁定更早的截面。没有足够后续收盘价的样本保留，退出与目标字段为空，后续 daily 在窗口到期时补全。

产物按主键排序，全量重算后原子替换。相同代码、参数、截止日和输入重跑得到相同的样本。行情修订会在下次重建反映到受影响的路径。当某个市场完全缺少行情或输入存在重复、无效价格时，构建报错并保留本地已有文件。daily 将该步骤标为警告，其他产物继续更新。

参数集中在 [config/investment_index.yaml](../config/investment_index.yaml)，也可以通过 `--label-config` 传入本地配置。改动目标定义时更新 `label_version`，使用同一份重建后的样本重新评估基准与候选。固定评测可使用仓库内的冻结 silver 数据，daily 文件用于跟进新到期样本。

## 策略验收

主指标 `rank_ic` 是预测分与目标分在各市场内的 Spearman 等级相关系数，再对三个市场等权平均。每个市场至少需要 30 条可用样本及两个不同的预测与目标值。报告同时显示评分覆盖率、分数 MAE，以及预测分与年化收益、最大回撤的各自相关性。MAE 越低代表预测分与目标分的刻度越接近，最大回撤相关性越低代表高分对应更小的回撤。

评估只纳入已到期样本。给出基准时，候选和基准在相同的 `market + date` 上计算配对结果。若候选漏掉基准覆盖的日期，报告会显示覆盖缺口，配对汇总差值为空。CI 用现有冻结行情重建样本，再将候选权重重新生成的信号与冻结的温度信号对照。温度信号用 `100 - overall` 转换为同方向的预测分。目前 CI 记录投资指数回测结果供评审。

策略的历史预测应使用信号时点可获得的输入。目标分由后续行情生成，只用于离线评估。现有冻结快照可能包含事后修订的宏观数据，且逐日持有窗口相互重叠，结果用于比较策略的样本内排序能力。

港股估值代理 EWH 的股息率在 10 年窗口尚未生成分位时，使用同日已有的 5 年窗口分位。10 年窗口首次可用后，遇到后续缺值继续使用既有的短期缺值处理规则。冻结样本中补齐的 299 个基准信号日为 2012-07-09 至 2013-10-08。

## 本地复跑

在仓库根目录运行以下命令。使用 `--out` 将固定样本写到单独路径。

```bash
uv run finsynapse investment-index build \
  --silver-dir tests/fixtures/eval_silver_2026Q1 \
  --as-of 2024-12-31 \
  --out data/silver/backtest_fixture/investment_index_cases.parquet

uv run finsynapse investment-index evaluate \
  --cases data/silver/backtest_fixture/investment_index_cases.parquet \
  --silver-dir tests/fixtures/eval_silver_2026Q1 \
  --weights config/weights.yaml \
  --baseline tests/fixtures/eval_silver_2026Q1/temperature_daily.parquet \
  --out data/silver/backtest_fixture/investment_index_eval.json
```

评估独立策略时，把 `--weights config/weights.yaml` 换为 `--predictions <path>`。CSV 或 Parquet 的列为 `market,date,investment_index`。有旧版策略的同格式输出时可传给 `--baseline`。省略 `--weights` 和 `--predictions` 时，直接评价 silver 中已生成的温度信号。

已有本地 daily silver 时，运行与 daily 相同的两条命令即可重建样本和报告。

```bash
uv run finsynapse investment-index build
uv run finsynapse investment-index evaluate --out data/silver/investment_index_eval.json
```
