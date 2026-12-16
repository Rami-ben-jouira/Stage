import io

import numpy as np
import pandas as pd

from fixtures import sample_data
from smartbi import etl


def test_header_detection_skips_title_rows():
    buf = io.BytesIO()
    df = pd.DataFrame({"Product": ["A", "B"], "Qty": [1, 2]})
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, startrow=3, sheet_name="S")
        w.sheets["S"]["A1"] = "Company sales report"
    sheets = etl.read_file(buf.getvalue(), "x.xlsx")
    assert list(sheets["S"].columns) == ["Product", "Qty"]
    assert len(sheets["S"]) == 2


def test_profile_detects_quality_problems():
    df = pd.DataFrame({
        "Region": ["North", "north", "NORTH", "South", None, "South"],
        "Qty": [1, "2 ", 3, 4, 5, 6],
    })
    df = pd.concat([df, df.iloc[[0]]], ignore_index=True)
    categories = {i.category for i in etl.profile(df).issues}
    assert {"duplicates", "missing", "inconsistency", "type"} <= categories


def test_clean_fixes_problems():
    df = pd.DataFrame({
        "Region": [" North", "north", "North", "South", None],
        "Qty": [1, "2 ", 3, 4, 5],
        "Price": ["1 200,50", "300", "10.5", None, "7"],
    })
    df = pd.concat([df, df.iloc[[3]]], ignore_index=True)
    cleaned, log = etl.clean(df)
    assert cleaned["Region"].tolist().count("North") == 3
    assert pd.api.types.is_numeric_dtype(cleaned["Qty"])
    assert cleaned["Price"].iloc[0] == 1200.5
    assert len(cleaned) == 5                      # duplicate removed
    assert cleaned["Region"].isna().sum() == 0    # filled with 'Unknown'
    assert {a["category"] for a in log} >= {"whitespace", "type", "inconsistency", "duplicates", "missing"}


def test_period_labels():
    assert etl.parse_period_label("January", 2025) == pd.Timestamp(2025, 1, 1)
    assert etl.parse_period_label("févr 2024", 2025) == pd.Timestamp(2024, 2, 1)
    assert etl.parse_period_label("2023-11", 2025) == pd.Timestamp(2023, 11, 1)
    assert etl.parse_period_label("Q3", 2025) == pd.Timestamp(2025, 7, 1)
    assert etl.parse_period_label("Product", 2025) is None


def test_unpivot_pfe_example(pfe_df, pfe_long):
    assert etl.detect_period_columns(pfe_df) == ["January", "February", "March"]
    assert len(pfe_long) == 12
    assert pfe_long["Units_Sold"].sum() == 1580
    jan = pfe_long[pfe_long["Period"] == pd.Timestamp(2025, 1, 1)]["Units_Sold"].sum()
    mar = pfe_long[pfe_long["Period"] == pd.Timestamp(2025, 3, 1)]["Units_Sold"].sum()
    assert (jan, mar) == (470, 560)


def test_sample_workbook_roundtrip(tmp_path):
    sales_path, example_path = sample_data.write_samples(tmp_path)
    sheets = etl.read_file(str(sales_path))
    assert set(sheets) == {"Sales", "Expenses"}
    before = etl.profile(sheets["Sales"])
    cleaned, _ = etl.clean(sheets["Sales"])
    after = etl.profile(cleaned)
    assert after.score > before.score
    assert not cleaned.duplicated().any()
    assert np.issubdtype(cleaned["Quantity"].dtype, np.number)


