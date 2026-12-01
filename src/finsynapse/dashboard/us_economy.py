"""Display helpers shared by the static and local economy pages."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from finsynapse import config

FILENAMES = {"zh": "us-economy.html", "en": "us-economy.en.html"}
COPY = {
    "zh": {
        "navigation": "站点导航",
        "title": "美国经济",
        "home": "市场总览",
        "alt": "English",
        "alt_lang": "en",
        "observed": "各项日期为观察期",
        "retrieved": "采集于",
        "stale": "更新滞后",
        "history": "历史走势",
        "metric": "指标",
        "unavailable": "无可用数据",
        "loading": "正在加载趋势图",
        "chart_unavailable": "趋势图加载失败，可通过指标链接查看 FRED 历史数据。",
        "chart_js": "图表需要 JavaScript。",
        "empty": "美国经济数据暂未生成。",
    },
    "en": {
        "navigation": "Site navigation",
        "title": "US economy",
        "home": "Market overview",
        "alt": "中文",
        "alt_lang": "zh",
        "observed": "Dates show observation periods",
        "retrieved": "Retrieved",
        "stale": "Update delayed",
        "history": "Historical trends",
        "metric": "Indicator",
        "unavailable": "No data available",
        "loading": "Loading the trend chart",
        "chart_unavailable": "The chart could not load. Open the series link to see the history on FRED.",
        "chart_js": "The chart requires JavaScript.",
        "empty": "The US economy dataset has not been built yet.",
    },
}


def load(private: bool = False) -> dict | None:
    path: Path
    if private:
        path = config.settings.data_dir / "equibles_private" / "us_economy" / "display.json"
    else:
        path = config.settings.silver_dir / "us_economy" / "display.json"
    return json.loads(path.read_text()) if path.is_file() else None


def format_period(value: str, frequency: str) -> str:
    period = date.fromisoformat(value)
    if frequency == "Q":
        return f"{period.year} Q{(period.month - 1) // 3 + 1}"
    if frequency == "M":
        return f"{period:%Y-%m}"
    return value
