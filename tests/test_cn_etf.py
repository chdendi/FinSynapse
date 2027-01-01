from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from finsynapse.dashboard.cn_etf import build_view
from finsynapse.providers import cn_etf


def _quote(code: str, day: str, clock: str = "161500") -> dict:
    return {"code": code, "date": day, "ts": day + clock, "price": 4.0, "pct": -1.2, "amount_yi": 10.0}


def test_fetch_uses_live_close_and_keeps_disclosure_date(tmp_data_dir: Path, monkeypatch):
    class CloseClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 1, 17, 30, tzinfo=tz)

    previous_close = "20261130"
    current_close = "20261201"
    days = [date(2026, 11, 30) - timedelta(days=offset) for offset in range(30)]
    history = [{"date": f"{day:%Y%m%d}", "amount_yi": 5.0} for day in days if day.weekday() < 5]
    history.append({"date": current_close, "amount_yi": 500.0})

    responses = {
        "dashboard": {
            "trade_date": previous_close,
            "etfs": [{**_quote("510300", previous_close), "hist": history}],
        },
        "live-flow": {
            "date": current_close,
            "items": [_quote("510300", current_close), _quote("510500", current_close, "145900")],
        },
        "flow-overview": {
            "as_of_date": previous_close,
            "etfs": [{"code": code, "shares_yi": 32.0} for code in ("510300", "510500", "159915", "588000")],
        },
        "flow-detail": {
            "date": previous_close,
            "items": [
                {"code": "510300", "source": "上交所 ETF 规模披露", "delta_yi": -0.1, "sell_amount_yi": 0.4},
                {"code": "510500", "source": "腾讯行情估算", "delta_yi": 0},
                {"code": "159915", "source": "深交所 ETF 规模披露", "delta_yi": 0},
                {"code": "588000", "source": "上交所 ETF 规模披露", "delta_yi": 0.1, "buy_amount_yi": 0},
            ],
        },
    }
    calls = {}

    def get(_session, url, *, params=None, timeout, **kwargs):
        if not url.startswith(cn_etf.SOURCE_URL):
            raise requests.ConnectionError("backup offline")
        endpoint = url.rsplit("/", 1)[1]
        calls[endpoint] = params
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(responses[endpoint]).encode()
        return response

    monkeypatch.setattr(cn_etf, "datetime", CloseClock)
    monkeypatch.setattr(requests.Session, "get", get)

    path = cn_etf.fetch()
    assert path == tmp_data_dir / "silver" / cn_etf.SNAPSHOT_FILENAME
    assert calls["flow-detail"]["date"] == previous_close
    data = cn_etf.load(path.parent)
    quotes = data["quotes"]
    assert quotes["date"] == "2026-12-01"
    assert list(quotes["rows"]) == ["510300"]
    assert quotes["rows"]["510300"]["turnover_multiple"] == 2.0
    t1 = cn_etf.snapshot_asof(data, "2026-11-30")
    assert t1["quotes"]["date"] == "2026-11-30"
    assert t1["quotes"]["rows"]["510300"]["turnover_multiple"] == 2.0
    assert t1["flows"]["date"] == "2026-11-30"

    flows = data["flows"]
    assert flows["date"] == "2026-11-30"
    assert flows["rows"]["510300"] == {"shares_yi": 32.0, "share_change_yi": -0.1, "net_flow_yi": -0.4}
    assert "510500" not in flows["rows"]
    assert flows["rows"]["159915"]["net_flow_yi"] == 0.0
    assert flows["rows"]["588000"]["net_flow_yi"] is None

    view = build_view(data, "zh")
    turnover, subscriptions = view["summary"]
    assert turnover["status"] == "收盘行情 2026-12-01 · 1/6"
    assert subscriptions["status"] == "份额日期 2026-11-30 · 3/6"
    assert turnover["text"] == subscriptions["text"] == "—"


def test_refresh_retains_cached_data_if_sources_fail(tmp_data_dir: Path, monkeypatch):
    silver = tmp_data_dir / "silver"
    silver.mkdir()
    path = silver / cn_etf.SNAPSHOT_FILENAME
    as_of = (datetime.now(cn_etf.SHANGHAI).date() - timedelta(days=1)).isoformat()
    previous = {"quotes": {"date": as_of, "rows": {"510300": {"turnover_yi": 10.0}}}}
    path.write_text(json.dumps(previous))

    def unavailable(*_args, **_kwargs):
        raise requests.ConnectionError("test outage")

    monkeypatch.setattr(requests.Session, "get", unavailable)
    assert cn_etf.fetch() == path
    assert cn_etf.load(silver) == previous


def test_same_date_updates_merge_coverage_without_mixing_dates():
    today = "2026-12-01"
    previous = {"date": "2026-11-30", "rows": {"510300": {"change_pct": 1}}}
    same_date = {"date": "2026-11-30", "rows": {"510500": {"change_pct": 2}}}
    next_date = {"date": today, "rows": same_date["rows"]}
    assert set(cn_etf._latest(previous, same_date, today)["rows"]) == {"510300", "510500"}
    assert cn_etf._latest(previous, next_date, today) == next_date
    assert cn_etf._latest(next_date, previous, today) == next_date


