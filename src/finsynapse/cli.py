from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

import typer

from finsynapse.eval.investment_index_cli import app as investment_index_app
from finsynapse.ingest.equibles_commands import app as equibles_app
from finsynapse.providers.akshare_cn import run as run_akshare_cn
from finsynapse.providers.akshare_flow import run as run_akshare_flow
from finsynapse.providers.akshare_hk import run as run_akshare_hk
from finsynapse.providers.base import FetchRange
from finsynapse.providers.csindex import run as run_csindex
from finsynapse.providers.equibles import DAILY_LOOKBACK_DAYS as EQUIBLES_LOOKBACK_DAYS
from finsynapse.providers.equibles import run as run_equibles
from finsynapse.providers.fred import run as run_fred
from finsynapse.providers.hkma import run as run_hkma_monetary_base
from finsynapse.providers.hsi_monthly_valuation import run as run_hsi_monthly_valuation
from finsynapse.providers.multpl import run as run_multpl
from finsynapse.providers.treasury_dts import run as run_treasury_dts
from finsynapse.providers.treasury_real_yield import run as run_treasury_real_yield
from finsynapse.providers.treasury_yield_curve import run as run_treasury_yield_curve
from finsynapse.providers.yale_shiller import run as run_yale_shiller
from finsynapse.providers.yfinance_hk import run as run_yfinance_hk
from finsynapse.providers.yfinance_macro import run as run_yfinance_macro

app = typer.Typer(add_completion=False, no_args_is_help=True, help="FinSynapse CLI")
ingest_app = typer.Typer(no_args_is_help=True, help="Ingest raw data into bronze layer")
transform_app = typer.Typer(no_args_is_help=True, help="Transform bronze -> silver layer")
dashboard_app = typer.Typer(no_args_is_help=True, help="Local Streamlit app + static HTML for GH Pages")
notify_app = typer.Typer(no_args_is_help=True, help="State-change push notifications (Bark / Telegram)")
report_app = typer.Typer(no_args_is_help=True, help="LLM-narrated daily macro briefs (Phase 3)")
warehouse_app = typer.Typer(no_args_is_help=True, help="Persistent DuckDB warehouse for daily data accumulation")
context_app = typer.Typer(no_args_is_help=True, help="Agent-ready deterministic research context helpers")
app.add_typer(ingest_app, name="ingest")
app.add_typer(transform_app, name="transform")
app.add_typer(dashboard_app, name="dashboard")
app.add_typer(notify_app, name="notify")
app.add_typer(report_app, name="report")
app.add_typer(warehouse_app, name="warehouse")
app.add_typer(context_app, name="context")
app.add_typer(investment_index_app, name="investment-index")
ingest_app.add_typer(equibles_app, name="equibles")


SOURCES = {
    "yfinance_macro": run_yfinance_macro,
    "csindex": run_csindex,
    "yfinance_hk": run_yfinance_hk,
    "multpl": run_multpl,
    "yale_shiller": run_yale_shiller,
    "fred": run_fred,
    "treasury_real_yield": run_treasury_real_yield,
    "treasury_yield_curve": run_treasury_yield_curve,
    "treasury_dts": run_treasury_dts,
    "hkma_monetary_base": run_hkma_monetary_base,
    "hsi_monthly_valuation": run_hsi_monthly_valuation,
    "akshare_cn": run_akshare_cn,
    "akshare_hk": run_akshare_hk,
    "akshare_flow": run_akshare_flow,
    "equibles": run_equibles,
}

MANUAL_INGEST_SOURCES: dict[str, str] = {}


@ingest_app.command("run")
def ingest_run(
    source: str = typer.Option(..., "--source", "-s", help=f"One of: {list(SOURCES)}"),
    lookback_days: int = typer.Option(30, "--lookback-days", help="Days of history to fetch"),
    end: str | None = typer.Option(None, "--end", help="End date YYYY-MM-DD (default: today)"),
) -> None:
    if source not in SOURCES:
        raise typer.BadParameter(f"unknown source '{source}'. valid: {list(SOURCES)}")

    end_date = date.fromisoformat(end) if end else date.today()
    start_date = end_date - timedelta(days=lookback_days)
    fr = FetchRange(start=start_date, end=end_date)

    typer.echo(f"[ingest] source={source} range={start_date}..{end_date}")
    result, path = SOURCES[source](fr)
    if isinstance(result, dict):
        typer.echo(f"[ingest] wrote {sum(result.values()):,} rows -> {path}")
        for dataset, count in result.items():
            typer.echo(f"  {dataset}: {count:,} rows")
    else:
        typer.echo(f"[ingest] wrote {len(result):,} rows -> {path}")
        typer.echo(result.groupby("indicator")["value"].agg(["count", "min", "max"]).to_string())


