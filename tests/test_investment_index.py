import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from finsynapse.cli import app
from finsynapse.eval.investment_index import (
    CASE_FILENAME,
    PREDICTION,
    TARGET,
    LabelConfig,
    build_cases,
    evaluate_cases,
)
from finsynapse.eval.metrics import INDEX_MAP


def _closes(paths: dict[str, list[float]], dates) -> pd.DataFrame:
    return pd.concat(
        [
            pd.DataFrame({"date": dates, "indicator": INDEX_MAP[market], "value": path})
            for market, path in paths.items()
        ],
        ignore_index=True,
    )


def test_case_uses_next_close_and_full_path():
    dates = pd.to_datetime(["2019-12-31", "2020-01-02", "2020-03-02", "2020-06-01", "2021-01-04"])
    macro = _closes(
        {"cn": [300, 100, 120, 90, 110], "hk": [300, 100, 102, 104, 110], "us": [300, 100, 102, 104, 120]},
        dates,
    )
    config = LabelConfig("test", 3, 0.5, 0.20)
    cases = build_cases(macro, config)
    cn, hk, us = [cases.loc[cases["market"] == market].iloc[0] for market in ("cn", "hk", "us")]

    assert cn["date"] == dates[0]
    assert cn["entry_date"] == dates[1]
    assert cn["exit_date"] == dates[4]
    assert cn["entry_close"] == 100
    assert cn["exit_close"] == 110
    assert cn["annualized_return"] == pytest.approx(1.10 ** (365.25 / (dates[4] - dates[1]).days) - 1)
    assert cn["max_drawdown"] == pytest.approx(0.25)
    assert cn[TARGET] == pytest.approx(100 / (1 + 9 ** (-cn["utility"] / 0.20)))
    assert 0 <= cn[TARGET] < hk[TARGET] < us[TARGET] <= 100
    assert cases[TARGET].notna().sum() == 3
    assert cases.loc[cases[TARGET].isna(), ["exit_date", "annualized_return", "max_drawdown"]].isna().all().all()


def test_cutoff_matches_truncated_prices_and_keeps_market_calendars():
    dates = pd.to_datetime(["2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05"])
    macro = _closes({market: [100, 101, 102, 103] for market in INDEX_MAP}, dates)
    macro = macro.loc[~(macro["indicator"].eq("hsi") & macro["date"].eq(dates[1]))]
    config = LabelConfig("test", 1, 0.5, 0.20)
    earlier = build_cases(macro, config, as_of=dates[2].date())
    rerun = build_cases(macro.loc[macro["date"] <= dates[2]].sample(frac=1, random_state=7), config)
    pd.testing.assert_frame_equal(earlier, rerun)

    hk = earlier.loc[earlier["market"] == "hk"].iloc[0]
    assert hk["entry_date"] == dates[2]
    assert pd.isna(hk[TARGET])
    advanced = build_cases(macro, config)
    assert advanced.loc[advanced["market"] == "hk"].iloc[0]["exit_date"] == dates[3]
    assert advanced.loc[advanced["market"] == "hk", TARGET].notna().sum() == 1


def test_evaluate_uses_matured_cases_and_detects_missing_baseline_dates():
    dates = pd.date_range("2019-01-01", periods=45, freq="MS")
    macro = _closes({market: list(np.linspace(100, 145, len(dates))) for market in INDEX_MAP}, dates)
    cases = build_cases(macro, LabelConfig("test", 2, 0.5, 0.20))
    predictions = cases[["market", "date", TARGET]].rename(columns={TARGET: PREDICTION})
    predictions[PREDICTION] = predictions[PREDICTION].fillna(0)
    baseline = predictions.assign(**{PREDICTION: 100 - predictions[PREDICTION]})

    result = evaluate_cases(cases, predictions, baseline)
    assert result["rank_ic"] == pytest.approx(1)
    assert result["mae_points"] == pytest.approx(0)
    assert result["comparison"]["rank_ic_delta"] == pytest.approx(2)
    assert result["by_market"]["cn"]["matured_cases"] == 42
    assert result["by_market"]["cn"]["pending_cases"] == 3
    assert result["by_market"]["cn"]["drawdown_rank_ic"] is None

    incomplete = evaluate_cases(cases, predictions.iloc[1:], baseline)
    cn = incomplete["by_market"]["cn"]
    assert cn["comparison"]["paired_cases"] == 41
    assert cn["comparison"]["baseline_cases"] == 42
    assert incomplete["comparison"] == {"complete_baseline_coverage": False, "rank_ic_delta": None}


def test_daily_cli_replaces_deterministically_and_keeps_output_on_invalid_input(tmp_data_dir: Path):
    dates = pd.date_range("2023-01-02", periods=260, freq="B")
    macro = _closes({market: [100.0] * len(dates) for market in INDEX_MAP}, dates)
    silver = tmp_data_dir / "silver"
    silver.mkdir()
    macro_path = silver / "macro_daily.parquet"
    macro.to_parquet(macro_path, index=False)
    out = silver / CASE_FILENAME
    args = ["investment-index", "build"]
    runner = CliRunner()
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    original = out.read_bytes()
    cases = pd.read_parquet(out)
    targets = cases[TARGET].dropna()
    assert len(targets) == 21
    assert targets.eq(50).all()
    assert runner.invoke(app, args).exit_code == 0
    assert out.read_bytes() == original

    candidate = tmp_data_dir / "candidate.csv"
    cases[["market", "date"]].assign(**{PREDICTION: 60}).to_csv(candidate, index=False)
    evaluation = runner.invoke(app, ["investment-index", "evaluate", "--predictions", str(candidate)])
    assert evaluation.exit_code == 0, evaluation.output
    report = json.loads(evaluation.output)
    assert report["mae_points"] == 10
    assert report["rank_ic"] is None

    macro.loc[macro["indicator"] != "hsi"].to_parquet(macro_path, index=False)
    failure = runner.invoke(app, args)
    assert failure.exit_code == 1
    assert "Missing index prices through the cutoff: hsi" in failure.output
    assert out.read_bytes() == original
