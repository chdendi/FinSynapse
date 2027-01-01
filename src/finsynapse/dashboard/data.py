from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

import pandas as pd

from finsynapse import config as _cfg
from finsynapse.dashboard.market_desk import closing_sessions, temperature_for_sessions
from finsynapse.transform.divergence import PAIR_MARKETS, refresh_descriptions

MARKETS = ("cn", "hk", "us")


@dataclass
class DashboardData:
    temperature: pd.DataFrame
    macro: pd.DataFrame
    percentile: pd.DataFrame
    divergence: pd.DataFrame
    health: pd.DataFrame
    silver_dir: Path

    sessions: dict[str, str | None] | None = None
    raw_temperature_asof: str | None = None

    def for_publication(self, generated_utc: str | None = None) -> DashboardData:
        """One Beijing edition for HTML, brief and API. Keep raw silver unchanged."""
        if self.sessions is not None:
            return self
        stamp = generated_utc or os.getenv("FINSYNAPSE_EDITION_UTC") or pd.Timestamp.now("UTC").isoformat()
        cn = None
        if not self.macro.empty:
            cn = self.macro.loc[self.macro["indicator"].eq("csi300") & self.macro["value"].notna(), "date"]
        sessions = closing_sessions(stamp, cn)
        edition = pd.Timestamp(stamp).tz_convert("Asia/Shanghai").date()
        temperature = temperature_for_sessions(self.temperature, sessions, pd.Timestamp(edition))
        div = self.divergence
        if not div.empty:
            markets = div["pair_name"].map(PAIR_MARKETS)
            div = refresh_descriptions(div.loc[pd.to_datetime(div["date"]) <= pd.to_datetime(markets.map(sessions))])

        def observed(frame: pd.DataFrame) -> pd.DataFrame:
            if frame.empty:
                return frame
            names = frame["indicator"]
            markets = pd.Series("us", index=names.index)
            markets.loc[names.str.startswith(("cn_", "csi"))] = "cn"
            markets.loc[names.str.startswith(("hk_", "hsi", "hkdcny", "cn_south"))] = "hk"
            return frame.loc[pd.to_datetime(frame["date"]) <= pd.to_datetime(markets.map(sessions))]

        raw = self.asof()
        return replace(
            self,
            sessions=sessions,
            temperature=temperature,
            divergence=div,
            macro=observed(self.macro),
            percentile=observed(self.percentile),
            raw_temperature_asof=raw.date().isoformat() if raw is not None else None,
        )

    def latest_per_market(self) -> dict[str, pd.Series]:
        """Use only exact session matches for a publication.

        For raw (non-publication) analysis pick the most informative recent row.

        Naive `tail(1)` would pick rows where monthly indicators were
        ffill'd past the last available daily date, leaving daily sub-temps
        NaN (e.g. M2 ffilled to today but VIX hasn't updated yet). Instead,
        within the last 10 trading days, pick the row with maximum
        effective completeness (real data + structurally-expected gaps,
        e.g. HK sentiment during CN mainland holidays); tiebreak by latest
        date. Falls back to raw `subtemp_completeness` for older silver
        snapshots that predate the `effective_completeness` column.
        """
        out = {}
        if self.temperature.empty:
            return out
        if self.sessions is not None:
            target = pd.to_datetime(self.temperature["market"].map(self.sessions))
            current = self.temperature.loc[pd.to_datetime(self.temperature["date"]).eq(target)]
            current = current.dropna(how="all", subset=["overall", "valuation", "sentiment", "liquidity"])
            return {row["market"]: row for _, row in current.iterrows()}
        temp = self.temperature.copy()
        for m in MARKETS:
            sub = temp[temp["market"] == m].copy()
            if sub.empty:
                continue
            if "effective_completeness" in sub.columns:
                sub["_completeness"] = sub["effective_completeness"]
            elif "subtemp_completeness" in sub.columns:
                sub["_completeness"] = sub["subtemp_completeness"]
            else:
                sub["_completeness"] = sub[["valuation", "sentiment", "liquidity"]].notna().sum(axis=1)
            recent = sub.sort_values("date").tail(10)
            best = recent.sort_values(["_completeness", "date"], ascending=[False, False]).iloc[0]
            out[m] = best
        return out

    def latest_complete_date(self) -> dict[str, str | None]:
        """Latest date per market where all 3 sub-temperatures are available.

        Returns date strings (YYYY-MM-DD) or None for markets with no
        data. This is the truthful "latest good date" — distinct from
        `asof()` which returns the raw max date from temperature.parquet
        and may include rows that are incomplete or misleading.
        """
        out: dict[str, str | None] = {}
        if self.temperature.empty:
            return {m: None for m in MARKETS}
        temp = self.temperature.copy()
        temp["date"] = pd.to_datetime(temp["date"])
        for m in MARKETS:
            sub = temp[temp["market"] == m]
            if sub.empty:
                out[m] = None
                continue
            complete = sub[sub["is_complete"] == True] if "is_complete" in sub.columns else sub  # noqa: E712
            if complete.empty:
                out[m] = None
            else:
                latest = complete["date"].max()
                out[m] = latest.strftime("%Y-%m-%d") if pd.notna(latest) else None
        return out

    def market_asof(self) -> dict[str, str | None]:
        """Per-market date actually used by `latest_per_market()`.

        This is the date users should see beside each market. It can differ
        across CN/HK/US because market holidays, weekends, and upstream vendor
        latency do not line up.
        """
        latest = self.latest_per_market()
        out: dict[str, str | None] = {}
        for m in MARKETS:
            row = latest.get(m)
            if row is None:
                out[m] = None
                continue
            d = pd.to_datetime(row["date"])
            out[m] = d.strftime("%Y-%m-%d") if pd.notna(d) else None
        return out

    def effective_asof(self) -> pd.Timestamp | None:
        """Latest date among per-market rows actually shown to users."""
        dates = [pd.to_datetime(d) for d in self.market_asof().values() if d]
        if dates:
            return max(dates)
        return None if self.sessions is not None else self.asof()

    def asof(self) -> pd.Timestamp | None:
        if self.temperature.empty:
            return None
        return pd.to_datetime(self.temperature["date"].max())


def load(silver_dir: Path | None = None) -> DashboardData:
    silver = Path(silver_dir or _cfg.settings.silver_dir)

    def _read(name: str) -> pd.DataFrame:
        p = silver / name
        if not p.exists():
            return pd.DataFrame()
        return pd.read_parquet(p)

    return DashboardData(
        temperature=_read("temperature_daily.parquet"),
        macro=_read("macro_daily.parquet"),
        percentile=_read("percentile_daily.parquet"),
        divergence=_read("divergence_daily.parquet"),
        health=_read("health_log.parquet"),
        silver_dir=silver,
    )
