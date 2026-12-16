"""SmartBI – AI-Powered Business Intelligence and Automated Reporting Assistant.

Run with:  streamlit run app.py      (or: python main.py, or double-click run_smartbi.bat)
"""
import logging
from pathlib import Path

import streamlit as st
from streamlit.runtime.scriptrunner_utils.exceptions import StopException

from smartbi import ai_panel, config
from smartbi.i18n import t
from smartbi.ui import active_dataset, inject_css, is_dark, list_datasets, render_sidebar, show_delete_result

config.setup_logging()
log = logging.getLogger("smartbi.app")
ASSETS = Path(__file__).parent / "assets"

pages = [
    st.Page("views/home.py", title=t("Home"), icon=":material/home:", default=True),
    st.Page("views/import_clean.py", title=t("Import"), icon=":material/upload_file:"),
    st.Page("views/dashboard.py", title=t("Dashboard"), icon=":material/monitoring:"),
    st.Page("views/insights.py", title=t("Insights"), icon=":material/lightbulb:"),
    st.Page("views/assistant.py", title=t("AI Assistant"), icon=":material/smart_toy:"),
    st.Page("views/reports.py", title=t("Reports"), icon=":material/description:"),
    st.Page("views/database_view.py", title=t("Data"), icon=":material/database:"),
    st.Page("views/settings.py", title=t("Settings"), icon=":material/settings:"),
]
PAGE_KEYS = ["home", "import", "dashboard", "insights", "assistant", "reports", "data", "settings"]

nav = st.navigation(pages, position="top")
page_key = next((k for k, page in zip(PAGE_KEYS, pages) if page.url_path == nav.url_path), "home")
with_panel = page_key in ("dashboard", "insights")      # pages with the AI panel on the right
if with_panel:
    st.session_state["last_analysis_page"] = page_key
# opening the AI panel folds the left menu to gain space; the arrow at the top left opens it again
st.set_page_config(page_title="SmartBI", page_icon=str(ASSETS / "icon.svg"), layout="wide",
                   initial_sidebar_state="collapsed" if with_panel and st.session_state.get("menu_folded") else "expanded")
st.logo(str(ASSETS / ("logo-dark.svg" if is_dark() else "logo.svg")), icon_image=str(ASSETS / "icon.svg"), size="large")
inject_css()
if page_key in ("dashboard", "insights", "reports", "data") and active_dataset() is None:
    latest = list_datasets()[:1]          # these pages need a dataset: start with the latest one
    if latest:
        st.session_state["active_dataset_id"] = latest[0].dataset_id
render_sidebar()
show_delete_result()
try:
    nav.run()
except StopException:     # st.stop() in a page ends the page, not the AI panel
    pass
except Exception as exc:  # last-resort handler: log the details, show a friendly message
    if type(exc).__module__.startswith("streamlit"):   # st.stop / st.rerun / switch_page control flow
        raise
    log.exception("Unhandled error on page %s", page_key)
    st.error(t("### Something went wrong\nThe action could not be completed. The error has been recorded in "
               "`logs/smartbi.log`. Please try again, or contact your administrator if it persists."), icon="⚠️")
if with_panel:
    ai_panel.render()
