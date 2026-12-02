from datetime import date
from unittest.mock import patch

from finsynapse.providers.base import FetchRange
from finsynapse.providers.csindex import CsindexProvider


def test_uses_only_official_weekday_closes_inside_the_requested_dates():
    with patch("finsynapse.providers.csindex.create_session") as create_session:
        response = create_session.return_value.__enter__.return_value.get.return_value
        response.json.return_value = {
            "data": [
                {"tradeDate": "20261201", "indexCode": "000300", "close": 4082.27},
                {"tradeDate": "20261129", "indexCode": "000300", "close": 3999},
                {"tradeDate": "20261130", "indexCode": "000300", "close": 4114.32},
                {"tradeDate": "20261127", "indexCode": "000300", "close": 4063.06},
            ]
        }
        rows = CsindexProvider().fetch(FetchRange(date(2026, 11, 29), date(2026, 12, 1)))
    assert rows["date"].tolist() == [date(2026, 11, 30), date(2026, 12, 1)]
    assert rows["value"].tolist() == [4114.32, 4082.27]
    assert set(rows["indicator"]) == {"csi300"}
