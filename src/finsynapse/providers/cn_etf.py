"""Collect close quotes and reported share changes for the A-share ETF sample."""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, time
from math import isfinite
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import requests

from finsynapse import config
from finsynapse.providers import etf_direct
from finsynapse.providers.retry import create_session

SOURCE_URL = "https://dog.etftrack.cc.cd/"
SNAPSHOT_FILENAME = "cn_etf_latest.json"
SAMPLE = {
    "510300": ("csi300", "core"),
    "510500": ("csi500", "core"),
    "512100": ("csi1000", "core"),
    "563360": ("csi_a500", "a500"),
    "159915": ("chinext", "growth"),
    "588000": ("star50", "growth"),
}
SHANGHAI = ZoneInfo("Asia/Shanghai")
MARKET_CLOSE = time(15)
TURNOVER_WINDOW = 20
logger = logging.getLogger(__name__)


def _iso_date(value: object) -> str | None:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return float(value)
    return None


def _dict_rows(value: object) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _sample_rows(value: object) -> dict[str, dict]:
    return {code: row for row in _dict_rows(value) if (code := str(row.get("code"))) in SAMPLE}


def _get(session: requests.Session, endpoint: str, **params: str) -> dict:
    try:
        response = session.get(f"{SOURCE_URL}api/{endpoint}", params=params, timeout=(4, 8))
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict) and not payload.get("error"):
            return payload
        logger.warning("ETFTrack %s returned an unexpected payload", endpoint)
    except (requests.RequestException, ValueError) as exc:
        logger.warning("ETFTrack %s unavailable: %s", endpoint, exc)
    return {}


def _is_close_quote(row: dict, as_of: str) -> bool:
    if _iso_date(row.get("date")) != as_of:
        return False
    source_time = row.get("ts")
    if not isinstance(source_time, str) or len(source_time) != 14:
        return False
    try:
        stamp = datetime.strptime(source_time, "%Y%m%d%H%M%S")
    except ValueError:
        return False
    return stamp.date().isoformat() == as_of and stamp.time() >= MARKET_CLOSE


def _quotes(payload: dict, archive: dict, *, live: bool = False) -> dict:
    as_of = _iso_date(payload.get("date" if live else "trade_date"))
    if not as_of:
        return {}

    histories = {}
    for code, row in _sample_rows(archive.get("etfs")).items():
        histories[code] = {
            day: _number(entry.get("amount_yi"))
            for entry in _dict_rows(row.get("hist"))
            if (day := _iso_date(entry.get("date"))) and day < as_of
        }
    days = sorted({day for history in histories.values() for day in history})[-TURNOVER_WINDOW:]

    rows = {}
    for code, row in _sample_rows(payload.get("items" if live else "etfs")).items():
        price = _number(row.get("price"))
        change = _number(row.get("pct"))
        turnover = _number(row.get("amount_yi"))
        if (
            price is None
            or price <= 0
            or change is None
            or turnover is None
            or turnover < 0
            or not _is_close_quote(row, as_of)
        ):
            continue
        history = histories.get(code, {})
        base = [history.get(day) for day in days]
        average = (
            mean(base)
            if len(days) == TURNOVER_WINDOW and all(value is not None and value >= 0 for value in base)
            else 0
        )
        rows[code] = {
            "close": price,
            "change_pct": change,
            "turnover_yi": turnover,
            "turnover_multiple": turnover / average if average > 0 else None,
        }
    return {"date": as_of, "rows": rows} if rows else {}


def _flows(overview: dict, detail: dict) -> dict:
    as_of = _iso_date(overview.get("as_of_date"))
    if not as_of or _iso_date(detail.get("date")) != as_of:
        return {}

    totals = _sample_rows(overview.get("etfs"))
    # New ETFTrack responses redact per-row exchange names. Require the
    # entire basket to be official, with no fallback, baseline or mixed dates.
    coverage = detail.get("coverage") or {}
    size = detail.get("basket_count")
    all_official = (
        isinstance(coverage, dict)
        and isinstance(size, int)
        and size > 0
        and _iso_date(coverage.get("date")) == as_of
        and coverage.get("official") == coverage.get("basket") == len(_dict_rows(detail.get("items"))) == size
        and coverage.get("reference") == coverage.get("baseline") == detail.get("fallback_count") == 0
        and coverage.get("issues") == []
    )
    rows = {}
    for code, row in _sample_rows(detail.get("items")).items():
        exchange = "深交所" if code.startswith("15") else "上交所"
        verified = row.get("source") == "公开数据" and all_official and row.get("baseline") is False
        if not verified and row.get("source") != f"{exchange} ETF 规模披露":
            continue
        shares = _number(totals.get(code, {}).get("shares_yi"))
        change = _number(row.get("delta_yi"))
        if (shares is None or shares <= 0) and change is None:
            continue
        amount = None
        if change == 0:
            amount = 0.0
        elif change is not None:
            side = "buy_amount_yi" if change > 0 else "sell_amount_yi"
            value = _number(row.get(side))
            if value is not None and value > 0:
                amount = value if change > 0 else -value
        rows[code] = {
            "shares_yi": shares if shares is not None and shares > 0 else None,
            "share_change_yi": change,
            "net_flow_yi": amount,
        }
    return {"date": as_of, "rows": rows} if rows else {}


def _valid_sections(snapshot: dict) -> dict:
    return {
        key: section
        for key in ("quotes", "flows")
        if isinstance(section := snapshot.get(key), dict)
        and (as_of := _iso_date(section.get("date"))) is not None
        and as_of == section["date"]
        and isinstance(section.get("rows"), dict)
        and section["rows"]
    }


