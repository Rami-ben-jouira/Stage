"""Plain-language explanation of what the dashboard shows, and verification of its figures.

Everything is computed (no AI). ``verify`` asks the database the same question with its own SQL query and
compares the answer with the figures drawn in the charts.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import analysis as an
from . import calc
from .i18n import t, tdate
from .view import View, filter_labels, where_clause

log = logging.getLogger("smartbi")
_PURCHASE_DATE = re.compile(r"achat|purchase|buy|einkauf|approvisionn|reception|livraison|delivery|entree", re.I)


def number(v: float) -> str:
    """Enough decimals to be correct: 3,919 but 0.47."""
    if v is None or pd.isna(v):
        return "–"
    if abs(v) >= 1000 or float(v).is_integer():
        return f"{v:,.0f}"
    return f"{v:,.2f}" if abs(v) >= .01 or v == 0 else f"{v:,.4f}"


def md(value) -> str:
    """A value of the data inside Markdown text."""
    return re.sub(r"([\\`*_\[\]$~<>|#])", r"\\\1", str(value))


def _period(p, freq: str) -> str:
    return {"D": tdate(p, "%d %b %Y"), "W": tdate(p, "%d %b %Y"), "Y": f"{p:%Y}",
            "Q": f"T{p.quarter} {p.year}" if t("quarter") == "trimestre" else f"Q{p.quarter} {p.year}"}.get(freq) or tdate(p)


def warnings(view: View, data: pd.DataFrame) -> list[str]:
    """Reasons why a correct figure could be misread."""
    out = []
    m = md(view.measure)
    if view.agg == "sum" and not calc.additive(data, view.measure):
        out.append(t("Adding up **{measure}** over several rows has little meaning (it is a price, a rate or a limit). "
                     "Choose **Average** in “Aggregation”.", measure=m))
    if view.date_col and _PURCHASE_DATE.search(calc._norm(view.date_col)):
        out.append(t("**{date}** is a purchase date: the curve shows when the items were bought, not when they were "
                     "sold.", date=md(view.date_col)))
    negative = int((data[view.measure] < 0).sum())
    if negative and view.agg == "sum":
        out.append(t("{n} row(s) have a negative {measure}; they reduce the total.", n=negative, measure=m))
    missing = int(data[view.measure].isna().sum())
    if missing:
        out.append(t("{n} row(s) have no {measure} and are not counted.", n=missing, measure=m))
    if view.date_col and (undated := int(data[view.date_col].isna().sum())):
        out.append(t("{n} row(s) have no date: they are in the total but not in the curve.", n=undated))
    return out


def paragraph(view: View, data: pd.DataFrame, total_rows: int) -> str:
    """What the dashboard shows with the current settings and filters."""
    m, agg = view.measure, t(an.AGG_LABELS[view.agg])
    parts = [t("This is the {what}.", what=t("**{agg} of {measure}**", agg=agg, measure=md(m)))]
    known = calc.calculated(data).get(m)
    if known:
        parts.append(t("It is calculated for each row: {formula}.", formula=md(known.formula)) +
                     (f" {known.note}" if known.note else ""))
    if view.is_filtered:
        parts.append(t("It uses only {n} of the {total} rows, because of your filters: {filters}.", n=f"{len(data):,}",
                       total=f"{total_rows:,}", filters=md("; ".join(filter_labels(view)))))
    else:
        parts.append(t("It uses all the {n} rows of the file: no filter is active.", n=f"{total_rows:,}"))
    if view.date_col and data[view.date_col].notna().any():
        d = data[view.date_col]
        parts.append(t("The rows go from {a} to {b} ({column}).", a=tdate(d.min(), "%d %b %Y"),
                       b=tdate(d.max(), "%d %b %Y"), column=md(view.date_col)))
    total = an.aggregate(data[m], view.agg)
    parts.append(t("The result is **{value}**.", value=number(total)))

    if view.dimension:
        r = an.top_n(data, view.dimension, m, 100_000, view.agg).dropna(subset=[m])
        if len(r) >= 2:
            best, worst = r.iloc[0], r.iloc[-1]
            share = ""
            if view.agg == "sum" and total > 0 and (r[m] >= 0).all():
                share = " " + t("({share} of total)", share=f"{best[m] / total:.0%}")
            parts.append(t("By {dimension}, the highest is **{best}** with {a} and the lowest is **{worst}** with {b}.",
                           dimension=md(view.dimension), best=md(best[view.dimension]), a=number(best[m]) + share,
                           worst=md(worst[view.dimension]), b=number(worst[m])))
        elif len(r) == 1:
            parts.append(t("There is only one {dimension} in this selection: **{value}**.", dimension=md(view.dimension),
                           value=md(r.iloc[0][view.dimension])))
    if view.date_col:
        ts = an.time_series(data, view.date_col, m, view.freq, view.agg).dropna(subset=[m])
        if len(ts) >= 2:
            hi, lo = ts.loc[ts[m].idxmax()], ts.loc[ts[m].idxmin()]
            parts.append(t("Over time, the highest point is {hi} ({a}) and the lowest is {lo} ({b}).",
                           hi=_period(hi["period"], view.freq), a=number(hi[m]),
                           lo=_period(lo["period"], view.freq), b=number(lo[m])))
    return " ".join(parts)


# --------------------------------------------------------------------------- notes under the charts
def ranking_note(view: View, data: pd.DataFrame, shown: int) -> str:
    m = view.measure
    r = an.top_n(data, view.dimension, m, 100_000, view.agg)
    text = t("One bar = the {what} for one {dimension}.", what=t("**{agg} of {measure}**", agg=t(an.AGG_LABELS[view.agg]),
                                                                 measure=md(m)), dimension=md(view.dimension))
    if len(r) > shown:
        text += " " + t("The {shown} highest of {n} are shown.", shown=shown, n=len(r))
        total = r[m].sum()
        if view.agg == "sum" and total > 0 and (r[m] >= 0).all():
            text += " " + t("Together they make {share} of the total.", share=f"{r[m].iloc[:shown].sum() / total:.0%}")
    return text


def trend_note(view: View, data: pd.DataFrame) -> str:
    ts = an.time_series(data, view.date_col, view.measure, view.freq, view.agg)
    freq = t(an.FREQ_LABELS[view.freq].lower())
    text = t("One point = the {what} for one {freq}.", what=t("**{agg} of {measure}**", agg=t(an.AGG_LABELS[view.agg]),
                                                              measure=md(view.measure)), freq=freq)
    if len(ts) >= 2:
        periods = ts["period"].dt.to_period(view.freq)
        expected = len(pd.period_range(periods.min(), periods.max(), freq=view.freq))
        if expected > len(ts):
            text += " " + t("{n} {freq}(s) without any row have no point.", n=expected - len(ts), freq=freq)
    return text


def anomaly_notes(view: View, data: pd.DataFrame, anomalies: pd.DataFrame) -> list[str]:
    """For each ⚠ point of the curve: how far it is from the usual level, and which rows explain it."""
    if anomalies.empty:
        return []
    m = view.measure
    dated = data.dropna(subset=[view.date_col])
    period = an.to_period(dated[view.date_col], view.freq)
    usual_rows = int(period.value_counts().median())
    out = []
    for a in anomalies.itertuples():
        rows = dated[period == a.period]
        value = anomalies.loc[a.Index, m]
        text = t("⚠ **{direction}, {period}**: {value}, while the usual level around this date is about {expected} "
                 "({deviation}).", direction=t(a.direction), period=_period(a.period, view.freq), value=number(value),
                 expected=number(a.expected), deviation=f"{a.deviation_pct:+.0%}")
        text += " " + t("It has {n} row(s); the usual number is {usual}.", n=len(rows), usual=usual_rows)
        if view.dimension and view.agg == "sum" and a.direction == "spike" and (rows[m].fillna(0) >= 0).all():
            top = an.top_n(rows, view.dimension, m, 1)
            if len(top) and rows[m].sum():
                text += " " + t("The biggest part comes from **{item}**: {value} ({share}).",
                                item=md(top.iloc[0][view.dimension]), value=number(top.iloc[0][m]),
                                share=f"{top.iloc[0][m] / rows[m].sum():.0%}")
        out.append(text)
    return out


# --------------------------------------------------------------------------- verification with the database
@dataclass
class Check:
    """Each entry: None = not checked, True = same figures, False = different."""
    total: bool | None = None
    ranking: bool | None = None
    trend: bool | None = None
    errors: list[str] = field(default_factory=list)


def _same(a, b) -> bool:
    a, b = np.sort(np.asarray(a, dtype=float)), np.sort(np.asarray(b, dtype=float))
    a, b = a[~np.isnan(a)], b[~np.isnan(b)]
    return len(a) == len(b) and bool(np.allclose(a, b, rtol=1e-6, atol=1e-4))


def _fold(rows: pd.DataFrame, agg: str, by=None):
    """Combine the groups returned by the database into coarser ones (a category, a period, or everything)."""
    g = rows.groupby(by) if by is not None else rows.groupby(lambda _: 0)
    return {"sum": lambda: g["s"].sum(), "count": lambda: g["n"].sum(), "max": lambda: g["a"].max(),
            "min": lambda: g["b"].min(), "mean": lambda: g["s"].sum() / g["n"].sum().replace(0, np.nan)}[agg]()


def verify(query, dialect: str, table: str, view: View, data: pd.DataFrame, ranking: pd.DataFrame | None,
           trend: pd.DataFrame | None) -> Check:
    """Recompute the figures of the charts with one SQL query. ``query(sql)`` returns a DataFrame."""
    out = Check()
    known = calc.calculated(data)
    value = known[view.measure].sql if view.measure in known else f"[{view.measure}]"
    where = where_clause(view, dialect, {n: c.sql for n, c in known.items()})
    groups = [c for c, used in ((view.dimension, ranking is not None), (view.date_col, trend is not None)) if c and used]
    sql = ("SELECT " + "".join(f"[{c}] AS g{i}, " for i, c in enumerate(groups))
           + f"Sum({value}) AS s, Count({value}) AS n, Max({value}) AS a, Min({value}) AS b, Count(*) AS c FROM [{table}]"
           + (f" WHERE {where}" if where else "")
           + (" GROUP BY " + ", ".join(f"[{c}]" for c in groups) if groups else ""))
    try:
        rows = query(sql)
        rows = rows.assign(**{c: pd.to_numeric(rows[c]) for c in "snabc"})
        out.total = (int(rows["c"].sum()) == len(data)
                     and _same(_fold(rows, view.agg), [an.aggregate(data[view.measure], view.agg)]))
        if ranking is not None and view.dimension:
            # Access groups texts without looking at capitals: such values cannot be compared one by one
            names = data[view.dimension].dropna().astype(str)
            if names.nunique() == names.str.casefold().nunique():
                found = _fold(rows, view.agg, "g0").sort_values(ascending=False)
                out.ranking = _same(found.head(len(ranking)), ranking[view.measure])
        if trend is not None and view.date_col:
            dated = rows.dropna(subset=[f"g{len(groups) - 1}"])
            period = an.to_period(pd.to_datetime(dated[f"g{len(groups) - 1}"]), view.freq)
            out.trend = _same(_fold(dated, view.agg, period), trend[view.measure])
    except Exception as exc:            # the dashboard still works: the charts say "not checked"
        log.warning("The figures could not be verified: %s | %s", exc, sql)
        out.errors.append(str(exc))
    return out
