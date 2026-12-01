"""Build ex-post investment-index cases and score historical predictions."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from finsynapse.eval.metrics import INDEX_MAP

CASE_FILENAME = "investment_index_cases.parquet"
DEFAULT_CONFIG = Path("config/investment_index.yaml")
MIN_SCORE_CASES = 30
KEYS = ["market", "date"]
TARGET = "investment_index_target"
PREDICTION = "investment_index"


@dataclass(frozen=True)
class LabelConfig:
    label_version: str
    holding_sessions: int
    drawdown_penalty: float
    utility_at_90: float

    def __post_init__(self) -> None:
        if not isinstance(self.label_version, str) or not self.label_version.strip():
            raise ValueError("label_version must be a non-empty string")
        if type(self.holding_sessions) is not int or self.holding_sessions < 1:
            raise ValueError("holding_sessions must be a positive integer")
        if not np.isfinite(self.drawdown_penalty) or self.drawdown_penalty <= 0:
            raise ValueError("drawdown_penalty must be finite and positive")
        if not np.isfinite(self.utility_at_90) or self.utility_at_90 <= 0:
            raise ValueError("utility_at_90 must be finite and positive")

    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG) -> LabelConfig:
        return cls(**yaml.safe_load(path.read_text(encoding="utf-8")))


def build_cases(macro: pd.DataFrame, config: LabelConfig, as_of: date | None = None) -> pd.DataFrame:
    """Use market closes through as_of to label each historical signal date."""
    prices = macro.loc[macro["indicator"].isin(INDEX_MAP.values()), ["indicator", "date", "value"]].copy()
    prices["date"] = pd.to_datetime(prices["date"]).dt.normalize().astype("datetime64[us]")
    if prices["date"].isna().any():
        raise ValueError("Index prices contain missing dates")
    cutoff = pd.Timestamp(as_of).as_unit("us") if as_of is not None else prices["date"].max()
    prices = prices.loc[prices["date"] <= cutoff].sort_values(["indicator", "date"])
    if missing := set(INDEX_MAP.values()) - set(prices["indicator"]):
        raise ValueError(f"Missing index prices through the cutoff: {', '.join(sorted(missing))}")
    if prices.duplicated(["indicator", "date"]).any():
        raise ValueError("Index prices must be unique by indicator and date")
    prices["value"] = pd.to_numeric(prices["value"]).astype(float)
    if not (np.isfinite(prices["value"]) & prices["value"].gt(0)).all():
        raise ValueError("Index closing prices must be finite and positive")

    frames = []
    for market, indicator in sorted(INDEX_MAP.items()):
        closes = prices.loc[prices["indicator"] == indicator].reset_index(drop=True)
        frames.append(_market_cases(market, closes, config))
    return pd.concat(frames, ignore_index=True).assign(as_of=cutoff, **asdict(config))


def _market_cases(market: str, closes: pd.DataFrame, config: LabelConfig) -> pd.DataFrame:
    dates, prices = closes["date"], closes["value"]
    sessions = config.holding_sessions
    # The signal is formed at the close on date t, and entry is at the next close.
    # The holding path includes both entry and exit, i.e. sessions + 1 closes.
    entry_date, exit_date = dates.shift(-1), dates.shift(-1 - sessions)
    entry_close, exit_close = prices.shift(-1), prices.shift(-1 - sessions)
    years = (exit_date - entry_date).dt.days / 365.25
    annualized_return = (exit_close / entry_close).pow(1.0 / years) - 1.0

    max_drawdown = np.full(len(prices), np.nan)
    n_matured = len(prices) - sessions - 1
    if n_matured > 0:
        paths = np.lib.stride_tricks.sliding_window_view(prices.to_numpy()[1:], sessions + 1)
        peaks = np.maximum.accumulate(paths, axis=1)
        max_drawdown[:n_matured] = (1.0 - paths / peaks).max(axis=1)

    utility = annualized_return - config.drawdown_penalty * max_drawdown
    # Logistic with scores 10, 50 and 90 at utility -scale, zero and +scale.
    log_odds = utility * (np.log(9.0) / config.utility_at_90)
    target = 50.0 * (1.0 + np.tanh(log_odds / 2.0))
    return pd.DataFrame(
        {
            "market": market,
            "date": dates,
            "indicator": closes["indicator"],
            "entry_date": entry_date,
            "entry_close": entry_close,
            "exit_date": exit_date,
            "exit_close": exit_close,
            "annualized_return": annualized_return,
            "max_drawdown": max_drawdown,
            "utility": utility,
            TARGET: target,
        }
    )


def temperature_predictions(temperature: pd.DataFrame) -> pd.DataFrame:
    """Express the existing hotter-is-less-attractive signal on the 0–100 scale."""
    score = (100.0 - temperature["overall"]).clip(0, 100)
    return temperature[KEYS].assign(**{PREDICTION: score})


def _unique_market_dates(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.assign(date=pd.to_datetime(frame["date"]).dt.normalize().astype("datetime64[us]"))
    if frame["date"].isna().any() or not frame["market"].isin(INDEX_MAP).all():
        raise ValueError("Each row needs a date and a market (cn, hk, us)")
    if frame.duplicated(KEYS).any():
        raise ValueError("Rows must be unique by market and date")
    return frame


def _predictions(frame: pd.DataFrame) -> pd.DataFrame:
    frame = _unique_market_dates(frame[[*KEYS, PREDICTION]])
    value = pd.to_numeric(frame[PREDICTION])
    if not value.dropna().between(0, 100).all():
        raise ValueError("Investment-index predictions must be between 0 and 100")
    return frame.assign(**{PREDICTION: value})


def _rank_ic(prediction: pd.Series, actual: pd.Series) -> float | None:
    if len(prediction) < MIN_SCORE_CASES or prediction.nunique() < 2 or actual.nunique() < 2:
        return None
    value = prediction.rank().corr(actual.rank())
    return float(np.clip(value, -1, 1)) if np.isfinite(value) else None


def _score(frame: pd.DataFrame, col: str) -> dict:
    predicted = frame[col]
    return {
        "rank_ic": _rank_ic(predicted, frame[TARGET]),
        "mae_points": float((predicted - frame[TARGET]).abs().mean()) if len(frame) else None,
        "return_rank_ic": _rank_ic(predicted, frame["annualized_return"]),
        "drawdown_rank_ic": _rank_ic(predicted, frame["max_drawdown"]),
    }


def _market_mean(values: list[float | None]) -> float | None:
    return float(np.mean(values)) if all(value is not None for value in values) else None


def _compare(frame: pd.DataFrame) -> dict:
    baseline_count = int(frame["baseline_index"].count())
    paired = frame.dropna(subset=[PREDICTION, "baseline_index"])
    candidate, baseline = _score(paired, PREDICTION), _score(paired, "baseline_index")
    actual_ic, baseline_ic = candidate["rank_ic"], baseline["rank_ic"]
    complete = baseline_count > 0 and len(paired) == baseline_count
    return {
        "baseline_cases": baseline_count,
        "paired_cases": len(paired),
        "complete_baseline_coverage": complete,
        "candidate_rank_ic": actual_ic,
        "baseline_rank_ic": baseline_ic,
        "candidate_mae_points": candidate["mae_points"],
        "baseline_mae_points": baseline["mae_points"],
        "rank_ic_delta": actual_ic - baseline_ic
        if complete and actual_ic is not None and baseline_ic is not None
        else None,
    }


def evaluate_cases(cases: pd.DataFrame, predictions: pd.DataFrame, baseline: pd.DataFrame | None = None) -> dict:
    """Evaluate bounded predictions on mature cases, using the same dates for pairwise comparisons."""
    cases = _unique_market_dates(cases)
    metadata = cases[["as_of", *(field.name for field in fields(LabelConfig))]].drop_duplicates()
    if len(metadata) != 1:
        raise ValueError("Supply one non-empty investment-index case snapshot")
    snapshot = metadata.iloc[0].to_dict()
    snapshot["as_of"] = pd.Timestamp(snapshot["as_of"]).date().isoformat()

    mature = cases.dropna(subset=[TARGET]).merge(_predictions(predictions), on=KEYS, how="left")
    if baseline is not None:
        reference = _predictions(baseline).rename(columns={PREDICTION: "baseline_index"})
        mature = mature.merge(reference, on=KEYS, how="left")

    pending_counts = cases.loc[cases[TARGET].isna(), "market"].value_counts()
    markets = {}
    for market in sorted(INDEX_MAP):
        available = mature.loc[mature["market"] == market]
        scored = available.dropna(subset=[PREDICTION])
        block = {
            "matured_cases": len(available),
            "pending_cases": int(pending_counts.get(market, 0)),
            "scored_cases": len(scored),
            "coverage": len(scored) / len(available) if len(available) else None,
            **_score(scored, PREDICTION),
        }
        if baseline is not None:
            block["comparison"] = _compare(available)
        markets[market] = block

    result = {
        **snapshot,
        "rank_ic": _market_mean([market["rank_ic"] for market in markets.values()]),
        "mae_points": _market_mean([market["mae_points"] for market in markets.values()]),
        "by_market": markets,
    }
    if baseline is not None:
        comparisons = [market["comparison"] for market in markets.values()]
        result["comparison"] = {
            "complete_baseline_coverage": all(row["complete_baseline_coverage"] for row in comparisons),
            "rank_ic_delta": _market_mean([row["rank_ic_delta"] for row in comparisons]),
        }
    return result
