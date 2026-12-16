"""Shared Streamlit helpers: data access, design system components and the guided workflow."""
from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, replace

import pandas as pd
import streamlit as st

from . import analysis as an
from . import __version__, alerts, calc, config, explain
from .ai_assistant import SmartBIAssistant, is_daily_limit, list_models
from .database import Database, DatasetInfo, get_database
from .i18n import is_rtl, t, tdate
from .view import OPS, View, apply_view, condition_label, default_view, filter_labels, filterable_columns

log = logging.getLogger("smartbi")

# --------------------------------------------------------------------------- pages & workflow
PAGE = {
    "home": "views/home.py",
    "import": "views/import_clean.py",
    "database": "views/database_view.py",
    "dashboard": "views/dashboard.py",
    "insights": "views/insights.py",
    "assistant": "views/assistant.py",
    "reports": "views/reports.py",
    "settings": "views/settings.py",
}
WORKFLOW = [  # (key, label, page)
    ("upload", "Upload", "import"),
    ("clean", "Clean", "import"),
    ("save", "Save", "import"),
    ("dashboard", "Dashboard", "dashboard"),
    ("insights", "Insights", "insights"),
    ("assistant", "Ask AI", "assistant"),
    ("reports", "Report", "reports"),
]

CSS = """
<style>
[data-testid="stMainBlockContainer"] { padding-top: 5.2rem; max-width: 1320px; }
h1, h2, h3 { letter-spacing: -0.01em; }

/* hero banner */
.sbi-hero { background: linear-gradient(120deg, #1E3A8A 0%, #2563EB 55%, #0EA5E9 100%);
  border-radius: 20px; padding: 26px 32px; color: #fff; margin: 0 0 14px 0;
  box-shadow: 0 12px 32px rgba(37, 99, 235, .22); position: relative; overflow: hidden; }
.sbi-hero::after { content: ""; position: absolute; right: -60px; top: -60px; width: 240px; height: 240px;
  border-radius: 50%; background: rgba(255,255,255,.08); }
.sbi-hero.compact { padding: 18px 26px; border-radius: 16px; }
.sbi-hero > * { position: relative; z-index: 1; }
.sbi-hero .tag { display: inline-block; background: rgba(255,255,255,.18); padding: 3px 12px;
  border-radius: 999px; font-size: .76rem; font-weight: 600; letter-spacing: .03em; margin-bottom: 8px; }
.sbi-hero .title { font-size: 2rem; font-weight: 800; line-height: 1.15; margin: 0; color: #fff; }
.sbi-hero.compact .title { font-size: 1.55rem; }
.sbi-hero .sub { color: rgba(255,255,255,.88); margin: 6px 0 0; font-size: 1rem; max-width: 820px; }

/* Arabic letters: Inter has none, so they come from a font of the computer, a little larger */
/*ARABIC_FONT*/
/* smaller windows: the menu keeps its 8 entries visible without the icons */
@media (max-width: 1420px) { [data-testid="stTopNavLink"] > span:first-child { display: none; }
  .sbi-steps .sbi-step { gap: 6px; padding: 8px 7px; font-size: .8rem; }
  .sbi-steps .sbi-step .n { width: 20px; height: 20px; } }

/* workflow stepper */
.sbi-steps { display: flex; gap: 6px; margin: 2px 0 18px; flex-wrap: wrap; }
.sbi-step { flex: 1 1 auto; display: flex; align-items: center; gap: 8px; padding: 8px 11px;
  border-radius: 12px; background: var(--card); border: 1px solid var(--line); font-size: .85rem; color: var(--ink2);
  white-space: nowrap; }
.sbi-step .n { width: 24px; height: 24px; border-radius: 50%; display: flex; align-items: center;
  justify-content: center; background: var(--soft); color: var(--ink2); font-weight: 700; font-size: .76rem; flex-shrink: 0; }
.sbi-step.done { color: var(--ok); }
.sbi-step.done .n { background: #10B981; color: #fff; }
.sbi-step.current { border-color: #2563EB; color: var(--current); font-weight: 600;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, .12); }
.sbi-step.current .n { background: #2563EB; color: #fff; }

/* settings: title + ? button, and the explanation of the result */
[class*="st-key-help_"] { margin-bottom: -10px; min-height: 28px; }
[class*="st-key-helpbtn_"] button { padding: 0 4px; min-height: 26px; color: var(--ink2); }
[class*="st-key-helpbtn_"] button [data-testid="stIconMaterial"] { font-size: 1.1rem; }
[class*="st-key-helpbtn_"] button div > [data-testid="stIconMaterial"]:last-child:not(:first-child),
[class*="st-key-helpbtn_"] button > div > div:last-child:not(:first-child) { display: none; }
.sbi-help { max-width: 330px; font-size: .9rem; line-height: 1.5; } .sbi-help p { margin: 4px 0 8px; }
.sbi-help ul, .sbi-help ol { margin: 0 0 8px; padding-inline-start: 20px; }
.sbi-help summary { cursor: pointer; color: #2563EB; font-weight: 600; list-style: none; }
.sbi-help summary::before { content: "＋ "; } .sbi-help details[open] summary::before { content: "－ "; }
.st-key-ai_options { gap: 0 14px; }
[class*="st-key-explain_"] details { background: var(--card); border-inline-start: 4px solid #2563EB; }

/* cards (containers created with ui.card) */
div[class*="st-key-card_"] { background: var(--card); border-radius: 16px !important;
  box-shadow: 0 1px 3px rgba(15, 23, 42, .05); }
div[class*="st-key-cta_"] { background: var(--cta); border-radius: 16px !important;
  border-color: var(--cta-line) !important; }
.sbi-feature { min-height: 128px; }
.sbi-feature .ic { font-size: 1.6rem; }
.sbi-start .ic { font-size: 2rem; line-height: 1; }
.sbi-start .t { font-size: 1.25rem; font-weight: 800; color: var(--ink); margin: 10px 0 6px; white-space: nowrap; }
.sbi-start .d { color: var(--ink2); font-size: .92rem; line-height: 1.5; min-height: 70px; margin-bottom: 6px; }
.sbi-feature .t { font-weight: 700; margin: 4px 0 2px; color: var(--ink); }
.sbi-feature .d { color: var(--ink2); font-size: .88rem; line-height: 1.4; }
.sbi-muted { color: var(--ink2); font-size: .9rem; }
.sbi-section { font-size: 1.08rem; font-weight: 700; color: var(--ink); margin: 4px 0 8px;
  display: flex; align-items: center; gap: 8px; }
.sbi-section .num { background: #2563EB; color: #fff; border-radius: 8px; padding: 1px 9px; font-size: .85rem; }

/* metrics */
[data-testid="stMetric"] { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 14px 16px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .04); }
[data-testid="stMetricValue"] { font-weight: 700; font-size: 1.75rem; }

/* score ring */
.sbi-score { display: flex; align-items: center; gap: 16px; }
.sbi-score .ring { width: 86px; height: 86px; border-radius: 50%; display: flex; align-items: center;
  justify-content: center; flex-shrink: 0; }
.sbi-score .ring span { background: var(--card); width: 68px; height: 68px; border-radius: 50%; display: flex;
  align-items: center; justify-content: center; font-weight: 800; font-size: 1.35rem; color: var(--ink); }
.sbi-chip { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: .78rem; font-weight: 600;
  margin: 0 4px 4px 0; }
.sbi-chip.high { background: var(--high); color: var(--high-ink); }
.sbi-chip.medium { background: var(--med); color: var(--med-ink); }
.sbi-chip.low { background: var(--low); color: var(--low-ink); }
.sbi-chip.ok { background: var(--okbg); color: var(--ok); }
.sbi-chip.info { background: var(--info); color: var(--info-ink); }

/* file uploader */
[data-testid="stFileUploaderDropzone"] { background: var(--drop); border: 2px dashed var(--drop-line); border-radius: 16px;
  padding: 28px; }
/* the arrow that hides the left menu is always visible; floating "Ask AI" button */
[data-testid="stSidebarCollapseButton"] { visibility: visible !important; display: flex !important; opacity: 1 !important; }
.st-key-ai_fab { position: fixed; right: 26px; bottom: 24px; z-index: 90; width: auto !important; }
.st-key-ai_fab button { border-radius: 999px; padding: 10px 20px; box-shadow: 0 8px 24px rgba(37, 99, 235, .35); }
/* light / dark button in the top bar */
.sbi-theme { position: fixed; top: .72rem; right: 3.6rem; z-index: 999991; }
.sbi-theme button { border: 1px solid var(--line); background: var(--card); color: var(--ink); border-radius: 999px;
  padding: 5px 14px; font: 600 .82rem Inter, sans-serif; cursor: pointer; }
.sbi-theme button:hover { border-color: #2563EB; }
.st-key-theme_sync { position: absolute; width: 1px !important; height: 1px; overflow: hidden; opacity: 0; }
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] { font-size: .8rem; }
</style>
"""


