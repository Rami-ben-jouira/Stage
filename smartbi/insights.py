"""Intelligent analysis: anomaly detection, automatic insights and recommendations.

Everything here is deterministic and computed from the data, so it works without
the AI. The LLM is only used afterwards to turn these facts into prose.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import analysis as an
from .i18n import t, tdate


@dataclass
class Insight:
    kind: str          # trend | ranking | concentration | anomaly | momentum | margin
    severity: str      # positive | negative | warning | info
    title: str
    text: str
    subject: str | None = None
    value: float | None = None


@dataclass
class Recommendation:
    priority: str      # high | medium | low
    text: str
    reason: str


def _fmt(v: float) -> str:
    if v is None or pd.isna(v):
        return "n/a"
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:,.2f}M"
    if abs(v) >= 10_000:
        return f"{v / 1_000:,.1f}k"
    return f"{v:,.2f}".rstrip("0").rstrip(".") if v % 1 else f"{v:,.0f}"


# --------------------------------------------------------------------------- anomalies
def detect_anomalies(series: pd.DataFrame, value_col: str, period_col: str = "period",
                     threshold: float = 3.0, min_points: int = 6, min_deviation: float = 0.2,
                     partial: tuple = ()) -> pd.DataFrame:
    """Flag the periods that are really unusual. Two independent methods must agree:

    1. compared with its neighbours: robust z-score (median / MAD) around the rolling median;
    2. compared with the whole series: outside the usual spread (Tukey's fences, 1.5 x IQR) around its trend.

    ``partial``: first / last periods that the data covers only in part; a low value there is not a drop.
    """
    s = series[[period_col, value_col]].dropna().sort_values(period_col).reset_index(drop=True)
    if len(s) < min_points:
        return pd.DataFrame(columns=[period_col, value_col, "expected", "deviation_pct", "score", "direction"])
    values = s[value_col].astype(float)
    # trend-aware baseline: rolling median of neighbouring periods
    baseline = values.rolling(5, center=True, min_periods=3).median()
    resid = values - baseline
    # when most values are identical the MAD is 0: the mean deviation is used (a standard deviation would be inflated by
    # the unusual point itself and would hide it)
    mad = np.median(np.abs(resid - np.median(resid))) or .845 * np.mean(np.abs(resid)) or 1.0
    score = 0.6745 * resid / mad
    out = s.assign(expected=baseline, score=score)
    out["deviation_pct"] = (out[value_col] - out["expected"]) / out["expected"].abs().replace(0, np.nan)
    flagged = out[(out["score"].abs() >= threshold) & (out["deviation_pct"].abs() >= min_deviation)
                  & _outside_usual_spread(values)].copy()
    flagged["direction"] = np.where(flagged["score"] > 0, "spike", "drop")
    flagged = flagged[~((flagged["direction"] == "drop") & flagged[period_col].isin(list(partial)))]
    return flagged.reset_index(drop=True)


def _outside_usual_spread(values: pd.Series) -> pd.Series:
    y = values.to_numpy(dtype=float)
    x = np.arange(len(y))
    if len(y) <= 800:                   # slope that a few extreme points cannot change (Theil-Sen)
        i, j = np.triu_indices(len(y), 1)
        slope = np.median((y[j] - y[i]) / (x[j] - x[i]))
    else:
        slope = np.polyfit(x, y, 1)[0]
    rest = y - slope * x
    q1, q3 = np.percentile(rest, [25, 75])
    margin = 1.5 * (q3 - q1)
    return pd.Series((rest > q3 + margin) | (rest < q1 - margin), index=values.index)


# --------------------------------------------------------------------------- insights
def generate_insights(df: pd.DataFrame, measure: str, date_col: str | None = None,
                      dimension: str | None = None, freq: str = "M", agg: str = "sum") -> list[Insight]:
    insights: list[Insight] = []
    if df.empty or measure not in df.columns:
        return insights

    total = an.aggregate(df[measure], agg)
    ts = pd.DataFrame()
    if date_col:
        ts = an.time_series(df, date_col, measure, freq=freq, agg=agg)

    # 1. Overall trend
    if len(ts) >= 3:
        y = ts[measure].to_numpy(dtype=float)
        x = np.arange(len(y))
        slope = np.polyfit(x, y, 1)[0]
        mean = np.mean(y) or 1
        rel = slope / abs(mean)
        first, last = y[0], y[-1]
        change = (last - first) / abs(first) if first else np.nan
        period_name = t(an.FREQ_LABELS.get(freq, "period").lower())
        if abs(rel) < 0.01:
            insights.append(Insight("trend", "info", t("{measure} is stable", measure=measure),
                                    t("{measure} stays roughly flat over {n} periods (average "
                                      "{mean} per {period_name}).",
                                      measure=measure, n=len(y), mean=_fmt(mean),
                                      period_name=period_name), value=rel))
        else:
            up = rel > 0
            insights.append(Insight(
                "trend", "positive" if up else "negative",
                t("{measure} is growing", measure=measure) if up else t("{measure} is declining", measure=measure),
                t("The trend of {measure} is {x}: about {x2}{rel} per {period_name} on average", measure=measure,
                  x=(t("upward") if up else t("downward")), x2=('+' if up else ''), rel=f'{rel:.1%}',
                  period_name=period_name)
                + (t(", from {first} to {last} ({change})", first=_fmt(first), last=_fmt(last),
                     change=f'{change:+.1%}') if not pd.isna(change) else "") + ".",
                value=rel))

        # 2. Momentum: last period vs previous and vs same period last year
        last_p, prev_p = ts[measure].iloc[-1], ts[measure].iloc[-2]
        if prev_p:
            mom = (last_p - prev_p) / abs(prev_p)
            if abs(mom) >= 0.1:
                insights.append(Insight(
                    "momentum", "positive" if mom > 0 else "negative",
                    t("Last {period_name}: {mom}", period_name=period_name, mom=f'{mom:+.1%}'),
                    t("{measure} for {iloc} was {last_p}, {x} {mom} versus the previous {period_name} "
                      "({prev_p}).", measure=measure, iloc=tdate(ts['period'].iloc[-1]),
                      last_p=_fmt(last_p), x=(t("up") if mom > 0 else t("down")), mom=f'{abs(mom):.1%}',
                      period_name=period_name, prev_p=_fmt(prev_p)),
                    value=mom))
        if freq == "M" and len(ts) >= 13:
            yoy_prev = ts[measure].iloc[-13]
            if yoy_prev:
                yoy = (last_p - yoy_prev) / abs(yoy_prev)
                insights.append(Insight(
                    "momentum", "positive" if yoy > 0 else "negative",
                    t("Year over year: {yoy}", yoy=f'{yoy:+.1%}'),
                    t("Compared with the same month last year, {measure} changed by {yoy}.", measure=measure,
                      yoy=f'{yoy:+.1%}'), value=yoy))

        # 3. Anomalies on the global series
        partial = an.partial_periods(df, date_col, freq)
        anomalies = detect_anomalies(ts, measure, partial=partial)
        for _, a in anomalies.iterrows():
            insights.append(Insight(
                "anomaly", "warning",
                t("Unusual {direction} in {period}", direction=t(a['direction']), period=tdate(a['period'])),
                t("{measure} reached {a} in {period}, {deviation_pct} {x} the expected level (~{expected}).",
                  measure=measure, a=_fmt(a[measure]), period=tdate(a['period']),
                  deviation_pct=f"{abs(a['deviation_pct']):.0%}",
                  x=(t("above") if a['direction'] == 'spike' else t("below")), expected=_fmt(a['expected'])),
                value=float(a["deviation_pct"])))

    # 4. Ranking & concentration by dimension
    if dimension and dimension in df.columns and agg == "sum":
        ranking = an.top_n(df, dimension, measure, n=1000)
        if len(ranking) >= 2 and total:
            best, worst = ranking.iloc[0], ranking.iloc[-1]
            insights.append(Insight(
                "ranking", "info", t("Best {dimension}: {best}", dimension=dimension, best=best[dimension]),
                t("{best} leads with {best2} ({x} of total {measure}); the weakest is {worst} with "
                  "{worst2}.", best=best[dimension], best2=_fmt(best[measure]),
                  x=f'{best[measure] / total:.1%}', measure=measure, worst=worst[dimension],
                  worst2=_fmt(worst[measure])), subject=str(best[dimension])))
            k = max(1, int(np.ceil(len(ranking) * 0.2)))
            top_share = ranking[measure].iloc[:k].sum() / total
            if len(ranking) >= 5 and top_share >= 0.6:
                insights.append(Insight(
                    "concentration", "warning", t("High concentration"),
                    t("The top {k} {dimension} value(s) ({top_share} of {measure}) dominate — the business "
                      "depends heavily on a few items.", k=k, dimension=dimension,
                      top_share=f'{top_share:.0%}', measure=measure), value=top_share))

        # 5. Per-item trends and anomalies
        if date_col and len(ts) >= 3:
            comp = an.period_comparison(df, date_col, measure, dimension, freq=freq, agg=agg,
                                        last_k=min(6, len(ts)))
            for _, row in comp.head(15).iterrows():
                item = row[dimension]
                if row["trend"] == "increasing every period":
                    insights.append(Insight(
                        "trend", "positive", t("{item} keeps growing", item=item),
                        t("{item} increased in each of the last periods: {first_value} → {last_value}",
                          item=item, first_value=_fmt(row['first_value']), last_value=_fmt(row['last_value']))
                        + (f" ({row['change_pct']:+.1%})." if not pd.isna(row['change_pct']) else "."),
                        subject=str(item), value=row["change_pct"]))
                elif row["trend"] == "decreasing every period":
                    insights.append(Insight(
                        "trend", "negative", t("{item} keeps declining", item=item),
                        t("{item} decreased in each of the last periods: {first_value} → {last_value}",
                          item=item, first_value=_fmt(row['first_value']), last_value=_fmt(row['last_value']))
                        + (f" ({row['change_pct']:+.1%})." if not pd.isna(row['change_pct']) else "."),
                        subject=str(item), value=row["change_pct"]))
            by_item = an.time_series(df, date_col, measure, freq=freq, agg=agg, by=dimension)
            top_items = ranking[dimension].head(10).tolist()
            for item in top_items:
                sub = by_item[by_item[dimension] == item]
                for _, a in detect_anomalies(sub, measure, threshold=3.5, min_deviation=0.3, partial=partial).iterrows():
                    insights.append(Insight(
                        "anomaly", "warning", t("{item}: unusual {direction} in {period}", item=item,
                                                direction=t(a['direction']), period=tdate(a['period'])),
                        t("{measure} for {item} was {a} in {period}, {deviation_pct} {x} normal "
                          "(~{expected}).", measure=measure, item=item, a=_fmt(a[measure]),
                          period=tdate(a['period']), deviation_pct=f"{abs(a['deviation_pct']):.0%}",
                          x=(t("above") if a['direction'] == 'spike' else t("below")), expected=_fmt(a['expected'])), subject=str(item), value=float(a["deviation_pct"])))

    # 6. Margin, when revenue and cost/profit columns exist
    cols = {c.lower(): c for c in df.columns}
    rev = next((cols[c] for c in cols if any(k in c for k in ("revenue", "sales_amount", "chiffre", "turnover"))), None)
    prof = next((cols[c] for c in cols if "profit" in c or "margin" in c or "marge" in c), None)
    if rev and prof and pd.api.types.is_numeric_dtype(df[rev]) and pd.api.types.is_numeric_dtype(df[prof]):
        rev_total = df[rev].sum()
        if rev_total:
            margin = df[prof].sum() / rev_total
            insights.append(Insight("margin", "info" if margin > 0.15 else "warning",
                                    t("Overall margin {margin}", margin=f'{margin:.1%}'),
                                    t("{prof} represents {margin} of {rev}.", prof=prof, margin=f'{margin:.1%}',
                                      rev=rev), value=margin))
            if dimension and dimension in df.columns:
                m = df.groupby(dimension, observed=True)[[rev, prof]].sum()
                m = m[m[rev] > 0]
                m["margin"] = m[prof] / m[rev]
                if len(m) >= 2:
                    low = m["margin"].idxmin()
                    insights.append(Insight(
                        "margin", "warning" if m.loc[low, "margin"] < margin * 0.7 else "info",
                        t("Lowest margin: {low}", low=low),
                        t("{low} has the lowest margin ({loc}) versus {margin} on average.", low=low,
                          loc=f"{m.loc[low, 'margin']:.1%}", margin=f'{margin:.1%}'), subject=str(low), value=float(m.loc[low, "margin"])))
    return insights


# --------------------------------------------------------------------------- recommendations
def generate_recommendations(insights: list[Insight], measure: str, dimension: str | None = None) -> list[Recommendation]:
    recs: list[Recommendation] = []
    anomalies = [i for i in insights if i.kind == "anomaly"]
    if anomalies:
        listed = "; ".join(a.title for a in anomalies[:5]) + (" ..." if len(anomalies) > 5 else "")
        recs.append(Recommendation(
            "medium", t("Verify the {n} unusual variation(s) detected ({listed}): confirm whether each is "
                        "a data error or a real business event (bulk order, promotion, stock-out).",
                        n=len(anomalies), listed=listed),
            " ".join(a.text for a in anomalies[:3])))
    for ins in insights:
        if ins.kind == "trend" and ins.subject and ins.severity == "negative":
            recs.append(Recommendation("high", t("Investigate the continuous decline of {subject}: review "
                                                 "pricing, competition, quality and stock availability.",
                                                 subject=ins.subject), ins.text))
        elif ins.kind == "trend" and ins.subject and ins.severity == "positive":
            recs.append(Recommendation("medium", t("Capitalize on {subject}'s growth: secure stock and "
                                                   "supply, and consider promoting it further.",
                                                   subject=ins.subject), ins.text))
        elif ins.kind == "trend" and not ins.subject and ins.severity == "negative":
            recs.append(Recommendation("high", t("Build an action plan to reverse the downward trend of "
                                                 "{measure} (commercial actions, cost review, customer "
                                                 "retention).",
                                                 measure=measure), ins.text))
        elif ins.kind == "concentration":
            recs.append(Recommendation("medium", t("Reduce dependency on a few {x}: diversify the offer "
                                                   "and develop the under-performing segments.",
                                                   x=dimension or t('items')), ins.text))
        elif ins.kind == "margin" and ins.severity == "warning":
            target = ins.subject or t("the business")
            recs.append(Recommendation("high", t("Review costs and pricing for {target} to improve "
                                                 "profitability.",
                                                 target=target), ins.text))
        elif ins.kind == "momentum" and ins.severity == "negative" and ins.value is not None and ins.value <= -0.2:
            recs.append(Recommendation("high", t("Analyse the recent drop of {measure} ({value}) before it "
                                                 "becomes a lasting trend.",
                                                 measure=measure, value=f'{ins.value:+.0%}'), ins.text))
    # de-duplicate, keep order, high priority first
    seen, unique = set(), []
    for r in sorted(recs, key=lambda r: {"high": 0, "medium": 1, "low": 2}[r.priority]):
        if r.text not in seen:
            seen.add(r.text)
            unique.append(r)
    if not unique:
        unique.append(Recommendation("low", t("No critical issue detected on {measure}; keep monitoring "
                                              "the indicators monthly.",
                                              measure=measure), t("No negative trend or anomaly found.")))
    return unique[:10]


def insights_to_text(insights: list[Insight], recs: list[Recommendation]) -> str:
    lines = ["Detected facts:"] + [f"- [{i.severity}] {i.title}: {i.text}" for i in insights]
    lines += ["", "Rule-based recommendations:"] + [f"- ({r.priority}) {r.text}" for r in recs]
    return "\n".join(lines)
