import hashlib
import logging
import re

import pandas as pd
import streamlit as st

from smartbi import describe, etl
from smartbi.i18n import lang, t, tx
from smartbi.ui import (foldable, ai_error_text, card, check_alerts, chips, clear_data_cache, get_assistant, get_db, go, groq_key, hero,
                        is_dark, mark_done, quality_ring, scroll_to, section, show_alert_outcome, stepper)

log = logging.getLogger("smartbi")
ICON = {"high": "🔴", "medium": "🟠", "low": "🟡"}


@st.cache_data(show_spinner=False)
def read_workbook(data: bytes, name: str) -> dict[str, pd.DataFrame]:
    return etl.read_file(data, name)


def guess_year(*texts: str) -> int:
    for t in texts:
        m = re.search(r"\b(19|20)\d{2}\b", str(t))
        if m:
            return int(m.group(0))
    return pd.Timestamp.today().year


def guess_value_name(sheet: str) -> str:
    word = re.sub(r"[^A-Za-zÀ-ÿ]", " ", sheet).split()
    return word[0].capitalize() if word else "Value"


def auto_options(raw: pd.DataFrame, sheet: str, fname: str) -> etl.CleaningOptions:
    year = guess_year(sheet, fname)
    cols = etl.detect_period_columns(raw, year)
    if cols:
        return etl.CleaningOptions(unpivot_periods=True, period_columns=cols, period_year=year,
                                   value_name=guess_value_name(sheet))
    return etl.CleaningOptions()


def default_name(fname: str, sheet: str, n_sheets: int) -> str:
    return sheet if n_sheets > 1 else fname.rsplit(".", 1)[0]


def save_sheet(key: str, cleaned: pd.DataFrame, name: str, fname: str, sheet: str, report, after, actions):
    info = get_db().register_dataset(cleaned, name, fname, sheet, after.score,
                                     original_columns=list(cleaned.columns),
                                     log_entries=[i.as_log() for i in report.issues] + actions)
    st.session_state.setdefault("saved_sheets", {})[key] = (info.dataset_id, info.name, info.row_count)
    st.session_state["active_dataset_id"] = info.dataset_id
    st.session_state["just_saved"] = key
    st.session_state["scroll_target"] = "cta_saved"
    mark_done("upload", "clean", "save")
    clear_data_cache()
    return info


# ---------------------------------------------------------------- manual-edit helpers
def manual_store(key: str) -> dict:
    return st.session_state.setdefault("manual", {}).setdefault(
        key, {"cells": {}, "deleted": set(), "added": [], "version": 0})


def _is_null(v) -> bool:
    try:
        return v is None or bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def _same(a, b) -> bool:
    if _is_null(a) and _is_null(b):
        return True
    if _is_null(a) or _is_null(b):
        return (a == "" or b == "") and (_is_null(a) or _is_null(b))
    return a == b


def _as_text(v) -> str:
    if _is_null(v):
        return ""
    if hasattr(v, "strftime"):
        ts = pd.Timestamp(v)
        return ts.strftime("%Y-%m-%d") if ts == ts.normalize() else ts.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def editor_view(frame: pd.DataFrame) -> pd.DataFrame:
    """Editable copy: text/mixed columns as strings (Arrow-safe), plus a read-only 1-based Row number."""
    view = frame.copy()
    for c in view.columns:
        if view[c].dtype == object:
            view[c] = view[c].map(_as_text)
    view.insert(0, "Row", [int(i) + 1 for i in frame.index])
    return view.reset_index(drop=True)


def diff_editor(view: pd.DataFrame, edited: pd.DataFrame) -> dict:
    """Compare the editor output with what was shown: edited cells, deleted rows, added rows."""
    out = {"cells": {}, "deleted": set(), "added": []}
    shown = {int(r): i for i, r in enumerate(view["Row"])}
    kept = set()
    for _, row in edited.iterrows():
        if _is_null(row["Row"]):
            values = {c: (None if row[c] == "" else row[c]) for c in view.columns if c != "Row"}
            if any(not _is_null(v) for v in values.values()):
                out["added"].append(values)
            continue
        r = int(row["Row"])
        kept.add(r)
        original = view.iloc[shown[r]]
        for c in view.columns:
            if c != "Row" and not _same(original[c], row[c]):
                out["cells"][(r - 1, c)] = None if row[c] == "" else row[c]
    out["deleted"] = {r - 1 for r in shown if r not in kept}
    return out


