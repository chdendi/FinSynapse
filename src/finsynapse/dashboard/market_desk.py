"""Daily summary and comparison rows for the static homepage."""

from __future__ import annotations

from datetime import date, timedelta

from finsynapse.dashboard.i18n import t
from finsynapse.providers.cn_etf import SAMPLE

# Allow for differing trading calendars while excluding significantly older
# market rows from the summary. Historical values stay visible in the details.
SUMMARY_WINDOW = timedelta(days=7)


def _etf_note(snapshot: dict, cutoff: str, lang: str) -> str | None:
    quotes = snapshot.get("quotes", {})
    if not (asof := quotes.get("date")) or asof < cutoff:
        return None
    rows = quotes.get("rows", {})
    changes = [rows.get(code, {}).get("change_pct") for code in SAMPLE]
    known = [change for change in changes if change is not None]
    if not known:
        return None
    return t("desk_etf_down", lang).format(
        date=asof, down=sum(change < 0 for change in known), covered=len(known), total=len(SAMPLE)
    )


def build_view(cards: list[dict], etf_snapshot: dict, asof: str, lang: str, hk_signal: dict | None = None) -> dict:
    cutoff = (date.fromisoformat(asof) - SUMMARY_WINDOW).isoformat()
    rows = []
    for card in cards:
        market = card["market"]
        market_date = card.get("asof")
        stale = market_date is not None and market_date < cutoff
        current = market_date is not None and not stale
        name = t(f"desk_market_{market}", lang)
        parts = card.get("sub_temps", [])
        valuation = next((p["value"] for p in parts if p["key"] == "valuation"), None)
        rows.append(
            {
                "code": market,
                "name": name,
                "asof": market_date,
                "status": (
                    "desk_pending" if stale else "desk_unavailable" if card.get("overall") is None else card["zone_key"]
                ),
                "overall": card.get("overall") if current else None,
                "weekly": card.get("change_1w") if current and card.get("overall") is not None else None,
                "valuation": valuation if current else None,
                "parts": [part["value"] if current else None for part in parts] or [None, None, None],
                "anchor": f"market-{market}",
            }
        )

    changes = [row for row in rows if row["weekly"] is not None and abs(row["weekly"]) >= 0.5]
    mover = max(changes, key=lambda row: abs(row["weekly"]), default=None)
    headline = []
    if mover:
        key = "desk_warmer" if mover["weekly"] > 0 else "desk_cooler"
        headline.append(t(key, lang).format(market=mover["name"], change=abs(mover["weekly"])))
    hot = [row for row in rows if row["valuation"] is not None and row["valuation"] >= 90 and row is not mover]
    if high_valuation := max(hot, key=lambda row: row["valuation"], default=None):
        headline.append(t("desk_valuation_high", lang).format(market=high_valuation["name"]))

    etf_note = _etf_note(etf_snapshot, cutoff, lang)
    for row in rows:
        name = row["name"]
        row["note_anchor"] = row["anchor"]
        row["note_title"] = t("desk_market_detail", lang).format(market=name)
        row["note"] = (
            t("desk_temp_reading", lang).format(overall=row["overall"], zone=t(row["status"], lang))
            if row["overall"] is not None
            else t(row["status"], lang)
        )
        if row["code"] == "hk" and hk_signal:
            row["note_anchor"] = f"signal-hsi_southbound-{hk_signal['date']}"
            row["note_title"] = t("desk_hk_divergence", lang)
            row["note"] = t("desk_hk_divergence_detail", lang).format(
                date=hk_signal["date"], index=hk_signal["a_change_pct"], flows=hk_signal["b_change_pct"]
            )
        elif row["code"] == "cn" and etf_note:
            row["note_anchor"] = "cn-etf"
            row["note_title"] = t("section_cn_etf", lang)
            row["note"] = etf_note
        elif row["valuation"] is not None and row["valuation"] >= 90:
            row["note_title"] = t("desk_valuation_high", lang).format(market=name)
            row["note"] = t("desk_valuation_reading", lang).format(value=row["valuation"])

    # Show the headline market first, followed by other current readings and
    # then markets whose overall temperature is unavailable.
    rows.sort(key=lambda row: (row is not mover, row["overall"] is None))
    return {"headline": headline or [t("desk_overview", lang)], "rows": rows}
