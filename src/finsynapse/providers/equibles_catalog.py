"""Discover and archive every documented Equibles REST read route."""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import uuid4

import requests

from finsynapse import config
from finsynapse.providers.retry import create_session

HOST = "https://api.equibles.com"
OPENAPI = HOST + "/openapi/v1.json"
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
ACCOUNT_TAGS = {"Portfolios", "WebDataFeeds"}
DEFAULTS = {
    "cik": "1067983",
    "concept": "revenue",
    "crd": "231",
    "index": "sp-500",
    "marketCode": "088691",
    "pair": "EURUSD",
    "fund": "49766905000166",
    "seriesId": "CPIAUCSL",
    "slug": "us-government",
    "statement": "income",
    "symbol": "BTC",
}
REGIONAL_SAMPLES = {
    "BrazilianFundHoldings": ("BVMF", "PETR4"),
    "BrazilianInsiderTrading": ("BVMF", "WEGE3"),
    "BrazilianManagement": ("BVMF", "VALE3"),
    "BrazilianShareholders": ("BVMF", "PETR4"),
    "CanadianFilings": ("XTSE", "RY"),
    "CanadianFundHoldings": ("XTSE", "RY"),
    "CanadianInsiderTransactions": ("XTSE", "ATD"),
    "CanadianShortPositions": ("XTSE", "RY"),
    "EuropeanDirectorTransactions": ("XSTO", "VOLV-B"),
    "EuropeanFinancialReports": ("XPAR", "AIR"),
    "EuropeanFundHoldings": ("XSTO", "VOLV-B"),
    "GovernmentContracts": ("XTSE", "CAE"),
    "MajorHoldings": ("XLON", "EZJ"),
    "PublicShortPositions": ("XOSL", "NEL"),
    "ShortDisclosures": ("XPAR", "UBI"),
}


@dataclass(frozen=True)
class Endpoint:
    route: str
    category: str
    summary: str
    path_params: tuple[str, ...]
    query_params: tuple[str, ...]
    required_query: tuple[str, ...]


def catalog(session: requests.Session) -> dict[str, Endpoint]:
    response = session.get(OPENAPI, timeout=(5, 15), allow_redirects=False)
    response.raise_for_status()
    endpoints = {}
    for route, methods in response.json()["paths"].items():
        operation = methods.get("get")
        if not operation or not re.fullmatch(r"/v1/[a-zA-Z0-9_/{\}.-]+", route):
            continue
        params = [*methods.get("parameters", []), *operation.get("parameters", [])]
        endpoints[route] = Endpoint(
            route,
            operation["tags"][0],
            operation.get("summary", ""),
            tuple(re.findall(r"{(\w+)}", route)),
            tuple(p["name"] for p in params if p["in"] == "query"),
            tuple(p["name"] for p in params if p["in"] == "query" and p.get("required")),
        )
    if not endpoints:
        raise RuntimeError("Equibles OpenAPI returned no REST read routes")
    return dict(sorted(endpoints.items()))


def parameters(items: list[str]) -> dict[str, str]:
    parsed = {}
    for item in items:
        name, separator, value = item.partition("=")
        if not separator or not name or not value or name in parsed:
            raise ValueError("Supply unique parameters in KEY=VALUE form")
        parsed[name] = value
    return parsed


