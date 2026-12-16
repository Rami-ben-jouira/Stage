import pandas as pd

from smartbi import analysis as an
from smartbi import insights as ins
from smartbi import reporting


def test_detect_roles(sales_df):
    roles = an.detect_roles(sales_df)
    assert roles.dates == ["Order Date"]
    assert "Order ID" in roles.identifiers
    assert {"Revenue", "Quantity", "Profit"} <= set(roles.measures)
    assert {"Product", "Region", "Category"} <= set(roles.dimensions)
    assert roles.default_measure == "Revenue"
    assert roles.default_dimension == "Product"


def test_kpis_and_comparison_on_pfe_example(pfe_long):
    kpis = an.compute_kpis(pfe_long, "Units_Sold", "Period", "Product")
    assert kpis[0].value == 1580
    top = next(k for k in kpis if k.label == "Top Product")
    assert top.value == "Mouse"
    comp = an.period_comparison(pfe_long, "Period", "Units_Sold", "Product").set_index("Product")
    assert comp.loc["Mouse", "trend"] == "increasing every period"
    assert comp.loc["Keyboard", "trend"] == "decreasing every period"
    assert comp.loc["Monitor", "trend"] == "increasing every period"


def test_insights_match_specification_example(pfe_long):
    found = ins.generate_insights(pfe_long, "Units_Sold", "Period", "Product")
    titles = " | ".join(i.title for i in found)
    assert "Mouse keeps growing" in titles
    assert "Keyboard keeps declining" in titles
    assert "Monitor keeps growing" in titles
    overall = next(i for i in found if i.kind == "trend" and i.subject is None)
    assert "470" in overall.text and "560" in overall.text and "+19.1%" in overall.text
    recs = ins.generate_recommendations(found, "Units_Sold", "Product")
    assert recs[0].priority == "high" and "Keyboard" in recs[0].text


def test_anomaly_detection_finds_injected_spike(sales_df):
    ts = an.time_series(sales_df[sales_df["Product"] == "Monitor"], "Order Date", "Revenue")
    found = ins.detect_anomalies(ts, "Revenue")
    assert pd.Timestamp("2025-07-01") in set(found["period"])
    assert (found["direction"] == "spike").all()


def test_anomaly_detection_quiet_on_smooth_series():
    ts = pd.DataFrame({"period": pd.date_range("2024-01-01", periods=24, freq="MS"),
                       "v": [100 + 2 * i for i in range(24)]})
    assert ins.detect_anomalies(ts, "v").empty


def test_reports_build(pfe_long):
    found = ins.generate_insights(pfe_long, "Units_Sold", "Period", "Product")
    content = reporting.ReportContent(
        title="Test", dataset_name="PFE", measure="Units_Sold", dimension="Product", date_col="Period",
        period_text="Q1 2025", kpis=an.compute_kpis(pfe_long, "Units_Sold", "Period", "Product"),
        insights=found, recommendations=ins.generate_recommendations(found, "Units_Sold", "Product"),
        trend=an.time_series(pfe_long, "Period", "Units_Sold"),
        ranking=an.top_n(pfe_long, "Product", "Units_Sold"),
        comparison=an.period_comparison(pfe_long, "Period", "Units_Sold", "Product"),
        data=pfe_long, ai_summary="### Overview\n- **Mouse** grew by 50% & keeps leading",
    )
    pdf = reporting.build_pdf(content)
    xlsx = reporting.build_excel(content)
    assert pdf[:4] == b"%PDF" and len(pdf) > 3000
    assert xlsx[:2] == b"PK"
    sheets = pd.read_excel(__import__("io").BytesIO(xlsx), sheet_name=None)
    assert {"Summary", "Trend", "Ranking", "Comparison", "Insights", "Data"} <= set(sheets)


def test_only_really_unusual_points_are_marked():
    months = pd.date_range("2025-01-01", periods=12, freq="MS")
    irregular = pd.DataFrame({"period": months, "v": [30, 2, 5, 17, 3, 26, 7, 17, 2, 8, 32, 12]})
    assert ins.detect_anomalies(irregular, "v").empty                # high, but usual for such a variable series
    real = irregular.assign(v=[10, 11, 9, 10, 12, 60, 10, 9, 11, 10, 12, 11])
    assert ins.detect_anomalies(real, "v")["period"].tolist() == [months[5]]


def test_unfinished_last_period_is_not_a_drop():
    days = pd.date_range("2025-01-01", "2025-12-03")
    df = pd.DataFrame({"d": days, "v": 10.0, "k": "a"})
    ts = an.time_series(df, "d", "v", "M")
    partial = an.partial_periods(df, "d", "M")
    assert partial == (pd.Timestamp("2025-12-01"),)
    assert not ins.detect_anomalies(ts, "v").empty and ins.detect_anomalies(ts, "v", partial=partial).empty


def test_spike_is_explained_by_its_rows():
    from smartbi import explain
    from smartbi.view import View

    df = pd.DataFrame({"d": pd.date_range("2025-01-15", periods=12, freq="MS"), "v": [10.0, 11, 9, 10, 12, 10, 10, 9, 11, 10, 12, 11],
                       "k": "a"})
    df = pd.concat([df, pd.DataFrame({"d": [pd.Timestamp("2025-07-20")], "v": [90.0], "k": ["Screen"]})])
    view = View("v", "d", "k")
    found = ins.detect_anomalies(an.time_series(df, "d", "v"), "v")
    note, = explain.anomaly_notes(view, df, found)
    assert "Jul 2025" in note and "Screen" in note and "90%" in note and "2 row(s); the usual number is 1" in note
