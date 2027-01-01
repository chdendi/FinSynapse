from __future__ import annotations

import gzip
import json
from pathlib import Path

import pandas as pd
import pytest
from bs4 import BeautifulSoup

from finsynapse.dashboard.api import API_SCHEMA_VERSION, _safe_float, build_manifest, write_all
from finsynapse.dashboard.data import DashboardData


@pytest.fixture(autouse=True)
def edition_clock(monkeypatch):
    monkeypatch.setenv("FINSYNAPSE_EDITION_UTC", "2026-05-01T00:30:00Z")


def _empty_dashboard_data(tmp_path: Path) -> DashboardData:
    return DashboardData(
        temperature=pd.DataFrame(),
        macro=pd.DataFrame(),
        percentile=pd.DataFrame(),
        divergence=pd.DataFrame(),
        health=pd.DataFrame(),
        silver_dir=tmp_path,
    )


def _sample_dashboard_data(tmp_path: Path) -> DashboardData:
    temp = pd.DataFrame(
        [
            {
                "date": "2026-04-30",
                "market": "us",
                "overall": 75.2,
                "valuation": 80.0,
                "sentiment": 70.0,
                "liquidity": 65.0,
                "overall_change_1w": 1.2,
                "valuation_contribution_1w": 0.4,
                "sentiment_contribution_1w": 0.5,
                "liquidity_contribution_1w": 0.3,
                "subtemp_completeness": 3,
                "conf_ok": 1,
                "is_complete": True,
                "data_quality": "ok",
            },
            {
                "date": "2026-04-30",
                "market": "cn",
                "overall": 55.0,
                "valuation": 60.0,
                "sentiment": 50.0,
                "liquidity": 55.0,
                "overall_change_1w": -0.5,
                "valuation_contribution_1w": -0.2,
                "sentiment_contribution_1w": -0.1,
                "liquidity_contribution_1w": -0.2,
                "subtemp_completeness": 3,
                "conf_ok": 0,
                "is_complete": True,
                "data_quality": "ok",
            },
        ]
    )
    pct = pd.DataFrame(
        [
            {"date": "2026-04-30", "indicator": "vix", "value": 18.5, "pct_5y": 45.0, "pct_10y": 50.0},
            {"date": "2026-04-30", "indicator": "us_pe_ttm", "value": 28.0, "pct_5y": 80.0, "pct_10y": 85.0},
            {"date": "2026-04-29", "indicator": "cn_m2_yoy", "value": 8.1, "pct_5y": 35.0, "pct_10y": 40.0},
        ]
    )
    macro = pd.DataFrame(
        [
            {"date": "2026-04-30", "indicator": "vix", "value": 18.5, "source": "yfinance"},
            {"date": "2026-04-30", "indicator": "us_pe_ttm", "value": 28.0, "source": "multpl"},
            {"date": "2026-04-29", "indicator": "cn_m2_yoy", "value": 8.1, "source": "akshare"},
        ]
    )
    div = pd.DataFrame(
        [
            {
                "date": "2026-04-30",
                "pair_name": "sp500_vix",
                "is_divergent": True,
                "strength": 0.55,
                "description": "SP\u2191+VIX\u2191 divergence",
                "a_change": 0.02,
                "b_change": 0.10,
            }
        ]
    )
    return DashboardData(
        temperature=temp,
        macro=macro,
        percentile=pct,
        divergence=div,
        health=pd.DataFrame(),
        silver_dir=tmp_path,
    )


