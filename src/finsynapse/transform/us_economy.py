"""Normalize official US macro observations and build the public display dataset."""

from __future__ import annotations

import base64
import io
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, is_zipfile

import pandas as pd

from finsynapse import config


@dataclass(frozen=True)
class Metric:
    key: str
    series: str
    group: str
    zh: str
    en: str
    unit: str
    frequency: str
    method: str = "level"


METRICS = (
    Metric("real_gdp_growth", "A191RL1Q225SBEA", "growth", "实际 GDP 增速", "Real GDP growth", "% SAAR", "Q"),
    Metric("real_gdp", "GDPC1", "growth", "实际 GDP", "Real GDP", "USD bn (2017)", "Q"),
    Metric("real_consumption", "PCEC96", "growth", "实际个人消费环比", "Real consumption MoM", "%", "M", "mom"),
    Metric("retail_sales", "RSAFS", "growth", "零售销售额环比", "Retail sales MoM", "%", "M", "mom"),
    Metric("industrial_production", "INDPRO", "growth", "工业产出环比", "Industrial production MoM", "%", "M", "mom"),
    Metric("cpi_yoy", "CPIAUCNS", "inflation", "CPI 同比", "CPI YoY", "%", "M", "yoy"),
    Metric("core_cpi_yoy", "CPILFENS", "inflation", "核心 CPI 同比", "Core CPI YoY", "%", "M", "yoy"),
    Metric("cpi_mom", "CPIAUCSL", "inflation", "CPI 环比（季调）", "CPI MoM (SA)", "%", "M", "mom"),
    Metric("core_cpi_mom", "CPILFESL", "inflation", "核心 CPI 环比（季调）", "Core CPI MoM (SA)", "%", "M", "mom"),
    Metric("pce_yoy", "PCEPI", "inflation", "PCE 通胀同比", "PCE inflation YoY", "%", "M", "yoy"),
    Metric("core_pce_yoy", "PCEPILFE", "inflation", "核心 PCE 通胀同比", "Core PCE inflation YoY", "%", "M", "yoy"),
    Metric("unemployment", "UNRATE", "labor", "失业率", "Unemployment rate", "%", "M"),
    Metric("payrolls_change", "PAYEMS", "labor", "非农就业月增量", "Monthly payroll change", "k", "M", "diff"),
    Metric("jobless_claims", "ICSA", "labor", "初请失业金人数", "Initial jobless claims", "k", "W", "thousands"),
    Metric(
        "jobless_claims_4w", "ICSA", "labor", "初请失业金四周均值", "Initial claims 4-week average", "k", "W", "average"
    ),
    Metric("fed_funds", "DFF", "rates", "有效联邦基金利率", "Effective federal funds rate", "%", "D"),
    Metric("fed_lower", "DFEDTARL", "rates", "联邦基金目标下限", "Fed funds target lower bound", "%", "D"),
    Metric("fed_upper", "DFEDTARU", "rates", "联邦基金目标上限", "Fed funds target upper bound", "%", "D"),
    Metric("treasury_2y", "DGS2", "rates", "2 年期美债收益率", "2-year Treasury yield", "%", "D"),
    Metric("treasury_10y", "DGS10", "rates", "10 年期美债收益率", "10-year Treasury yield", "%", "D"),
    Metric("treasury_curve", "T10Y2Y", "rates", "10 年减 2 年期限利差", "10-year less 2-year spread", "pp", "D"),
    Metric("fed_assets", "WALCL", "rates", "美联储总资产", "Federal Reserve assets", "USD tn", "W", "trillions"),
)

GROUPS = {
    "growth": {"zh": "增长与需求", "en": "Growth and demand"},
    "inflation": {"zh": "通胀", "en": "Inflation"},
    "labor": {"zh": "就业", "en": "Labor market"},
    "rates": {"zh": "货币政策与金融条件", "en": "Monetary policy and financial conditions"},
}


def latest_raw(root: Path) -> Path | None:
    return max(root.glob("????-??-??.json"), default=None)


def read_fred(snapshot: dict) -> pd.DataFrame:
    start = pd.Timestamp(snapshot["start_date"])
    cutoff = pd.Timestamp(datetime.fromisoformat(snapshot["fetched_at"]).date())
    output = []
    for group in snapshot["groups"].values():
        body = io.BytesIO(base64.b64decode(group["body_base64"]))
        if is_zipfile(body):
            with ZipFile(body) as archive:
                frames = [pd.read_csv(archive.open(n)) for n in archive.namelist() if n.endswith(".csv")]
        else:
            body.seek(0)
            frames = [pd.read_csv(body)]
        for frame in frames:
            dates = pd.to_datetime(frame.iloc[:, 0], errors="coerce")
            for code in set(group["series"]) & set(frame.columns):
                values = pd.to_numeric(frame[code], errors="coerce")
                output.append(
                    pd.DataFrame({"series": code, "date": dates, "value": values})
                    .dropna()
                    .loc[lambda rows: rows["date"].between(start, cutoff)]
                )
    if not output:
        raise ValueError("FRED archive has no usable US economy observations")
    result = pd.concat(output, ignore_index=True).drop_duplicates(["series", "date"], keep="last")
    expected = {metric.series for metric in METRICS}
    if missing := expected - set(result["series"]):
        raise ValueError(f"FRED archive is missing US economy series: {', '.join(sorted(missing))}")
    return result.sort_values(["series", "date"]).reset_index(drop=True)


