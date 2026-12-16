"""Automatic report generation: PDF (ReportLab) and Excel (openpyxl, native charts)."""
from __future__ import annotations

import datetime as dt
import html
import io
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from .analysis import KPI
from .i18n import is_rtl, t, tdate, tx
from .insights import Insight, Recommendation

PRIMARY = colors.HexColor("#1F4E79")
ACCENT = colors.HexColor("#2E86C1")
LIGHT = colors.HexColor("#EAF2F8")
SEVERITY_COLORS = {"positive": "#1E8449", "negative": "#C0392B", "warning": "#D68910", "info": "#2E86C1"}


@dataclass
class ReportContent:
    title: str
    dataset_name: str
    measure: str
    dimension: str | None
    date_col: str | None
    period_text: str
    kpis: list[KPI]
    insights: list[Insight]
    recommendations: list[Recommendation]
    trend: pd.DataFrame | None = None            # columns: period, <measure>
    ranking: pd.DataFrame | None = None          # columns: <dimension>, <measure>
    comparison: pd.DataFrame | None = None
    data: pd.DataFrame | None = None
    ai_summary: str | None = None
    notes: list[str] = field(default_factory=list)


def format_kpi(k: KPI) -> str:
    if k.fmt == "text":
        return str(k.value)
    v = float(k.value)
    if abs(v) >= 1_000_000:
        s = f"{v / 1_000_000:,.2f} M"
    elif v % 1 == 0:
        s = f"{v:,.0f}"
    else:
        s = f"{v:,.2f}"
    return s