LIGHT_VARS = """--card:#fff; --line:#E2E8F0; --ink:#0F172A; --ink2:#64748B; --soft:#EEF2F7; --ok:#065F46;
  --okbg:#D1FAE5; --current:#1E3A8A; --cta:linear-gradient(120deg,#EFF6FF,#ECFEFF); --cta-line:#BFDBFE; --drop:#F8FAFF;
  --drop-line:#93C5FD; --high:#FEE2E2; --high-ink:#991B1B; --med:#FFEDD5; --med-ink:#9A3412; --low:#FEF9C3;
  --low-ink:#854D0E; --info:#DBEAFE; --info-ink:#1E40AF;"""
DARK_VARS = """--card:#182030; --line:#2B3548; --ink:#E8EDF5; --ink2:#9FB0C7; --soft:#2B3548; --ok:#6EE7B7; --okbg:#0F3D30;
  --current:#BFDBFE; --cta:linear-gradient(120deg,#17274A,#12303C); --cta-line:#2A4A7F; --drop:#141C2B;
  --drop-line:#3B5E94; --high:#4A1D22; --high-ink:#FCA5A5; --med:#47290F; --med-ink:#FDBA74; --low:#3F3510;
  --low-ink:#FDE68A; --info:#1B315C; --info-ink:#BFDBFE;"""

# The button drives Streamlit's own light/dark switch (in the top-right menu), which remembers the choice per browser.
THEME_JS = """
<div class="sbi-theme"><button type="button" id="sbi-theme-btn" title="%(hint)s">%(label)s</button></div>
<script>
(() => {
  const btn = document.getElementById("sbi-theme-btn");
  if (!btn) return;
  btn.onclick = async () => {
    const find = async (get) => { for (let i = 0; i < 40; i++) { const e = get(); if (e) return e;
                                  await new Promise(r => setTimeout(r, 25)); } };
    const menu = document.querySelector('[data-testid="stMainMenu"] button, button[data-testid="stMainMenuButton"]');
    if (!menu) return;
    menu.click();
    const item = await find(() => document.querySelector('[data-testid="stMainMenuItem-theme-%(target)s"]'));
    if (item) item.click();
    setTimeout(() => document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true})), 60);
  };
  // cards and charts are coloured by the server: refresh the page when the browser's theme changes
  const drawnDark = %(dark)s;
  let asked = false;
  clearInterval(window.sbiThemeWatch);
  window.sbiThemeWatch = setInterval(() => {
    const app = document.querySelector('[data-testid="stApp"]');
    if (!app) return;
    const [r, g, b] = getComputedStyle(app).backgroundColor.match(/\\d+/g).map(Number);
    if ((r + g + b < 380) === drawnDark) { asked = false; return; }
    const sync = document.querySelector(".st-key-theme_sync button");
    if (!asked && sync) { asked = true; sync.click(); }
  }, 250);
})();
</script>"""


def is_dark() -> bool:
    return st.context.theme.type == "dark"


