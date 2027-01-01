"""Daily macro brief generator (Phase 3).

Pipeline:
    silver layer  ->  fact pack (deterministic numbers)
                  ->  LLM narrative (or template fallback when no LLM available)
                  ->  data/gold/brief/YYYY-MM-DD.md

This module keeps the public orchestration entrypoint stable. The implementation
is split across `facts.py`, `llm.py`, and `markdown.py` so each layer can evolve
without turning brief generation into one large mixed-responsibility file.
"""

from __future__ import annotations

import re
from pathlib import Path

from finsynapse.report.facts import FactPack, _zone, _zone_emoji, assemble_facts
from finsynapse.report.llm import LLMResult, build_prompt, call_llm
from finsynapse.report.markdown import (
    BriefMeta,
    _template_narrative,
    extract_narrative,
    latest_brief_path,
    list_briefs,
    load_latest_narrative,
    render_markdown,
    signal_summary,
    write_brief,
)

__all__ = [
    "BriefMeta",
    "FactPack",
    "LLMResult",
    "_template_narrative",
    "_zone",
    "_zone_emoji",
    "assemble_facts",
    "build_prompt",
    "call_llm",
    "extract_narrative",
    "generate",
    "latest_brief_path",
    "list_briefs",
    "load_latest_narrative",
    "render_markdown",
    "write_brief",
]


def generate(provider: str = "auto", model: str | None = None) -> tuple[Path, LLMResult]:
    """End-to-end: facts -> prompt -> LLM -> markdown -> file. Returns (path, llm_result)."""
    facts = assemble_facts()
    prompt = build_prompt(facts)
    llm = call_llm(prompt, provider=provider, model=model)
    # Price/flow claims belong to the deterministic section. A model that
    # strays into this area must not override the observed signs.
    if re.search(
        r"背离|放量|缩量|成交量|成交额|南向|北向|净流[入出]|净买|净卖|[↑↓]|涨|跌|divergence|rally|selloff",
        llm.text,
        re.I,
    ):
        llm = LLMResult(text="", provider="template", error="unverified direction in model output")
    narrative = llm.text if llm.text else _template_narrative(facts)
    if llm.text and facts.divergences:
        narrative += "\n\n" + signal_summary(facts)
    md = render_markdown(facts, narrative, llm)
    path = write_brief(md, facts.asof)
    return path, llm
