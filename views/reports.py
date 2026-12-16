import datetime as dt

import streamlit as st

from smartbi import analysis as an
from smartbi import config, mailer, reporting, settings
from smartbi.database import slugify
from smartbi.i18n import ENGLISH_NAMES, LANGUAGES, lang, t, use_lang
from smartbi.insights import generate_insights, generate_recommendations, insights_to_text
from smartbi.ui import (ai_error_text, analysis_controls, analysis_data, card, dataset_picker, fmt_num, get_assistant, get_db, go, groq_key,
                        hero,
                        mark_done, next_steps, scroll_to, section, stepper)

hero(t("Reports"), t("Generate a management report – PDF and Excel – in one click."))
stepper("reports")

picked = dataset_picker()
if not picked:
    st.stop()
info = picked[0]
df = analysis_data(info)
cfg = analysis_controls(df, key="rep")
if cfg is None:
    st.stop()
if cfg.data.empty:
    st.warning(t("No data matches the current filters. Use **Clear filters** to see everything again."))
    st.stop()

section(t("Report content"))
with card("report_opts"):
    c1, c2 = st.columns([2, 1])
    title = c1.text_input(t("Report title"), t("{name} – {measure} performance report", name=info.name,
                                                      measure=cfg.measure))
    language = c2.selectbox(t("Report language"), list(LANGUAGES), index=list(LANGUAGES).index(lang()),
                            format_func=LANGUAGES.get, key=f"rep_lang_{lang()}")
    o1, o2 = st.columns(2)
    use_ai = o1.toggle(t("✨ Include an AI executive summary"), value=bool(groq_key()), disabled=not groq_key(),
                       help=None if groq_key() else t("Add a Groq API key in the sidebar to enable it."))
    include_data = o2.toggle(t("📋 Include the data in the Excel file"), value=True)
    st.caption(t("The report contains: KPI cards · trend chart · ranking · key insights · recommendations "
                 "· comparison table") + (" · " + t("AI summary") if use_ai else ""))
    generate = st.button(t("📄 Generate the report"), type="primary", width="stretch")

if generate:
    data = cfg.data
    with st.spinner(t("Analysing data…")), use_lang(language):      # the report is written in its own language
        kpis = an.compute_kpis(data, cfg.measure, cfg.date_col, cfg.dimension, cfg.agg, cfg.freq)
        insights = generate_insights(data, cfg.measure, cfg.date_col, cfg.dimension, cfg.freq, cfg.agg)
        recs = generate_recommendations(insights, cfg.measure, cfg.dimension)
        trend = an.time_series(data, cfg.date_col, cfg.measure, cfg.freq, cfg.agg) if cfg.date_col else None
        ranking = an.top_n(data, cfg.dimension, cfg.measure, 15, cfg.agg) if cfg.dimension else None
        comparison = (an.period_comparison(data, cfg.date_col, cfg.measure, cfg.dimension, cfg.freq, cfg.agg)
                      if cfg.date_col and cfg.dimension else None)
    summary = None
    if use_ai:
        with st.spinner(t("Writing the AI executive summary…")):
            kpi_text = "\n".join(f"- {k.label}: {k.value if k.fmt == 'text' else fmt_num(k.value, 2)}"
                                 + (f" ({k.delta:+.1%})" if k.delta is not None else "") for k in kpis)
            try:
                summary = get_assistant().executive_summary(
                    insights_to_text(insights, recs), kpi_text,
                    f"Dataset '{info.name}', measure {cfg.measure}, {cfg.period_text}", ENGLISH_NAMES[language])
            except Exception as exc:
                st.warning(t("The report was created without the AI summary. {exc}", exc=ai_error_text(exc)))

    content = reporting.ReportContent(
        title=title, dataset_name=info.name, measure=cfg.measure, dimension=cfg.dimension,
        date_col=cfg.date_col, period_text=cfg.period_text, kpis=kpis, insights=insights,
        recommendations=recs, trend=trend, ranking=ranking, comparison=comparison,
        data=data if include_data else None, ai_summary=summary,
    )
    with st.spinner(t("Building files…")), use_lang(language):
        content.period_text = cfg.period_text
        content.notes = [t("Figures are computed from the data stored in the SmartBI database. Insights and "
                           "recommendations are generated automatically and should be validated by management.")
                         + (" " + t("The executive summary was written by an AI model from these computed facts.")
                            if summary else "")]
        pdf_bytes = reporting.build_pdf(content)
        xlsx_bytes = reporting.build_excel(content)
    stem = f"{slugify(title, 60)}_{dt.datetime.now():%Y%m%d_%H%M}"
    pdf_path, xlsx_path = config.REPORTS_DIR / f"{stem}.pdf", config.REPORTS_DIR / f"{stem}.xlsx"
    pdf_path.write_bytes(pdf_bytes)
    xlsx_path.write_bytes(xlsx_bytes)
    db = get_db()
    db.log_report(info.dataset_id, "pdf", str(pdf_path))
    db.log_report(info.dataset_id, "xlsx", str(xlsx_path))
    mark_done("reports")
    st.session_state["last_report"] = {"ds": info.dataset_id, "pdf": pdf_bytes, "xlsx": xlsx_bytes, "stem": stem,
                                       "summary": summary, "title": title, "lang": language,
                                       "period": content.period_text, "n_ins": len(insights), "n_rec": len(recs)}