# --------------------------------------------------------------------------- fonts and Arabic text
_ARABIC = re.compile(r"[\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufeff]")
# The standard PDF fonts have no Arabic letters nor arrows: use a system font that has them.
_FONT_FILES = [tuple(Path("C:/Windows/Fonts") / f for f in ("arial.ttf", "arialbd.ttf", "ariali.ttf")),
               tuple(Path("/usr/share/fonts/truetype/dejavu") / f
                     for f in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf"))]


@lru_cache(maxsize=1)
def _fonts() -> tuple[str, str]:
    """(regular, bold) font names."""
    for regular, bold, italic in _FONT_FILES:
        if regular.exists() and bold.exists():
            pdfmetrics.registerFont(TTFont("SBI", str(regular)))
            pdfmetrics.registerFont(TTFont("SBI-Bold", str(bold)))
            pdfmetrics.registerFont(TTFont("SBI-Italic", str(italic if italic.exists() else regular)))
            pdfmetrics.registerFontFamily("SBI", normal="SBI", bold="SBI-Bold", italic="SBI-Italic",
                                          boldItalic="SBI-Bold")
            return "SBI", "SBI-Bold"
    return "Helvetica", "Helvetica-Bold"


def _shape(text: str) -> str:
    """Arabic letters joined and put in display order, for one line of text."""
    text = str(text)
    if not _ARABIC.search(text):
        return text
    import arabic_reshaper
    from bidi.algorithm import get_display

    if is_rtl():
        # python-bidi does not keep the two brackets of a pair together: invisible marks give them their direction
        text = re.sub(r"\(([^()]*)\)", lambda m: f"\u200f(\u200f{m[1]}\u200f)\u200f" if _ARABIC.search(m[1]) else m[0], text)
    shown = get_display(arabic_reshaper.reshape(text), base_dir="R" if is_rtl() else None)
    return shown.replace("\u200f", "")


def _para(markup: str, style: ParagraphStyle, width: float, bullet: bool = False) -> Paragraph:
    """Paragraph; text with Arabic letters is wrapped here, because each line must be reordered separately."""
    rtl = is_rtl()
    if not _ARABIC.search(markup):
        if rtl:
            style = ParagraphStyle(style.name + "R", parent=style, alignment=TA_RIGHT)
        return Paragraph(markup, style, bulletText="•" if bullet and not rtl else None)
    room = width - style.leftIndent - style.rightIndent - 4
    lines = []
    for part in re.split(r"<br\s*/?>", markup):
        words = html.unescape(re.sub(r"<[^>]+>", "", part)).replace("\u00a0", " ").split()
        line = "•" if bullet and rtl and not lines else ""
        for word in words:
            longer = f"{line} {word}".strip()
            if line and pdfmetrics.stringWidth(_shape(longer), style.fontName, style.fontSize) > room:
                lines.append(line)
                line = word
            else:
                line = longer
        lines.append(line)
    if rtl:
        style = ParagraphStyle(style.name + "R", parent=style, alignment=TA_RIGHT)
    return Paragraph("<br/>".join(html.escape(_shape(line), quote=False) for line in lines), style,
                     bulletText="•" if bullet and not rtl else None)


# --------------------------------------------------------------------------- PDF
def _md_to_rl(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", text)
    return text


def _markdown_flowables(md: str, styles, width: float) -> list:
    out = []
    for line in md.splitlines():
        line = line.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith("#"):
            out.append(_para(_md_to_rl(line.lstrip("# ").strip()), styles["H3"], width))
        elif re.match(r"^\s*([-*•]|\d+\.)\s+", line):
            content = re.sub(r"^\s*([-*•]|\d+\.)\s+", "", line)
            out.append(_para(_md_to_rl(content), styles["Bullet"], width, bullet=True))
        else:
            out.append(_para(_md_to_rl(line), styles["Body"], width))
    return out


def _line_chart(trend: pd.DataFrame, measure: str, width: float, height: float) -> Drawing:
    d = Drawing(width, height)
    chart = HorizontalLineChart()
    chart.x, chart.y = 45, 35
    chart.width, chart.height = width - 60, height - 55
    values = [float(v) for v in trend[measure].tolist()]
    chart.data = [values]
    labels = [_shape(tdate(p, "%b %y")) if hasattr(p, "strftime") else str(p) for p in trend["period"]]
    step = max(1, len(labels) // 12)
    chart.categoryAxis.categoryNames = [l if i % step == 0 else "" for i, l in enumerate(labels)]
    chart.categoryAxis.labels.angle = 45
    chart.categoryAxis.labels.boxAnchor = "ne"
    chart.categoryAxis.labels.fontSize = 7
    chart.categoryAxis.labels.fontName = chart.valueAxis.labels.fontName = _fonts()[0]
    chart.valueAxis.labels.fontSize = 7
    chart.valueAxis.valueMin = 0
    chart.valueAxis.labelTextFormat = lambda v: f"{v / 1000:,.0f}k" if max(values) >= 10000 else f"{v:,.0f}"
    chart.lines[0].strokeColor = ACCENT
    chart.lines[0].strokeWidth = 2
    d.add(chart)
    d.add(String(width / 2, height - 12, _shape(t("{measure} over time", measure=measure)), fontSize=10,
                 textAnchor="middle", fillColor=PRIMARY, fontName=_fonts()[0]))
    return d


def _bar_chart(ranking: pd.DataFrame, dimension: str, measure: str, width: float, height: float) -> Drawing:
    data = ranking.head(10).iloc[::-1]
    d = Drawing(width, height)
    chart = HorizontalBarChart()
    chart.x, chart.y = 110, 20
    chart.width, chart.height = width - 130, height - 45
    values = [float(v) for v in data[measure]]
    chart.data = [values]
    chart.categoryAxis.categoryNames = [_shape(str(v)[:22]) for v in data[dimension]]
    chart.categoryAxis.labels.fontSize = 7
    chart.categoryAxis.labels.fontName = chart.valueAxis.labels.fontName = _fonts()[0]
    chart.valueAxis.labels.fontSize = 7
    chart.valueAxis.valueMin = 0
    chart.valueAxis.labelTextFormat = lambda v: f"{v / 1000:,.0f}k" if max(values) >= 10000 else f"{v:,.0f}"
    chart.bars[0].fillColor = ACCENT
    chart.bars[0].strokeColor = None
    d.add(chart)
    d.add(String(width / 2, height - 12, _shape(t("Top {dimension} by {measure}", dimension=dimension,
                                                  measure=measure)), fontSize=10, textAnchor="middle",
                 fillColor=PRIMARY, fontName=_fonts()[0]))
    return d


def build_pdf(content: ReportContent) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm,
                            topMargin=1.6 * cm, bottomMargin=1.6 * cm, title=content.title,
                            author="SmartBI")
    base = getSampleStyleSheet()
    regular, bold = _fonts()
    rtl = is_rtl()
    styles = {
        "Title": ParagraphStyle("T", parent=base["Title"], textColor=PRIMARY, fontSize=20, alignment=TA_LEFT),
        "Sub": ParagraphStyle("S", parent=base["Normal"], textColor=colors.grey, fontSize=9),
        "H2": ParagraphStyle("H2", parent=base["Heading2"], textColor=PRIMARY, spaceBefore=12),
        "H3": ParagraphStyle("H3", parent=base["Heading3"], textColor=PRIMARY, spaceBefore=6, fontSize=11),
        "Body": ParagraphStyle("B", parent=base["BodyText"], fontSize=9.5, leading=13),
        "Bullet": ParagraphStyle("Bu", parent=base["BodyText"], fontSize=9.5, leading=13, leftIndent=12),
        "Small": ParagraphStyle("Sm", parent=base["BodyText"], fontSize=8, leading=10),
    }
    for name, style in styles.items():
        style.fontName = bold if name in ("Title", "H2", "H3") else regular
    width = A4[0] - 3.6 * cm

    def ordered(row: list) -> list:
        """Columns from right to left in Arabic."""
        return row[::-1] if rtl else row

    story: list = [
        _para(html.escape(content.title, quote=False), styles["Title"], width),
        _para(" &nbsp;·&nbsp; ".join(
            [t("Dataset: <b>{name}</b>", name=html.escape(content.dataset_name, quote=False)),
             t("Measure: <b>{name}</b>", name=html.escape(content.measure, quote=False))]
            + ([t("By: <b>{name}</b>", name=html.escape(content.dimension, quote=False))] if content.dimension else [])
            + [content.period_text]) + "<br/>" + t("Generated by SmartBI on {date}",
                                                   date=f"{dt.datetime.now():%Y-%m-%d %H:%M}"), styles["Sub"], width),
        Spacer(1, 10),
    ]

    # KPI cards
    shown = content.kpis[:4]
    card_width = width / max(len(shown), 1) - 12
    label_style = ParagraphStyle("KL", parent=styles["Small"], textColor=colors.HexColor("#5D6D7E"))
    value_style = ParagraphStyle("KV", parent=styles["Body"], fontName=bold, fontSize=14, leading=18, textColor=PRIMARY)
    cards = [ordered([
        [_para(html.escape(k.label, quote=False), label_style, card_width),
         _para(html.escape(format_kpi(k), quote=False), value_style, card_width)]
        + ([_para(f"<font color='{'#1E8449' if k.delta >= 0 else '#C0392B'}'>{k.delta:+.1%}</font>", label_style,
                  card_width)] if k.delta is not None else [])
        for k in shown])]
    if cards[0]:
        table = Table(cards, colWidths=[width / len(cards[0])] * len(cards[0]))
        table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT),
                               ("BOX", (0, 0), (-1, -1), 0.5, colors.white),
                               ("INNERGRID", (0, 0), (-1, -1), 4, colors.white),
                               ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
        story += [table, Spacer(1, 8)]

    if content.ai_summary:
        story.append(_para(t("Executive summary (AI-generated)"), styles["H2"], width))
        story += _markdown_flowables(content.ai_summary, styles, width)

    if content.trend is not None and len(content.trend) >= 2:
        story += [_para(t("Evolution"), styles["H2"], width), _line_chart(content.trend, content.measure, width, 210)]
    if content.ranking is not None and not content.ranking.empty and content.dimension:
        story += [_para(t("Ranking"), styles["H2"], width),
                  _bar_chart(content.ranking, content.dimension, content.measure, width,
                             max(140, 22 * min(10, len(content.ranking)) + 50))]

    if content.insights:
        story.append(_para(t("Key insights"), styles["H2"], width))
        for ins in content.insights[:15]:
            color = SEVERITY_COLORS.get(ins.severity, "#2E86C1")
            story.append(_para(f"<font color='{color}'><b>{_md_to_rl(ins.title)}</b></font> — "
                               f"{_md_to_rl(ins.text)}", styles["Bullet"], width, bullet=True))
    if content.recommendations:
        story.append(_para(t("Recommendations"), styles["H2"], width))
        rows = [ordered([_shape(t("Priority")), _shape(t("Action"))])] + [
            ordered([_shape(t(r.priority).upper()), _para(_md_to_rl(r.text), styles["Body"], width - 2.6 * cm - 12)])
            for r in content.recommendations]
        table = Table(rows, colWidths=ordered([2.6 * cm, width - 2.6 * cm]), repeatRows=1)
        table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), PRIMARY),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("FONTSIZE", (0, 0), (-1, -1), 9), ("FONTNAME", (0, 0), (-1, -1), regular),
                               ("ALIGN", (0, 0), (-1, -1), "RIGHT" if rtl else "LEFT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
                               ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey)]))
        story.append(KeepTogether([table]))

    if content.comparison is not None and not content.comparison.empty and content.dimension:
        comp = content.comparison.head(20)
        story += [PageBreak(), _para(t("{dimension} comparison (first vs last period)",
                                           dimension=html.escape(content.dimension, quote=False)), styles["H2"], width)]
        header = [content.dimension, t("First"), t("Last"), t("Change"), t("Trend")]
        rows = [ordered([_shape(h) for h in header])] + [
            ordered([_shape(str(r[content.dimension])[:28]), f"{r['first_value']:,.0f}", f"{r['last_value']:,.0f}",
                     "–" if pd.isna(r["change_pct"]) else f"{r['change_pct']:+.1%}", _shape(tx(r["trend"]))])
            for _, r in comp.iterrows()]
        table = Table(rows, colWidths=ordered([5 * cm, 2.5 * cm, 2.5 * cm, 2.2 * cm, width - 12.2 * cm]), repeatRows=1)
        table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), PRIMARY),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                               ("FONTNAME", (0, 0), (-1, -1), regular),
                               ("ALIGN", (0, 0), (-1, -1), "RIGHT" if rtl else "LEFT"),
                               ("ALIGN", (1, 1), (3, -1), "RIGHT"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
                               ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey)]))
        story.append(table)

    for note in content.notes:
        story += [Spacer(1, 6), _para(_md_to_rl(note), styles["Small"], width)]

    def _footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont(regular, 7.5)
        canvas.setFillColor(colors.grey)
        canvas.drawString(1.8 * cm, 1 * cm, _shape(f"SmartBI · {content.title}"))
        canvas.drawRightString(A4[0] - 1.8 * cm, 1 * cm, _shape(t("Page {n}", n=doc_.page)))
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


