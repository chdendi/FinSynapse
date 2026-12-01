"""CLI for Equibles REST discovery and raw research archival."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Annotated

import requests
import typer

from finsynapse.providers import equibles, equibles_catalog

app = typer.Typer(no_args_is_help=True, help="Discover and archive Equibles REST data")


@app.command("catalog")
def list_catalog(category: str | None = None) -> None:
    """List live REST read routes, their categories, and required inputs."""
    with equibles_catalog.session() as session:
        endpoints = equibles_catalog.catalog(session)
    endpoints = {
        route: endpoint
        for route, endpoint in endpoints.items()
        if category is None or category.casefold() == endpoint.category.casefold()
    }
    if not endpoints:
        raise typer.BadParameter("No documented read endpoints match that category")
    for route, endpoint in sorted(endpoints.items(), key=lambda item: (item[1].category, item[0])):
        required = (*endpoint.path_params, *endpoint.required_query)
        typer.echo(f"{endpoint.category:<27} GET {route}" + (f"  [{', '.join(required)}]" if required else ""))
    typer.echo(f"{len(endpoints)} routes across {len({e.category for e in endpoints.values()})} categories")


@app.command("pull")
def pull(
    route: str,
    path: Annotated[list[str] | None, typer.Option("--path", help="KEY=VALUE for a path placeholder")] = None,
    query: Annotated[
        list[str] | None, typer.Option("--query", help="KEY=VALUE for a documented query parameter")
    ] = None,
) -> None:
    """Archive a documented GET, including account data or a specific report by ID."""
    key = equibles_catalog.api_key()
    try:
        with equibles_catalog.session() as session:
            endpoint = equibles_catalog.catalog(session).get(route)
            if endpoint is None:
                raise ValueError("Pass a documented GET route template from equibles catalog")
            record = equibles_catalog.request(
                session,
                key,
                endpoint,
                equibles_catalog.parameters(path or []),
                equibles_catalog.parameters(query or []),
            )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    target = equibles_catalog.archive([record])
    typer.echo(f"HTTP {record['http_status']} -> {target}")
    if record["http_status"] >= 400 or "error" in record:
        raise typer.Exit(code=1)


@app.command("rotate")
def rotate(budget: int = typer.Option(10, min=1, max=100)) -> None:
    """Archive one quota-bounded batch of research endpoints."""
    from finsynapse import config

    if not config.settings.equibles_api_key.get_secret_value().strip():
        typer.echo("Equibles rotation skipped (EQUIBLES_API_KEY absent)")
        return
    key = equibles_catalog.api_key()
    ticker = equibles._watchlist(config.settings.equibles_tickers)[0]
    records = []
    with equibles_catalog.session() as session:
        endpoints = equibles_catalog.catalog(session)
        for endpoint, path, query in equibles_catalog.rotation(endpoints, ticker, datetime.now(UTC).date(), budget):
            try:
                record = equibles_catalog.request(session, key, endpoint, path, query)
            except (requests.RequestException, ValueError) as exc:
                records.append({"route": endpoint.route, "category": endpoint.category, "error": type(exc).__name__})
                continue
            records.append(record)
            if record["http_status"] == 429 or record["rate_limit"].get("X-RateLimit-Remaining") == "0":
                typer.echo("Equibles daily API quota reached")
                break
    if records:
        target = equibles_catalog.archive(records)
        counts = Counter(record.get("http_status", "error") for record in records)
        typer.echo(f"Equibles rotation archived {len(records)} requests ({dict(counts)}) -> {target}")
