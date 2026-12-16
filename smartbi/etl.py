"""ETL: read Excel/CSV files, profile data quality, clean and transform data."""
from __future__ import annotations

import datetime as dt
import io
import re
import warnings
from dataclasses import asdict, dataclass, field
from typing import Any, BinaryIO

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------- reading
MONTHS = {
    "january": 1, "janvier": 1, "jan": 1, "janv": 1,
    "february": 2, "fevrier": 2, "février": 2, "feb": 2, "fev": 2, "fév": 2, "févr": 2,
    "march": 3, "mars": 3, "mar": 3,
    "april": 4, "avril": 4, "apr": 4, "avr": 4,
    "may": 5, "mai": 5,
    "june": 6, "juin": 6, "jun": 6,
    "july": 7, "juillet": 7, "jul": 7, "juil": 7,
    "august": 8, "aout": 8, "août": 8, "aug": 8,
    "september": 9, "septembre": 9, "sep": 9, "sept": 9,
    "october": 10, "octobre": 10, "oct": 10,
    "november": 11, "novembre": 11, "nov": 11,
    "december": 12, "decembre": 12, "décembre": 12, "dec": 12, "déc": 12,
}


def _detect_header_row(raw: pd.DataFrame, max_scan: int = 15) -> int:
    """Return the index of the most likely header row (skips title/blank rows)."""
    if raw.empty:
        return 0
    counts = raw.head(max_scan).notna().sum(axis=1)
    widest = counts.max()
    for idx, row in raw.head(max_scan).iterrows():
        values = row.dropna()
        if len(values) == 0 or len(values) < 0.6 * widest:
            continue
        text_share = sum(isinstance(v, str) for v in values) / len(values)
        if text_share >= 0.6:
            return int(idx)
    return 0


def _kind_of(v: Any) -> str:
    """'number', 'date' or 'text' for one cell, also when numbers/dates are stored as text."""
    if isinstance(v, (pd.Timestamp, dt.datetime, dt.date)):
        return "date"
    if isinstance(v, (int, float, np.number)) and not isinstance(v, bool):
        return "number"
    text = str(v).strip()
    if re.fullmatch(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}([ T][\d:.]+)?", text):
        return "date"
    return "number" if re.fullmatch(r"[-+]?[\d\s.,\u00a0\u202f]*\d[\s%€$]*", text) else "text"


def has_column_titles(raw: pd.DataFrame, header_idx: int) -> bool:
    """False when the 'header' row is really a data row (the sheet has no column titles)."""
    body = raw.iloc[header_idx + 1:header_idx + 40]
    if body.empty:
        return True
    data_like = 0
    for col in raw.columns:
        cell, below = raw.at[header_idx, col], body[col].dropna()
        if pd.isna(cell) or below.empty:
            continue
        kinds = below.map(_kind_of).value_counts(normalize=True)
        main = kinds.index[0] if kinds.iloc[0] >= 0.7 else "mixed"
        kind = _kind_of(cell)
        if kind == "text" and main in ("number", "date"):
            return True                       # a word above numbers: a real title
        if kind != "text" and kind == main:
            year = kind == "number" and re.fullmatch(r"(19|20)\d{2}(\.0)?", str(cell).strip())
            years_below = below.map(lambda v: bool(re.fullmatch(r"(19|20)\d{2}(\.0)?", str(v).strip()))).mean() > 0.7
            if not year or years_below:       # 2023 | 2024 | 2025 above amounts are titles
                data_like += 1
    return data_like == 0


def _frame_from_raw(raw: pd.DataFrame) -> pd.DataFrame:
    raw = raw.dropna(how="all").dropna(axis=1, how="all")
    if raw.empty:
        return pd.DataFrame()
    raw = raw.reset_index(drop=True)
    header_idx = _detect_header_row(raw)
    has_titles = has_column_titles(raw, header_idx)
    above = [" ".join(str(v).strip() for v in row.dropna()) for _, row in raw.iloc[:header_idx].iterrows()]
    header = []
    for i, v in enumerate(raw.iloc[header_idx].tolist()):
        if not has_titles:
            header.append(f"Column_{i + 1}")
        elif isinstance(v, pd.Timestamp):
            header.append(v.strftime("%Y-%m"))
        elif v is None or (isinstance(v, float) and np.isnan(v)):
            header.append(f"Column_{i + 1}")
        else:
            header.append(str(v).strip())
    df = raw.iloc[header_idx + (1 if has_titles else 0):].copy()
    df.columns = header
    df = df.reset_index(drop=True).infer_objects()
    df.attrs = {"has_titles": has_titles, "above": above}
    return df


