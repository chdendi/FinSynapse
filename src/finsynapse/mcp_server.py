"""Zero-dependency read-only MCP stdio server and deterministic research context packer.

Consumes FinSynapse local silver/dist API files first and falls back to the public
GitHub Pages JSON API v2 endpoints, so external AI agents (Claude/Cursor/Codex/Cindy)
or internal `/company-analysis` and `/market-research` skills can fetch audited T+1
macro temperature, sector rotation, historical analogs, and research radar metadata.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import requests

from finsynapse import config as _cfg
from finsynapse.dashboard import sectors as _sectors
from finsynapse.research.registry import scan_research

PUBLIC_API_BASE = "https://chdendi.github.io/FinSynapse/api"
PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "finsynapse-mcp", "version": "0.1.0"}


def _read_local_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _fetch_endpoint(
    filename: str,
    *,
    dist_api_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    api_dir = dist_api_dir if dist_api_dir is not None else Path("dist/api")
    local = _read_local_json(api_dir / filename)
    if local is not None:
        return local
    if not remote_base:
        return None
    try:
        resp = requests.get(f"{remote_base.rstrip('/')}/{filename}", timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        return payload if isinstance(payload, dict) else None
    except (requests.RequestException, ValueError):
        return None


def get_market_temperature(
    market: str = "all",
    *,
    dist_api_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
) -> dict[str, Any]:
    payload = _fetch_endpoint("temperature_latest.json", dist_api_dir=dist_api_dir, remote_base=remote_base)
    if payload is None:
        return {"available": False, "error": "temperature_latest.json unavailable locally or remotely"}
    key = market.lower().strip()
    if key != "all" and key in payload.get("markets", {}):
        return {
            "schema_version": payload.get("schema_version"),
            "asof": payload.get("asof"),
            "market": key,
            "data": payload["markets"][key],
        }
    return payload


def get_sector_rotation(
    market: str = "all",
    *,
    dist_api_dir: Path | None = None,
    silver_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
) -> dict[str, Any]:
    payload = _sectors.load(silver_dir or _cfg.settings.silver_dir)
    if payload is None:
        payload = _fetch_endpoint("sectors_latest.json", dist_api_dir=dist_api_dir, remote_base=remote_base)
    if payload is None:
        return {"available": False, "error": "sectors_latest.json unavailable locally or remotely"}
    key = market.lower().strip()
    if key != "all" and key in payload.get("markets", {}):
        return {
            "schema_version": payload.get("schema_version"),
            "asof": payload.get("asof"),
            "market": key,
            "data": payload["markets"][key],
        }
    return payload


def get_historical_analogs(
    market: str = "all",
    *,
    dist_api_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
) -> dict[str, Any]:
    payload = _fetch_endpoint("analogs_latest.json", dist_api_dir=dist_api_dir, remote_base=remote_base)
    if payload is None:
        return {"available": False, "error": "analogs_latest.json unavailable locally or remotely"}
    key = market.lower().strip()
    if key != "all" and key in payload.get("markets", {}):
        return {
            "schema_version": payload.get("schema_version"),
            "asof": payload.get("asof"),
            "market": key,
            "data": payload["markets"][key],
        }
    return payload


def get_research_radar(
    *,
    research_dir: Path | None = None,
    dist_api_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
) -> dict[str, Any]:
    root = research_dir or Path("research")
    if root.is_dir():
        return scan_research(root)
    payload = _fetch_endpoint("research_radar.json", dist_api_dir=dist_api_dir, remote_base=remote_base)
    return payload or {"available": False, "error": "research_radar unavailable"}


def get_investment_index_shadow(
    market: str = "all",
    *,
    dist_api_dir: Path | None = None,
    silver_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
) -> dict[str, Any]:
    from finsynapse.eval.shadow import load_shadow_summary

    payload = load_shadow_summary(silver_dir or _cfg.settings.silver_dir)
    if payload is None:
        payload = _fetch_endpoint("investment_index_shadow.json", dist_api_dir=dist_api_dir, remote_base=remote_base)
    if payload is None:
        return {"available": False, "error": "investment_index_shadow.json unavailable locally or remotely"}
    key = market.lower().strip()
    if key != "all" and key in payload.get("markets", {}):
        return {
            "schema_version": payload.get("schema_version"),
            "model_version": payload.get("model_version"),
            "status": payload.get("status"),
            "asof": payload.get("asof"),
            "market": key,
            "data": payload["markets"][key],
            "scoreboard": (payload.get("scoreboard") or {}).get("by_market", {}).get(key),
        }
    return payload


def pack_research_context(
    *,
    market: str = "all",
    ticker: str | None = None,
    industry: str | None = None,
    dist_api_dir: Path | None = None,
    silver_dir: Path | None = None,
    research_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
) -> str:
    """Build a concise (<1.5k tokens) deterministic Markdown context snapshot for research agents."""
    mkt_filter = market.lower().strip()
    target_markets = [mkt_filter] if mkt_filter in ("us", "cn", "hk") else ["cn", "hk", "us"]

    lines: list[str] = ["# FinSynapse T+1 Research Context Pack"]
    temp = get_market_temperature("all", dist_api_dir=dist_api_dir, remote_base=remote_base)
    if temp.get("markets"):
        lines.append(f"\n## 1. Market Temperature (as_of: {temp.get('asof')})")
        for m in target_markets:
            row = temp["markets"].get(m)
            if not row or not row.get("available"):
                lines.append(f"- **{m.upper()}**: pending / unavailable")
                continue
            sub = row.get("sub_temperatures", {})
            chg = row.get("change_1w", {}).get("overall")
            chg_s = f"{chg:+.1f}°" if isinstance(chg, (int, float)) else "—"
            ov = row.get("overall")
            ov_s = f"{ov:.1f}°" if isinstance(ov, (int, float)) else "—"
            lines.append(
                f"- **{m.upper()}** ({row.get('asof')}): overall `{ov_s}` (1w {chg_s}) | "
                f"val={sub.get('valuation')} sent={sub.get('sentiment')} liq={sub.get('liquidity')} | quality={row.get('data_quality')}"
            )

    analogs = get_historical_analogs("all", dist_api_dir=dist_api_dir, remote_base=remote_base)
    if analogs.get("markets"):
        lines.append("\n## 2. Historical 1Y Conditional Odds (Current ±10° Band)")
        for m in target_markets:
            am = analogs["markets"].get(m) or {}
            band = am.get("current_band") or {}
            if band.get("n_cases"):
                lines.append(
                    f"- **{m.upper()}** [{band['band_low']}°–{band['band_high']}°, n={band['n_cases']}]: "
                    f"1Y win={band['win_rate_pct']}%, median={band['return_p50_pct']:+.1f}% "
                    f"(P25..P75: {band['return_p25_pct']:+.1f}%..{band['return_p75_pct']:+.1f}%), "
                    f"median maxDD={band['max_drawdown_p50_pct']:.1f}%"
                )

    sectors = get_sector_rotation("all", dist_api_dir=dist_api_dir, silver_dir=silver_dir, remote_base=remote_base)
    if sectors.get("markets"):
        lines.append(f"\n## 3. Sector Rotation & Crowding (as_of: {sectors.get('asof')})")
        for m in target_markets:
            sm = sectors["markets"].get(m)
            if not sm:
                continue
            b = sm.get("summary_buckets", {})
            lines.append(
                f"- **{m.upper()}** (week {sm.get('week_as_of')} vs {sm['benchmark']['code']}): "
                f"golden={b.get('golden_watch', [])} | overheated={b.get('overheated_warning', [])} | "
                f"cold={b.get('contrarian_cold', [])}"
            )
            if industry:
                needle = industry.lower()
                matched = [
                    it
                    for it in sm.get("items", [])
                    if needle in it["zh"].lower() or needle in it["en"].lower() or needle in it["code"].lower()
                ]
                for it in matched[:5]:
                    lines.append(
                        f"  - match `{it['code']}` {it['zh']}: Q={it['quadrant']} R={it['rs_ratio']} M={it['rs_momentum']} "
                        f"ex60={it['excess_60d']}% crowd={it['crowding_score']} ({it['signal_tag']})"
                    )

    shadow = get_investment_index_shadow(
        "all", dist_api_dir=dist_api_dir, silver_dir=silver_dir, remote_base=remote_base
    )
    if shadow.get("markets"):
        lines.append(f"\n## 4. Investment Index v2.1 Shadow Mode (as_of: {shadow.get('asof')})")
        for m in target_markets:
            sm = shadow["markets"].get(m)
            if not sm:
                continue
            comps = ", ".join(f"{c['id']}={c['value']}" for c in sm.get("components", []))
            lines.append(
                f"- **{m.upper()}**: v1=`{sm.get('v1_score')}` vs v2.1=`{sm.get('v2_score')}` "
                f"(Δ={sm.get('delta_v2_minus_v1'):+.1f}) | {comps}"
            )

    radar = get_research_radar(research_dir=research_dir, dist_api_dir=dist_api_dir, remote_base=remote_base)
    reports = radar.get("reports") or []
    if reports:
        filtered = reports
        if ticker:
            tk = ticker.lower()
            filtered = [
                r for r in filtered if any(tk in t.lower() for t in r.get("tickers", [])) or tk in r["title"].lower()
            ]
        if industry:
            ind = industry.lower()
            filtered = [r for r in filtered if ind in (r.get("industry") or "").lower() or ind in r["title"].lower()]
        lines.append(f"\n## 5. Existing Research Reports ({len(filtered)} matched / {len(reports)} total)")
        for r in filtered[:8]:
            lines.append(
                f"- [{r['kind']}] **{r['title']}** (`{r['path']}`) | as_of={r['as_of']} | "
                f"status={r['review_status']} (stale_after={r['stale_after']}) | rating={r['rating'] or '—'}"
            )

    return "\n".join(lines) + "\n"


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "get_market_temperature",
        "description": "Get latest T+1 CN/HK/US market temperature (0-100), valuation/sentiment/liquidity sub-temps, 1-week changes, and data quality.",
        "inputSchema": {
            "type": "object",
            "properties": {"market": {"type": "string", "enum": ["all", "cn", "hk", "us"], "default": "all"}},
        },
    },
    {
        "name": "get_sector_rotation",
        "description": "Get latest weekly RRG rotation coordinates, 6-week trails, and 3Y composite crowding scores across 30 CN/HK/US sector & theme ETFs.",
        "inputSchema": {
            "type": "object",
            "properties": {"market": {"type": "string", "enum": ["all", "cn", "hk", "us"], "default": "all"}},
        },
    },
    {
        "name": "get_historical_analogs",
        "description": "Get historical 1-year (252-session) conditional forward return and max-drawdown distributions for each market's current temperature band.",
        "inputSchema": {
            "type": "object",
            "properties": {"market": {"type": "string", "enum": ["all", "cn", "hk", "us"], "default": "all"}},
        },
    },
    {
        "name": "get_research_radar",
        "description": "List existing company and supply-chain research reports under research/ with as_of, stale_after review status, tickers, and ratings.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_investment_index_shadow",
        "description": "Get Shadow Mode Investment Index v2.1 (zero-tuned equal-weight) vs v1 side-by-side scores, factor attribution, and matured backtest scoreboard.",
        "inputSchema": {
            "type": "object",
            "properties": {"market": {"type": "string", "enum": ["all", "cn", "hk", "us"], "default": "all"}},
        },
    },
    {
        "name": "pack_research_context",
        "description": "Generate a concise (<1.5k tokens) Markdown context pack combining macro temperature, historical odds, sector rotation, v2.1 shadow, and existing research.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "market": {"type": "string", "enum": ["all", "cn", "hk", "us"], "default": "all"},
                "ticker": {"type": "string"},
                "industry": {"type": "string"},
            },
        },
    },
]


def handle_mcp_request(
    request: dict[str, Any],
    *,
    dist_api_dir: Path | None = None,
    silver_dir: Path | None = None,
    research_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    method = request.get("method")
    req_id = request.get("id")
    params = request.get("params") or {}

    if method == "notifications/initialized" or req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "get_market_temperature":
                res = get_market_temperature(
                    str(args.get("market", "all")), dist_api_dir=dist_api_dir, remote_base=remote_base
                )
                text = json.dumps(res, ensure_ascii=False, indent=2)
            elif name == "get_sector_rotation":
                res = get_sector_rotation(
                    str(args.get("market", "all")),
                    dist_api_dir=dist_api_dir,
                    silver_dir=silver_dir,
                    remote_base=remote_base,
                )
                text = json.dumps(res, ensure_ascii=False, indent=2)
            elif name == "get_historical_analogs":
                res = get_historical_analogs(
                    str(args.get("market", "all")), dist_api_dir=dist_api_dir, remote_base=remote_base
                )
                text = json.dumps(res, ensure_ascii=False, indent=2)
            elif name == "get_research_radar":
                res = get_research_radar(research_dir=research_dir, dist_api_dir=dist_api_dir, remote_base=remote_base)
                text = json.dumps(res, ensure_ascii=False, indent=2)
            elif name == "get_investment_index_shadow":
                res = get_investment_index_shadow(
                    str(args.get("market", "all")),
                    dist_api_dir=dist_api_dir,
                    silver_dir=silver_dir,
                    remote_base=remote_base,
                )
                text = json.dumps(res, ensure_ascii=False, indent=2)
            elif name == "pack_research_context":
                text = pack_research_context(
                    market=str(args.get("market", "all")),
                    ticker=args.get("ticker"),
                    industry=args.get("industry"),
                    dist_api_dir=dist_api_dir,
                    silver_dir=silver_dir,
                    research_dir=research_dir,
                    remote_base=remote_base,
                )
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": False},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True},
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(
    *,
    dist_api_dir: Path | None = None,
    silver_dir: Path | None = None,
    research_dir: Path | None = None,
    remote_base: str | None = PUBLIC_API_BASE,
) -> None:
    """Run line-delimited JSON-RPC 2.0 MCP server over stdin/stdout."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_mcp_request(
            req,
            dist_api_dir=dist_api_dir,
            silver_dir=silver_dir,
            research_dir=research_dir,
            remote_base=remote_base,
        )
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