# --------------------------------------------------------------------------- Excel
_HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
_HEADER_FONT = Font(color="FFFFFF", bold=True)


def _write_frame(ws, df: pd.DataFrame, start_row: int = 1, start_col: int = 1) -> None:
    for j, col in enumerate(df.columns):
        c = ws.cell(row=start_row, column=start_col + j, value=str(col))
        c.fill, c.font = _HEADER_FILL, _HEADER_FONT
    for i, row in enumerate(df.itertuples(index=False), start=1):
        for j, v in enumerate(row):
            if isinstance(v, pd.Timestamp):
                v = v.to_pydatetime()
            elif v is not None and not isinstance(v, str) and pd.api.types.is_scalar(v) and pd.isna(v):
                v = None
            ws.cell(row=start_row + i, column=start_col + j, value=v)
    for j, col in enumerate(df.columns):
        width = max([len(str(col))] + [len(str(x)) for x in df.iloc[:200, j].tolist()]) + 2
        ws.column_dimensions[get_column_letter(start_col + j)].width = min(45, max(10, width))


def build_excel(content: ReportContent) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = t("Summary")
    ws["A1"] = content.title
    ws["A1"].font = Font(size=16, bold=True, color="1F4E79")
    ws["A2"] = (f"{t('Dataset')}: {content.dataset_name} | {t('Measure')}: {content.measure} | {content.period_text} | "
                + t("Generated by SmartBI on {date}", date=f"{dt.datetime.now():%Y-%m-%d %H:%M}"))
    ws["A2"].font = Font(italic=True, color="808080")
    kpi_df = pd.DataFrame([{t("Indicator"): k.label, t("Value"): k.value if k.fmt == "text" else float(k.value),
                            t("Change vs previous"): None if k.delta is None else k.delta} for k in content.kpis])
    _write_frame(ws, kpi_df, start_row=4)
    for r in range(5, 5 + len(kpi_df)):
        ws.cell(row=r, column=2).number_format = "#,##0.00"
        ws.cell(row=r, column=3).number_format = "+0.0%;-0.0%"
    row = 6 + len(kpi_df)
    if content.ai_summary:
        ws.cell(row=row, column=1, value=t("Executive summary (AI-generated)")).font = Font(bold=True, size=12, color="1F4E79")
        for line in content.ai_summary.splitlines():
            if line.strip():
                row += 1
                c = ws.cell(row=row, column=1, value=line.replace("**", "").lstrip("# ").strip())
                c.alignment = Alignment(wrap_text=False)
        row += 2
    ws.column_dimensions["A"].width = 40

    if content.trend is not None and not content.trend.empty:
        wt = wb.create_sheet(t("Trend"))
        trend = content.trend[["period", content.measure]].copy()
        _write_frame(wt, trend)
        for r in range(2, len(trend) + 2):
            wt.cell(row=r, column=1).number_format = "yyyy-mm-dd"
            wt.cell(row=r, column=2).number_format = "#,##0.00"
        chart = LineChart()
        chart.title = t("{measure} over time", measure=content.measure)
        chart.height, chart.width = 8, 18
        chart.add_data(Reference(wt, min_col=2, min_row=1, max_row=len(trend) + 1), titles_from_data=True)
        chart.set_categories(Reference(wt, min_col=1, min_row=2, max_row=len(trend) + 1))
        chart.x_axis.number_format = "mmm yy"
        wt.add_chart(chart, "D2")

    if content.ranking is not None and not content.ranking.empty and content.dimension:
        wr = wb.create_sheet(t("Ranking"))
        rank = content.ranking[[content.dimension, content.measure]].head(20)
        _write_frame(wr, rank)
        chart = BarChart()
        chart.type = "bar"
        chart.title = t("Top {dimension}", dimension=content.dimension)
        chart.height, chart.width = 9, 18
        chart.add_data(Reference(wr, min_col=2, min_row=1, max_row=len(rank) + 1), titles_from_data=True)
        chart.set_categories(Reference(wr, min_col=1, min_row=2, max_row=len(rank) + 1))
        chart.y_axis.scaling.orientation = "minMax"
        chart.x_axis.scaling.orientation = "maxMin"
        wr.add_chart(chart, "D2")

    if content.comparison is not None and not content.comparison.empty:
        wc = wb.create_sheet(t("Comparison"))
        comp = content.comparison.copy()
        pct_col = list(comp.columns).index("change_pct") + 1 if "change_pct" in comp.columns else None
        if "trend" in comp.columns:
            comp["trend"] = comp["trend"].map(tx)
        _write_frame(wc, comp.rename(columns={
            "first_period": t("First period"), "last_period": t("Last period"), "first_value": t("First value"),
            "last_value": t("Last value"), "change": t("Change"), "change_pct": t("Change %"), "total": t("Total"),
            "trend": t("Trend")}))
        if pct_col:
            for r in range(2, len(comp) + 2):
                wc.cell(row=r, column=pct_col).number_format = "+0.0%;-0.0%"

    wi = wb.create_sheet(t("Insights"))
    ins_df = pd.DataFrame([[t(i.kind), t(i.severity), i.title, i.text] for i in content.insights],
                          columns=[t("Type"), t("Severity"), t("Title"), t("Details")])
    _write_frame(wi, ins_df)
    rec_start = len(ins_df) + 3
    rec_df = pd.DataFrame([{t("Priority"): t(r.priority), t("Recommendation"): r.text, t("Reason"): r.reason}
                           for r in content.recommendations])
    if not rec_df.empty:
        _write_frame(wi, rec_df, start_row=rec_start)

    if content.data is not None and not content.data.empty:
        wd = wb.create_sheet(t("Data"))
        _write_frame(wd, content.data.head(100_000))
        wd.freeze_panes = "A2"
        wd.auto_filter.ref = wd.dimensions

    if is_rtl():
        for sheet in wb.worksheets:
            sheet.sheet_view.rightToLeft = True
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
