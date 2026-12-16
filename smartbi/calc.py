"""Calculated figures: profit, revenue and cost found from the columns of the sheet, and the user's own calculations.

A calculation is a list "column, operator, column or number, ..." computed from left to right:
``["Sale_price", "-", "Cost_price", "*", "Quantity"]`` is (Sale_price - Cost_price) * Quantity.
The same definition gives the pandas column (dashboard) and the SQL expression (AI and verification).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import settings
from .database import strip_accents
from .i18n import t

OPERATORS = {"+": "+", "-": "−", "*": "×", "/": "÷"}
MAX_OPERATIONS = 4


class CalculationError(ValueError):
    """The message is shown to the user."""


@dataclass(frozen=True)
class Calculation:
    name: str
    steps: tuple[str, ...]
    note: str = ""              # what the figure means, in one sentence
    custom: bool = False        # created by the user (can be deleted)

    @property
    def formula(self) -> str:
        return render(self.steps, lambda c: c, OPERATORS)

    @property
    def sql(self) -> str:
        return render(self.steps, lambda c: f"[{c}]", {op: op for op in OPERATORS}, sql=True)


def _number(token: str) -> float | None:
    try:
        value = float(str(token).replace(",", ".").replace(" ", "").strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def render(steps, column, operators: dict, sql: bool = False) -> str:
    def operand(token: str) -> str:
        number = _number(token)
        return column(token) if number is None else f"{number:.10g}"

    text = operand(steps[0])
    for i in range(1, len(steps) - 1, 2):
        left = f"({text})" if i > 1 else text
        right = operand(steps[i + 1])
        if sql and steps[i] == "/":
            text = f"IIF({right} = 0, Null, 1.0 * {left} / {right})"
        else:
            text = f"{left} {operators[steps[i]]} {right}"
    return text


def numeric_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]


def compute(df: pd.DataFrame, steps) -> pd.Series:
    def operand(token):
        return df[token].astype(float) if token in df.columns else _number(token)

    result = operand(steps[0])
    for i in range(1, len(steps) - 1, 2):
        right = operand(steps[i + 1])
        if steps[i] == "+":
            result = result + right
        elif steps[i] == "-":
            result = result - right
        elif steps[i] == "*":
            result = result * right
        else:
            result = result / (right.replace(0, np.nan) if isinstance(right, pd.Series) else (right or np.nan))
    if not isinstance(result, pd.Series):
        result = pd.Series(result, index=df.index)
    return result.astype(float)


def check(df: pd.DataFrame, name, steps) -> Calculation:
    """Validate a calculation typed by the user or suggested by the AI against the real columns."""
    from .view import match_column

    name = re.sub(r"[\[\]\"`;=\\]+", " ", str(name or "")).strip()[:60]
    if not name:
        raise CalculationError(t("Give a name to the calculation."))
    if any(name.lower() == str(c).lower() for c in df.columns):
        raise CalculationError(t("“{name}” already exists. Choose another name.", name=name))
    steps = [str(s).strip() for s in steps] if isinstance(steps, (list, tuple)) else []
    if len(steps) < 3 or len(steps) % 2 == 0 or len(steps) > 2 * MAX_OPERATIONS + 1:
        raise CalculationError(t("A calculation needs a column, an operation, and another column or a number."))
    numeric = [c for c in numeric_columns(df) if c not in calculated(df)]
    clean = []
    for i, token in enumerate(steps):
        if i % 2:
            token = {"x": "*", "×": "*", "÷": "/", ":": "/", "−": "-"}.get(token, token)
            if token not in OPERATORS:
                raise CalculationError(t("“{op}” is not an operation. Use + − × ÷.", op=token))
        elif token not in numeric and _number(token) is None:
            token = token.strip("[]")
            column = token if token in numeric else match_column(token, numeric)
            if column is None:
                raise CalculationError(t("“{name}” is not a number column. Available: {columns}.", name=token,
                                         columns=", ".join(numeric)))
            token = column
        clean.append(token)
    if not any(token in numeric for token in clean[::2]):
        raise CalculationError(t("A calculation needs at least one column of your file."))
    result = Calculation(name, tuple(clean), custom=True)
    if compute(df, clean).notna().sum() == 0:
        raise CalculationError(t("This calculation gives no result on your data."))
    return result


# --------------------------------------------------------------------------- meaning of the columns
def _norm(name) -> str:
    return re.sub(r"[^a-z0-9]+", " ", strip_accents(str(name)).lower()).strip()


_PRICE = r"\b(prix|price|preis|pu|tarif)\b|\w(preis|kosten)\b"
_BUY = r"achat|origine|purchase|buy|revient|einkauf|\bcost\b|cout|fournisseur|supplier"
_SELL = r"vente|sale|sell|verkauf|public|detail|retail"
_UNIT = r"\bunit\b|unitaire|per unit|stuck"
_PROFIT = r"marge|margin|profit|benefice|\bgain|gewinn"
_LIMIT = r"\bmin\b|minimum|\bmax\b|maximum|seuil|alert|threshold"


@dataclass
class Business:
    quantity: str | None = None
    sale_price: str | None = None       # for one unit
    unit_cost: str | None = None        # for one unit
    unit_margin: str | None = None      # for one unit
    revenue: str | None = None          # for the whole row
    cost: str | None = None             # for the whole row
    margin: str | None = None           # for the whole row
    is_stock: bool = False              # the quantity is what is left, not what was sold


def is_ratio(s: pd.Series) -> bool:
    """Values such as 0.44: a rate, not an amount."""
    v = s.dropna()
    return bool(len(v) and v.abs().max() <= 1 and (v % 1 != 0).any())


def business_columns(df: pd.DataFrame) -> Business:
    b = Business()
    skip = calculated(df)
    for col in numeric_columns(df):
        n = _norm(col)
        if col in skip or is_ratio(df[col]) or re.search(_LIMIT, n) or re.search(r"taux|\brate\b|percent|pourcent", n):
            continue
        price, buy, sell, unit = (bool(re.search(p, n)) for p in (_PRICE, _BUY, _SELL, _UNIT))
        if re.search(_PROFIT, n):
            kind = "unit_margin" if unit else "margin"
        elif re.search(r"quantit|\bqty\b|\bqte\b|menge|\bunits\b|\bunites\b|^stock( (actuel|current|disponible|final|restant))?$"
                       r"|^(current|on hand) stock$|bestand", n) and not price:
            kind = "quantity"
        elif price and buy:
            kind = "unit_cost"
        elif price and (sell or unit or n in ("prix", "price", "preis")):
            kind = "sale_price"
        elif re.search(r"cout|\bcosts?\b|kosten", n):
            kind = "unit_cost" if unit else "cost"
        elif re.search(r"chiffre d? ?affaires?|\bca\b|revenue|umsatz|turnover|sales amount|montant des ventes", n):
            kind = "revenue"
        else:
            continue
        if getattr(b, kind) is None:
            setattr(b, kind, col)
    b.is_stock = bool(b.quantity and re.search(r"stock|invent|on hand|bestand|lager", _norm(b.quantity)))
    return b


def automatic(df: pd.DataFrame) -> list[Calculation]:
    """Profit, revenue and cost that the sheet allows to compute but does not contain."""
    b = business_columns(df)
    if not b.quantity:
        return []
    out = []

    def add(name: str, steps: tuple, note: str) -> None:
        values = compute(df, steps)
        same = any(np.allclose(values, df[c].astype(float), rtol=1e-3, atol=.01, equal_nan=True)
                   for c in numeric_columns(df))
        if not same and name not in df.columns and values.notna().any():
            out.append(Calculation(name, steps, note))

    stock = b.is_stock
    if not b.margin:
        steps = ((b.unit_margin, "*", b.quantity) if b.unit_margin
                 else (b.sale_price, "-", b.unit_cost, "*", b.quantity) if b.sale_price and b.unit_cost else None)
        if steps and stock:
            add(t("Potential profit"), steps, t("It is what you would earn if all the quantity in stock were sold. It is "
                                                "not the profit already made: this file has no sold quantities."))
        elif steps:
            add(t("Total profit"), steps, t("It is what you earn: the margin of one unit multiplied by the quantity."))
    if b.sale_price and not b.revenue:
        steps = (b.sale_price, "*", b.quantity)
        if stock:
            add(t("Potential revenue"), steps, t("It is the money you would receive if all the quantity in stock were "
                                                 "sold. It is not the sales already made."))
        else:
            add(t("Sales revenue"), steps, t("It is the money received: the sale price multiplied by the quantity."))
    if b.unit_cost and not b.cost:
        add(t("Purchase cost"), (b.unit_cost, "*", b.quantity),
            t("It is the money spent: the purchase price multiplied by the quantity."))
    return out


# --------------------------------------------------------------------------- the user's own calculations
def custom(table: str) -> list[Calculation]:
    return [Calculation(c["name"], tuple(c["steps"]), custom=True)
            for c in (settings.get("calculations") or {}).get(table, [])]


def save_custom(table: str, calculation: Calculation) -> None:
    everything = settings.get("calculations") or {}
    kept = [c for c in everything.get(table, []) if c["name"] != calculation.name]
    everything[table] = kept + [{"name": calculation.name, "steps": list(calculation.steps)}]
    settings.save(calculations=everything)


def delete_custom(table: str, name: str) -> None:
    everything = settings.get("calculations") or {}
    everything[table] = [c for c in everything.get(table, []) if c["name"] != name]
    settings.save(calculations=everything)


def augment(df: pd.DataFrame, table: str = "") -> pd.DataFrame:
    """The dataset with its calculated figures as extra columns (the database is not changed)."""
    found = automatic(df)
    names = {c.name for c in found} | set(df.columns)
    for c in custom(table) if table else []:
        if c.name not in names and all(s in df.columns or _number(s) is not None for s in c.steps[::2]):
            found.append(c)
            names.add(c.name)
    out = df.assign(**{c.name: compute(df, c.steps) for c in found})
    out.attrs["calculated"] = {c.name: c for c in found}
    out.attrs["table"] = table
    return out


def calculated(df: pd.DataFrame) -> dict[str, Calculation]:
    return df.attrs.get("calculated") or {}


# --------------------------------------------------------------------------- can the rows be added up?
_NOT_ADDITIVE = re.compile(r"unit(?!s)|prix|price|preis|\brate\b|taux|%|percent|score|\bage\b|minimum|maximum|seuil"
                           r"|threshold|temperature", re.I)


def additive(df: pd.DataFrame, column: str) -> bool:
    """False for unit prices, rates, limits...: their total over several rows has no meaning."""
    known = calculated(df).get(column)
    if known:
        columns = [s for s in known.steps[::2] if s in df.columns]
        return known.steps[-2] != "/" and any(additive(df, c) for c in columns)
    name = strip_accents(str(column)).replace("_", " ")
    if re.search(r"chiffre d.?affaires|revenue|montant|amount|total|valeur|value", name, re.I):
        return not is_ratio(df[column])
    return not _NOT_ADDITIVE.search(name) and not is_ratio(df[column])


def natural_agg(df: pd.DataFrame, column: str, current: str = "", previous: str | None = None) -> str:
    """Total for amounts, average for prices and rates. A calculation the user chose on purpose is kept."""
    chosen = current and previous and current != natural_agg(df, previous)
    return current if chosen else "sum" if additive(df, column) else "mean"


# --------------------------------------------------------------------------- profit of one purchase
@dataclass
class Purchase:
    unit_cost: float
    sale_price: float
    quantity: float
    prices_vary: bool

    @property
    def cost(self) -> float:
        return self.unit_cost * self.quantity

    @property
    def revenue(self) -> float:
        return self.sale_price * self.quantity

    @property
    def profit(self) -> float:
        return self.revenue - self.cost

    @property
    def margin(self) -> float | None:
        return self.profit / self.revenue if self.revenue else None

    @property
    def break_even(self) -> int | None:
        """Units to sell to get back the money of the purchase."""
        return math.ceil(round(self.cost / self.sale_price, 6)) if self.sale_price > 0 else None


def _unit_values(rows: pd.DataFrame, b: Business) -> tuple[pd.Series | None, pd.Series | None]:
    qty = rows[b.quantity].where(rows[b.quantity] > 0) if b.quantity else None
    sale = rows[b.sale_price] if b.sale_price else (rows[b.revenue] / qty if b.revenue and qty is not None else None)
    cost = rows[b.unit_cost] if b.unit_cost else (rows[b.cost] / qty if b.cost and qty is not None else None)
    if sale is None and cost is not None and b.unit_margin:
        sale = cost + rows[b.unit_margin]
    if cost is None and sale is not None and b.unit_margin:
        cost = sale - rows[b.unit_margin]
    return cost, sale


def can_price(df: pd.DataFrame) -> bool:
    return all(v is not None for v in _unit_values(df, business_columns(df)))


def purchase(df: pd.DataFrame, rows: pd.DataFrame, quantity: float) -> Purchase | None:
    """Cost, revenue and profit of buying then selling ``quantity`` units at the (average) prices of these rows."""
    cost, sale = _unit_values(rows, business_columns(df))
    if cost is None or sale is None:
        return None
    both = cost.notna() & sale.notna()
    if not both.any():
        return None
    cost, sale = cost[both], sale[both]
    vary = any(v.max() - v.min() > .011 * max(1.0, abs(v.mean())) for v in (cost, sale))
    return Purchase(float(cost.mean()), float(sale.mean()), float(quantity), vary)
