"""Independent ETF inputs for runners that cannot reach ETFTrack."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from math import isfinite

import exchange_calendars
import requests

from finsynapse.providers.market_observations import SSE, SZSE, _json

logger = logging.getLogger(__name__)


def sessions(today: date) -> tuple[str, str] | None:
    """Previous two confirmed mainland sessions, excluding the Beijing edition day."""
    try:
        calendar = exchange_calendars.get_calendar(
            "XSHG", start=today - timedelta(days=30), end=today - timedelta(days=1)
        )
    except ValueError:
        return None
    dates = calendar.sessions
    return dates[-2].date().isoformat(), dates[-1].date().isoformat()


def quotes(session: requests.Session, codes: dict, today: str) -> dict:
    symbols = ",".join(("sz" if code.startswith("15") else "sh") + code for code in codes)
    try:
        response = session.get(f"https://qt.gtimg.cn/q={symbols}", timeout=(4, 8))
        response.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("ETF close unavailable: %s", exc)
        return {}
    rows = {}
    for line in response.content.decode("gbk", errors="replace").splitlines():
        parts = line.split("~")
        if len(parts) < 38 or parts[2] not in codes:
            continue
        stamp = parts[30]
        if len(stamp) != 14 or not stamp.isdigit() or stamp[8:] < "150000":
            continue
        try:
            day = datetime.strptime(stamp, "%Y%m%d%H%M%S").date()
            price, change, amount = float(parts[3]), float(parts[32]), float(parts[37]) / 10000
        except ValueError:
            continue
        if (
            day.isoformat() > today
            or day.weekday() >= 5
            or price <= 0
            or amount < 0
            or not all(map(isfinite, (price, change, amount)))
        ):
            continue
        rows.setdefault(day.isoformat(), {})[parts[2]] = {
            "close": price,
            "change_pct": change,
            "turnover_yi": amount,
            "turnover_multiple": None,
            "source": "Tencent",
        }
    if not rows:
        return {}
    latest = max(rows)
    return {"date": latest, "rows": rows[latest]}


def _shares(value: str) -> float:
    # Both exchange reports use 10,000 shares. Store hundreds of millions.
    shares = float(str(value).replace(",", "")) / 10000
    if not isfinite(shares) or shares <= 0:
        raise ValueError("invalid disclosed shares")
    return shares


def flows(session: requests.Session, codes: dict, days: tuple[str, str], prices: dict) -> dict:
    previous, target = days
    totals = {day: {} for day in days}
    for day in days:
        try:
            report = _json(
                session,
                f"{SSE}/commonQuery.do",
                {
                    "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
                    "STAT_DATE": day,
                    "isPagination": "true",
                    "pageHelp.pageSize": "10000",
                    "pageHelp.pageNo": "1",
                },
                "https://www.sse.com.cn/",
            )
            for row in report["result"]:
                code = row["SEC_CODE"].strip()
                if code in codes and code.startswith("5") and row["STAT_DATE"] == day:
                    totals[day][code] = _shares(row["TOT_VOL"])
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.warning("SSE ETF shares unavailable for %s: %s", day, exc)
    for code in codes:
        if not code.startswith("15"):
            continue
        try:
            tabs = _json(
                session,
                SZSE,
                {
                    "SHOWTYPE": "JSON",
                    "CATALOGID": "scsj_fund_jjgm",
                    "TABKEY": "tab1",
                    "txtStart": previous,
                    "txtEnd": target,
                    "jjlb": "ETF",
                    "txtDm": code,
                },
                "https://www.szse.cn/",
            )
            for tab in tabs:
                if "万份" not in tab["metadata"]["cols"]["current_size"]:
                    continue
                for row in tab["data"]:
                    day = row["size_date"]
                    if day in totals and row["fund_code"].strip() == code:
                        totals[day][code] = _shares(row["current_size"])
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.warning("SZSE ETF shares unavailable for %s: %s", code, exc)
    rows = {}
    for code, shares in totals[target].items():
        prior = totals[previous].get(code)
        delta = round(shares - prior, 8) if prior is not None else None
        close = prices.get("rows", {}).get(code, {}).get("close") if prices.get("date") == target else None
        rows[code] = {
            "shares_yi": shares,
            "share_change_yi": delta,
            "net_flow_yi": delta * close if delta is not None and close else None,
            "source": "SZSE" if code.startswith("15") else "SSE",
        }
    return {"date": target, "rows": rows} if rows else {}