def read_file(file: str | BinaryIO, filename: str | None = None) -> dict[str, pd.DataFrame]:
    """Read an Excel workbook (every sheet) or a CSV file into DataFrames.

    Title rows above the real header are detected and skipped automatically.
    """
    name = (filename or getattr(file, "name", "") or str(file)).lower()
    if isinstance(file, (bytes, bytearray)):
        file = io.BytesIO(file)
    if name.endswith(".csv"):
        raw = pd.read_csv(file, header=None, sep=None, engine="python")
        frames = {"CSV": raw}
    else:
        frames = pd.read_excel(file, sheet_name=None, header=None)
    result = {}
    for sheet, raw in frames.items():
        df = _frame_from_raw(raw)
        if not df.empty:
            result[str(sheet)] = df
    return result


_TOTAL_LABEL = re.compile(r"^\s*(grand\s+)?(total|totaux|sous[-\s]?total|sub[-\s]?total|somme|sum)\b", re.I)


def total_rows_mask(df: pd.DataFrame) -> pd.Series:
    """Rows that are Excel summary lines ('Total', 'Sous-total', 'Somme'...) in a text column."""
    mask = pd.Series(False, index=df.index)
    for col in df.columns[:3]:
        s = df[col]
        if s.dtype == object:
            mask |= s.map(lambda v: isinstance(v, str) and bool(_TOTAL_LABEL.match(v)))
    return mask


def total_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if _TOTAL_LABEL.match(str(c))]


# --------------------------------------------------------------------------- profiling
@dataclass
class QualityIssue:
    category: str          # missing | duplicates | type | inconsistency | outlier | empty | negative
    severity: str          # high | medium | low
    column: str | None
    details: str
    affected_rows: int = 0

    def as_log(self) -> dict[str, Any]:
        d = asdict(self)
        d["log_type"] = "issue"
        return d


@dataclass
class QualityReport:
    rows: int
    columns: int
    issues: list[QualityIssue] = field(default_factory=list)
    column_summary: pd.DataFrame | None = None

    @property
    def score(self) -> float:
        """0-100 quality score, penalising issues by severity and size."""
        if self.rows == 0:
            return 0.0
        weights = {"high": 1.0, "medium": 0.5, "low": 0.2}
        penalty = 0.0
        for issue in self.issues:
            share = min(1.0, issue.affected_rows / max(self.rows, 1))
            penalty += weights.get(issue.severity, 0.3) * (2 + 40 * share)
        return round(max(0.0, 100.0 - penalty), 1)

    def issues_frame(self) -> pd.DataFrame:
        if not self.issues:
            return pd.DataFrame(columns=["severity", "category", "column", "details", "affected_rows"])
        return pd.DataFrame([
            {"severity": i.severity, "category": i.category, "column": i.column,
             "details": i.details, "affected_rows": i.affected_rows}
            for i in self.issues
        ])


def _numeric_like(series: pd.Series) -> pd.Series:
    """Parse text such as '1 200,50 €' or '$1,200.50' into numbers (NaN when impossible)."""
    s = series.astype(str).str.strip()
    s = s.str.replace(r"[\s €$£%]|MAD|TND|DT|EUR|USD", "", regex=True)
    # "1.234,56" or "1234,56" -> European format
    euro = s.str.contains(r",\d{1,2}$", regex=True) & ~s.str.contains(r"\.\d{1,2}$", regex=True)
    s = s.where(~euro, s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False))
    s = s.str.replace(",", "", regex=False)
    return pd.to_numeric(s, errors="coerce")


def _date_like(series: pd.Series) -> pd.Series:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.to_datetime(series, errors="coerce", format="mixed", dayfirst=False)


