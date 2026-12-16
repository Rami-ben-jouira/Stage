import streamlit as st

from smartbi import analysis as an
from smartbi import charts
from smartbi.i18n import ENGLISH_NAMES, LANGUAGES, lang, t
from smartbi.insights import detect_anomalies, generate_insights, generate_recommendations, insights_to_text
from smartbi.ui import (ai_error_text, analysis_controls, analysis_data, card, dataset_picker, fmt_num, get_assistant, groq_key, hero, mark_done,
                        next_steps, stepper)

hero(t("Insights & Anomalies"), t("Automatically detected trends, unusual variations and recommendations."))
stepper("insights")

picked = dataset_picker()
if not picked:
    st.stop()
info = picked[0]
df = analysis_data(info)
cfg = analysis_controls(df, key="ins")
if cfg is None:
    st.stop()
if cfg.data.empty:
    st.warning(t("No data matches the current filters. Use **Clear filters** to see everything again."))
    st.stop()

mark_done("insights")
insights = generate_insights(cfg.data, cfg.measure, cfg.date_col, cfg.dimension, cfg.freq, cfg.agg)
recs = generate_recommendations(insights, cfg.measure, cfg.dimension)

ICONS = {"positive": "🟢", "negative": "🔴", "warning": "⚠️", "info": "🔵"}
LABELS = {"positive": "Positive", "negative": "Negative", "warning": "Attention", "info": "Info"}

if cfg.date_col:
    ts = an.time_series(cfg.data, cfg.date_col, cfg.measure, cfg.freq, cfg.agg)
    anomalies = detect_anomalies(ts, cfg.measure, partial=an.partial_periods(cfg.data, cfg.date_col, cfg.freq))
    st.plotly_chart(charts.trend_chart(ts, cfg.measure, t(
        "{measure} per {freq} with detected anomalies", measure=cfg.measure,
        freq=t(an.FREQ_LABELS[cfg.freq].lower())), anomalies), width="stretch")

left, right = st.columns([3, 2])
with left:
    st.subheader(t("Findings ({n})", n=len(insights)))
    kinds = sorted({i.kind for i in insights})
    shown_kinds = st.multiselect(t("Show"), kinds, default=kinds, key="ins_kinds", format_func=t)
    for ins in insights:
        if ins.kind in shown_kinds:
            with st.container(border=True):
                st.markdown(f"{ICONS[ins.severity]} **{ins.title}**  \n"
                            f"<span class='sbi-muted'>{t(LABELS[ins.severity])} · {t(ins.kind)}</span>",
                            unsafe_allow_html=True)
                st.write(ins.text)
    if not insights:
        st.info(t("Not enough data to detect insights with the current selection."))
with right:
    st.subheader(t("Recommendations"))
    prio = {"high": "🔴 High priority", "medium": "🟠 Medium priority", "low": "🟢 Low priority"}
    for r in recs:
        with st.container(border=True):
            st.markdown(f"**{t(prio[r.priority])}**  \n{r.text}")
            st.caption(t("Why: {reason}", reason=r.reason))

st.divider()
st.subheader(t("🤖 AI executive summary"))
language = st.radio(t("Language"), list(LANGUAGES), horizontal=True, key=f"ins_lang_{lang()}",
                    index=list(LANGUAGES).index(lang()), format_func=LANGUAGES.get)
if st.button(t("Generate summary with AI"), type="primary", disabled=not groq_key()):
    kpis = an.compute_kpis(cfg.data, cfg.measure, cfg.date_col, cfg.dimension, cfg.agg, cfg.freq)
    kpi_text = "\n".join(f"- {k.label}: {k.value if k.fmt == 'text' else fmt_num(k.value, 2)}"
                         + (f" ({k.delta:+.1%} vs previous period)" if k.delta is not None else "") for k in kpis)
    with st.spinner(t("Writing the summary…")):
        try:
            summary = get_assistant().executive_summary(
                insights_to_text(insights, recs), kpi_text,
                f"Dataset '{info.name}', measure {cfg.measure}, by {cfg.dimension}, {cfg.period_text}", ENGLISH_NAMES[language])
            st.session_state["last_summary"] = {"key": (info.dataset_id, cfg.measure, cfg.dimension), "text": summary}
        except Exception as exc:
            st.error(ai_error_text(exc))
if not groq_key():
    st.caption(t("Add your Groq API key in the sidebar to enable AI summaries."))
saved = st.session_state.get("last_summary")
if saved and saved["key"] == (info.dataset_id, cfg.measure, cfg.dimension):
    with st.container(border=True):
        st.markdown(saved["text"])

st.write("")
next_steps([(t("🤖 Ask the AI about it"), "assistant"), (t("📄 Put it in a report"), "reports"),
            (t("📊 Back to the dashboard"), "dashboard")], key="ins")
