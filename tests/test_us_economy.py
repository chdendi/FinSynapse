import base64
import io
from zipfile import ZipFile

import pandas as pd
import pytest

from finsynapse.transform import us_economy


def test_normalizes_fred_zip_and_skips_missing_months(monkeypatch):
    metrics = (
        us_economy.Metric("cpi", "CPIAUCNS", "inflation", "CPI", "CPI", "%", "M", "yoy"),
        us_economy.Metric("unrate", "UNRATE", "labor", "失业率", "Unemployment", "%", "M"),
    )
    monkeypatch.setattr(us_economy, "METRICS", metrics)
    source = io.BytesIO()
    with ZipFile(source, "w") as archive:
        archive.writestr(
            "monthly.csv",
            "observation_date,CPIAUCNS,UNRATE\n2025-09-01,100,4.0\n2025-10-01,,\n"
            "2026-09-01,104,4.2\n2026-10-01,105,4.1\n2026-12-01,107,3.9\n",
        )
    archived = {
        "fetched_at": "2026-11-23T12:00:00+00:00",
        "start_date": "2025-01-01",
        "groups": {"sample": {"series": ["CPIAUCNS", "UNRATE"], "body_base64": base64.b64encode(source.getvalue())}},
    }
    observations = us_economy.read_fred(archived)
    assert observations.date.max() == pd.Timestamp("2026-10-01")
    view = us_economy.build_view(observations, archived["fetched_at"])
    cpi = view["groups"]["inflation"]["metrics"][0]
    assert cpi["history"][-1] == ["2026-10-01", None]
    assert cpi["as_of"] == "2026-09-01"
    assert cpi["value"] == pytest.approx(4)
    assert cpi["stale"]
    assert view["groups"]["labor"]["metrics"][0]["value"] == 4.1


def test_payroll_changes_require_adjacent_months():
    payrolls = next(metric for metric in us_economy.METRICS if metric.key == "payrolls_change")
    values = pd.Series([1000, 1100, 1125], index=pd.to_datetime(["2026-07-01", "2026-09-01", "2026-10-01"]))
    computed = us_economy._period_values(values, payrolls)
    assert pd.isna(computed.loc["2026-09-01"])
    assert computed.loc["2026-10-01"] == 25
