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

    def get(_session, url, *, params, timeout):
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