# Arabic: the content is written from right to left; charts, tables, code and sliders keep their own direction.
RTL_CSS = """
<style>
[data-testid="stMainBlockContainer"], [data-testid="stSidebarContent"], .st-key-ai_panel, [data-testid="stDialog"],
[data-testid="stToast"], [data-baseweb="popover"] { direction: rtl; }
[data-testid="stMainBlockContainer"] p, [data-testid="stSidebarContent"] p, .st-key-ai_panel p { text-align: start; }
.stButton p, .stDownloadButton p { text-align: center !important; }
[data-testid="stPlotlyChart"], [data-testid="stDataFrame"], [data-testid="stCode"], [data-testid="stSlider"],
input[type="password"], code, [data-testid="stCheckbox"] label > div:not([data-testid]) { direction: ltr; }
[data-testid="stMainBlockContainer"] :is(h1, h2, h3, h4) { text-align: start; }
[data-testid="stTooltipIcon"] { margin-inline-start: 6px; }
.sbi-hero::after { right: auto; left: -60px; }
</style>"""


# One rule per weight of Inter: the browser only combines two fonts that have exactly the same weight.
ARABIC_FONT = "".join(
    "@font-face { font-family: Inter; font-weight: %d; size-adjust: 114%%; "
    "unicode-range: U+0600-06FF, U+0750-077F, U+FB50-FDFF, U+FE70-FEFF; src: %s; }\n"
    % (weight, ", ".join('local("%s")' % (font + (" Bold" if weight >= 600 else "")) for font in ("Segoe UI", "Tahoma", "Arial")))
    for weight in (400, 500, 600, 700, 800))


def inject_css() -> None:
    dark = is_dark()
    css = CSS.replace("/*ARABIC_FONT*/", ARABIC_FONT)
    st.html(css.replace("<style>", f"<style>:root {{ {DARK_VARS if dark else LIGHT_VARS} }}", 1))
    if is_rtl():
        st.html(RTL_CSS)
    st.html(THEME_JS % {"label": "☀️ " + t("Light") if dark else "🌙 " + t("Dark"), "target": "Light" if dark else "Dark",
                        "dark": "true" if dark else "false", "hint": t("Switch between light and dark")},
            unsafe_allow_javascript=True)
    st.button(t("Refresh colours"), key="theme_sync")      # hidden, clicked by the script above


def hero(title: str, subtitle: str, tag: str | None = None, compact: bool = True) -> None:
    tag_html = f'<div class="tag">{html.escape(tag)}</div>' if tag else ""
    st.html(f'<div class="sbi-hero{" compact" if compact else ""}">{tag_html}'
            f'<div class="title">{html.escape(title)}</div><div class="sub">{html.escape(subtitle)}</div></div>')


def active_dataset() -> DatasetInfo | None:
    """The dataset the user has chosen (None until one is chosen)."""
    chosen = st.session_state.get("active_dataset_id")
    return next((d for d in list_datasets() if d.dataset_id == chosen), None)


def mark_done(*steps: str) -> None:
    """Remember the steps done with the active dataset."""
    done = st.session_state.setdefault("done_steps", {})
    done.setdefault(st.session_state.get("active_dataset_id"), set()).update(steps)


def stepper(current: str | None) -> None:
    """Progress of the chosen dataset; inside the import wizard, progress of the file being imported."""
    keys = [k for k, _, _ in WORKFLOW]
    if current in ("upload", "clean", "save"):
        done = set(keys[:keys.index(current)])
    else:
        info = active_dataset()
        done = {"upload", "clean", "save"} | st.session_state.get("done_steps", {}).get(info.dataset_id, set()) \
            if info else set()
    items = []
    for i, (key, label, _) in enumerate(WORKFLOW, 1):
        cls = "current" if key == current else ("done" if key in done else "")
        mark = "✓" if key in done and key != current else str(i)
        items.append(f'<div class="sbi-step {cls}"><div class="n">{mark}</div>{t(label)}</div>')
    st.html(f'<div class="sbi-steps">{"".join(items)}</div>')


def card(key: str, border: bool = True):
    return st.container(border=border, key=f"card_{key}")


def scroll_to(container_key: str) -> None:
    """Bring a keyed container into view once (call it after the container is drawn)."""
    st.session_state["scroll_seq"] = st.session_state.get("scroll_seq", 0) + 1      # new text -> the script runs again
    st.html(f"""<span hidden>{st.session_state["scroll_seq"]}</span><script>
setTimeout(() => document.querySelector(".st-key-{container_key}")
  ?.scrollIntoView({{behavior: "smooth", block: "center"}}), 350);</script>""", unsafe_allow_javascript=True)


def section(title: str, number: int | None = None) -> None:
    num = f'<span class="num">{number}</span>' if number is not None else ""
    st.html(f'<div class="sbi-section">{num}{html.escape(title)}</div>')


def go(page: str) -> None:
    if page == "assistant":      # the AI is a panel on the right of the dashboard / insights page
        st.session_state["ai_open"] = st.session_state["menu_folded"] = True
        page = st.session_state.get("last_analysis_page", "dashboard")
    st.switch_page(PAGE[page])


def next_steps(items: list[tuple[str, str]], key: str, title: str | None = None,
               text: str | None = None) -> None:
    """Call-to-action bar: items = [(label, page_key), ...]; the first one is highlighted."""
    with st.container(border=True, key=f"cta_{key}"):
        st.markdown(f"**➡️ {title or t('What is next?')}**" + (f"  \n<span class='sbi-muted'>{text}</span>" if text else ""),
                    unsafe_allow_html=True)
        cols = st.columns(len(items))
        for i, (col, (label, page)) in enumerate(zip(cols, items)):
            if col.button(label, key=f"nx_{key}_{i}", type="primary" if i == 0 else "secondary", width="stretch"):
                go(page)


def quality_ring(score: float, label: str | None = None) -> str:
    label = label or t("Quality score")
    color = "#10B981" if score >= 85 else "#F59E0B" if score >= 60 else "#EF4444"
    return (f'<div class="sbi-score"><div class="ring" style="background: conic-gradient({color} {score * 3.6}deg,'
            f' var(--soft) 0deg)"><span>{score:.0f}</span></div><div><div style="font-weight:700">{label}</div>'
            f'<div class="sbi-muted">{t("Good") if score >= 85 else t("Needs cleaning") if score >= 60 else t("Poor")}'
            f' · {t("out of 100")}</div></div></div>')