def test_manifest_lists_endpoints_and_schema():
    manifest = build_manifest(
        asof="2026-04-30",
        endpoints=["temperature_latest.json", "indicators_latest.json"],
        generated_at_utc="2026-04-30T22:00:00Z",
        market_asof={"cn": "2026-04-29", "us": "2026-04-30"},
        latest_complete_date={"cn": "2026-04-29", "us": "2026-04-30"},
        raw_temperature_asof="2026-04-30",
    )
    assert API_SCHEMA_VERSION == "2.1.0"
    assert manifest["schema_version"] == API_SCHEMA_VERSION
    assert manifest["asof"] == "2026-04-30"
    assert manifest["generated_at_utc"] == "2026-04-30T22:00:00Z"
    assert manifest["market_asof"]["cn"] == "2026-04-29"
    assert manifest["latest_complete_date"]["us"] == "2026-04-30"
    assert manifest["raw_temperature_asof"] == "2026-04-30"
    assert "temperature_latest.json" in manifest["endpoints"]
    assert manifest["endpoints"]["temperature_latest.json"]["description"]


def test_temperature_latest_payload_structure(tmp_path: Path):
    data = _sample_dashboard_data(tmp_path)
    paths = write_all(data, tmp_path / "dist")
    payload_path = tmp_path / "dist" / "api" / "temperature_latest.json"
    assert payload_path in paths
    payload = json.loads(payload_path.read_text())
    assert payload["asof"] == "2026-04-30"
    assert payload["market_asof"] == {"cn": "2026-04-30", "hk": None, "us": "2026-04-30"}
    assert payload["latest_complete_date"] == {"cn": "2026-04-30", "hk": None, "us": "2026-04-30"}
    assert payload["raw_temperature_asof"] == "2026-04-30"
    assert payload["schema_version"]
    assert "us" in payload["markets"]
    us = payload["markets"]["us"]
    assert us["overall"] == 75.2
    assert us["sub_temperatures"]["valuation"] == 80.0
    assert us["change_1w"]["overall"] == 1.2
    assert us["change_1w"]["attribution"]["valuation"] == 0.4
    assert us["data_quality"] == "ok"
    assert us["subtemp_completeness"] == 3
    assert us["conf_ok"] == 1
    assert us["is_complete"] is True
    assert payload["markets"]["cn"]["conf_ok"] == 0


def test_temperature_latest_handles_empty_data(tmp_path: Path):
    data = _empty_dashboard_data(tmp_path)
    paths = write_all(data, tmp_path / "dist")
    assert paths == []


def test_indicators_latest_payload(tmp_path: Path):
    data = _sample_dashboard_data(tmp_path)
    write_all(data, tmp_path / "dist")
    payload = json.loads((tmp_path / "dist" / "api" / "indicators_latest.json").read_text())
    assert payload["asof"] == "2026-04-30"
    assert payload["raw_percentile_asof"] == "2026-04-30"
    by_name = {item["indicator"]: item for item in payload["indicators"]}
    assert "vix" in by_name
    assert by_name["vix"]["value"] == 18.5
    assert by_name["vix"]["percentile_5y"] == 45.0
    assert by_name["vix"]["percentile_10y"] == 50.0
    assert by_name["vix"]["last_seen"] == "2026-04-30"
    assert by_name["vix"]["days_stale"] == 0
    assert by_name["vix"]["source"] == "yfinance"
    assert by_name["cn_m2_yoy"]["last_seen"] == "2026-04-29"
    assert by_name["cn_m2_yoy"]["days_stale"] == 1
    assert by_name["cn_m2_yoy"]["source"] == "akshare"


def test_indicator_staleness_uses_last_valid_observation_and_its_source(tmp_path: Path):
    data = _sample_dashboard_data(tmp_path)
    data.percentile.loc[len(data.percentile)] = ["2026-04-30", "cn_m2_yoy", float("nan"), None, None]
    data.macro.loc[len(data.macro)] = ["2026-04-30", "cn_m2_yoy", float("nan"), "other_source"]
    write_all(data, tmp_path / "dist")
    payload = json.loads((tmp_path / "dist" / "api" / "indicators_latest.json").read_text())
    m2 = next(row for row in payload["indicators"] if row["indicator"] == "cn_m2_yoy")
    assert (m2["value"], m2["last_seen"], m2["days_stale"], m2["source"]) == (8.1, "2026-04-29", 1, "akshare")


