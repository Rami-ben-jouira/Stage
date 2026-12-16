"""Business analysis engine: column roles, KPIs, time series, rankings and comparisons."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .i18n import t

FREQ_LABELS = {"D": "Day", "W": "Week", "M": "Month", "Q": "Quarter", "Y": "Year"}
AGG_LABELS = {"sum": "Total", "mean": "Average", "count": "Count", "max": "Maximum", "min": "Minimum"}

_ID_PATTERN = re.compile(r"((^|[\s_\-])id$|^n[°\s_]+(commande|order|facture|invoice|bon|client|ticket)|^id([\s_\-]|$)|code|^n[_\s]?o$|number|^num[\s_]|\bref\b|reference|"
                         r"phone|zip|postal|matricule|telephone|cin\b)", re.I)
_MEASURE_HINTS = re.compile(r"(revenue|sales|amount|total|profit|price|cost|qty|quantity|units|value|"
                            r"montant|chiffre|ventes|prix|quantite|quantité|benefice|marge|margin|expense|"
                            r"budget|salary|salaire)", re.I)


@dataclass
class ColumnRoles:
    dates: list[str] = field(default_factory=list)
    measures: list[str] = field(default_factory=list)
    dimensions: list[str] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)
    calculated: list[str] = field(default_factory=list)     # measures added by calc.augment (also in measures)

    @property
    def default_measure(self) -> str | None:
        if not self.measures:
            return None
        in_file = [m for m in self.measures if m not in self.calculated] or self.measures
        for hint in ("revenue", "chiffre", "sales", "ventes", "amount", "montant", "value", "valeur", "total",
                     "profit", "marge", "quantity", "quantite", "qty", "units", "salaire", "stock"):
            for m in in_file:
                if hint in m.lower():
                    return m
        return in_file[0]

    @property
    def default_dimension(self) -> str | None:
        for hint in ("product", "produit", "category", "categorie", "region", "ville", "customer", "client",
                     "department", "departement"):
            for d in self.dimensions:
                if hint in d.lower():
                    return d
        return self.dimensions[0] if self.dimensions else None


def detect_roles(df: pd.DataFrame) -> ColumnRoles:
    """Classify columns into dates, numeric measures, categorical dimensions and identifiers."""
    roles = ColumnRoles()
    n = max(len(df), 1)
    computed = df.attrs.get("calculated") or {}
    for col in df.columns:
        s = df[col]
        if col in computed:
            roles.measures.append(col)
            roles.calculated.append(col)
            continue
        nunique = s.nunique(dropna=True)
        if pd.api.types.is_datetime64_any_dtype(s):
            roles.dates.append(col)
        elif pd.api.types.is_bool_dtype(s):
            roles.dimensions.append(col)
        elif pd.api.types.is_numeric_dtype(s):
            is_int = pd.api.types.is_integer_dtype(s) or (s.dropna() % 1 == 0).all()
            looks_id = bool(_ID_PATTERN.search(str(col))) and not _MEASURE_HINTS.search(str(col))
            if looks_id or (is_int and nunique / n > 0.95 and n > 20 and s.is_monotonic_increasing):
                roles.identifiers.append(col)
            elif is_int and nunique <= 12 and re.search(r"(year|annee|année|month|mois|quarter|week)", str(col), re.I):
                roles.dimensions.append(col)
            else:
                roles.measures.append(col)
        else:
            if bool(_ID_PATTERN.search(str(col))) or (nunique / n > 0.9 and n > 20):
                roles.identifiers.append(col)
            else:
                roles.dimensions.append(col)
    return roles


# --------------------------------------------------------------------------- helpers
def aggregate(series: pd.Series, agg: str) -> float:
    if agg == "count":
        return float(series.count())
    if series.dropna().empty:
        return float("nan")
    return float(getattr(series, agg)())


def to_period(dates: pd.Series, freq: str) -> pd.Series:
    freq = {"Y": "Y", "Q": "Q", "M": "M", "W": "W", "D": "D"}.get(freq, "M")
    return dates.dt.to_period(freq).dt.start_time


def auto_freq(dates: pd.Series) -> str:
    d = dates.dropna()
    if d.empty:
        return "M"
    unique = pd.Series(sorted(d.dt.normalize().unique()))
    if len(unique) >= 2:
        gap = unique.diff().dt.days.median()   # data already at monthly / quarterly / yearly grain
        if gap >= 360:
            return "Y"
        if gap >= 85:
            return "Q"
        if gap >= 27:
            return "M"
    span_days = (d.max() - d.min()).days
    if span_days <= 62:
        return "D"
    if span_days <= 200:
        return "W"
    if span_days <= 365 * 4:
        return "M"
    return "Q"


def apply_filters(df: pd.DataFrame, date_col: str | None = None, date_range: tuple | None = None,
                  filters: dict[str, list] | None = None) -> pd.DataFrame:
    out = df
    if date_col and date_range and all(date_range):
        start, end = pd.Timestamp(date_range[0]), pd.Timestamp(date_range[1]) + pd.Timedelta(days=1)
        out = out[(out[date_col] >= start) & (out[date_col] < end)]
    for col, values in (filters or {}).items():
        if values:
            out = out[out[col].isin(values)]
    return out


# --------------------------------------------------------------------------- KPIs
@dataclass
class KPI:
    label: str
    value: float | str
    delta: float | None = None       # relative change (0.12 = +12%)
    help: str = ""
    fmt: str = "number"              # number | percent | text


def compute_kpis(df: pd.DataFrame, measure: str, date_col: str | None = None,
                 dimension: str | None = None, agg: str = "sum", freq: str = "M") -> list[KPI]:
    kpis: list[KPI] = []
    total = aggregate(df[measure], agg)
    delta = None
    if date_col and df[date_col].notna().any():
        ts = time_series(df, date_col, measure, freq=freq, agg=agg)
        if len(ts) >= 2:
            last, prev = ts[measure].iloc[-1], ts[measure].iloc[-2]
            delta = (last - prev) / abs(prev) if prev else None
            kpis.append(KPI(t("Last {period}", period=t(FREQ_LABELS.get(freq, 'period').lower())), float(last), delta,
                            t("{iloc} vs previous period", iloc=f"{ts['period'].iloc[-1]:%Y-%m-%d}")))
    kpis.insert(0, KPI(f"{t(AGG_LABELS.get(agg, agg.title()))} {measure}", total,
                       help=t("{agg} of {measure} over the selection", agg=t(AGG_LABELS.get(agg, agg)), measure=measure)))
    kpis.append(KPI(t("Records"), float(len(df)), help=t("Number of rows in the selection")))
    if dimension and dimension in df.columns and not df.empty:
        ranking = top_n(df, dimension, measure, n=1, agg=agg)
        if not ranking.empty:
            best = ranking.iloc[0]
            share = best[measure] / total if agg == "sum" and total else None
            kpis.append(KPI(t("Top {dimension}", dimension=dimension), str(best[dimension]),
                            help=f"{best[measure]:,.2f}" + (" " + t("({share} of total)", share=f'{share:.1%}') if share else ""),
                            fmt="text"))
    return kpis


def time_series(df: pd.DataFrame, date_col: str, measure: str, freq: str = "M", agg: str = "sum",
                by: str | None = None) -> pd.DataFrame:
    data = df.dropna(subset=[date_col]).copy()
    data["period"] = to_period(data[date_col], freq)
    keys = ["period"] + ([by] if by else [])
    out = data.groupby(keys, observed=True)[measure].agg(agg).reset_index()
    return out.sort_values(keys).reset_index(drop=True)


def partial_periods(df: pd.DataFrame, date_col: str, freq: str) -> tuple:
    """First and last periods when the dates of the data begin after, or stop before, the limits of the period."""
    d = df[date_col].dropna()
    if d.empty or freq == "D":
        return ()
    first, last = d.min().to_period(freq), d.max().to_period(freq)
    out = []
    if d.min().normalize() > first.start_time:
        out.append(first.start_time)
    if d.max().normalize() < last.end_time.normalize():
        out.append(last.start_time)
    return tuple(out)


def top_n(df: pd.DataFrame, dimension: str, measure: str, n: int = 10, agg: str = "sum",
          ascending: bool = False) -> pd.DataFrame:
    out = df.groupby(dimension, observed=True)[measure].agg(agg).reset_index()
    out = out.sort_values(measure, ascending=ascending).head(n).reset_index(drop=True)
    return out


def share_table(df: pd.DataFrame, dimension: str, measure: str, max_items: int = 8) -> pd.DataFrame:
    out = df.groupby(dimension, observed=True)[measure].sum().sort_values(ascending=False)
    if len(out) > max_items:
        others = out.iloc[max_items - 1:].sum()
        out = pd.concat([out.iloc[:max_items - 1], pd.Series({"Others": others})])
    res = out.reset_index()
    res.columns = [dimension, measure]
    total = res[measure].sum()
    res["share"] = res[measure] / total if total else 0
    return res


def trend_label(values: list[float]) -> str:
    diffs = np.diff([v for v in values if not pd.isna(v)])
    if len(diffs) == 0:
        return "stable"
    if (diffs > 0).all():
        return "increasing every period"
    if (diffs < 0).all():
        return "decreasing every period"
    first, last = values[0], values[-1]
    if first and abs(last - first) / abs(first) < 0.05:
        return "stable"
    return "overall increase" if last > first else "overall decrease"


def period_comparison(df: pd.DataFrame, date_col: str, measure: str, dimension: str,
                      freq: str = "M", agg: str = "sum", last_k: int | None = None) -> pd.DataFrame:
    """Per dimension value: first vs last period, change and trend shape."""
    ts = time_series(df, date_col, measure, freq=freq, agg=agg, by=dimension)
    if ts.empty:
        return pd.DataFrame()
    pivot = ts.pivot_table(index=dimension, columns="period", values=measure, aggfunc="sum", observed=True)
    pivot = pivot.reindex(sorted(pivot.columns), axis=1).fillna(0)
    if last_k:
        pivot = pivot.iloc[:, -last_k:]
    if pivot.shape[1] == 0:
        return pd.DataFrame()
    first_col, last_col = pivot.columns[0], pivot.columns[-1]
    rows = []
    for key, row in pivot.iterrows():
        values = row.tolist()
        first, last = values[0], values[-1]
        rows.append({
            dimension: key,
            "first_period": first_col,
            "first_value": first,
            "last_period": last_col,
            "last_value": last,
            "change": last - first,
            "change_pct": (last - first) / abs(first) if first else np.nan,
            "trend": trend_label(values),
            "total": float(np.nansum(values)),
        })
    return pd.DataFrame(rows).sort_values("total", ascending=False).reset_index(drop=True)


def pivot_heatmap(df: pd.DataFrame, dimension: str, date_col: str, measure: str, freq: str = "M",
                  agg: str = "sum", max_rows: int = 15) -> pd.DataFrame:
    ts = time_series(df, date_col, measure, freq=freq, agg=agg, by=dimension)
    if ts.empty:
        return pd.DataFrame()
    top = ts.groupby(dimension, observed=True)[measure].sum().nlargest(max_rows).index
    ts = ts[ts[dimension].isin(top)]
    return ts.pivot_table(index=dimension, columns="period", values=measure, aggfunc="sum", observed=True)


def describe_dataset(df: pd.DataFrame, roles: ColumnRoles) -> dict:
    info = {"rows": len(df), "columns": df.shape[1], "measures": roles.measures,
            "dimensions": roles.dimensions, "dates": roles.dates}
    if roles.dates:
        d = df[roles.dates[0]].dropna()
        if not d.empty:
            info["date_range"] = (d.min(), d.max())
    return info
