"""Assistant pipeline tests with a scripted fake LLM (no network, no API key needed)."""
import json

from smartbi.ai_assistant import SmartBIAssistant


class ScriptedAssistant(SmartBIAssistant):
    def __init__(self, db, replies):
        super().__init__(db, api_key="test", model="fake")
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, temperature=0.0, json_mode=False, max_tokens=1200):
        self.calls.append(messages)
        return self.replies.pop(0)


def _q(db, dialect_sql_access, dialect_sql_sqlite):
    return dialect_sql_access if db.dialect == "access" else dialect_sql_sqlite


def test_question_to_answer(db, pfe_long):
    info = db.register_dataset(pfe_long, "PFE", None, None, None)
    sql = _q(db,
             "SELECT TOP 1 [Product], Sum([Units_Sold]) AS [Total] FROM [ds_pfe] WHERE Month([Period]) = 3 "
             "GROUP BY [Product] ORDER BY Sum([Units_Sold]) DESC",
             "SELECT Product, SUM(Units_Sold) AS Total FROM ds_pfe WHERE strftime('%m', Period) = '03' "
             "GROUP BY Product ORDER BY Total DESC LIMIT 1")
    bot = ScriptedAssistant(db, [json.dumps({"type": "sql", "sql": sql, "chart": {"type": "none"}}),
                                 "The Mouse was the best-selling product in March, with 300 units sold."])
    ans = bot.ask("Which product had the highest sales in March?", [info])
    assert ans.data.iloc[0, 0] == "Mouse" and ans.data.iloc[0, 1] == 300
    assert "Mouse" in ans.text
    # the schema given to the model lists the real product names
    assert "'Mouse'" in bot.calls[0][0]["content"]


def test_unsafe_query_is_retried_then_fixed(db, pfe_long):
    info = db.register_dataset(pfe_long, "PFE", None, None, None)
    bot = ScriptedAssistant(db, [
        json.dumps({"type": "sql", "sql": "DELETE FROM ds_pfe"}),
        json.dumps({"type": "sql", "sql": "SELECT COUNT(*) AS n FROM ds_pfe"}),
        "There are 12 rows.",
    ])
    ans = bot.ask("delete everything", [info])
    assert ans.attempts[0]["ok"] is False and "SELECT" in ans.attempts[0]["error"]
    assert ans.data.iloc[0, 0] == 12
    assert len(db.read_table(info.table_name)) == 12   # nothing was deleted


def test_database_error_feedback_loop(db, pfe_long):
    info = db.register_dataset(pfe_long, "PFE", None, None, None)
    bot = ScriptedAssistant(db, [
        json.dumps({"type": "sql", "sql": "SELECT [NoSuchColumn] FROM ds_pfe"}),
        json.dumps({"type": "sql", "sql": "SELECT SUM(Units_Sold) AS total FROM ds_pfe"}),
        "Total is 1,580 units.",
    ])
    ans = bot.ask("total units?", [info])
    assert ans.data.iloc[0, 0] == 1580
    assert "database returned an error" in bot.calls[1][-1]["content"]


def test_non_data_answer(db, pfe_long):
    info = db.register_dataset(pfe_long, "PFE", None, None, None)
    bot = ScriptedAssistant(db, [json.dumps({"type": "answer", "answer": "Hello! Ask me about your sales."})])
    ans = bot.ask("hi", [info])
    assert ans.sql is None and "Hello" in ans.text


def test_question_about_the_view_must_use_its_filters(db, pfe_long):
    info = db.register_dataset(pfe_long, "PFE", None, None, None)
    where = "[Product] IN ('Mouse')"
    bot = ScriptedAssistant(db, [
        json.dumps({"type": "sql", "sql": "SELECT COUNT(*) AS n FROM ds_pfe"}),
        json.dumps({"type": "sql", "sql": "SELECT COUNT(*) AS n FROM ds_pfe WHERE Product in ('Mouse')"}),
        "There are 3 rows.",
    ])
    ans = bot.ask("how many rows here?", [info], where=where)
    assert ans.attempts[0]["ok"] is False and ans.attempts[1]["ok"] is True
    assert ans.data.iloc[0, 0] == int((pfe_long["Product"] == "Mouse").sum())


def test_language_follows_the_question_not_the_column_names():
    from smartbi.ai_assistant import question_language

    assert question_language("what is the total chiffre d'affaires in this view?") == "English"
    assert question_language("what is this excel talk about") == "English"
    assert question_language("c'est quoi la colonne Marge et combien de villes il y a ?") == "French"
    assert question_language("ما هو مجموع المبيعات؟") == "Arabic"


def test_backup_model_is_used_when_the_daily_quota_is_finished(db, monkeypatch):
    from types import SimpleNamespace as NS

    from smartbi import ai_assistant as ai

    class Limit(Exception):
        status_code = 429

    used = []

    def create(model, **kwargs):
        used.append(model)
        if model == "main":
            raise Limit("Limit reached on requests per day (RPD)")
        return NS(choices=[NS(message=NS(content="ok"))])

    monkeypatch.setattr(ai, "_EXHAUSTED", {})
    monkeypatch.setattr(ai.config, "GROQ_FALLBACK_MODELS", ["backup"])
    bot = SmartBIAssistant(db, api_key="x", model="main")
    bot._client = NS(chat=NS(completions=NS(create=create)))
    assert bot.chat([]) == "ok" and bot.used_model == "backup"
    assert bot.chat([]) == "ok" and used == ["main", "backup", "backup"]     # the finished model is not asked again