def test_forward_filled_percentile_does_not_advance_source_date(tmp_path: Path):
    data = _sample_dashboard_data(tmp_path)
    data.percentile.loc[len(data.percentile)] = ["2026-04-30", "cn_m2_yoy", 8.1, 36.0, 41.0]
    write_all(data, tmp_path / "dist")
    payload = json.loads((tmp_path / "dist" / "api" / "indicators_latest.json").read_text())
    m2 = next(row for row in payload["indicators"] if row["indicator"] == "cn_m2_yoy")
    assert (m2["last_seen"], m2["days_stale"], m2["percentile_10y"], m2["source"]) == ("2026-04-29", 1, 40.0, "akshare")


def test_divergence_latest_payload(tmp_path: Path):
    data = _sample_dashboard_data(tmp_path)
    write_all(data, tmp_path / "dist")
    payload = json.loads((tmp_path / "dist" / "api" / "divergence_latest.json").read_text())
    assert payload["window_days"] == 90
    assert len(payload["signals"]) == 1
    sig = payload["signals"][0]
    assert sig["pair"] == "sp500_vix"
    assert sig["strength"] == 0.55
    assert sig["a_change_pct"] == 2.0
    assert sig["b_change_pct"] == 10.0


def test_temperature_history_is_gzipped_and_per_market(tmp_path: Path):
    data = _sample_dashboard_data(tmp_path)
    write_all(data, tmp_path / "dist")
    history_path = tmp_path / "dist" / "api" / "temperature_history.json.gz"
    assert history_path.exists()
    payload = json.loads(gzip.decompress(history_path.read_bytes()).decode("utf-8"))
    assert payload["schema_version"]
    assert "us" in payload["markets"]
    us_series = payload["markets"]["us"]
    assert us_series[0]["date"] == "2026-04-30"
    assert us_series[0]["overall"] == 75.2
    assert us_series[0]["valuation"] == 80.0


def test_safe_float_rejects_non_numeric_scalars():
    assert _safe_float("18.5") == 18.5
    assert _safe_float(None) is None
    with pytest.raises(TypeError):
        _safe_float({"value": 18.5})
    with pytest.raises(TypeError):
        _safe_float([18.5])
    with pytest.raises(TypeError):
        _safe_float("not-a-number")


def test_risk_bucket_boundaries():
    from finsynapse.dashboard import view_models

    assert view_models._risk_bucket(0.0099) == ("risk_weak", 1, "navy")
    assert view_models._risk_bucket(0.01) == ("risk_low", 2, "navy")
    assert view_models._risk_bucket(0.1) == ("risk_med", 3, "gold")
    assert view_models._risk_bucket(0.5) == ("risk_high", 4, "coral")


def test_t1_uses_exchange_holidays_and_excludes_unclosed_us_session():
    from finsynapse.dashboard.market_desk import closing_sessions

    assert closing_sessions("2026-10-05T02:00:00Z") == {
        "cn": "2026-09-30",
        "hk": "2026-10-02",
        "us": "2026-10-02",
    }
    assert closing_sessions("2026-10-02T16:30:00Z")["us"] == "2026-10-01"


