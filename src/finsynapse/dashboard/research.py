"""Display helpers and bilingual copy for the static /research radar page."""

from __future__ import annotations

from typing import Any

FILENAMES = {"zh": "research/index.html", "en": "research/en.html"}
NAV_HREFS = {"zh": "research/", "en": "research/en.html"}
SELF_HREFS = {"zh": "./", "en": "en.html"}
ALT_HREFS = {"zh": "en.html", "en": "./"}
HOME_HREFS = {"zh": "../index.html", "en": "../en.html"}
SECTORS_HREFS = {"zh": "../sectors/", "en": "../sectors/en.html"}
BRIEF_HREFS = {"zh": "../briefs.html", "en": "../briefs.en.html"}
ECONOMY_HREFS = {"zh": "../us-economy.html", "en": "../us-economy.en.html"}
GLOSSARY_HREFS = {"zh": "../glossary.html", "en": "../glossary.en.html"}

COPY: dict[str, dict[str, Any]] = {
    "zh": {
        "nav_title": "研报雷达",
        "navigation": "站点导航",
        "home": "市场总览",
        "sectors": "行业热点",
        "us_economy": "美国经济",
        "briefs": "简报归档",
        "glossary": "方法说明",
        "alt": "English",
        "alt_lang": "en",
        "title": "深度研报与重审雷达",
        "subtitle": "自动索引 research/ 目录下的个股与产业链研报（只读扫描，不改写原稿），追踪重审到期与覆盖缺口",
        "generated": "扫描日期",
        "stat_total": "全部研报",
        "stat_stocks": "个股研报",
        "stat_industry": "行业 / 产业链",
        "stat_overdue": "已过重审日",
        "stat_due_soon": "14日内待复核",
        "filter_all": "全部",
        "filter_stock": "个股",
        "filter_industry": "行业",
        "filter_overdue": "仅看已过期",
        "col_title": "报告标题",
        "col_kind": "类别",
        "col_scope": "市场 / 标的",
        "col_industry": "行业",
        "col_rating": "评级",
        "col_asof": "撰写日",
        "col_stale": "重审日 / 状态",
        "col_ver": "模板",
        "kind_stock": "个股",
        "kind_industry": "行业",
        "status_labels": {
            "overdue": "已过期",
            "due_soon": "即将到期",
            "fresh": "有效期内",
            "unscheduled": "未设重审日",
        },
        "empty": "暂未在 research/ 目录发现个股或行业研报。",
        "api_link_label": "JSON API (research_radar.json)",
    },
    "en": {
        "nav_title": "Research",
        "navigation": "Site navigation",
        "home": "Overview",
        "sectors": "Sectors",
        "us_economy": "US Economy",
        "briefs": "Briefs",
        "glossary": "Methodology",
        "alt": "中文",
        "alt_lang": "zh",
        "title": "Research & Review Radar",
        "subtitle": "Read-only index of stock and supply-chain reports under research/, tracking thesis staleness and review deadlines",
        "generated": "Scanned on",
        "stat_total": "Total Reports",
        "stat_stocks": "Company Reports",
        "stat_industry": "Industry / Chain",
        "stat_overdue": "Review Overdue",
        "stat_due_soon": "Due in 14d",
        "filter_all": "All",
        "filter_stock": "Stocks",
        "filter_industry": "Industry",
        "filter_overdue": "Overdue only",
        "col_title": "Report Title",
        "col_kind": "Type",
        "col_scope": "Markets / Tickers",
        "col_industry": "Industry",
        "col_rating": "Rating",
        "col_asof": "As Of",
        "col_stale": "Review / Status",
        "col_ver": "Template",
        "kind_stock": "Stock",
        "kind_industry": "Industry",
        "status_labels": {
            "overdue": "Overdue",
            "due_soon": "Due soon",
            "fresh": "Fresh",
            "unscheduled": "Unscheduled",
        },
        "empty": "No stock or industry reports found under research/.",
        "api_link_label": "JSON API (research_radar.json)",
    },
}
