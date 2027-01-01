from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import markdown as _md
import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from plotly.utils import PlotlyJSONEncoder

from finsynapse.dashboard import charts, cn_etf, market_desk, market_observations, research, sectors, us_economy
from finsynapse.dashboard.api import write_all as _write_api_endpoints
from finsynapse.dashboard.data import MARKETS, DashboardData, load
from finsynapse.dashboard.historical_events import event_label
from finsynapse.dashboard.i18n import (
    DEFAULT_LANG,
    SUPPORTED,
    TRANSLATIONS,
    indicator_plain_name,
    t,
)
from finsynapse.dashboard.view_models import (
    MARKET_META,
    _build_divergence_cards,
    _build_market_cards,
    _market_history_stats,
    _recent_hk_divergence,
)
from finsynapse.notify.state import build_status_banner, detect_changes
from finsynapse.providers import cn_etf as etftrack
from finsynapse.report.brief import BriefMeta, list_briefs, load_latest_narrative
from finsynapse.research.registry import scan_research
from finsynapse.transform.analogs import build_analogs
from finsynapse.transform.temperature import WeightsConfig

# Public source repo — surfaced in the footer and on the glossary page.
REPO_URL = "https://github.com/chdendi/FinSynapse"
BJT = ZoneInfo("Asia/Shanghai")


def _build_generated_at(now: datetime | None = None) -> dict[str, str]:
    """Timestamp shared by rendered HTML and JSON manifest."""
    if now is None and (stamp := os.getenv("FINSYNAPSE_EDITION_UTC")):
        now = datetime.fromisoformat(stamp)
    utc = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    return {
        "utc": utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "bjt": utc.astimezone(BJT).strftime("%Y-%m-%d %H:%M BJT"),
    }


def _clarity_id() -> str | None:
    """Microsoft Clarity project ID, injected via the CLARITY_PROJECT_ID env var
    (set in the daily.yml workflow from a repo Variable). Absent in local dev so
    previews don't pollute production analytics — the partial renders to nothing
    when this is None."""
    val = os.environ.get("CLARITY_PROJECT_ID", "").strip()
    return val or None


def _fig_to_json(fig) -> str:
    return json.dumps(fig.to_dict(), cls=PlotlyJSONEncoder)


def _i18n_namespace(lang: str) -> SimpleNamespace:
    """Pre-resolve every translation key for the template (`tx.foo` access)."""
    return SimpleNamespace(**{k: t(k, lang) for k in TRANSLATIONS})


def _build_sector_pulse(sector_view: dict | None, lang: str) -> list[dict[str, str]]:
    if not sector_view or not sector_view.get("markets"):
        return []
    pills: list[dict[str, str]] = []
    for mkey in ("us", "cn", "hk"):
        m = sector_view["markets"].get(mkey)
        if not m:
            continue
        by_code = {it["code"]: it for it in m.get("items", [])}
        buckets = m.get("summary_buckets") or {}
        hot = buckets.get("overheated_warning") or []
        golden = buckets.get("golden_watch") or []
        label_prefix = mkey.upper()
        if hot:
            names = [f"{by_code[c]['zh' if lang == 'zh' else 'en']}({c})" for c in hot[:2] if c in by_code]
            if names:
                tag = "拥挤预警" if lang == "zh" else "Crowded"
                pills.append({"kind": "hot", "text": f"{label_prefix} {tag}: {', '.join(names)}"})
        if golden:
            names = [f"{by_code[c]['zh' if lang == 'zh' else 'en']}({c})" for c in golden[:2] if c in by_code]
            if names:
                tag = "低拥挤关注" if lang == "zh" else "Golden"
                pills.append({"kind": "good", "text": f"{label_prefix} {tag}: {', '.join(names)}"})
    return pills[:6]