def test_same_t1_dates_across_brief_dashboard_and_api(tmp_path, monkeypatch):
    from finsynapse.report import facts

    data = _sample_dashboard_data(tmp_path)
    rows = []
    for market in ("cn", "hk", "us"):
        for day in ("23", "24", "25", "26"):
            row = data.temperature.iloc[0].to_dict()
            row.update(date=f"2026-12-{day}", market=market, overall=float(day))
            if market == "cn" and day == "25":
                row.update(valuation=None, is_complete=False, subtemp_completeness=2)
            rows.append(row)
    data.temperature = pd.DataFrame(rows)
    data.divergence.loc[0, "date"] = "2026-12-25"
    monkeypatch.setattr(facts, "load", lambda: data)
    stamp = "2026-12-27T01:15:00Z"
    expected = {"cn": "2026-12-25", "hk": "2026-12-24", "us": "2026-12-24"}
    brief = facts.assemble_facts(stamp)
    assert {m: r["date"] for m, r in brief.markets.items()} == expected
    assert not brief.divergences
    assert brief.markets["cn"]["overall"] == 25
    assert data.for_publication(stamp).market_asof() == expected
    write_all(data, tmp_path, generated_at_utc=stamp)
    for path in ("temperature_latest.json", "manifest.json"):
        result = json.loads((tmp_path / "api" / path).read_text())
        assert result["market_asof"] == result["target_sessions"] == expected
        assert result["raw_temperature_asof"] == "2026-12-26"
    data.temperature = data.temperature[data.temperature.date != "2026-12-25"]
    assert data.for_publication(stamp).market_asof()["cn"] is None
    assert "cn" not in facts.assemble_facts(stamp).markets


def test_weekly_change_counts_exchange_sessions(tmp_path):
    data = _sample_dashboard_data(tmp_path)
    row = data.temperature.iloc[0].to_dict()
    data.temperature = pd.DataFrame(
        [{**row, "date": f"2026-12-{day}", "overall": float(day)} for day in (23, 24, 25, 26, 27, 28, 29, 30, 31)]
    )
    view = data.for_publication("2027-01-01T01:00:00Z")
    assert view.latest_per_market()["us"]["overall_change_1w"] == 8.0
    assert len(view.temperature) == 6
    assert len(data.temperature) == 9


def test_new_year_uses_verified_exchange_calendar():
    from finsynapse.dashboard.market_desk import closing_sessions

    assert closing_sessions("2027-01-04T01:00:00Z") == dict.fromkeys(("cn", "hk", "us"), "2026-12-31")
    assert closing_sessions("2027-01-05T01:00:00Z")["cn"] == "2027-01-04"


def test_t1_outside_calendar_requires_verified_close(monkeypatch):
    from finsynapse.dashboard import market_desk

    get_calendar = market_desk.exchange_calendars.get_calendar

    def calendar(exchange, **kwargs):
        if exchange == "XSHG":
            raise ValueError("Holiday file ends in 2026")
        return get_calendar(exchange, **kwargs)

    monkeypatch.setattr(market_desk.exchange_calendars, "get_calendar", calendar)
    generated = "2027-01-12T02:00:00Z"
    assert market_desk.closing_sessions(generated, pd.Series(["2027-01-08"]))["cn"] is None
    assert market_desk.closing_sessions(generated, pd.Series(["2027-01-11"]))["cn"] == "2027-01-11"


