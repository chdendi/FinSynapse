"""Collect vendor research datasets with their original units and provenance."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import requests

from finsynapse import config as _cfg
from finsynapse.providers.base import FetchRange
from finsynapse.providers.retry import create_session

API_BASE = "https://api.equibles.com/v1"
DAILY_LOOKBACK_DAYS = 365
DEFAULT_TICKERS = "AAPL,MSFT,NVDA"
ECONOMIC_SERIES = ("CPIAUCSL", "CPILFESL", "UNRATE", "FEDFUNDS", "GDP", "DGS10", "BOC-V39079", "STATCAN-V41690973")
COT_CONTRACTS = ("067651", "088691")  # WTI crude oil and gold


class EquiblesProvider:
    def __init__(self, session: requests.Session, api_key: str) -> None:
        self.session = session
        self.api_key = api_key

    def _get(self, path: str, params: dict | None = None, *, optional: bool = False) -> dict:
        response = self.session.get(
            f"{API_BASE}{path}",
            params=params,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=(5, 12),
            allow_redirects=False,
        )
        status = response.status_code
        if status == 401:
            raise RuntimeError("Equibles HTTP 401: check EQUIBLES_API_KEY")
        if status == 429:
            raise RuntimeError("Equibles HTTP 429: daily API quota exhausted (resets at 00:00 UTC)")
        if optional and status in (403, 404):
            return {"data": [], "httpStatus": status}
        if not 200 <= status < 300:
            raise RuntimeError(f"Equibles HTTP {status} for {path}")

        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise RuntimeError(f"Equibles {path} did not return a data array")
        return payload

    def _history(self, path: str, window: dict[str, str], *, optional: bool = False) -> dict:
        """Combine all pages of a dated series, retaining envelope metadata."""
        payload = self._get(path, {**window, "limit": 500}, optional=optional)
        rows = payload["data"]
        page = payload
        while page.get("meta", {}).get("hasMore"):
            if not page["data"]:
                raise RuntimeError(f"Equibles {path} returned an empty page with hasMore=true")
            page = self._get(path, {**window, "limit": 500, "offset": len(rows)}, optional=optional)
            if "httpStatus" in page:
                raise RuntimeError(f"Equibles HTTP {page['httpStatus']} while paging {path}")
            rows.extend(page["data"])
        if "meta" in payload:
            payload["meta"].update(count=len(rows), hasMore=False)
        return payload

    def fetch(self, fetch_range: FetchRange, tickers: tuple[str, ...]) -> dict[str, Any]:
        if fetch_range.start > fetch_range.end:
            raise ValueError("Equibles start date must be on or before the end date")
        window = {"startDate": fetch_range.start.isoformat(), "endDate": fetch_range.end.isoformat()}
        latest = self._get("/prices/latest", {"tickers": ",".join(tickers)})
        if not latest["data"]:
            raise RuntimeError("Equibles returned no latest closes for EQUIBLES_TICKERS")

        datasets = {
            "macro_observations": {
                code: self._history(f"/fred/series/{code}/observations", window, optional=True)
                for code in ECONOMIC_SERIES
            },
            "economic_calendar": {
                "US_CA": self._get(
                    "/fred/calendar",
                    {
                        "startDate": fetch_range.end.isoformat(),
                        "endDate": (fetch_range.end + timedelta(days=30)).isoformat(),
                        "minImportance": "medium",
                        "limit": 500,
                    },
                )
            },
            "cot_history": {code: self._history(f"/cftc/contracts/{code}/positions", window) for code in COT_CONTRACTS},
            "cot_latest": {"all": self._get("/cftc/positions/latest")},
            "latest_prices": {"watchlist": latest},
            "daily_prices": {},
            "financial_statements": {},
            "sec_filings": {},
            "analyst_estimates": {},
            "management_guidance": {},
            "insider_transactions": {},
            "institutional_ownership": {},
            "short_interest": {},
        }
        for ticker in tickers:
            stock = f"/stocks/{ticker}"
            datasets["daily_prices"][ticker] = self._history(f"{stock}/prices", window, optional=True)
            datasets["short_interest"][ticker] = self._history(f"{stock}/short-interest", window, optional=True)
            for statement in ("income", "balance", "cashflow"):
                datasets["financial_statements"][f"{ticker}/{statement}"] = self._get(
                    f"{stock}/financial-statements/{statement}", optional=True
                )
            snapshots = {
                "sec_filings": ("filings", {**window, "limit": 100}),
                "analyst_estimates": ("analyst-estimates", {"limit": 100}),
                "management_guidance": ("guidance", {"maxReleases": 4}),
                "insider_transactions": ("insider-transactions", {**window, "limit": 100}),
                "institutional_ownership": ("institutional-ownership", {"periods": 8}),
            }
            for dataset, (endpoint, params) in snapshots.items():
                datasets[dataset][ticker] = self._get(f"{stock}/{endpoint}", params, optional=True)
        return {"source": "equibles", "history_window": window, "tickers": tickers, "datasets": datasets}


def _watchlist(configured: str) -> tuple[str, ...]:
    tickers = tuple(dict.fromkeys(ticker.strip().upper() for ticker in (configured or DEFAULT_TICKERS).split(",")))
    if len(tickers) > 25 or not all(re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,14}", ticker) for ticker in tickers):
        raise ValueError("EQUIBLES_TICKERS must be a comma-separated list of up to 25 US-listed tickers")
    return tickers


def run(fetch_range: FetchRange, fetch_date: date | None = None) -> tuple[dict[str, int], Path]:
    api_key = _cfg.settings.equibles_api_key.get_secret_value().strip()
    if not api_key:
        raise RuntimeError("EQUIBLES_API_KEY not configured")
    tickers = _watchlist(_cfg.settings.equibles_tickers)
    with create_session(
        total_retries=1, status_forcelist=(500, 502, 503, 504), respect_retry_after_header=False
    ) as session:
        snapshot = EquiblesProvider(session, api_key).fetch(fetch_range, tickers)

    snapshot["fetched_at"] = datetime.now(UTC).isoformat()
    directory = _cfg.settings.bronze_dir / "equibles"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{(fetch_date or date.today()).isoformat()}.json"
    # A failed fetch or write must not replace a previous snapshot from the same day.
    with TemporaryDirectory(dir=directory) as staging:
        staged = Path(staging) / target.name
        staged.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        staged.replace(target)

    counts = {
        dataset: sum(len(payload["data"]) for payload in sources.values())
        for dataset, sources in snapshot["datasets"].items()
    }
    return counts, target
