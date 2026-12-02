from __future__ import annotations

import pandas as pd

from finsynapse.dashboard.data import MARKETS
from finsynapse.dashboard.i18n import (
    divergence_plain,
    pair_plain_name,
    t,
    translate_div,
)

# Map of market code -> display metadata used by the redesigned card UI.
# Colours mirror the chart palette (charts.py) so a card and its embedded
# Plotly figures share one visual identity.
MARKET_META = {
    "cn": {"label": "🇨🇳 CN", "name_zh": "中国 A 股", "name_en": "China A-share", "accent": "navy"},
    "hk": {"label": "🇭🇰 HK", "name_zh": "香港", "name_en": "Hong Kong", "accent": "gold"},
    "us": {"label": "🇺🇸 US", "name_zh": "美国", "name_en": "United States", "accent": "coral"},
}


# Strength -> (risk bucket key, star count, accent token). Buckets calibrated
# against the empirical spread of strengths we see in silver: most days
# everything is < 0.01; > 0.5 is genuinely rare.
def _risk_bucket(strength: float) -> tuple[str, int, str]:
    if strength >= 0.5:
        return "risk_high", 4, "coral"
    if strength >= 0.1:
        return "risk_med", 3, "gold"
    if strength >= 0.01:
        return "risk_low", 2, "navy"
    return "risk_weak", 1, "navy"


def _zone_token(value: float | None) -> tuple[str, str]:
    """(zone_key, accent) for a 0-100 temperature."""
    if value is None or pd.isna(value):
        return "zone_mid", "gold"
    if value >= 70:
        return "zone_hot", "coral"
    if value < 30:
        return "zone_cold", "navy"
    return "zone_mid", "gold"


def _market_history_stats(temperature: pd.DataFrame) -> dict[str, dict]:
    """Compute per-market historical extrema and today's own-history rank."""
    if temperature.empty:
        return {}
    df = temperature.copy()
    df["date"] = pd.to_datetime(df["date"])
    out: dict[str, dict] = {}
    for market in MARKETS:
        sub = df[df["market"] == market].dropna(subset=["overall"]).sort_values("date")
        if sub.empty:
            continue
        today_row = sub.iloc[-1]
        today_temp = float(today_row["overall"])
        # Inclusive rank (<=) so today's value itself counts.
        today_pct = float((sub["overall"] <= today_temp).mean() * 100.0)
        idx_hot = sub["overall"].idxmax()
        idx_cold = sub["overall"].idxmin()
        out[market] = {
            "today_pct": today_pct,
            "today_date": today_row["date"].date(),
            "today_temp": today_temp,
            "hot_date": sub.loc[idx_hot, "date"].date(),
            "hot_temp": float(sub.loc[idx_hot, "overall"]),
            "cold_date": sub.loc[idx_cold, "date"].date(),
            "cold_temp": float(sub.loc[idx_cold, "overall"]),
        }
    return out


def _build_market_cards(
    latest: dict,
    data_quality: dict,
    lang: str,
    history_stats: dict[str, dict] | None = None,
    complete_dates: dict[str, str | None] | None = None,
) -> list[dict]:
    """Compose the per-market hero cards for the static dashboard."""
    history_stats = history_stats or {}
    complete_dates = complete_dates or {}
    cards = []
    for market in MARKETS:
        meta = MARKET_META[market]
        if market not in latest:
            cards.append({"market": market, "meta": meta, "missing": True})
            continue
        row = latest[market]
        overall = row.get("overall")
        zone_key, accent = _zone_token(overall)
        change_1w = row.get("overall_change_1w")
        sub_temps = []
        for sub_key in ("valuation", "sentiment", "liquidity"):
            v = row.get(sub_key)
            sub_temps.append(
                {
                    "key": sub_key,
                    "label": t(sub_key, lang),
                    "plain": t(f"{sub_key}_plain", lang),
                    "value": None if (v is None or pd.isna(v)) else float(v),
                    "contribution": (
                        None
                        if pd.isna(row.get(f"{sub_key}_contribution_1w"))
                        else float(row.get(f"{sub_key}_contribution_1w"))
                    ),
                }
            )
        hist = history_stats.get(market)
        history_widget = None
        if hist is not None:
            pct_int = round(hist["today_pct"])
            history_widget = {
                "pct": pct_int,
                "hover": t("card_history_pct_hover", lang).format(pct=pct_int),
                "extremes_hint": t("card_history_extremes_hint", lang).format(
                    hot_temp=hist["hot_temp"], cold_temp=hist["cold_temp"]
                ),
            }
        completeness = row.get("subtemp_completeness")
        cards.append(
            {
                "market": market,
                "meta": meta,
                "missing": False,
                "asof": pd.to_datetime(row["date"]).date().isoformat(),
                "overall": float(overall) if overall is not None and not pd.isna(overall) else None,
                "overall_int": round(overall) if overall is not None and not pd.isna(overall) else None,
                "change_1w": None if (change_1w is None or pd.isna(change_1w)) else float(change_1w),
                "zone_label": t(f"{zone_key}_label", lang),
                "zone_key": zone_key,
                "accent": accent,
                "sub_temps": sub_temps,
                "data_quality": data_quality.get(market, "ok"),
                "history": history_widget,
                "latest_complete_date": complete_dates.get(market),
                "subtemp_completeness": int(completeness)
                if completeness is not None and not pd.isna(completeness)
                else None,
            }
        )
    return cards


def _build_divergence_cards(div_df: pd.DataFrame, lang: str, limit: int = 6) -> list[dict]:
    """Build user-facing cards for active divergence signals."""
    if div_df.empty:
        return []
    df = div_df[div_df["is_divergent"]].copy()
    if df.empty:
        return []
    df["date"] = pd.to_datetime(df["date"])
    cutoff = df["date"].max() - pd.Timedelta(days=90)
    df = df[df["date"] >= cutoff].sort_values("strength", ascending=False)
    # De-duplicate by pair: keep the strongest occurrence of each pair so the
    # user sees breadth instead of one pair filling the page after repeated spikes.
    df = df.drop_duplicates(subset="pair_name", keep="first").head(limit)

    cards = []
    for _, d in df.iterrows():
        pair = d["pair_name"]
        strength = float(d["strength"])
        bucket_key, stars, accent = _risk_bucket(strength)
        cards.append(
            {
                "date": d["date"].date().isoformat(),
                "pair_code": pair,
                "pair_plain": pair_plain_name(pair, lang),
                "headline": translate_div(d["description"], lang),
                "plain_explanation": divergence_plain(d["description"], lang),
                "strength": strength,
                "stars": stars,
                "stars_empty": 4 - stars,
                "risk_label": t(bucket_key, lang),
                "accent": accent,
                "a_change_pct": float(d["a_change"]) * 100,
                "b_change_pct": float(d["b_change"]) * 100,
            }
        )
    return cards


def _recent_hk_divergence(divergence: pd.DataFrame, cutoff: pd.Timestamp, asof: pd.Timestamp, lang: str) -> dict | None:
    """Find a recent signal even when a stronger one from the 90-day window exists."""
    if divergence.empty:
        return None
    recent = divergence.loc[
        divergence["pair_name"].eq("hsi_southbound") & pd.to_datetime(divergence["date"]).between(cutoff, asof)
    ]
    cards = _build_divergence_cards(recent, lang, limit=1)
    return cards[0] if cards else None
