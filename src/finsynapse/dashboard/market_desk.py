"""T+1 views for the static homepage."""

from __future__ import annotations

import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

import exchange_calendars
import pandas as pd

from finsynapse.dashboard.i18n import t
from finsynapse.providers.cn_etf import SAMPLE

MARKET_CALENDARS = {"cn": "XSHG", "hk": "XHKG", "us": "XNYS"}
SIGNAL_LOOKBACK = timedelta(days=7)
logger = logging.getLogger(__name__)


def closing_sessions(generated_utc: str, cn_observations: pd.Series | None = None) -> dict[str, str | None]:
    """Last closed session per exchange whose session date precedes the Beijing edition date."""
    generated = pd.Timestamp(generated_utc)
    end = generated.tz_convert(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=1)
    sessions = {}
    for market, exchange in MARKET_CALENDARS.items():
        try:
            calendar = exchange_calendars.get_calendar(exchange, start=end - timedelta(days=30), end=end)
        except ValueError as exc:
            # Holiday files have finite coverage. Keep the page available without
            # declaring a reading current when the exchange date cannot be verified.
            logger.warning("Cannot determine T+1 session for %s: %s", market, exc)
            sessions[market] = None
            if market == "cn" and cn_observations is not None:
                # A recorded index close can confirm a weekday outside the
                # holiday file. An older quote alone cannot confirm a holiday.
                weekday = end - timedelta(days=max(0, end.weekday() - 4))
                if pd.to_datetime(cn_observations).eq(pd.Timestamp(weekday)).any():
                    sessions[market] = weekday.isoformat()
            continue
        closed = calendar.closes.loc[calendar.closes <= generated]
        sessions[market] = closed.index[-1].date().isoformat() if not closed.empty else None
    return sessions


def temperature_for_sessions(
    temperature: pd.DataFrame, sessions: dict[str, str | None], report_day: pd.Timestamp
) -> pd.DataFrame:
    dates = pd.to_datetime(temperature["date"])
    targets = pd.to_datetime(temperature["market"].map(sessions))
    return temperature.loc[dates <= targets.fillna(report_day - pd.Timedelta(days=1))]


def build_view(
    cards: list[dict],
    etf_snapshot: dict,
    sessions: dict[str, str | None],
    lang: str,
    hk_signal: dict | None = None,
) -> dict:
    rows = []
    quotes = etf_snapshot.get("quotes", {})
    for card in cards:
        market = card["market"]
        market_date = card.get("asof")
        target = sessions[market]
        current = target is not None and market_date == target
        overall = card.get("overall") if current else None
        name = t(f"desk_market_{market}", lang)
        status = "desk_calendar_pending" if target is None else "desk_pending"
        if overall is not None:
            status = card["zone_key"]
        parts = [p["value"] for p in card.get("sub_temps", [])] if current else []
        row = {
            "code": market,
            "name": name,
            "asof": market_date,
            "target": target,
            "status": status,
            "overall": overall,
            "weekly": card.get("change_1w") if overall is not None else None,
            "parts": parts or [None, None, None],
            "anchor": f"market-{market}",
            "note_anchor": f"market-{market}",
            "note_title": t("desk_market_detail", lang).format(market=name),
            "note": t(status, lang),
        }
        if overall is not None:
            row["note"] = t("desk_temp_reading", lang).format(overall=overall, zone=t(status, lang))
        if market == "hk" and hk_signal:
            row["note_anchor"] = f"signal-hsi_southbound-{hk_signal['date']}"
            row["note_title"] = t("desk_hk_divergence", lang)
            row["note"] = t("desk_hk_divergence_detail", lang).format(
                date=hk_signal["date"], index=hk_signal["a_change_pct"], flows=hk_signal["b_change_pct"]
            )

        if market == "cn" and target and quotes.get("date") == target:
            changes = [quotes["rows"].get(code, {}).get("change_pct") for code in SAMPLE]
            known = [change for change in changes if change is not None]
            if known:
                row["note_anchor"] = "cn-etf"
                row["note_title"] = t("section_cn_etf", lang)
                row["note"] = t("desk_etf_down", lang).format(
                    date=target, down=sum(change < 0 for change in known), covered=len(known), total=len(SAMPLE)
                )
        rows.append(row)
    return {"rows": rows}
