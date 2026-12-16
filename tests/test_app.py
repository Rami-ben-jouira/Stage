"""Headless smoke test of every Streamlit page (uses a temporary SQLite database)."""
import pytest
from streamlit.testing.v1 import AppTest

PAGES = ["home", "import_clean", "database_view", "dashboard", "insights", "reports", "settings"]


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    import streamlit as st

    from fixtures import sample_data
    from smartbi import config, etl
    from smartbi.database import SQLiteDatabase

    st.cache_resource.clear()
    st.cache_data.clear()
    monkeypatch.setattr(config, "DB_BACKEND", "sqlite")
    monkeypatch.setattr(config, "SQLITE_DB_PATH", tmp_path / "app.sqlite")
    monkeypatch.setattr(config, "GROQ_API_KEY", "")
    monkeypatch.setattr(config, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(config, "MANAGER_EMAIL", "boss@example.com")
    monkeypatch.setattr(config, "SMTP_PASSWORD", "")
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    db = SQLiteDatabase(tmp_path / "app.sqlite")
    db.init_schema()
    sales = sample_data.make_sales()
    cleaned, log = etl.clean(sales)
    db.register_dataset(cleaned, "Sales", "demo.xlsx", "Sales", 90.0, log_entries=log)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_without_error(page):
    at = AppTest.from_file(f"../views/{page}.py", default_timeout=60)
    at.run()
    assert not at.exception, at.exception


class FakeAssistant:
    """Replaces Groq: the plan is decided by the message."""
    def interpret(self, message, info, roles, view_text, history):
        if "Nowhere" in message:
            return {"type": "dashboard", "actions": {"filters": {"Region": ["Nowhere"]}}}
        return {"type": "dashboard", "actions": {"filters": {"Region": [message.split()[-1]]}, "freq": "Q"}}


def _button(at, key_prefix):
    return next(b for b in at.button if b.key and b.key.startswith(key_prefix))


def _app_with_panel(monkeypatch):
    from smartbi import ai_panel, config

    monkeypatch.setattr(config, "GROQ_API_KEY", "test")
    monkeypatch.setattr("smartbi.ui._models", lambda key: [])
    monkeypatch.setattr(ai_panel, "get_assistant", lambda: FakeAssistant())
    at = AppTest.from_file("../app.py", default_timeout=90)
    at.switch_page("views/assistant.py").run()
    assert not at.exception, at.exception
    return at


def test_ai_panel_asks_before_changing_the_dashboard(monkeypatch):
    from smartbi.ui import get_db

    at = _app_with_panel(monkeypatch)
    assert at.session_state["ai_open"] and at.metric                # dashboard still there, panel open
    info = get_db().list_datasets()[0]
    region = get_db().read_table(info.table_name, info.dataset_id)["Region"].mode()[0]
    at.chat_input[0].set_value(f"show only {region}").run()
    assert not at.exception, at.exception
    view = lambda: at.session_state["views"][info.dataset_id]  # noqa: E731
    assert view().filters == {}                                     # waiting for the confirmation
    _button(at, "ai_ok_").click().run()
    assert view().filters == {"Region": [region]} and view().freq == "Q"
    records = next(m for m in at.metric if m.label == "Records").value
    assert int(records.replace(",", "")) < info.row_count           # the dashboard itself is filtered
    at.switch_page("views/insights.py").run()
    assert not at.exception and view().filters == {"Region": [region]}   # shared with the Insights page
    _button(at, "ai_undo_").click().run()
    assert view().filters == {}


def test_ai_panel_rejects_unknown_values(monkeypatch):
    at = _app_with_panel(monkeypatch)
    at.chat_input[0].set_value("show only Nowhere").run()
    assert "does not exist" in at.session_state["chat_history"][-1]["content"]
    assert not any(b.key and b.key.startswith("ai_ok_") for b in at.button)


def test_delete_everything_needs_the_typed_word():
    from smartbi.ui import get_db

    at = AppTest.from_file("../views/database_view.py", default_timeout=60).run()
    _button(at, "open_delete_all").click().run()
    assert _button(at, "do_delete_all").disabled
    at.text_input(key="delete_word").set_value("delete").run()
    _button(at, "do_delete_all").click().run()
    assert not at.exception, at.exception
    assert get_db().list_datasets() == []


def test_home_shows_progress_only_after_a_dataset_is_chosen():
    at = AppTest.from_file("../app.py", default_timeout=90).run()
    progress = lambda: any('class="sbi-steps"' in h.proto.body for h in at.get("html"))  # noqa: E731
    assert not at.exception and not progress()
    box = at.selectbox(key="side_dataset")
    assert box.value is None
    box.select_index(0).run()
    assert not at.exception, at.exception
    assert progress()


def test_delete_from_home_and_sidebar():
    from smartbi.ui import get_db

    at = AppTest.from_file("../app.py", default_timeout=90).run()
    _button(at, "dsx_").click().run()
    assert len(get_db().list_datasets()) == 1            # still there: the confirmation is open
    _button(at, "do_delete_one").click().run()
    assert not at.exception, at.exception
    assert get_db().list_datasets() == []


def test_panel_is_reduced_and_keeps_the_conversation(monkeypatch):
    at = _app_with_panel(monkeypatch)
    at.chat_input[0].set_value("show only Nowhere").run()
    n = len(at.session_state["chat_history"])
    _button(at, "ai_reduce").click().run()
    assert not at.session_state["ai_open"] and len(at.session_state["chat_history"]) == n
    _button(at, "ai_open_btn").click().run()
    assert at.session_state["ai_open"] and not at.exception


def test_reply_without_a_query_is_rebuilt_from_the_facts(monkeypatch):
    from smartbi import ai_panel
    from smartbi.ai_assistant import AssistantAnswer

    class Bot:
        def interpret(self, *a):
            return {"type": "question"}

        def ask(self, *a, **k):
            return AssistantAnswer("I haven't cleaned anything.")

        def about_draft(self, *a):
            return "Verified text."

    at = _app_with_panel(monkeypatch)
    monkeypatch.setattr(ai_panel, "get_assistant", lambda: Bot())
    at.chat_input[0].set_value("what did you clean?").run()
    assert at.session_state["chat_history"][-1]["content"] == "Verified text."


def test_generated_report_is_offered_for_download():
    at = AppTest.from_file("../app.py", default_timeout=120)
    at.switch_page("views/reports.py").run()
    next(b for b in at.button if "Generate the report" in b.label).click().run()
    assert not at.exception, at.exception
    rep = at.session_state["last_report"]
    assert rep["pdf"].startswith(b"%PDF") and rep["xlsx"][:2] == b"PK"
    assert len(at.get("download_button")) == 2


@pytest.mark.parametrize("code", ["fr", "de", "ar"])
@pytest.mark.parametrize("page", PAGES)
def test_page_renders_in_each_language(page, code):
    from smartbi import settings

    settings.save(language=code)
    at = AppTest.from_file("../app.py", default_timeout=90)
    at.switch_page(f"views/{page}.py").run()
    assert not at.exception and not at.error, (at.exception, at.error)


def test_language_is_changed_on_the_settings_page():
    from smartbi import settings

    at = AppTest.from_file("../app.py", default_timeout=90)
    at.switch_page("views/settings.py").run()
    assert not at.exception, at.exception
    at.button_group(key="set_language").set_value("fr").run()
    assert settings.get("language") == "fr" and not at.exception
    assert any("Langue de l" in h.proto.body for h in at.get("html"))


def test_alert_is_created_changed_and_deleted():
    from smartbi import alerts

    at = AppTest.from_file("../app.py", default_timeout=90)
    at.switch_page("views/settings.py").run()
    _button(at, "add_rule").click().run()
    assert not at.exception, at.exception
    rule = alerts.rules()[0]
    at.number_input(key=f"th_{rule.id}").set_value(1_000_000.0).run()
    assert alerts.rules()[0].threshold == 1_000_000
    _button(at, "check_now").click().run()
    assert any("not set up yet" in w.value for w in at.warning) and not at.exception
    _button(at, f"rm_{rule.id}").click().run()
    assert alerts.rules() == []


def test_report_is_sent_by_email(monkeypatch):
    from smartbi import mailer

    sent = []
    monkeypatch.setattr(mailer, "is_configured", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, body, table=None, attachments=(): sent.append(
        (to, subject, body, [a.name.split(".")[-1] for a in attachments])) or [])
    at = AppTest.from_file("../app.py", default_timeout=120)
    at.switch_page("views/reports.py").run()
    next(b for b in at.button if "Generate the report" in b.label).click().run()
    next(b for b in at.button if "Send the report" in b.label).click().run()
    assert not at.exception, at.exception
    to, subject, body, files = sent[0]
    assert to == ["boss@example.com"] and "Sales" in subject and subject in body and files == ["pdf", "xlsx"]
    assert len(at.get("download_button")) == 2                     # the downloads stay available


def _stock_app(monkeypatch=None, assistant=None):
    import pandas as pd

    from smartbi.ui import get_db

    get_db().delete_all()
    get_db().register_dataset(pd.DataFrame({
        "Designation": ["Mouse", "RAM", "Screen"], "Fournisseur": ["A", "A", "B"],
        "Date_d_achat": pd.to_datetime(["2025-01-05", "2025-02-05", "2025-04-05"]),
        "Quantite_en_stock": [10, 5, 2], "Prix_d_achat": [20.0, 60.0, 400.0], "Prix_de_vente": [30.0, 90.0, 590.0],
        "Marge_unitaire": [10.0, 30.0, 190.0]}), "Stock", None, None, None)
    if assistant:
        from smartbi import ai_panel, config

        monkeypatch.setattr(config, "GROQ_API_KEY", "test")
        monkeypatch.setattr("smartbi.ui._models", lambda key: [])
        monkeypatch.setattr(ai_panel, "get_assistant", lambda: assistant)
    at = AppTest.from_file("../app.py", default_timeout=90)
    at.switch_page("views/assistant.py" if assistant else "views/dashboard.py").run()
    assert not at.exception, at.exception
    return at


def _texts(at):
    return " ".join(m.value for m in at.markdown) + " ".join(c.value for c in at.caption)


def test_profit_is_in_the_measures_and_explained():
    at = _stock_app()
    measure = next(b for b in at.selectbox if b.label == "Measure")
    measure.set_value("Potential profit").run()
    assert not at.exception, at.exception
    assert next(m for m in at.metric if m.label == "Total Potential profit").value == "630"                              # 10x10 + 5x30 + 2x190
    text = _texts(at)
    assert "if all the quantity in stock were sold" in text and "is a purchase date" in text
    assert text.count("✅ Figures checked with the database.") == 2 and "❌" not in text
    assert next(m for m in at.metric if m.label == "You pay").value == "200"        # 10 x Mouse at 20
    assert next(m for m in at.metric if m.label == "Your profit").value == "100"


def test_own_calculation_is_created_and_deleted():
    at = _stock_app()
    at.text_input[[w.label for w in at.text_input].index("Name")].set_value("Half value")
    box = lambda suffix: next(b for b in at.selectbox if b.key.endswith(suffix))  # noqa: E731
    box("_calc_a").set_value("Prix_d_achat")
    box("_calc_op").set_value("/")
    box("_calc_b").set_value("Quantite_en_stock").run()
    next(b for b in at.button if b.key and b.key.endswith("_calc_create")).click().run()
    assert not at.exception, at.exception
    assert next(b for b in at.selectbox if b.label == "Measure").value == "Half value"
    assert "❌" not in _texts(at) and "✅" in _texts(at)
    next(b for b in at.button if b.key and "_calc_del_" in b.key).click().run()
    assert not at.exception and next(b for b in at.selectbox if b.label == "Measure").value != "Half value"


class Teacher:
    def interpret(self, *args):
        return {"type": "teach", "actions": {"filters": {"Designation": ["mouse"]}, "calculation": {
            "name": "Value", "steps": ["Prix_de_vente", "-", "Prix_d_achat", "*", "Quantite_en_stock"]}}}


def test_panel_teaches_the_steps_then_does_it(monkeypatch):
    from smartbi import calc

    at = _stock_app(monkeypatch, Teacher())
    at.chat_input[0].set_value("teach me how to see the value of the mouse").run()
    assert not at.exception, at.exception
    text = at.session_state["chat_history"][-1]["content"]
    assert "1. Open" in text and "Designation" in text and "(Prix_de_vente − Prix_d_achat) × Quantite_en_stock" in text
    assert calc.custom("ds_stock") == []                            # nothing is created before the confirmation
    _button(at, "ai_ok_").click().run()
    assert not at.exception, at.exception
    assert next(m for m in at.metric if m.label == "Total Value").value == "100"
    _button(at, "ai_undo_").click().run()
    assert not at.exception, at.exception
    assert calc.custom("ds_stock") == []


def test_general_lesson_needs_no_ai(monkeypatch):
    at = _stock_app(monkeypatch, object())
    _button(at, "dash_teach").click().run()
    assert not at.exception, at.exception
    assert "How to use the filters" in at.session_state["chat_history"][-1]["content"]


def test_explanation_is_hidden_first_and_the_choice_is_kept():
    at = _stock_app()
    assert at.session_state["fold_explain"] is False
    at.session_state["fold_explain_open"] = True         # what a click on the title remembers
    at.switch_page("views/settings.py").run()
    at.switch_page("views/insights.py").run()
    assert not at.exception and at.session_state["fold_explain"] is True
