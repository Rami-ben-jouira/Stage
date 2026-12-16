import io

import streamlit as st

from smartbi.i18n import t, tx
from smartbi.ui import DELETE_KEPT, card, dataset_picker, delete_datasets, get_db, hero, next_steps, section


def delete_some(datasets, current) -> None:
    chosen = st.multiselect(t("Datasets to delete"), datasets, default=[current],
                            format_func=lambda d: t("{name} · {n} rows", name=d.name, n=f"{d.row_count:,}"))
    st.warning(t("This is permanent. The data, its import log and its report history are removed from the "
                 "database.") + " " + t(DELETE_KEPT), icon="⚠️")
    if st.button(t("🗑️ Delete {n} dataset(s)", n=len(chosen)), type="primary", disabled=not chosen, width="stretch",
                 key="do_delete_some", on_click=delete_datasets, args=(chosen, False)):
        st.rerun()


def delete_everything(datasets) -> None:
    st.markdown(t("**{n} dataset(s), {rows} rows** will be deleted:", n=len(datasets),
                  rows=f'{sum((d.row_count for d in datasets)):,}'))
    st.markdown("\n".join("- " + t("{name} · {n} rows", name=d.name, n=f"{d.row_count:,}") for d in datasets))
    st.warning(t("This is permanent.") + " " + t(DELETE_KEPT), icon="⚠️")
    typed = st.text_input(t("Type DELETE and press Enter to confirm"), key="delete_word")
    if st.button(t("🗑️ Delete everything"), type="primary", disabled=typed.strip().upper() != "DELETE", width="stretch",
                 key="do_delete_all", on_click=delete_datasets, args=(datasets, True)):
        st.rerun()


hero(t("Data library"), t("Datasets stored in the centralized Access database, their structure and import "
                       "history."))
db = get_db()
st.caption(t("Backend: **{backend_label}** — `{path}`", backend_label=db.backend_label, path=db.path))

picked = dataset_picker()
if not picked:
    st.stop()
info, df = picked

c1, c2, c3, c4 = st.columns(4)
c1.metric(t("Rows"), f"{info.row_count:,}")
c2.metric(t("Columns"), info.col_count)
c3.metric(t("Quality score at import"), f"{info.quality_score:.0f}" if info.quality_score is not None else "–")
c4.metric(t("Imported"), f"{info.imported_at:%Y-%m-%d %H:%M}" if info.imported_at is not None else "–")

tab_data, tab_schema, tab_log, tab_reports = st.tabs([t("Data"), t("Structure"), t("Import log"), t("Reports")])
with tab_data:
    st.caption(t("Table `{table_name}` · source: {source_file} / {sheet_name}", table_name=info.table_name,
                 source_file=info.source_file, sheet_name=info.sheet_name))
    st.dataframe(df, width="stretch", hide_index=True, height=450)
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    st.download_button(t("⬇️ Export to Excel"), buf.getvalue(), file_name=f"{info.table_name}.xlsx")
with tab_schema:
    types = db.column_types(info.dataset_id)
    st.dataframe([{t("Column"): c, t("Type"): kind, t("Missing"): int(df[c].isna().sum()) if c in df else None,
                   t("Distinct values"): int(df[c].nunique()) if c in df else None} for c, kind in types.items()],
                 hide_index=True, width="stretch")
with tab_log:
    log = db.import_log(info.dataset_id)
    if log.empty:
        st.info(t("No log entries."))
    else:
        log["details"] = log["details"].map(tx)
        st.dataframe(log, hide_index=True, width="stretch", column_config={
            "log_type": t("Type"), "category": t("Category"), "column_name": t("Column"), "details": t("Details"),
            "affected_rows": t("Affected rows"), "logged_at": t("Date")})
with tab_reports:
    reports = db.list_reports()
    if reports.empty:
        st.info(t("No report generated yet."))
    else:
        st.dataframe(reports, hide_index=True, width="stretch", column_config={
            "report_id": None, "dataset": t("Dataset"), "report_type": t("Type"), "file_path": t("File"),
            "created_at": t("Date")})

st.write("")
section(t("Delete saved data"))
with card("delete"):
    d1, d2, d3 = st.columns([2.4, 1.3, 1.5], vertical_alignment="center")
    d1.caption(t("Remove datasets you no longer need, or empty the whole database. You are asked to "
                 "confirm first."))
    if d2.button(t("🗑️ Delete datasets…"), width="stretch", key="open_delete_some"):
        st.dialog(t("Delete saved datasets"))(delete_some)(db.list_datasets(), info)
    if d3.button(t("⚠️ Delete everything…"), width="stretch", key="open_delete_all"):
        st.dialog(t("Delete the whole saved database"))(delete_everything)(db.list_datasets())

st.write("")
next_steps([(t("📊 Open the dashboard"), "dashboard"), (t("📤 Import another file"), "import")], key="db")