def _render_one(
    env: Environment,
    data: DashboardData,
    lang: str,
    alt_href: str,
    archive_href: str,
    glossary_href: str,
    generated_at: dict[str, str],
    etf_snapshot: dict,
    latest_brief: BriefMeta | None,
    sessions: dict[str, str | None],
    *,
    time_series_href: str,
    status_banner: dict | None = None,
    sector_pulse: list[dict[str, str]] | None = None,
    analogs: dict | None = None,
) -> tuple[str, dict[str, dict]]:
    edition = pd.Timestamp(generated_at["utc"]).tz_convert(BJT).date()
    temperature = data.temperature
    # Use the actual T+1 row when it exists. An older snapshot is only evidence
    # of the last available date and cannot replace a reading for that session.
    eligible = temperature.dropna(how="all", subset=["overall", "valuation", "sentiment", "liquidity"]).sort_values(
        "date", kind="stable"
    )
    latest = {row["market"]: row for _, row in eligible.drop_duplicates("market", keep="last").iterrows()}
    history_market = next(iter(latest), MARKETS[0])
    history_stats = _market_history_stats(temperature)

    data_quality = {market: row.get("data_quality", "ok") for market, row in latest.items()}

    # Build one time-series figure per market; written to external JSON asset so
    # index.html stays lightweight (<200KB) while keeping instant client-side tab switching.
    time_series_figs: dict[str, dict] = {}
    for market in MARKETS:
        if (temperature["market"] == market).any():
            time_series_figs[market] = charts.time_series(temperature, market, lang).to_dict()
    if history_market not in time_series_figs and time_series_figs:
        history_market = next(iter(time_series_figs))
    divergence_json = _fig_to_json(charts.divergence_recent(data.divergence, lang=lang))

    # Latest LLM-narrated brief, if any. Same brief.md is used for both lang
    # variants — the LLM-written paragraph is bilingual-friendly Chinese; we
    # don't auto-translate to keep the source of truth single (matches
    # README / config policy of avoiding translation drift).
    narrative_md, narrative_asof = load_latest_narrative()
    known_sessions = [session for session in sessions.values() if session]
    narrative_html = (
        Markup(_md.markdown(narrative_md, extensions=["extra"]))
        if narrative_md and narrative_asof and known_sessions and narrative_asof == max(known_sessions)
        else ""
    )

    complete_dates = {market: None for market in MARKETS}
    complete = eligible.dropna(subset=["valuation", "sentiment", "liquidity"])
    for market, rows in complete.groupby("market"):
        complete_dates[market] = pd.Timestamp(rows["date"].iloc[-1]).date().isoformat()
    market_cards = _build_market_cards(latest, data_quality, lang, history_stats, complete_dates)
    gauges = {
        card["market"]: _fig_to_json(charts.gauge(card["market"], card["overall"], card["change_1w"], lang))
        for card in market_cards
        if card.get("overall") is not None
    }
    divergence_cards = _build_divergence_cards(data.divergence, lang)
    hk_asof = sessions.get("hk")
    hk_signal = (
        _recent_hk_divergence(
            data.divergence, pd.Timestamp(hk_asof) - market_desk.SIGNAL_LOOKBACK, pd.Timestamp(hk_asof), lang
        )
        if hk_asof
        else None
    )
    if hk_signal and not any(
        card["pair_code"] == hk_signal["pair_code"] and card["date"] == hk_signal["date"] for card in divergence_cards
    ):
        divergence_cards.insert(0, hk_signal)
    desk = market_desk.build_view(market_cards, etf_snapshot, sessions, lang, hk_signal)

    health_summary, health_table = None, []
    if not data.health.empty:
        h = data.health.copy()
        health_summary = {
            "total": len(h),
            "fail": int((h["severity"] == "fail").sum()),
            "warn": int((h["severity"] == "warn").sum()),
        }
        health_table = h.sort_values("date", ascending=False).head(50).to_dict(orient="records")

    template = env.get_template("static.html.j2")
    html = template.render(
        lang=lang,
        tx=_i18n_namespace(lang),
        alt_lang_href=alt_href,
        archive_href=archive_href,
        glossary_href=glossary_href,
        sectors_href=sectors.NAV_HREFS[lang],
        sectors_title=sectors.COPY[lang]["nav_title"],
        research_href=research.NAV_HREFS[lang],
        research_title=research.COPY[lang]["nav_title"],
        us_economy_href=us_economy.FILENAMES[lang],
        us_economy_title=us_economy.COPY[lang]["title"],
        repo_url=REPO_URL,
        clarity_project_id=_clarity_id(),
        page_type="dashboard",
        asof=edition.isoformat(),
        generated_at=generated_at,
        markets=MARKETS,
        gauges=gauges,
        data_quality=data_quality,
        history_market=history_market,
        time_series_href=time_series_href,
        status_banner=status_banner,
        sector_pulse=sector_pulse,
        analogs=analogs,
        market_meta=MARKET_META,
        divergence_json=divergence_json,
        narrative_html=narrative_html,
        narrative_asof=narrative_asof,
        market_cards=market_cards,
        desk=desk,
        latest_brief=latest_brief,
        etf=cn_etf.build_view(etf_snapshot, lang),
        etf_source_url=etftrack.SOURCE_URL,
        observations=market_observations.build_rows(data.macro, lang),
        divergence_cards=divergence_cards,
        health_summary=health_summary,
        health_table=health_table,
    )
    return html, time_series_figs


