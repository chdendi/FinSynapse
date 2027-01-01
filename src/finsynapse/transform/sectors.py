"""Compute weekly JdK-style RRG rotation and 3Y composite crowding metrics for CN/HK/US sector ETFs."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
import pandas as pd

from finsynapse import config as _cfg
from finsynapse.dashboard import market_desk
from finsynapse.providers.sectors import (
    CN_FLOWS_FILENAME,
    CONFIG_PATH,
    DAILY_PARQUET_NAME,
    CrowdingParams,
    MarketUniverse,
    RRGParams,
    SectorsConfig,
    load_config,
)

SECTOR_SCHEMA_VERSION = "1.0.0"
DAILY_SILVER_NAME = "sectors_daily.parquet"
WEEKLY_RRG_NAME = "sectors_weekly_rrg.parquet"
DISPLAY_FILENAME = "display.json"

QUADRANT_ORDER = {"leading": 0, "improving": 1, "weakening": 2, "lagging": 3, "unknown": 4}
RRG_COLUMNS = ["date", "market", "symbol", "code", "rs", "rs_ratio", "rs_momentum", "quadrant"]
CROWDING_COLUMNS = [
    "date",
    "market",
    "symbol",
    "code",
    "adj_close",
    "turnover_proxy",
    "turnover_share",
    "turnover_share_pct",
    "rs_dev_60d",
    "rs_dev_pct",
    "crowding_score",
    "crowding_partial",
]


def _finite_float(value: Any, decimals: int | None = None) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not isfinite(out):
        return None
    return round(out, decimals) if decimals is not None else out


def _rolling_percentile(series: pd.Series, window: int, min_periods: int) -> pd.Series:
    """Midpoint empirical percentile (0-100) of the current observation inside the trailing window."""
    values = series.to_numpy(dtype=float)
    n = len(values)
    out = np.full(n, np.nan, dtype=float)
    if n == 0:
        return pd.Series(out, index=series.index, dtype=float)

    for i in range(n):
        cur = values[i]
        if not isfinite(cur):
            continue
        lo = max(0, i - window + 1)
        win = values[lo : i + 1]
        valid = win[np.isfinite(win)]
        if len(valid) < min_periods:
            continue
        less = float(np.sum(valid < cur))
        equal = float(np.sum(valid == cur))
        out[i] = ((less + 0.5 * equal) / len(valid)) * 100.0
    return pd.Series(out, index=series.index, dtype=float)


def classify_quadrant(rs_ratio: float | None, rs_momentum: float | None) -> str:
    if rs_ratio is None or rs_momentum is None or not (isfinite(rs_ratio) and isfinite(rs_momentum)):
        return "unknown"
    if rs_ratio >= 100.0 and rs_momentum >= 100.0:
        return "leading"
    if rs_ratio >= 100.0 and rs_momentum < 100.0:
        return "weakening"
    if rs_ratio < 100.0 and rs_momentum >= 100.0:
        return "improving"
    return "lagging"


def classify_crowding_zone(score: float | None, params: CrowdingParams | None = None) -> str:
    params = params or CrowdingParams()
    if score is None or not isfinite(score):
        return "unknown"
    if score >= params.hot_threshold:
        return "overheated"
    if score >= params.elevated_threshold:
        return "elevated"
    if score <= params.cold_threshold:
        return "cold"
    return "neutral"


def classify_signal(
    quadrant: str,
    crowding_score: float | None,
    params: CrowdingParams | None = None,
) -> str:
    """Combine RRG rotation quadrant with crowding brake into a long-term signal tag."""
    params = params or CrowdingParams()
    score = crowding_score if crowding_score is not None and isfinite(crowding_score) else None

    if score is not None and score >= params.hot_threshold:
        return "overheated_warning"
    if quadrant in ("improving", "leading") and (score is not None and score < 60.0):
        return "golden_watch"
    if quadrant == "leading":
        return "mainline_hold"
    if quadrant == "weakening":
        return "weakening_watch"
    if quadrant == "lagging" and (score is not None and score <= params.cold_threshold):
        return "contrarian_cold"
    return "neutral"


def compute_weekly_rrg(
    daily_df: pd.DataFrame,
    universe: MarketUniverse,
    params: RRGParams | None = None,
) -> pd.DataFrame:
    """Compute weekly EMA-ratio RRG (RS-Ratio and RS-Momentum) for every ETF in one market.

    RS-Ratio    = 100 * EMA(RS, short_ema_weeks) / EMA(RS, long_ema_weeks)
    RS-Momentum = 100 * RS-Ratio / EMA(RS-Ratio, momentum_ema_weeks)

    This avoids rolling-Z-score saturation during sustained trends and guarantees smooth
    clockwise rotation (Improving -> Leading -> Weakening -> Lagging) centered at (100, 100).
    """
    params = params or RRGParams()
    if daily_df.empty:
        return pd.DataFrame(columns=RRG_COLUMNS)

    sub = daily_df.loc[daily_df["market"] == universe.market].copy()
    if sub.empty:
        return pd.DataFrame(columns=RRG_COLUMNS)
    sub["date"] = pd.to_datetime(sub["date"])
    wide = sub.pivot_table(index="date", columns="symbol", values="adj_close", aggfunc="last").sort_index()
    bench_sym = universe.benchmark.symbol
    if bench_sym not in wide.columns:
        return pd.DataFrame(columns=RRG_COLUMNS)

    # Weekly Friday closes eliminate daily whipsaw while preserving the last session date of each week.
    weekly_prices = wide.resample("W-FRI").last()
    last_dates = pd.Series(wide.index, index=wide.index).resample("W-FRI").last()
    bench_weekly = weekly_prices[bench_sym]

    rows: list[pd.DataFrame] = []
    for etf in universe.etfs:
        if etf.symbol not in weekly_prices.columns:
            continue
        pair = pd.DataFrame({"etf": weekly_prices[etf.symbol], "bench": bench_weekly, "obs_date": last_dates}).dropna(
            subset=["etf", "bench"]
        )
        if pair.empty:
            continue
        rs = 100.0 * (pair["etf"] / pair["bench"])
        ema_short = rs.ewm(span=params.short_ema_weeks, adjust=False).mean()
        ema_long = rs.ewm(span=params.long_ema_weeks, adjust=False).mean()
        rs_ratio = 100.0 * (ema_short / ema_long.where(ema_long > 0))
        ratio_ema = rs_ratio.ewm(span=params.momentum_ema_weeks, adjust=False).mean()
        rs_momentum = 100.0 * (rs_ratio / ratio_ema.where(ratio_ema > 0))

        # Mask early warmup weeks so outputs reflect a stable long-term EMA baseline.
        warmup = np.arange(len(pair)) < (params.min_weeks - 1)
        rs_ratio = rs_ratio.mask(warmup, np.nan)
        rs_momentum = rs_momentum.mask(warmup, np.nan)

        quadrants = [classify_quadrant(r, m) for r, m in zip(rs_ratio, rs_momentum, strict=True)]
        frame = pd.DataFrame(
            {
                "date": pd.to_datetime(pair["obs_date"]).dt.date,
                "market": universe.market,
                "symbol": etf.symbol,
                "code": etf.code,
                "rs": rs.to_numpy(dtype=float),
                "rs_ratio": rs_ratio.to_numpy(dtype=float),
                "rs_momentum": rs_momentum.to_numpy(dtype=float),
                "quadrant": quadrants,
            }
        )
        rows.append(frame)

    if not rows:
        return pd.DataFrame(columns=RRG_COLUMNS)
    return pd.concat(rows, ignore_index=True).sort_values(["market", "symbol", "date"]).reset_index(drop=True)


def compute_crowding(
    daily_df: pd.DataFrame,
    universe: MarketUniverse,
    params: CrowdingParams | None = None,
) -> pd.DataFrame:
    """Compute daily 3Y rolling crowding score (turnover share percentile + 60D RS deviation percentile)."""
    params = params or CrowdingParams()
    if daily_df.empty:
        return pd.DataFrame(columns=CROWDING_COLUMNS)

    sub = daily_df.loc[daily_df["market"] == universe.market].copy()
    if sub.empty:
        return pd.DataFrame(columns=CROWDING_COLUMNS)
    sub["date"] = pd.to_datetime(sub["date"])

    price_wide = sub.pivot_table(index="date", columns="symbol", values="adj_close", aggfunc="last").sort_index()
    to_wide = sub.pivot_table(index="date", columns="symbol", values="turnover_proxy", aggfunc="last").sort_index()

    bench_sym = universe.benchmark.symbol
    etf_syms = [etf.symbol for etf in universe.etfs if etf.symbol in price_wide.columns]
    if not etf_syms or bench_sym not in price_wide.columns:
        return pd.DataFrame(columns=CROWDING_COLUMNS)

    # Pool turnover share excludes the market benchmark so shares measure sector/theme concentration.
    to_pool = to_wide.reindex(index=price_wide.index, columns=etf_syms)
    to_ma = to_pool.rolling(params.turnover_ma_days, min_periods=1).mean()
    pool_total = to_ma.sum(axis=1, min_count=1)
    to_share = to_ma.div(pool_total.where(pool_total > 0), axis=0)

    bench_price = price_wide[bench_sym]
    frames: list[pd.DataFrame] = []
    for etf in universe.etfs:
        sym = etf.symbol
        if sym not in price_wide.columns:
            continue
        etf_price = price_wide[sym]
        valid_mask = etf_price.notna()
        if not valid_mask.any():
            continue

        share_s = to_share[sym].loc[valid_mask]
        share_pct = _rolling_percentile(share_s, params.percentile_window_days, params.min_percentile_days)

        rs_daily = (etf_price / bench_price).loc[valid_mask]
        rs_ma = rs_daily.rolling(params.rs_ma_days, min_periods=params.rs_ma_days).mean()
        rs_dev = (rs_daily / rs_ma.where(rs_ma > 0) - 1.0).replace([np.inf, -np.inf], np.nan)
        rs_dev_pct = _rolling_percentile(rs_dev, params.percentile_window_days, params.min_percentile_days)

        both = share_pct.notna() & rs_dev_pct.notna()
        only_share = share_pct.notna() & rs_dev_pct.isna()
        only_dev = share_pct.isna() & rs_dev_pct.notna()

        score = pd.Series(np.nan, index=share_s.index, dtype=float)
        score.loc[both] = params.turnover_weight * share_pct.loc[both] + params.rs_dev_weight * rs_dev_pct.loc[both]
        score.loc[only_share] = share_pct.loc[only_share]
        score.loc[only_dev] = rs_dev_pct.loc[only_dev]
        partial = only_share | only_dev

        frame = pd.DataFrame(
            {
                "date": share_s.index.date,
                "market": universe.market,
                "symbol": sym,
                "code": etf.code,
                "adj_close": etf_price.loc[valid_mask].to_numpy(dtype=float),
                "turnover_proxy": to_pool[sym].loc[valid_mask].to_numpy(dtype=float),
                "turnover_share": share_s.to_numpy(dtype=float),
                "turnover_share_pct": share_pct.to_numpy(dtype=float),
                "rs_dev_60d": rs_dev.to_numpy(dtype=float),
                "rs_dev_pct": rs_dev_pct.to_numpy(dtype=float),
                "crowding_score": score.to_numpy(dtype=float),
                "crowding_partial": partial.to_numpy(dtype=bool),
            }
        )
        frames.append(frame)

    if not frames:
        return pd.DataFrame(columns=CROWDING_COLUMNS)
    return pd.concat(frames, ignore_index=True).sort_values(["market", "symbol", "date"]).reset_index(drop=True)


def _trailing_return_pct(series: pd.Series, periods: int) -> float | None:
    clean = series.dropna()
    if len(clean) <= periods:
        return None
    prev = float(clean.iloc[-1 - periods])
    curr = float(clean.iloc[-1])
    if prev <= 0 or not (isfinite(prev) and isfinite(curr)):
        return None
    return (curr / prev - 1.0) * 100.0


def _clip_to_sessions(daily_df: pd.DataFrame, sessions: dict[str, str | None] | None) -> pd.DataFrame:
    if daily_df.empty or not sessions:
        return daily_df
    df = daily_df.copy()
    dates = pd.to_datetime(df["date"])
    keep = pd.Series(True, index=df.index)
    for market, target in sessions.items():
        if target:
            keep &= ~(df["market"].eq(market) & (dates > pd.Timestamp(target)))
    return df.loc[keep].reset_index(drop=True)


def _extract_cn_flow_lookup(cn_flows: dict | None, target_date: str | None) -> tuple[str | None, dict[str, dict]]:
    if not cn_flows or not isinstance(cn_flows, dict):
        return None, {}
    candidates = [cn_flows.get("flows"), cn_flows.get("prior", {}).get("flows")]
    chosen: dict | None = None
    for section in candidates:
        if not isinstance(section, dict) or not section.get("date") or not section.get("rows"):
            continue
        if target_date and section["date"] > target_date:
            continue
        if chosen is None or section["date"] > chosen["date"]:
            chosen = section
    if not chosen:
        return None, {}
    return str(chosen["date"]), dict(chosen["rows"])


def build_display(
    daily_df: pd.DataFrame,
    rrg_df: pd.DataFrame,
    crowding_df: pd.DataFrame,
    cfg: SectorsConfig,
    *,
    generated_at_utc: str | None = None,
    sessions: dict[str, str | None] | None = None,
    cn_flows: dict | None = None,
) -> dict[str, Any]:
    """Assemble the bilingual-friendly JSON view model consumed by /sectors and /api/sectors_latest.json."""
    stamp = generated_at_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    markets_payload: dict[str, Any] = {}

    for market_key, universe in cfg.markets.items():
        m_daily = daily_df.loc[daily_df["market"] == market_key].copy()
        m_rrg = rrg_df.loc[rrg_df["market"] == market_key].copy()
        m_crowd = crowding_df.loc[crowding_df["market"] == market_key].copy()

        as_of = str(m_daily["date"].max()) if not m_daily.empty else None
        week_as_of = str(m_rrg["date"].max()) if not m_rrg.empty else None
        target_session = sessions.get(market_key) if sessions else None

        price_wide = (
            m_daily.assign(date=pd.to_datetime(m_daily["date"]))
            .pivot_table(index="date", columns="symbol", values="adj_close", aggfunc="last")
            .sort_index()
            if not m_daily.empty
            else pd.DataFrame()
        )
        bench_series = (
            price_wide[universe.benchmark.symbol] if universe.benchmark.symbol in price_wide.columns else pd.Series()
        )
        bench_ret_5d = _trailing_return_pct(bench_series, 5)
        bench_ret_20d = _trailing_return_pct(bench_series, 20)
        bench_ret_60d = _trailing_return_pct(bench_series, 60)

        flow_date, flow_rows = (
            _extract_cn_flow_lookup(cn_flows, target_session or as_of) if market_key == "cn" else (None, {})
        )

        items: list[dict[str, Any]] = []
        for etf in universe.etfs:
            etf_rrg = m_rrg.loc[m_rrg["symbol"] == etf.symbol].sort_values("date")
            valid_rrg = etf_rrg.dropna(subset=["rs_ratio", "rs_momentum"])
            latest_rrg = valid_rrg.iloc[-1] if not valid_rrg.empty else None

            trail = [
                {
                    "date": str(row["date"]),
                    "rs_ratio": _finite_float(row["rs_ratio"], 2),
                    "rs_momentum": _finite_float(row["rs_momentum"], 2),
                }
                for _, row in valid_rrg.tail(cfg.rrg.trail_weeks).iterrows()
            ]
            rs_ratio = _finite_float(latest_rrg["rs_ratio"], 2) if latest_rrg is not None else None
            rs_momentum = _finite_float(latest_rrg["rs_momentum"], 2) if latest_rrg is not None else None
            quadrant = str(latest_rrg["quadrant"]) if latest_rrg is not None else "unknown"

            etf_crowd = m_crowd.loc[m_crowd["symbol"] == etf.symbol].sort_values("date")
            latest_crowd = etf_crowd.iloc[-1] if not etf_crowd.empty else None
            crowding_score = _finite_float(latest_crowd["crowding_score"], 1) if latest_crowd is not None else None
            turnover_share = (
                _finite_float(float(latest_crowd["turnover_share"]) * 100.0, 2)
                if latest_crowd is not None and pd.notna(latest_crowd["turnover_share"])
                else None
            )
            turnover_share_pct = (
                _finite_float(latest_crowd["turnover_share_pct"], 1) if latest_crowd is not None else None
            )
            rs_dev_60d = (
                _finite_float(float(latest_crowd["rs_dev_60d"]) * 100.0, 2)
                if latest_crowd is not None and pd.notna(latest_crowd["rs_dev_60d"])
                else None
            )
            rs_dev_pct = _finite_float(latest_crowd["rs_dev_pct"], 1) if latest_crowd is not None else None
            crowding_partial = bool(latest_crowd["crowding_partial"]) if latest_crowd is not None else False
            etf_as_of = str(latest_crowd["date"]) if latest_crowd is not None else None

            etf_series = price_wide[etf.symbol] if etf.symbol in price_wide.columns else pd.Series()
            ret_5d = _trailing_return_pct(etf_series, 5)
            ret_20d = _trailing_return_pct(etf_series, 20)
            ret_60d = _trailing_return_pct(etf_series, 60)
            excess_20d = ret_20d - bench_ret_20d if ret_20d is not None and bench_ret_20d is not None else None
            excess_60d = ret_60d - bench_ret_60d if ret_60d is not None and bench_ret_60d is not None else None

            crowding_zone = classify_crowding_zone(crowding_score, cfg.crowding)
            signal_tag = classify_signal(quadrant, crowding_score, cfg.crowding)

            item: dict[str, Any] = {
                "symbol": etf.symbol,
                "code": etf.code,
                "zh": etf.zh,
                "en": etf.en,
                "category": etf.category,
                "style": etf.style,
                "as_of": etf_as_of,
                "rs_ratio": rs_ratio,
                "rs_momentum": rs_momentum,
                "quadrant": quadrant,
                "trail": trail,
                "ret_5d": _finite_float(ret_5d, 2),
                "ret_20d": _finite_float(ret_20d, 2),
                "ret_60d": _finite_float(ret_60d, 2),
                "excess_20d": _finite_float(excess_20d, 2),
                "excess_60d": _finite_float(excess_60d, 2),
                "turnover_share_in_pool_pct": turnover_share,
                "turnover_share_pct": turnover_share_pct,
                "rs_dev_60d_pct": rs_dev_60d,
                "rs_dev_pct": rs_dev_pct,
                "crowding_score": crowding_score,
                "crowding_zone": crowding_zone,
                "crowding_partial": crowding_partial,
                "signal_tag": signal_tag,
            }
            if market_key == "cn":
                flow = flow_rows.get(etf.code, {})
                item["flow_date"] = flow_date if flow else None
                item["shares_yi"] = _finite_float(flow.get("shares_yi"), 2)
                item["share_change_yi"] = _finite_float(flow.get("share_change_yi"), 2)
                item["net_flow_yi"] = _finite_float(flow.get("net_flow_yi"), 2)
            items.append(item)

        # Anti-short-termist default order: quadrant priority (leading -> improving -> weakening -> lagging),
        # then RS-Ratio descending. Never sort by 1-day return.
        items.sort(
            key=lambda x: (
                QUADRANT_ORDER.get(x["quadrant"], 9),
                -(x["rs_ratio"] if x["rs_ratio"] is not None else -1e9),
            )
        )

        quadrant_counts = {
            q: sum(1 for item in items if item["quadrant"] == q)
            for q in ("leading", "improving", "weakening", "lagging")
        }
        buckets = {
            "golden_watch": [item["code"] for item in items if item["signal_tag"] == "golden_watch"],
            "overheated_warning": [item["code"] for item in items if item["signal_tag"] == "overheated_warning"],
            "contrarian_cold": [item["code"] for item in items if item["signal_tag"] == "contrarian_cold"],
        }

        markets_payload[market_key] = {
            "market": market_key,
            "label_zh": universe.label_zh,
            "label_en": universe.label_en,
            "currency": universe.currency,
            "as_of": as_of,
            "target_session": target_session,
            "week_as_of": week_as_of,
            "flow_date": flow_date,
            "benchmark": {
                "symbol": universe.benchmark.symbol,
                "code": universe.benchmark.code,
                "zh": universe.benchmark.zh,
                "en": universe.benchmark.en,
                "ret_5d": _finite_float(bench_ret_5d, 2),
                "ret_20d": _finite_float(bench_ret_20d, 2),
                "ret_60d": _finite_float(bench_ret_60d, 2),
            },
            "counts": {
                "total": len(items),
                "quadrants": quadrant_counts,
            },
            "summary_buckets": buckets,
            "items": items,
        }

    asof_candidates = [m["as_of"] for m in markets_payload.values() if m["as_of"]]
    return {
        "schema_version": SECTOR_SCHEMA_VERSION,
        "asof": max(asof_candidates) if asof_candidates else None,
        "generated_at_utc": stamp,
        "methodology": {
            "rrg": {
                "frequency": "weekly_friday",
                "short_ema_weeks": cfg.rrg.short_ema_weeks,
                "long_ema_weeks": cfg.rrg.long_ema_weeks,
                "momentum_ema_weeks": cfg.rrg.momentum_ema_weeks,
                "min_weeks": cfg.rrg.min_weeks,
                "trail_weeks": cfg.rrg.trail_weeks,
            },
            "crowding": {
                "turnover_ma_days": cfg.crowding.turnover_ma_days,
                "rs_ma_days": cfg.crowding.rs_ma_days,
                "percentile_window_days": cfg.crowding.percentile_window_days,
                "min_percentile_days": cfg.crowding.min_percentile_days,
                "turnover_weight": cfg.crowding.turnover_weight,
                "rs_dev_weight": cfg.crowding.rs_dev_weight,
                "hot_threshold": cfg.crowding.hot_threshold,
                "elevated_threshold": cfg.crowding.elevated_threshold,
                "cold_threshold": cfg.crowding.cold_threshold,
            },
        },
        "markets": markets_payload,
    }


def _atomic_write_parquet(df: pd.DataFrame, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as staging:
        staged = Path(staging) / target.name
        df.to_parquet(staged, index=False)
        staged.replace(target)
    return target


def _atomic_write_json(payload: dict, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as staging:
        staged = Path(staging) / target.name
        staged.write_text(json.dumps(payload, allow_nan=False, indent=2, ensure_ascii=False), encoding="utf-8")
        staged.replace(target)
    return target


def run(
    *,
    bronze_path: Path | None = None,
    silver_dir: Path | None = None,
    config_path: Path | str = CONFIG_PATH,
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    """Transform bronze sector ETF daily bars into silver parquets and display.json."""
    cfg = load_config(config_path)
    src_dir = bronze_path.parent if bronze_path else (_cfg.settings.bronze_dir / "sectors")
    daily_file = bronze_path or (src_dir / DAILY_PARQUET_NAME)
    if not daily_file.exists():
        raise FileNotFoundError(f"Missing bronze sector parquet: {daily_file}. Run `finsynapse ingest sectors` first.")

    daily_df = pd.read_parquet(daily_file)
    daily_df["date"] = pd.to_datetime(daily_df["date"]).dt.date

    stamp = generated_at_utc or os.getenv("FINSYNAPSE_EDITION_UTC") or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    sessions = market_desk.closing_sessions(stamp)
    daily_df = _clip_to_sessions(daily_df, sessions)

    cn_flows = None
    flows_file = src_dir / CN_FLOWS_FILENAME
    if flows_file.exists():
        try:
            cn_flows = json.loads(flows_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cn_flows = None

    rrg_parts = [compute_weekly_rrg(daily_df, u, cfg.rrg) for u in cfg.markets.values()]
    crowd_parts = [compute_crowding(daily_df, u, cfg.crowding) for u in cfg.markets.values()]
    rrg_df = (
        pd.concat([p for p in rrg_parts if not p.empty], ignore_index=True)
        if any(not p.empty for p in rrg_parts)
        else pd.DataFrame(columns=RRG_COLUMNS)
    )
    crowding_df = (
        pd.concat([p for p in crowd_parts if not p.empty], ignore_index=True)
        if any(not p.empty for p in crowd_parts)
        else pd.DataFrame(columns=CROWDING_COLUMNS)
    )

    display = build_display(
        daily_df,
        rrg_df,
        crowding_df,
        cfg,
        generated_at_utc=stamp,
        sessions=sessions,
        cn_flows=cn_flows,
    )

    out_dir = (silver_dir or _cfg.settings.silver_dir) / "sectors"
    daily_out = _atomic_write_parquet(crowding_df, out_dir / DAILY_SILVER_NAME)
    rrg_out = _atomic_write_parquet(rrg_df, out_dir / WEEKLY_RRG_NAME)
    display_out = _atomic_write_json(display, out_dir / DISPLAY_FILENAME)
    return {
        "daily_path": str(daily_out),
        "rrg_path": str(rrg_out),
        "display_path": str(display_out),
        "display": display,
    }
