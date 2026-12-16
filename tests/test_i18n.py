"""Every text of the interface exists in French, German and Arabic, with the same placeholders."""
import ast
import re
from pathlib import Path

import pandas as pd
import pytest

from fixtures import sample_data
from smartbi import config, etl, i18n, settings

ROOT = Path(__file__).resolve().parent.parent
FILES = [ROOT / "app.py", *(ROOT / "views").glob("*.py"), *(ROOT / "smartbi").glob("*.py")]


@pytest.fixture(autouse=True)
def own_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")


def used_texts() -> set[str]:
    found = set(i18n.DYNAMIC) | set(i18n.ENGINE_MESSAGES)
    for path in FILES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "t" and node.args \
                    and isinstance(node.args[0], ast.Constant):
                found.add(node.args[0].value)
    return found


@pytest.mark.parametrize("code", ["fr", "de", "ar"])
def test_every_text_is_translated(code):
    words = i18n.catalog(code)
    texts = used_texts()
    assert len(texts) > 500
    assert not texts - set(words), "texts without translation"
    for text in texts:
        assert words[text].strip()
        assert sorted(re.findall(r"{(\w+)}", text)) == sorted(re.findall(r"{(\w+)}", words[text])), text


def test_language_comes_from_the_settings_and_can_be_overridden():
    assert i18n.t("Rows") == "Rows"
    settings.save(language="de")
    assert i18n.t("Rows") == "Zeilen"
    with i18n.use_lang("fr"):
        assert i18n.t("Rows") == "Lignes"
    assert i18n.t("Rows") == "Zeilen"


def test_messages_of_the_cleaning_engine_are_all_recognised():
    """A new message in etl.py must be added to ENGINE_MESSAGES, otherwise it stays in English."""
    raw = pd.DataFrame({"Region": [" North", "north", "South ", "South ", "TOTAL", None],
                        "Sales": ["100", "200", "250", "250", "550", None],
                        "Day": ["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-03", None, None],
                        "Nothing": [None] * 6})
    frames = [raw, sample_data.make_sales(), sample_data.make_pfe_example()]
    messages = set()
    for df in frames:
        cols = etl.detect_period_columns(df, 2025)
        for missing in ("fill", "drop_rows"):
            _, log, changes = etl.clean_with_changes(df, etl.CleaningOptions(
                missing_strategy=missing, unpivot_periods=bool(cols), period_columns=cols, period_year=2025))
            messages |= {a["details"] for a in log} | {g["label"] for g in etl.correction_groups(changes)}
        messages |= {i.details for i in etl.profile(df).issues}
    assert len(messages) > 12
    with i18n.use_lang("fr"):
        assert not [m for m in messages if i18n.tx(m) == m]


def test_unknown_message_is_left_unchanged():
    with i18n.use_lang("ar"):
        assert i18n.tx("Huile d'olive 1L") == "Huile d'olive 1L"
        assert i18n.tdate(pd.Timestamp("2025-03-01")) == "مارس 2025"


@pytest.mark.parametrize("code", ["en", "fr", "de", "ar"])
def test_report_in_each_language(code):
    from smartbi import analysis as an
    from smartbi import reporting
    from smartbi.insights import generate_insights, generate_recommendations

    df, _ = etl.clean(sample_data.make_sales())
    roles = an.detect_roles(df)
    m, d, dim = roles.default_measure, roles.dates[0], roles.default_dimension
    with i18n.use_lang(code):
        ins = generate_insights(df, m, d, dim, "M", "sum")
        content = reporting.ReportContent(
            title="Rapport – تقرير", dataset_name="Sales & more", measure=m, dimension=dim, date_col=d, period_text="2025",
            kpis=an.compute_kpis(df, m, d, dim), insights=ins, recommendations=generate_recommendations(ins, m, dim),
            trend=an.time_series(df, d, m), ranking=an.top_n(df, dim, m), comparison=an.period_comparison(df, d, m, dim),
            data=df, ai_summary="### Titre\n- **un** point\n- نقطة مهمة جدا")
        assert reporting.build_pdf(content).startswith(b"%PDF")
        assert reporting.build_excel(content)[:2] == b"PK"


def test_brackets_stay_around_their_text_in_arabic_pdfs():
    from smartbi import reporting

    with i18n.use_lang("ar"):
        shown = reporting._shape("قيم Produit (64% من Stock) تهيمن")
    assert shown.index("(") < shown.index("Stock") < shown.index("64") < shown.index(")") < shown.index("Produit")
