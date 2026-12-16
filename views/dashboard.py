import pandas as pd
import streamlit as st

from smartbi import analysis as an
from smartbi import calc, charts, explain
from smartbi.i18n import t, tx
from smartbi.insights import detect_anomalies
from smartbi.ui import (analysis_controls, analysis_data, card, chart_note, dataset_picker, fmt_num, get_view, hero, mark_done, next_steps,
                        stepper, verify_view)

hero(t("Dashboard"), t("Key indicators and interactive charts, computed automatically from your data."))
stepper("dashboard")

picked = dataset_picker()
if not picked:
    st.stop()
info = picked[0]
df = analysis_data(info)
cfg = analysis_controls(df, key="dash")
if cfg is None:
    st.stop()
data = cfg.data
if data.empty:
    st.warning(t("No data matches the current filters. Use **Clear filters** to see everything again."))
    st.stop()
mark_done("dashboard")

# ---- KPI row (stat tiles)
kpis = an.compute_kpis(data, cfg.measure, cfg.date_col, cfg.dimension, cfg.agg, cfg.freq)
cols = st.columns(len(kpis))
for col, k in zip(cols, kpis):
    value = k.value if k.fmt == "text" else (fmt_num(k.value) if abs(k.value) >= 1_000_000 else explain.number(k.value))
    col.metric(k.label, value, delta=None if k.delta is None else f"{k.delta:+.1%}", help=k.help or None)

view = get_view(info.dataset_id)
agg_label = t(an.AGG_LABELS[cfg.agg])
freq_label = t(an.FREQ_LABELS[cfg.freq].lower())
stable_colors = {}
if cfg.dimension:
    order = df.groupby(cfg.dimension, observed=True)[cfg.measure].sum().sort_values(ascending=False).index
    stable_colors = charts.color_map([str(v) for v in order])

# ---- figures of the charts, checked with an independent query of the database
ts = an.time_series(data, cfg.date_col, cfg.measure, cfg.freq, cfg.agg) if cfg.date_col else None
ranking = None
if cfg.dimension:
    n_values = data[cfg.dimension].nunique()
    top_max = max(4, min(25, n_values))
    top_key = f"dash_top_{info.dataset_id}_{st.session_state.get('view_version', 0)}_{top_max}"
    top_n = view.top_n = st.session_state.get(top_key, view.top_n)
    ranking = an.top_n(data, cfg.dimension, cfg.measure, top_n, cfg.agg)
checked = verify_view(info, view, data, ranking, ts)
if checked.total is False:
    chart_note(t("The total is wrong."), False)

# ---- trend + ranking
left, right = st.columns([3, 2])
with left, card("trend"):
    if cfg.date_col:
        anomalies = detect_anomalies(ts, cfg.measure, partial=an.partial_periods(data, cfg.date_col, cfg.freq))
        st.plotly_chart(charts.trend_chart(ts, cfg.measure, t("{agg} {measure} per {freq}", agg=agg_label,
                                                              measure=cfg.measure, freq=freq_label),
                                           anomalies), width="stretch")
        chart_note(explain.trend_note(view, data), checked.trend)
        for note in explain.anomaly_notes(view, data, anomalies)[:4]:
            st.markdown(note)
        if not anomalies.empty:
            st.caption(t("A point is marked only when two methods agree: it is far from the neighbouring periods **and** "
                         "outside the usual spread of the whole curve. It is unusual, not necessarily an error."))
    else:
        st.info(t("No date column: time charts are not available for this dataset."))
with right, card("rank"):
    if cfg.dimension:
        # a share of the total only makes sense when the values can be added up and none is negative
        total = (an.aggregate(data[cfg.measure], "sum") if cfg.agg == "sum" and calc.additive(data, cfg.measure)
                 and (ranking[cfg.measure] >= 0).all() else None)
        st.plotly_chart(charts.ranking_chart(ranking, cfg.dimension, cfg.measure,
                                             t("{agg} {measure} by {dimension}", agg=agg_label, measure=cfg.measure,
                                               dimension=cfg.dimension), total),
                        width="stretch")
        chart_note(explain.ranking_note(view, data, len(ranking)), checked.ranking)
        if n_values > 3:
            st.slider(t("Items shown"), 3, top_max, min(top_n, top_max), key=top_key)

# ---- breakdown over time
if cfg.date_col and cfg.dimension:
    ts_by = an.time_series(data, cfg.date_col, cfg.measure, cfg.freq, cfg.agg, by=cfg.dimension)
    ts_by[cfg.dimension] = ts_by[cfg.dimension].astype(str)
    st.write("")
    tabs_box = card("breakdown")
    tab_lines, tab_heat, tab_table = tabs_box.tabs([t("Evolution by {dimension}", dimension=cfg.dimension), t("Heatmap"), t("Comparison table")])
    with tab_lines:
        st.plotly_chart(charts.multi_trend_chart(ts_by, cfg.measure, cfg.dimension,
                                                 t("{agg} {measure} per {freq} by {dimension}", agg=agg_label,
                                                   measure=cfg.measure, freq=freq_label, dimension=cfg.dimension),
                                                 stable_colors, can_add=cfg.agg in ("sum", "count")), width="stretch")
        if ts_by[cfg.dimension].nunique() > 8:
            st.caption(t("The other values are grouped in “Other”.") if cfg.agg in ("sum", "count")
                       else t("Only the 8 highest values are drawn."))
    with tab_heat:
        pivot = an.pivot_heatmap(data, cfg.dimension, cfg.date_col, cfg.measure, cfg.freq, cfg.agg)
        if not pivot.empty:
            st.plotly_chart(charts.heatmap_chart(pivot, t("{measure} by {dimension} and {freq}", measure=cfg.measure,
                                                          dimension=cfg.dimension, freq=freq_label)),
                            width="stretch")
    with tab_table:
        comp = an.period_comparison(data, cfg.date_col, cfg.measure, cfg.dimension, cfg.freq, cfg.agg)
        if not comp.empty:
            comp["trend"] = comp["trend"].map(tx)
            st.dataframe(
                comp, hide_index=True, width="stretch",
                column_config={
                    "first_period": st.column_config.DateColumn(t("First period"), format="MM/YYYY"),
                    "last_period": st.column_config.DateColumn(t("Last period"), format="MM/YYYY"),
                    "first_value": st.column_config.NumberColumn(t("First value"), format="%.0f"),
                    "last_value": st.column_config.NumberColumn(t("Last value"), format="%.0f"),
                    "change": st.column_config.NumberColumn(t("Change"), format="%+.0f"),
                    "change_pct": st.column_config.NumberColumn(t("Change %"), format="percent"),
                    "trend": st.column_config.Column(t("Trend")),
                    "total": st.column_config.NumberColumn(t("Total"), format="%.0f"),
                },
            )

with st.expander(t("🔎 Filtered data")):
    st.dataframe(pd.DataFrame(data.to_dict("series")), hide_index=True, width="stretch")

next_steps([(t("💡 Explain these numbers (Insights)"), "insights"), (t("🤖 Ask the AI a question"), "assistant"),
            (t("📄 Create the report"), "reports")], key="dash",
           text=t("SmartBI can explain the trends and anomalies, answer your questions, or write the "
                  "report."))