@ingest_app.command("all")
def ingest_all(
    lookback_days: int = typer.Option(5500, "--lookback-days", help="Days of history (default 15Y)"),
    skip_source: Annotated[
        list[str] | None, typer.Option("--skip-source", help="Exclude a source from this run")
    ] = None,
) -> None:
    """Run configured sources. Skip sources whose API key is absent."""
    from finsynapse.config import settings

    excluded = set(skip_source or [])
    if unknown := excluded - SOURCES.keys():
        raise typer.BadParameter(f"unknown sources: {', '.join(sorted(unknown))}", param_hint="--skip-source")

    end_date = date.today()
    start_date = end_date - timedelta(days=lookback_days)
    fr = FetchRange(start=start_date, end=end_date)
    typer.echo(f"[ingest all] range={start_date}..{end_date}")

    succeeded = 0
    skipped = 0
    failed = 0
    missing_keys = {}
    if not settings.fred_api_key:
        missing_keys["fred"] = "FRED_API_KEY"
    if not settings.equibles_api_key.get_secret_value().strip():
        missing_keys["equibles"] = "EQUIBLES_API_KEY"
    for name, fn in SOURCES.items():
        if name in excluded:
            typer.echo(f"  - {name}: SKIPPED (collected separately)")
            skipped += 1
            continue
        if name in missing_keys:
            typer.secho(f"  - {name}: SKIPPED ({missing_keys[name]} not set)", fg=typer.colors.YELLOW)
            skipped += 1
            continue
        if name in MANUAL_INGEST_SOURCES:
            typer.secho(f"  - {name}: SKIPPED ({MANUAL_INGEST_SOURCES[name]})", fg=typer.colors.YELLOW)
            skipped += 1
            continue
        try:
            source_range = fr
            if name == "equibles":
                source_range = FetchRange(
                    start=max(start_date, end_date - timedelta(days=EQUIBLES_LOOKBACK_DAYS)), end=end_date
                )
            result, path = fn(source_range)
            rows = sum(result.values()) if isinstance(result, dict) else len(result)
            typer.secho(f"  ✓ {name}: {rows:,} rows -> {path}", fg=typer.colors.GREEN)
            succeeded += 1
        except Exception as exc:
            typer.secho(f"  ✗ {name}: {type(exc).__name__}: {exc}", fg=typer.colors.RED)
            failed += 1

    typer.echo(f"\n[ingest all] {succeeded} ok, {skipped} skipped, {failed} failed")
    # Exit non-zero only when more than half of attempted (non-skipped) sources
    # failed. One flaky upstream shouldn't break the whole workflow, but a
    # systemic outage should — so the workflow's failure-issue step fires.
    attempted = succeeded + failed
    if attempted > 0 and failed * 2 > attempted:
        typer.secho(f"FATAL: majority of sources failed ({failed}/{attempted})", fg=typer.colors.RED)
        raise typer.Exit(code=1)


@transform_app.command("run")
def transform_run(
    layer: str = typer.Option(
        "all",
        "--layer",
        "-l",
        help="silver | percentile | health | temperature | divergence | all",
    ),
) -> None:
    """Run silver-layer transforms in dependency order."""
    from finsynapse.transform.divergence import compute_divergence, write_silver_divergence
    from finsynapse.transform.health_check import check, write_health_log
    from finsynapse.transform.normalize import collect_bronze, derive_indicators, write_silver_macro
    from finsynapse.transform.percentile import compute_percentiles, write_silver_percentile
    from finsynapse.transform.temperature import compute_temperature, write_silver_temperature

    macro = collect_bronze()
    macro = derive_indicators(macro)
    typer.echo(f"[bronze] collected {len(macro):,} rows across {macro['indicator'].nunique()} indicators")

    if layer in ("health", "all"):
        clean, issues = check(macro)
        path = write_health_log(issues)
        n_fail = sum(1 for i in issues if i.severity == "fail")
        n_warn = sum(1 for i in issues if i.severity == "warn")
        typer.echo(f"[health] kept {len(clean):,} rows; {n_fail} fail, {n_warn} warn -> {path}")
        macro = clean

    if layer in ("silver", "all"):
        path = write_silver_macro(macro)
        typer.echo(f"[silver] wrote -> {path}")

    if layer in ("percentile", "temperature", "all"):
        pct = compute_percentiles(macro)
        path = write_silver_percentile(pct)
        typer.echo(f"[percentile] {len(pct):,} rows -> {path}")

        if layer in ("temperature", "all"):
            temp = compute_temperature(pct)
            path = write_silver_temperature(temp)
            typer.echo(f"[temperature] {len(temp):,} rows -> {path}")
            if not temp.empty:
                latest = temp.sort_values("date").groupby("market").tail(1)
                typer.echo(
                    latest[
                        ["date", "market", "overall", "valuation", "sentiment", "liquidity", "data_quality"]
                    ].to_string(index=False)
                )

    if layer in ("divergence", "all"):
        div = compute_divergence(macro)
        path = write_silver_divergence(div)
        typer.echo(f"[divergence] {len(div):,} rows -> {path}")
        if not div.empty:
            today_div = div[div["is_divergent"]].sort_values("date").tail(5)
            if not today_div.empty:
                typer.echo("recent divergences:")
                typer.echo(today_div[["date", "pair_name", "strength", "description"]].to_string(index=False))