def apply_manual(raw: pd.DataFrame, store: dict) -> pd.DataFrame:
    df = raw.copy()
    for (idx, col), value in store["cells"].items():
        if idx in df.index and col in df.columns:
            if df[col].dtype != object and not isinstance(value, (int, float)) and not _is_null(value):
                df[col] = df[col].astype(object)
            df.at[idx, col] = value
    df = df.drop(index=[i for i in store["deleted"] if i in df.index])
    if store["added"]:
        start = int(raw.index.max()) + 1 if len(raw) else 0
        extra = pd.DataFrame(store["added"], index=range(start, start + len(store["added"])))
        df = pd.concat([df, extra.reindex(columns=df.columns)])
    return df


# ---------------------------------------------------------------- before / after of one correction
def before_after_tables(ba: etl.BeforeAfter, total: int, removed: bool) -> None:
    red = ("background-color:#7F1D1D; color:#FECACA" if is_dark() else "background-color:#FCA5A5; color:#7F1D1D")
    height = min(320, 38 + 35 * max(len(ba.before), len(ba.after)))
    for col, title, frame, changed in zip(st.columns(2), (t("Before"), t("After")), (ba.before, ba.after),
                                          (ba.changed_before, ba.changed_after)):
        with col:
            st.markdown(f"**{title}**")
            frame = frame.replace({etl.REMOVED: t(etl.REMOVED), "(empty)": t("(empty)")})
            if len(changed) == 1:          # keep the corrected column in sight on wide sheets
                frame = frame[["Row", changed[0]] + [c for c in frame.columns if c not in ("Row", changed[0])]]
            style = frame.style.apply(lambda s: [red if s.name in changed else ""] * len(s), axis=0)
            st.dataframe(style, hide_index=True, width="stretch", height=height,
                         column_config={"Row": st.column_config.NumberColumn(t("Row"), width="small")})
    note = (t("🟥 Red = removed by this correction.") if removed
            else t("🟥 Red = changed by this correction."))
    if total > len(ba.before):
        note += " " + t("First {n} of {total} changes.", n=f"{len(ba.before):,}", total=f"{total:,}")
    st.caption(note)


# ---------------------------------------------------------------- description of the sheet
def render_description(d: describe.SheetDescription, ai: bool, cache_key: str) -> None:
    st.markdown(d.summary.replace("$", "\\$"))
    if d.checked:
        st.html(chips([(t("✓ Checked twice: AI review + comparison with your file"), "ok")]))
    elif d.note:
        st.caption(f"ℹ️ {d.note}")
        if ai and st.button(t("🔄 Try the AI description again"), key=f"redo_{cache_key}"):
            st.session_state["descriptions"].pop(cache_key, None)
            st.rerun()
    t1, t2 = st.columns([1.7, 1])
    with t1:
        st.markdown(t("**Column titles ({n})**", n=len(d.columns)))
        if not d.has_titles:
            st.caption(t("This sheet has no column titles: the first row already contains data. SmartBI "
                         "named the columns Column_1, Column_2…"))
        st.dataframe(pd.DataFrame({t("Title"): list(d.columns), t("What it contains"): list(d.columns.values())}),
                     hide_index=True, width="stretch", height=min(320, 38 + 35 * len(d.columns)))
    with t2:
        if d.row_title_column:
            st.markdown(t("**Row titles ({n})**", n=len(d.row_titles)))
            st.dataframe(pd.DataFrame({d.row_title_column: d.row_titles}), hide_index=True, width="stretch",
                         height=min(320, 38 + 35 * len(d.row_titles)))
        else:
            st.markdown(t("**Row titles**"))
            st.caption(t("None: the rows have no title of their own. Each row is one record, described by "
                         "its columns."))


# =========================================================================== page
hero(t("Import & Clean your Excel files"),
     t("Choose a file, pick a sheet, check its quality, fix values yourself if you want, review every "
       "automatic correction, then save it to the database."))
