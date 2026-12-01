from datetime import date

import pytest

from finsynapse.providers import market_observations as observations


def test_financing_matches_exchange_dates_and_converts_units(monkeypatch):
    days = [date(2026, 11, day) for day in (23, 24, 25, 26, 27, 30)]
    monkeypatch.setattr(
        observations,
        "_json",
        lambda *_: {
            "result": [{"opDate": day.strftime("%Y%m%d"), "rzye": i * 100_000_000} for i, day in enumerate(days, 1)]
        },
    )
    monkeypatch.setattr(observations, "_sz_rows", lambda *_: [{"jrrzye": "10.00"}])
    monkeypatch.setattr(observations, "_float_cap", lambda _, day: 400 if day == days[-1] else 0)
    rows = {(r["date"], r["indicator"]): r["value"] for r in observations._financing(None, days[-1])}
    assert rows[(days[-1], "cn_financing_balance")] == 16
    assert rows[(days[-1], "cn_financing_change_5d")] == 5
    assert rows[(days[-1], "cn_financing_to_float_pct")] == 4


def test_bls_changes_skip_missing_reference_month(monkeypatch):
    def response(_, url, __):
        return {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    {
                        "seriesID": url.rsplit("/", 1)[1],
                        "data": [
                            {"year": "2026", "period": month, "value": value}
                            for month, value in (("M01", "100"), ("M02", "-"), ("M03", "101"), ("M04", "101.4"))
                        ],
                    }
                ]
            },
        }

    monkeypatch.setattr(observations, "_json", response)
    rows = observations._bls(None, date(2026, 6, 1))
    assert {r["date"] for r in rows} == {date(2026, 4, 1)}
    assert [r["value"] for r in rows] == pytest.approx([0.4, 0.4])


def test_release_uses_earliest_vintage_and_compares_prior_to_previous_vintage(monkeypatch):
    snapshots = {
        "2026-11-07": [1000, 1060, 1200],
        "2026-11-06": [1000, 1060, 1225],
        "2026-10-02": [1000, 1029],
    }

    def response(_, url, params):
        if url.endswith("/vintagedates"):
            return {"vintage_dates": list(snapshots) if params["series_id"] == "PAYEMS" else []}
        values = snapshots[params["realtime_start"]]
        return {
            "observations": [
                {"date": f"2026-{month:02}-01", "value": str(value)} for month, value in enumerate(values, 8)
            ]
        }

    monkeypatch.setattr(observations, "_json", response)
    rows = observations._released(None, date(2026, 12, 1), "test")
    assert {row["date"] for row in rows} == {date(2026, 11, 6)}
    assert {row["indicator"]: row["value"] for row in rows} == {
        "us_payroll_first_print": 165,
        "us_payroll_prior_revision": 31,
    }
