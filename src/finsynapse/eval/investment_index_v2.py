"""Decoupled zero-tuned causal Investment Index v2.1 and rigorous OOS evaluation.

Keeps the core 0-100 Market Thermometer (`config/weights.yaml`) untouched while evaluating a
zero-tuned, 100% causal equal-weight Investment Index v2.1 targeting 252-session risk-adjusted
entry quality (`u = annualized_return - 0.5 * max_drawdown`):

- **CN**: keeps `100 - overall` untouched (strong mean-reversion Rank IC > 0.60).
- **HK**: equal-weight 1/3 composite fixing the sign inversion of `hk_sentiment` (`cn_south_5d` +
  `-hk_vhsi`): `1/3 * (100 - valuation) + 1/3 * (100 - liquidity) + 1/3 * sentiment`.
- **US**: equal-weight 1/3 causal credit/reversal composite replacing drifting PE/CAPE and
  volatility-clustering VIX panic:
    1. `1/3 *` Credit risk-premium level (`us_baa10y_spread` 10Y causal percentile, `+`)
    2. `1/3 *` Credit healing / anti-falling-knife (`-63D RoC of us_baa10y_spread` 5Y causal pct, `+`)
    3. `1/3 *` 12M equity return mean-reversion (`-252D S&P 500 return` 10Y causal pct, `+`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from finsynapse.eval.investment_index import KEYS, PREDICTION, TARGET, evaluate_cases
from finsynapse.eval.metrics import INDEX_MAP

MODEL_VERSION = "v2.1-equal-weight"


@dataclass(frozen=True)
class InvestmentIndexV2Config:
    """Zero-tuned equal-weight causal configuration (weights may be overridden for ablations)."""

    model_version: str = MODEL_VERSION
    # US weights (default: pure 1/3 equal weight across the 3 causal pillars; zero tuned params)
    us_credit_level_weight: float = 1.0 / 3.0
    us_credit_heal_weight: float = 1.0 / 3.0
    us_mom12_rev_weight: float = 1.0 / 3.0
    us_v1_anchor_weight: float = 0.0
    # Causal rolling windows (trading days)
    long_pct_window: int = 2520
    short_pct_window: int = 1260
    min_pct_periods: int = 252
    credit_roc_window: int = 63
    mom_window: int = 252
    # HK weights (default: pure 1/3 equal weight across contrarian val, contrarian liq, pro-cyclical sent)
    hk_val_weight: float = 1.0 / 3.0
    hk_liq_weight: float = 1.0 / 3.0
    hk_pro_sent_weight: float = 1.0 / 3.0
    hk_mom12_rev_weight: float = 0.0


def _normalize_date_col(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series).dt.as_unit("ns").dt.normalize()


def causal_rolling_percentile(series: pd.Series, *, window: int, min_periods: int = 252) -> pd.Series:
    """Strictly causal midpoint empirical rolling percentile on [0, 100]."""
    vals = series.to_numpy(dtype=float)
    out = np.full(len(vals), np.nan, dtype=float)
    for i in range(len(vals)):
        cur = vals[i]
        if not np.isfinite(cur):
            continue
        w = vals[max(0, i - window + 1) : i + 1]
        w = w[np.isfinite(w)]
        if len(w) < min_periods:
            continue
        out[i] = ((w < cur).sum() + 0.5 * (w == cur).sum()) / len(w) * 100.0
    return pd.Series(out, index=series.index, dtype=float)


def build_v1_predictions(temp_df: pd.DataFrame) -> pd.DataFrame:
    """Baseline v1 prediction: pure inverse market temperature (100 - overall)."""
    df = temp_df[["market", "date", "overall"]].dropna(subset=["overall"]).copy()
    df["date"] = _normalize_date_col(df["date"])
    df[PREDICTION] = (100.0 - df["overall"].astype(float)).clip(0.0, 100.0)
    return df[[*KEYS, PREDICTION]].drop_duplicates(KEYS, keep="last").sort_values(KEYS).reset_index(drop=True)


def _series_from_macro(macro: pd.DataFrame, indicator: str) -> pd.Series:
    sub = macro.loc[macro["indicator"] == indicator, ["date", "value"]].dropna().copy()
    if sub.empty:
        return pd.Series(dtype=float)
    sub["date"] = _normalize_date_col(sub["date"])
    sub = sub.drop_duplicates("date", keep="last").sort_values("date")
    return sub.set_index("date")["value"].astype(float)


def predict_v2_detailed(
    temp_df: pd.DataFrame,
    macro_df: pd.DataFrame,
    *,
    external_series: dict[str, pd.Series] | None = None,
    cfg: InvestmentIndexV2Config | None = None,
) -> pd.DataFrame:
    """Compute causal Investment Index v2.1 (0-100) plus transparent per-factor attribution."""
    cfg = cfg or InvestmentIndexV2Config()
    ext = external_series or {}

    temp = temp_df.dropna(subset=["overall"]).copy()
    if temp.empty:
        return pd.DataFrame(columns=[*KEYS, "v1_score", PREDICTION, "delta_v2_minus_v1"])
    temp["date"] = _normalize_date_col(temp["date"])
    temp = temp.drop_duplicates(KEYS, keep="last").sort_values(KEYS)

    sp500 = ext.get("sp500")
    if sp500 is None or sp500.empty:
        sp500 = _series_from_macro(macro_df, "sp500")
    hsi = ext.get("hsi")
    if hsi is None or hsi.empty:
        hsi = _series_from_macro(macro_df, "hsi")
    baa = ext.get("us_baa10y_spread")
    if baa is None or baa.empty:
        baa = _series_from_macro(macro_df, "us_baa10y_spread")
    if baa.empty:
        baa = _series_from_macro(macro_df, "us_hy_oas")

    baa_pct = (
        causal_rolling_percentile(baa, window=cfg.long_pct_window, min_periods=cfg.min_pct_periods)
        if not baa.empty
        else pd.Series(dtype=float)
    )
    baa_heal_pct = (
        causal_rolling_percentile(
            -(baa - baa.shift(cfg.credit_roc_window)),
            window=cfg.short_pct_window,
            min_periods=cfg.min_pct_periods,
        )
        if not baa.empty
        else pd.Series(dtype=float)
    )
    sp_rev_pct = (
        causal_rolling_percentile(
            -(sp500 / sp500.shift(cfg.mom_window) - 1.0),
            window=cfg.long_pct_window,
            min_periods=cfg.min_pct_periods,
        )
        if not sp500.empty
        else pd.Series(dtype=float)
    )
    hsi_rev_pct = (
        causal_rolling_percentile(
            -(hsi / hsi.shift(cfg.mom_window) - 1.0),
            window=cfg.long_pct_window,
            min_periods=cfg.min_pct_periods,
        )
        if not hsi.empty
        else pd.Series(dtype=float)
    )

    parts: list[pd.DataFrame] = []
    for market in sorted(INDEX_MAP):
        sub = temp.loc[temp["market"] == market].copy().sort_values("date").reset_index(drop=True)
        if sub.empty:
            continue

        v1_s = np.clip(100.0 - sub["overall"].to_numpy(dtype=float), 0.0, 100.0)
        out = sub[["market", "date"]].copy()
        out["v1_score"] = v1_s
        out["us_baa_level_pct"] = np.nan
        out["us_baa_heal_pct"] = np.nan
        out["us_sp500_rev_pct"] = np.nan
        out["hk_val_inv"] = np.nan
        out["hk_liq_inv"] = np.nan
        out["hk_pro_sent"] = np.nan
        out["hk_hsi_rev_pct"] = np.nan

        if market == "cn":
            scores = v1_s.copy()
        elif market == "hk":
            val_s = 100.0 - sub["valuation"].fillna(50.0).to_numpy(dtype=float)
            liq_s = 100.0 - sub["liquidity"].fillna(50.0).to_numpy(dtype=float)
            sent_s = sub["sentiment"].fillna(50.0).to_numpy(dtype=float)
            h_rev = (
                hsi_rev_pct.reindex(sub["date"], method="ffill").fillna(50.0).to_numpy(dtype=float)
                if not hsi_rev_pct.empty
                else np.full(len(sub), 50.0)
            )
            w_sum = cfg.hk_val_weight + cfg.hk_liq_weight + cfg.hk_pro_sent_weight + cfg.hk_mom12_rev_weight
            raw = (
                cfg.hk_val_weight * val_s
                + cfg.hk_liq_weight * liq_s
                + cfg.hk_pro_sent_weight * sent_s
                + cfg.hk_mom12_rev_weight * h_rev
            )
            scores = np.clip(raw / w_sum if w_sum > 0 else v1_s, 0.0, 100.0)
            out["hk_val_inv"] = val_s
            out["hk_liq_inv"] = liq_s
            out["hk_pro_sent"] = sent_s
            out["hk_hsi_rev_pct"] = h_rev
        else:  # us
            b_lvl = (
                baa_pct.reindex(sub["date"], method="ffill").fillna(50.0).to_numpy(dtype=float)
                if not baa_pct.empty
                else np.full(len(sub), 50.0)
            )
            b_heal = (
                baa_heal_pct.reindex(sub["date"], method="ffill").fillna(50.0).to_numpy(dtype=float)
                if not baa_heal_pct.empty
                else np.full(len(sub), 50.0)
            )
            m_rev = (
                sp_rev_pct.reindex(sub["date"], method="ffill").fillna(50.0).to_numpy(dtype=float)
                if not sp_rev_pct.empty
                else np.full(len(sub), 50.0)
            )
            w_sum = (
                cfg.us_credit_level_weight
                + cfg.us_credit_heal_weight
                + cfg.us_mom12_rev_weight
                + cfg.us_v1_anchor_weight
            )
            raw = (
                cfg.us_credit_level_weight * b_lvl
                + cfg.us_credit_heal_weight * b_heal
                + cfg.us_mom12_rev_weight * m_rev
                + cfg.us_v1_anchor_weight * v1_s
            )
            scores = np.clip(raw / w_sum if w_sum > 0 else v1_s, 0.0, 100.0)
            out["us_baa_level_pct"] = b_lvl
            out["us_baa_heal_pct"] = b_heal
            out["us_sp500_rev_pct"] = m_rev

        out[PREDICTION] = scores
        out["delta_v2_minus_v1"] = scores - v1_s
        parts.append(out)

    if not parts:
        return pd.DataFrame(columns=[*KEYS, "v1_score", PREDICTION, "delta_v2_minus_v1"])
    return pd.concat(parts, ignore_index=True).sort_values(KEYS).reset_index(drop=True)


def predict_v2(
    temp_df: pd.DataFrame,
    macro_df: pd.DataFrame,
    *,
    external_series: dict[str, pd.Series] | None = None,
    cfg: InvestmentIndexV2Config | None = None,
) -> pd.DataFrame:
    """Compute causal Investment Index v2.1 (0-100) per market and date."""
    detailed = predict_v2_detailed(temp_df, macro_df, external_series=external_series, cfg=cfg)
    if detailed.empty:
        return pd.DataFrame(columns=[*KEYS, PREDICTION])
    return detailed[[*KEYS, PREDICTION]].copy()


def _spearman_np(x: np.ndarray, y: np.ndarray) -> float | None:
    mask = np.isfinite(x) & np.isfinite(y)
    if mask.sum() < 5:
        return None
    sx = pd.Series(x[mask]).rank(method="average")
    sy = pd.Series(y[mask]).rank(method="average")
    if sx.nunique() < 2 or sy.nunique() < 2:
        return None
    corr = float(sx.corr(sy))
    return corr if np.isfinite(corr) else None


def stationary_block_bootstrap(
    pred_cand: np.ndarray,
    pred_base: np.ndarray,
    target: np.ndarray,
    *,
    block_length: int = 252,
    n_boot: int = 300,
    seed: int = 42,
) -> dict[str, Any]:
    """Politis-Romano Stationary Block Bootstrap for paired Rank IC delta under 252d overlap."""
    n = len(target)
    if n < 30:
        return {"n_boot": 0, "delta_mean": None, "delta_ci_low": None, "delta_ci_high": None, "p_delta_gt_0": None}

    rng = np.random.default_rng(seed)
    p_restart = 1.0 / max(1, block_length)
    deltas: list[float] = []

    for _ in range(n_boot):
        idx = np.empty(n, dtype=int)
        pos = int(rng.integers(0, n))
        for t in range(n):
            idx[t] = pos
            pos = int(rng.integers(0, n)) if rng.random() < p_restart else (pos + 1) % n
        ic_c = _spearman_np(pred_cand[idx], target[idx])
        ic_b = _spearman_np(pred_base[idx], target[idx])
        if ic_c is not None and ic_b is not None:
            deltas.append(ic_c - ic_b)

    if not deltas:
        return {"n_boot": 0, "delta_mean": None, "delta_ci_low": None, "delta_ci_high": None, "p_delta_gt_0": None}
    arr = np.asarray(deltas, dtype=float)
    return {
        "n_boot": len(deltas),
        "delta_mean": round(float(arr.mean()), 4),
        "delta_ci_low": round(float(np.quantile(arr, 0.025)), 4),
        "delta_ci_high": round(float(np.quantile(arr, 0.975)), 4),
        "p_delta_gt_0": round(float((arr > 0).mean()), 4),
    }


def non_overlapping_phase_ics(
    frame: pd.DataFrame,
    col: str,
    *,
    stride: int = 252,
    n_phases: int = 12,
    min_samples: int = 5,
) -> dict[str, Any]:
    """Sample non-overlapping 252-session observations across 12 annual starting phases."""
    ordered = frame.sort_values("date").reset_index(drop=True)
    n = len(ordered)
    if n < stride * 2:
        return {"phases": 0, "median_ic": None, "min_ic": None, "max_ic": None}

    step = max(1, stride // n_phases)
    phase_ics: list[float] = []
    for k in range(n_phases):
        offset = k * step
        sub = ordered.iloc[offset::stride]
        if len(sub) < min_samples:
            continue
        ic = _spearman_np(sub[col].to_numpy(dtype=float), sub[TARGET].to_numpy(dtype=float))
        if ic is not None:
            phase_ics.append(ic)

    if not phase_ics:
        return {"phases": 0, "median_ic": None, "min_ic": None, "max_ic": None}
    return {
        "phases": len(phase_ics),
        "median_ic": round(float(np.median(phase_ics)), 4),
        "min_ic": round(float(np.min(phase_ics)), 4),
        "max_ic": round(float(np.max(phase_ics)), 4),
    }


def purged_walk_forward_oos(
    frame: pd.DataFrame,
    col: str,
    *,
    n_folds: int = 4,
    purge: int = 252,
    embargo: int = 21,
) -> dict[str, Any]:
    """Chronological Purged & Embargoed Walk-Forward OOS evaluation."""
    ordered = frame.sort_values("date").reset_index(drop=True)
    n = len(ordered)
    min_train = purge + embargo + 120
    if n < min_train + 60:
        return {"folds": [], "mean_oos_ic": None}

    fold_size = max(60, (n - min_train) // n_folds)
    folds: list[dict[str, Any]] = []
    for k in range(n_folds):
        test_start = min_train + k * fold_size
        test_end = n if k == n_folds - 1 else min(n, test_start + fold_size)
        if test_end - test_start < 30:
            continue
        test_slice = ordered.iloc[test_start:test_end]
        ic = _spearman_np(test_slice[col].to_numpy(dtype=float), test_slice[TARGET].to_numpy(dtype=float))
        folds.append(
            {
                "fold": k + 1,
                "start": str(pd.Timestamp(test_slice["date"].iloc[0]).date()),
                "end": str(pd.Timestamp(test_slice["date"].iloc[-1]).date()),
                "n": len(test_slice),
                "ic": round(ic, 4) if ic is not None else None,
            }
        )
    valid = [f["ic"] for f in folds if f["ic"] is not None]
    return {"folds": folds, "mean_oos_ic": round(float(np.mean(valid)), 4) if valid else None}


def quintile_table(frame: pd.DataFrame, col: str) -> list[dict[str, Any]]:
    """Split predictions into Q1 (lowest/hottest) .. Q5 (highest/most attractive) quintiles."""
    clean = frame.dropna(subset=[col, TARGET, "annualized_return", "max_drawdown"]).copy()
    if len(clean) < 25:
        return []
    ranked = clean[col].rank(method="first")
    clean["q"] = pd.qcut(ranked, 5, labels=["Q1", "Q2", "Q3", "Q4", "Q5"])
    rows: list[dict[str, Any]] = []
    for q in ("Q1", "Q2", "Q3", "Q4", "Q5"):
        sub = clean.loc[clean["q"] == q]
        rows.append(
            {
                "quintile": q,
                "n": len(sub),
                "score_mean": round(float(sub[col].mean()), 1),
                "return_median_pct": round(float(sub["annualized_return"].median() * 100.0), 1),
                "max_dd_median_pct": round(float(sub["max_drawdown"].median() * 100.0), 1),
                "target_mean": round(float(sub[TARGET].mean()), 1),
            }
        )
    return rows


US_CRISIS_SLICES: tuple[tuple[str, str, str], ...] = (
    ("2008 GFC 主跌期", "2008-06-01", "2009-02-28"),
    ("2009 GFC 信用修复底", "2009-03-01", "2009-12-31"),
    ("2011 欧债危机", "2011-08-01", "2011-12-31"),
    ("2015–16 油价/新兴市场回撤", "2015-08-01", "2016-03-31"),
    ("2018 Q4 缩表急跌", "2018-10-01", "2019-01-31"),
    ("2020 COVID 冲击", "2020-02-20", "2020-05-31"),
    ("2021 泡沫高点", "2021-06-01", "2021-12-31"),
    ("2022 加息熊市", "2022-01-01", "2022-10-31"),
    ("2023–24 AI 顺势牛市", "2023-06-01", "2024-12-31"),
)

HK_CRISIS_SLICES: tuple[tuple[str, str, str], ...] = (
    ("2008 GFC 暴跌", "2008-01-01", "2008-10-31"),
    ("2009 复苏底", "2009-03-01", "2009-12-31"),
    ("2015 港股大时代高点", "2015-04-01", "2015-07-31"),
    ("2018 贸易战下行", "2018-06-01", "2018-12-31"),
    ("2021–22 港股价值陷阱", "2021-07-01", "2022-10-31"),
    ("2023 阴跌磨底", "2023-02-01", "2023-12-31"),
    ("2024 港股反转底", "2024-01-01", "2024-09-30"),
)


def audit_crisis_slices(
    cases: pd.DataFrame,
    v2_predictions: pd.DataFrame,
    v1_baseline: pd.DataFrame,
) -> dict[str, list[dict[str, Any]]]:
    """Audit v1 vs v2.1 behavior across major historical crises, value traps, and secular bulls."""
    c_norm = cases.dropna(subset=[TARGET]).copy()
    c_norm["date"] = _normalize_date_col(c_norm["date"])
    v2_norm = v2_predictions.copy()
    v2_norm["date"] = _normalize_date_col(v2_norm["date"])
    v1_norm = v1_baseline.copy()
    v1_norm["date"] = _normalize_date_col(v1_norm["date"])

    mature = c_norm.merge(v2_norm.rename(columns={PREDICTION: "v2"}), on=KEYS, how="inner").merge(
        v1_norm.rename(columns={PREDICTION: "v1"}), on=KEYS, how="inner"
    )

    out: dict[str, list[dict[str, Any]]] = {"us": [], "hk": []}
    for market, slices in (("us", US_CRISIS_SLICES), ("hk", HK_CRISIS_SLICES)):
        m_df = mature.loc[mature["market"] == market]
        for label, start, end in slices:
            sub = m_df.loc[(m_df["date"] >= start) & (m_df["date"] <= end)]
            if sub.empty:
                continue
            v1_mean = float(sub["v1"].mean())
            v2_mean = float(sub["v2"].mean())
            tgt_mean = float(sub[TARGET].mean())
            out[market].append(
                {
                    "label": label,
                    "start": start,
                    "end": end,
                    "n": len(sub),
                    "v1_mean": round(v1_mean, 1),
                    "v2_mean": round(v2_mean, 1),
                    "target_mean": round(tgt_mean, 1),
                    "v1_abs_err": round(abs(v1_mean - tgt_mean), 1),
                    "v2_abs_err": round(abs(v2_mean - tgt_mean), 1),
                    "return_median_pct": round(float(sub["annualized_return"].median() * 100.0), 1),
                    "max_dd_median_pct": round(float(sub["max_drawdown"].median() * 100.0), 1),
                }
            )
    return out


def run_ablation_and_sensitivity(
    cases: pd.DataFrame,
    temp_df: pd.DataFrame,
    macro_df: pd.DataFrame,
) -> list[dict[str, Any]]:
    """Evaluate component ablations and parameter sensitivity perturbations to prove a flat plateau."""
    c_norm = cases.copy()
    c_norm["date"] = _normalize_date_col(c_norm["date"])
    v1 = build_v1_predictions(temp_df)

    configs: list[tuple[str, str, InvestmentIndexV2Config]] = [
        ("v2.1 默认 (US 1/3等权 · HK 1/3等权)", "default", InvestmentIndexV2Config()),
        (
            "US 消融：去除 BAA10Y 水平",
            "us_ablation",
            InvestmentIndexV2Config(us_credit_level_weight=0.0, us_credit_heal_weight=0.5, us_mom12_rev_weight=0.5),
        ),
        (
            "US 消融：去除 BAA10Y 63D 修复（防接飞刀）",
            "us_ablation",
            InvestmentIndexV2Config(us_credit_level_weight=0.5, us_credit_heal_weight=0.0, us_mom12_rev_weight=0.5),
        ),
        (
            "US 消融：去除 12M 收益反转",
            "us_ablation",
            InvestmentIndexV2Config(us_credit_level_weight=0.5, us_credit_heal_weight=0.5, us_mom12_rev_weight=0.0),
        ),
        (
            "US 敏感性：加入 15% v1 锚定（原 v2.0）",
            "us_sensitivity",
            InvestmentIndexV2Config(
                us_credit_level_weight=0.35,
                us_credit_heal_weight=0.25,
                us_mom12_rev_weight=0.25,
                us_v1_anchor_weight=0.15,
            ),
        ),
        ("US 敏感性：信用修复窗口 42D (2M)", "us_sensitivity", InvestmentIndexV2Config(credit_roc_window=42)),
        ("US 敏感性：信用修复窗口 90D (4.5M)", "us_sensitivity", InvestmentIndexV2Config(credit_roc_window=90)),
        ("US 敏感性：信用修复窗口 126D (6M)", "us_sensitivity", InvestmentIndexV2Config(credit_roc_window=126)),
        ("US 敏感性：长期分位窗口 5Y (1260D)", "us_sensitivity", InvestmentIndexV2Config(long_pct_window=1260)),
        (
            "HK 消融：仅估值+流动性 (50/50/0)",
            "hk_ablation",
            InvestmentIndexV2Config(hk_val_weight=0.5, hk_liq_weight=0.5, hk_pro_sent_weight=0.0),
        ),
        (
            "HK 变体：1/4等权加入 HSI 12M 反转（单调 Q5）",
            "hk_variant",
            InvestmentIndexV2Config(
                hk_val_weight=0.25, hk_liq_weight=0.25, hk_pro_sent_weight=0.25, hk_mom12_rev_weight=0.25
            ),
        ),
        (
            "HK 敏感性：偏重估值 (50/30/20)",
            "hk_sensitivity",
            InvestmentIndexV2Config(hk_val_weight=0.5, hk_liq_weight=0.3, hk_pro_sent_weight=0.2),
        ),
    ]

    rows: list[dict[str, Any]] = []
    for label, group, cfg in configs:
        pred = predict_v2(temp_df, macro_df, cfg=cfg)
        res = evaluate_cases(c_norm, pred, baseline=v1)
        us = res["by_market"]["us"]
        hk = res["by_market"]["hk"]
        rows.append(
            {
                "label": label,
                "group": group,
                "us_rank_ic": round(float(us["rank_ic"]), 4) if us["rank_ic"] is not None else None,
                "us_dd_ic": round(float(us["drawdown_rank_ic"]), 4) if us["drawdown_rank_ic"] is not None else None,
                "hk_rank_ic": round(float(hk["rank_ic"]), 4) if hk["rank_ic"] is not None else None,
                "hk_dd_ic": round(float(hk["drawdown_rank_ic"]), 4) if hk["drawdown_rank_ic"] is not None else None,
                "overall_rank_ic": round(float(res["rank_ic"]), 4) if res["rank_ic"] is not None else None,
                "overall_delta": round(float(res["comparison"]["rank_ic_delta"]), 4)
                if res["comparison"]["rank_ic_delta"] is not None
                else None,
            }
        )
    return rows


def evaluate_rigor(
    cases: pd.DataFrame,
    v2_predictions: pd.DataFrame,
    v1_baseline: pd.DataFrame,
    *,
    n_boot: int = 300,
    block_length: int = 252,
) -> dict[str, Any]:
    """Run standard paired evaluation plus block bootstrap, non-overlapping phases, purged OOS, and quintiles."""
    c_norm = cases.copy()
    c_norm["date"] = _normalize_date_col(c_norm["date"])
    v2_norm = v2_predictions.copy()
    v2_norm["date"] = _normalize_date_col(v2_norm["date"])
    v1_norm = v1_baseline.copy()
    v1_norm["date"] = _normalize_date_col(v1_norm["date"])

    standard = evaluate_cases(c_norm, v2_norm, baseline=v1_norm)
    mature = (
        c_norm.dropna(subset=[TARGET])
        .merge(v2_norm.rename(columns={PREDICTION: "v2"}), on=KEYS, how="inner")
        .merge(v1_norm.rename(columns={PREDICTION: "v1"}), on=KEYS, how="inner")
    )

    rigor_by_market: dict[str, Any] = {}
    for market in sorted(INDEX_MAP):
        sub = mature.loc[mature["market"] == market].sort_values("date").reset_index(drop=True)
        if sub.empty:
            continue
        rigor_by_market[market] = {
            "n_paired": len(sub),
            "block_bootstrap": stationary_block_bootstrap(
                sub["v2"].to_numpy(dtype=float),
                sub["v1"].to_numpy(dtype=float),
                sub[TARGET].to_numpy(dtype=float),
                block_length=block_length,
                n_boot=n_boot,
            ),
            "non_overlapping_v1": non_overlapping_phase_ics(sub, "v1"),
            "non_overlapping_v2": non_overlapping_phase_ics(sub, "v2"),
            "purged_oos_v1": purged_walk_forward_oos(sub, "v1"),
            "purged_oos_v2": purged_walk_forward_oos(sub, "v2"),
            "quintiles_v1": quintile_table(sub, "v1"),
            "quintiles_v2": quintile_table(sub, "v2"),
        }

    return {
        "standard": standard,
        "rigor_by_market": rigor_by_market,
        "crisis_slices": audit_crisis_slices(c_norm, v2_norm, v1_norm),
    }