def _looks_like_dates(series: pd.Series) -> bool:
    s = series.dropna().astype(str)
    if s.empty:
        return False
    sample = s.head(200)
    return sample.str.contains(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", regex=True).mean() > 0.8


def profile(df: pd.DataFrame) -> QualityReport:
    """Detect missing values, duplicates, type problems, inconsistent labels and outliers."""
    report = QualityReport(rows=len(df), columns=df.shape[1])
    issues = report.issues
    n = len(df)
    summary_rows = []

    empty_rows = int(df.isna().all(axis=1).sum())
    if empty_rows:
        issues.append(QualityIssue("empty", "low", None, f"{empty_rows} completely empty rows", empty_rows))

    totals = int(total_rows_mask(df).sum())
    if totals:
        issues.append(QualityIssue("total_rows", "high", None,
                                   f"{totals} summary row(s) such as 'Total' mixed with the data "
                                   f"(would be counted twice)", totals))

    try:
        dupes = int(df.duplicated().sum())
    except TypeError:
        dupes = int(df.astype(str).duplicated().sum())
    if dupes:
        issues.append(QualityIssue("duplicates", "high" if dupes / max(n, 1) > 0.05 else "medium", None,
                                   f"{dupes} duplicated rows", dupes))

    # per-column checks ignore empty lines and summary rows (already reported above)
    body = df[~df.isna().all(axis=1) & ~total_rows_mask(df)].infer_objects()
    n = len(body)
    for col in body.columns:
        s = body[col]
        missing = int(s.isna().sum())
        kind = "numeric" if pd.api.types.is_numeric_dtype(s) else (
            "date" if pd.api.types.is_datetime64_any_dtype(s) else "text")
        summary_rows.append({
            "column": col, "type": kind, "missing": missing,
            "missing_%": round(100 * missing / max(n, 1), 1), "unique": int(s.nunique(dropna=True)),
        })

        if missing == n and n > 0:
            issues.append(QualityIssue("empty", "medium", col, "Column is completely empty", n))
            continue
        if missing:
            pct = missing / max(n, 1)
            sev = "high" if pct > 0.2 else "medium" if pct > 0.05 else "low"
            issues.append(QualityIssue("missing", sev, col, f"{missing} missing values ({pct:.1%})", missing))

        non_null = s.dropna()
        if kind == "text" and not non_null.empty:
            # numbers stored as text
            as_num = _numeric_like(non_null)
            num_share = as_num.notna().mean()
            if num_share >= 0.8:
                bad = int(as_num.isna().sum())
                text_nums = int((~non_null.map(lambda v: isinstance(v, (int, float, np.number)))).sum())
                if text_nums:
                    issues.append(QualityIssue("type", "medium", col,
                                               f"Numeric column with {text_nums} values stored as text"
                                               + (f", {bad} not convertible" if bad else ""), text_nums))
                continue
            is_real_date = non_null.map(lambda v: isinstance(v, (pd.Timestamp, dt.datetime, dt.date)))
            if is_real_date.mean() > 0.5 or _looks_like_dates(non_null):
                as_text = non_null[~is_real_date]
                parsed = _date_like(as_text) if len(as_text) else pd.Series(dtype="datetime64[ns]")
                bad = int(parsed.isna().sum())
                if len(as_text):
                    issues.append(QualityIssue("type", "low" if not bad else "medium", col,
                                               f"{len(as_text)} dates stored as text"
                                               + (f" ({bad} invalid)" if bad else ""), int(len(as_text))))
                continue
            # inconsistent labels: same value with different case / spacing
            str_vals = non_null.astype(str)
            norm = str_vals.str.strip().str.lower().str.replace(r"\s+", " ", regex=True)
            variants = str_vals.groupby(norm).nunique()
            inconsistent = variants[variants > 1]
            if len(inconsistent):
                in_groups = norm.isin(inconsistent.index)
                dominant = str_vals[in_groups].groupby(norm[in_groups]).agg(lambda v: v.value_counts().index[0])
                affected = int((str_vals[in_groups] != norm[in_groups].map(dominant)).sum())
                examples = ", ".join(
                    "/".join(sorted(str_vals[norm == k].unique())[:3]) for k in inconsistent.index[:3]
                )
                issues.append(QualityIssue("inconsistency", "medium", col,
                                           f"{len(inconsistent)} labels written in several ways (e.g. {examples})",
                                           affected))
        elif kind == "numeric" and len(non_null) >= 8:
            q1, q3 = non_null.quantile([0.25, 0.75])
            iqr = q3 - q1
            if iqr > 0:
                outliers = int(((non_null < q1 - 3 * iqr) | (non_null > q3 + 3 * iqr)).sum())
                # many "outliers" = a skewed distribution, not isolated abnormal values
                if 0 < outliers <= 0.02 * len(non_null):
                    issues.append(QualityIssue("outlier", "low", col,
                                               f"{outliers} extreme values (outside 3×IQR)", outliers))
            negatives = int((non_null < 0).sum())
            if 0 < negatives < 0.05 * len(non_null):
                issues.append(QualityIssue("negative", "medium", col,
                                           f"{negatives} negative values in a mostly positive column", negatives))

    report.column_summary = pd.DataFrame(summary_rows)
    return report


# --------------------------------------------------------------------------- period (wide) columns
def parse_period_label(label: Any, default_year: int) -> pd.Timestamp | None:
    """Interpret a column header such as 'January', 'Févr 2025', '2025-03' or 'Q1' as a date."""
    if isinstance(label, (pd.Timestamp,)):
        return label.normalize()
    text = str(label).strip().lower().replace(".", "")
    if not text:
        return None
    m = re.fullmatch(r"(\d{4})[-/ _](\d{1,2})", text)
    if m and 1 <= int(m.group(2)) <= 12:
        return pd.Timestamp(int(m.group(1)), int(m.group(2)), 1)
    m = re.fullmatch(r"(\d{1,2})[-/ _](\d{4})", text)
    if m and 1 <= int(m.group(1)) <= 12:
        return pd.Timestamp(int(m.group(2)), int(m.group(1)), 1)
    m = re.fullmatch(r"([a-zéûè]+)[-/ _]?(\d{4})?", text)
    if m and m.group(1) in MONTHS:
        year = int(m.group(2)) if m.group(2) else default_year
        return pd.Timestamp(year, MONTHS[m.group(1)], 1)
    m = re.fullmatch(r"(?:q|t)([1-4])[-/ _]?(\d{4})?", text)
    if m:
        year = int(m.group(2)) if m.group(2) else default_year
        return pd.Timestamp(year, 3 * int(m.group(1)) - 2, 1)
    return None


def detect_period_columns(df: pd.DataFrame, default_year: int | None = None) -> list[str]:
    year = default_year or pd.Timestamp.today().year
    cols = [c for c in df.columns if parse_period_label(c, year) is not None]
    return cols if len(cols) >= 2 else []


def unpivot_periods(df: pd.DataFrame, period_cols: list[str], default_year: int,
                    value_name: str = "Value") -> pd.DataFrame:
    """Wide -> long: one row per (entity, period). Adds a real 'Period' date column."""
    id_cols = [c for c in df.columns if c not in period_cols]
    long = df.melt(id_vars=id_cols, value_vars=period_cols, var_name="Period_Label", value_name=value_name)
    long["Period"] = long["Period_Label"].map(lambda c: parse_period_label(c, default_year))
    long[value_name] = _numeric_like(long[value_name]) if long[value_name].dtype == object else long[value_name]
    ordered = id_cols + ["Period", "Period_Label", value_name]
    return long[ordered].sort_values(id_cols + ["Period"] if id_cols else ["Period"]).reset_index(drop=True)


# --------------------------------------------------------------------------- cleaning
@dataclass
class CleaningOptions:
    trim_whitespace: bool = True
    drop_empty: bool = True
    remove_total_rows: bool = True
    remove_duplicates: bool = True
    convert_types: bool = True
    harmonize_labels: bool = True
    missing_strategy: str = "fill"     # keep | drop_rows | fill
    unpivot_periods: bool = False
    period_columns: list[str] = field(default_factory=list)
    period_year: int = field(default_factory=lambda: pd.Timestamp.today().year)
    value_name: str = "Value"
    # correction groups the user chose NOT to fix automatically: {(category, column)}; column None = row-level
    disabled: set = field(default_factory=set)

    def enabled(self, category: str, column: Any = None) -> bool:
        return (category, column) not in self.disabled


def _action(category: str, details: str, column: str | None = None, rows: int = 0) -> dict[str, Any]:
    return {"log_type": "action", "category": category, "column": column, "details": details,
            "affected_rows": rows}


GROUP_LABELS = {
    "total_rows": "Remove summary rows (Total / Somme)",
    "empty": "Remove empty rows",
    "empty_column": "Remove empty column",
    "total_column": "Remove summary column (Total)",
    "whitespace": "Trim extra spaces",
    "reshape": "Turn period columns into rows",
    "type": "Fix data type",
    "inconsistency": "Harmonize label spellings",
    "duplicates": "Remove duplicated rows",
    "missing": "Fill missing values",
    "missing_rows": "Drop rows with missing values",
}
REMOVED = "— row removed —"


def _display(v: Any) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NaT:
        return "(empty)"
    if isinstance(v, (pd.Timestamp, dt.datetime)):
        return v.strftime("%Y-%m-%d") if (v.hour, v.minute, v.second) == (0, 0, 0) else str(v)
    if isinstance(v, str):
        return repr(v) if v != v.strip() or "  " in v else v
    if isinstance(v, (float, np.floating)) and float(v).is_integer():
        return f"{int(v)}"
    return str(v)


def _row_summary(row: pd.Series, n: int = 5) -> str:
    values = [_display(v) for v in row.tolist() if not (v is None or (isinstance(v, float) and np.isnan(v)))]
    return " | ".join(values[:n]) + (" | …" if len(values) > n else "") if values else "(empty row)"


MAX_CONTEXT_ROWS = 200


@dataclass
class BeforeAfter:
    """The rows touched by one correction, just before and just after it, as display text."""
    before: pd.DataFrame
    after: pd.DataFrame
    changed_before: list       # columns whose cells changed (to highlight)
    changed_after: list


def clean_with_changes(df: pd.DataFrame, options: CleaningOptions | None = None,
                       contexts: dict | None = None) -> tuple[pd.DataFrame, list[dict], pd.DataFrame]:
    """Cleaning pipeline that also returns every individual change.

    Returns (cleaned frame, action log, changes) where changes has one line per modified cell or removed row:
    category, column, row (1-based row number in the source data), before, after.
    If `contexts` is given, it is filled with {(category, column): BeforeAfter}.
    """
    opt = options or CleaningOptions()
    out = df.copy()
    log: list[dict] = []
    changes: list[dict] = []

    def keep(cat, col, before, after, changed_before, changed_after):
        if contexts is None:
            return
        shown = []
        for frame in (before, after):
            text = frame.head(MAX_CONTEXT_ROWS).astype(object).apply(lambda s: s.map(_display))
            text.insert(0, "Row", [int(i) + 1 for i in text.index], allow_duplicates=True)
            shown.append(text.reset_index(drop=True))
        contexts[(cat, col)] = BeforeAfter(*shown, list(changed_before), list(changed_after))

    def cells(cat, col, idx, before, after):
        if contexts is not None:
            top = idx[:MAX_CONTEXT_ROWS]
            old = out.loc[top].astype(object)
            new = old.copy()
            new[col] = pd.Series(list(after)[:len(top)], index=top, dtype=object)
            if cat == "type":       # "1200" stored as text looks like 1200: say it
                old[col] = old[col].map(lambda v: f"'{v}' (text)" if isinstance(v, str) else v)
            keep(cat, col, old, new, [col], [col])
        for i, b, a in zip(idx, before, after):
            shown = f"'{b}' (text)" if cat == "type" and isinstance(b, str) else _display(b)
            changes.append({"category": cat, "column": col, "row": int(i) + 1 if isinstance(i, (int, np.integer)) else i,
                            "before": shown, "after": _display(a)})

    def rows(cat, frame, column=None):
        if contexts is not None:
            gone = frame.head(MAX_CONTEXT_ROWS).astype(object).copy()
            gone.loc[:, :] = ""
            gone.iloc[:, 0] = REMOVED
            keep(cat, column, frame, gone, frame.columns, frame.columns)
        for i, r in frame.iterrows():
            changes.append({"category": cat, "column": column, "row": int(i) + 1 if isinstance(i, (int, np.integer)) else i,
                            "before": _row_summary(r), "after": REMOVED})

    if opt.remove_total_rows and opt.enabled("total_rows"):
        mask = total_rows_mask(out)
        if mask.any():
            rows("total_rows", out[mask])
            out = out[~mask]
            log.append(_action("total_rows", f"Removed {int(mask.sum())} summary row(s) (Total / Somme)",
                               rows=int(mask.sum())))

    if opt.drop_empty:
        empty_rows = out.isna().all(axis=1)
        if empty_rows.any() and opt.enabled("empty"):
            rows("empty", out[empty_rows])
            out = out[~empty_rows]
            log.append(_action("empty", f"Removed {int(empty_rows.sum())} empty rows", rows=int(empty_rows.sum())))
        for col in [c for c in out.columns if out[c].isna().all()]:
            if opt.enabled("empty_column", col):
                changes.append({"category": "empty_column", "column": col, "row": None,
                                "before": "(column with no value)", "after": "— column removed —"})
                keep("empty_column", col, out, out.drop(columns=col), [col], [])
                out = out.drop(columns=col)
                log.append(_action("empty", "Removed empty column", col))

    if opt.trim_whitespace:
        for col in out.columns:
            if out[col].dtype != object or not opt.enabled("whitespace", col):
                continue
            mask = out[col].map(lambda v: isinstance(v, str))
            if mask.any():
                original = out.loc[mask, col]
                stripped = original.str.strip().str.replace(r"\s+", " ", regex=True)
                diff = stripped != original
                if diff.any():
                    cells("whitespace", col, original.index[diff], original[diff], stripped[diff].replace("", np.nan))
                    out.loc[mask, col] = stripped.replace("", np.nan)
                    log.append(_action("whitespace", f"Trimmed spaces in {int(diff.sum())} values", col, int(diff.sum())))

    if opt.unpivot_periods and opt.period_columns and opt.enabled("reshape"):
        cols = [c for c in opt.period_columns if c in out.columns]
        if len(cols) >= 2:
            before = len(out)
            redundant = [c for c in total_columns(out) if c not in cols and opt.enabled("total_column", c)]
            if redundant:
                for c in redundant:
                    changes.append({"category": "total_column", "column": c, "row": None,
                                    "before": "(summary column)", "after": "— column removed —"})
                    keep("total_column", c, out, out.drop(columns=c), [c], [])
                out = out.drop(columns=redundant)
                log.append(_action("total_rows", f"Dropped summary column(s) {', '.join(map(str, redundant))} "
                                                 f"(recomputed from the periods)"))
            wide = out
            out = unpivot_periods(out, cols, opt.period_year, opt.value_name)
            keep("reshape", None, wide, out, cols, [c for c in out.columns if c not in wide.columns])
            changes.append({"category": "reshape", "column": None, "row": None,
                            "before": f"{before} rows × {len(cols)} period columns ({cols[0]} … {cols[-1]})",
                            "after": f"{len(out)} rows with Period + {opt.value_name}"})
            log.append(_action("reshape", f"Unpivoted {len(cols)} period columns into rows "
                                          f"({before} → {len(out)} rows)"))

    if opt.convert_types:
        for col in out.columns:
            s = out[col]
            if s.dtype != object or not opt.enabled("type", col):
                continue
            non_null = s.dropna()
            if non_null.empty:
                continue
            as_num = _numeric_like(non_null)
            text_mask = s.map(lambda v: isinstance(v, str))
            if as_num.notna().mean() >= 0.8:
                bad = int(as_num.isna().sum())
                converted = _numeric_like(s).where(s.notna())
                cells("type", col, s.index[text_mask], s[text_mask], converted[text_mask])
                out[col] = converted
                log.append(_action("type", "Converted to number" + (f" ({bad} invalid values set to empty)" if bad else ""),
                                   col, int(text_mask.sum())))
                continue
            if _looks_like_dates(non_null) or non_null.map(lambda v: isinstance(v, (pd.Timestamp, dt.datetime))).mean() > 0.5:
                parsed = _date_like(s)
                cells("type", col, s.index[text_mask], s[text_mask], parsed[text_mask])
                out[col] = parsed
                bad = int(parsed[s.notna()].isna().sum())
                log.append(_action("type", "Converted to date" + (f" ({bad} invalid values set to empty)" if bad else ""),
                                   col, int(text_mask.sum())))
        # whole floats without missing values -> integers
        for col in out.select_dtypes(include="float").columns:
            s = out[col].dropna()
            if not s.empty and (s % 1 == 0).all() and s.abs().max() < 2**31 and out[col].isna().sum() == 0:
                out[col] = out[col].astype("int64")

    if opt.harmonize_labels:
        for col in out.columns:
            if out[col].dtype != object or not opt.enabled("inconsistency", col):
                continue
            s = out[col].dropna().astype(str)
            if s.empty:
                continue
            norm = s.str.strip().str.lower()
            mapping: dict[str, str] = {}
            for key, grp in s.groupby(norm):
                if grp.nunique() > 1:
                    variants = grp.value_counts()
                    # prefer the most frequent "Proper"-looking spelling
                    best = max(variants.index, key=lambda v: (variants[v], v[:1].isupper(), not v.isupper()))
                    for v in variants.index:
                        if v != best:
                            mapping[v] = best
            if mapping:
                hit = out[col].isin(mapping.keys())
                cells("inconsistency", col, out.index[hit], out.loc[hit, col], out.loc[hit, col].map(mapping))
                out[col] = out[col].replace(mapping)
                log.append(_action("inconsistency", f"Harmonized {len(mapping)} label variants", col, int(hit.sum())))

    if opt.remove_duplicates and opt.enabled("duplicates"):
        try:
            dup = out.duplicated()
        except TypeError:
            dup = out.astype(str).duplicated()
        if dup.any():
            rows("duplicates", out[dup])
            out = out[~dup]
            log.append(_action("duplicates", f"Removed {int(dup.sum())} duplicated rows", rows=int(dup.sum())))

    if opt.missing_strategy == "drop_rows" and opt.enabled("missing_rows"):
        incomplete = out.isna().any(axis=1)
        if incomplete.any():
            rows("missing_rows", out[incomplete])
            out = out[~incomplete]
            log.append(_action("missing", f"Dropped {int(incomplete.sum())} rows with missing values",
                               rows=int(incomplete.sum())))
    elif opt.missing_strategy == "fill":
        for col in out.columns:
            s = out[col]
            missing_mask = s.isna()
            if not missing_mask.any() or not opt.enabled("missing", col):
                continue
            if pd.api.types.is_datetime64_any_dtype(s):
                continue  # never invent dates
            if pd.api.types.is_numeric_dtype(s):
                fill = float(s.median()) if s.notna().any() else 0.0
                label = f"median ({fill:g})"
            else:
                fill, label = "Unknown", "'Unknown'"
            cells("missing", col, s.index[missing_mask], s[missing_mask], [fill] * int(missing_mask.sum()))
            out[col] = s.fillna(fill)
            log.append(_action("missing", f"Filled {int(missing_mask.sum())} missing values with {label}", col,
                               int(missing_mask.sum())))

    out = out.reset_index(drop=True)
    changes_df = pd.DataFrame(changes, columns=["category", "column", "row", "before", "after"])
    changes_df["row"] = changes_df["row"].astype("Int64")
    return out, log, changes_df


def clean(df: pd.DataFrame, options: CleaningOptions | None = None) -> tuple[pd.DataFrame, list[dict]]:
    """Apply the cleaning pipeline. Returns the cleaned frame and a log of actions taken."""
    out, log, _ = clean_with_changes(df, options)
    return out, log


def correction_groups(changes: pd.DataFrame) -> list[dict]:
    """Summarize changes into groups the user can accept or refuse: one per (category, column)."""
    if changes.empty:
        return []
    groups = []
    order = list(GROUP_LABELS)
    keyed = changes.assign(_col=changes["column"].map(lambda c: "\x00" if c is None or c != c else str(c)))
    for (cat, colkey), grp in keyed.groupby(["category", "_col"], sort=False):
        column = None if colkey == "\x00" else grp["column"].iloc[0]
        groups.append({"category": cat, "column": column, "label": GROUP_LABELS.get(cat, cat),
                       "count": int(len(grp)), "changes": grp.drop(columns="_col").reset_index(drop=True)})
    return sorted(groups, key=lambda g: (order.index(g["category"]) if g["category"] in order else 99,
                                         str(g["column"])))
