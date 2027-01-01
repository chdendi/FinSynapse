"""Display model for the ETF section in both dashboards."""

from __future__ import annotations

from finsynapse.dashboard.i18n import t
from finsynapse.providers.cn_etf import SAMPLE

COLUMNS = (
    ("change_pct", "etf_return", "%", True),
    ("turnover_yi", "etf_turnover", "", False),
    ("turnover_multiple", "etf_turnover_ratio", "×", False),
    ("shares_yi", "etf_shares", "", False),
    ("share_change_yi", "etf_share_change", "", True),
    ("net_flow_yi", "etf_net_flow", "", True),
)


def _cell(value: float | None, suffix: str = "", signed: bool = False) -> dict:
    if value is None:
        return {"text": "—", "sign": 0}
    rounded = round(value, 2) or 0.0
    sign = (1 if rounded > 0 else -1 if rounded < 0 else 0) if signed else 0
    prefix = "+" if sign > 0 else ""
    return {"text": f"{prefix}{rounded:,.2f}{suffix}", "sign": sign}


def _summary(section: dict, field: str, label: str, date_label: str, lang: str, *, signed: bool = False) -> dict:
    rows = section.get("rows", {})
    values = [rows.get(code, {}).get(field) for code in SAMPLE]
    total = sum(values) if all(value is not None for value in values) else None
    as_of = section.get("date", "—")
    return {
        **_cell(total, signed=signed),
        "label": t(label, lang),
        "status": f"{t(date_label, lang)} {as_of} · {len(rows)}/{len(SAMPLE)}",
    }


def build_view(snapshot: dict, lang: str) -> dict | None:
    if not snapshot:
        return None
    quotes = snapshot.get("quotes", {})
    flows = snapshot.get("flows", {})
    groups: dict[str, list[dict]] = {}
    for code, (index, group) in SAMPLE.items():
        values = quotes.get("rows", {}).get(code, {}) | flows.get("rows", {}).get(code, {})
        row = {
            "code": code,
            "index": t(f"etf_index_{index}", lang),
            "values": [_cell(values.get(field), suffix, signed) for field, _, suffix, signed in COLUMNS],
        }
        groups.setdefault(t(f"etf_group_{group}", lang), []).append(row)

    summary = [
        _summary(quotes, "turnover_yi", "etf_sample_turnover", "etf_close_date", lang),
        _summary(flows, "net_flow_yi", "etf_sample_flow", "etf_share_date", lang, signed=True),
    ]
    for key, item in zip(("quotes", "flows"), summary, strict=True):
        if day := snapshot.get("stale", {}).get(key):
            item["status"] = t("etf_stale", lang).format(date=day)
    return {
        "groups": groups,
        "headings": [t(label, lang) for _, label, _, _ in COLUMNS],
        "summary": summary,
    }