def test_full_test_workbook_cleans_back_to_ground_truth():
    from smartbi.database import safe_column_names
    from fixtures.test_workbook import MONTHS_FR, build_test_files

    data, _, truth = build_test_files()
    sheets = etl.read_file(data, "SmartBI_Full_Test.xlsx")
    assert list(sheets) == ["Ventes 2025", "Budget 2025", "Employés", "Stock"]

    sales, _ = etl.clean(sheets["Ventes 2025"])
    sales.columns = safe_column_names(sales.columns)
    t = truth["sales"]
    assert len(sales) == len(t)
    assert round(sales["Chiffre_d_affaires_DT"].sum(), 2) == round(t["Chiffre d'affaires (DT)"].sum(), 2)
    assert sales["Quantite"].sum() == t["Quantité"].sum()
    assert sales["Date_Commande"].notna().all()

    budget = sheets["Budget 2025"]
    cols = etl.detect_period_columns(budget, 2025)
    clean_budget, _ = etl.clean(budget, etl.CleaningOptions(unpivot_periods=True, period_columns=cols,
                                                            period_year=2025, value_name="Budget"))
    assert len(clean_budget) == 72
    assert clean_budget["Budget"].sum() == truth["budget"][MONTHS_FR].sum().sum()

    emp, _ = etl.clean(sheets["Employés"])
    assert emp["Département"].value_counts().to_dict() == truth["employees"]["Département"].value_counts().to_dict()
    assert emp["Salaire (DT)"].sum() == truth["employees"]["Salaire (DT)"].sum()


def _messy():
    return pd.DataFrame({
        "Region": [" North", "north", "South ", "South ", "TOTAL"],
        "Sales": ["100", "200", "250", "250", "550"],
        "Note": [None, "x", None, None, None],
    })


def test_clean_with_changes_lists_every_correction():
    out, log, changes = etl.clean_with_changes(_messy(), etl.CleaningOptions())
    assert set(changes.columns) == {"category", "column", "row", "before", "after"}
    groups = etl.correction_groups(changes)
    cats = {g["category"] for g in groups}
    assert {"total_rows", "whitespace", "type", "duplicates"} <= cats
    assert sum(g["count"] for g in groups) == len(changes)
    assert all(g["label"] for g in groups)
    assert "TOTAL" not in out["Region"].astype(str).tolist()


def test_disabled_group_is_left_untouched():
    opts = etl.CleaningOptions(missing_strategy="keep")
    opts.disabled.add(("whitespace", "Region"))
    out, _, changes = etl.clean_with_changes(_messy(), opts)
    assert not ((changes["category"] == "whitespace") & (changes["column"] == "Region")).any()
    assert any(str(v).startswith(" ") or str(v).endswith(" ") for v in out["Region"])
    opts.disabled.add(("total_rows", None))
    out2, _, _ = etl.clean_with_changes(_messy(), opts)
    assert "TOTAL" in out2["Region"].astype(str).tolist()


def test_before_after_shows_only_the_corrected_cells_changing():
    ctx = {}
    _, _, changes = etl.clean_with_changes(_messy(), etl.CleaningOptions(), ctx)
    groups = etl.correction_groups(changes)
    assert {(g["category"], g["column"]) for g in groups} == set(ctx)
    for g in groups:
        ba = ctx[(g["category"], g["column"])]
        if g["category"] in ("whitespace", "type", "inconsistency", "missing"):
            assert ba.changed_before == ba.changed_after == [g["column"]]
            assert ba.before["Row"].tolist() == ba.after["Row"].tolist() == g["changes"]["row"].tolist()
            assert ba.before[g["column"]].tolist() == g["changes"]["before"].tolist()
            assert ba.after[g["column"]].tolist() == g["changes"]["after"].tolist()
            others = [c for c in ba.before if c != g["column"]]
            assert ba.before[others].equals(ba.after[others])
    removed = ctx[("total_rows", None)]
    assert removed.before["Region"].tolist() == ["TOTAL"] and removed.after["Region"].tolist() == [etl.REMOVED]


def test_before_after_of_period_columns(pfe_df):
    cols = etl.detect_period_columns(pfe_df, 2025)
    ctx = {}
    etl.clean_with_changes(pfe_df, etl.CleaningOptions(unpivot_periods=True, period_columns=cols, period_year=2025,
                                                       value_name="Units"), ctx)
    ba = ctx[("reshape", None)]
    assert ba.changed_before == cols and "Units" in ba.changed_after