@ingest_app.command("us-economy")
def ingest_us_economy() -> None:
    """Archive official FRED CSV data for the US economy page."""
    from finsynapse.providers.us_economy import fetch

    typer.echo(f"[US economy] archived -> {fetch()}")


@ingest_app.command("cn-etf")
def ingest_cn_etf() -> None:
    """Refresh the dashboard's A-share broad-market ETF snapshot."""
    from finsynapse.providers.cn_etf import fetch

    try:
        path = fetch()
    except RuntimeError as exc:
        typer.echo(f"[CN ETF] {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"[CN ETF] snapshot -> {path}")


@ingest_app.command("market-observations")
def ingest_market_observations() -> None:
    """Collect exchange financing and BLS macro observations."""
    from finsynapse.providers.market_observations import run

    count, path = run()
    typer.echo(f"[observations] {count} rows -> {path}")


@ingest_app.command("sectors")
def ingest_sectors(
    lookback_days: int = typer.Option(1500, "--lookback-days", help="Calendar days of OHLCV history to fetch"),
    end: str | None = typer.Option(None, "--end", help="End date YYYY-MM-DD (default: today)"),
) -> None:
    """Collect daily OHLCV for 30 CN/HK/US sector & theme ETFs and CN official share disclosures."""
    from finsynapse.providers.sectors import run

    end_date = date.fromisoformat(end) if end else None
    summary = run(lookback_days=lookback_days, end=end_date)
    typer.echo(f"[sectors] wrote {summary['total_rows']:,} rows -> {summary['parquet_path']}")
    for market, stats in summary["markets"].items():
        missing = f" missing={stats['missing']}" if stats["missing"] else ""
        typer.echo(
            f"  {market.upper()}: {stats['symbols_present']}/{stats['symbols_expected']} symbols "
            f"({stats['rows']:,} rows, max={stats['max_date']}){missing}"
        )
    if summary.get("flows_path"):
        typer.echo(f"[sectors] CN flows -> {summary['flows_path']}")


@transform_app.command("us-economy")
def transform_us_economy(equibles: bool = typer.Option(False, "--equibles")) -> None:
    """Build public US economy data or clean the private Equibles snapshot."""
    from finsynapse.transform import us_economy

    paths = (us_economy.private(),) if equibles else us_economy.public()
    for path in paths:
        typer.echo(f"[US economy] wrote -> {path}")


@transform_app.command("sectors")
def transform_sectors() -> None:
    """Compute weekly RRG rotation and 3Y composite crowding for CN/HK/US sector ETFs."""
    from finsynapse.transform import sectors

    result = sectors.run()
    typer.echo(f"[sectors] daily -> {result['daily_path']}")
    typer.echo(f"[sectors] rrg   -> {result['rrg_path']}")
    typer.echo(f"[sectors] view  -> {result['display_path']}")
    for market, m in result["display"]["markets"].items():
        buckets = m["summary_buckets"]
        typer.echo(
            f"  {market.upper()} (as_of={m['as_of']}, week={m['week_as_of']}): "
            f"total={m['counts']['total']} golden={len(buckets['golden_watch'])} "
            f"overheated={len(buckets['overheated_warning'])} cold={len(buckets['contrarian_cold'])}"
        )


@dashboard_app.command("serve")
def dashboard_serve(
    port: int = typer.Option(8501, "--port", "-p"),
) -> None:
    """Run the Streamlit app locally for interactive exploration."""
    import subprocess
    import sys
    from pathlib import Path

    app_path = Path(__file__).parent / "dashboard" / "app.py"
    cmd = [sys.executable, "-m", "streamlit", "run", str(app_path), "--server.port", str(port)]
    typer.echo(f"[dashboard] launching streamlit on http://localhost:{port}")
    subprocess.run(cmd, check=False)


@dashboard_app.command("render")
def dashboard_render(
    out_dir: str = typer.Option(
        "dist", "--out-dir", "-o", help="Output directory (default zh -> index.html, en -> en.html)"
    ),
) -> None:
    """Render bilingual static HTML dashboard for GitHub Pages."""
    from pathlib import Path

    from finsynapse.dashboard.render_static import render

    paths = render(Path(out_dir))
    for p in paths:
        typer.secho(f"[dashboard] rendered -> {p} ({p.stat().st_size:,} bytes)", fg=typer.colors.GREEN)


@transform_app.command("drift")
def transform_drift(
    threshold: float = typer.Option(15.0, "--threshold", "-t", help="Temperature change threshold in degrees"),
) -> None:
    """Compare latest temperature vs prior day for abrupt changes."""
    import pandas as pd

    from finsynapse import config as _cfg
    from finsynapse.transform.version import drift_check

    silver = _cfg.settings.silver_dir
    temp_path = silver / "temperature_daily.parquet"
    if not temp_path.exists():
        typer.echo("[drift] no temperature data yet — run `transform run` first")
        return

    temp = pd.read_parquet(temp_path)
    if temp.empty:
        typer.echo("[drift] temperature data is empty")
        return

    temp["date"] = pd.to_datetime(temp["date"])
    dates = sorted(temp["date"].unique())
    if len(dates) < 2:
        typer.echo("[drift] only one date of data — need at least 2")
        return

    yesterday = temp[temp["date"] == dates[-2]]
    today = temp[temp["date"] == dates[-1]]

    alerts = drift_check(today, yesterday, threshold=threshold)
    if not alerts:
        typer.echo(f"[drift] ✓ no changes exceeding {threshold}°")
    else:
        for a in alerts:
            color = typer.colors.RED if a["alert"] == "zone_crossing" else typer.colors.YELLOW
            typer.secho(
                f"[drift] {a['market'].upper()}: {a['yesterday_temp']:.1f}° -> {a['today_temp']:.1f}° "
                f"(Δ{a['delta']:+.1f}°) [{a['alert']}]",
                fg=color,
            )


@notify_app.command("check")
def notify_check() -> None:
    """Detect zone crossings + sub-temp extremes vs yesterday; push if any.

    Designed to run as the last step of the daily CI workflow. Silent when
    no changes (no false-alarm fatigue). Always exits 0 so a missing notify
    channel never fails the workflow.
    """
    from finsynapse.notify.dispatch import dispatch
    from finsynapse.notify.state import detect_changes

    events = detect_changes()
    typer.echo(f"[notify] {len(events)} event(s) detected")
    for e in events:
        typer.echo(f"  - {e.summary}")

    result = dispatch(events)
    typer.echo(
        f"[notify] bark: {result.bark_status or '—'} ({result.bark_skipped_reason or 'sent'}) | "
        f"telegram: {result.telegram_status or '—'} ({result.telegram_skipped_reason or 'sent'})"
    )


@notify_app.command("test")
def notify_test() -> None:
    """Send a test message on every configured channel — for first-time setup."""
    from finsynapse.notify.dispatch import send_bark, send_telegram

    title = "🌡️ FinSynapse test"
    body = "通道连通性测试 / connectivity check."
    bark_status, bark_err = send_bark(title, body)
    tg_status, tg_err = send_telegram(f"*{title}*\n{body}")
    typer.echo(f"bark:     {bark_status or '—'}  {bark_err or 'ok'}")
    typer.echo(f"telegram: {tg_status or '—'}  {tg_err or 'ok'}")


@report_app.command("brief")
def report_brief(
    provider: str = typer.Option(
        "auto",
        "--provider",
        "-p",
        help="LLM provider: auto | ollama | deepseek | anthropic. 'auto' tries ollama -> deepseek -> anthropic; falls back to deterministic template if all fail.",
    ),
    model: str | None = typer.Option(None, "--model", "-m", help="Override model id (provider-specific)"),
) -> None:
    """Generate today's macro brief into data/gold/brief/YYYY-MM-DD.md."""
    from finsynapse.report.brief import generate

    path, llm = generate(provider=provider, model=model)
    color = typer.colors.GREEN if llm.provider != "template" else typer.colors.YELLOW
    typer.secho(
        f"[brief] wrote {path} ({path.stat().st_size:,} bytes) via {llm.provider}"
        + (f" / {llm.model}" if llm.model else ""),
        fg=color,
    )
    if llm.error:
        typer.secho(f"[brief] LLM fallback reason: {llm.error}", fg=typer.colors.YELLOW)


# ---------------------------------------------------------------------------
# warehouse
# ---------------------------------------------------------------------------


@warehouse_app.command("append")
def warehouse_append(
    db_path: str | None = typer.Option(
        None, "--db-path", help="DuckDB path (default: data/warehouse/finsynapse.duckdb)"
    ),
    silver_dir: str | None = typer.Option(None, "--silver-dir", help="Silver directory (default: data/silver)"),
) -> None:
    """Append today's silver parquet data into the persistent warehouse.

    Idempotent: rows already present (same date + key) are skipped.
    Run this daily after `transform run` to accumulate a multi-year
    local database.
    """
    from finsynapse.warehouse.store import Warehouse

    wh = Warehouse(db_path=db_path)
    try:
        results = wh.append_all(silver_dir=silver_dir)
        for r in results:
            if r["status"] == "appended":
                typer.secho(
                    f"  ✓ {r['table']}: +{r['new_rows']} rows (total {r['total_rows']:,}, "
                    f"{r['min_date']}..{r['max_date']})",
                    fg=typer.colors.GREEN,
                )
            elif r["status"] == "skipped":
                typer.secho(f"  - {r['table']}: {r.get('reason', 'skipped')}", fg=typer.colors.YELLOW)
            else:
                typer.secho(f"  ✗ {r['table']}: {r.get('reason', 'error')}", fg=typer.colors.RED)
    finally:
        wh.close()


@warehouse_app.command("status")
def warehouse_status(
    db_path: str | None = typer.Option(None, "--db-path", help="DuckDB path"),
) -> None:
    """Show row counts and date ranges for every table in the warehouse."""
    from finsynapse.warehouse.store import Warehouse

    wh = Warehouse(db_path=db_path)
    try:
        df = wh.status()
        if df.empty:
            typer.echo("Warehouse is empty. Run `warehouse append` first.")
        else:
            typer.echo(df.to_string(index=False))
    finally:
        wh.close()


@warehouse_app.command("rebuild")
def warehouse_rebuild(
    db_path: str | None = typer.Option(None, "--db-path", help="DuckDB path"),
    silver_dir: str | None = typer.Option(None, "--silver-dir", help="Silver directory"),
) -> None:
    """Full rebuild: drop all tables and re-insert from current silver layer.

    Use when silver data was rebuilt with corrected/updated upstream values.
    """
    from finsynapse.warehouse.store import Warehouse

    wh = Warehouse(db_path=db_path)
    try:
        results = wh.rebuild_all(silver_dir=silver_dir)
        for r in results:
            typer.secho(f"  ✓ {r['table']}: {r.get('total_rows', 0):,} rows", fg=typer.colors.GREEN)
    finally:
        wh.close()


@context_app.command("pack")
def context_pack(
    market: str = typer.Option("all", "--market", "-m", help="all | cn | hk | us"),
    ticker: str | None = typer.Option(None, "--ticker", "-t", help="Optional ticker filter for existing reports"),
    industry: str | None = typer.Option(None, "--industry", "-i", help="Optional industry keyword filter"),
    offline: bool = typer.Option(False, "--offline", help="Read local files only without remote fallback"),
) -> None:
    """Output a concise (<1.5k tokens) deterministic Markdown research context pack."""
    from finsynapse.mcp_server import PUBLIC_API_BASE, pack_research_context

    md = pack_research_context(
        market=market,
        ticker=ticker,
        industry=industry,
        remote_base=None if offline else PUBLIC_API_BASE,
    )
    typer.echo(md, nl=False)


@app.command("mcp")
def mcp_serve(
    offline: bool = typer.Option(False, "--offline", help="Disable remote GitHub Pages API fallback"),
) -> None:
    """Start the zero-dependency read-only FinSynapse MCP server over stdio."""
    from finsynapse.mcp_server import PUBLIC_API_BASE, serve_stdio

    serve_stdio(remote_base=None if offline else PUBLIC_API_BASE)


if __name__ == "__main__":
    app()