def chips(items: list[tuple[str, str]]) -> str:
    return "".join(f'<span class="sbi-chip {cls}">{html.escape(text)}</span>' for text, cls in items)


# --------------------------------------------------------------------------- data access
@st.cache_resource(show_spinner=False)
def _open_db() -> Database:
    return get_database()


def get_db() -> Database:
    """Database handle; shows a clear message and stops the page if it cannot be opened."""
    try:
        return _open_db()
    except Exception as exc:  # e.g. file locked by Microsoft Access, driver missing, no permission
        log.exception("Database unavailable")
        st.error(t("### 🗄️ The database is not available\nSmartBI could not open its database. Check that "
                   "the file is not open in Microsoft Access, that the Microsoft Access Database Engine is "
                   "installed, and that the folder is writable.\n\n`{name}`",
                   name=type(exc).__name__), icon="⚠️")
        if st.button(t("🔄 Try again")):
            _open_db.clear()
            st.rerun()
        st.stop()


@st.cache_data(show_spinner=False)
def _list_datasets(path: str) -> list[DatasetInfo]:
    return get_db().list_datasets()


def list_datasets() -> list[DatasetInfo]:
    """Saved datasets, newest first. Cached: saving and deleting clear the cache."""
    return _list_datasets(str(get_db().path))


@st.cache_data(show_spinner=False)
def _load(table_name: str, dataset_id: int, version: str) -> pd.DataFrame:
    return get_db().read_table(table_name, dataset_id)


def clear_data_cache() -> None:
    """After saving or deleting data (the list of AI models stays cached)."""
    _list_datasets.clear()
    _load.clear()


def load_dataset(info: DatasetInfo) -> pd.DataFrame:
    with st.spinner(t("Loading data…")):
        return _load(info.table_name, info.dataset_id, str(info.imported_at))


# --------------------------------------------------------------------------- AI
def groq_key() -> str:
    """Server key (.env) first; a key typed in the sidebar is only used when the server has none."""
    return (config.GROQ_API_KEY or st.session_state.get("groq_api_key") or "").strip()


def get_assistant() -> SmartBIAssistant:
    return SmartBIAssistant(get_db(), api_key=groq_key(), model=st.session_state.get("groq_model", config.GROQ_MODEL))


def ai_error_text(exc: Exception) -> str:
    """Readable reason of a failed AI call."""
    if is_daily_limit(exc):
        return t("Today's Groq quota is finished for the available AI models. Choose another model in the left "
                 "menu, or try again later.")
    if getattr(exc, "status_code", None) == 429:
        return t("The usage limit of your Groq account was reached. Wait about a minute, then try again.")
    if getattr(exc, "status_code", None) == 401:
        return t("Groq refused the API key. Check it, then try again.")
    return t("The AI service did not answer. Please try again in a moment.")


@st.cache_data(ttl=3600, show_spinner=False)
def _models(api_key: str) -> list[str]:
    try:
        return list_models(api_key)
    except Exception:
        return []


def fmt_num(v: float | int | None, decimals: int = 0) -> str:
    if v is None or pd.isna(v):
        return "–"
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:,.2f} M"
    return f"{v:,.{decimals}f}" if (decimals or v % 1) else f"{v:,.0f}"


def _choose_dataset(widget_key: str) -> None:
    st.session_state["active_dataset_id"] = st.session_state[widget_key]


def choose_dataset_box(label: str, key: str, datasets: list[DatasetInfo], **kwargs) -> int | None:
    """Dataset selector. Every selector shows the same active dataset, whichever one was used."""
    by_id = {d.dataset_id: d for d in datasets}
    active = st.session_state.get("active_dataset_id")
    st.session_state[key] = active if active in by_id else None
    return st.selectbox(label, list(by_id), key=key, on_change=_choose_dataset, args=(key,),
                        format_func=lambda i: "📄 " + t("{name} · {n} rows", name=by_id[i].name,
                                                           n=f"{by_id[i].row_count:,}"), **kwargs)


# --------------------------------------------------------------------------- delete saved data
DELETE_KEPT = "Your original Excel files and the PDF / Excel reports already generated are not touched."


def delete_datasets(datasets: list[DatasetInfo], everything: bool = False) -> None:
    """Button callback: delete, remember the message to show, forget the datasets in the session."""
    db = get_db()
    ids = [d.dataset_id for d in datasets]
    try:
        if everything:
            db.delete_all()
        else:
            for ds_id in ids:
                db.delete_dataset(ds_id)
    except Exception:
        log.exception("Delete failed")
        st.session_state["delete_result"] = ("error", t("The deletion could not be completed. Close the "
                                                        "database in Microsoft Access if it is open, then try again."))
    else:
        st.session_state["delete_result"] = ("ok", t("The saved database is now empty.") if everything else
                                             t("Deleted: {names}.", names=", ".join(d.name for d in datasets)))
    left = {d.dataset_id for d in db.list_datasets()}
    forget_datasets([i for i in ids if i not in left])


def confirm_delete(info: DatasetInfo) -> None:
    st.dialog(t("Delete this dataset?"))(_confirm_delete)(info)


def _confirm_delete(info: DatasetInfo) -> None:
    st.markdown(t("**{name}** · {row_count} rows · {col_count} columns", name=info.name,
                  row_count=f'{info.row_count:,}', col_count=info.col_count))
    st.warning(t("This is permanent. The data, its import log and its report history are removed from the "
                 "database.") + " " + t(DELETE_KEPT), icon="⚠️")
    c1, c2 = st.columns(2)
    if c1.button(t("🗑️ Yes, delete"), type="primary", key="do_delete_one", width="stretch",
                 on_click=delete_datasets, args=([info],)):
        st.rerun()
    if c2.button(t("Keep it"), key="keep_one", width="stretch"):
        st.rerun()


def show_delete_result() -> None:
    result = st.session_state.pop("delete_result", None)
    if result:
        st.toast(result[1], icon="🗑️" if result[0] == "ok" else "⚠️", duration="long")


