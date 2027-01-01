"""Display helpers and bilingual copy for the static /sectors page."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from finsynapse import config
from finsynapse.transform.sectors import DISPLAY_FILENAME

# Rendered under dist/sectors/ so GitHub Pages serves /sectors and /sectors/ cleanly.
FILENAMES = {"zh": "sectors/index.html", "en": "sectors/en.html"}
NAV_HREFS = {"zh": "sectors/", "en": "sectors/en.html"}
SELF_HREFS = {"zh": "./", "en": "en.html"}
# Relative paths from dist/sectors/ back to root pages and sibling language variant.
ALT_HREFS = {"zh": "en.html", "en": "./"}
HOME_HREFS = {"zh": "../index.html", "en": "../en.html"}
RESEARCH_HREFS = {"zh": "../research/", "en": "../research/en.html"}
BRIEF_HREFS = {"zh": "../briefs.html", "en": "../briefs.en.html"}
ECONOMY_HREFS = {"zh": "../us-economy.html", "en": "../us-economy.en.html"}
GLOSSARY_HREFS = {"zh": "../glossary.html", "en": "../glossary.en.html"}

COPY: dict[str, dict[str, Any]] = {
    "zh": {
        "nav_title": "行业热点",
        "navigation": "站点导航",
        "home": "市场总览",
        "briefs": "简报归档",
        "us_economy": "美国经济",
        "glossary": "方法说明",
        "alt": "English",
        "alt_lang": "en",
        "title": "行业热点与轮动",
        "subtitle": "30 只中港美行业/主题 ETF · 周频 RRG 轮动 × 3 年拥挤度刹车 · T+1 长线视角",
        "t1_rule": "各市场按自身最近已收盘交易日对齐；默认按象限与相对强弱排序，不提供单日涨跌幅榜",
        "generated": "生成于",
        "week_as_of": "周频 RRG 截至",
        "daily_as_of": "日线截至",
        "flow_as_of": "份额披露",
        "benchmark_label": "对照基准",
        "market_tabs_aria": "选择市场",
        "bucket_golden": "黄金关注（改善/领涨 + 拥挤<60）",
        "bucket_overheated": "拥挤预警（≥80，警惕追高）",
        "bucket_cold": "深度冰点（落后 + 拥挤≤20）",
        "bucket_empty": "今日无触发",
        "rrg_title": "周频 RRG 相对轮动图（6 周尾迹）",
        "rrg_hint": "顺时针轮动：改善 → 领涨 → 转弱 → 落后；气泡色深/红度代表拥挤度",
        "rrg_mode_focus": "重点主线与预警",
        "rrg_mode_all": "全部标的",
        "scatter_title": "60D 超额动量 × 综合拥挤度风控矩阵",
        "scatter_hint": "右下为低拥挤高动量赔率区，顶部 ≥80 为高拥挤防接盘带",
        "table_title": "行业 / 主题明细（点击列头排序）",
        "col_etf": "行业 / 主题",
        "col_quadrant": "RRG 象限",
        "col_rrg": "RS-Ratio / Mom",
        "col_excess20": "20D 超额",
        "col_excess60": "60D 超额",
        "col_crowding": "综合拥挤度",
        "col_breakdown": "成交占比 / 乖离分位",
        "col_flow": "净申赎 / 份额Δ (亿)",
        "col_signal": "状态提示",
        "quadrants": {
            "leading": "领涨主线",
            "improving": "底部改善",
            "weakening": "动能转弱",
            "lagging": "落后承压",
            "unknown": "数据不足",
        },
        "signals": {
            "golden_watch": "低拥挤关注",
            "overheated_warning": "拥挤预警",
            "mainline_hold": "主线持有",
            "weakening_watch": "转弱警惕",
            "contrarian_cold": "冰点观察",
            "neutral": "中性常态",
        },
        "axis_rs_ratio": "JdK RS-Ratio（相对趋势，100 为基准）",
        "axis_rs_momentum": "JdK RS-Momentum（相对动能，100 为基准）",
        "axis_excess60": "60 日相对基准超额收益 (%)",
        "axis_crowding": "综合拥挤度分位 (0–100)",
        "zone_golden": "黄金赔率区",
        "zone_overheated": "高拥挤预警区 (≥80)",
        "zone_cold": "深度冰点区 (≤20)",
        "chart_loading": "正在渲染图表…",
        "chart_unavailable": "图表脚本未加载，可直接查阅下方明细表或 JSON API。",
        "chart_js": "交互图表需要 JavaScript。",
        "empty": "行业轮动数据尚未生成，请先运行 finsynapse ingest sectors 与 finsynapse transform sectors。",
        "methodology_title": "口径与合规边界说明",
        "methodology_body": (
            "1) 周频 RRG 基于周五复权收盘价计算相对基准强弱：RS-Ratio = 100 × EMA10(RS) / EMA26(RS)（衡量中期相对趋势），RS-Momentum = 100 × RS-Ratio / EMA10(RS-Ratio)（衡量趋势加速度），天然过滤日内噪音并保持顺时针轮动特性。"
            "2) 综合拥挤度（0–100）由 50% 池内 5 日相对成交占比 3 年分位 + 50% 60 日相对强弱乖离 3 年分位等权合成（历史不足 3 年满 1 年即可起步）。"
            "3) A 股净申赎取自上交所/深交所官方每日规模披露与腾讯收盘价估算。"
            "4) 本页面仅为客观历史数据与结构监控，不构成任何买入、卖出或目标价建议。"
        ),
        "api_link_label": "JSON API (sectors_latest.json)",
    },
    "en": {
        "nav_title": "Sectors",
        "navigation": "Site navigation",
        "home": "Overview",
        "briefs": "Briefs",
        "us_economy": "US Economy",
        "glossary": "Methodology",
        "alt": "中文",
        "alt_lang": "zh",
        "title": "Sector Rotation & Crowding",
        "subtitle": "30 CN / HK / US sector & theme ETFs · Weekly RRG × 3Y Crowding Brake · T+1 long-term lens",
        "t1_rule": "Aligned to each market's latest closed session; sorted by RRG quadrant and relative strength (never 1-day gainers)",
        "generated": "Generated",
        "week_as_of": "Weekly RRG as of",
        "daily_as_of": "Daily bars as of",
        "flow_as_of": "CN share disclosure",
        "benchmark_label": "Benchmark",
        "market_tabs_aria": "Select market",
        "bucket_golden": "Golden Watch (Improving/Leading + Crowding <60)",
        "bucket_overheated": "Crowding Warning (≥80, avoid chasing)",
        "bucket_cold": "Deep Cold (Lagging + Crowding ≤20)",
        "bucket_empty": "None triggered today",
        "rrg_title": "Weekly Relative Rotation Graph (6-week trails)",
        "rrg_hint": "Clockwise cycle: Improving → Leading → Weakening → Lagging; color reflects crowding score",
        "rrg_mode_focus": "Focus (Leading/Improving/Alerts)",
        "rrg_mode_all": "All ETFs",
        "scatter_title": "60D Excess Momentum vs. Composite Crowding",
        "scatter_hint": "Bottom-right = favorable odds (momentum + low crowding); top band ≥80 = crowded chase-risk zone",
        "table_title": "Sector & Theme Breakdown (click column headers to sort)",
        "col_etf": "Sector / Theme",
        "col_quadrant": "RRG Quadrant",
        "col_rrg": "RS-Ratio / Mom",
        "col_excess20": "20D Excess",
        "col_excess60": "60D Excess",
        "col_crowding": "Crowding",
        "col_breakdown": "Turnover / RS Dev Pct",
        "col_flow": "Net Flow / ΔShares (100M)",
        "col_signal": "Signal",
        "quadrants": {
            "leading": "Leading",
            "improving": "Improving",
            "weakening": "Weakening",
            "lagging": "Lagging",
            "unknown": "N/A",
        },
        "signals": {
            "golden_watch": "Golden Watch",
            "overheated_warning": "Crowded Warning",
            "mainline_hold": "Mainline",
            "weakening_watch": "Weakening",
            "contrarian_cold": "Cold Watch",
            "neutral": "Neutral",
        },
        "axis_rs_ratio": "JdK RS-Ratio (Relative Trend, 100 = Benchmark)",
        "axis_rs_momentum": "JdK RS-Momentum (Relative Momentum, 100 = Neutral)",
        "axis_excess60": "60-Session Excess Return vs. Benchmark (%)",
        "axis_crowding": "Composite Crowding Percentile (0–100)",
        "zone_golden": "Golden Odds Zone",
        "zone_overheated": "Crowded Warning (≥80)",
        "zone_cold": "Deep Cold (≤20)",
        "chart_loading": "Rendering charts…",
        "chart_unavailable": "Chart script unavailable; inspect the structured table or JSON API below.",
        "chart_js": "Interactive charts require JavaScript.",
        "empty": "Sector rotation dataset has not been built yet. Run `finsynapse ingest sectors` and `finsynapse transform sectors`.",
        "methodology_title": "Methodology & Non-Advice Boundary",
        "methodology_body": (
            "1) Weekly RRG uses Friday adjusted closes relative to each market benchmark: RS-Ratio = 100 × EMA10(RS) / EMA26(RS) (medium-term relative trend) and RS-Momentum = 100 × RS-Ratio / EMA10(RS-Ratio) (trend acceleration), filtering daily noise while preserving clockwise rotation. "
            "2) Composite Crowding (0–100) averages the 3-year rolling percentile of 5-day turnover share within the market pool and 60-day relative-strength deviation (minimum 252 trading sessions). "
            "3) CN net flows combine official SSE/SZSE daily ETF share disclosures with close quotes. "
            "4) Objective structural telemetry only — not investment advice or buy/sell recommendations."
        ),
        "api_link_label": "JSON API (sectors_latest.json)",
    },
}


def load(silver_dir: Path | None = None) -> dict[str, Any] | None:
    base = silver_dir if silver_dir is not None else config.settings.silver_dir
    path = Path(base) / "sectors" / DISPLAY_FILENAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("markets") else None
    except (OSError, ValueError):
        return None
