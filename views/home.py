import html

import streamlit as st

from smartbi.i18n import t
from smartbi.ui import active_dataset, card, confirm_delete, get_db, go, groq_key, hero, list_datasets, section, stepper

hero(t("Turn your Excel files into decisions"),
     t("SmartBI cleans your spreadsheets, stores them in Microsoft Access, builds dashboards, detects "
       "trends and anomalies, answers your questions in plain language and writes the management report "
       "for you."),
     tag=t("AI-POWERED BUSINESS INTELLIGENCE"), compact=False)

active = active_dataset()
if active:          # progress is shown for the dataset the user has chosen, never before
    st.html("<div class='sbi-muted'>" + t("Progress of <b>{name}</b>", name=html.escape(active.name)) + "</div>")
    stepper(None)

db = get_db()
datasets = list_datasets()

section(t("Get started"))
def start_card(icon: str, title: str, text: str) -> None:
    st.html(f'<div class="sbi-start"><div class="ic">{icon}</div><div class="t">{title}</div>'
            f'<div class="d">{text}</div></div>')


c1, c2 = st.columns(2)
with c1, card("start_upload"):
    start_card("📤", t("Import your data"), t("Upload one or more Excel (.xlsx, .xls) or CSV files. SmartBI "
                                          "checks the quality, cleans the data and stores it in the "
                                          "database."))
    if st.button(t("Import a file →"), type="primary", width="stretch", key="go_import"):
        go("import")
with c2, card("start_continue"):
    if datasets:
        last = active or datasets[0]
        start_card("📊", t("Continue your analysis"), t("Open the dashboard of <b>{name}</b> ({row_count} "
                                                    "rows), explore insights or ask the AI.",
                                                    name=html.escape(last.name), row_count=f'{last.row_count:,}'))
        b1, b2 = st.columns(2)
        if b1.button(t("Open dashboard →"), width="stretch", key="go_dash"):
            st.session_state["active_dataset_id"] = last.dataset_id
            go("dashboard")
        if b2.button(t("Ask the AI →"), width="stretch", key="go_ai"):
            st.session_state["active_dataset_id"] = last.dataset_id
            go("assistant")
    else:
        start_card("🧭", t("How it works"), t("1 · Import a file  ·  2 · Review and clean  ·  3 · Save  ·  4 · "
                                          "Explore the dashboard, insights, AI answers and reports."))
        st.button(t("Import your first file to begin"), width="stretch", disabled=True, key="go_dash_disabled")

# ---- status
st.write("")
m1, m2, m3, m4 = st.columns(4)
m1.metric(t("Datasets"), len(datasets))
m2.metric(t("Rows stored"), f"{sum(d.row_count for d in datasets):,}")
m3.metric(t("Database"), "Access" if db.dialect == "access" else "SQLite")
m4.metric(t("AI assistant"), t("Ready") if groq_key() else t("No API key"))

# ---- datasets
if datasets:
    st.write("")
    section(t("Your datasets"))
    cols = st.columns(3)
    for i, d in enumerate(datasets[:9]):
        with cols[i % 3], card(f"ds_{d.dataset_id}"):
            score = "–" if d.quality_score is None else f"{d.quality_score:.0f}/100"
            chosen = " ✓" if active and d.dataset_id == active.dataset_id else ""
            st.markdown(f"**📄 {html.escape(d.name)}{chosen}**  \n<span class='sbi-muted'>"
                        + t("{row_count} rows · {col_count} columns · quality at import {score}",
                            row_count=f"{d.row_count:,}", col_count=d.col_count, score=score)
                        + f"<br>{html.escape(str(d.source_file or ''))}</span>", unsafe_allow_html=True)
            b1, b2, b3 = st.columns([1, 1, .55])
            if b3.button("🗑️", key=f"dsx_{d.dataset_id}", width="stretch", help=t("Delete this dataset")):
                confirm_delete(d)
            if b1.button(t("📊 Open"), key=f"dsd_{d.dataset_id}", width="stretch"):
                st.session_state["active_dataset_id"] = d.dataset_id
                go("dashboard")
            if b2.button(t("🤖 Ask AI"), key=f"dsa_{d.dataset_id}", width="stretch"):
                st.session_state["active_dataset_id"] = d.dataset_id
                go("assistant")

# ---- features
st.write("")
section(t("What SmartBI does"))
features = [
    ("🧹", t("Automated ETL"), t("Detects header rows, duplicates, missing values, numbers stored as text, inconsistent "
                           "labels and Total rows – and fixes them.")),
    ("🗄️", t("Centralized Access database"), t("Every dataset is stored in Microsoft Access with its metadata and a "
                                         "full import log.")),
    ("📊", t("Interactive dashboards"), t("KPIs, trends, rankings, heatmaps and comparisons, computed automatically "
                                    "from the detected columns.")),
    ("💡", t("Insights & anomalies"), t("Growth and decline detection, unusual spikes and drops, concentration and "
                                  "margin analysis, with recommendations.")),
    ("🤖", t("AI assistant"), t("Ask questions in your own language; they become safe, read-only SQL and the answer "
                          "is explained.")),
    ("📄", t("One-click reports"), t("PDF and Excel management reports with charts, insights and an AI executive "
                               "summary.")),
]
cols = st.columns(3)
for i, (icon, title, desc) in enumerate(features):
    with cols[i % 3], card(f"feat_{i}"):
        st.html(f'<div class="sbi-feature"><div class="ic">{icon}</div><div class="t">{title}</div>'
                f'<div class="d">{desc}</div></div>')