def test_a_refusal_is_challenged_once_and_the_assumption_reaches_the_answer(db):
    import pandas as pd

    stock = pd.DataFrame({"Item": ["a", "b"], "Quantite_en_stock": [2, 3], "Marge_unitaire": [10.0, 5.0]})
    info = db.register_dataset(stock, "Stock", None, None, None)
    db.register_dataset(pd.DataFrame({"Sold": [1]}), "Ventes", None, None, None)
    bot = ScriptedAssistant(db, [
        json.dumps({"type": "answer", "answer": "The file has no sales."}),
        json.dumps({"type": "sql", "sql": "SELECT Sum([Marge_unitaire] * [Quantite_en_stock]) AS profit FROM [ds_stock]",
                    "note": "Profit if all the stock is sold."}),
        "You would earn 35 if all the stock is sold."])
    ans = bot.ask("how much i earn for all the selled product", [info], direct=True,
                  calculations={"Potential profit": "[Marge_unitaire] * [Quantite_en_stock]"})
    assert ans.data.iloc[0, 0] == 35
    system = bot.calls[0][0]["content"]
    assert "Potential profit = [Marge_unitaire]" in system and "'Ventes': Sold" in system
    assert "ASSUMPTION: Profit if all the stock is sold." in bot.calls[2][1]["content"]
    assert "ONE short sentence" in bot.calls[2][0]["content"]


def test_no_verified_label_on_a_text_without_figures(monkeypatch):
    from types import SimpleNamespace as NS

    from smartbi import ai_panel

    turns = []
    monkeypatch.setattr(ai_panel, "_facts", lambda *a: {})
    monkeypatch.setattr(ai_panel, "_add", lambda role, text, **kw: turns.append(kw))
    info = NS(dataset_id=1, imported_at=None)
    for text in ("The file does not say.", "There are 12 rows."):
        monkeypatch.setattr(ai_panel.sheet_describe, "answer_about", lambda *a, text=text: (text, True))
        ai_panel._answer_about(None, "?", info, [])
    assert turns[0]["scope"] == "" and turns[1]["scope"]


def test_lessons_are_recognised_without_the_ai():
    from smartbi.ai_assistant import wants_lesson

    for text in ("teach me how to show only InfoPlus", "how can i filter by date", "comment je peux ajouter un calcul ?",
                 "apprends-moi à filtrer", "Wie kann ich nach Datum filtern?", "علمني كيف أصفي"):
        assert wants_lesson(text), text
    for text in ("how much do i earn", "combien je gagne", "how can i earn more money", "comment vont les ventes ?",
                 "show only Tunis", "كم أربح"):
        assert not wants_lesson(text), text


def test_stock_figures_always_carry_the_warning():
    import pandas as pd

    from smartbi.ai_panel import _stock_warning

    stock = pd.DataFrame({"Quantite_en_stock": [2], "Marge_unitaire": [10.0], "Prix_de_vente": [30.0]})
    assert "already made" in _stock_warning(stock, "SELECT Sum([Marge_unitaire]*[Quantite_en_stock]) FROM [t]")
    assert "sales" in _stock_warning(stock, "SELECT Sum([Prix_de_vente]*[Quantite_en_stock]) FROM [t]")
    assert _stock_warning(stock, "SELECT Sum([Quantite_en_stock]) FROM [t]") == ""


def test_the_named_column_is_really_computed(db):
    import pandas as pd

    from smartbi.ai_assistant import named_aggregate

    columns = ["Marge_unitaire_TND", "Marge", "Quantite_en_stock"]
    assert named_aggregate("the sum of marge unitaire of the selled item", columns) == ("Sum", "Marge_unitaire_TND")
    assert named_aggregate("la moyenne de la quantité en stock", columns) == ("Avg", "Quantite_en_stock")
    assert named_aggregate("how much do I earn", columns) is None
    info = db.register_dataset(pd.DataFrame({"Quantite": [2, 3], "Marge_unitaire": [10.0, 5.0]}), "S", None, None, None)
    bot = ScriptedAssistant(db, [
        json.dumps({"type": "sql", "sql": "SELECT Sum([Marge_unitaire]*[Quantite]) AS t FROM [ds_s]"}),
        json.dumps({"type": "sql", "sql": "SELECT Sum([Marge_unitaire]) AS s, Sum([Marge_unitaire]*[Quantite]) AS t FROM [ds_s]"}),
        "15"])
    ans = bot.ask("the sum of marge unitaire of the selled item", [info])
    assert ans.attempts[0]["ok"] is False and ans.data.iloc[0].tolist() == [15, 35]


def test_a_figure_is_answered_instead_of_asking_back(db, pfe_long):
    from smartbi.analysis import detect_roles

    info = db.register_dataset(pfe_long, "PFE", None, None, None)
    roles = detect_roles(pfe_long)
    for text, reply, expected in (("how much do i earn by product", "dashboard", "question"),
                                  ("the sum of units sold of the selled item", "clarify", "question"),
                                  ("show only Mouse", "dashboard", "dashboard")):
        bot = ScriptedAssistant(db, [json.dumps({"type": reply, "actions": {}, "question": "Which?"})])
        assert bot.interpret(text, info, roles, "view")["type"] == expected, text
