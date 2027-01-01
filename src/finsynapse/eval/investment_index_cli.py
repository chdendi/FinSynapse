"""Local and scheduled entry points for the investment-index backtest."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import pandas as pd
import typer
import yaml

from finsynapse import config as settings_module
from finsynapse.eval.investment_index import (
    CASE_FILENAME,
    DEFAULT_CONFIG,
    PREDICTION,
    TARGET,
    LabelConfig,
    build_cases,
    evaluate_cases,
    temperature_predictions,
)

app = typer.Typer(no_args_is_help=True, help="Build and evaluate the 0–100 investment-index backtest")


@app.command("build")
def build(
    silver_dir: Annotated[Path | None, typer.Option(help="Directory containing macro_daily.parquet")] = None,
    out: Annotated[Path | None, typer.Option(help=f"Parquet path (default: configured silver/{CASE_FILENAME})")] = None,
    label_config: Annotated[Path, typer.Option(help="Versioned outcome definition")] = DEFAULT_CONFIG,
    as_of: Annotated[str | None, typer.Option(help="Price cutoff YYYY-MM-DD (default: latest input close)")] = None,
) -> None:
    """Rebuild all cases from index closes and atomically replace the output."""
    silver = silver_dir or settings_module.settings.silver_dir
    output = out or (settings_module.settings.silver_dir / CASE_FILENAME)
    try:
        config = LabelConfig.load(label_config)
        cutoff = date.fromisoformat(as_of) if as_of is not None else None
        macro = pd.read_parquet(silver / "macro_daily.parquet", columns=["date", "indicator", "value"])
        cases = build_cases(macro, config, as_of=cutoff)
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as staging:
            staged = Path(staging) / output.name
            cases.to_parquet(staged, index=False)
            staged.replace(output)
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        typer.echo(f"[investment-index] {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(f"[investment-index] {config.label_version}, cutoff {cases['as_of'].iloc[0].date()} -> {output}")
    for market, group in cases.groupby("market"):
        matured = int(group[TARGET].count())
        typer.echo(
            f"  {market}: {matured:,} matured, {len(group) - matured:,} pending, "
            f"latest close {group['date'].max().date()}"
        )


def _read_predictions(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path) if path.suffix.lower() == ".csv" else pd.read_parquet(path)
    return frame if PREDICTION in frame else temperature_predictions(frame)


@app.command("evaluate")
def evaluate(
    cases: Annotated[Path | None, typer.Option(help="Investment-index case parquet from build")] = None,
    silver_dir: Annotated[
        Path | None, typer.Option(help="Directory containing temperature or percentile silver")
    ] = None,
    predictions: Annotated[Path | None, typer.Option(help="Candidate score CSV or parquet")] = None,
    weights: Annotated[Path | None, typer.Option(help="Recompute the temperature signal with these weights")] = None,
    baseline: Annotated[
        Path | None, typer.Option(help="Optional reference score or temperature CSV or parquet")
    ] = None,
    out: Annotated[Path | None, typer.Option(help="Also write the report to this JSON path")] = None,
) -> None:
    """Score candidate predictions against matured cases, with optional paired comparison."""
    if predictions is not None and weights is not None:
        raise typer.BadParameter("Choose one of --predictions and --weights")

    silver = silver_dir or settings_module.settings.silver_dir
    case_path = cases or (settings_module.settings.silver_dir / CASE_FILENAME)
    try:
        outcomes = pd.read_parquet(case_path)
        if weights is not None:
            from finsynapse.transform.temperature import WeightsConfig, compute_temperature

            percentiles = pd.read_parquet(silver / "percentile_daily.parquet")
            candidate = temperature_predictions(compute_temperature(percentiles, WeightsConfig.load(weights)))
        else:
            candidate = _read_predictions(predictions or (silver / "temperature_daily.parquet"))

        reference = _read_predictions(baseline) if baseline is not None else None
        result = evaluate_cases(outcomes, candidate, reference)
        report = json.dumps(result, indent=2, allow_nan=False) + "\n"
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=out.parent) as staging:
                staged = Path(staging) / out.name
                staged.write_text(report, encoding="utf-8")
                staged.replace(out)
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        typer.echo(f"[investment-index] {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(report, nl=False)


@app.command("shadow")
def shadow(
    silver_dir: Annotated[Path | None, typer.Option(help="Directory containing macro and temperature silver")] = None,
    cases: Annotated[Path | None, typer.Option(help="Optional investment-index cases parquet")] = None,
    ledger_out: Annotated[Path | None, typer.Option(help="Parquet ledger output path")] = None,
    out: Annotated[Path | None, typer.Option(help="JSON summary output path")] = None,
    as_of: Annotated[str | None, typer.Option(help="Optional cutoff date YYYY-MM-DD")] = None,
) -> None:
    """Compute Shadow Mode Investment Index v2.1 ledger and JSON summary alongside v1."""
    from finsynapse.eval.shadow import SHADOW_LEDGER_FILENAME, SHADOW_SUMMARY_FILENAME, run_shadow

    silver = silver_dir or settings_module.settings.silver_dir
    ledger_path = ledger_out or (silver / SHADOW_LEDGER_FILENAME)
    summary_path = out or (silver / SHADOW_SUMMARY_FILENAME)
    try:
        cutoff = date.fromisoformat(as_of) if as_of is not None else None
        payload = run_shadow(
            silver,
            cases_path=cases,
            ledger_out=ledger_path,
            summary_out=summary_path,
            as_of=cutoff,
        )
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        typer.echo(f"[investment-index shadow] {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
