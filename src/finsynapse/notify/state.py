"""Detect notable state transitions with hysteresis to protect long-term investors from whipsaw noise.

Only emit meaningful STATE CHANGES:
  1. Market temperature zone crossings with a 5-degree hysteresis buffer
     (enter cold <30°, exit only >=35°; enter hot >=70°, exit only <=65°).
  2. Sub-temperature extreme crossings (<10° or >90°).
  3. Sector ETF newly crossing into crowding warning (>=80) or deep cold (<=20).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from finsynapse import config as _cfg
from finsynapse.dashboard.data import MARKETS, load
from finsynapse.research.registry import scan_research

HYSTERESIS_BUFFER = 5.0
SUB_NAMES = ("valuation", "sentiment", "liquidity")


def zone(value: float) -> str:
    """Raw instantaneous zone classifier (matches plan §11.3 / dashboard chart bands)."""
    if pd.isna(value):
        return "unknown"
    if value < 30:
        return "cold"
    if value < 70:
        return "mid"
    return "hot"


def hysteresis_zone(value: float, prev_zone: str, buffer: float = HYSTERESIS_BUFFER) -> str:
    """Schmitt-trigger zone transition that suppresses boundary jitter (e.g. 29.8° <-> 30.2°)."""
    if pd.isna(value):
        return "unknown"
    if prev_zone == "cold":
        if value >= 70.0:
            return "hot"
        return "mid" if value >= 30.0 + buffer else "cold"
    if prev_zone == "hot":
        if value < 30.0:
            return "cold"
        return "mid" if value <= 70.0 - buffer else "hot"
    return zone(value)


def stable_zone_series(values: pd.Series, buffer: float = HYSTERESIS_BUFFER) -> list[str]:
    """Walk a chronological temperature series and return its hysteresis-stabilized zone labels."""
    out: list[str] = []
    current = "unknown"
    for v in values:
        if pd.isna(v):
            out.append("unknown")
            continue
        current = zone(float(v)) if current == "unknown" else hysteresis_zone(float(v), current, buffer=buffer)
        out.append(current)
    return out


@dataclass(frozen=True)
class Event:
    market: str
    date: str
    kind: str  # "zone_crossing" | "sub_extreme" | "sector_crowding" | "research_due"
    summary: str
    details: dict


def _pick_meaningful_pair(sub: pd.DataFrame) -> tuple[pd.Series, pd.Series] | None:
    """Pick (yesterday, today) where BOTH rows have the same data_quality
    classification. Skips phantom rows where only ffill'd monthly data is
    present (would otherwise produce false zone crossings)."""
    qualified = _qualified_history(sub)
    if len(qualified) < 2:
        return None
    return qualified.iloc[-2], qualified.iloc[-1]


def _qualified_history(sub: pd.DataFrame) -> pd.DataFrame:
    sub = sub.dropna(subset=["overall"]).sort_values("date").reset_index(drop=True)
    if len(sub) < 2:
        return pd.DataFrame()
    sub["_completeness"] = sub[["valuation", "sentiment", "liquidity"]].notna().sum(axis=1)
    target = sub["_completeness"].max()
    qualified = sub[sub["_completeness"] == target]
    if len(qualified) < 2:
        recent = sub.tail(30)
        target = recent["_completeness"].max()
        qualified = recent[recent["_completeness"] == target]
    return qualified.reset_index(drop=True)


def detect_sector_changes(
    silver_dir: Path | None = None,
    *,
    hot_threshold: float = 80.0,
    cold_threshold: float = 20.0,
) -> list[Event]:
    """Emit state-change alerts only when a sector ETF newly crosses >=80 (overheated) or <=20 (cold)."""
    base = Path(silver_dir) if silver_dir is not None else _cfg.settings.silver_dir
    daily_path = base / "sectors" / "sectors_daily.parquet"
    if not daily_path.is_file():
        return []
    try:
        df = pd.read_parquet(daily_path)
    except Exception:
        return []
    if df.empty or not {"market", "code", "date", "crowding_score"}.issubset(df.columns):
        return []

    events: list[Event] = []
    df = df.dropna(subset=["crowding_score"]).sort_values(["market", "code", "date"])
    for (market, code), grp in df.groupby(["market", "code"], sort=False):
        if len(grp) < 2:
            continue
        prev_score = float(grp.iloc[-2]["crowding_score"])
        curr_score = float(grp.iloc[-1]["crowding_score"])
        day = str(pd.Timestamp(grp.iloc[-1]["date"]).date())
        if curr_score >= hot_threshold and prev_score < hot_threshold:
            events.append(
                Event(
                    market=str(market).upper(),
                    date=day,
                    kind="sector_crowding",
                    summary=f"{str(market).upper()} 行业拥挤预警: {code} 升至 {curr_score:.1f} (前值 {prev_score:.1f})",
                    details={
                        "code": str(code),
                        "direction": "overheated",
                        "score": curr_score,
                        "prev_score": prev_score,
                    },
                )
            )
        elif curr_score <= cold_threshold and prev_score > cold_threshold:
            events.append(
                Event(
                    market=str(market).upper(),
                    date=day,
                    kind="sector_crowding",
                    summary=f"{str(market).upper()} 行业进入冰点: {code} 降至 {curr_score:.1f} (前值 {prev_score:.1f})",
                    details={
                        "code": str(code),
                        "direction": "cold",
                        "score": curr_score,
                        "prev_score": prev_score,
                    },
                )
            )
    return events


def detect_research_due(research_dir: Path | None = None, *, today: date | None = None) -> list[Event]:
    """Return alerts for research reports whose review/stale_after date is due within 14 days."""
    root = research_dir or Path("research")
    if not root.is_dir():
        return []
    radar = scan_research(root, today=today)
    events: list[Event] = []
    for rep in radar["reports"]:
        if rep["review_status"] == "due_soon":
            events.append(
                Event(
                    market="/".join(m.upper() for m in rep["markets"]) or "RESEARCH",
                    date=radar["asof"],
                    kind="research_due",
                    summary=f"研报重审临期: {rep['title']} (到期 {rep['stale_after']})",
                    details={
                        "path": rep["path"],
                        "stale_after": rep["stale_after"],
                        "days_left": rep["days_until_stale"],
                    },
                )
            )
    return events


def detect_changes(
    *,
    temperature_df: pd.DataFrame | None = None,
    silver_dir: Path | None = None,
    include_sectors: bool = True,
    include_research: bool = False,
) -> list[Event]:
    """Return all noteworthy hysteresis-filtered events found in the latest silver layer."""
    if temperature_df is None:
        data = load()
        temp_df = data.temperature
        resolved_silver = silver_dir or data.silver_dir
    else:
        temp_df = temperature_df
        resolved_silver = silver_dir or _cfg.settings.silver_dir

    events: list[Event] = []
    if not temp_df.empty:
        for market in MARKETS:
            sub = temp_df[temp_df["market"] == market]
            if sub.empty:
                continue
            qualified = _qualified_history(sub)
            if len(qualified) < 2:
                continue
            zones = stable_zone_series(qualified["overall"], buffer=HYSTERESIS_BUFFER)
            yesterday = qualified.iloc[-2]
            today = qualified.iloc[-1]
            z_yesterday = zones[-2]
            z_today = zones[-1]

            if z_today != z_yesterday and z_today != "unknown" and z_yesterday != "unknown":
                arrow = "🔥" if z_today == "hot" else ("🧊" if z_today == "cold" else "🌤")
                events.append(
                    Event(
                        market=market.upper(),
                        date=str(pd.Timestamp(today["date"]).date()),
                        kind="zone_crossing",
                        summary=(
                            f"{market.upper()} {z_yesterday}→{z_today} {arrow} "
                            f"({yesterday['overall']:.1f}°→{today['overall']:.1f}°)"
                        ),
                        details={
                            "from_zone": z_yesterday,
                            "to_zone": z_today,
                            "from_overall": float(yesterday["overall"]),
                            "to_overall": float(today["overall"]),
                            "hysteresis_buffer": HYSTERESIS_BUFFER,
                        },
                    )
                )

            for s in SUB_NAMES:
                t_val = today.get(s)
                y_val = yesterday.get(s)
                if pd.isna(t_val) or pd.isna(y_val):
                    continue
                t_extreme = t_val < 10 or t_val > 90
                y_extreme = y_val < 10 or y_val > 90
                if t_extreme and not y_extreme:
                    direction = "极冷" if t_val < 10 else "极热"
                    events.append(
                        Event(
                            market=market.upper(),
                            date=str(pd.Timestamp(today["date"]).date()),
                            kind="sub_extreme",
                            summary=f"{market.upper()} {s} 进入{direction}区 ({t_val:.0f}°)",
                            details={"sub": s, "value": float(t_val), "prev_value": float(y_val)},
                        )
                    )

    if include_sectors:
        events.extend(detect_sector_changes(resolved_silver))
    if include_research:
        events.extend(detect_research_due())
    return events


def build_status_banner(events: list[Event], lang: str = "zh") -> dict[str, Any]:
    """Build quiet-default or exception banner view model for the homepage cockpit."""
    if not events:
        return {
            "quiet": True,
            "badge": "静默确认" if lang == "zh" else "All Quiet",
            "headline": (
                "今日三地无结构性区间切换或新增极端拥挤预警，按既定长线计划持有。"
                if lang == "zh"
                else "No structural regime crossing or new crowding alert across CN / HK / US — stay on plan."
            ),
            "items": [],
        }
    return {
        "quiet": False,
        "badge": f"异动提示 · {len(events)}" if lang == "zh" else f"Alerts · {len(events)}",
        "headline": events[0].summary,
        "items": [e.summary for e in events[:4]],
    }


def serialize(events: list[Event]) -> list[dict]:
    return [asdict(e) for e in events]
