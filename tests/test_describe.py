"""Description of uploaded sheets: structure detection and double verification."""
import io

import pandas as pd

from smartbi import describe, etl


def _read(rows):
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, header=False, index=False)
    return next(iter(etl.read_file(buf.getvalue(), "t.xlsx").values()))


def _facts(raw):
    return describe.sheet_facts(raw, "Feuil1", "ventes.xlsx", ["Feuil1"])


WIDE = [["Ventes 2025", None, None], ["Produit", "Janvier", "Février"], ["Souris", 10, 20], ["Clavier", 5, 7],
        ["Total", 15, 27]]


def test_column_and_row_titles_are_found():
    f = _facts(_read(WIDE))
    assert f["has_column_titles"] and [c["title"] for c in f["columns"]] == ["Produit", "Janvier", "Février"]
    assert f["row_title_column"] == "Produit" and f["row_titles"] == ["Souris", "Clavier"]
    assert f["text_above_table"] == ["Ventes 2025"] and f["data_rows"] == 2 and f["total_rows"] == 1


def test_sheet_without_titles_keeps_its_first_row():
    raw = _read([["Souris", 10, 2.5], ["Clavier", 5, 7.5], ["Écran", 3, 99.0]])
    assert len(raw) == 3 and list(raw.columns) == ["Column_1", "Column_2", "Column_3"]
    assert _facts(raw)["has_column_titles"] is False


def test_year_headers_are_titles():
    raw = _read([["Produit", 2023, 2024, 2025], ["Souris", 10, 20, 30], ["Clavier", 5, 7, 9]])
    assert list(raw.columns) == ["Produit", "2023", "2024", "2025"] and len(raw) == 2


def test_list_of_records_has_no_row_titles():
    raw = _read([["Date", "Ville", "Montant"], ["2025-01-01", "Tunis", 10], ["2025-01-02", "Tunis", 12]])
    assert _facts(raw)["row_title_column"] is None


class FakeAI:
    def __init__(self, draft, reviews):
        self.draft, self.reviews, self.errors = draft, list(reviews), []

    def describe_draft(self, facts):
        return self.draft

    def describe_review(self, facts, draft, errors):
        self.errors.append(errors)
        return self.reviews.pop(0)


def _answer(summary, titles=("Produit", "Janvier", "Février")):
    return {"summary": summary, "columns": [{"title": t, "meaning": "x"} for t in titles]}


GOOD = _answer("Monthly sales of 2 products in 2025, one row per product, between 5 and 20 units.")


def test_wrong_number_is_caught_and_corrected():
    bad = _answer("Monthly sales of 350 products in 2025, with one row per product.")
    ai = FakeAI(bad, [GOOD])
    d = describe.describe_sheet(ai, _facts(_read(WIDE)))
    assert d.checked and d.summary == GOOD["summary"]
    assert "350" in ai.errors[0][0]                   # the reviewer is told what is wrong


def test_text_that_never_passes_is_replaced_by_computed_facts():
    bad = _answer("This file lists sales of the products.", titles=("Produit", "Mars"))
    d = describe.describe_sheet(FakeAI(bad, [bad, bad]), _facts(_read(WIDE)))
    assert not d.checked and d.note and list(d.columns) == ["Produit", "Janvier", "Février"]


def test_row_titles_next_to_a_code_column():
    raw = _read([["Code Produit", "Produit", "Catégorie", "Stock", "Prix"], ["P1", "Souris", "IT", 10, 2.5],
                 ["P2", "Clavier", "IT", 5, 7.5]])
    assert _facts(raw)["row_titles"] == ["Souris", "Clavier"]


def test_number_check_accepts_facts_and_refuses_others():
    f = _facts(_read(WIDE))
    assert describe.unsupported_numbers("2 products in 2025, from 5 to 20", f) == []
    assert describe.unsupported_numbers("A total of 12,345 units", f) == [12345]


class AboutAI:
    def __init__(self, draft, reviews):
        self.draft, self.reviews, self.errors = draft, list(reviews), []

    def about_draft(self, question, facts, history):
        return self.draft

    def about_review(self, question, facts, draft, errors):
        self.errors.append(errors)
        return self.reviews.pop(0)


def test_question_about_the_saved_sheet(db, pfe_long):
    info = db.register_dataset(pfe_long, "PFE", "pfe.xlsx", "Ventes", 90.0)
    df = db.read_table(info.table_name, info.dataset_id)
    f = describe.dataset_facts(df, info, db.original_titles(info.dataset_id), db.import_log(info.dataset_id))
    assert f["all_rows_total"]["Units_Sold"] == 1580 and f["data_rows"] == 12
    ai = AboutAI("It has 999 rows.", ["Sales of products: 12 rows, 1,580 units sold."])
    text, verified = describe.answer_about(ai, "what is this excel about?", f)
    assert verified and "1,580" in text and "999" in ai.errors[0][0]
    text, verified = describe.answer_about(AboutAI("777 rows", ["777 rows", "777 rows"]), "?", f)
    assert not verified and "777" not in text and "Units_Sold" in text
