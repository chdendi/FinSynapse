"""Prospective Shadow Mode ledger for Investment Index v2.1 vs production v1 (100 - overall).

Runs completely decoupled from `config/weights.yaml` and the production Champion-Challenger
gate so live out-of-sample readings accumulate daily alongside full component attribution.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pandas as pd

from finsynapse.eval.investment_index import CASE_FILENAME, PREDICTION, LabelConfig, build_cases, evaluate_cases
from finsynapse.eval.investment_index_v2 import (
    MODEL_VERSION,
    InvestmentIndexV2Config,
    _normalize_date_col,
    build_v1_predictions,
    predict_v2_detailed,
)

SHADOW_SCHEMA_VERSION = "1.0.0"
SHADOW_LEDGER_FILENAME = "investment_index_shadow.parquet"
SHADOW_SUMMARY_FILENAME = "investment_index_shadow.json"

PROMOTION_CRITERIA: dict[str, Any] = {
    "min_prospective_oos_sessions": 252,
    "require_block_bootstrap_ci_gt_zero": True,
    "require_non_negative_cn_delta": True,
    "require_lower_us_drawdown_ic": True,
}


def _round_opt(val: Any, digits: int = 1) -> float | None:
    if val is None or pd.isna(val):
        return None
    f = float(val)
    return round(f, digits) if isfinite(f) else None


def _components_for_row(market: str, row: pd.Series, cfg: InvestmentIndexV2Config) -> list[dict[str, Any]]:
    if market == "us":
        return [
            {
                "id": "us_baa_level_pct",
                "label_zh": "信用利差水平 (BAA10Y 10Y分位)",
                "label_en": "Credit Spread Level (BAA10Y 10Y pct)",
                "weight": round(cfg.us_credit_level_weight, 4),
                "value": _round_opt(row.get("us_baa_level_pct"), 1),
            },
            {
                "id": "us_baa_heal_pct",
                "label_zh": "信用利差修复 (-BAA10Y 63D变化 5Y分位)",
                "label_en": "Credit Spread Healing (-63D BAA10Y 5Y pct)",
                "weight": round(cfg.us_credit_heal_weight, 4),
                "value": _round_opt(row.get("us_baa_heal_pct"), 1),
            },
            {
                "id": "us_sp500_rev_pct",
                "label_zh": "12M 收益反转 (-SP500 252D收益 10Y分位)",
                "label_en": "12M Equity Reversal (-252D S&P 500 10Y pct)",
                "weight": round(cfg.us_mom12_rev_weight, 4),
                "value": _round_opt(row.get("us_sp500_rev_pct"), 1),
            },
        ]
    if market == "hk":
        return [
            {
                "id": "hk_val_inv",
                "label_zh": "逆向估值 (100 - HK估值温度)",
                "label_en": "Contrarian Valuation (100 - HK val temp)",
                "weight": round(cfg.hk_val_weight, 4),
                "value": _round_opt(row.get("hk_val_inv"), 1),
            },
            {
                "id": "hk_liq_inv",
                "label_zh": "逆向流动性 (100 - HK流动性温度)",
                "label_en": "Contrarian Liquidity (100 - HK liq temp)",
                "weight": round(cfg.hk_liq_weight, 4),
                "value": _round_opt(row.get("hk_liq_inv"), 1),
            },
            {
                "id": "hk_pro_sent",
                "label_zh": "顺周期资金情绪 (南向流入 + 低VHSI)",
                "label_en": "Pro-Cyclical Flow/Sentiment (Southbound + calm VHSI)",
                "weight": round(cfg.hk_pro_sent_weight, 4),
                "value": _round_opt(row.get("hk_pro_sent"), 1),
            },
        ]
    return [
        {
            "id": "cn_v1_passthrough",
            "label_zh": "A股保持原逆向温度 (100 - 综合温度)",
            "label_en": "CN Inverse Temperature Passthrough (100 - overall)",
            "weight": 1.0,
            "value": _round_opt(row.get("v1_score"), 1),
        }
    ]


def build_shadow_summary(
    temp_df: pd.DataFrame,
    macro_df: pd.DataFrame,
    *,
    cases_df: pd.DataFrame | None = None,
    as_of: date | None = None,
    generated_at_utc: str | None = None,
    cfg: InvestmentIndexV2Config | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Build daily v1 vs v2.1 shadow ledger DataFrame and JSON summary payload."""
    cfg = cfg or InvestmentIndexV2Config()
    stamp = generated_at_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    detailed = predict_v2_detailed(temp_df, macro_df, cfg=cfg)
    if detailed.empty:
        return detailed, {
            "schema_version": SHADOW_SCHEMA_VERSION,
            "model_version": cfg.model_version,
            "status": "shadow_mode_only",
            "asof": None,
            "generated_at_utc": stamp,
            "promotion_criteria": PROMOTION_CRITERIA,
            "markets": {},
            "scoreboard": {},
        }

    if as_of is not None:
        cutoff = pd.Timestamp(as_of)
        detailed = detailed.loc[detailed["date"] <= cutoff].copy()

    # Evaluate matured historical performance alongside live pending tail
    cases = cases_df
    if cases is None and not macro_df.empty:
        try:
            cases = build_cases(macro_df, LabelConfig.load(), as_of=as_of)
        except ValueError:
            cases = None

    scoreboard: dict[str, Any] = {}
    if cases is not None and not cases.empty:
        c_norm = cases.copy()
        c_norm["date"] = _normalize_date_col(c_norm["date"])
        v1 = build_v1_predictions(temp_df)
        v2 = detailed[["market", "date", PREDICTION]].copy()
        eval_res = evaluate_cases(c_norm, v2, baseline=v1)
        scoreboard = {
            "as_of": eval_res["as_of"],
            "holding_sessions": eval_res["holding_sessions"],
            "overall_v2_rank_ic": _round_opt(eval_res["rank_ic"], 4),
            "overall_rank_ic_delta": _round_opt(eval_res["comparison"]["rank_ic_delta"], 4),
            "by_market": {},
        }
        for m in ("cn", "hk", "us"):
            mb = eval_res["by_market"].get(m)
            if not mb:
                continue
            cmp = mb["comparison"]
            scoreboard["by_market"][m] = {
                "matured_cases": int(mb["matured_cases"]),
                "pending_cases": int(mb["pending_cases"]),
                "paired_cases": int(cmp["paired_cases"]),
                "v1_rank_ic": _round_opt(cmp["baseline_rank_ic"], 4),
                "v2_rank_ic": _round_opt(cmp["candidate_rank_ic"], 4),
                "rank_ic_delta": _round_opt(cmp["rank_ic_delta"], 4),
                "v2_drawdown_ic": _round_opt(mb["drawdown_rank_ic"], 4),
            }

    temp_norm = temp_df.copy()
    if not temp_norm.empty and "date" in temp_norm.columns:
        temp_norm["date"] = _normalize_date_col(temp_norm["date"])
    sub_cols = [c for c in ("valuation", "sentiment", "liquidity") if c in temp_norm.columns]

    markets_out: dict[str, Any] = {}
    latest_dates: list[str] = []
    for market in ("cn", "hk", "us"):
        sub = detailed.loc[detailed["market"] == market].sort_values("date")
        if sub.empty:
            continue
        # Skip partial phantom rows (where only ffilled monthly/single sub-temp exists)
        chosen = sub
        if sub_cols and not temp_norm.empty:
            t_m = temp_norm.loc[temp_norm["market"] == market].copy()
            if as_of is not None:
                t_m = t_m.loc[t_m["date"] <= pd.Timestamp(as_of)]
            if not t_m.empty:
                t_m["_comp"] = t_m[sub_cols].notna().sum(axis=1)
                complete_dates = set(t_m.loc[t_m["_comp"] == t_m["_comp"].max(), "date"])
                complete_sub = sub.loc[sub["date"].isin(complete_dates)]
                if not complete_sub.empty:
                    chosen = complete_sub
        last = chosen.iloc[-1]
        d_iso = pd.Timestamp(last["date"]).date().isoformat()
        latest_dates.append(d_iso)
        v1_val = _round_opt(last["v1_score"], 1)
        v2_val = _round_opt(last[PREDICTION], 1)
        delta_val = _round_opt(last["delta_v2_minus_v1"], 1)
        markets_out[market] = {
            "market": market,
            "date": d_iso,
            "v1_score": v1_val,
            "v2_score": v2_val,
            "delta_v2_minus_v1": delta_val,
            "history_rows": len(sub),
            "components": _components_for_row(market, last, cfg),
        }

    payload: dict[str, Any] = {
        "schema_version": SHADOW_SCHEMA_VERSION,
        "model_version": cfg.model_version,
        "status": "shadow_mode_only",
        "asof": max(latest_dates) if latest_dates else None,
        "generated_at_utc": stamp,
        "note": (
            "Shadow Mode Challenger (zero-tuned equal-weight v2.1) tracked in parallel with v1 "
            "(100 - overall). Does not alter production thermometer weights; descriptive research metric only."
        ),
        "promotion_criteria": PROMOTION_CRITERIA,
        "markets": markets_out,
        "scoreboard": scoreboard,
    }
    return detailed, payload


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as staging:
        staged = Path(staging) / path.name
        staged.write_text(text, encoding="utf-8")
        staged.replace(path)