step_slot = st.empty()

# ---------------------------------------------------------------- 1. source
section(t("Choose your file"), 1)
with card("source"):
    uploads = st.file_uploader(t("Drop Excel or CSV files here"), type=["xlsx", "xls", "xlsm", "csv"],
                               accept_multiple_files=True, label_visibility="collapsed")
    use_ai = st.toggle(t("🤖 Describe my file with AI"), value=True, key="describe_ai", disabled=not groq_key(),
                       help=t("Off: the description is computed on this computer, without AI."))
    st.caption(t("🔒 Files are read on this computer and saved only in your SmartBI database. ")
               + (t("For the AI description, the titles, value ranges and a few sample labels of the "
                    "selected sheet are sent to Groq. ") if use_ai and groq_key() else "")
               + t("Every sheet of a workbook becomes one dataset."))

sources = [(u.name, u.getvalue()) for u in uploads] if uploads else []
if not sources:
    with step_slot.container():
        stepper("upload")
    st.stop()

# ---------------------------------------------------------------- 2. sheets
items = []   # (key, fname, sheet, df)
for fname, data in sources:
    try:
        with st.spinner(t("Reading the workbook…")):
            sheets = read_workbook(data, fname)
    except Exception as exc:
        st.error(t("Could not read **{fname}**: {exc}", fname=fname, exc=exc))
        continue
    for sheet, df in sheets.items():
        items.append((f"{fname}::{sheet}", fname, sheet, df, len(sheets)))
if not items:
    st.stop()
by_key = {it[0]: it for it in items}
saved = st.session_state.setdefault("saved_sheets", {})

st.write("")
section(t("Pick a sheet"), 2)
with card("sheets"):
    keys = [it[0] for it in items]
    if st.session_state.get("sheet_sel") not in keys:
        st.session_state["sheet_sel"] = next((k for k in keys if k not in saved), keys[0])
    c1, c2 = st.columns([4, 1.3])
    with c1:
        current = st.segmented_control(
            t("Sheets"), keys, key="sheet_sel", label_visibility="collapsed",
            format_func=lambda k: ("✅ " if k in saved else "📄 ") + (by_key[k][2] if len(sources) == 1
                                                                     else f"{by_key[k][1]} › {by_key[k][2]}"))
    todo = [k for k in keys if k not in saved]
    with c2:
        auto_all = st.button(t("⚡ Clean & save all ({n})", n=len(todo)) if todo else t("✅ All sheets saved"),
                             disabled=not todo, width="stretch", type="primary" if len(todo) > 1 else "secondary",
                             help=t("Applies the recommended cleaning to every sheet and saves them all."))
    st.caption(t("{n} sheet(s) found · {n2} saved · each sheet becomes one dataset in the database.", n=len(items),
                 n2=len(saved.keys() & set(keys))))

if auto_all:
    progress = st.progress(0.0, t("Cleaning and saving…"))
    infos = []
    for i, k in enumerate(todo, 1):
        _, fname, sheet, raw, n = by_key[k]
        rep = etl.profile(raw)
        cleaned, acts = etl.clean(raw, auto_options(raw, sheet, fname))
        infos.append(save_sheet(k, cleaned, default_name(fname, sheet, n), fname, sheet, rep, etl.profile(cleaned),
                                acts))
        progress.progress(i / len(todo), t("Saved {sheet}", sheet=sheet))
    check_alerts(infos)
    st.session_state["just_saved"] = "__all__"
    st.session_state["active_dataset_id"] = saved[keys[0]][0]
    st.rerun()

if current is None:          # the user clicked the selected sheet again
    current = keys[0]
key, fname, sheet, raw, n_sheets = by_key[current]
wk = hashlib.md5(key.encode()).hexdigest()[:8]
report = etl.profile(raw)

with step_slot.container():
    stepper("dashboard" if key in saved else "clean")

# ---------------------------------------------------------------- description (filled at the end of the page)
st.write("")
describe_box = foldable("📄 " + t("What “{sheet}” is about", sheet=sheet), "describe")
with describe_box:
    describe_slot = st.empty()
    describe_slot.caption(t("Reading the sheet…"))

