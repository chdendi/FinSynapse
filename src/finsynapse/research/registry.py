"""Read-only scanner for research/stocks and research/industry Markdown frontmatter."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml

RESEARCH_RADAR_SCHEMA_VERSION = "1.0.0"
DEFAULT_RESEARCH_DIR = Path("research")
REPO_BLOB_BASE = "https://github.com/chdendi/FinSynapse/blob/main"
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", re.S)
_RATING_RE = re.compile(r"(?:综合评级|研究结论|投资结论|评级|Rating)[^\n]*?(积极|中性|谨慎|回避)")
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_SLUG_DATE_RE = re.compile(r"-(\d{4})(\d{2})(\d{2})\.md$")


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        m = _DATE_RE.search(value.strip())
        if m:
            try:
                return date.fromisoformat(m.group(1))
            except ValueError:
                return None
    return None


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value).strip()]


def _parse_report(path: Path, root: Path, kind: str, today: date) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    meta: dict[str, Any] = {}
    body = text
    m = _FRONTMATTER_RE.match(text)
    if m:
        try:
            loaded = yaml.safe_load(m.group(1))
            if isinstance(loaded, dict):
                meta = loaded
        except yaml.YAMLError:
            meta = {}
        body = text[m.end() :]

    rel_path = path.relative_to(root.parent).as_posix() if root.parent in path.parents else path.as_posix()
    title = str(meta.get("title") or "").strip()
    if not title:
        for line in body.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
    if not title:
        title = path.stem

    as_of = _as_date(meta.get("as_of"))
    if as_of is None:
        sm = _SLUG_DATE_RE.search(path.name)
        if sm:
            try:
                as_of = date(int(sm.group(1)), int(sm.group(2)), int(sm.group(3)))
            except ValueError:
                as_of = None

    stale_after = _as_date(meta.get("review_date") or meta.get("stale_after"))
    days_until_stale = (stale_after - today).days if stale_after is not None else None
    if stale_after is None:
        review_status = "unscheduled"
    elif days_until_stale < 0:
        review_status = "overdue"
    elif days_until_stale <= 14:
        review_status = "due_soon"
    else:
        review_status = "fresh"

    rating = str(meta.get("rating") or "").strip() or None
    if not rating:
        rm = _RATING_RE.search(body)
        if rm:
            rating = rm.group(1)

    markets = _as_str_list(meta.get("markets"))
    if not markets and kind == "stock":
        # Infer from research/stocks/<market>/...
        parts = path.relative_to(root).parts
        if len(parts) >= 3:
            markets = [parts[1]]

    industry = str(meta.get("industry") or "").strip() or None
    if not industry and kind == "industry":
        parts = path.relative_to(root).parts
        if len(parts) >= 3:
            industry = parts[1]

    template_ver = str(meta.get("template_version") or "").strip() or "legacy"

    return {
        "kind": kind,
        "path": rel_path,
        "github_url": f"{REPO_BLOB_BASE}/{rel_path}",
        "title": title,
        "as_of": as_of.isoformat() if as_of else None,
        "stale_after": stale_after.isoformat() if stale_after else None,
        "days_until_stale": days_until_stale,
        "review_status": review_status,
        "tickers": _as_str_list(meta.get("tickers")),
        "markets": markets,
        "industry": industry,
        "rating": rating,
        "confidence": str(meta.get("confidence") or "").strip() or None,
        "template_version": template_ver,
    }


def scan_research(
    research_dir: Path | str = DEFAULT_RESEARCH_DIR,
    *,
    today: date | None = None,
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    """Scan research/stocks and research/industry read-only and return structured radar payload."""
    root = Path(research_dir)
    ref_day = today or datetime.now(UTC).date()
    stamp = generated_at_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    reports: list[dict[str, Any]] = []
    for sub, kind in (("stocks", "stock"), ("industry", "industry")):
        folder = root / sub
        if not folder.is_dir():
            continue
        for md in sorted(folder.rglob("*.md")):
            if md.name.lower() == "readme.md":
                continue
            reports.append(_parse_report(md, root, kind, ref_day))

    # Sort: newest as_of first, then title
    reports.sort(key=lambda r: (r["as_of"] or "", r["title"]), reverse=True)

    counts = {
        "total": len(reports),
        "stocks": sum(1 for r in reports if r["kind"] == "stock"),
        "industry": sum(1 for r in reports if r["kind"] == "industry"),
        "overdue": sum(1 for r in reports if r["review_status"] == "overdue"),
        "due_soon": sum(1 for r in reports if r["review_status"] == "due_soon"),
        "fresh": sum(1 for r in reports if r["review_status"] == "fresh"),
        "unscheduled": sum(1 for r in reports if r["review_status"] == "unscheduled"),
    }
    return {
        "schema_version": RESEARCH_RADAR_SCHEMA_VERSION,
        "asof": ref_day.isoformat(),
        "generated_at_utc": stamp,
        "counts": counts,
        "reports": reports,
    }