def render_sidebar() -> None:
    db = get_db()
    with st.sidebar:
        datasets = list_datasets()
        st.markdown(t("#### 📂 Active dataset"))
        active, ask_delete = active_dataset(), False
        if datasets:
            choose_dataset_box(t("Active dataset"), "side_dataset", datasets, placeholder=t("Choose a dataset…"),
                               label_visibility="collapsed")
        else:
            st.caption(t("No data yet – start with **Import**."))
        if active:
            st.caption(t("{row_count} rows · {col_count} columns", row_count=f'{active.row_count:,}',
                         col_count=active.col_count))
            ask_delete = st.button(t("🗑️ Delete this dataset"), key="side_delete", width="stretch")
        elif datasets:
            st.caption(t("No dataset chosen yet."))
        st.divider()
        st.markdown(t("#### ⚙️ AI settings"))
        if config.GROQ_API_KEY:
            # never send the server's key to the browser
            st.caption(t("🔐 API key configured on the server"))
        else:
            st.session_state["groq_api_key"] = st.text_input(
                t("Groq API key"), value=st.session_state.get("groq_api_key", ""), type="password",
                help=t("Used for this session only. Administrators can set GROQ_API_KEY in the .env file."))
        key = groq_key()
        models = _models(key) if key else []
        current = st.session_state.get("groq_model", config.GROQ_MODEL)
        if models:
            options = models if current in models else [current] + models
            st.session_state["groq_model"] = st.selectbox(t("AI model"), options, index=options.index(current))
            st.caption(t("🟢 Groq connected"))
        else:
            st.session_state["groq_model"] = st.text_input(t("AI model"), value=current)
            st.caption(t("⚠️ Could not reach Groq – check the key.") if key else
                       t("⚪ AI disabled – analysis and reports still work."))
        st.divider()
        st.caption(f"🗄️ {db.backend_label} · SmartBI v{__version__}")
    if ask_delete:
        confirm_delete(active)


# --------------------------------------------------------------------------- alerts
def check_alerts(datasets: list[DatasetInfo], force: bool = False) -> None:
    """Look for quantities below their limit and email the managers. A problem here never blocks the page."""
    try:
        with st.spinner(t("Checking the alert thresholds…")):
            st.session_state["alert_outcome"] = alerts.run(datasets, load_dataset, force)
    except Exception:
        log.exception("Alert check failed")
        st.session_state["alert_outcome"] = alerts.Outcome([], "failed", t("The thresholds could not be checked. The "
                                                                           "details are in logs/smartbi.log."))


def show_alert_outcome() -> None:
    """Result of the last check: what is low, and whether the email was sent."""
    out = st.session_state.get("alert_outcome")
    if out is None:
        return
    low = t("{n} item(s) below the alert threshold.", n=f"{out.count:,}") if out.count else ""
    if out.status == "sent":
        st.success(f"{low} " + t("Email sent to: {recipients}", recipients=out.message), icon="📧")
    elif out.status == "failed":
        st.error(f"{low} " + t("The email was not sent.") + f" {out.message}", icon="⚠️")
    elif out.status == "already":
        st.info(f"{low} " + t("The managers were already informed of this situation."), icon="📧")
    elif out.status == "disabled":
        st.warning(f"{low} " + t("Automatic emails are switched off in the settings."), icon="⚠️")
    elif out.status == "no_account":
        st.warning(f"{low} " + t("No email was sent: the sending account is not set up yet. Open Settings › Email "
                                 "account."), icon="⚠️")
    for r in out.results:
        if r.error:
            st.warning(f"{r.rule.dataset}: {r.error}", icon="⚠️")
        elif len(r.items):
            with st.expander(t("{dataset}: {n} item(s) with a low {column}", dataset=r.rule.dataset,
                               n=f"{len(r.items):,}", column=r.rule.column)):
                st.dataframe(r.items, hide_index=True, width="stretch", column_config={
                    "item": t("Item"), "value": t("Current value"), "limit": t("Threshold")})


# --------------------------------------------------------------------------- dataset & analysis controls
def dataset_picker(label: str | None = None, key: str = "dataset") -> tuple[DatasetInfo, pd.DataFrame] | None:
    datasets = list_datasets()
    if not datasets:
        with card(f"empty_{key}"):
            st.markdown(t("### 📭 No data yet"))
            st.write(t("Import an Excel or CSV file to start analysing your business data."))
            c1, _ = st.columns([1, 3])
            if c1.button(t("📤 Import a file"), type="primary", key=f"emp_imp_{key}", width="stretch"):
                go("import")
        return None
    if active_dataset() is None:
        st.session_state["active_dataset_id"] = datasets[0].dataset_id
    chosen = choose_dataset_box(label or t("Dataset"), key, datasets)
    info = next((d for d in datasets if d.dataset_id == chosen), datasets[0])
    return info, load_dataset(info)


@dataclass
class AnalysisConfig:
    measure: str
    date_col: str | None
    dimension: str | None
    agg: str
    freq: str
    data: pd.DataFrame          # filtered data
    roles: an.ColumnRoles

    @property
    def period_text(self) -> str:
        if self.date_col and self.data[self.date_col].notna().any():
            d = self.data[self.date_col]
            return f"{tdate(d.min(), '%d %b %Y')} – {tdate(d.max(), '%d %b %Y')}"
        return t("All records")


def analysis_data(info: DatasetInfo) -> pd.DataFrame:
    """The dataset with its calculated figures (profit, revenue... and the user's own calculations)."""
    return calc.augment(load_dataset(info), info.table_name)


def get_view(dataset_id: int, df: pd.DataFrame | None = None) -> View | None:
    """Current view of a dataset, shared by the dashboard, insights, reports and the AI panel."""
    views = st.session_state.setdefault("views", {})
    current = views.get(dataset_id)
    if current is not None and df is not None:
        if current.measure not in df:               # calculation deleted, or renamed by a change of language
            views[dataset_id] = None
        elif any(c["column"] not in df for c in current.conditions):
            current.conditions = [c for c in current.conditions if c["column"] in df]
    if views.get(dataset_id) is None and df is not None:
        views[dataset_id] = default_view(df)
    return views.get(dataset_id)