# ---------------------------------------------------------------- 3. quality
st.write("")
section(t("Check the quality of “{sheet}”", sheet=sheet), 3)
with card("quality"):
    q1, q2 = st.columns([1, 2.4])
    with q1:
        st.html(quality_ring(report.score))
        st.caption(t("{n} rows × {shape} columns", n=f'{len(raw):,}', shape=raw.shape[1]))
    with q2:
        if report.issues:
            sev = report.issues_frame()["severity"].value_counts()
            st.html(chips([(f"{sev.get(s, 0)} {t(s)}", s) for s in ("high", "medium", "low") if sev.get(s, 0)]))
            for issue in report.issues:
                where = f" · *{issue.column}*" if issue.column else ""
                st.markdown(f"{ICON[issue.severity]} {tx(issue.details)}{where}")
        else:
            st.html(chips([(t("No issue detected"), "ok")]))
            st.write(t("This sheet is already clean."))
    with st.expander(t("👀 Preview the raw data")):
        preview = raw.head(200).copy()
        for c in preview.columns[preview.dtypes == object]:
            preview[c] = preview[c].map(lambda v: "" if v is None or v != v else str(v))
        st.dataframe(preview, width="stretch", hide_index=True)

# ---------------------------------------------------------------- 4. manual fixes
store = manual_store(key)
manual_df = apply_manual(raw, store)
rec = auto_options(raw, sheet, fname)

st.write("")
section(t("Fix values manually (optional)"), 4)
with card("manual"):
    st.caption(t("✍️ Correct values yourself **before** the automatic cleaning: edit a cell, select rows "
                 "to delete them, or add a missing row, then click **Apply my edits**. Anything you don't "
                 "fix here can be fixed automatically in the next step."))
    _, _, base_changes = etl.clean_with_changes(manual_df, rec)
    problem_rows = sorted({int(r) - 1 for r in base_changes["row"].dropna()} |
                          set(manual_df.index[manual_df.loc[:, manual_df.notna().any()].isna().any(axis=1)]))
    problem_rows = [i for i in problem_rows if i in manual_df.index]
    t1, t2 = st.columns([3, 1.2])
    show_all = t1.toggle(t("Show all {n} rows (otherwise only the {n2} rows with problems)", n=f'{len(manual_df):,}',
                           n2=f'{len(problem_rows):,}'),
                         False, key=f"all{wk}")
    shown = manual_df if show_all else manual_df.loc[problem_rows]
    view = editor_view(shown)
    edited = st.data_editor(view, key=f"ed{wk}_{store['version']}_{int(show_all)}", num_rows="dynamic",
                            hide_index=True, width="stretch", height=min(420, 38 + 35 * max(len(view), 3)),
                            disabled=["Row"], column_config={"Row": st.column_config.NumberColumn(t("Row"), width="small")})
    pending = diff_editor(view, edited)
    n_pending = len(pending["cells"]) + len(pending["deleted"]) + len(pending["added"])
    b1, b2, b3 = st.columns([1.2, 1.2, 2])
    if b1.button(t("✔ Apply my edits ({n_pending})", n_pending=n_pending), type="primary", disabled=not n_pending, width="stretch",
                 key=f"apply{wk}"):
        store["cells"].update(pending["cells"])
        store["deleted"] |= pending["deleted"]
        store["added"] += pending["added"]
        store["version"] += 1
        st.rerun()
    n_done = len(store["cells"]) + len(store["deleted"]) + len(store["added"])
    if b2.button(t("↺ Undo all manual edits"), disabled=not n_done, width="stretch", key=f"undo{wk}"):
        st.session_state["manual"][key] = {"cells": {}, "deleted": set(), "added": [], "version": store["version"] + 1}
        st.rerun()
    if n_done:
        b3.html(chips([(t("{n} cell(s) edited", n=len(store['cells'])), "info"), (t("{n} row(s) deleted",
                                                                             n=len(store['deleted'])), "info"),
                       (t("{n} row(s) added", n=len(store['added'])), "info")]))
    elif n_pending:
        b3.caption(t("⚠️ Edits not applied yet – click **Apply my edits**."))

