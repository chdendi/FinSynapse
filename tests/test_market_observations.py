from datetime import UTC, date, datetime

import pandas as pd
import pytest

from finsynapse.providers import market_observations as observations
from finsynapse.transform.health_check import check


def test_financing_matches_exchange_dates_and_converts_units(monkeypatch):
    days = [date(2026, 11, day) for day in (23, 24, 25, 26, 27, 30)]
    monkeypatch.setattr(
        observations,
        "_json",
        lambda *_: {
            "result": [
                {"opDate": day.strftime("%Y%m%d"), "rzye": i * 100_000_000, "rzrqjyzl": (i + 2) * 100_000_000}
                for i, day in enumerate(days, 1)
            ]
        },
    )
    monkeypatch.setattr(observations, "_sz_rows", lambda *_: [{"jrrzye": "10.00", "jrrzrjye": "11.00"}])
    monkeypatch.setattr(observations, "_float_cap", lambda _, day: 400 if day == days[-1] else 0)
    rows = {(r["date"], r["indicator"]): r["value"] for r in observations._financing(None, days[-1])}
    assert rows[(days[-1], "cn_financing_balance")] == 16
    assert rows[(days[-1], "cn_margin_balance")] == 19
    assert rows[(days[-1], "cn_financing_change_5d")] == 5
    assert rows[(days[-1], "cn_financing_to_float_pct")] == 4


def test_cfets_shibor_uses_dated_one_week_fixings(monkeypatch):
    monkeypatch.setattr(
        observations,
        "_json",
        lambda *_: {
            "head": {"rep_code": "200"},
            "records": [
                {"showDateCN": "2026-12-02", "ON": "1.26", "1W": "1.285"},
                {"showDateCN": "2026-12-01", "ON": "1.27", "1W": "--"},
            ],
        },
    )
    rows = observations._shibor(None, date(2026, 12, 2))
    assert [(row["date"], row["indicator"], row["value"]) for row in rows] == [
        (date(2026, 12, 2), "cn_dr007", 1.285),
    ]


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
    class ReleaseClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 2, 3, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(observations, "datetime", ReleaseClock)
    snapshots = {
        "2026-11-07": [1000, 1060, 1200],
        "2026-11-06": [1000, 1060, 1225],
        "2026-10-02": [1000, 1029],
    }

    def response(_, url, params):
        if url.endswith("/vintagedates"):
            assert params["realtime_end"] == "2026-12-01"
            return {"vintage_dates": list(snapshots) if params["series_id"] == "PAYEMS" else []}
        values = snapshots[params["realtime_start"]]
        return {
            "observations": [
                {"date": f"2026-{month:02}-01", "value": str(value)} for month, value in enumerate(values, 8)
            ]
        }

    monkeypatch.setattr(observations, "_json", response)
    rows = observations._released(None, date(2026, 12, 2), "test")
    assert {row["date"] for row in rows} == {date(2026, 11, 6)}
    assert {row["indicator"]: row["value"] for row in rows} == {
        "us_payroll_first_print": 165,
        "us_payroll_prior_revision": 31,
    }


def test_financing_falls_back_without_advancing_observation_dates(tmp_data_dir, monkeypatch):
    class CloseClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 1, 22, tzinfo=tz)

    monkeypatch.setattr(observations, "datetime", CloseClock)
    monkeypatch.setattr(observations.MarketObservationsProvider, "fetch", lambda *_: pd.DataFrame())
    _, path = observations.run()
    data = pd.read_parquet(path)
    ratio = data[data["indicator"] == "cn_financing_to_float_pct"].iloc[-1]
    assert ratio["date"] == date(2026, 11, 30)
    assert ratio["value"] == pytest.approx(2.420135)
    assert (tmp_data_dir / "bronze/macro/market_observations/financing.csv").is_file()


def test_zero_revision_is_valid():
    data = pd.DataFrame([{"date": date(2026, 11, 10), "indicator": "us_cpi_prior_revision", "value": 0.0}])
    accepted, issues = check(data)
    assert len(accepted) == 1
    assert not any(issue.rule == "zero" for issue in issues)
