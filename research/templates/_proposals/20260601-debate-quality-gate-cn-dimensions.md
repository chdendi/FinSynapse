# 模板改进建议：引入构建时辩论质量门控 + A 股特化分析维度

> 提出日期：2026-06-01
> 提出人 / agent：opencode (DeepSeek)
> 状态：pending
> 优先级：P1
> 目标版本：v0.4

## 1. 出现在哪份报告

无关联报告。本提案源于对 [TradingAgents-astock](https://github.com/simonlin1212/TradingAgents-astock)（基于 TradingAgents 65K ⭐ 的 A 股深度特化 fork）的交叉评估，属于模板设计阶段的系统性改进建议，非单份报告试跑触发。

## 2. 建议改哪个文件 / 哪一节

本提案涉及 3 个改动点，建议分批评估：

| # | 文件 | 章节 | 改动类型 | 优先级 |
|---|------|------|----------|:------:|
| A | `assets/report-quality-checklist.md` | 新增 D 节 | 新增 | P1 |
| B | `references/industry-metrics.md` | 新增 A 股 pack | 新增 | P1 |
| C | `references/data-source-policy.md` | 新增第 8 节 | 新增 | P2 |

改动 A 和 B 相互独立可分别合并。改动 C 依赖 agent 实施能力，优先级较低。

## 3. 问题描述

当前模板的研报质量保障有两个结构性缺口：

### 缺口 1：§5 多空逻辑和 §7 结论缺少压力测试机制

现状：同一 agent 写 bull/bear 两段，容易出现 checklist B5 违规（"Bull: 国产替代加速 / Bear: 国产替代受阻"）。agent 内在的思维惯性倾向于统一叙事，而非真正从对立视角审视同一组数据。

TradingAgents 的做法：在分析师产出研报后，引入一个独立的 **Bull Researcher ↔ Bear Researcher 多轮辩论** + **Aggressive ↔ Conservative ↔ Neutral 三方风控辩论**。两个辩论层保持英文（LLM 推理质量 > 输出语言一致性），辩论产出再汇入 Research Manager 综合研判。

对 FinSynapse 的启发：不需要修改主 spec 章节骨架，而是在 **agent 写 §5 和 §7 之前**，增加一个内部辩论步骤——agent 分饰两角（或多角），对同一组数据做对立论证，然后用辩论的成果来充实 §5.1/5.2 和 §7.2-7.5。这本质上是一种 prompt engineering 约束，可以放进 checklist 作为推荐步骤。

### 缺口 2：A 股特有分析维度在当前模板中覆盖不足

TradingAgents 在原版 4 个分析师（市场/情绪/新闻/基本面）基础上新增了 3 个 A 股特化角色：

| 角色 | 职责 | 为什么 A 股需要 |
|------|------|----------------|
| 政策分析师 | 监管政策、产业政策、窗口指导 | A 股是政策市，政策变化直接影响板块轮动 |
| 游资追踪师 | 龙虎榜、大单流向、主力资金动态 | 游资是 A 股短线定价的核心力量 |
| 解禁监控师 | 限售股解禁、大股东减持、股权质押 | 解禁是 A 股特有的重大供给冲击因素 |

映射到 FinSynapse 主模板，这些维度对应的章节是：
- 政策 → §5.3 监管/地缘/合规
- 游资/资金面 → §1.4 行业地位（可补充资金行为信号）
- 解禁 → §5.4 关键事件日历

当前 `industry-metrics.md` 的行业 packs（半导体/SaaS/银行/消费/资源）都没有覆盖这三类 A 股特有数据。CN 市场报告在这些维度上只能依赖 agent 的常识，缺乏结构化的数据要求和质量检查。

### 缺口 3：质量控制只有写后检查，没有构建时阻断

当前流程：agent 写完报告 → 逐条过 checklist → 发现硬伤 → 回头改。TradingAgents 的双层门控在报告生成前就阻断不合格输出：

- **Layer 1 硬检查**：空报告 / 过短 / 缺项过多 / 关键数据缺失 → 直接阻断
- **Layer 2 LLM 复审**：语义质量、逻辑一致性 → 注入质量警告到下游

FinSynapse 的 checklist A1-A6 本质上是同一类检查，但因为是写后执行，返工成本高。

## 4. 建议改法

### 改动 A：在 checklist 中新增"构建时辩论"推荐步骤（P1）

在 `assets/report-quality-checklist.md` 新增一节：

```markdown
## D. 构建时质量增强（v0.4 推荐，非 hard_fail）

以下步骤在 agent 撰写 §5 和 §7 之前执行，目的是提高首次产出质量、减少写后返工。当前为推荐而非强制。

| 编号 | 检查项 | Gate | 适用 |
|------|--------|------|------|
| D1 | **§5 多空逻辑辩论**：写 §5.1/5.2 之前，agent 以 bull 和 bear 两个独立角色视角，基于同一组 §2-§4 数据各列出 ≥3 条论据。bull 和 bear 必须基于不同维度（不同时引用同一指标）。如发现 bull 和 bear 是同一命题的正反面，重新辩论 | `requires_explanation` | standard |
| D2 | **§7 风险压力测试**：写 §7.2-7.5 之前，agent 以激进 / 保守 / 中立三个视角审视 thesis，回答"激进者为什么觉得 thesis 不够乐观""保守者为什么觉得 thesis 忽略了什么风险""中立者怎么看多空平衡"。三个视角的产出用于充实 §7.3-7.5 的事件列表 | `requires_explanation` | standard |
| D3 | **辩论语言**：D1/D2 的内部辩论建议使用英文（LLM 推理质量优于中文），最终 §5/§7 正文仍按 `output_language` 输出 | `not_applicable` | standard |
| D4 | **A 股特化检查**：当 `markets` 含 `cn` 时，agent 在写 §5.3 和 §5.4 前需确认是否覆盖以下维度（至少覆盖其中 ≥2 项，未覆盖需在 Meta 说明）：政策风向（监管/产业/窗口指导）、资金面（龙虎榜/北向/主力流向）、解禁日历（未来 90 天限售解禁） | `requires_explanation` | CN market |

**设计理由**：TradingAgents 实测表明，多角色辩论在英文环境下产出的论据质量显著高于单 agent 直接写中文 bull/bear（辩论保持英文，输出翻译）。这不是修改主 spec 章节，而是给 agent 一个写前"热身"步骤。
```

### 改动 B：在 industry-metrics.md 新增 A 股通用 pack（P1）

在 `references/industry-metrics.md` 的 packs 索引表中新增一行，并在文件末尾新增一节：

```markdown
## A 股通用 / CN Market Common (`cn_market`)

> 状态：v0.4 proposal。覆盖所有 CN 市场报告共通的非行业特定数据要求，与具体行业 pack（半导体/SaaS 等）并行使用。

### 触发条件
报告 frontmatter `markets` 含 `cn`，无论 `industry` 为何。

### 业务画像补充（写在主模板 §1.4 末尾）

| 指标 | 描述 / 口径 | 优先级 |
|------|------------|:------:|
| **概念板块归属** | 所属东财/同花顺概念板块及板块热度排名 | 推荐 |
| **北向持仓** | 沪深股通持股比例及近期变化方向 | 推荐 |
| **融资融券** | 两融余额及融资买入占比 | 选填 |

### 风险补充（写在主模板 §5.3 监管/地缘/合规 末尾）

| 风险类别 | 关注点 | 优先级 |
|---------|-------|:------:|
| **政策风向** | 产业政策支持力度 / 监管收紧信号 / 窗口指导传闻 / 行业负向清单 | 必填 |
| **资金面** | 龙虎榜上榜频率与席位质量 / 主力资金净流向 / 游资参与度 | 推荐 |
| **流动性** | 日均成交额 / 自由流通市值 / 是否存在流动性折价 | 推荐 |

### 事件日历补充（写入主模板 §5.4 关键事件日历）

| 事件类型 | 关注点 | 优先级 |
|---------|-------|:------:|
| **限售解禁** | 未来 90 天解禁数量 / 占总股本比例 / 解禁类型（首发/定增/股权激励） | 必填 |
| **大股东行为** | 近期增减持公告 / 股权质押比例 / 质押平仓风险 | 推荐 |
| **政策窗口** | 两会 / 中央经济工作会议 / 行业专项政策发布窗口 | 推荐 |

### Sanity Checks 补充（agent 在完成 §5/§7 后核对）

- [ ] **政策维度非空**：CN 市场报告 §5.3 必须提及至少一条具体政策信号（不能是"政策支持"这种泛泛之谈）
- [ ] **解禁已检查**：§5.4 或 Meta 中提及未来 90 天是否有重大解禁（如未提及，说明原因）
- [ ] **资金面至少一条**：§1.4 或 §5 中提及北向/两融/龙虎榜至少一项资金面信号（如无数据，在 Meta 说明）

### 关键监控数据源

| 数据 | 频率 | 来源 |
|------|------|------|
| 龙虎榜上榜明细 | 日 | 东方财富 / akshare `stock_lhb_detail_em` |
| 限售解禁日历 | 日 | 东方财富 / akshare `stock_restricted_release_queue_em` |
| 北向资金流向 | 日 | 同花顺 hsgtApi / 东方财富 |
| 融资融券余额 | 日 | akshare `stock_margin_detail_sse` |
| 大股东增减持 | 不定期 | 公司公告 / 交易所披露 |
```

### 改动 C：data-source-policy.md 新增 A 股数据工具表（P2）

在 `references/data-source-policy.md` 末尾新增第 8 节：

```markdown
## 8. A 股数据工具速查（v0.4 proposal）

以下工具可供 agent 在撰写 CN 市场报告时直接调用获取数据（非强制）。

| 工具名 | 数据内容 | 来源 | 免费 |
|--------|---------|------|:--:|
| `get_dragon_tiger_board` | 龙虎榜上榜记录 + 买卖席位 + 机构参与 | 东方财富 (akshare) | ✅ |
| `get_lockup_expiry` | 限售解禁日历（历史 + 未来 90 天） | 东方财富 (akshare) | ✅ |
| `get_industry_comparison` | 全行业横向对比（涨跌幅/成交额/净流入排名） | 同花顺 (akshare) | ✅ |
| `get_northbound_flow` | 北向资金实时 + 历史日级流向 | 同花顺 hsgtApi | ✅ |
| `get_concept_blocks` | 概念板块分类 + 个股资金流向 | 百度股市通 PAE | ✅ |
| `get_profit_forecast` | 机构一致预期 EPS | 同花顺 | ✅ |

这些接口来自 TradingAgents-astock 的 `a_stock.py`（Apache 2.0），FinSynapse 已有 akshare 依赖，可直接复用其调用逻辑。建议作为可选工具提供给 agent，而非强制集成。
```

## 5. 优先级与目标版本

**本提案整体优先级：P1**。

**各改动优先级**：
- **改动 A（辩论质量门控）：P1**。直接改善 §5/§7 的产出质量，且不需要改主 spec 骨架，落地成本低（只加 checklist 项）。
- **改动 B（A 股 pack）：P1**。填补 CN 市场报告的结构性空白，影响所有 CN 市场报告。建议先合并 pack 框架，具体数据源后续补。
- **改动 C（数据工具表）：P2**。依赖 agent 实现能力，且 `data-source-policy.md` 不一定是最佳位置，可后续再定。

**目标版本：v0.4**。建议：
- A + B 可在 v0.4 合并
- C 根据 A+B 合并后的反馈再决定是否推进

## 6. 兼容性评估

| 维度 | 影响 | 说明 |
|------|------|------|
| 已发布报告 | 否 | 新 checklist 项和行业 pack 为推荐/新增，不要求旧报告回填 |
| 主 spec 骨架 | 否 | 不动 §1-§7 章节顺序、编号或字段。改动均为 references + assets 补充 |
| 其他 references 文件 | 是 | A 影响 `assets/report-quality-checklist.md`（新增 D 节）；B 影响 `references/industry-metrics.md`（新增 cn_market pack）；C 影响 `references/data-source-policy.md`（新增第 8 节） |
| Quality checklist | 是 | A 本身就是 checklist 改动；B 包含 sanity checks 补充 |
| 各 agent 薄壳（AGENTS.md / SKILL.md） | 否 | checklist 和 industry-metrics 已由 §1 引用，不需要额外薄壳更新 |
| 现有 CN 市场报告（688981-smic / 中芯国际等） | 否 | 为推荐增强项，不要求已发布报告回填 |

## 7. 风险与权衡

1. **辩论步骤增加 token 消耗**：D1/D2 建议用英文内部辩论，每次报告大约增加 2-4 次 LLM 调用。对 CN 市场报告（每份约 30-50 次调用），增幅约 5-10%，可接受。但如果在 agent 配置的模型推理能力不足时，辩论可能流于形式。

2. **A 股 pack 的通用性边界**：`cn_market` pack 覆盖的是"所有 CN 市场报告共性"的数据要求，可能与具体行业 pack（如半导体）有重叠（如半导体 pack 已含出口管制风险，cn_market pack 也含政策风险）。建议 v0.4 先填框架，运行 2-3 份 CN 报告后细化边界。

3. **数据工具表的维护成本**：改动 C 列出的 6 个工具接口来自 TradingAgents-astock 的 akshare 封装，但 akshare 的接口稳定性波动较大（如北向资金 2024-08 后断供）。建议标注每个工具的上次验证日期，并在数据缺口时明确降级策略。

4. **D4 对港股/美股的溢出**：港股中资股和美股中概股也存在类似的政策/资金面/解禁问题，但目前 proposal 限定在 `markets` 含 `cn` 的 A 股报告。是否扩展到港股/中概股，留到下个 review 周期判断。

## 8. 替代方案

### 方案 1：不改模板，靠 agent prompt 约束

在 AGENTS.md 或 SKILL.md 中加一段辩论指令，不动模板文件。

- **优点**：零模板变更，快
- **缺点**：薄壳原则要求"不把模板内容复制进 agent 配置"，辩论指令属于模板应该规范的领域，放 agent 配置违反薄壳原则

### 方案 2：把辩论机制做成独立的 LangGraph 子图

像 TradingAgents 一样用 LangGraph 构建独立的辩论节点，在报告生成之前跑。

- **优点**：最彻底，结构化程度最高
- **缺点**：引入 LangGraph 依赖，增加基础设施复杂度，且 FinSynapse 的核心范式是"agent 读模板写 markdown"，不是 pipeline 自动化。过度工程化，不适合当前阶段。

**选择当前方案的理由**：在不改变主 spec 骨架、不引入新依赖的前提下，通过 checklist 推荐步骤和行业 pack 补充，用最小成本获取最大质量提升。

## 9. 备注

- **参考来源**：[TradingAgents-astock](https://github.com/simonlin1212/TradingAgents-astock)（Apache 2.0），特别是其 `CHANGES_FROM_UPSTREAM.md` 中 Week 2（Agent 特化与 3 个新角色）、Week 4（辩论层 A 股特化）、Week 5.5（数据质量门控架构）的设计决策与踩坑记录。
- **原始论文**：[TradingAgents: Multi-Agents LLM Financial Trading Framework](https://arxiv.org/abs/2412.20138)
- **关联 proposals**：无直接关联。但与 `20260528-add-ecommerce-platform-pack.md`（行业 pack 扩展）属于同一类"行业维度补充"改进。

---

## Review 区（reviewer 填写，提案者不动）

- review 日期：
- review 人：
- 决议：accepted / rejected / modified-then-accepted / deferred
- 决议理由：
- 实际落地位置：
- 状态变更：