# Filename convention:
#   zh dashboard  -> index.html (default landing), archive -> briefs.html
#   en dashboard  -> en.html,                       archive -> briefs.en.html
LANG_FILENAME = {"zh": "index.html", "en": "en.html"}
ARCHIVE_FILENAME = {"zh": "briefs.html", "en": "briefs.en.html"}
GLOSSARY_FILENAME = {"zh": "glossary.html", "en": "glossary.en.html"}


def _build_glossary_markets(weights: WeightsConfig, lang: str) -> list[dict]:
    """Flatten weights.yaml into the table shape the glossary template wants:
    one block per market, each carrying its 3 sub-temp weights + a row per
    indicator with (sub, weight-within-block, direction). Indicator names use
    the friendly i18n alias when available."""
    sub_keys = ("valuation", "sentiment", "liquidity")
    out = []
    for market in MARKETS:
        meta = MARKET_META[market]
        sub_w = weights.sub_weights.get(market, {})
        if not sub_w:
            continue
        rows: list[dict] = []
        for sub in sub_keys:
            block = weights.indicator_weights.get(f"{market}_{sub}", {})
            if not block:
                continue
            first = True
            for indicator, spec in block.items():
                rows.append(
                    {
                        "sub_label": t(sub, lang),
                        "sub_weight": float(sub_w.get(sub, 0.0)),
                        "is_first_in_block": first,
                        "indicator": indicator,
                        "indicator_plain": indicator_plain_name(indicator, lang),
                        "weight": float(spec.get("weight", 0.0)),
                        "direction": spec.get("direction", "+"),
                    }
                )
                first = False
        out.append(
            {
                "code": market,
                "label": meta["label"],
                "name_zh": meta["name_zh"],
                "name_en": meta["name_en"],
                "sub_weights": sub_w,
                "indicator_rows": rows,
            }
        )
    return out


def _build_glossary_history_rows(history_stats: dict[str, dict], lang: str) -> list[dict]:
    """Per market: today, all-time hot, all-time cold rows for the explainer
    table. Event labels come from `historical_events.event_label`."""
    rows: list[dict] = []
    for market in MARKETS:
        stats = history_stats.get(market)
        if not stats:
            continue
        meta = MARKET_META[market]
        market_label = f"{meta['label']} {meta['name_zh'] if lang == 'zh' else meta['name_en']}"
        for kind in ("today", "hot", "cold"):
            d = stats[f"{kind}_date"] if kind != "today" else stats["today_date"]
            temp = stats[f"{kind}_temp"] if kind != "today" else stats["today_temp"]
            rows.append(
                {
                    "market_label": market_label,
                    "kind": kind,
                    "date": d.isoformat(),
                    "temperature": temp,
                    "event": event_label(market, d, lang),
                    "is_today": kind == "today",
                    "history_pct": stats["today_pct"],
                }
            )
    return rows


def _render_glossary_pages(env: Environment, out_dir: Path, data: DashboardData, weights: WeightsConfig) -> list[Path]:
    """Render the bilingual glossary explainer pages (glossary.html /
    glossary.en.html). Each page is data-driven from weights.yaml + historical
    extremes from temperature_daily, so it stays in sync with config."""
    template = env.get_template("glossary.html.j2")
    history_stats = _market_history_stats(data.temperature)
    written: list[Path] = []
    for lang in SUPPORTED:
        alt_lang = next(other for other in SUPPORTED if other != lang)
        # Match the dashboard's "default lang lives at index.html" convention.
        alt_lang_href = GLOSSARY_FILENAME[DEFAULT_LANG] if alt_lang == DEFAULT_LANG else GLOSSARY_FILENAME[alt_lang]
        dashboard_href = "index.html" if lang == DEFAULT_LANG else LANG_FILENAME[lang]
        html = template.render(
            lang=lang,
            tx=_i18n_namespace(lang),
            alt_lang_href=alt_lang_href,
            dashboard_href=dashboard_href,
            repo_url=REPO_URL,
            asof=data.effective_asof().date().isoformat() if data.effective_asof() is not None else "",
            markets_meta=_build_glossary_markets(weights, lang),
            history_rows=_build_glossary_history_rows(history_stats, lang),
            clarity_project_id=_clarity_id(),
            page_type="glossary",
        )
        target = out_dir / GLOSSARY_FILENAME[lang]
        target.write_text(html, encoding="utf-8")
        written.append(target)
    return written


