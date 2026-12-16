"""Short description of an uploaded sheet: subject, column titles and row titles.

1. ``sheet_facts`` computes the facts from the file itself (no AI).
2. The AI writes a draft from those facts, then a second AI pass reviews the draft.
3. ``check`` verifies the result in code: every column title must be covered exactly once and every number
   in the paragraph must exist in the facts. If it still fails, the computed description is used instead.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import pandas as pd

from . import etl
from .analysis import detect_roles
from .i18n import t

_NUMBER = re.compile(r"\d{1,3}(?:[ ,.\u00a0\u202f]\d{3})+(?:[.,]\d+)?(?!\d)|\d+(?:[.,]\d+)?")


# adding up unit prices, rates or scores over rows has no meaning
_NOT_ADDITIVE = re.compile(r"unit(?!s)|prix|price|rate|taux|%|percent|score|age\b|minimum|maximum", re.I)


@dataclass
class SheetDescription:
    summary: str
    columns: dict[str, str]                 # title -> meaning
    has_titles: bool
    row_title_column: str | None
    row_titles: list[str]
    checked: bool = False                   # True = AI draft + AI review + code check all passed
    note: str = ""
    corrections: list[str] = field(default_factory=list)


def _num(v: float) -> float | int:
    v = round(float(v), 2)
    return int(v) if v.is_integer() else v


_CODE = re.compile(r"\bid\b|code|\bref|n°|matricule|^num", re.I)


def row_title_column(df: pd.DataFrame) -> str | None:
    """Column whose values name each row (e.g. Product | Jan | Feb), or None for a plain list of records.

    It is the first column, or the second one when the first is only a code (Code | Product | Stock).
    """
    if len(df) < 2 or df.shape[1] < 2:
        return None
    position = 1 if _CODE.search(str(df.columns[0])) and df.shape[1] > 2 else 0
    col = df.columns[position]
    s = df[col].dropna()
    if _CODE.search(str(col)) or len(s) < 0.9 * len(df) or s.astype(str).str.strip().nunique() < len(s):
        return None
    if (s.map(etl._kind_of) == "text").mean() < 0.9 or s.astype(str).str.len().mean() > 60:
        return None
    others = [df[c].dropna().map(etl._kind_of) for c in df.columns[position + 1:]]
    numeric = sum(bool(len(k)) and (k == "number").mean() > 0.7 for k in others)
    return col if numeric >= 0.5 * len(others) else None


def sheet_facts(raw: pd.DataFrame, sheet: str, fname: str, all_sheets: list[str]) -> dict:
    """Everything the description may use, computed from the file."""
    totals = etl.total_rows_mask(raw)
    body = raw[~totals]
    clean, _ = etl.clean(raw, etl.CleaningOptions(missing_strategy="keep", remove_duplicates=False))
    periods = etl.detect_period_columns(raw)
    columns = []
    for col in raw.columns:
        info: dict = {"title": str(col)}
        if col not in clean:
            info["content"] = "empty column" if raw[col].isna().all() else "total column"
            columns.append(info)
            continue
        s = clean[col]
        values = s.dropna()
        if pd.api.types.is_datetime64_any_dtype(s) and len(values):
            info.update(content="dates", first=f"{values.min():%Y-%m-%d}", last=f"{values.max():%Y-%m-%d}")
        elif pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s) and len(values):
            info.update(content="numbers", min=_num(values.min()), max=_num(values.max()))
        else:
            uniques = values.astype(str).unique().tolist()
            info.update(content="text", distinct_values=len(uniques))
            info["values" if len(uniques) <= 12 else "examples"] = uniques[:12 if len(uniques) <= 12 else 3]
        missing = int(body[col].isna().sum())
        if missing:
            info["missing"] = missing
        columns.append(info)
    label = row_title_column(body)
    return {
        "file": fname, "sheet": sheet, "sheets_in_file": all_sheets,
        "text_above_table": raw.attrs.get("above", []),
        "has_column_titles": bool(raw.attrs.get("has_titles", True)),
        "data_rows": int(len(body)), "total_rows": int(totals.sum()),
        "duplicated_rows": int(body.duplicated().sum()),
        "column_count": int(raw.shape[1]), "columns": columns,
        "month_or_period_columns": [str(c) for c in periods],
        "row_title_column": None if label is None else str(label),
        "row_titles": [] if label is None else [str(v).strip() for v in body[label].dropna().tolist()],
    }


def dataset_facts(df: pd.DataFrame, info, titles: dict[str, str], import_log: pd.DataFrame) -> dict:
    """Facts about a saved dataset: structure, ranges, totals, main values and what was cleaned at import."""
    named = df.rename(columns=titles)
    if named.columns.duplicated().any():
        named = df
    roles = detect_roles(named)
    facts = sheet_facts(named, info.sheet_name or info.name, info.source_file or "", [info.sheet_name or info.name])
    facts.update(dataset=info.name, quality_score_at_import=info.quality_score,
                 imported_at=None if info.imported_at is None else f"{info.imported_at:%Y-%m-%d}")
    facts["all_rows_total"] = {m: _num(named[m].sum()) for m in roles.measures if not _NOT_ADDITIVE.search(str(m))}
    facts["all_rows_average"] = {m: _num(named[m].mean()) for m in roles.measures if named[m].notna().any()}
    facts["rows_per_value"] = {
        d: {str(k): int(v) for k, v in named[d].value_counts().head(8).items()}
        for d in roles.dimensions if 1 < named[d].nunique() <= 30}
    for c in facts["columns"]:
        if c["content"] == "text":
            c["real_values"] = int((named[c["title"]].dropna().astype(str).str.strip() != "Unknown").groupby(
                named[c["title"]]).any().sum())
    actions = import_log[import_log["log_type"] == "action"] if not import_log.empty else import_log
    facts["cleaning_done_at_import"] = [
        str(r.details) + (f" ({r.column_name})" if isinstance(r.column_name, str) else "")
        for r in actions.head(20).itertuples()]
    return facts


def facts_for_ai(facts: dict) -> str:
    """JSON sent to the AI: titles, ranges and a few sample values - never the rows themselves."""
    small = {**facts, "row_titles": facts["row_titles"][:15], "row_title_count": len(facts["row_titles"])}
    return json.dumps(small, ensure_ascii=False, default=str)


def local_description(facts: dict, note: str = "") -> SheetDescription:
    """Description computed without AI."""
    cols = facts["columns"]
    dates = next((c for c in cols if c["content"] == "dates"), None)
    numbers = [c["title"] for c in cols if c["content"] == "numbers"]
    labels = [c["title"] for c in cols if c["content"] == "text"]
    parts = [t("The sheet “{sheet}” is a table of {rows} data rows and {columns} columns.", sheet=facts["sheet"],
               rows=f"{facts['data_rows']:,}", columns=facts["column_count"])]
    if facts["text_above_table"]:
        parts.append(t("Its heading is “{heading}”.", heading=facts["text_above_table"][0]))
    if dates:
        parts.append(t("It covers {first} to {last} ({column}).", first=dates["first"], last=dates["last"],
                       column=dates["title"]))
    if numbers:
        parts.append(t("The figures are: {columns}.", columns=", ".join(numbers[:6])))
    if labels:
        parts.append(t("They can be analysed by: {columns}.", columns=", ".join(labels[:6])))
    text, meaning = " ".join(parts), {}
    for c in cols:
        if c["content"] == "dates":
            d = t("Dates from {first} to {last}", first=c["first"], last=c["last"])
        elif c["content"] == "numbers":
            d = t("Numbers from {min} to {max}", min=f"{c['min']:,}", max=f"{c['max']:,}")
        elif c["content"] == "text":
            d = t("Text") + " – " + (", ".join(c["values"]) if "values" in c else
                                     t("{n} different values", n=f"{c['distinct_values']:,}"))
        else:
            d = t(c["content"].capitalize())
        meaning[c["title"]] = d
    return SheetDescription(text, meaning, facts["has_column_titles"], facts["row_title_column"],
                            facts["row_titles"], note=note)


def _numbers(text: str) -> list[float]:
    out = []
    for token in _NUMBER.findall(text):
        digits = re.sub(r"[ \u00a0\u202f]", "", token)
        digits = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", digits).replace(",", ".")
        try:
            out.append(float(digits))
        except ValueError:
            continue
    return out


def unsupported_numbers(text: str, facts: dict) -> list[float]:
    """Numbers of the text that are not in the facts."""
    allowed = set(_numbers(facts_for_ai(facts))) | {float(len(facts["sheets_in_file"]))}
    for block in [facts["sheet"], facts["file"], *[c["title"] for c in facts["columns"]], *facts["text_above_table"]]:
        allowed |= {float(n) for n in re.findall(r"\d+", block)}
    for c in facts["columns"]:          # dates are written "2025-01-31": allow their year, month and day
        for key in ("first", "last"):
            allowed |= {float(n) for n in str(c.get(key, "")).split("-") if n}
    for n in re.findall(r"\d+", str(facts.get("imported_at") or "")):
        allowed.add(float(n))
    # a list written 1. 2. 3. is not a figure
    text = re.sub(r"(?m)^\s*\d+[.)]\s", "", text)
    return [n for n in _numbers(text) if not any(n == a or n == round(a) or n == round(a, 1) for a in allowed)]


def check(result: dict, facts: dict) -> list[str]:
    """Code verification of the AI text. Returns the list of errors (empty = correct)."""
    errors = []
    summary = result.get("summary")
    if not isinstance(summary, str) or len(summary.strip()) < 20:
        return ["The summary is missing."]
    titles = [c["title"] for c in facts["columns"]]
    given = [str(c.get("title")) for c in result.get("columns") or [] if isinstance(c, dict) and c.get("meaning")]
    missing, invented = [t for t in titles if t not in given], [t for t in given if t not in titles]
    if missing:
        errors.append(f"These column titles are not explained: {missing}")
    if invented:
        errors.append(f"These columns do not exist in the file: {invented}")
    bad = unsupported_numbers(summary, facts)
    if bad:
        errors.append(f"These numbers of the summary are not in the facts: {[f'{n:g}' for n in bad]}")
    return errors


def describe_sheet(assistant, facts: dict) -> SheetDescription:
    """Draft -> AI review -> code check (one more review if the code finds an error)."""
    data = facts_for_ai(facts)
    draft = assistant.describe_draft(data)
    result, errors, fixes = draft, check(draft, facts), []
    for _ in range(2):
        result = assistant.describe_review(data, result, errors)
        fixes += [str(x) for x in result.get("corrections") or []]
        errors = check(result, facts)
        if not errors:
            break
    if errors:
        return local_description(facts, t("The AI text did not pass the verification, so this description was "
                                          "computed directly from the file."))
    meaning = {str(c["title"]): str(c["meaning"]) for c in result["columns"]}
    return SheetDescription(result["summary"].strip(), {c["title"]: meaning[c["title"]] for c in facts["columns"]},
                            facts["has_column_titles"], facts["row_title_column"], facts["row_titles"],
                            checked=True, corrections=fixes)


def answer_about(assistant, question: str, facts: dict, history: list[dict] | None = None) -> tuple[str, bool]:
    """Answer a question about the sheet itself ("what is this Excel about?"). Returns (text, verified)."""
    data = facts_for_ai(facts)
    text = assistant.about_draft(question, data, history or [])
    for attempt in range(3):            # the AI corrects its text only when the code finds an error (saves AI quota)
        bad = unsupported_numbers(text, facts)
        if text and not bad:
            return text, True
        if attempt < 2:
            errors = [f"These numbers are not in the facts: {[f'{n:g}' for n in bad]}"] if bad else ["Empty answer."]
            text = assistant.about_review(question, data, text, errors)
    d = local_description(facts)
    return d.summary + "\n\n" + "\n".join(f"- **{t}**: {m}" for t, m in d.columns.items()), False
