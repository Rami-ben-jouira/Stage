"""The dashboard "view": what is measured, how it is grouped and which rows are kept.

The same view is shared by the Dashboard, Insights and Reports pages. It can be changed with the
on-screen controls or by the AI panel. The AI only *suggests* actions: ``propose`` checks every
column, value and date against the real data before the user is asked to confirm.
"""
from __future__ import annotations

import copy
import datetime as dt
import difflib
import re
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from . import analysis as an
from . import calc
from .database import strip_accents
from .i18n import t, tdate

OPS = {">": "gt", ">=": "ge", "<": "lt", "<=": "le", "=": "eq"}


@dataclass
class View:
    measure: str
    date_col: str | None = None
    dimension: str | None = None
    agg: str = "sum"
    freq: str = "M"
    date_from: dt.date | None = None
    date_to: dt.date | None = None
    filters: dict[str, list[str]] = field(default_factory=dict)
    conditions: list[dict] = field(default_factory=list)      # {"column", "op", "value"}
    top_n: int = 10

    @property
    def is_filtered(self) -> bool:
        return bool(self.filters or self.conditions or self.date_from or self.date_to)


@dataclass
class Problem:
    text: str
    options: list[tuple[str, dict]] = field(default_factory=list)   # (button label, corrected actions)


@dataclass
class Proposal:
    view: View
    changes: list[str]
    problems: list[Problem]
    rows: int
    total: int
    calculation: calc.Calculation | None = None     # new calculated figure, saved when the user applies


def default_view(df: pd.DataFrame, roles: an.ColumnRoles | None = None) -> View | None:
    roles = roles or an.detect_roles(df)
    if not roles.measures:
        return None
    date_col = roles.dates[0] if roles.dates else None
    return View(roles.default_measure, date_col, roles.default_dimension,
                agg=calc.natural_agg(df, roles.default_measure),
                freq=an.auto_freq(df[date_col]) if date_col else "M")


def filterable_columns(df: pd.DataFrame, roles: an.ColumnRoles) -> list[str]:
    return [c for c in df.columns if c in roles.dimensions or c in roles.identifiers]


def condition_label(c: dict) -> str:
    return f"{c['column']} {c['op']} {c['value']:,.10g}"


def apply_view(df: pd.DataFrame, view: View) -> pd.DataFrame:
    mask = pd.Series(True, index=df.index)
    if view.date_col and (view.date_from or view.date_to):
        d = df[view.date_col]
        if view.date_from:
            mask &= d >= pd.Timestamp(view.date_from)
        if view.date_to:
            mask &= d < pd.Timestamp(view.date_to) + pd.Timedelta(days=1)
    for col, values in view.filters.items():
        if values and col in df:
            mask &= df[col].notna() & df[col].astype(str).isin(values)
    for c in view.conditions:
        if c["column"] in df:
            mask &= getattr(df[c["column"]], OPS[c["op"]])(c["value"]).fillna(False).astype(bool)
    return df[mask]


def filter_labels(view: View) -> list[str]:
    out = []
    if view.date_from or view.date_to:
        if view.date_from and view.date_to:
            period = f"{tdate(view.date_from, '%d %b %Y')} → {tdate(view.date_to, '%d %b %Y')}"
        else:
            period = (t("from {date}", date=tdate(view.date_from, "%d %b %Y")) if view.date_from
                      else t("until {date}", date=tdate(view.date_to, "%d %b %Y")))
        out.append(f"{view.date_col}: {period}")
    for col, values in view.filters.items():
        shown = ", ".join(values[:4]) + (" " + t("+{n} more", n=len(values) - 4) if len(values) > 4 else "")
        out.append(f"{col}: {shown}")
    return out + [condition_label(c) for c in view.conditions]


def where_clause(view: View, dialect: str, expressions: dict[str, str] | None = None) -> str:
    """The active filters as an exact SQL condition (same rows as ``apply_view``).

    ``expressions``: SQL of the calculated figures, which are not columns of the table."""
    def date(d: dt.date) -> str:
        return f"#{d:%Y-%m-%d}#" if dialect == "access" else f"'{d:%Y-%m-%d}'"

    parts = []
    if view.date_from:
        parts.append(f"[{view.date_col}] >= {date(view.date_from)}")
    if view.date_to:
        parts.append(f"[{view.date_col}] < {date(view.date_to + dt.timedelta(days=1))}")
    for col, values in view.filters.items():
        quoted = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
        parts.append(f"[{col}] IN ({quoted})")
    for c in view.conditions:
        expression = (expressions or {}).get(c["column"])
        parts.append(f"{f'({expression})' if expression else '[' + c['column'] + ']'} {c['op']} {c['value']!r}")
    return " AND ".join(parts)


