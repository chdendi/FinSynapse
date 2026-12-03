"""Official daily closes for the CSI 300 price index (000300)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from finsynapse.providers.base import FetchRange, Provider
from finsynapse.providers.retry import create_session

URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
INDEX_CODE = "000300"


class CsindexProvider(Provider):
    name = "csindex"
    layer = "macro"

    def fetch(self, fetch_range: FetchRange) -> pd.DataFrame:
        params = {
            "indexCode": INDEX_CODE,
            "startDate": fetch_range.start.strftime("%Y%m%d"),
            "endDate": fetch_range.end.strftime("%Y%m%d"),
        }
        with create_session(total_retries=1, respect_retry_after_header=False) as session:
            response = session.get(URL, params=params, timeout=(5, 15))
            response.raise_for_status()
            rows = response.json().get("data")
        if not rows:
            raise RuntimeError("CSI 300 endpoint returned no closes")

        raw = pd.DataFrame(rows)
        if not raw["indexCode"].eq(INDEX_CODE).all():
            raise RuntimeError("CSI endpoint returned an unexpected index code")
        dates = pd.to_datetime(raw["tradeDate"], format="%Y%m%d")
        closes = pd.to_numeric(raw["close"], errors="coerce")
        if dates.hasnans or dates.duplicated().any() or not (np.isfinite(closes) & closes.gt(0)).all():
            raise RuntimeError("CSI 300 endpoint returned invalid dates or prices")

        frame = pd.DataFrame({"date": dates.dt.date, "value": closes})
        frame = frame.loc[dates.dt.dayofweek.lt(5) & frame["date"].between(fetch_range.start, fetch_range.end)]
        if frame.empty:
            raise RuntimeError("No CSI 300 closes within the requested range")
        return frame.assign(indicator="csi300", source_symbol=INDEX_CODE).sort_values("date").reset_index(drop=True)


def run(fetch_range: FetchRange, fetch_date: date | None = None) -> tuple[pd.DataFrame, str]:
    provider = CsindexProvider()
    frame = provider.fetch(fetch_range)
    return frame, str(provider.write_bronze(frame, fetch_date or date.today()))