# ---------------------------------------------------------------- 5. review automatic corrections
st.write("")
section(t("Review the automatic corrections"), 5)
with card("clean"):
    o1, o2 = st.columns([1.4, 2])
    missing_strategy = o1.radio(t("Missing values"), ["fill", "keep", "drop_rows"], key=f"miss{wk}", horizontal=True,
                                format_func={"fill": t("Fill"), "keep": t("Keep empty"),
                                             "drop_rows": t("Drop the row")}.get,
                                help=t("Fill = median for numbers, 'Unknown' for text. Dates are never "
                                       "invented."))
    opts = etl.CleaningOptions(missing_strategy=missing_strategy)
    if rec.period_columns:
        opts.unpivot_periods = True
        opts.period_columns = rec.period_columns
        p1, p2 = o2.columns(2)
        opts.period_year = int(p1.number_input(t("Year (if not in the headers)"), 1990, 2100, rec.period_year,
                                               key=f"yr{wk}"))
        opts.value_name = p2.text_input(t("Name of the value column"), rec.value_name, key=f"vn{wk}") or "Value"

    before_after: dict = {}
    _, _, planned = etl.clean_with_changes(manual_df, opts, before_after)
    groups = etl.correction_groups(planned)
    gkeys = [f"g{wk}_" + hashlib.md5(f"{g['category']}|{g['column']}".encode()).hexdigest()[:8] for g in groups]
    if groups:
        h1, h2, h3 = st.columns([3, 1, 1])
        h1.markdown(t("**SmartBI will make {n} correction(s) in {n2} group(s).** Open **Before / After** "
                      "to compare: the cells that change are in red. Untick a group to leave those values "
                      "as they are.", n=f'{len(planned):,}', n2=len(groups)))
        h2.button(t("☑ Select all"), width="stretch", key=f"sa{wk}",
                  on_click=lambda: st.session_state.update({k: True for k in gkeys}))
        h3.button(t("☐ Unselect all"), width="stretch", key=f"ua{wk}",
                  on_click=lambda: st.session_state.update({k: False for k in gkeys}))
        for n, (g, gk) in enumerate(zip(groups, gkeys)):
            where = f" · **{g['column']}**" if g["column"] is not None else ""
            unit = t("change") if g["count"] == 1 else t("changes")
            if not st.checkbox(f"{tx(g['label'])}{where} — {g['count']:,} {unit}", value=True, key=gk):
                opts.disabled.add((g["category"], g["column"]))
            with st.expander(t("🔍 Before / After"), expanded=n == 0):
                before_after_tables(before_after[(g["category"], g["column"])], g["count"],
                                    g["category"] in ("total_rows", "empty", "duplicates", "missing_rows",
                                                      "empty_column", "total_column"))
    else:
        st.success(t("No automatic correction needed – this sheet is clean."), icon="✅")

    cleaned, actions, applied = etl.clean_with_changes(manual_df, opts)
    if n_done:
        actions.insert(0, {"log_type": "action", "category": "manual", "column": None,
                           "details": f"Manual fixes: {len(store['cells'])} cell(s) edited, "
                                      f"{len(store['deleted'])} row(s) deleted, {len(store['added'])} row(s) added",
                           "affected_rows": len(store["cells"]) + len(store["deleted"]) + len(store["added"])})
    after = etl.profile(cleaned)
    st.write("")
    a1, a2, a3, a4 = st.columns(4)
    a1.metric(t("Rows"), f"{len(cleaned):,}", delta=f"{len(cleaned) - len(raw):+,}" if len(cleaned) != len(raw) else None,
              delta_color="off")
    a2.metric(t("Columns"), cleaned.shape[1], delta=cleaned.shape[1] - raw.shape[1] or None, delta_color="off")
    a3.metric(t("Quality score"), f"{after.score:.0f} / 100", delta=f"{after.score - report.score:+.0f}")
    a4.metric(t("Corrections applied"), f"{len(applied):,}" + (" + " + t("{n} manual", n=n_done) if n_done else ""))
    if after.issues:
        st.caption(t("Remaining points to check: ") + " · ".join(
            tx(i.details) + (f" ({i.column})" if i.column else "") for i in after.issues[:4]))
    with st.expander(t("👀 Preview the final data")):
        st.dataframe(cleaned.head(200), width="stretch", hide_index=True)

