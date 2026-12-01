"""Latest reported observations with their own units and dates."""

from __future__ import annotations

import pandas as pd

METRICS = (
    ("cn_financing_balance", "沪深融资余额（亿元）", "SSE and SZSE financing balance (CNY 100m)", 2),
    ("cn_financing_to_float_pct", "融资余额 / A 股流通市值（%）", "Financing / A-share float cap (%)", 2),
    ("cn_financing_change_5d", "融资余额近 5 日变动（亿元）", "Financing balance change, 5 sessions (CNY 100m)", 2),
    ("csi300_pe_ttm", "沪深 300 整体滚动市盈率（倍）", "CSI 300 aggregate TTM P/E (×)", 2),
    ("csi300_median_pe_ttm", "沪深 300 成分滚动市盈率中位数（倍）", "CSI 300 constituent median TTM P/E (×)", 2),
    ("us_cpi_mom_observed", "美国 CPI 环比（%，季调）", "US CPI m/m (%, SA)", 1),
    ("us_payroll_change_observed", "美国非农就业月度增量（千人，季调）", "US nonfarm payrolls m/m (thousands, SA)", 0),
    ("us_cpi_first_print", "美国 CPI 环比首发（%）", "US CPI m/m first vintage (%)", 1),
    ("us_cpi_prior_revision", "美国 CPI 环比前值修订（百分点）", "US CPI prior m/m revision (pp)", 1),
    ("us_payroll_first_print", "美国非农就业增量首发（千人）", "US payrolls first vintage (thousands)", 0),
    ("us_payroll_prior_revision", "美国非农就业前值修订（千人）", "US payrolls prior revision (thousands)", 0),
)


def build_rows(macro: pd.DataFrame, lang: str) -> list[dict[str, str]]:
    if macro.empty:
        return []
    valid = macro.dropna(subset=["date", "value"])
    valid = valid[~valid["value"].isin([float("inf"), -float("inf")])]
    groups = dict(iter(valid.sort_values("date").groupby("indicator")))
    rows = []
    for indicator, zh, en, digits in METRICS:
        group = groups.get(indicator)
        if group is None:
            continue
        monthly = indicator.endswith("_observed")
        date_format = "%Y-%m" if monthly else "%Y-%m-%d"
        latest = group.iloc[-1]
        previous = group.iloc[-2] if len(group) > 1 else None
        rows.append(
            {
                "label": zh if lang == "zh" else en,
                "date": pd.Timestamp(latest["date"]).strftime(date_format),
                "value": f"{latest['value']:,.{digits}f}",
                "previous": f"{previous['value']:,.{digits}f} ({pd.Timestamp(previous['date']):{date_format}})"
                if previous is not None
                else "—",
            }
        )
    if "hsi" in groups and "usdcny" in groups:
        pairs = groups["hsi"][["date", "value"]].merge(
            groups["usdcny"][["date", "value"]], on="date", suffixes=("_hsi", "_usdcny")
        )
        pairs = pairs[(pairs["value_hsi"] > 0) & (pairs["value_usdcny"] > 0)].sort_values("date")
        if len(pairs) >= 2:
            previous, latest = pairs.iloc[-2], pairs.iloc[-1]
            hsi = (latest["value_hsi"] / previous["value_hsi"] - 1) * 100
            cny = (previous["value_usdcny"] / latest["value_usdcny"] - 1) * 100
            rows.append(
                {
                    "label": "股汇同窗（恒指 / 人民币兑美元）" if lang == "zh" else "Matched window (HSI / CNY vs USD)",
                    "date": f"{pd.Timestamp(previous['date']):%Y-%m-%d} → {pd.Timestamp(latest['date']):%Y-%m-%d}",
                    "value": f"{round(hsi, 2) or 0:+.2f}% / {round(cny, 2) or 0:+.2f}%",
                    "previous": "—",
                }
            )
    market_names = ("us10y_yield", "dxy", "sp500")
    if all(name in groups for name in market_names):
        markets = (
            valid[valid["indicator"].isin(market_names)]
            .pivot_table(index="date", columns="indicator", values="value")
            .dropna()
        )
        moves = markets.pct_change(fill_method=None) * 100
        yield_change_bp = markets["us10y_yield"].diff() * 100
        for name, zh, en in (
            ("us_cpi_first_print", "CPI 首发版本日行情", "Markets on CPI first vintage date"),
            ("us_payroll_first_print", "非农首发版本日行情", "Markets on payroll first vintage date"),
        ):
            releases = groups.get(name)
            if releases is None:
                continue
            day = releases["date"].iloc[-1]
            if day in moves.index and pd.notna(yield_change_bp.loc[day]):
                dxy, sp500 = moves.loc[day, ["dxy", "sp500"]]
                rows.append(
                    {
                        "label": zh if lang == "zh" else en,
                        "date": pd.Timestamp(day).strftime("%Y-%m-%d"),
                        "value": f"10Y {yield_change_bp.loc[day]:+.1f} bp · DXY {dxy:+.2f}% · S&P 500 {sp500:+.2f}%",
                        "previous": "—",
                    }
                )
    return rows
