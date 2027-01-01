"""Historical analog conditional forward-return distributions per market temperature zone."""

from __future__ import annotations

from datetime import UTC, datetime
from math import isfinite
from typing import Any

import numpy as np
import pandas as pd

from finsynapse.dashboard.data import MARKETS, DashboardData
from finsynapse.eval.investment_index import LabelConfig, build_cases

ANALOG_SCHEMA_VERSION = "1.0.0"
DEFAULT_HOLDING_SESSIONS = 252
DEFAULT_BAND_HALF_WIDTH = 10.0


def _zone(temp: float) -> str:
    if temp < 30.0:
        return "cold"
    if temp < 70.0:
        return "mid"
    return "hot"


def _round_opt(val: float | None, digits: int = 1) -> float | None:
    if val is None or not isfinite(val):
        return None
    return round(float(val), digits)


def _summarize_slice(frame: pd.DataFrame) -> dict[str, Any]:
    if frame.empty:
        return {
            "n_cases": 0,
            "win_rate_pct": None,
            "return_p10_pct": None,
            "return_p25_pct": None,
            "return_p50_pct": None,
            "return_p75_pct": None,
            "return_p90_pct": None,
            "max_drawdown_p50_pct": None,
            "max_drawdown_p90_pct": None,
        }
    rets = frame["annualized_return"].to_numpy(dtype=float) * 100.0
    dds = frame["max_drawdown"].to_numpy(dtype=float) * 100.0
    return {
        "n_cases": len(frame),
        "win_rate_pct": _round_opt(float(np.mean(rets > 0) * 100.0), 1),
        "return_p10_pct": _round_opt(float(np.percentile(rets, 10)), 1),
        "return_p25_pct": _round_opt(float(np.percentile(rets, 25)), 1),
        "return_p50_pct": _round_opt(float(np.percentile(rets, 50)), 1),
        "return_p75_pct": _round_opt(float(np.percentile(rets, 75)), 1),
        "return_p90_pct": _round_opt(float(np.percentile(rets, 90)), 1),
        "max_drawdown_p50_pct": _round_opt(float(np.percentile(dds, 50)), 1),
        "max_drawdown_p90_pct": _round_opt(float(np.percentile(dds, 90)), 1),
    }


def _load_or_build_cases(data: DashboardData) -> pd.DataFrame:
    cases_path = data.silver_dir / "investment_index_cases.parquet"
    if cases_path.is_file():
        try:
            df = pd.read_parquet(cases_path)
            if {"market", "date", "annualized_return", "max_drawdown"}.issubset(df.columns):
                df = df.copy()
                df["date"] = pd.to_datetime(df["date"]).dt.as_unit("ns").dt.normalize()
                return df
        except Exception:
            pass

    if data.macro.empty:
        return pd.DataFrame()
    try:
        cfg = LabelConfig(
            label_version="v1",
            holding_sessions=DEFAULT_HOLDING_SESSIONS,
            drawdown_penalty=0.5,
            utility_at_90=0.20,
        )
        df = build_cases(data.macro, cfg)
        df["date"] = pd.to_datetime(df["date"]).dt.as_unit("ns").dt.normalize()
        return df
    except ValueError:
        return pd.DataFrame()


def build_analogs(
    data: DashboardData,
    *,
    generated_at_utc: str | None = None,
    band_half_width: float = DEFAULT_BAND_HALF_WIDTH,
) -> dict[str, Any] | None:
    """Compute conditional 1Y forward-return and max-drawdown distributions for current temperatures."""
    if data.temperature.empty:
        return None
    cases = _load_or_build_cases(data)
    if cases.empty:
        return None

    mature = cases.dropna(subset=["annualized_return", "max_drawdown"]).copy()
    if mature.empty:
        return None

    temp = data.temperature.dropna(subset=["overall"]).copy()
    temp["date"] = pd.to_datetime(temp["date"]).dt.as_unit("ns").dt.normalize()
    joined = mature.merge(temp[["market", "date", "overall"]], on=["market", "date"], how="inner")
    if joined.empty:
        return None

    latest = data.latest_per_market()
    markets_out: dict[str, Any] = {}
    for market in MARKETS:
        m_joined = joined.loc[joined["market"] == market].copy()
        row = latest.get(market)
        current_temp = float(row["overall"]) if row is not None and pd.notna(row.get("overall")) else None
        current_date = (
            pd.Timestamp(row["date"]).date().isoformat() if row is not None and pd.notna(row.get("date")) else None
        )

        zones_stats = {
            "cold": _summarize_slice(m_joined.loc[m_joined["overall"] < 30.0]),
            "mid": _summarize_slice(m_joined.loc[(m_joined["overall"] >= 30.0) & (m_joined["overall"] < 70.0)]),
            "hot": _summarize_slice(m_joined.loc[m_joined["overall"] >= 70.0]),
        }

        current_zone = _zone(current_temp) if current_temp is not None else None
        if current_temp is not None:
            lo = max(0.0, current_temp - band_half_width)
            hi = min(100.0, current_temp + band_half_width)
            band_df = m_joined.loc[m_joined["overall"].between(lo, hi)]
            band_stats = {
                "band_low": round(lo, 1),
                "band_high": round(hi, 1),
                **_summarize_slice(band_df),
            }
        else:
            band_stats = None

        markets_out[market] = {
            "market": market,
            "as_of": current_date,
            "current_temperature": _round_opt(current_temp, 1),
            "current_zone": current_zone,
            "holding_sessions": DEFAULT_HOLDING_SESSIONS,
            "total_mature_cases": len(m_joined),
            "current_band": band_stats,
            "current_zone_stats": zones_stats.get(current_zone) if current_zone else None,
            "by_zone": zones_stats,
        }

    eff = data.effective_asof()
    return {
        "schema_version": ANALOG_SCHEMA_VERSION,
        "asof": eff.date().isoformat() if eff is not None else None,
        "generated_at_utc": generated_at_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "holding_sessions": DEFAULT_HOLDING_SESSIONS,
        "note": "Overlapping 252-session rolling windows; descriptive historical conditional distributions only, not investment advice.",
        "markets": markets_out,
    }