# ---------------------------------------------------------------- 5. save
st.write("")
section(t("Save to the database"), 6)
with card("save"):
    already = saved.get(key)
    c1, c2 = st.columns([3, 1.2])
    name = c1.text_input(t("Dataset name"), already[1] if already else default_name(fname, sheet, n_sheets),
                         key=f"name{wk}", help=t("Saving again with the same name replaces the dataset."))
    c2.write("")
    c2.write("")
    label = t("🔁 Save again (replace)") if already else t("💾 Save to database")
    if c2.button(label, type="secondary" if already else "primary", width="stretch", key=f"save{wk}"):
        with st.spinner(t("Writing to the Access database…")):
            saved_info = save_sheet(key, cleaned, name.strip() or default_name(fname, sheet, n_sheets), fname,
                                    sheet, report, after, actions)
        check_alerts([saved_info])
        st.rerun()
    st.caption(t("🗄️ Stored in `{name}` as table `ds_…` with its metadata and import log ({n} issues + "
                 "{n2} actions).", name=get_db().path.name, n=len(report.issues), n2=len(actions)))

# ---------------------------------------------------------------- just saved banner
just = st.session_state.get("just_saved")
if just in ("__all__", key):
    st.write("")
    with st.container(border=True, key="cta_saved"):
        if just == "__all__":
            names = ", ".join(f"**{saved[k][1]}**" for k in keys if k in saved)
            st.markdown(t("### 🎉 All sheets are in the database\n{names} are ready to analyse.", names=names))
        else:
            ds_id, ds_name, rows = saved[just]
            st.markdown(t("### 🎉 “{ds_name}” saved – {rows} clean rows in the database", ds_name=ds_name,
                          rows=f'{rows:,}'))
        show_alert_outcome()
        remaining = [k for k in keys if k not in saved]
        buttons = [(t("📊 Open the dashboard"), "dashboard"), (t("💡 See insights"), "insights"),
                   (t("🤖 Ask the AI"), "assistant"), (t("📄 Create a report"), "reports")]
        cols = st.columns(len(buttons) + (1 if remaining else 0))
        for i, (label, page) in enumerate(buttons):
            if cols[i].button(label, key=f"after_{page}", type="primary" if i == 0 else "secondary", width="stretch"):
                st.session_state.pop("just_saved", None)
                go(page)
        if remaining:
            def _next_sheet(target=remaining[0]):
                st.session_state["sheet_sel"] = target
                st.session_state.pop("just_saved", None)
                st.session_state["scroll_target"] = "card_sheets"
            cols[-1].button(t("➡️ Next sheet: {sheet}", sheet=by_key[remaining[0]][2]), width="stretch", on_click=_next_sheet)

# ---------------------------------------------------------------- description: last, so the AI never delays the page
ai_on = bool(use_ai and groq_key())
digest = hashlib.md5(raw.to_csv().encode()).hexdigest()[:12]
desc_key = f"{wk}_{digest}_{int(ai_on)}_{lang()}"
descriptions = st.session_state.setdefault("descriptions", {})
if describe_box.open and desc_key not in descriptions:      # hidden: no AI request is used
    facts = describe.sheet_facts(raw, sheet, fname, [it[2] for it in items if it[1] == fname])
    if ai_on:
        with describe_slot, st.spinner(t("Describing the sheet, then checking it a second time…")):
            try:
                descriptions[desc_key] = describe.describe_sheet(get_assistant(), facts)
            except Exception as exc:
                log.exception("Sheet description failed")
                descriptions[desc_key] = describe.local_description(
                    facts, ai_error_text(exc) + " " + t("Meanwhile, this description was computed directly from the file."))
    else:
        descriptions[desc_key] = describe.local_description(facts, t("Computed directly from the file, without AI."))
if describe_box.open:
    with describe_slot.container():
        render_description(descriptions[desc_key], ai_on, desc_key)
target = st.session_state.pop("scroll_target", None)      # after saving: the next steps; "next sheet": the sheets
if target:
    scroll_to(target)
