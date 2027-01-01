"""Offline unit tests for Historical Analogs and causal Investment Index v2 rigor evaluation."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from jsonschema import Draft202012Validator, validate

from finsynapse.dashboard.data import DashboardData
from finsynapse.eval.investment_index import PREDICTION, TARGET
from finsynapse.eval.investment_index_v2 import (
    build_v1_predictions,
    causal_rolling_percentile,
    evaluate_rigor,
    non_overlapping_phase_ics,
    predict_v2,
    purged_walk_forward_oos,
    quintile_table,
    stationary_block_bootstrap,
)
from finsynapse.transform.analogs import build_analogs


def test_build_analogs_produces_ordered_quantiles_and_valid_schema(tmp_path: Path) -> None:
    dates = pd.date_range("2020-01-02", periods=400, freq="B")
    rng = np.random.default_rng(7)
    temp_rows = []
    case_rows = []
    for market in ("cn", "hk", "us"):
        for i, d in enumerate(dates):
            overall = float(15.0 + (i % 75))
            temp_rows.append(
                {
                    "date": d,
                    "market": market,
                    "overall": overall,
                    "valuation": overall,
                    "sentiment": overall,
                    "liquidity": overall,
                }
            )
            if i < 320:
                ret = 0.20 - 0.002 * overall + float(rng.normal(0, 0.03))
                dd = 0.05 + 0.002 * overall
                case_rows.append(
                    {
                        "date": d,
                        "market": market,
                        "annualized_return": ret,
                        "max_drawdown": dd,
                        TARGET: max(0.0, min(100.0, 50.0 + (ret - 0.5 * dd) * 100.0)),
                    }
                )

    silver_dir = tmp_path / "silver"
    silver_dir.mkdir()
    pd.DataFrame(case_rows).to_parquet(silver_dir / "investment_index_cases.parquet", index=False)

    data = DashboardData(
        temperature=pd.DataFrame(temp_rows),
        macro=pd.DataFrame(),
        percentile=pd.DataFrame(),
        divergence=pd.DataFrame(),
        health=pd.DataFrame(),
        silver_dir=silver_dir,
    )
    payload = build_analogs(data)
    assert payload is not None

    schema = json.loads(Path("schemas/api/v2/analogs_latest.schema.json").read_text(encoding="utf-8"))
    validate(payload, schema, cls=Draft202012Validator)

    us = payload["markets"]["us"]
    cb = us["current_band"]
    assert cb["n_cases"] > 0
    assert (
        cb["return_p10_pct"]
        <= cb["return_p25_pct"]
        <= cb["return_p50_pct"]
        <= cb["return_p75_pct"]
        <= cb["return_p90_pct"]
    )
    assert 0.0 <= cb["win_rate_pct"] <= 100.0


def test_causal_rolling_percentile_is_strictly_causal() -> None:
    idx = pd.date_range("2020-01-01", periods=300, freq="B")
    s1 = pd.Series(np.linspace(1.0, 10.0, 300), index=idx)
    s2 = s1.copy()
    s2.iloc[-20:] = 999.0  # Mutate the future only

    p1 = causal_rolling_percentile(s1, window=260, min_periods=50)
    p2 = causal_rolling_percentile(s2, window=260, min_periods=50)
    # Every value prior to the future shock must remain bit-for-bit identical
    pd.testing.assert_series_equal(p1.iloc[:-20], p2.iloc[:-20])


def test_predict_v2_preserves_cn_flips_hk_sentiment_and_bounds_outputs() -> None:
    dates = pd.date_range("2020-01-02", periods=320, freq="B")
    temp = pd.DataFrame(
        [
            {"date": d, "market": "cn", "overall": 40.0, "valuation": 35.0, "sentiment": 45.0, "liquidity": 40.0}
            for d in dates
        ]
        + [
            {"date": d, "market": "hk", "overall": 50.0, "valuation": 20.0, "sentiment": 80.0, "liquidity": 30.0}
            for d in dates
        ]
        + [
            {"date": d, "market": "us", "overall": 60.0, "valuation": 75.0, "sentiment": 55.0, "liquidity": 50.0}
            for d in dates
        ]
    )
    macro = pd.DataFrame(
        [{"date": d, "indicator": "sp500", "value": 3000.0 + i * 2.0} for i, d in enumerate(dates)]
        + [{"date": d, "indicator": "us_baa10y_spread", "value": 2.5 - i * 0.002} for i, d in enumerate(dates)]
    )

    v1 = build_v1_predictions(temp)
    v2 = predict_v2(temp, macro)

    assert set(v2["market"].unique()) == {"cn", "hk", "us"}
    assert v2[PREDICTION].between(0.0, 100.0).all()

    # CN must equal v1 exactly
    cn_v1 = v1.loc[v1["market"] == "cn", PREDICTION].to_numpy()
    cn_v2 = v2.loc[v2["market"] == "cn", PREDICTION].to_numpy()
    np.testing.assert_allclose(cn_v2, cn_v1)

    # HK v2.1 equal-weight 1/3: (100-20 + 100-30 + 80) / 3 = 230 / 3 = 76.6667 (vs v1 = 50.0)
    hk_v2 = v2.loc[v2["market"] == "hk", PREDICTION].iloc[-1]
    assert abs(hk_v2 - (230.0 / 3.0)) < 1e-6


def test_shadow_ledger_and_schema_validation(tmp_path: Path) -> None:
    from finsynapse.eval.investment_index_v2 import (
        audit_crisis_slices,
        predict_v2_detailed,
        run_ablation_and_sensitivity,
    )
    from finsynapse.eval.shadow import SHADOW_LEDGER_FILENAME, SHADOW_SUMMARY_FILENAME, run_shadow

    dates = pd.date_range("2020-01-02", periods=340, freq="B")
    temp = pd.DataFrame(
        [
            {"date": d, "market": "cn", "overall": 42.0, "valuation": 40.0, "sentiment": 45.0, "liquidity": 41.0}
            for d in dates
        ]
        + [
            {"date": d, "market": "hk", "overall": 55.0, "valuation": 25.0, "sentiment": 75.0, "liquidity": 35.0}
            for d in dates
        ]
        + [
            {"date": d, "market": "us", "overall": 62.0, "valuation": 78.0, "sentiment": 52.0, "liquidity": 50.0}
            for d in dates
        ]
    )
    macro = pd.DataFrame(
        [{"date": d, "indicator": "sp500", "value": 3000.0 + i * 2.0} for i, d in enumerate(dates)]
        + [{"date": d, "indicator": "hsi", "value": 20000.0 + i * 5.0} for i, d in enumerate(dates)]
        + [{"date": d, "indicator": "csi300", "value": 3800.0 + i * 1.5} for i, d in enumerate(dates)]
        + [{"date": d, "indicator": "us_baa10y_spread", "value": 2.4 - i * 0.001} for i, d in enumerate(dates)]
    )

    silver = tmp_path / "silver"
    silver.mkdir()
    temp.to_parquet(silver / "temperature_daily.parquet", index=False)
    macro.to_parquet(silver / "macro_daily.parquet", index=False)

    detailed = predict_v2_detailed(temp, macro)
    assert {"v1_score", PREDICTION, "delta_v2_minus_v1", "us_baa_level_pct", "hk_pro_sent"}.issubset(detailed.columns)

    ledger_path = silver / SHADOW_LEDGER_FILENAME
    summary_path = silver / SHADOW_SUMMARY_FILENAME
    payload = run_shadow(silver, ledger_out=ledger_path, summary_out=summary_path)
    assert ledger_path.is_file() and summary_path.is_file()
    assert payload["status"] == "shadow_mode_only"
    assert set(payload["markets"].keys()) == {"cn", "hk", "us"}
    assert len(payload["markets"]["us"]["components"]) == 3
    assert len(payload["markets"]["hk"]["components"]) == 3

    schema = json.loads(Path("schemas/api/v2/investment_index_shadow.schema.json").read_text(encoding="utf-8"))
    validate(payload, schema, cls=Draft202012Validator)

    # Verify ablation and crisis slice audit run cleanly on matured cases
    from finsynapse.eval.investment_index import LabelConfig, build_cases

    cases = build_cases(macro, LabelConfig.load())
    ab = run_ablation_and_sensitivity(cases, temp, macro)
    assert len(ab) >= 10
    slices = audit_crisis_slices(cases, predict_v2(temp, macro), build_v1_predictions(temp))
    assert "us" in slices and "hk" in slices


def test_rigor_helpers_on_synthetic_series() -> None:
    n = 900
    dates = pd.date_range("2018-01-02", periods=n, freq="B")
    rng = np.random.default_rng(123)
    target = np.clip(np.linspace(10.0, 90.0, n) + rng.normal(0, 5.0, n), 0.0, 100.0)
    v2_score = np.clip(target + rng.normal(0, 3.0, n), 0.0, 100.0)
    v1_score = np.clip(rng.normal(50.0, 15.0, n), 0.0, 100.0)

    bb = stationary_block_bootstrap(v2_score, v1_score, target, block_length=60, n_boot=40, seed=7)
    assert bb["n_boot"] == 40
    assert bb["p_delta_gt_0"] > 0.9

    frame = pd.DataFrame(
        {
            "date": dates,
            "market": "us",
            "v1": v1_score,
            "v2": v2_score,
            TARGET: target,
            "annualized_return": target / 500.0,
            "max_drawdown": (100.0 - target) / 400.0,
        }
    )
    non_ov = non_overlapping_phase_ics(frame, "v2", stride=120, n_phases=6, min_samples=5)
    assert non_ov["phases"] > 0 and non_ov["median_ic"] > 0.7

    oos = purged_walk_forward_oos(frame, "v2", n_folds=3, purge=120, embargo=10)
    assert oos["mean_oos_ic"] is not None and oos["mean_oos_ic"] > 0.5

    q = quintile_table(frame, "v2")
    assert len(q) == 5
    assert q[4]["target_mean"] > q[0]["target_mean"]

    cases = frame[["market", "date", TARGET, "annualized_return", "max_drawdown"]].copy()
    cases["matured"] = True
    cases["as_of"] = str(dates[-1].date())
    cases["label_version"] = "v1"
    cases["holding_sessions"] = 252
    cases["drawdown_penalty"] = 0.5
    cases["utility_at_90"] = 0.20
    v1_df = frame[["market", "date"]].assign(**{PREDICTION: frame["v1"]})
    v2_df = frame[["market", "date"]].assign(**{PREDICTION: frame["v2"]})
    res = evaluate_rigor(cases, v2_df, v1_df, n_boot=20, block_length=60)
    assert res["rigor_by_market"]["us"]["n_paired"] == n