def describe(view: View) -> str:
    text = f"{an.AGG_LABELS[view.agg]} of {view.measure}"
    if view.dimension:
        text += f" by {view.dimension}"
    if view.date_col:
        text += f" per {an.FREQ_LABELS[view.freq].lower()}"
    return text + "; filters: " + ("; ".join(filter_labels(view)) or "none")


# --------------------------------------------------------------------------- matching user words to the data
def _norm(text: Any) -> str:
    return re.sub(r"[^0-9a-z]+", " ", strip_accents(str(text)).lower()).strip()


def match_column(name: Any, columns: list[str]) -> str | None:
    by_norm = {_norm(c): c for c in columns}
    n = _norm(name)
    if n in by_norm:
        return by_norm[n]
    partial = [c for k, c in by_norm.items() if n and (n in k or k in n)]
    if len(partial) == 1:
        return partial[0]
    close = difflib.get_close_matches(n, list(by_norm), n=1, cutoff=0.8)
    return by_norm[close[0]] if close else None


def match_value(value: Any, values: list[str]) -> tuple[list[str], list[str]]:
    """(exact matches ignoring case/accents/spaces, closest suggestions when there is none)."""
    n = _norm(value)
    exact = [v for v in values if v == str(value)] or [v for v in values if n and _norm(v) == n]
    if exact:
        return exact, []
    partial = [v for v in values if n and n in _norm(v)]
    by_norm = {_norm(v): v for v in values}
    close = [by_norm[k] for k in difflib.get_close_matches(n, list(by_norm), n=4, cutoff=0.6)]
    return [], list(dict.fromkeys(partial[:4] + close))[:4]


def _as_list(v: Any) -> list:
    return [] if v is None else list(v) if isinstance(v, (list, tuple)) else [v]


