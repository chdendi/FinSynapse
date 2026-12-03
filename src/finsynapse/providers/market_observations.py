"""Public market observations and recent exchange and interbank inputs."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from itertools import pairwise
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from finsynapse import config
from finsynapse.providers.base import FetchRange, Provider
from finsynapse.providers.retry import create_session

SSE = "https://query.sse.com.cn"
SZSE = "https://www.szse.cn/api/report/ShowReport/data"
BLS = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
FRED = "https://api.stlouisfed.org/fred/series/"
SHIBOR = "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-shibor/ShiborHis"


def _json(session: requests.Session, url: str, params: dict, referer: str = ""):
    response = session.get(url, params=params, headers={"Referer": referer} if referer else {}, timeout=(4, 7))
    response.raise_for_status()
    return response.json()


def _number(raw) -> float:
    value = float(str(raw).replace(",", ""))
    if not isfinite(value):
        raise ValueError("invalid observation")
    return value


def _sz_rows(session: requests.Session, catalog: str, date_parameter: str, day: date) -> list[dict]:
    tabs = _json(
        session,
        SZSE,
        {"SHOWTYPE": "JSON", "CATALOGID": catalog, date_parameter: day.isoformat()},
        "https://www.szse.cn/",
    )
    return next(
        (
            tab["data"]
            for tab in tabs
            if tab["metadata"]["tabkey"] == "tab1" and tab["metadata"]["subname"] == day.isoformat()
        ),
        [],
    )


def _float_cap(session: requests.Session, day: date) -> float:
    sh_rows = _json(
        session,
        f"{SSE}/commonQuery.do",
        {
            "sqlId": "COMMON_SSE_SJ_GPSJ_CJGK_MRGK_C",
            "PRODUCT_CODE": "01,03",
            "type": "inParams",
            "SEARCH_DATE": day.isoformat(),
        },
        "https://www.sse.com.cn/",
    )["result"]
    sh = {row["PRODUCT_CODE"]: row["NEGO_VALUE"] for row in sh_rows if row["TRADE_DATE"] == day.strftime("%Y%m%d")}
    sz = {
        row["lbmc"].replace("&nbsp;", "").strip(): row["ltsz"]
        for row in _sz_rows(session, "1803_sczm", "txtQueryDate", day)
    }
    return sum(_number(v) for v in (sh["01"], sh["03"], sz["主板A股"], sz["创业板A股"]))


def _financing(session: requests.Session, today: date, sessions: int = 7) -> list[dict]:
    sh_rows = _json(
        session,
        f"{SSE}/marketdata/tradedata/queryMargin.do",
        {
            "isPagination": "true",
            "beginDate": (today - timedelta(days=30)).strftime("%Y%m%d"),
            "endDate": today.strftime("%Y%m%d"),
            "pageHelp.pageSize": "30",
            "pageHelp.pageNo": "1",
        },
        "https://www.sse.com.cn/",
    )["result"]
    days = sorted({date.fromisoformat(row["opDate"]): row for row in sh_rows}.items())[-sessions:]
    balances = {}
    rows = []
    for day, sh in days:
        try:
            sz = _sz_rows(session, "1837_xxpl", "txtDate", day)
            if len(sz) == 1:
                balances[day] = _number(sh["rzye"]) / 1e8 + _number(sz[0]["jrrzye"])
                if sh.get("rzrqjyzl") is not None and sz[0].get("jrrzrjye") is not None:
                    rows.append(
                        {
                            "date": day,
                            "indicator": "cn_margin_balance",
                            "value": _number(sh["rzrqjyzl"]) / 1e8 + _number(sz[0]["jrrzrjye"]),
                            "source_symbol": "SSE+SZSE/financing+securities lending/CNY 100m",
                        }
                    )
        except (requests.RequestException, KeyError, ValueError) as exc:
            print(f"[observations] SZSE financing {day}: {type(exc).__name__}")

    rows.extend(
        {"date": day, "indicator": "cn_financing_balance", "value": balance, "source_symbol": "SSE+SZSE/CNY 100m"}
        for day, balance in balances.items()
    )
    for (earlier, _), (day, _) in zip(days, days[5:], strict=False):
        if earlier in balances and day in balances:
            rows.append(
                {
                    "date": day,
                    "indicator": "cn_financing_change_5d",
                    "value": balances[day] - balances[earlier],
                    "source_symbol": "SSE+SZSE/CNY 100m",
                }
            )
    if balances:
        day = max(balances)
        try:
            cap = _float_cap(session, day)
            if cap > 0:
                rows.append(
                    {
                        "date": day,
                        "indicator": "cn_financing_to_float_pct",
                        "value": 100 * balances[day] / cap,
                        "source_symbol": "SSE+SZSE/percent",
                    }
                )
        except (requests.RequestException, KeyError, ValueError) as exc:
            print(f"[observations] float cap {day}: {type(exc).__name__}")
    return rows


def _shibor(session: requests.Session, today: date) -> list[dict]:
    payload = _json(
        session,
        SHIBOR,
        {
            "lang": "CN",
            "startDate": (today - timedelta(days=45)).isoformat(),
            "endDate": today.isoformat(),
        },
        "https://www.chinamoney.com.cn/chinese/bkshibor/",
    )
    if payload["head"]["rep_code"] != "200" or not payload["records"]:
        raise ValueError("SHIBOR history returned no fixings")
    return [
        {
            "date": date.fromisoformat(row["showDateCN"]),
            "indicator": "cn_dr007",
            "value": _number(row["1W"]),
            "source_symbol": "CFETS/SHIBOR 1W/percent",
        }
        for row in payload["records"]
        if row.get("1W") not in (None, "", "--", "-")
    ]


def _bls(session: requests.Session, today: date) -> list[dict]:
    rows = []
    for code, indicator in (("CUSR0000SA0", "us_cpi_mom_observed"), ("CES0000000001", "us_payroll_change_observed")):
        try:
            payload = _json(session, BLS + code, {"startyear": today.year - 1, "endyear": today.year})
            series = payload["Results"]["series"][0]
            if payload["status"] != "REQUEST_SUCCEEDED" or series["seriesID"] != code:
                continue
            values = pd.Series(
                {
                    pd.Period(f"{row['year']}-{row['period'][1:]}", freq="M"): row["value"]
                    for row in series["data"]
                    if row["period"] != "M13"
                }
            )
            values = pd.to_numeric(values, errors="coerce").dropna()
            for month, value in sorted(values.items()):
                previous = values.get(month - 1)
                if previous is None or previous <= 0:
                    continue
                change = round((value / previous - 1) * 100, 1) if code == "CUSR0000SA0" else value - previous
                rows.append(
                    {"date": month.start_time.date(), "indicator": indicator, "value": change, "source_symbol": code}
                )
        except (requests.RequestException, IndexError, KeyError, ValueError) as exc:
            print(f"[observations] BLS {code}: {type(exc).__name__}")
    return rows


def _release_changes(values: dict[date, float], cpi: bool) -> dict[date, float]:
    changes = {}
    for prior, current in pairwise(sorted(values)):
        month = pd.Period(current, freq="M")
        if month - 1 != pd.Period(prior, freq="M") or values[prior] <= 0:
            continue
        changes[current] = (
            round((values[current] / values[prior] - 1) * 100, 1) if cpi else values[current] - values[prior]
        )
    return changes


def _released(session: requests.Session, today: date, key: str) -> list[dict]:
    # FRED rejects a realtime_end in the future in its own timezone.
    end = min(today, datetime.now(ZoneInfo("America/Chicago")).date())
    start = end - timedelta(days=110)
    rows = []
    for series, prefix in (("CPIAUCSL", "us_cpi"), ("PAYEMS", "us_payroll")):
        params = {"series_id": series, "api_key": key, "file_type": "json"}
        try:
            vintages = _json(
                session,
                FRED + "vintagedates",
                {
                    **params,
                    "realtime_start": start.isoformat(),
                    "realtime_end": end.isoformat(),
                    "sort_order": "desc",
                    "limit": 4,
                },
            )["vintage_dates"]
            first = {}
            for vintage in vintages:
                payload = _json(
                    session,
                    FRED + "observations",
                    {
                        **params,
                        "realtime_start": vintage,
                        "realtime_end": vintage,
                        "observation_start": start.replace(day=1).isoformat(),
                    },
                )
                values = {
                    date.fromisoformat(row["date"]): _number(row["value"])
                    for row in payload["observations"]
                    if row["value"] not in ("", ".", None)
                }
                current = _release_changes(values, series == "CPIAUCSL")
                if not current:
                    continue
                if not first or max(current) == max(first):
                    first, release_day = current, date.fromisoformat(vintage)
                    continue
                period = max(first)
                prior = max(current)
                if pd.Period(prior, freq="M") == pd.Period(period, freq="M") - 1 and prior in first:
                    rows.extend(
                        [
                            {
                                "date": release_day,
                                "indicator": prefix + "_first_print",
                                "value": first[period],
                                "source_symbol": f"ALFRED:{series}",
                            },
                            {
                                "date": release_day,
                                "indicator": prefix + "_prior_revision",
                                "value": round(first[prior] - current[prior], 6),
                                "source_symbol": f"ALFRED:{series}",
                            },
                        ]
                    )
                break
        except (requests.RequestException, KeyError, ValueError, IndexError) as exc:
            print(f"[observations] ALFRED {series}: {type(exc).__name__}")
    return rows


class MarketObservationsProvider(Provider):
    name = "market_observations"
    layer = "macro"

    def fetch(self, fetch_range: FetchRange) -> pd.DataFrame:
        def financing() -> list[dict]:
            try:
                with create_session(total_retries=0) as session:
                    return _financing(session, fetch_range.end)
            except (requests.RequestException, KeyError, ValueError) as exc:
                print(f"[observations] SSE financing: {type(exc).__name__}")
                return []

        def macro() -> list[dict]:
            with create_session(total_retries=0) as session:
                rows = _bls(session, fetch_range.end)
                if key := config.settings.fred_api_key:
                    rows.extend(_released(session, fetch_range.end, key))
                return rows

        def interbank() -> list[dict]:
            try:
                with create_session(total_retries=0) as session:
                    return _shibor(session, fetch_range.end)
            except (requests.RequestException, KeyError, ValueError) as exc:
                print(f"[observations] CFETS Shibor: {type(exc).__name__}")
                return []

        with ThreadPoolExecutor(max_workers=3) as executor:
            financing_rows = executor.submit(financing)
            macro_rows = executor.submit(macro)
            shibor_rows = executor.submit(interbank)
            rows = financing_rows.result() + macro_rows.result() + shibor_rows.result()
        return pd.DataFrame([row for row in rows if fetch_range.start <= row["date"] <= fetch_range.end])


def run() -> tuple[int, str]:
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    provider = MarketObservationsProvider()
    frame = provider.fetch(FetchRange(today - timedelta(days=750), today))
    cache = config.settings.bronze_dir / provider.layer / provider.name / "financing.csv"
    sources = []
    for path in (Path("data/reference/cn_financing.csv"), Path("data/reference/cn_margin_2026-12.csv"), cache):
        if path.is_file():
            saved = pd.read_csv(path)
            saved["date"] = pd.to_datetime(saved["date"]).dt.date
            sources.append(saved)
    if not frame.empty:
        cn_inputs = frame["indicator"].str.startswith("cn_financing") | frame["indicator"].isin(
            ("cn_margin_balance", "cn_dr007")
        )
        sources.append(frame[cn_inputs])
        frame = frame[~cn_inputs]
    if sources:
        cn_latest = pd.concat(sources, ignore_index=True).drop_duplicates(["date", "indicator"], keep="last")
        first_date = today - timedelta(days=750)
        cn_latest = cn_latest[cn_latest["date"].between(first_date, today)]
        if not cn_latest.empty:
            cache.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=cache.parent) as staging:
                staged = Path(staging) / cache.name
                cn_latest.to_csv(staged, index=False)
                staged.replace(cache)
        frame = pd.concat([frame, cn_latest], ignore_index=True)
    if frame.empty:
        raise RuntimeError("No usable market observations")
    return len(frame), str(provider.write_bronze(frame, today))