def _render_brief_pages(env: Environment, out_dir: Path, briefs: list[BriefMeta]) -> list[Path]:
    """For each brief on disk:
      1. copy raw .md to dist/brief/<date>.md (direct download / share URL)
      2. render dist/brief/<date>.html using the same site chrome

    Single-language only — brief content is Chinese, so chrome stays Chinese.
    English-speaking visitors arriving here from the EN archive still see
    the same content; the back-link is to the (zh) archive page.
    """
    if not briefs:
        return []
    brief_out = out_dir / "brief"
    brief_out.mkdir(parents=True, exist_ok=True)

    template = env.get_template("brief_single.html.j2")
    tx = _i18n_namespace(DEFAULT_LANG)
    written: list[Path] = []

    for b in briefs:
        # 1. raw md copy
        md_dest = brief_out / f"{b.asof}.md"
        shutil.copyfile(b.path, md_dest)
        written.append(md_dest)

        # 2. rendered html
        body_md = b.path.read_text(encoding="utf-8")
        body_html = Markup(_md.markdown(body_md, extensions=["extra"]))
        html = template.render(
            tx=tx,
            asof=b.asof,
            body_html=body_html,
            clarity_project_id=_clarity_id(),
            page_type="brief_daily",
            lang=DEFAULT_LANG,
        )
        html_dest = brief_out / f"{b.asof}.html"
        html_dest.write_text(html, encoding="utf-8")
        written.append(html_dest)

    return written


def _render_archive_index(env: Environment, out_dir: Path, briefs: list[BriefMeta], asof: str) -> list[Path]:
    """Render the bilingual /briefs.html (and /briefs.en.html) index page
    listing every brief on disk, newest first."""
    template = env.get_template("brief_archive.html.j2")
    written: list[Path] = []

    for lang in SUPPORTED:
        alt_lang = next(other for other in SUPPORTED if other != lang)
        alt_href = ARCHIVE_FILENAME[alt_lang]
        # Back-to-dashboard target depends on which lang we're rendering.
        dashboard_href = LANG_FILENAME[lang]

        html = template.render(
            lang=lang,
            tx=_i18n_namespace(lang),
            briefs=briefs,
            alt_lang_href=alt_href,
            dashboard_href=dashboard_href,
            repo_url=REPO_URL,
            asof=asof,
            clarity_project_id=_clarity_id(),
            page_type="brief_archive",
        )
        target = out_dir / ARCHIVE_FILENAME[lang]
        target.write_text(html, encoding="utf-8")
        written.append(target)

    return written