# --------------------------------------------------------------------------- AI actions -> checked proposal
def propose(df: pd.DataFrame, current: View, actions: dict) -> Proposal:
    """Check the requested actions against the data and build the resulting view (nothing is applied)."""
    view = copy.deepcopy(current)
    changes: list[str] = []
    problems: list[Problem] = []
    new = None
    if isinstance(actions.get("calculation"), dict):
        wanted = actions["calculation"]
        try:
            new = calc.check(df, wanted.get("name"), wanted.get("steps"))
        except calc.CalculationError as exc:
            same = match_column(wanted.get("name"), list(calc.calculated(df)))
            if same:            # it exists already: simply use it
                actions = {**actions, "measure": same}
            else:
                problems.append(Problem(str(exc)))
        else:
            known = {**calc.calculated(df), new.name: new}
            df = df.assign(**{new.name: calc.compute(df, new.steps)})
            df.attrs["calculated"] = known
            actions = {**actions, "measure": new.name}
            changes.append(t("Create the calculation “{name}” = {formula}", name=new.name, formula=new.formula))
    roles = an.detect_roles(df)

    def replaced(key: str, value: Any) -> dict:
        new = copy.deepcopy(actions)
        new[key] = value
        return new

    def column_problem(key: str, label: str, name: Any, options: list[str]) -> None:
        problems.append(Problem(t("I can't use “{name}” for “{label}”. Available: {x}.", name=name, label=label,
                                  x=', '.join(options) or t('none')),
                                [(o, replaced(key, o)) for o in options[:5]]))

    if actions.get("reset"):
        view = default_view(df, roles) or view
        changes.append(t("Reset the dashboard to its default view"))
    elif actions.get("clear_filters") and view.is_filtered:
        view.filters, view.conditions, view.date_from, view.date_to = {}, [], None, None
        changes.append(t("Remove all current filters"))

    for key, options, label in (("measure", roles.measures, t("Measure")),
                                ("date_col", roles.dates, t("Date column")),
                                ("dimension", roles.dimensions, t("Break down by"))):
        if actions.get(key):
            col = match_column(actions[key], options)
            if col is None:
                column_problem(key, label, actions[key], options)
            elif col != getattr(view, key):
                setattr(view, key, col)
                changes.append(f"{label}: {col}")
                if key == "measure" and not actions.get("agg"):
                    agg = calc.natural_agg(df, col, view.agg, current.measure)
                    if agg != view.agg:
                        view.agg = agg
                        changes.append(f"{t('Calculation')}: {t(an.AGG_LABELS[agg])}")
                if key == "date_col":
                    view.date_from = view.date_to = None
    for key, labels, label in (("agg", an.AGG_LABELS, t("Calculation")), ("freq", an.FREQ_LABELS, t("Time step"))):
        value = actions.get(key)
        if value:
            if value not in labels:
                problems.append(Problem(t("“{value}” is not valid for “{label}”. Available: {options}.", value=value,
                                          label=label, options=', '.join(map(t, labels.values())))))
            elif value != getattr(view, key):
                setattr(view, key, value)
                changes.append(f"{label}: {t(labels[value])}")
    if actions.get("top_n"):
        try:
            n = max(3, min(25, int(actions["top_n"])))
            if n != view.top_n:
                view.top_n = n
                changes.append(t("Ranking: show {n} items", n=n)
                               + (" " + t("(allowed: 3 to 25)") if n != int(actions["top_n"]) else ""))
        except (TypeError, ValueError):
            problems.append(Problem(t("“{top_n}” is not a number of items.", top_n=actions['top_n'])))

    # ---- dates
    if actions.get("date_from") or actions.get("date_to"):
        if not view.date_col or df[view.date_col].dropna().empty:
            problems.append(Problem(t("This dataset has no date column, so I can't filter by period.")))
        else:
            lo, hi = df[view.date_col].min().date(), df[view.date_col].max().date()
            try:
                start = pd.Timestamp(actions["date_from"]).date() if actions.get("date_from") else None
                end = pd.Timestamp(actions["date_to"]).date() if actions.get("date_to") else None
            except (ValueError, TypeError):
                problems.append(Problem(t("I could not understand the dates. Try for example “from 1 March "
                                          "to 30 June”.")))
            else:
                if start and end and start > end:
                    problems.append(Problem(t("The start date ({start}) is after the end date ({end}).", start=start,
                                              end=end)))
                elif (start or lo) > hi or (end or hi) < lo:
                    problems.append(Problem(t("There is no data for that period: {date_col} goes from {lo} "
                                              "to {hi}.",
                                              date_col=view.date_col, lo=tdate(lo, '%d %b %Y'), hi=tdate(hi, '%d %b %Y'))))
                elif (bounds := (start if start and start > lo else None,     # an open side = the data's own limit
                                 end if end and end < hi else None)) != (view.date_from, view.date_to):
                    view.date_from, view.date_to = bounds
                    changes.append(t("Period") + ": " + (tdate(start, "%d %b %Y") if start else t("start")) + " → "
                                   + (tdate(end, "%d %b %Y") if end else t("end")))

    # ---- filters on labels
    columns = filterable_columns(df, roles)
    for name in _as_list(actions.get("remove_filters")):
        col = match_column(name, [str(c) for c in df.columns])
        had = len(view.filters) + len(view.conditions) + bool(view.date_from or view.date_to)
        view.filters.pop(col, None)
        view.conditions = [c for c in view.conditions if c["column"] != col]
        if col and col == view.date_col:
            view.date_from = view.date_to = None
        if had != len(view.filters) + len(view.conditions) + bool(view.date_from or view.date_to):
            changes.append(t("Remove the filter on {col}", col=col))
    for kind in ("filters", "exclude"):
        requested = actions.get(kind) if isinstance(actions.get(kind), dict) else {}
        for name, wanted in requested.items():
            col = match_column(name, columns)
            if col is None:
                problems.append(Problem(t("I can't filter on “{name}”. Columns you can filter: {columns}.",
                                          name=name, columns=', '.join(columns))))
                continue
            values = sorted(df[col].dropna().astype(str).unique().tolist())
            found: list[str] = []
            for w in _as_list(wanted):
                exact, close = match_value(w, values)
                found += exact
                if not exact:
                    options = []
                    for c in close:
                        fixed = [c if x == w else x for x in _as_list(wanted)]
                        options.append((c, replaced(kind, {**requested, name: fixed})))
                    problems.append(Problem(t("“{w}” does not exist in {col}.", w=w, col=col)
                                            + (" " + t("Did you mean:") if close else
                                               " " + t("Examples of values: {values}.", values=', '.join(values[:6]))), options))
            found = list(dict.fromkeys(found))
            if not found:
                continue
            if kind == "exclude":
                base = view.filters.get(col) or values
                keep = [v for v in base if v not in found]
                if keep != base:
                    view.filters[col] = keep
                    changes.append(t("Exclude from {col}: {found}", col=col, found=', '.join(found)))
            elif sorted(found) != sorted(view.filters.get(col, [])):
                view.filters[col] = found
                changes.append(t("Show only {col}: {found}", col=col, found=', '.join(found)))

    # ---- conditions on numbers
    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
    new_conditions = []
    for c in _as_list(actions.get("conditions")):
        c = c if isinstance(c, dict) else {}
        col = match_column(c.get("column", ""), numeric)
        try:
            value = float(c.get("value"))
        except (TypeError, ValueError):
            value = None
        if col is None or value is None or c.get("op") not in OPS:
            problems.append(Problem(t("I can't apply the condition “{column} {op} {value}”. Number columns: "
                                      "{numeric}.", column=c.get('column'),
                                      op=c.get('op'), value=c.get('value'), numeric=', '.join(numeric))))
            continue
        new_conditions.append({"column": col, "op": c["op"], "value": value})
    if new_conditions:
        touched = {c["column"] for c in new_conditions}
        merged = [c for c in view.conditions if c["column"] not in touched] + new_conditions
        if merged != view.conditions:
            view.conditions = merged
            changes += [t("Keep rows where {condition}", condition=condition_label(c)) for c in new_conditions]

    rows = len(apply_view(df, view))
    if rows == 0 and changes and not problems:
        problems.append(Problem(t("No row matches this combination of filters, so the dashboard would be "
                                  "empty.")))
    return Proposal(view, changes, problems, rows, len(df), new)


