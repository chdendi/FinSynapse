"""Archive the official series behind the public US economy page."""

from __future__ import annotations

import base64
import json
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from finsynapse import config
from finsynapse.providers.retry import create_session

FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"
GROUPS = {
    "monthly": (
        "CPIAUCSL",
        "CPILFESL",
        "CPIAUCNS",
        "CPILFENS",
        "PCEPI",
        "PCEPILFE",
        "UNRATE",
        "PAYEMS",
        "PCEC96",
        "RSAFS",
        "INDPRO",
    ),
    "quarterly": ("A191RL1Q225SBEA", "GDPC1"),
    "claims": ("ICSA",),
    "policy": ("DFF", "DFEDTARL", "DFEDTARU"),
    "treasuries": ("DGS2", "DGS10", "T10Y2Y"),
    "fed_assets": ("WALCL",),
}


def fetch() -> Path:
    now = datetime.now(UTC)
    start = date(now.year - 6, 1, 1)
    groups = {}
    with create_session(
        total_retries=1, status_forcelist=(500, 502, 503, 504), respect_retry_after_header=False
    ) as session:
        for group, codes in GROUPS.items():
            response = session.get(FRED_CSV, params={"id": ",".join(codes), "cosd": start.isoformat()}, timeout=(6, 20))
            response.raise_for_status()
            if not response.content.startswith((b"observation_date,", b"DATE,", b"PK\x03\x04")):
                raise RuntimeError(f"FRED returned an unexpected response for {group}")
            groups[group] = {
                "series": list(codes),
                "url": response.url,
                "media_type": response.headers.get("Content-Type", ""),
                "body_base64": base64.b64encode(response.content).decode("ascii"),
            }
    root = config.settings.bronze_dir / "us_economy"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{now:%Y-%m-%d}.json"
    payload = {"source": "fred", "fetched_at": now.isoformat(), "start_date": start.isoformat(), "groups": groups}
    with TemporaryDirectory(dir=root) as staging:
        staged = Path(staging) / path.name
        staged.write_text(json.dumps(payload), encoding="utf-8")
        staged.replace(path)
    return path
