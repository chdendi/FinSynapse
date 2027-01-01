"""Offline unit tests for research frontmatter radar, read-only MCP stdio server, and context packer."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
from jsonschema import Draft202012Validator, validate

from finsynapse.dashboard.data import DashboardData
from finsynapse.dashboard.render_static import render
from finsynapse.mcp_server import handle_mcp_request, pack_research_context
from finsynapse.research.registry import scan_research


def _make_sample_research(tmp_path: Path) -> Path:
    root = tmp_path / "research"
    (root / "stocks" / "us").mkdir(parents=True)
    (root / "industry" / "ai").mkdir(parents=True)
    (root / "stocks" / "us" / "NVDA-nvidia-20260401.md").write_text(
        "---\n"
        "title: NVIDIA 深度研究\n"
        "as_of: 2026-04-01\n"
        "review_date: 2026-04-15\n"
        "tickers: [NVDA]\n"
        "markets: [us]\n"
        "industry: semiconductor\n"
        "rating: 积极\n"
        "confidence: high\n"
        "template_version: v0.3\n"
        "---\n"
        "# NVIDIA 深度研究\n",
        encoding="utf-8",
    )
    (root / "industry" / "ai" / "AI-infra-20260501.md").write_text(
        "---\n"
        "title: AI 算力产业链扫描\n"
        "as_of: 2026-05-01\n"
        "stale_after: 2026-07-01\n"
        "markets: [us, cn]\n"
        "industry: ai\n"
        "template_version: v0.1\n"
        "---\n"
        "# AI 算力产业链扫描\n",
        encoding="utf-8",
    )
    (root / "stocks" / "us" / "README.md").write_text("# Index\n", encoding="utf-8")
    return root


def test_scan_research_classifies_overdue_and_fresh_and_matches_schema(tmp_path: Path) -> None:
    root = _make_sample_research(tmp_path)
    payload = scan_research(root, today=date(2026, 5, 10))
    assert payload["counts"]["total"] == 2
    assert payload["counts"]["stocks"] == 1
    assert payload["counts"]["industry"] == 1
    assert payload["counts"]["overdue"] == 1
    assert payload["counts"]["fresh"] == 1

    schema = json.loads(Path("schemas/api/v2/research_radar.schema.json").read_text(encoding="utf-8"))
    validate(payload, schema, cls=Draft202012Validator)

    by_title = {r["title"]: r for r in payload["reports"]}
    assert by_title["NVIDIA 深度研究"]["review_status"] == "overdue"
    assert by_title["NVIDIA 深度研究"]["days_until_stale"] == -25
    assert by_title["AI 算力产业链扫描"]["review_status"] == "fresh"


def test_mcp_stdio_protocol_and_all_five_tools(tmp_path: Path) -> None:
    research_root = _make_sample_research(tmp_path)
    api_dir = tmp_path / "api"
    api_dir.mkdir()
    (api_dir / "temperature_latest.json").write_text(
        json.dumps(
            {
                "schema_version": "2.1.0",
                "asof": "2026-05-08",
                "markets": {
                    "us": {
                        "available": True,
                        "asof": "2026-05-08",
                        "overall": 64.2,
                        "sub_temperatures": {"valuation": 82.0, "sentiment": 55.0, "liquidity": 48.0},
                        "change_1w": {"overall": 1.4},
                        "data_quality": "good",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (api_dir / "sectors_latest.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "asof": "2026-05-08",
                "markets": {
                    "us": {
                        "week_as_of": "2026-05-08",
                        "benchmark": {"code": "SPY", "zh": "标普500", "en": "S&P 500"},
                        "summary_buckets": {
                            "golden_watch": ["XLP"],
                            "overheated_warning": ["SMH"],
                            "contrarian_cold": [],
                        },
                        "items": [
                            {
                                "code": "SMH",
                                "zh": "半导体",
                                "en": "Semiconductors",
                                "quadrant": "leading",
                                "crowding_score": 85.0,
                                "rs_ratio": 103.5,
                                "rs_momentum": 101.2,
                                "excess_60d": 6.4,
                                "signal_tag": "overheated_warning",
                            }
                        ],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (api_dir / "analogs_latest.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "asof": "2026-05-08",
                "markets": {
                    "us": {
                        "current_temperature": 64.2,
                        "current_band": {
                            "band_low": 54.2,
                            "band_high": 74.2,
                            "n_cases": 1200,
                            "win_rate_pct": 81.0,
                            "return_p25_pct": 4.5,
                            "return_p50_pct": 12.1,
                            "return_p75_pct": 19.8,
                            "max_drawdown_p50_pct": 10.4,
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    init = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init is not None and init["result"]["serverInfo"]["name"] == "finsynapse-mcp"

    notif = handle_mcp_request({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif is None

    listed = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert listed is not None
    names = {t["name"] for t in listed["result"]["tools"]}
    assert names == {
        "get_market_temperature",
        "get_sector_rotation",
        "get_historical_analogs",
        "get_research_radar",
        "get_investment_index_shadow",
        "pack_research_context",
    }

    kwargs = {
        "dist_api_dir": api_dir,
        "silver_dir": tmp_path / "empty_silver",
        "research_dir": research_root,
        "remote_base": None,
    }
    for tool_name, args in [
        ("get_market_temperature", {"market": "us"}),
        ("get_sector_rotation", {"market": "us"}),
        ("get_historical_analogs", {"market": "us"}),
        ("get_research_radar", {}),
        ("get_investment_index_shadow", {"market": "us"}),
        ("pack_research_context", {"market": "us", "ticker": "NVDA"}),
    ]:
        resp = handle_mcp_request(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": tool_name, "arguments": args}},
            **kwargs,
        )
        assert resp is not None and resp["result"]["isError"] is False
        assert len(resp["result"]["content"][0]["text"]) > 20

    packed = pack_research_context(market="us", ticker="NVDA", **kwargs)
    assert "64.2" in packed
    assert "SMH" in packed
    assert "NVIDIA 深度研究" in packed

    unknown = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "no_such_tool"}},
        **kwargs,
    )
    assert unknown is not None and "error" in unknown


def test_render_all_externalizes_time_series_and_builds_research_page(tmp_path: Path) -> None:
    dates = pd.date_range("2025-01-02", periods=60, freq="B")
    temp = pd.DataFrame(
        [
            {
                "date": d,
                "market": m,
                "overall": 45.0 + (i % 10),
                "valuation": 50.0,
                "sentiment": 42.0,
                "liquidity": 48.0,
            }
            for m in ("cn", "hk", "us")
            for i, d in enumerate(dates)
        ]
    )
    data = DashboardData(
        temperature=temp,
        macro=pd.DataFrame(),
        percentile=pd.DataFrame(),
        divergence=pd.DataFrame(),
        health=pd.DataFrame(),
        silver_dir=tmp_path / "silver",
    )
    out = tmp_path / "dist"
    render(out, data=data)

    assert (out / "index.html").is_file()
    assert (out / "en.html").is_file()
    assert (out / "assets" / "time_series.zh.json").is_file()
    assert (out / "assets" / "time_series.en.json").is_file()
    assert (out / "research" / "index.html").is_file()
    assert (out / "research" / "en.html").is_file()
    assert (out / "api" / "research_radar.json").is_file()

    # Homepage must stay lean (no inline multi-MB time series payload)
    html_text = (out / "index.html").read_text(encoding="utf-8")
    assert "assets/time_series.zh.json" in html_text
    assert len(html_text.encode("utf-8")) < 350_000