def how_to(df: pd.DataFrame, current: View, p: Proposal) -> list[str]:
    """The clicks that give the proposed view by hand, with the exact names written on the screen."""
    v, steps = p.view, [t("Open **{box}** at the top of the dashboard.", box=t("🎛️ Analysis settings & filters"))]
    if p.calculation:
        steps.append(t("Click **{button}**, give the name “{name}” and choose: {formula}. Then click **{create}**.",
                       button=t("➕ New calculation"), name=p.calculation.name, formula=p.calculation.formula,
                       create=t("Create")))

    def choose(label: str, value: str) -> None:
        steps.append(t("In **{label}**, choose **{value}**.", label=label, value=value))

    if v.measure != current.measure and not p.calculation:
        choose(t("Measure"), v.measure)
    if v.date_col != current.date_col and v.date_col:
        choose(t("Date"), v.date_col)
    if v.dimension != current.dimension and v.dimension:
        choose(t("Break down by"), v.dimension)
    if v.agg != current.agg:
        choose(t("Aggregation"), t(an.AGG_LABELS[v.agg]))
    if v.freq != current.freq:
        choose(t("Granularity"), t(an.FREQ_LABELS[v.freq]))
    if (v.date_from, v.date_to) != (current.date_from, current.date_to) and v.date_col:
        d = df[v.date_col]
        choose(t("Period"), f"{v.date_from or d.min().date():%Y/%m/%d} – {v.date_to or d.max().date():%Y/%m/%d}")
    for col, values in v.filters.items():
        if values != current.filters.get(col):
            choose(t("Filter on"), col)
            steps.append(t("In the new box **{label}**, choose: {value}.", label=col, value=", ".join(values[:8])
                           + (" " + t("+{n} more", n=len(values) - 8) if len(values) > 8 else "")))
    for c in v.conditions:
        if c not in current.conditions:
            steps.append(t("Click **{button}**, choose {condition}, then click **{add}**.",
                           button=t("➕ Number condition"), condition=condition_label(c), add=t("Add")))
    gone = [c for c in current.filters if c not in v.filters]
    gone += [condition_label(c) for c in current.conditions if c not in v.conditions]
    if gone:
        steps.append(t("Remove the filter(s) you no longer want: {names}.", names=", ".join(gone)))
    return steps