def _period_values(values: pd.Series, metric: Metric) -> pd.Series:
    if metric.method in {"mom", "yoy", "diff"}:
        monthly = values.asfreq("MS")
        if metric.method == "diff":
            return monthly.diff()
        return monthly.pct_change(periods=12 if metric.method == "yoy" else 1, fill_method=None) * 100
    if metric.method == "average":
        return values.asfreq("W-SAT").rolling(4, min_periods=4).mean() / 1_000
    if metric.method == "thousands":
        return values / 1_000
    if metric.method == "trillions":
        return values / 1_000_000
    return values


def build_view(observations: pd.DataFrame, fetched_at: str) -> dict:
    result = {group: {"label": label, "metrics": []} for group, label in GROUPS.items()}
    by_series = {
        code: rows.set_index("date")["value"].sort_index() for code, rows in observations.groupby("series", sort=False)
    }
    for metric in METRICS:
        source = by_series.get(metric.series)
        values = _period_values(source, metric) if source is not None else pd.Series(dtype=float)
        values = values.replace([float("inf"), -float("inf")], float("nan"))
        asof = pd.Timestamp(fetched_at).tz_localize(None).normalize()
        tail = values.dropna().tail(2)
        latest = tail.index[-1] if len(tail) else None
        fresh_days = {"D": 7, "W": 17, "M": 70, "Q": 145}[metric.frequency]
        history = [[d.date().isoformat(), round(float(v), 5) if pd.notna(v) else None] for d, v in values.items()]
        result[metric.group]["metrics"].append(
            {
                "id": metric.key,
                "series": metric.series,
                "label": {"zh": metric.zh, "en": metric.en},
                "unit": metric.unit,
                "frequency": metric.frequency,
                "method": metric.method,
                "as_of": latest.date().isoformat() if latest is not None else None,
                "value": round(float(tail.iloc[-1]), 5) if latest is not None else None,
                "previous": round(float(tail.iloc[-2]), 5) if len(tail) > 1 else None,
                "stale": latest is None or (asof - latest).days > fresh_days,
                "history": history,
            }
        )
    return {"as_of": fetched_at, "groups": result}


def public() -> tuple[Path, Path]:
    raw = latest_raw(config.settings.bronze_dir / "us_economy")
    if raw is None:
        raise RuntimeError("Run finsynapse ingest us-economy first")
    snapshot = json.loads(raw.read_text())
    if snapshot["source"] != "fred":
        raise ValueError("Public US economy data must come directly from FRED")
    observations = read_fred(snapshot)
    display = build_view(observations, snapshot["fetched_at"])
    root = config.settings.silver_dir / "us_economy"
    root.mkdir(parents=True, exist_ok=True)
    clean_path, display_path = root / "observations.parquet", root / "display.json"
    with TemporaryDirectory(dir=root) as staging:
        stage = Path(staging)
        observations.assign(source="fred", fetched_at=snapshot["fetched_at"]).to_parquet(
            stage / clean_path.name, index=False
        )
        (stage / display_path.name).write_text(
            json.dumps(display, ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
        (stage / clean_path.name).replace(clean_path)
        (stage / display_path.name).replace(display_path)
    return clean_path, display_path


def private() -> Path:
    root = config.settings.bronze_dir / "equibles"
    raw = latest_raw(root)
    if raw is None:
        raise RuntimeError("Run finsynapse ingest run --source equibles first")
    snapshot = json.loads(raw.read_text())
    records = []
    for code, envelope in snapshot["datasets"]["macro_observations"].items():
        metadata = envelope.get("series", {})
        if metadata.get("countryCode") not in (None, "US") or code.startswith(("BOC-", "STATCAN-")):
            continue
        for row in envelope["data"]:
            records.append(
                {
                    "series": code,
                    "date": row.get("date"),
                    "value": row.get("value"),
                    "unit": metadata.get("units"),
                    "frequency": metadata.get("frequency"),
                    "seasonal_adjustment": metadata.get("seasonalAdjustment"),
                    "upstream": metadata.get("source"),
                }
            )
    frame = pd.DataFrame(
        records, columns=["series", "date", "value", "unit", "frequency", "seasonal_adjustment", "upstream"]
    )
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
    clean = (
        frame.dropna(subset=["date", "value"])
        .sort_values(["series", "date"])
        .drop_duplicates(["series", "date"], keep="last")
    )
    # Keep vendor parquet outside bronze parquet discovery and the public silver artifact.
    output = config.settings.data_dir / "equibles_private" / "us_economy"
    output.mkdir(parents=True, exist_ok=True)
    path = output / raw.with_suffix(".parquet").name
    with TemporaryDirectory(dir=output) as staging:
        staged = Path(staging) / path.name
        clean.assign(source="equibles", fetched_at=snapshot["fetched_at"]).to_parquet(staged, index=False)
        display = Path(staging) / "display.json"
        display.write_text(
            json.dumps(build_view(clean, snapshot["fetched_at"]), ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
        staged.replace(path)
        display.replace(output / display.name)
    return path
