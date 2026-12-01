from __future__ import annotations

import pandas as pd
import streamlit as st

from finsynapse.dashboard.us_economy import format_period, load

st.set_page_config(page_title="美国经济", layout="wide")
st.title("美国经济")
source = st.radio("数据来源", ("FRED 公开数据", "Equibles 私有数据"), horizontal=True)
view = load(private=source.startswith("Equibles"))
if view is None:
    st.info("请先生成相应的数据集。")
    st.stop()

st.caption(f"采集于 {view['as_of'][:10]} UTC · 各项日期为观察期")
metrics = {}
for group in view["groups"].values():
    available = [m for m in group["metrics"] if m["value"] is not None]
    if not available:
        continue
    st.subheader(group["label"]["zh"])
    rows = []
    for metric in available:
        label = metric["label"]["zh"]
        metrics[label] = metric
        rows.append(
            {
                "指标": label,
                "最新值": metric["value"],
                "单位": metric["unit"],
                "观察期": format_period(metric["as_of"], metric["frequency"]),
                "状态": "更新滞后" if metric["stale"] else "",
            }
        )
    st.dataframe(rows, hide_index=True)
if metrics:
    selected = metrics[st.selectbox("历史走势", list(metrics))]
    frame = pd.DataFrame(selected["history"], columns=["观察期", selected["unit"]])
    frame["观察期"] = pd.to_datetime(frame["观察期"])
    st.line_chart(frame.set_index("观察期"))
