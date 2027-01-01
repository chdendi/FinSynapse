from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from finsynapse import config as _cfg

_DIVERGENCE_COLUMNS = ["date", "pair_name", "a_change", "b_change", "is_divergent", "strength", "description"]


@dataclass(frozen=True)
class SignalPair:
    """A pair of indicators whose 1-day direction agreement carries
    a known financial meaning. `expected` is the 'normal' co-movement
    pattern. Direction labels are generated from both observed changes."""

    name: str
    a: str
    b: str
    expected: str  # "same" | "opposite"
    labels: tuple[str, str]

    def describe(self, a: float, b: float) -> str:
        return f"{self.labels[0]} {'↑' if a > 0 else '↓'} + {self.labels[1]} {'↑' if b > 0 else '↓'}"


PAIRS = (
    SignalPair("sp500_vix", "sp500", "vix", "opposite", ("S&P 500", "VIX")),
    SignalPair("us10y_dxy", "us10y_yield", "dxy", "same", ("US 10Y yield", "DXY")),
    SignalPair("gold_real_rate", "gold_futures", "us10y_real_yield", "opposite", ("Gold", "Real yield")),
    SignalPair("sp500_us10y", "sp500", "us10y_yield", "same", ("S&P 500", "US 10Y yield")),
    SignalPair("hsi_dxy", "hsi", "dxy", "opposite", ("HSI", "DXY")),
    SignalPair("csi300_volume", "csi300", "cn_a_turnover_5d", "same", ("CSI 300", "A-share volume (5D mean)")),
    SignalPair("hsi_southbound", "hsi", "cn_south_5d", "same", ("HSI", "Southbound net purchases (5D)")),
)
PAIR_MARKETS = {pair.name: {"hsi": "hk", "csi300": "cn"}.get(pair.a, "us") for pair in PAIRS}


def refresh_descriptions(frame: pd.DataFrame) -> pd.DataFrame:
    """Rebuild labels from the numeric fields even for pre-fix silver snapshots."""
    if frame.empty:
        return frame
    frame = frame.copy()
    for pair in PAIRS:
        mask = frame["pair_name"].eq(pair.name)
        if not mask.any():
            continue
        moves = frame.loc[mask, ["a_change", "b_change"]]
        frame.loc[mask, "description"] = [
            pair.describe(a, b) if pd.notna(a) and pd.notna(b) and a and b else ""
            for a, b in moves.itertuples(index=False, name=None)
        ]
    return frame


def compute_divergence(macro_long: pd.DataFrame) -> pd.DataFrame:
    """For each signal pair, compare daily directions; flag mismatches.

    Output schema:
        date | pair_name | a_change | b_change | is_divergent | strength | description
    `strength = |a%Δ| × |b%Δ| × 100`: product strength used to rank
    "interesting" divergences where both sides moved meaningfully.
    """
    if macro_long.empty:
        return pd.DataFrame(columns=_DIVERGENCE_COLUMNS)

    wide = macro_long.pivot_table(index="date", columns="indicator", values="value").sort_index()
    wide.index = pd.to_datetime(wide.index)
    # Flows and real yields can be negative. Using a signed denominator
    # would invert the direction when the previous level was below zero.
    previous = wide.shift().abs()
    pct_change = wide.diff().div(previous.where(previous > 0)).replace([float("inf"), -float("inf")], float("nan"))

    rows = []
    for pair in PAIRS:
        if pair.a not in pct_change.columns or pair.b not in pct_change.columns:
            continue
        a = pct_change[pair.a]
        b = pct_change[pair.b]
        # Skip days where either is NaN (one side missing).
        valid = a.notna() & b.notna() & (a != 0) & (b != 0)

        same_sign = (a > 0) == (b > 0)
        divergent = ~same_sign if pair.expected == "same" else same_sign

        strength = a.abs() * b.abs() * 100  # |a%Δ| × |b%Δ| × 100

        for dt in wide.index[valid]:
            is_div = bool(divergent.loc[dt])
            rows.append(
                {
                    "date": dt.date(),
                    "pair_name": pair.name,
                    "a_change": float(a.loc[dt]),
                    "b_change": float(b.loc[dt]),
                    "is_divergent": is_div,
                    "strength": float(strength.loc[dt]),
                    "description": pair.describe(a.loc[dt], b.loc[dt]),
                }
            )

    if not rows:
        return pd.DataFrame(columns=_DIVERGENCE_COLUMNS)
    return pd.DataFrame(rows)


def write_silver_divergence(df: pd.DataFrame) -> Path:
    silver = _cfg.settings.silver_dir
    silver.mkdir(parents=True, exist_ok=True)
    path = silver / "divergence_daily.parquet"
    df.to_parquet(path, index=False)
    return path