def test_render_static_writes_api_manifest(tmp_path: Path, monkeypatch):
    """Smoke test: the public render() path writes API files through render()."""
    from finsynapse.dashboard import render_static

    class FakeWeightsConfig:
        def __init__(self):
            self.sub_weights = {
                "cn": {"valuation": 0.65, "sentiment": 0.2, "liquidity": 0.15},
                "hk": {"valuation": 0.6, "sentiment": 0.25, "liquidity": 0.15},
                "us": {"valuation": 0.35, "sentiment": 0.45, "liquidity": 0.2},
            }
            self.indicator_weights = {
                "cn_valuation": {"csi300_pe_ttm": {"weight": 1.0, "direction": "+"}},
                "cn_sentiment": {"cn_a_turnover_5d": {"weight": 1.0, "direction": "+"}},
                "cn_liquidity": {"cn_m2_yoy": {"weight": 1.0, "direction": "+"}},
                "hk_valuation": {"hk_ewh_yield_ttm": {"weight": 1.0, "direction": "-"}},
                "hk_sentiment": {"cn_south_5d": {"weight": 1.0, "direction": "+"}},
                "hk_liquidity": {"hk_hibor_1m": {"weight": 1.0, "direction": "-"}},
                "us_valuation": {"us_pe_ttm": {"weight": 1.0, "direction": "+"}},
                "us_sentiment": {"vix": {"weight": 1.0, "direction": "-"}},
                "us_liquidity": {"dxy": {"weight": 1.0, "direction": "-"}},
            }

        @classmethod
        def load(cls):
            return cls()

    monkeypatch.setattr(render_static, "list_briefs", lambda: [])
    monkeypatch.setattr(render_static, "WeightsConfig", FakeWeightsConfig)
    monkeypatch.setattr(
        render_static,
        "_build_generated_at",
        lambda: {"utc": "2026-05-01T00:30:00Z", "bjt": "2026-05-01 08:30 BJT"},
    )

    data = _sample_dashboard_data(tmp_path)
    data.temperature.loc[data.temperature["market"] == "cn", "date"] = "2026-04-01"
    us_today = data.temperature.loc[data.temperature["market"] == "us"].iloc[0].copy()
    us_today["date"] = "2026-05-01"
    us_today["valuation"] = 99.0
    data.temperature = pd.concat([data.temperature, us_today.to_frame().T], ignore_index=True)
    for day, strength in (("2026-04-10", 2.0), ("2026-04-29", 1.0), ("2026-05-01", 3.0)):
        data.divergence.loc[len(data.divergence)] = [day, "hsi_southbound", True, strength, "", 0.02, -0.1]
    monkeypatch.setattr(
        render_static.etftrack,
        "load",
        lambda _: {
            "quotes": {"date": "2026-05-01", "rows": {"510300": {"change_pct": 1.0}}},
            "prior": {"quotes": {"date": "2026-04-30", "rows": {"510300": {"change_pct": -0.1}}}},
        },
    )
    out_dir = tmp_path / "dist"
    render_static.render(out_dir, data=data)

    assert (out_dir / "index.html").exists()
    assert (out_dir / "en.html").exists()
    for filename, headline, pending in (
        ("index.html", "T+1 盘面速览", "待更新"),
        ("en.html", "T+1 market overview", "Awaiting update"),
    ):
        page = BeautifulSoup((out_dir / filename).read_text(), "html.parser")
        assert page.h1.get_text(strip=True) == headline
        assert pending in page.select_one('.desk-ledger [data-market="cn"]').get_text()
        assert "2026-04-01" in page.select_one('.desk-ledger [data-market="cn"]').get_text()
        assert "55.0°" not in page.select_one('.desk-ledger [data-market="cn"]').get_text()
        assert pending in page.select_one('.desk-ledger [data-market="hk"]').get_text()
        assert "2026-04-30" in page.select_one('.desk-ledger [data-market="us"]').get_text()
        assert "2026-05-01" not in page.select_one('.desk-ledger [data-market="us"]').get_text()
        assert "80.0°" in page.select_one('.desk-dimensions [data-market="us"]').get_text()
        assert "99.0°" not in page.select_one('.desk-dimensions [data-market="us"]').get_text()
        assert "2026-04-30" in page.select_one('.desk-note[href="#cn-etf"]').get_text()
        assert not page.select_one("#cross_market_radar")
        assert len(page.select('.desk-dimensions [data-market="cn"] td')) == 3
        assert "1/6" in page.select_one('.desk-note[href="#cn-etf"]').get_text()
        assert page.select_one('.desk-note[href="#signal-hsi_southbound-2026-04-29"]')

        assert page.select_one("#market-cn #gauge_cn")
        assert all(page.find(id=a["href"][1:]) for a in page.select('.market-desk a[href^="#"]'))
        assert page.select_one('.desk-ledger [data-market="us"][data-zone]')
        assert page.select_one('.desk-dimensions [data-market="us"] span[data-zone="hot"]')
        style_text = "".join(style.get_text() for style in page.select("style"))
        assert "#101923" not in style_text
        assert "--desk-bg: transparent" in style_text
    manifest = json.loads((out_dir / "api" / "manifest.json").read_text())
    assert manifest["generated_at_utc"]
    assert (out_dir / "api" / "temperature_latest.json").exists()
