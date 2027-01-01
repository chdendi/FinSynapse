"""Collect daily OHLCV for 30 CN/HK/US sector & theme ETFs plus 3 benchmarks,
and optional T+1 SSE/SZSE share disclosures for the A-share sector basket."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yaml
import yfinance as yf

from finsynapse import config as _cfg
from finsynapse.providers import etf_direct
from finsynapse.providers.retry import create_session

CONFIG_PATH = Path("config/sectors.yaml")
DAILY_PARQUET_NAME = "etf_daily.parquet"
CN_FLOWS_FILENAME = "cn_flows_latest.json"
DEFAULT_LOOKBACK_DAYS = 1500
SHANGHAI = ZoneInfo("Asia/Shanghai")
DAILY_COLUMNS = ["date", "market", "symbol", "code", "close", "adj_close", "volume", "turnover_proxy"]
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BenchmarkSpec:
    symbol: str
    code: str
    zh: str
    en: str


@dataclass(frozen=True)
class SectorETF:
    symbol: str
    code: str
    zh: str
    en: str
    category: str
    style: str


@dataclass(frozen=True)
class MarketUniverse:
    market: str
    label_zh: str
    label_en: str
    currency: str
    benchmark: BenchmarkSpec
    etfs: tuple[SectorETF, ...]

    def all_symbols(self) -> list[str]:
        return [self.benchmark.symbol, *(etf.symbol for etf in self.etfs)]

    def code_map(self) -> dict[str, str]:
        mapping = {self.benchmark.symbol: self.benchmark.code}
        mapping.update({etf.symbol: etf.code for etf in self.etfs})
        return mapping


@dataclass(frozen=True)
class RRGParams:
    short_ema_weeks: int = 10
    long_ema_weeks: int = 26
    momentum_ema_weeks: int = 10
    min_weeks: int = 26
    trail_weeks: int = 6


@dataclass(frozen=True)
class CrowdingParams:
    turnover_ma_days: int = 5
    rs_ma_days: int = 60
    percentile_window_days: int = 756
    min_percentile_days: int = 252
    turnover_weight: float = 0.5
    rs_dev_weight: float = 0.5
    hot_threshold: float = 80.0
    elevated_threshold: float = 65.0
    cold_threshold: float = 20.0


@dataclass(frozen=True)
class SectorsConfig:
    version: int
    rrg: RRGParams
    crowding: CrowdingParams
    markets: dict[str, MarketUniverse]

    @property
    def total_etfs(self) -> int:
        return sum(len(u.etfs) for u in self.markets.values())

    @property
    def total_symbols(self) -> int:
        return sum(len(u.all_symbols()) for u in self.markets.values())


def load_config(path: Path | str = CONFIG_PATH) -> SectorsConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw.get("markets"):
        raise ValueError("sectors.yaml must define a non-empty 'markets' mapping")

    rrg = RRGParams(**raw.get("rrg", {}))
    crowding = CrowdingParams(**raw.get("crowding", {}))
    if abs(crowding.turnover_weight + crowding.rs_dev_weight - 1.0) > 1e-6:
        raise ValueError("crowding weights must sum to 1.0")

    markets: dict[str, MarketUniverse] = {}
    seen_symbols: set[str] = set()
    for market_key, spec in raw["markets"].items():
        bench_raw = spec.get("benchmark")
        if not bench_raw:
            raise ValueError(f"market '{market_key}' missing benchmark")
        benchmark = BenchmarkSpec(
            symbol=str(bench_raw["symbol"]),
            code=str(bench_raw["code"]),
            zh=str(bench_raw["zh"]),
            en=str(bench_raw["en"]),
        )
        etfs_raw = spec.get("etfs") or []
        if not etfs_raw:
            raise ValueError(f"market '{market_key}' must define at least one ETF")
        etfs = tuple(
            SectorETF(
                symbol=str(item["symbol"]),
                code=str(item["code"]),
                zh=str(item["zh"]),
                en=str(item["en"]),
                category=str(item.get("category", "sector")),
                style=str(item.get("style", "growth")),
            )
            for item in etfs_raw
        )
        universe = MarketUniverse(
            market=str(market_key),
            label_zh=str(spec.get("label_zh", market_key.upper())),
            label_en=str(spec.get("label_en", market_key.upper())),
            currency=str(spec.get("currency", "")),
            benchmark=benchmark,
            etfs=etfs,
        )
        for sym in universe.all_symbols():
            if sym in seen_symbols:
                raise ValueError(f"duplicate symbol in sectors.yaml: {sym}")
            seen_symbols.add(sym)
        markets[str(market_key)] = universe

    return SectorsConfig(
        version=int(raw.get("version", 1)),
        rrg=rrg,
        crowding=crowding,
        markets=markets,
    )


def bronze_dir() -> Path:
    return _cfg.settings.bronze_dir / "sectors"


def _extract_ticker_frame(raw: pd.DataFrame, symbol: str, multi: bool) -> pd.DataFrame | None:
    if raw is None or raw.empty:
        return None
    if isinstance(raw.columns, pd.MultiIndex):
        level0 = raw.columns.get_level_values(0)
        if symbol in level0:
            return raw[symbol]
        level1 = raw.columns.get_level_values(1)
        if symbol in level1:
            return raw.xs(symbol, axis=1, level=1)
        return None
    if not multi:
        return raw
    return None


def _parse_download(
    raw: pd.DataFrame,
    universe: MarketUniverse,
    start: date,
    end: date,
) -> pd.DataFrame:
    symbols = universe.all_symbols()
    code_map = universe.code_map()
    multi = len(symbols) > 1
    frames: list[pd.DataFrame] = []

    for symbol in symbols:
        sub = _extract_ticker_frame(raw, symbol, multi=multi)
        if sub is None or sub.empty or "Close" not in sub.columns:
            logger.warning("No OHLCV data returned for %s (%s)", symbol, universe.market)
            continue
        close = pd.to_numeric(sub["Close"], errors="coerce")
        if "Adj Close" in sub.columns:
            adj_close = pd.to_numeric(sub["Adj Close"], errors="coerce").combine_first(close)
        else:
            adj_close = close
        volume = (
            pd.to_numeric(sub["Volume"], errors="coerce")
            if "Volume" in sub.columns
            else pd.Series(np.nan, index=sub.index)
        )
        dates = pd.to_datetime(sub.index, errors="coerce")
        frame = pd.DataFrame(
            {
                "date": dates.date,
                "market": universe.market,
                "symbol": symbol,
                "code": code_map[symbol],
                "close": close.to_numpy(dtype=float),
                "adj_close": adj_close.to_numpy(dtype=float),
                "volume": volume.to_numpy(dtype=float),
            }
        )
        valid_date = pd.Series(dates).notna().to_numpy()
        frame = frame.loc[valid_date].copy()
        frame = frame.loc[
            frame["date"].map(lambda d: d.weekday() < 5 and start <= d <= end)
            & np.isfinite(frame["adj_close"])
            & (frame["adj_close"] > 0)
            & np.isfinite(frame["close"])
            & (frame["close"] > 0)
        ]
        if frame.empty:
            continue
        valid_vol = np.isfinite(frame["volume"]) & (frame["volume"] > 0)
        frame["volume"] = np.where(valid_vol, frame["volume"], np.nan)
        frame["turnover_proxy"] = np.where(valid_vol, frame["close"] * frame["volume"], np.nan)
        frames.append(frame[DAILY_COLUMNS])

    if not frames:
        return pd.DataFrame(columns=DAILY_COLUMNS)
    return pd.concat(frames, ignore_index=True)


def _download_market(
    universe: MarketUniverse,
    start: date,
    end: date,
    *,
    retries: int = 2,
    retry_delay: float = 2.0,
) -> pd.DataFrame:
    symbols = universe.all_symbols()
    # yfinance `end` is exclusive; add 1 day so `end` itself is included.
    end_exclusive = (end + timedelta(days=1)).isoformat()
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            raw = yf.download(
                tickers=symbols,
                start=start.isoformat(),
                end=end_exclusive,
                interval="1d",
                group_by="ticker",
                auto_adjust=False,
                progress=False,
                threads=False,
            )
            parsed = _parse_download(raw, universe, start=start, end=end)
            if not parsed.empty:
                return parsed
            last_exc = RuntimeError(f"Empty parsed frame for market {universe.market}")
        except Exception as exc:  # pragma: no cover - network resilience
            last_exc = exc
        if attempt < retries:
            logger.warning(
                "Retrying sector download for %s (%d/%d): %s",
                universe.market,
                attempt + 1,
                retries,
                last_exc,
            )
            time.sleep(retry_delay * (attempt + 1))
    logger.warning("Sector download failed for %s: %s", universe.market, last_exc)
    return pd.DataFrame(columns=DAILY_COLUMNS)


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


def fetch_daily_bars(
    cfg: SectorsConfig,
    *,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    end: date | None = None,
    out_dir: Path | None = None,
) -> tuple[pd.DataFrame, Path]:
    """Fetch daily OHLCV for all configured markets and incrementally merge into bronze parquet."""
    target_dir = out_dir or bronze_dir()
    target_path = target_dir / DAILY_PARQUET_NAME
    end_date = end or date.today()
    start_date = end_date - timedelta(days=lookback_days)

    existing = pd.DataFrame(columns=DAILY_COLUMNS)
    if target_path.exists():
        try:
            loaded = pd.read_parquet(target_path)
            if set(DAILY_COLUMNS).issubset(loaded.columns):
                loaded = loaded[DAILY_COLUMNS].copy()
                loaded["date"] = pd.to_datetime(loaded["date"]).dt.date
                existing = loaded
        except Exception as exc:
            logger.warning("Ignoring unreadable existing sector parquet %s: %s", target_path, exc)

    fetched_frames: list[pd.DataFrame] = []
    for universe in cfg.markets.values():
        frame = _download_market(universe, start=start_date, end=end_date)
        if not frame.empty:
            fetched_frames.append(frame)

    if not fetched_frames and existing.empty:
        raise RuntimeError("Sector ETF ingest produced no usable OHLCV rows across all markets")

    combined_parts = [df for df in (existing, *fetched_frames) if not df.empty]
    combined = (
        pd.concat(combined_parts, ignore_index=True)
        .drop_duplicates(subset=["market", "symbol", "date"], keep="last")
        .sort_values(["market", "symbol", "date"])
        .reset_index(drop=True)
    )
    # Keep only symbols currently configured so removed tickers don't linger.
    configured = {sym for u in cfg.markets.values() for sym in u.all_symbols()}
    combined = combined.loc[combined["symbol"].isin(configured)].reset_index(drop=True)
    _atomic_write_parquet(combined, target_path)
    return combined, target_path


def _sanitize_flows_rows(raw_rows: dict) -> dict[str, dict]:
    cleaned: dict[str, dict] = {}
    for code, row in raw_rows.items():
        if not isinstance(row, dict):
            continue
        item: dict[str, object] = {}
        for field in ("shares_yi", "share_change_yi", "net_flow_yi", "close", "change_pct", "turnover_yi"):
            val = row.get(field)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and isfinite(val):
                item[field] = float(val)
            elif field in row:
                item[field] = None
        if "source" in row:
            item["source"] = str(row["source"])
        cleaned[str(code)] = item
    return cleaned


def fetch_cn_flows(
    cfg: SectorsConfig,
    *,
    now: datetime | None = None,
    out_dir: Path | None = None,
) -> Path | None:
    """Enrich CN sector ETFs with official SSE/SZSE disclosed shares and estimated net flows."""
    cn_universe = cfg.markets.get("cn")
    if cn_universe is None:
        return None
    target_dir = out_dir or bronze_dir()
    target_path = target_dir / CN_FLOWS_FILENAME

    if now is None:
        stamp = os.getenv("FINSYNAPSE_EDITION_UTC")
        now = datetime.fromisoformat(stamp).astimezone(SHANGHAI) if stamp else datetime.now(SHANGHAI)
    else:
        now = now.astimezone(SHANGHAI)
    today = now.date().isoformat()

    previous: dict = {}
    if target_path.exists():
        try:
            previous = json.loads(target_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}

    codes = {cn_universe.benchmark.code: (cn_universe.benchmark.zh, "benchmark")}
    codes.update({etf.code: (etf.zh, etf.category) for etf in cn_universe.etfs})

    days = etf_direct.sessions(now.date())
    if not days:
        logger.warning("Cannot resolve mainland sessions for CN sector ETF flows on %s", today)
        return target_path if target_path.exists() else None

    try:
        with create_session(total_retries=1, respect_retry_after_header=False) as session:
            quotes = etf_direct.quotes(session, codes, today)
            flows = etf_direct.flows(session, codes, days, quotes)
    except Exception as exc:
        logger.warning("CN sector ETF direct flows failed: %s", exc)
        return target_path if target_path.exists() else None

    snapshot = dict(previous)
    if quotes and quotes.get("rows"):
        new_quotes = {"date": quotes["date"], "rows": _sanitize_flows_rows(quotes["rows"])}
        old_quotes = previous.get("quotes")
        if old_quotes and old_quotes.get("date") and old_quotes["date"] < new_quotes["date"]:
            snapshot.setdefault("prior", {})["quotes"] = old_quotes
        if not old_quotes or new_quotes["date"] >= old_quotes.get("date", ""):
            snapshot["quotes"] = new_quotes
    if flows and flows.get("rows"):
        new_flows = {"date": flows["date"], "rows": _sanitize_flows_rows(flows["rows"])}
        old_flows = previous.get("flows")
        if old_flows and old_flows.get("date") and old_flows["date"] < new_flows["date"]:
            snapshot.setdefault("prior", {})["flows"] = old_flows
        if not old_flows or new_flows["date"] >= old_flows.get("date", ""):
            snapshot["flows"] = new_flows

    if not snapshot.get("quotes") and not snapshot.get("flows"):
        return target_path if target_path.exists() else None

    snapshot["fetched_at_utc"] = now.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
    _atomic_write_json(snapshot, target_path)
    return target_path


def run(
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    end: date | None = None,
    config_path: Path | str = CONFIG_PATH,
) -> dict[str, object]:
    """Run full sector ETF ingestion (daily OHLCV + optional CN official flows)."""
    cfg = load_config(config_path)
    df, parquet_path = fetch_daily_bars(cfg, lookback_days=lookback_days, end=end)
    flows_path = fetch_cn_flows(cfg)

    by_market: dict[str, dict[str, object]] = {}
    for market, universe in cfg.markets.items():
        sub = df.loc[df["market"] == market]
        present = set(sub["symbol"].unique()) if not sub.empty else set()
        expected = set(universe.all_symbols())
        by_market[market] = {
            "symbols_present": len(present),
            "symbols_expected": len(expected),
            "missing": sorted(expected - present),
            "rows": len(sub),
            "max_date": str(sub["date"].max()) if not sub.empty else None,
        }

    return {
        "parquet_path": str(parquet_path),
        "flows_path": str(flows_path) if flows_path else None,
        "total_rows": len(df),
        "markets": by_market,
    }