def bump_view(dataset_id: int, view: View) -> None:
    """Replace the view from outside the controls; the new version makes the widgets take its values."""
    st.session_state.setdefault("views", {})[dataset_id] = view
    st.session_state["view_version"] = st.session_state.get("view_version", 0) + 1


def setting_help() -> dict[str, tuple[str, str]]:
    """Role of each setting: (short answer, details shown by the + button)."""
    return {
        "measure": (
            t("The number you want to study: sales, quantity, profit…"),
            t("Every figure and chart of the page is computed from this column. The list contains the number columns of "
              "your file, plus figures calculated by SmartBI (marked 🧮), such as the profit.\n\nExample: choose the "
              "profit to see what you earn, or the quantity to see how many items there are.")),
        "date": (
            t("The date used to draw the curve and to choose a period."),
            t("If your file has several dates (order, delivery, purchase…), choose the one that matches your question.\n\n"
              "Example: with a purchase date, the curve shows when items were bought, not when they were sold.")),
        "dimension": (
            t("The categories you want to compare: one bar for each value."),
            t("It splits the total into groups. It does not remove any row: to keep only some rows, use “Filter on”.\n\n"
              "Example: break down by supplier to see which supplier weighs the most.")),
        "agg": (
            t("How the rows are combined into one figure."),
            t("- **Total**: adds up all the rows (sales, quantities, profit).\n- **Average**: the usual value of a row "
              "(prices, rates).\n- **Count**: how many rows there are.\n- **Maximum / Minimum**: the highest or lowest "
              "row.\n\nDo not use Total for a unit price: the sum of prices has no meaning.")),
        "freq": (
            t("The size of each step of the curve: day, week, month…"),
            t("A small step shows the details, a large step shows the general direction. It does not change the total."
              "\n\nExample: with “Month”, each point of the curve is the result of one month.")),
        "period": (
            t("The first and the last day to take into account."),
            t("Rows outside these two dates are ignored everywhere on the page. Both days are included. Choose the whole "
              "range again to remove this filter.")),
        "filter": (
            t("Keeps only the rows you are interested in."),
            t("1. Choose a column here.\n2. A new box appears below: choose one or more values.\n\nSeveral values of the "
              "same column are added together (one **or** the other). Two different columns must both match (one **and** "
              "the other). An empty box keeps everything.\n\nExample: choose the product column, then one product, to "
              "see the figures of this product only.")),
    }


def _md_to_html(text: str) -> str:
    out, in_list = [], None
    for line in text.split("\n"):
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(line))
        m = re.match(r"(-|\d+\.) (.*)", line)
        kind = None if not m else "ul" if m[1] == "-" else "ol"
        if kind != in_list:
            out.append((f"</{in_list}>" if in_list else "") + (f"<{kind}>" if kind else ""))
            in_list = kind
        out.append(f"<li>{m[2]}</li>" if m else f"<p>{line}</p>" if line else "")
    return "".join(out) + (f"</{in_list}>" if in_list else "")


def helped_label(box, label: str, topic: str, pre: str) -> None:
    """Title of a setting followed by a ? button: short explanation, then + for the details."""
    short, details = setting_help()[topic]
    with box.container(horizontal=True, vertical_alignment="center", gap=None, key=f"help_{pre}_{topic}"):
        st.markdown(label, width="content")
        with st.popover("", icon=":material/help:", type="tertiary", width="content", key=f"helpbtn_{pre}_{topic}"):
            st.html(f'<div class="sbi-help"><b>{html.escape(label)}</b><p>{html.escape(short)}</p><details><summary>'
                    f'{html.escape(t("More details"))}</summary>{_md_to_html(details)}</details></div>')


def _new_calculation(df: pd.DataFrame, view: View, ds_id: int, pre: str) -> None:
    """Form: column, operation, column or number (two operations at most)."""
    table = df.attrs.get("table", "")
    st.markdown(t("**Create your own figure** from the columns of the file. It is added to the “Measure” list."))
    numeric = [c for c in calc.numeric_columns(df) if c not in calc.calculated(df)]
    name = st.text_input(t("Name"), key=f"{pre}_calc_name", placeholder=t("Example: Profit after tax"))
    symbols = {"*": "× " + t("multiplied by"), "-": "− " + t("minus"), "+": "+ " + t("plus"), "/": "÷ " + t("divided by")}
    c1, c2, c3 = st.columns([3, 2, 3], vertical_alignment="bottom")
    a = c1.selectbox(t("Column"), numeric, key=f"{pre}_calc_a")
    op = c2.selectbox(t("Operation"), list(symbols), format_func=symbols.get, key=f"{pre}_calc_op")
    b = c3.selectbox(t("Column or number"), numeric, index=None, key=f"{pre}_calc_b", accept_new_options=True,
                     placeholder=t("Choose, or type a number"))
    c2, c3 = st.columns([1, 1])
    op2 = c2.selectbox(t("Then (optional)"), ["", *symbols], key=f"{pre}_calc_op2",
                       format_func=lambda o: symbols.get(o, t("— none —")))
    c = c3.selectbox(t("Column or number"), numeric, index=None, key=f"{pre}_calc_c", accept_new_options=True,
                     disabled=not op2, placeholder=t("Choose, or type a number"))
    steps = [a, op, b or ""] + ([op2, c or ""] if op2 else [])
    if b and (c or not op2):
        try:
            draft = calc.check(df, name or "x", steps)
            values = calc.compute(df, draft.steps)
            st.caption(t("{formula} → first row: {first}, total: {total}", formula=explain.md(draft.formula),
                         first=explain.number(values.iloc[0]), total=explain.number(values.sum())))
        except calc.CalculationError:
            pass
    if st.button(t("Create"), type="primary", key=f"{pre}_calc_create"):
        try:
            made = calc.check(df, name, steps)
        except calc.CalculationError as exc:
            st.error(str(exc))
        else:
            calc.save_custom(table, made)
            new_df = calc.augment(df[[x for x in df.columns if x not in calc.calculated(df)]], table)
            bump_view(ds_id, replace(view, measure=made.name,
                                     agg=calc.natural_agg(new_df, made.name)))
            st.rerun()
    mine = [x for x in calc.calculated(df).values() if x.custom]
    for x in mine:
        c1, c2 = st.columns([5, 1], vertical_alignment="center")
        c1.caption(f"🧮 **{explain.md(x.name)}** = {explain.md(x.formula)}")
        if c2.button("🗑️", key=f"{pre}_calc_del_{x.name}", help=t("Delete this calculation")):
            calc.delete_custom(table, x.name)
            st.rerun()


