"""Calculated figures, their SQL, the explanation paragraph and the verification with the database."""
import dataclasses

import pandas as pd
import pytest

from smartbi import analysis as an
from smartbi import calc, explain
from smartbi.view import View, apply_view, default_view, propose

STOCK = pd.DataFrame({
    "Reference": ["T1", "T2", "T3", "T4"],
    "Designation": ["Mouse", "RAM", "RAM", "Cable"],
    "Date_d_achat": pd.to_datetime(["2025-01-05", "2025-02-05", "2025-04-05", None]),
    "Quantite_en_stock": [10, 5, 2, 0],
    "Prix_d_origine_TND": [20.0, 60.0, 80.0, 5.0],
    "Prix_de_vente_TND": [30.0, 90.0, 110.0, None],
    "Stock_minimum": [3, 3, 3, 3],
    "Marge": [0.5, 0.5, 0.375, 0.2],
})


def test_stock_list_gives_potential_profit_not_sales():
    b = calc.business_columns(STOCK)
    assert (b.quantity, b.unit_cost, b.sale_price) == ("Quantite_en_stock", "Prix_d_origine_TND", "Prix_de_vente_TND")
    assert b.is_stock and b.margin is None                  # 0.5 is a rate, not an amount
    df = calc.augment(STOCK)
    assert df["Potential profit"].sum() == 100 + 150 + 60
    assert df["Potential revenue"].sum() == 300 + 450 + 220
    roles = an.detect_roles(df)
    assert roles.default_measure not in roles.calculated    # the default view stays on the columns of the file


def test_existing_profit_is_not_added_twice():
    sales = pd.DataFrame({"Quantite": [2, 3], "Prix_Unitaire": [5.0, 4.0], "Chiffre_d_affaires": [10.0, 12.0],
                          "Cout": [6.0, 9.0], "Marge": [4.0, 3.0]})
    assert calc.automatic(sales) == []
    p = calc.purchase(sales, sales.iloc[:1], 10)            # the unit cost comes from cost / quantity
    assert (p.cost, p.revenue, p.profit, p.break_even) == (30, 50, 20, 6)


def test_calculation_is_checked_against_the_real_columns():
    c = calc.check(STOCK, "Taxed [price]", ["prix de vente TND", "x", "1,19"])
    assert c.steps == ("Prix_de_vente_TND", "*", "1,19") and "[" not in c.name
    for name, steps in (("", ["Marge", "*", "2"]), ("Marge", ["Marge", "*", "2"]), ("a", ["Nope", "*", "2"]),
                        ("a", ["Marge", "; DROP", "2"]), ("a", ["1", "*", "2"]), ("a", ["Marge", "*"]), ("a", None)):
        with pytest.raises(calc.CalculationError):
            calc.check(STOCK, name, steps)


def test_prices_and_rates_are_not_additive():
    df = calc.augment(STOCK)
    assert [calc.additive(df, c) for c in ("Quantite_en_stock", "Potential profit")] == [True, True]
    assert [calc.additive(df, c) for c in ("Prix_de_vente_TND", "Marge", "Stock_minimum")] == [False] * 3


@pytest.mark.parametrize("agg", list(an.AGG_LABELS))
@pytest.mark.parametrize("freq", ["M", "Q"])
def test_charts_are_verified_with_the_database(db, agg, freq):
    info = db.register_dataset(STOCK, "Stock", None, None, None)
    df = calc.augment(db.read_table(info.table_name, info.dataset_id), info.table_name)
    ratio = calc.check(df, "Ratio", ["Prix_de_vente_TND", "/", "Quantite_en_stock"])        # one division by zero
    df[ratio.name] = calc.compute(df, ratio.steps)
    df.attrs["calculated"][ratio.name] = ratio
    for measure in ("Potential profit", "Ratio", "Quantite_en_stock"):
        for conditions in ([], [{"column": "Potential profit", "op": ">", "value": 70.0}]):
            view = View(measure, "Date_d_achat", "Designation", agg, freq, conditions=conditions)
            data = apply_view(df, view)
            rank = an.top_n(data, view.dimension, measure, 10, agg)
            trend = an.time_series(data, view.date_col, measure, freq, agg)
            check = lambda r: explain.verify(lambda q: db.query(q, readonly=True), db.dialect, info.table_name,  # noqa: E731
                                             view, data, r, trend)
            good = check(rank)
            assert (good.total, good.ranking, good.trend) == (True, True, True), good.errors
            rank.loc[0, measure] = rank[measure].iloc[0] + 1 if rank[measure].notna().iloc[0] else 1
            assert check(rank).ranking is False              # a wrong bar is detected


def test_paragraph_says_what_is_shown():
    df = calc.augment(STOCK)
    view = dataclasses.replace(default_view(df), measure="Potential profit", agg="sum", dimension="Designation",
                               filters={"Designation": ["Mouse", "RAM"]})
    text = explain.paragraph(view, apply_view(df, view), len(df))
    assert "only 3 of the 4 rows" in text and "**310**" in text
    assert "**RAM** with 210 (68% of total)" in text and "**Mouse** with 100" in text
    assert any("purchase date" in w for w in explain.warnings(view, apply_view(df, view)))
    price = dataclasses.replace(view, measure="Prix_de_vente_TND")
    assert any("Average" in w for w in explain.warnings(price, df))


def test_ai_can_only_use_an_existing_calculation_or_a_valid_one():
    df = calc.augment(STOCK)
    view = default_view(df)
    p = propose(df, view, {"calculation": {"name": "potential profit", "steps": ["Marge", "*", "2"]}})
    assert p.calculation is None and p.view.measure == "Potential profit"
    p = propose(df, view, {"calculation": {"name": "X", "steps": ["Unknown thing", "*", "2"]}})
    assert p.problems and p.calculation is None
    p = propose(df, view, {"calculation": {"name": "Stock cost", "steps": ["Prix_d_origine_TND", "*", "Quantite_en_stock"]}})
    assert p.view.measure == "Stock cost" and not p.problems


def test_small_values_keep_their_decimals():
    from smartbi.charts import short_number

    assert short_number(0.47) == "0.47" and short_number(1234.5) == "1,234" and short_number(85) == "85"