def load(silver_dir: Path) -> dict:
    path = silver_dir / SNAPSHOT_FILENAME
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("ETF snapshot unreadable: %s", exc)
        return {}
    if not isinstance(snapshot, dict):
        return {}
    sections = _valid_sections(snapshot)
    if isinstance(snapshot.get("prior"), dict) and (prior := _valid_sections(snapshot["prior"])):
        sections["prior"] = prior
    return sections


def snapshot_asof(snapshot: dict, session: str | None) -> dict:
    """Only expose values for the requested session. Keep stale dates as diagnostics."""
    if session is None:
        return {}
    result = {}
    for key in ("quotes", "flows"):
        section = _latest(snapshot.get("prior", {}).get(key, {}), snapshot.get(key, {}), session)
        if section.get("date") == session:
            result[key] = section
        elif section:
            result.setdefault("stale", {})[key] = section["date"]
    return result


def _latest(previous: dict, incoming: dict, today: str) -> dict:
    if previous.get("date", "") > today:
        previous = {}
    if not incoming or incoming["date"] > today or incoming["date"] < previous.get("date", ""):
        return previous
    if incoming["date"] == previous.get("date"):
        return {"date": incoming["date"], "rows": previous["rows"] | incoming["rows"]}
    return incoming


def fetch() -> Path:
    """Update independent quote/disclosure dates, keeping the prior session for T+1 readers."""
    stamp = os.getenv("FINSYNAPSE_EDITION_UTC")
    now = datetime.fromisoformat(stamp).astimezone(SHANGHAI) if stamp else datetime.now(SHANGHAI)
    today = now.date().isoformat()
    silver_dir = config.settings.silver_dir
    previous = load(silver_dir)
    days = etf_direct.sessions(now.date())
    with create_session(
        total_retries=1, status_forcelist=(500, 502, 503, 504), respect_retry_after_header=False
    ) as session:
        archive = _get(session, "dashboard")
        archived_quotes = _quotes(archive, archive)
        quotes = archived_quotes
        after_close = now.weekday() < 5 and now.time() >= MARKET_CLOSE
        if not quotes or (after_close and (quotes["date"] != today or len(quotes["rows"]) < len(SAMPLE))):
            # The live endpoint can supply today's close before the evening archive.
            live = _quotes(_get(session, "live-flow"), archive, live=True)
            quotes = _latest(live, quotes, today)
        overview = _get(session, "flow-overview")
        share_date = _iso_date(overview.get("as_of_date"))
        detail = (
            _get(session, "flow-detail", date=share_date.replace("-", ""), v="3")
            if share_date and share_date <= today
            else {}
        )
        flows = _flows(overview, detail)

    # Merge by session first. A newer after-close quote must not evict
    # yesterday's separate T+1 disclosure or block its recovery.
    history = {"quotes": {}, "flows": {}}

    def add(key: str, section: dict) -> None:
        if section and section["date"] <= today:
            day = section["date"]
            history[key][day] = _latest(history[key].get(day, {}), section, today)

    for key in history:
        add(key, previous.get("prior", {}).get(key, {}))
        add(key, previous.get(key, {}))
    add("quotes", archived_quotes)
    add("quotes", quotes)
    add("flows", flows)

    if days:
        target = days[1]

        def confirmed(key: str) -> int:
            rows = history[key].get(target, {}).get("rows", {})
            field = "close" if key == "quotes" else "net_flow_yi"
            return sum(rows.get(code, {}).get(field) is not None for code in SAMPLE)

        with create_session(total_retries=0) as direct:
            if confirmed("quotes") < len(SAMPLE) or (after_close and quotes.get("date") != today):
                fallback = etf_direct.quotes(direct, SAMPLE, today)
                if fallback:
                    # Prefer richer ETFTrack rows that include the 20-session history.
                    existing = history["quotes"].get(fallback["date"], {}).get("rows", {})
                    fallback["rows"].update(existing)
                    add("quotes", fallback)
            if confirmed("flows") < len(SAMPLE):
                fallback = etf_direct.flows(direct, SAMPLE, days, history["quotes"].get(target, {}))
                if fallback:
                    existing = history["flows"].get(target, {}).get("rows", {})
                    for code, row in existing.items():
                        if row.get("net_flow_yi") is not None:
                            fallback["rows"][code] = row
                    add("flows", fallback)
        for key in history:
            count = confirmed(key)
            if count < len(SAMPLE):
                last = max((day for day in history[key] if day <= target), default="none")
                message = f"ETF {key} {target}: {count}/{len(SAMPLE)} confirmed; last available {last}"
                logger.warning(message)
                if os.getenv("GITHUB_ACTIONS") == "true":
                    print(f"::warning::{message}")
    else:
        logger.warning("No verified mainland session for ETF publication on %s", today)

    snapshot, prior = {}, {}
    for key, by_day in history.items():
        dates = sorted(by_day)
        if dates:
            snapshot[key] = by_day[dates[-1]]
        if len(dates) > 1:
            prior[key] = by_day[dates[-2]]
    if prior:
        snapshot["prior"] = prior
    if not snapshot:
        raise RuntimeError("No usable ETF quotes or disclosures")

    path = silver_dir / SNAPSHOT_FILENAME
    if snapshot != previous:
        silver_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=silver_dir) as staging:
            staged = Path(staging) / path.name
            staged.write_text(json.dumps(snapshot, allow_nan=False, indent=2), encoding="utf-8")
            staged.replace(path)
    return path