def _purchase_simulator(df: pd.DataFrame, roles: an.ColumnRoles, pre: str) -> None:
    """What does it cost, and what do I earn, if I buy N units of this item?"""
    if not calc.can_price(df):
        st.info(t("This needs a purchase price and a sale price in the file. They were not found here."))
        return
    st.markdown(t("**How much do I earn if I buy an item and sell it?**"))
    options = filterable_columns(df, roles)
    words = ("designation", "produit", "product", "article", "item", "artikel", "reference")
    first = next((c for w in words for c in options if w in c.lower()), options[0] if options else None)
    if first is None:
        st.info(t("This needs a column with the names of the items."))
        return
    c1, c2, c3 = st.columns([2, 3, 1.4])
    col = c1.selectbox(t("Find the item by"), options, index=options.index(first), key=f"{pre}_buy_col")
    item = c2.selectbox(t("Item"), sorted(df[col].dropna().astype(str).unique()), key=f"{pre}_buy_item_{col}")
    quantity = c3.number_input(t("Quantity"), min_value=1, value=10, step=1, key=f"{pre}_buy_qty")
    rows = df[df[col].astype(str) == item]
    result = calc.purchase(df, rows, quantity)
    if result is None:
        st.warning(t("The price of this item is missing in the file."))
        return
    m1, m2, m3 = st.columns(3)
    m1.metric(t("You pay"), explain.number(result.cost))
    m2.metric(t("You receive"), explain.number(result.revenue))
    m3.metric(t("Your profit"), explain.number(result.profit),
              delta=None if result.margin is None else f"{result.margin:.1%}",
              help=t("The percentage is the share of the sale price that you keep."))
    text = t("{n} × {sale} (sale price) − {n} × {cost} (purchase price) = **{profit}**.", n=f"{quantity:,}",
             sale=explain.number(result.sale_price), cost=explain.number(result.unit_cost),
             profit=explain.number(result.profit))
    if result.profit > 0 and result.break_even:
        text += " " + t("You get your money back after {n} unit(s) sold.", n=f"{result.break_even:,}")
    st.markdown(text)
    if result.prices_vary:
        st.caption(t("⚠ This item has several prices in the file ({n} rows): the average is used.", n=len(rows)))


def _new_condition(df: pd.DataFrame, view: View, ds_id: int, pre: str) -> None:
    st.markdown(t("**Keep only the rows where a number is above or below a limit.**"))
    c1, c2, c3 = st.columns([3, 2, 2])
    col = c1.selectbox(t("Column"), calc.numeric_columns(df), key=f"{pre}_nc_col")
    op = c2.selectbox(t("Comparison"), list(OPS), key=f"{pre}_nc_op")
    value = c3.number_input(t("Value"), value=0.0, step=1.0, format="%.10g", key=f"{pre}_nc_val")
    if st.button(t("Add"), type="primary", key=f"{pre}_nc_add"):
        condition = {"column": col, "op": op, "value": float(value)}
        if condition not in view.conditions:
            bump_view(ds_id, replace(view, conditions=view.conditions + [condition]))
        st.rerun()


