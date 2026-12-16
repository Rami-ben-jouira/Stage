"""Plotly chart builders with one consistent visual system.

- Categorical hues are assigned in a fixed order and follow the entity (not its rank).
- Sequential encodings (heatmaps) use a single blue ramp, light -> dark.
- Status colors (anomalies) are reserved and always paired with a symbol + label.
- One y-axis per chart, thin marks, recessive grid, hover on every mark.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .i18n import is_rtl, lang, t, tdate

OTHER_GRAY = "#9c9c9c"
SEQUENTIAL = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
STATUS = {"good": "#0aac23", "warning": "#fbb315", "serious": "#f18a59", "critical": "#dc3c3d"}


@dataclass(frozen=True)
class Palette:
    """The same eight hues, stepped for each surface (both validated for colour-blind separation)."""
    categorical: tuple
    bar_soft: str           # ranking bars other than the first one
    surface: str
    text: str
    text_2: str
    grid: str
    sequential: tuple       # near zero = close to the surface


LIGHT = Palette(("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"),
                "#84b9f3", "#ffffff", "#191919", "#666666", "#e6e6e6", tuple(SEQUENTIAL))
DARK = Palette(("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"),
               "#1b64be", "#182030", "#e8edf5", "#9fb0c7", "#2b3548", tuple(reversed(SEQUENTIAL)))


def pal() -> Palette:
    """Palette of the theme used by the current browser."""
    try:
        return DARK if st.context.theme.type == "dark" else LIGHT
    except Exception:       # outside a Streamlit page (scripts, tests)
        return LIGHT


def color_map(entities: list) -> dict:
    """Stable entity -> color mapping (first 8 entities get the fixed slots, rest are gray)."""
    return {e: (pal().categorical[i] if i < len(pal().categorical) else OTHER_GRAY) for i, e in enumerate(entities)}


def short_number(v: float) -> str:
    """Label of a bar: no decimals for large figures, two for small ones (0.47 must not become 0)."""
    if pd.isna(v):
        return "–"
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}"


def _month() -> str:
    """Month in the tooltips. Plotly only knows English month names: other languages use numbers."""
    return "%b %Y" if lang() == "en" else "%m/%Y"


def _layout(fig: go.Figure, title: str, height: int = 360, y_title: str | None = None,
            x_title: str | None = None, legend: bool = False) -> go.Figure:
    fig.update_layout(
        title=dict(text=f"\u202b{title}\u202c" if is_rtl() else title, font=dict(size=15, color=pal().text), x=0, xanchor="left"),
        height=height, margin=dict(l=10, r=10, t=50, b=10),
        plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
        font=dict(color=pal().text_2, size=12), showlegend=legend,
        legend=dict(orientation="h", yanchor="top", y=-0.14, xanchor="left", x=0, title=None),
        hoverlabel=dict(bgcolor=pal().surface, font_color=pal().text), bargap=0.25,
    )
    fig.update_xaxes(showgrid=False, linecolor=pal().grid, title=x_title, ticks="")
    fig.update_yaxes(gridcolor=pal().grid, zeroline=False, title=y_title, rangemode="tozero")
    if lang() != "en":
        fig.update_xaxes(hoverformat="%d/%m/%Y", tickformatstops=[
            dict(dtickrange=[None, "M1"], value="%d/%m/%Y"), dict(dtickrange=["M1", "M12"], value="%m/%Y"),
            dict(dtickrange=["M12", None], value="%Y")])
    return fig


def trend_chart(ts: pd.DataFrame, measure: str, title: str, anomalies: pd.DataFrame | None = None,
                hover_fmt: str = ",.2f") -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=ts["period"], y=ts[measure], mode="lines+markers", name=measure,
        line=dict(color=pal().categorical[0], width=2), marker=dict(size=8, color=pal().categorical[0]),
        hovertemplate=f"%{{x|{_month()}}}<br>{measure}: %{{y:{hover_fmt}}}<extra></extra>",
    ))
    if anomalies is not None and not anomalies.empty:
        for direction, symbol, color in (("spike", "triangle-up", STATUS["serious"]),
                                         ("drop", "triangle-down", STATUS["critical"])):
            a = anomalies[anomalies["direction"] == direction]
            if a.empty:
                continue
            fig.add_trace(go.Scatter(
                x=a["period"], y=a[measure], mode="markers+text", name=t("Anomaly ({direction})", direction=t(direction)),
                marker=dict(size=14, symbol=symbol, color=color, line=dict(color=pal().surface, width=2)),
                text=[f"⚠ {t(direction)}" for _ in range(len(a))], textposition="top center",
                textfont=dict(color=pal().text, size=11),
                customdata=a[["expected", "deviation_pct"]].to_numpy(),
                hovertemplate=(f"%{{x|{_month()}}}<br>{measure}: %{{y:{hover_fmt}}}<br>{t('expected')} ≈ %{{customdata[0]:{hover_fmt}}}"
                               f"<br>{t('deviation')}: %{{customdata[1]:+.0%}}<extra>⚠ {t('anomaly')}</extra>"),
            ))
    fig.update_layout(hovermode="x unified")
    return _layout(fig, title, legend=anomalies is not None and not anomalies.empty)


def multi_trend_chart(ts: pd.DataFrame, measure: str, by: str, title: str, colors: dict,
                      max_series: int = 8, hover_fmt: str = ",.2f", can_add: bool = True) -> go.Figure:
    totals = ts.groupby(by, observed=True)[measure].sum().sort_values(ascending=False)
    keep = list(totals.index[: max_series - 1]) if len(totals) > max_series else list(totals.index)
    data = ts.copy()
    if len(totals) > max_series and not can_add:       # averages, maximums... of several items cannot be added up
        keep = list(totals.index[:max_series])
    elif len(totals) > max_series:
        data[by] = data[by].where(data[by].isin(keep), "Other")
        data = data.groupby(["period", by], observed=True)[measure].sum().reset_index()
        keep.append("Other")
    fig = go.Figure()
    for entity in keep:
        d = data[data[by] == entity]
        color = OTHER_GRAY if entity == "Other" else colors.get(entity, OTHER_GRAY)
        fig.add_trace(go.Scatter(
            x=d["period"], y=d[measure], mode="lines", name=t("Other") if entity == "Other" else str(entity),
            line=dict(color=color, width=2),
            hovertemplate=f"{entity}: %{{y:{hover_fmt}}}<extra></extra>",
        ))
    fig.update_layout(hovermode="x unified")
    return _layout(fig, title, legend=True)


def ranking_chart(ranking: pd.DataFrame, dimension: str, measure: str, title: str,
                  total: float | None = None, highlight_top: bool = True, hover_fmt: str = ",.2f") -> go.Figure:
    data = ranking.iloc[::-1]
    colors = [pal().categorical[0] if (not highlight_top or i == len(data) - 1) else pal().bar_soft
              for i in range(len(data))]
    share = (data[measure] / total) if total else pd.Series([None] * len(data), index=data.index)
    labels = [short_number(v) + (f"  ({s:.0%})" if s is not None and pd.notna(s) else "")
              for v, s in zip(data[measure], share)]
    fig = go.Figure(go.Bar(
        x=data[measure], y=data[dimension].astype(str), orientation="h",
        marker=dict(color=colors, cornerradius=4), text=labels, textposition="outside", cliponaxis=False,
        textfont=dict(color=pal().text_2, size=11),
        hovertemplate=f"%{{y}}<br>{measure}: %{{x:{hover_fmt}}}<extra></extra>",
    ))
    fig = _layout(fig, title, height=max(260, 34 * len(data) + 80))
    fig.update_xaxes(showgrid=True, gridcolor=pal().grid, showticklabels=False)
    fig.update_yaxes(showgrid=False)
    fig.update_layout(margin=dict(l=10, r=80, t=50, b=10))
    return fig


def heatmap_chart(pivot: pd.DataFrame, title: str, hover_fmt: str = ",.2f") -> go.Figure:
    x = [tdate(c) if hasattr(c, "strftime") else str(c) for c in pivot.columns]
    fig = go.Figure(go.Heatmap(
        z=pivot.to_numpy(), x=x, y=[str(i) for i in pivot.index],
        colorscale=[[i / (len(SEQUENTIAL) - 1), c] for i, c in enumerate(pal().sequential)],
        xgap=2, ygap=2, colorbar=dict(thickness=10, outlinewidth=0),
        hovertemplate=f"%{{y}} · %{{x}}<br>%{{z:{hover_fmt}}}<extra></extra>",
    ))
    fig = _layout(fig, title, height=max(300, 28 * len(pivot) + 120))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    return fig


def auto_chart(df: pd.DataFrame, spec: dict | None) -> go.Figure | None:
    """Chart for an AI answer: uses the model's suggestion when it is valid, otherwise infers one."""
    if df is None or df.empty or len(df) < 2 or df.shape[1] < 2:
        return None
    spec = spec or {}
    ctype = str(spec.get("type", "")).lower()
    x, y = spec.get("x"), spec.get("y")
    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    if not numeric:
        return None
    if y not in df.columns or y not in numeric:
        y = numeric[-1]
    if x not in df.columns or x == y:
        x = next((c for c in df.columns if c != y and not pd.api.types.is_numeric_dtype(df[c])),
                 next((c for c in df.columns if c != y), None))
    if x is None or ctype == "none" or len(df) > 60:
        return None
    is_time = pd.api.types.is_datetime64_any_dtype(df[x]) or ctype == "line"
    if is_time:
        data = df.sort_values(x)
        fig = go.Figure(go.Scatter(x=data[x], y=data[y], mode="lines+markers",
                                   line=dict(color=pal().categorical[0], width=2), marker=dict(size=8),
                                   hovertemplate=f"%{{x}}<br>{y}: %{{y:,.2f}}<extra></extra>"))
        return _layout(fig, t("{measure} by {dimension}", measure=y, dimension=x), height=320)
    data = df[[x, y]].copy()
    data[x] = data[x].astype(str)
    return ranking_chart(data.sort_values(y, ascending=False), x, y, t("{measure} by {dimension}", measure=y, dimension=x), highlight_top=False)
