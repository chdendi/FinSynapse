"""Collect close quotes and reported share changes for the A-share ETF sample."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, time
from math import isfinite
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import requests

from finsynapse import config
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
    rows = {}
    for code, row in _sample_rows(detail.get("items")).items():
        exchange = "深交所" if code.startswith("15") else "上交所"
        if row.get("source") != f"{exchange} ETF 规模披露":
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
    """Most recent quote and disclosure at or before the requested session."""
    if session is None:
        return {}
    prior = snapshot.get("prior", {})
    return {
        key: section
        for key in ("quotes", "flows")
        if (section := _latest(prior.get(key, {}), snapshot.get(key, {}), session))
    }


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
    now = datetime.now(SHANGHAI)
    today = now.date().isoformat()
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

    silver_dir = config.settings.silver_dir
    previous = load(silver_dir)
    snapshot, prior = {}, {}
    for key, section in (("quotes", quotes), ("flows", flows)):
        cached = previous.get(key, {})
        if not (updated := _latest(cached, section, today)):
            continue
        snapshot[key] = updated
        older = previous.get("prior", {}).get(key, {})
        for candidate in (cached, archived_quotes if key == "quotes" else {}):
            if candidate and candidate["date"] < updated["date"]:
                older = _latest(older, candidate, today)
        if older and older["date"] < updated["date"]:
            prior[key] = older
    if prior:
        snapshot["prior"] = prior
    if not snapshot:
        raise RuntimeError("No usable ETFTrack quotes or disclosures")

    path = silver_dir / SNAPSHOT_FILENAME
    if snapshot != previous:
        silver_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=silver_dir) as staging:
            staged = Path(staging) / path.name
            staged.write_text(json.dumps(snapshot, allow_nan=False, indent=2), encoding="utf-8")
            staged.replace(path)
    return path
