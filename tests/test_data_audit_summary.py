from __future__ import annotations

from pathlib import Path

from scripts.summarize_data_audit import build_summary

CATALOG_PATH = Path("config/data_sources.yaml")
MANIFEST_PATH = Path("tests/fixtures/eval_silver_2026Q1/MANIFEST.json")


def test_data_audit_summary_includes_pr_relevant_evidence():
    summary = build_summary(CATALOG_PATH, MANIFEST_PATH)

    assert "## Data Audit Summary" in summary
    assert "Official public sources: 8" in summary
    assert "Academic public sources: 1 (yale_shiller)" in summary
    assert "treasury_yield_curve" in summary
    assert "treasury_dts" in summary
    assert "hkma_monetary_base" in summary
    assert "hsi_monthly_valuation" in summary
    assert "market_observations" in summary
    assert "alfred_release_vintages" in summary
    assert "us2y_yield" in summary
    assert "us_t10y2y" in summary
    assert "us_t10y3m" in summary
    assert "us_baa10y_spread" in summary
    assert "us_on_rrp" in summary
    assert "us_reserve_balances" in summary
    assert "us_effr" in summary
    assert "us_sofr" in summary
    assert "us_cape_shiller" in summary
    assert "us_tr_cape_shiller" in summary
    assert "us_shiller_real_price" in summary
    assert "us_shiller_real_dividend" in summary
    assert "us_shiller_real_earnings" in summary
    assert "us_tga_balance" in summary
    assert "hk_aggregate_balance" in summary
    assert "hk_hsi_pe" in summary
    assert "hk_hsi_dividend_yield" in summary
    assert "Pivot coverage: 34/34" in summary
    assert "Indicator pivot checks: 254/310" in summary
    assert "Missing required indicator-window checks: 56" in summary
    assert "Top fixture data gaps: us_hy_oas=10, hk_hsi_pe=10, hk_vhsi=10" in summary
    assert "Macro rows: 110,523 across 49 indicators" in summary
    assert "Percentile rows: 151,468" in summary
    assert "hk_native_valuation" in summary
    assert "hk_vhsi_fixture_history" in summary
    assert "us_hy_oas_full_history" in summary
    assert "eval_fixture_warmup_history" in summary
    assert "uv run python scripts/check_data_source_catalog.py" in summary