def _atomic_write_parquet(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as staging:
        staged = Path(staging) / path.name
        df.to_parquet(staged, index=False)
        staged.replace(path)


def run_shadow(
    silver_dir: Path,
    *,
    cases_path: Path | None = None,
    ledger_out: Path | None = None,
    summary_out: Path | None = None,
    as_of: date | None = None,
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    """Run shadow v2.1 computation from a silver directory and persist ledger + JSON summary."""
    macro = pd.read_parquet(silver_dir / "macro_daily.parquet", columns=["date", "indicator", "value"])
    temp = pd.read_parquet(silver_dir / "temperature_daily.parquet")
    resolved_cases = cases_path or (silver_dir / CASE_FILENAME)
    cases_df = pd.read_parquet(resolved_cases) if resolved_cases.is_file() else None

    ledger, payload = build_shadow_summary(
        temp,
        macro,
        cases_df=cases_df,
        as_of=as_of,
        generated_at_utc=generated_at_utc,
    )
    if ledger_out is not None and not ledger.empty:
        _atomic_write_parquet(ledger_out, ledger)
    if summary_out is not None:
        _atomic_write_text(summary_out, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return payload


def load_shadow_summary(silver_dir: Path) -> dict[str, Any] | None:
    """Load persisted shadow JSON summary if present under silver_dir."""
    path = silver_dir / SHADOW_SUMMARY_FILENAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


__all__ = [
    "MODEL_VERSION",
    "PROMOTION_CRITERIA",
    "SHADOW_LEDGER_FILENAME",
    "SHADOW_SCHEMA_VERSION",
    "SHADOW_SUMMARY_FILENAME",
    "build_shadow_summary",
    "load_shadow_summary",
    "run_shadow",
]
