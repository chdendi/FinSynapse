import json
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest
import requests
import vcr
from pydantic import SecretStr
from typer.testing import CliRunner

from finsynapse import cli, config
from finsynapse.providers import equibles
from finsynapse.providers.base import FetchRange
from finsynapse.transform.normalize import collect_bronze

WINDOW = FetchRange(date(2026, 1, 1), date(2026, 11, 23))


def test_paginates_economic_observations():
    cassette = Path(__file__).parent / "fixtures" / "equibles_observations.yaml"
    with (
        vcr.use_cassette(str(cassette), record_mode="none", filter_headers=["authorization"]),
        requests.Session() as session,
    ):
        result = equibles.EquiblesProvider(session, "eq_test")._history(
            "/fred/series/CPIAUCSL/observations", {"startDate": "2026-01-01", "endDate": "2026-11-23"}
        )

    assert [row["date"] for row in result["data"]] == ["2026-10-01", "2026-09-01"]
    assert result["series"]["units"] == "Index 1982-1984=100"
    assert result["meta"]["count"] == 2
    assert result["meta"]["hasMore"] is False


def test_ingest_writes_private_snapshot_and_preserves_it_on_quota_error(tmp_data_dir, monkeypatch):
    monkeypatch.setattr(config.settings, "equibles_api_key", SecretStr("eq_test"))
    monkeypatch.setattr(config.settings, "equibles_tickers", "nvda, NVDA")
    session = MagicMock()
    session.__enter__.return_value = session
    factory = MagicMock(return_value=session)
    monkeypatch.setattr(equibles, "create_session", factory)

    def response(url, *, params, headers, timeout, allow_redirects):
        assert headers == {"Authorization": "Bearer eq_test"}
        assert not allow_redirects
        path = urlsplit(url).path
        payload = {"data": [{"date": "2026-11-20"}]}
        status = 200
        if path.endswith("/prices/latest"):
            assert params == {"tickers": "NVDA"}
            payload["data"][0].update(ticker="NVDA", close=123.45)
        elif path.endswith("/fred/calendar"):
            assert params["endDate"] == "2026-12-23"
        elif path.endswith("/prices"):
            assert params["startDate"] == "2026-01-01"
            assert params["endDate"] == "2026-11-23"
        elif path.endswith("/financial-statements/income"):
            payload["data"] = [{"filedDate": "2026-11-18", "periodEnd": "2026-10-25", "unit": "USD"}]
            payload["preliminary"] = [{"releaseFiledDate": "2026-11-19"}]
        elif path.endswith("/analyst-estimates"):
            status = 404
        return MagicMock(status_code=status, **{"json.return_value": payload})

    session.get.side_effect = response
    counts, path = equibles.run(WINDOW, fetch_date=WINDOW.end)
    assert path == tmp_data_dir / "bronze" / "equibles" / "2026-11-23.json"
    original = path.read_bytes()
    snapshot = json.loads(original)
    datasets = snapshot["datasets"]
    assert len(datasets) == 13
    assert snapshot["tickers"] == ["NVDA"]
    assert counts["financial_statements"] == 3
    assert datasets["financial_statements"]["NVDA/income"]["preliminary"][0]["releaseFiledDate"] == "2026-11-19"
    assert datasets["analyst_estimates"]["NVDA"] == {"data": [], "httpStatus": 404}
    assert b"eq_test" not in original
    assert collect_bronze().empty

    session.get.side_effect = None
    session.get.return_value = MagicMock(status_code=429)
    calls = session.get.call_count
    with pytest.raises(RuntimeError, match=r"429.*quota"):
        equibles.run(WINDOW, fetch_date=WINDOW.end)
    assert session.get.call_count == calls + 1
    assert 429 not in factory.call_args.kwargs["status_forcelist"]
    assert factory.call_args.kwargs["respect_retry_after_header"] is False
    assert path.read_bytes() == original


def test_ingest_all_skips_without_a_key_and_caps_scheduled_equibles_history(monkeypatch, tmp_path):
    source = MagicMock(return_value=({"daily_prices": 3}, tmp_path / "snapshot.json"))
    monkeypatch.setattr(cli, "SOURCES", {"equibles": source})
    monkeypatch.setattr(config.settings, "equibles_api_key", SecretStr(""))
    runner = CliRunner()

    result = runner.invoke(cli.app, ["ingest", "all"])
    assert result.exit_code == 0
    assert "SKIPPED (EQUIBLES_API_KEY not set)" in result.output
    source.assert_not_called()

    monkeypatch.setattr(config.settings, "equibles_api_key", SecretStr("eq_test"))
    result = runner.invoke(cli.app, ["ingest", "all"])
    assert result.exit_code == 0
    assert "equibles: 3 rows" in result.output
    window = source.call_args.args[0]
    assert (window.end - window.start).days == 365

    result = runner.invoke(cli.app, ["ingest", "run", "--source", "equibles", "--lookback-days", "550"])
    assert result.exit_code == 0
    assert "daily_prices: 3 rows" in result.output
    window = source.call_args.args[0]
    assert (window.end - window.start).days == 550
