"""Offline tests for the 30-ETF sector ingest, weekly RRG, crowding, API, and /sectors renderer."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from bs4 import BeautifulSoup
from jsonschema import Draft202012Validator, validate

from finsynapse.dashboard import render_static
from finsynapse.dashboard import sectors as sectors_dash
from finsynapse.dashboard.api import write_all
from finsynapse.dashboard.data import DashboardData
from finsynapse.providers import sectors as sectors_provider
from finsynapse.transform import sectors as sectors_transform


def _synthetic_daily_bars(
    universe: sectors_provider.MarketUniverse,
    n_days: int = 820,
    start: str = "2023-01-02",
    *,
    short_symbol: str | None = None,
    short_days: int = 320,
) -> pd.DataFrame:
    """Build deterministic business-day OHLCV bars for one market with controlled regimes."""
    dates = pd.bdate_range(start=start, periods=n_days)
    t = np.arange(n_days, dtype=float)
    bench_price = 100.0 * np.exp(0.00025 * t)

    rows: list[dict] = []
    for d, p in zip(dates, bench_price, strict=True):
        rows.append(
            {
                "date": d.date(),
                "market": universe.market,
                "symbol": universe.benchmark.symbol,
                "code": universe.benchmark.code,
                "close": float(p),
                "adj_close": float(p),
                "volume": 1_000_000.0,
                "turnover_proxy": float(p) * 1_000_000.0,
            }
        )

    for idx, etf in enumerate(universe.etfs):
        if idx == 0:
            # Fresh breakout over the last ~9 weeks + surging turnover -> leading + overheated
            rel = 1.0 + 0.02 * np.sin(2.0 * np.pi * t / 200.0) + 0.25 * np.maximum(0.0, (t - (n_days - 45)) / 45.0) ** 2
            vol = np.where(t >= n_days - 30, 6_000_000.0, 1_000_000.0)
        elif idx == 1:
            # Long slump then early bounce -> improving with low crowding
            rel = 1.3 - 0.00055 * t + 0.08 * np.maximum(0.0, (t - (n_days - 25)) / 25.0)
            vol = np.where(t >= n_days - 30, 700_000.0, 1_100_000.0)
        elif idx == 2:
            # Accelerating breakdown + drying volume -> lagging + deep cold
            rel = 1.15 - 0.0002 * t - 0.28 * np.maximum(0.0, (t - (n_days - 45)) / 45.0) ** 2
            vol = np.where(t >= n_days - 45, 220_000.0, 1_000_000.0)
        else:
            # Mild oscillation around benchmark
            rel = 1.0 + 0.06 * np.sin(2.0 * np.pi * (t + idx * 17.0) / 180.0)
            vol = np.full(n_days, 900_000.0 + idx * 50_000.0)

        prices = bench_price * rel
        slice_start = n_days - short_days if (short_symbol and etf.symbol == short_symbol) else 0
        for i in range(slice_start, n_days):
            v = float(vol[i])
            # Inject an occasional zero-volume glitch on non-critical days to verify NaN handling.
            if idx == 1 and i == n_days - 10:
                v = float("nan")
            p = float(prices[i])
            rows.append(
                {
                    "date": dates[i].date(),
                    "market": universe.market,
                    "symbol": etf.symbol,
                    "code": etf.code,
                    "close": p,
                    "adj_close": p,
                    "volume": v,
                    "turnover_proxy": p * v if np.isfinite(v) else float("nan"),
                }
            )
    return pd.DataFrame(rows)


def test_sectors_config_has_exact_30_etfs_and_3_benchmarks():
    cfg = sectors_provider.load_config()
    assert cfg.total_etfs == 30
    assert cfg.total_symbols == 33
    assert set(cfg.markets) == {"us", "cn", "hk"}
    assert len(cfg.markets["us"].etfs) == 15
    assert len(cfg.markets["cn"].etfs) == 10
    assert len(cfg.markets["hk"].etfs) == 5


def test_weekly_rrg_quadrants_trails_and_constant_guard():
    cfg = sectors_provider.load_config()
    hk = cfg.markets["hk"]
    daily = _synthetic_daily_bars(hk, n_days=400)

    rrg = sectors_transform.compute_weekly_rrg(daily, hk, cfg.rrg)
    assert not rrg.empty

    # ETF 0 surges cleanly -> leading quadrant; ETF 2 trends steadily down -> lagging quadrant.
    latest = rrg.dropna(subset=["rs_ratio", "rs_momentum"]).groupby("symbol").tail(1).set_index("symbol")
    assert latest.loc[hk.etfs[0].symbol, "quadrant"] == "leading"
    assert latest.loc[hk.etfs[2].symbol, "quadrant"] == "lagging"

    # Constant relative strength must yield 100.0 instead of NaN / division by zero.
    flat = daily.copy()
    bench_map = flat.loc[flat["symbol"] == hk.benchmark.symbol].set_index("date")["adj_close"]
    mask = flat["symbol"] == hk.etfs[0].symbol
    flat.loc[mask, "adj_close"] = flat.loc[mask, "date"].map(bench_map)
    flat_rrg = sectors_transform.compute_weekly_rrg(flat, hk, cfg.rrg)
    flat_etf0 = flat_rrg.loc[flat_rrg["symbol"] == hk.etfs[0].symbol].dropna(subset=["rs_ratio", "rs_momentum"])
    assert not flat_etf0.empty
    assert float(flat_etf0["rs_ratio"].iloc[-1]) == pytest.approx(100.0)
    assert float(flat_etf0["rs_momentum"].iloc[-1]) == pytest.approx(100.0)


def test_crowding_detects_overheated_cold_and_short_history():
    cfg = sectors_provider.load_config()
    hk = cfg.markets["hk"]
    daily = _synthetic_daily_bars(hk, n_days=820, short_symbol=hk.etfs[1].symbol, short_days=340)

    crowd = sectors_transform.compute_crowding(daily, hk, cfg.crowding)
    assert not crowd.empty
    valid_scores = crowd["crowding_score"].dropna()
    assert valid_scores.between(0.0, 100.0).all()

    latest = crowd.groupby("symbol").tail(1).set_index("symbol")
    # ETF 0: surging volume + outperformance -> overheated (>= 80)
    assert float(latest.loc[hk.etfs[0].symbol, "crowding_score"]) >= 80.0
    assert (
        sectors_transform.classify_signal("leading", float(latest.loc[hk.etfs[0].symbol, "crowding_score"]))
        == "overheated_warning"
    )
    # ETF 2: persistent slump + shrinking turnover -> cold (<= 20)
    assert float(latest.loc[hk.etfs[2].symbol, "crowding_score"]) <= 20.0
    assert (
        sectors_transform.classify_signal("lagging", float(latest.loc[hk.etfs[2].symbol, "crowding_score"]))
        == "contrarian_cold"
    )
    # Shorter history ETF (~340d, simulating 2828.HK) still produces a valid score with min_periods=252.
    assert pd.notna(latest.loc[hk.etfs[1].symbol, "crowding_score"])


def test_ingest_incremental_merge_and_cn_flow_resilience(tmp_data_dir: Path, monkeypatch):
    cfg = sectors_provider.load_config()
    hk = cfg.markets["hk"]
    small_cfg = sectors_provider.SectorsConfig(
        version=1,
        rrg=cfg.rrg,
        crowding=cfg.crowding,
        markets={"hk": hk},
    )

    # Seed an older bronze row that must survive incremental merge.
    bronze_dir = tmp_data_dir / "bronze" / "sectors"
    bronze_dir.mkdir(parents=True)
    seed = pd.DataFrame(
        [
            {
                "date": date(2022, 1, 4),
                "market": "hk",
                "symbol": hk.benchmark.symbol,
                "code": hk.benchmark.code,
                "close": 23.0,
                "adj_close": 20.0,
                "volume": 500_000.0,
                "turnover_proxy": 11_500_000.0,
            }
        ]
    )
    seed.to_parquet(bronze_dir / sectors_provider.DAILY_PARQUET_NAME, index=False)

    idx = pd.to_datetime(["2026-04-29", "2026-04-30"])
    cols = pd.MultiIndex.from_product([hk.all_symbols(), ["Close", "Adj Close", "Volume"]])
    data = np.tile([10.0, 9.8, 1000.0], (len(idx), len(hk.all_symbols())))
    fake_raw = pd.DataFrame(data, index=idx, columns=cols)

    monkeypatch.setattr(sectors_provider.yf, "download", lambda *args, **kwargs: fake_raw)
    combined, path = sectors_provider.fetch_daily_bars(
        small_cfg, lookback_days=10, end=date(2026, 4, 30), out_dir=bronze_dir
    )
    assert path.exists()
    # Preserved historical seed row + newly downloaded rows
    assert date(2022, 1, 4) in set(combined["date"])
    assert date(2026, 4, 30) in set(combined["date"])

    # CN flows failure must gracefully return None (or keep cache) without raising.
    monkeypatch.setattr(sectors_provider.etf_direct, "sessions", lambda _d: ("2026-04-29", "2026-04-30"))
    monkeypatch.setattr(
        sectors_provider.etf_direct,
        "quotes",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("upstream offline")),
    )
    assert (
        sectors_provider.fetch_cn_flows(cfg, now=datetime(2026, 5, 1, 18, 0, tzinfo=sectors_provider.SHANGHAI)) is None
    )


def test_end_to_end_offline_transform_api_schema_and_static_render(tmp_data_dir: Path, monkeypatch):
    monkeypatch.setenv("FINSYNAPSE_EDITION_UTC", "2026-05-01T00:30:00Z")
    cfg = sectors_provider.load_config()

    bronze_dir = tmp_data_dir / "bronze" / "sectors"
    bronze_dir.mkdir(parents=True)
    frames = [_synthetic_daily_bars(u, n_days=420, start="2024-09-02") for u in cfg.markets.values()]
    bronze_df = pd.concat(frames, ignore_index=True)
    bronze_path = bronze_dir / sectors_provider.DAILY_PARQUET_NAME
    bronze_df.to_parquet(bronze_path, index=False)

    # Mock CN official flow snapshot matching latest session
    cn_last = str(bronze_df.loc[bronze_df["market"] == "cn", "date"].max())
    (bronze_dir / sectors_provider.CN_FLOWS_FILENAME).write_text(
        json.dumps(
            {
                "flows": {
                    "date": cn_last,
                    "rows": {
                        "512480": {"shares_yi": 120.5, "share_change_yi": 1.25, "net_flow_yi": 1.85, "source": "SSE"}
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    silver_dir = tmp_data_dir / "silver"
    res = sectors_transform.run(
        bronze_path=bronze_path,
        silver_dir=silver_dir,
        generated_at_utc="2026-05-01T00:30:00Z",
    )
    display = res["display"]
    assert set(display["markets"]) == {"us", "cn", "hk"}
    assert sum(m["counts"]["total"] for m in display["markets"].values()) == 30

    # Validate display payload against API JSON Schema
    schema = json.loads(Path("schemas/api/v2/sectors_latest.schema.json").read_text(encoding="utf-8"))
    validate(display, schema, cls=Draft202012Validator)

    # Verify CN flow enrichment landed on 512480
    cn_items = {item["code"]: item for item in display["markets"]["cn"]["items"]}
    assert cn_items["512480"]["net_flow_yi"] == pytest.approx(1.85)
    assert cn_items["512480"]["flow_date"] == cn_last

    # Build minimal DashboardData + render full static site + API endpoints
    temp = pd.DataFrame(
        [
            {
                "date": "2026-04-30",
                "market": m,
                "overall": 50.0,
                "valuation": 50.0,
                "sentiment": 50.0,
                "liquidity": 50.0,
                "overall_change_1w": 0.5,
                "valuation_contribution_1w": 0.2,
                "sentiment_contribution_1w": 0.2,
                "liquidity_contribution_1w": 0.1,
                "subtemp_completeness": 3,
                "conf_ok": 1,
                "is_complete": True,
                "data_quality": "ok",
            }
            for m in ("us", "cn", "hk")
        ]
    )
    data = DashboardData(
        temperature=temp,
        macro=pd.DataFrame(columns=["date", "indicator", "value", "source"]),
        percentile=pd.DataFrame(columns=["date", "indicator", "value", "pct_5y", "pct_10y"]),
        divergence=pd.DataFrame(
            columns=["date", "pair_name", "a_change", "b_change", "is_divergent", "strength", "description"]
        ),
        health=pd.DataFrame(columns=["date", "indicator", "rule", "severity", "message"]),
        silver_dir=silver_dir,
    )

    out_dir = tmp_data_dir / "dist"
    written = render_static.render(out_dir=out_dir, data=data)
    assert (out_dir / "sectors" / "index.html") in written
    assert (out_dir / "sectors" / "en.html") in written
    assert (out_dir / "plotly.min.js") in written
    assert (out_dir / "api" / "sectors_latest.json") in written

    manifest = json.loads((out_dir / "api" / "manifest.json").read_text(encoding="utf-8"))
    assert "sectors_latest.json" in manifest["endpoints"]

    # Validate /sectors HTML DOM and navigation wiring
    zh_soup = BeautifulSoup((out_dir / "sectors" / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert zh_soup.find("script", id="sectors-data") is not None
    assert zh_soup.find("div", id="rrg-chart") is not None
    assert zh_soup.find("div", id="crowding-chart") is not None
    assert zh_soup.find("a", href="../index.html") is not None
    assert zh_soup.find("a", href="en.html") is not None

    home_soup = BeautifulSoup((out_dir / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert home_soup.find("a", href="sectors/") is not None

    en_home_soup = BeautifulSoup((out_dir / "en.html").read_text(encoding="utf-8"), "html.parser")
    assert en_home_soup.find("a", href="sectors/en.html") is not None

    # Verify write_all cleanly skips sectors_latest.json when silver/sectors is absent
    empty_silver = tmp_data_dir / "silver_no_sectors"
    empty_silver.mkdir()
    data_no_sectors = DashboardData(
        temperature=temp,
        macro=data.macro,
        percentile=data.percentile,
        divergence=data.divergence,
        health=data.health,
        silver_dir=empty_silver,
    )
    api_paths = write_all(data_no_sectors, tmp_data_dir / "dist_no_sectors")
    assert all(p.name != "sectors_latest.json" for p in api_paths)
    assert sectors_dash.load(empty_silver) is None