def analysis_controls(df: pd.DataFrame, key: str) -> AnalysisConfig | None:
    roles = an.detect_roles(df)
    ds_id = st.session_state.get("active_dataset_id", 0)
    view = get_view(ds_id, df)
    if view is None:
        st.warning(t("This dataset has no numeric column to analyse."))
        return None
    pre = f"{key}_{ds_id}_{st.session_state.get('view_version', 0)}"

    def seeded(name: str, value) -> str:
        """Widget key whose first value comes from the shared view."""
        k = f"{pre}_{name}"
        if k not in st.session_state:
            st.session_state[k] = value
        return k

    def none_label(v) -> str:
        return v or t("— none —")

    def measure_changed(previous: str, agg: str) -> None:
        st.session_state[f"{pre}_agg"] = calc.natural_agg(df, st.session_state[f"{pre}_m"], agg, previous)

    def control(box, label: str, topic: str) -> dict:
        helped_label(box, label, topic, key)
        return {"label": label, "label_visibility": "collapsed"}

    with st.expander(t("🎛️ Analysis settings & filters"), expanded=False):
        c1, c2, c3 = st.columns(3)
        measure = c1.selectbox(**control(c1, t("Measure"), "measure"), options=roles.measures,
                               key=seeded("m", view.measure), on_change=measure_changed, args=(view.measure, view.agg),
                               format_func=lambda m: f"🧮 {m}" if m in roles.calculated else m)
        date_col = c2.selectbox(**control(c2, t("Date"), "date"), options=roles.dates or [None],
                                key=seeded("d", view.date_col), format_func=none_label)
        dimension = c3.selectbox(**control(c3, t("Break down by"), "dimension"), options=roles.dimensions or [None],
                                 key=seeded("dim", view.dimension), format_func=none_label)
        c4, c5, f1 = st.columns(3)
        agg = c4.selectbox(**control(c4, t("Aggregation"), "agg"), options=list(an.AGG_LABELS),
                           key=seeded("agg", view.agg), format_func=lambda a: t(an.AGG_LABELS[a]))
        freq = c5.selectbox(**control(c5, t("Granularity"), "freq"), options=list(an.FREQ_LABELS),
                            key=seeded("f", view.freq), format_func=lambda f: t(an.FREQ_LABELS[f]),
                            disabled=date_col is None)
        date_from, date_to = (view.date_from, view.date_to) if date_col == view.date_col else (None, None)
        if date_col and df[date_col].notna().any():
            lo, hi = df[date_col].min().date(), df[date_col].max().date()
            start = min(max(date_from or lo, lo), hi)
            end = max(min(date_to or hi, hi), start)
            picked = f1.date_input(**control(f1, t("Period"), "period"), min_value=lo, max_value=hi,
                                   key=seeded(f"range_{date_col}", (start, end)))
            if isinstance(picked, (list, tuple)) and len(picked) == 2:
                date_from = picked[0] if picked[0] > lo else None
                date_to = picked[1] if picked[1] < hi else None
        options = filterable_columns(df, roles)
        initial = list(view.filters) or ([dimension] if dimension in options else [])
        box = st.container()
        filter_cols = box.multiselect(**control(box, t("Filter on"), "filter"), options=options,
                                      key=seeded("cols", initial), placeholder=t("Choose one or more columns"))
        filters = {}
        slots = st.columns(2)
        for i, col in enumerate(filter_cols):
            values = sorted(df[col].dropna().astype(str).unique().tolist())
            start_values = [v for v in view.filters.get(col, []) if v in values]
            chosen = slots[i % 2].multiselect(str(col), values, placeholder=t("All {col} values", col=col),
                                              key=seeded(f"flt_{col}", start_values))
            if chosen:
                filters[col] = chosen
        conditions = view.conditions
        cond_key = f"{pre}_cond"
        if conditions or cond_key in st.session_state:
            labels = {condition_label(c): c for c in conditions}
            kept = st.multiselect(t("Number conditions"), list(labels), key=seeded("cond", list(labels)),
                                  help=t("Remove one to cancel it."))
            conditions = [labels[k] for k in kept if k in labels]
        view = View(measure, date_col, dimension, agg, freq, date_from, date_to, filters, conditions, view.top_n)
        with st.container(horizontal=True, key=f"tools_{key}"):
            with st.popover(t("🧮 Profit of a purchase"), width="content"):
                _purchase_simulator(df, roles, key)
            with st.popover(t("➕ New calculation"), width="content"):
                _new_calculation(df, view, ds_id, pre)
            with st.popover(t("➕ Number condition"), width="content"):
                _new_condition(df, view, ds_id, pre)
            if key != "rep" and groq_key():         # the AI panel is next to the dashboard and the insights
                st.button(t("🎓 Teach me to use the filters"), key=f"{key}_teach", on_click=ask_ai,
                          args=(t("Teach me how to filter the dashboard"),))

    st.session_state["views"][ds_id] = view
    data = apply_view(df, view)

    if view.is_filtered:
        c1, c2 = st.columns([4, 1.3], vertical_alignment="center")
        c1.html(f"<b>{t('Active filters')}</b>&nbsp; " + chips([(label, "info") for label in filter_labels(view)]))
        cleared = View(measure, date_col, dimension, agg, freq, top_n=view.top_n)
        c2.button(t("✖ Clear filters"), key=f"{pre}_clear", width="stretch", on_click=bump_view, args=(ds_id, cleared))
    if not data.empty:
        notes = explain.warnings(view, data)
        what = t("**{agg} of {measure}**", agg=t(an.AGG_LABELS[agg]), measure=explain.md(measure))
        label = f"{t('💬 What you see')} · {what}" + (f" · ⚠️ {len(notes)}" if notes else "")
        with st.container(key=f"explain_{key}"), foldable(label, "explain"):
            st.markdown(explain.paragraph(view, data, len(df)))
            for w in notes:
                st.markdown(f"⚠️ {w}")
    return AnalysisConfig(measure, date_col, dimension, agg, freq, data, roles)


def foldable(label: str, name: str):
    """Text that the user shows or hides with a click. Closed at first; the choice is kept on every page."""
    key, memory = f"fold_{name}", f"fold_{name}_open"

    def remember() -> None:
        st.session_state[memory] = st.session_state[key]

    if key not in st.session_state:
        st.session_state[key] = st.session_state.get(memory, False)
    return st.expander(label, key=key, on_change=remember)


def ask_ai(question: str) -> None:
    """Open the AI panel with this question."""
    st.session_state.update(ai_open=True, ai_pending=question, menu_folded=True)


@st.cache_data(show_spinner=False, max_entries=300)
def _check_query(sql: str, version: str) -> pd.DataFrame:
    return get_db().query(sql, readonly=True, max_rows=1_000_000)


def verify_view(info: DatasetInfo, view: View, data: pd.DataFrame, ranking, trend) -> explain.Check:
    """Ask the database for the same figures as the charts (see explain.verify)."""
    version = f"{info.dataset_id}-{info.imported_at}"
    return explain.verify(lambda sql: _check_query(sql, version), get_db().dialect, info.table_name, view, data,
                          ranking, trend)


def chart_note(text: str, ok: bool | None) -> None:
    """Meaning of a chart, and the result of the verification of its figures."""
    badge = {True: t("✅ Figures checked with the database."), None: t("ℹ️ Figures not checked with the database."),
             False: t("❌ These figures are different from the database. Reload the page, or import the file again.")}[ok]
    (st.error if ok is False else st.caption)(f"{text} {badge}")


def forget_datasets(ids: list[int]) -> None:
    """Remove everything the session remembers about deleted datasets."""
    ss, gone = st.session_state, set(ids)
    if ss.get("active_dataset_id") in gone:
        ss.pop("active_dataset_id")
    ss["views"] = {k: v for k, v in ss.get("views", {}).items() if k not in gone}
    ss["saved_sheets"] = {k: v for k, v in ss.get("saved_sheets", {}).items() if v[0] not in gone}
    ss["chat_history"] = [t for t in ss.get("chat_history", []) if t.get("ds") not in gone]
    for k in ("just_saved", "last_summary", "last_report"):
        ss.pop(k, None)
    ss["done_steps"] = {k: v for k, v in ss.get("done_steps", {}).items() if k not in gone}
    clear_data_cache()


def page_header(title: str, subtitle: str) -> None:  # kept for backward compatibility
    hero(title, subtitle)