def test_public_label_requires_wholly_confirmed_disclosures():
    overview = {"as_of_date": "20261231", "etfs": [{"code": "510300", "shares_yi": 7}]}
    detail = {
        "date": "20261231",
        "basket_count": 1,
        "fallback_count": 0,
        "items": [{"code": "510300", "source": "公开数据", "baseline": False, "delta_yi": 1, "buy_amount_yi": 4}],
        "coverage": {"date": "20261231", "official": 1, "basket": 1, "baseline": 0, "reference": 0, "issues": []},
    }
    assert cn_etf._flows(overview, detail)["rows"]["510300"]["net_flow_yi"] == 4
    for key, bad in (("date", "20261230"), ("official", 0), ("baseline", 1), ("reference", 1), ("issues", ["partial"])):
        assert not cn_etf._flows(overview, {**detail, "coverage": {**detail["coverage"], key: bad}})
    assert not cn_etf._flows(overview, {**detail, "fallback_count": 1})


def test_stale_sections_do_not_reach_summary_or_rows():
    from finsynapse.report.markdown import _etf_observation

    stale = {
        "quotes": {"date": "2026-12-04", "rows": {"510300": {"change_pct": -77}}},
        "flows": {"date": "2026-12-01", "rows": {"510300": {"net_flow_yi": 88}}},
    }
    visible = cn_etf.snapshot_asof(stale, "2026-12-25")
    assert set(visible) == {"stale"}
    brief = "\n".join(_etf_observation(visible))
    assert "2026-12-04" in brief and "2026-12-01" in brief and "净申购" not in brief
    for lang, word in (("zh", "过期"), ("en", "Stale")):
        view = build_view(visible, lang)
        assert all(word in item["status"] and item["text"] == "—" for item in view["summary"])
        assert all(cell["text"] == "—" for rows in view["groups"].values() for row in rows for cell in row["values"])
    stale["quotes"] = {"date": "2026-12-25", "rows": {"510300": {"change_pct": 1, "turnover_multiple": None}}}
    mixed = cn_etf.snapshot_asof(stale, "2026-12-25")
    assert "quotes" in mixed and "flows" not in mixed
    assert mixed["stale"] == {"flows": "2026-12-01"}
    assert not cn_etf.snapshot_asof(stale, None)


def test_direct_sources_recover_from_403_and_keep_dates_separate(tmp_data_dir, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 1, 9, tzinfo=tz)

    def get(_session, url, *, params=None, timeout, **kwargs):
        response = requests.Response()
        response.status_code = 200
        if url.startswith(cn_etf.SOURCE_URL):
            response.status_code = 403
            response._content = b"denied"
        elif "gtimg" in url:
            lines = []
            for code in cn_etf.SAMPLE:
                fields = [""] * 38
                fields[2], fields[3], fields[30], fields[32], fields[37] = code, "4.0", "20261231161500", "1.2", "63000"
                lines.append("~".join(fields))
            response._content = "\n".join(lines).encode()
        elif "query.sse" in url:
            day = params["STAT_DATE"]
            rows = [
                {"SEC_CODE": c, "STAT_DATE": day, "TOT_VOL": "15000" if day == "2026-12-31" else "10000"}
                for c in cn_etf.SAMPLE
                if c.startswith("5")
            ]
            response._content = json.dumps({"result": rows}).encode()
        else:
            assert "szse.cn" in url and params["txtDm"] == "159915"
            rows = [
                {"fund_code": "159915  ", "size_date": day, "current_size": size}
                for day, size in [("2026-12-30", "11,000"), ("2026-12-31", "10,000")]
            ]
            response._content = json.dumps(
                [{"metadata": {"cols": {"current_size": "基金规模(万份)"}}, "data": rows}]
            ).encode()
        return response

    monkeypatch.setattr(cn_etf, "datetime", Clock)
    monkeypatch.setattr(requests.Session, "get", get)
    path = cn_etf.fetch()
    data = cn_etf.snapshot_asof(cn_etf.load(path.parent), "2026-12-31")
    assert all(set(data[k]["rows"]) == set(cn_etf.SAMPLE) for k in ("quotes", "flows"))
    assert data["quotes"]["rows"]["510300"]["turnover_yi"] == 6.3
    assert data["flows"]["rows"]["510300"]["net_flow_yi"] == 2
    assert data["flows"]["rows"]["159915"]["net_flow_yi"] == -0.4
    prices = {**data["quotes"], "date": "2027-01-04"}
    unpriced = cn_etf.etf_direct.flows(requests.Session(), cn_etf.SAMPLE, ("2026-12-30", "2026-12-31"), prices)
    assert all(row["net_flow_yi"] is None for row in unpriced["rows"].values())