def request(
    session: requests.Session,
    key: str,
    endpoint: Endpoint,
    path_values: dict[str, str],
    query: dict[str, str],
) -> dict:
    if set(path_values) != set(endpoint.path_params):
        raise ValueError(f"Path parameters required for {endpoint.route}: {', '.join(endpoint.path_params)}")
    if set(query) - set(endpoint.query_params) or set(endpoint.required_query) - set(query):
        raise ValueError(f"Check query parameters for {endpoint.route}: {', '.join(endpoint.query_params)}")
    if any(v in {"", ".", ".."} or "/" in v or "\\" in v for v in path_values.values()):
        raise ValueError("Path parameter values must be single URL segments")

    path = endpoint.route.format(**{k: quote(v, safe="") for k, v in path_values.items()})
    with session.get(
        HOST + path,
        params=query,
        headers={"Authorization": f"Bearer {key}"},
        timeout=(5, 12),
        allow_redirects=False,
        stream=True,
    ) as response:
        status = response.status_code
        if status == 401:
            raise RuntimeError("Equibles HTTP 401: check EQUIBLES_API_KEY")
        if 300 <= status < 400:
            raise RuntimeError("Unexpected redirect from Equibles")
        record = {
            "category": endpoint.category,
            "route": endpoint.route,
            "path_parameters": path_values,
            "query": query,
            "http_status": status,
            "fetched_at": datetime.now(UTC).isoformat(),
        }
        record["rate_limit"] = {
            name: response.headers[name]
            for name in ("X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset")
            if name in response.headers
        }
        if status == 429:
            return record
        contents = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            if len(contents) + len(chunk) > MAX_RESPONSE_BYTES:
                return record | {"error": "response exceeds 16 MiB; narrow the query or request a smaller page"}
            contents.extend(chunk)
        media_type = response.headers.get("Content-Type", "").split(";", 1)[0]
        record["media_type"] = media_type
        if media_type.endswith(("/json", "+json")):
            record["body"] = json.loads(contents)
        else:
            record["body_base64"] = base64.b64encode(contents).decode("ascii")
        return record


def rotation(endpoints: dict[str, Endpoint], ticker: str, today: date, budget: int) -> list[tuple]:
    jobs = []
    for endpoint in endpoints.values():
        if endpoint.category in ACCOUNT_TAGS:
            continue
        values = DEFAULTS | {"ticker": ticker}
        if (sample := REGIONAL_SAMPLES.get(endpoint.category)) and "exchange" in endpoint.path_params:
            values.update(exchange=sample[0], ticker=sample[1])
        if endpoint.category == "Ipos":
            values["cik"] = "1898474"
        # Account-owned resources and object IDs stay available through explicit pulls.
        if set(endpoint.path_params) - set(values):
            continue
        queries = {"query": "CPI" if endpoint.category == "Fred" else ticker, "bucket": "top-buys", "phrase": "demand"}
        if set(endpoint.required_query) - set(queries):
            continue
        query = {name: queries[name] for name in endpoint.required_query}
        if "limit" in endpoint.query_params:
            query["limit"] = "10"
        if "tickers" in endpoint.query_params:
            query["tickers"] = ticker
        if "symbols" in endpoint.query_params and endpoint.category == "Crypto":
            query["symbols"] = "BTC"
        if "pairs" in endpoint.query_params and endpoint.category == "Forex":
            query["pairs"] = "EURUSD"
        jobs.append((endpoint, {name: values[name] for name in endpoint.path_params}, query))
    if not jobs or budget <= 0:
        return []
    start = today.toordinal() * budget % len(jobs)
    return (jobs[start:] + jobs[:start])[:budget]


def archive(records: list[dict]) -> Path:
    now = datetime.now(UTC)
    directory = config.settings.bronze_dir / "equibles" / "catalog"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{now:%Y-%m-%dT%H%M%SZ}-{uuid4().hex[:8]}.json"
    with TemporaryDirectory(dir=directory) as staging:
        staged = Path(staging) / target.name
        staged.write_text(json.dumps({"source": "equibles", "records": records}, ensure_ascii=False), encoding="utf-8")
        staged.replace(target)
    return target


def session() -> requests.Session:
    return create_session(total_retries=0, status_forcelist=(), respect_retry_after_header=False)


def api_key() -> str:
    key = config.settings.equibles_api_key.get_secret_value().strip()
    if not key:
        raise RuntimeError("EQUIBLES_API_KEY not configured")
    return key
