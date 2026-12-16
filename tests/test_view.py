"""AI dashboard actions are checked against the data before they are proposed."""
import datetime as dt

import pandas as pd
import pytest

from smartbi.view import apply_view, default_view, propose, where_clause


@pytest.fixture
def df():
    return pd.DataFrame({
        "Date": pd.to_datetime(["2025-01-10", "2025-02-10", "2025-03-05", "2025-03-31 18:00", "2025-04-01"], format="mixed"),
        "Ville": ["Tunis", "Sfax", "Béja", "Tunis", None],
        "Canal": ["Web", "Web", "Shop", "Shop", "Web"],
        "Montant": [10.0, 20.0, 30.0, 40.0, 50.0],
        "Cout": [1.5, 2.0, 3.0, 4.0, 5.0],
    })


def test_filter_matches_despite_case_and_accents(df):
    view = default_view(df)
    p = propose(df, view, {"filters": {"ville": ["beja", "TUNIS"]}})
    assert not p.problems and p.view.filters == {"Ville": ["Béja", "Tunis"]} and p.rows == 3
    assert view.filters == {}                         # nothing is applied by propose()


def test_unknown_value_is_reported_with_a_usable_correction(df):
    p = propose(df, default_view(df), {"filters": {"Ville": ["Tuniss"]}})
    label, actions = p.problems[0].options[0]
    assert label == "Tunis"
    fixed = propose(df, default_view(df), actions)
    assert not fixed.problems and fixed.view.filters == {"Ville": ["Tunis"]}


def test_period_is_inclusive_and_out_of_range_is_refused(df):
    p = propose(df, default_view(df), {"date_from": "2025-03-01", "date_to": "2025-03-31"})
    assert p.rows == 2 and p.view.date_to == dt.date(2025, 3, 31)
    assert propose(df, default_view(df), {"date_from": "2030-01-01"}).problems
    assert propose(df, default_view(df), {"date_from": "not a date"}).problems
    assert propose(df, default_view(df), {"date_from": "2025-03-31", "date_to": "2025-03-01"}).problems


def test_combined_filters_exclude_conditions_and_clear(df):
    v = propose(df, default_view(df), {"exclude": {"Canal": "Web"}, "conditions": [
        {"column": "montant", "op": ">", "value": 30}]}).view
    assert apply_view(df, v)["Montant"].tolist() == [40.0]
    cleared = propose(df, v, {"clear_filters": True, "filters": {"Canal": ["Web"]}})
    assert cleared.rows == 3 and cleared.view.conditions == []


def test_empty_result_and_unknown_names_are_not_applied(df):
    assert propose(df, default_view(df), {"filters": {"Ville": ["Sfax"], "Canal": ["Shop"]}}).problems
    assert propose(df, default_view(df), {"measure": "Salary"}).problems
    assert propose(df, default_view(df), {"conditions": [{"column": "Montant", "op": "; DROP", "value": 1}]}).problems


def test_no_change_gives_empty_proposal(df):
    view = default_view(df)
    p = propose(df, view, {"measure": view.measure})
    assert not p.changes and not p.problems


def test_same_period_is_not_listed_as_a_change(df):
    actions = {"date_from": "2025-01-01", "date_to": "2025-03-31"}
    applied = propose(df, default_view(df), actions).view
    assert propose(df, applied, actions).changes == []


def test_unapplied_proposals_never_reach_data_questions():
    from smartbi.ai_panel import _for_questions

    qa = [{"role": "user", "content": "total?"}, {"role": "assistant", "content": "100"}]
    command = [{"role": "user", "content": "only Tunis"},
               {"role": "assistant", "content": "I will: Ville Tunis", "status": "cancelled"}]
    assert _for_questions(qa + command) == qa


def test_where_clause_selects_the_same_rows_as_the_dashboard(db, df):
    df["Ville"] = df["Ville"].replace("Sfax", "L'Ariana")
    info = db.register_dataset(df, "Vue", None, None, None)
    stored = db.read_table(info.table_name, info.dataset_id)
    view = propose(stored, default_view(stored), {
        "date_from": "2025-02-01", "date_to": "2025-03-31", "filters": {"Ville": ["Tunis", "L'Ariana"]},
        "conditions": [{"column": "Montant", "op": ">=", "value": 20}]}).view
    sql = f"SELECT [Montant] FROM [{info.table_name}] WHERE {where_clause(view, db.dialect)}"
    assert sorted(db.query(sql, readonly=True).iloc[:, 0]) == sorted(apply_view(stored, view)["Montant"]) == [20, 40]