def render(out_dir: Path | str = "dist", data: DashboardData | None = None) -> list[Path]:
    """Render every page that lands on GitHub Pages:
      - dashboard (zh + en)
      - per-brief HTML pages + raw .md copies
      - bilingual brief archive index

    Returns the full list of written paths."""
    data = data or load()
    if data.temperature.empty:
        raise RuntimeError("No silver data. Run `finsynapse transform run --layer all` first.")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    env = Environment(
        loader=FileSystemLoader(Path(__file__).parent / "templates"),
        autoescape=select_autoescape(["html"]),
    )

    briefs = list_briefs()
    latest_brief = briefs[0] if briefs else None
    weights = WeightsConfig.load()
    generated_at = _build_generated_at()
    data = data.for_publication(generated_at["utc"])
    sessions = data.sessions
    effective = data.effective_asof()
    asof_str = effective.date().isoformat() if effective is not None else "—"
    etf_snapshot = etftrack.snapshot_asof(etftrack.load(data.silver_dir), sessions["cn"])

    sector_view = sectors.load(data.silver_dir)
    analogs_view = build_analogs(data, generated_at_utc=generated_at["utc"])
    radar_view = scan_research(Path("research"), generated_at_utc=generated_at["utc"])
    cockpit_events = detect_changes(temperature_df=data.temperature, silver_dir=data.silver_dir, include_sectors=True)
    assets_dir = out_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    for lang in SUPPORTED:
        # Other lang's file is the alternate href for the toggle in this lang's page.
        alt_lang = next(other for other in SUPPORTED if other != lang)
        # Default lang lives at index.html; non-default at <lang>.html.
        if lang == DEFAULT_LANG:
            target = out_dir / "index.html"
            # Toggle link from default page must point to the alt-lang file
            alt_href = LANG_FILENAME[alt_lang]
        else:
            target = out_dir / LANG_FILENAME[lang]
            # Toggle link back to default goes to index.html (root), not zh.html
            alt_href = "index.html" if alt_lang == DEFAULT_LANG else LANG_FILENAME[alt_lang]

        archive_href = ARCHIVE_FILENAME[lang]
        glossary_href = GLOSSARY_FILENAME[lang]
        ts_rel = f"assets/time_series.{lang}.json"
        html, ts_figs = _render_one(
            env,
            data,
            lang,
            alt_href,
            archive_href,
            glossary_href,
            generated_at,
            etf_snapshot,
            latest_brief,
            sessions,
            time_series_href=ts_rel,
            status_banner=build_status_banner(cockpit_events, lang),
            sector_pulse=_build_sector_pulse(sector_view, lang),
            analogs=analogs_view,
        )
        ts_path = out_dir / ts_rel
        ts_path.write_text(json.dumps(ts_figs, cls=PlotlyJSONEncoder, separators=(",", ":")), encoding="utf-8")
        written.append(ts_path)
        target.write_text(html, encoding="utf-8")
        written.append(target)

    written.extend(_render_glossary_pages(env, out_dir, data, weights))
    template = env.get_template("us_economy.html.j2")
    economy = us_economy.load()
    if economy or sector_view:
        plotly_asset = out_dir / "plotly.min.js"
        plotly_asset.write_bytes(files("plotly").joinpath("package_data", "plotly.min.js").read_bytes())
        written.append(plotly_asset)
    for lang in SUPPORTED:
        alt_lang = next(other for other in SUPPORTED if other != lang)
        target = out_dir / us_economy.FILENAMES[lang]
        target.write_text(
            template.render(
                lang=lang,
                copy=us_economy.COPY[lang],
                view=economy,
                dashboard_href=LANG_FILENAME[lang],
                sectors_href=sectors.NAV_HREFS[lang],
                sectors_title=sectors.COPY[lang]["nav_title"],
                research_href=research.NAV_HREFS[lang],
                research_title=research.COPY[lang]["nav_title"],
                alt_href=us_economy.FILENAMES[alt_lang],
                format_period=us_economy.format_period,
                clarity_project_id=_clarity_id(),
                page_type="us_economy",
            ),
            encoding="utf-8",
        )
        written.append(target)

    sectors_template = env.get_template("sectors.html.j2")
    for lang in SUPPORTED:
        target = out_dir / sectors.FILENAMES[lang]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            sectors_template.render(
                lang=lang,
                copy=sectors.COPY[lang],
                view=sector_view,
                generated_at=generated_at,
                market_order=("us", "cn", "hk"),
                home_href=sectors.HOME_HREFS[lang],
                self_href=sectors.SELF_HREFS[lang],
                research_href=sectors.RESEARCH_HREFS[lang],
                research_title=research.COPY[lang]["nav_title"],
                archive_href=sectors.BRIEF_HREFS[lang],
                us_economy_href=sectors.ECONOMY_HREFS[lang],
                glossary_href=sectors.GLOSSARY_HREFS[lang],
                alt_href=sectors.ALT_HREFS[lang],
                repo_url=REPO_URL,
                clarity_project_id=_clarity_id(),
                page_type="sectors",
            ),
            encoding="utf-8",
        )
        written.append(target)

    research_template = env.get_template("research.html.j2")
    for lang in SUPPORTED:
        target = out_dir / research.FILENAMES[lang]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            research_template.render(
                lang=lang,
                copy=research.COPY[lang],
                view=radar_view,
                generated_at=generated_at,
                home_href=research.HOME_HREFS[lang],
                self_href=research.SELF_HREFS[lang],
                sectors_href=research.SECTORS_HREFS[lang],
                archive_href=research.BRIEF_HREFS[lang],
                us_economy_href=research.ECONOMY_HREFS[lang],
                glossary_href=research.GLOSSARY_HREFS[lang],
                alt_href=research.ALT_HREFS[lang],
                repo_url=REPO_URL,
                clarity_project_id=_clarity_id(),
                page_type="research",
            ),
            encoding="utf-8",
        )
        written.append(target)

    written.extend(_render_brief_pages(env, out_dir, briefs))
    written.extend(_render_archive_index(env, out_dir, briefs, asof_str))
    written.extend(_write_api_endpoints(data, out_dir, generated_at_utc=generated_at["utc"]))
    return written
