from datetime import date
from unittest.mock import MagicMock

import pytest

from finsynapse.providers import equibles_catalog as ec


def test_catalog_retains_read_only_routes_and_required_parameters():
    session = MagicMock()
    session.get.return_value.json.return_value = {
        "paths": {
            "/v1/portfolios/{id}": {
                "get": {
                    "tags": ["Portfolios"],
                    "parameters": [{"name": "rows", "in": "query", "required": True}],
                },
                "delete": {},
            },
            "/v1/portfolios": {"post": {}},
        }
    }
    endpoints = ec.catalog(session)
    assert list(endpoints) == ["/v1/portfolios/{id}"]
    endpoint = endpoints["/v1/portfolios/{id}"]
    assert endpoint.path_params == ("id",)
    assert endpoint.required_query == ("rows",)
    assert ec.rotation(endpoints, "NVDA", date(2026, 11, 23), 10) == []


def test_pull_handles_binary_and_does_not_accept_path_traversal():
    endpoint = ec.Endpoint("/v1/filings/{documentId}/assets/{name}", "Filings", "", ("documentId", "name"), (), ())
    session = MagicMock()
    response = session.get.return_value.__enter__.return_value
    response.status_code = 200
    response.headers = {"Content-Type": "image/png", "X-RateLimit-Remaining": "25"}
    response.iter_content.return_value = [b"abc"]
    record = ec.request(session, "eq_dummy", endpoint, {"documentId": "doc", "name": "a b.png"}, {})
    assert record["body_base64"] == "YWJj"
    assert record["rate_limit"] == {"X-RateLimit-Remaining": "25"}
    assert session.get.call_args.args[0].endswith("/doc/assets/a%20b.png")
    assert "eq_dummy" not in str(record)
    with pytest.raises(ValueError, match="single URL segments"):
        ec.request(session, "eq_dummy", endpoint, {"documentId": "..", "name": "asset"}, {})


def test_rotation_advances_and_respects_budget():
    routes = [f"/v1/market/{i}" for i in range(8)]
    endpoints = {route: ec.Endpoint(route, "Market", "", (), (), ()) for route in routes}
    first = ec.rotation(endpoints, "NVDA", date(2026, 11, 23), 3)
    second = ec.rotation(endpoints, "NVDA", date(2026, 11, 24), 3)
    assert len(first) == len(second) == 3
    assert {job[0].route for job in first}.isdisjoint(job[0].route for job in second)