def send_by_email(rep: dict) -> None:
    """Form that sends the files just generated to one or several people."""
    with use_lang(rep["lang"]):         # the message is written in the language of the report
        message = t("Hello,\n\nPlease find attached the report “{title}” ({period}).\n\nBest regards",
                    title=rep["title"], period=rep["period"])
    managers = settings.get("recipients")
    with st.form(f"mail_{rep['stem']}", border=False):
        to = st.multiselect(t("Recipients"), managers, default=managers, accept_new_options=True,
                            placeholder=t("Type an address, then press Enter"))
        c1, c2 = st.columns([2.4, 1])
        subject = c1.text_input(t("Subject"), rep["title"])
        files = c2.multiselect(t("Files"), ["PDF", "Excel"], default=["PDF", "Excel"])
        body = st.text_area(t("Message"), message, height=130)
        sent = st.form_submit_button(t("📧 Send the report"), type="primary")
    if not sent:
        return
    if not files:
        st.error(t("Choose at least one file."))
        return
    attachments = [mailer.Attachment(f"{rep['stem']}.pdf", rep["pdf"], mailer.PDF)] if "PDF" in files else []
    if "Excel" in files:
        attachments.append(mailer.Attachment(f"{rep['stem']}.xlsx", rep["xlsx"], mailer.XLSX))
    try:
        with st.spinner(t("Sending…")):
            refused = mailer.send(to, subject.strip() or rep["title"], body, attachments=attachments)
    except mailer.MailError as exc:
        st.error(t("The email was not sent.") + f" {exc}", icon="⚠️")
        return
    reached = [a for a in mailer.split_addresses(to)[0] if a not in refused]
    st.success(t("Report sent to: {recipients}", recipients=", ".join(reached)), icon="📧")
    if refused:
        st.warning(t("Refused by the server: {refused}", refused=", ".join(refused)), icon="⚠️")


rep = st.session_state.get("last_report")
if rep and rep["ds"] == info.dataset_id:
    st.write("")
    with st.container(border=True, key="cta_report"):
        st.markdown(t("### 🎉 Your report is ready\n{n_ins} insights and {n_rec} recommendations. A copy is "
                      "saved in `{REPORTS_DIR}`.", n_ins=rep['n_ins'], n_rec=rep['n_rec'],
                      REPORTS_DIR=config.REPORTS_DIR))
        d1, d2 = st.columns(2)
        d1.download_button(t("⬇️ Download PDF"), rep["pdf"], file_name=f"{rep['stem']}.pdf", mime="application/pdf",
                           type="primary", width="stretch", on_click="ignore")
        d2.download_button(t("⬇️ Download Excel"), rep["xlsx"], file_name=f"{rep['stem']}.xlsx", type="primary",
                           width="stretch", on_click="ignore",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if rep["summary"]:
            with st.expander(t("AI executive summary")):
                st.markdown(rep["summary"])
        with st.expander(t("📧 Send this report by email"), expanded=True):
            if mailer.is_configured():
                send_by_email(rep)
            else:
                st.info(t("The sending account is not set up yet. Open Settings › Email account."), icon="✉️")
                if st.button(t("⚙️ Open the settings"), key="rep_settings"):
                    go("settings")
    st.write("")
    next_steps([(t("📤 Import another file"), "import"), (t("📊 Back to the dashboard"), "dashboard")], key="rep",
               title=t("Done! What now?"))
    if generate:
        st.toast(t("Your report is ready to download."), icon="📄")
        scroll_to("cta_report")
