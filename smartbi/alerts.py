"""Threshold alerts: when a quantity falls below a limit, the managers receive one email."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from dataclasses import asdict, dataclass, field

import pandas as pd

from . import analysis as an
from . import mailer, settings
from .i18n import t

log = logging.getLogger("smartbi.alerts")
MAX_ROWS_IN_EMAIL = 50
_STOCK = re.compile(r"stock|quantit|qty|inventory|bestand|menge|units", re.I)
_MINIMUM = re.compile(r"minim|\bmin\b|seuil|threshold|reorder|mindest", re.I)


@dataclass
class Rule:
    table: str                          # table of the dataset: the rule survives a new import of the same sheet
    dataset: str
    column: str                         # the quantity to watch
    threshold: float = 0.0              # fixed limit ...
    threshold_column: str | None = None  # ... or a column that contains the limit of each row
    group_by: str | None = None         # None: each row; otherwise the total of the column per value
    enabled: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])


@dataclass
class Result:
    rule: Rule
    items: pd.DataFrame                 # item, value, limit - lowest first
    error: str = ""


@dataclass
class Outcome:
    results: list[Result]
    status: str                         # none | sent | already | disabled | no_account | failed
    message: str = ""

    @property
    def count(self) -> int:
        return sum(len(r.items) for r in self.results)


def rules() -> list[Rule]:
    known = Rule.__dataclass_fields__
    return [Rule(**{k: v for k, v in r.items() if k in known}) for r in settings.get("alert_rules")]


def save_rules(items: list[Rule]) -> None:
    left = {r.id for r in items}
    settings.save(alert_rules=[asdict(r) for r in items],
                  alerts_sent={k: v for k, v in settings.get("alerts_sent").items() if k in left})


def numeric_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]


def suggest(df: pd.DataFrame) -> tuple[str | None, str | None]:
    """(column that looks like a quantity, column that looks like its minimum)."""
    numeric = numeric_columns(df)
    minimum = next((c for c in numeric if _MINIMUM.search(str(c).replace("_", " "))), None)
    quantity = next((c for c in numeric if _STOCK.search(str(c)) and c != minimum), None)
    return quantity or next((c for c in numeric if c != minimum), None), minimum


def item_labels(df: pd.DataFrame, columns: list[str]) -> pd.Series:
    """A readable name for each row: its code and its name when the sheet has them, otherwise the row number."""
    roles = an.detect_roles(df)
    text = [c for c in df.columns if c not in columns and c not in roles.dates
            and not pd.api.types.is_numeric_dtype(df[c])]
    unique = [c for c in text if df[c].nunique() >= 0.9 * len(df)]
    chosen = (unique or [c for c in roles.identifiers if c in df] or text)[:2]
    if not chosen:
        return pd.Series([t("Row {n}", n=i + 1) for i in range(len(df))], index=df.index)
    return df[chosen].astype(str).agg(" · ".join, axis=1)


def evaluate(df: pd.DataFrame, rule: Rule) -> Result:
    empty = pd.DataFrame(columns=["item", "value", "limit"])
    needed = [rule.column] + [c for c in (rule.group_by, rule.threshold_column) if c]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        return Result(rule, empty, t("Column not found: {columns}", columns=", ".join(missing)))
    if rule.group_by:
        groups = df.groupby(rule.group_by, observed=True)
        value = groups[rule.column].sum(min_count=1)
        limit = groups[rule.threshold_column].max() if rule.threshold_column else rule.threshold
        out = pd.DataFrame({"item": value.index.astype(str), "value": value.to_numpy(),
                            "limit": limit.to_numpy() if rule.threshold_column else limit})
    else:
        out = pd.DataFrame({"item": item_labels(df, needed).to_numpy(), "value": df[rule.column].to_numpy(),
                            "limit": df[rule.threshold_column].to_numpy() if rule.threshold_column
                            else rule.threshold})
    low = out[out["value"].astype("float64") < out["limit"].astype("float64")]     # empty values are never "below"
    return Result(rule, low.sort_values("value").reset_index(drop=True))


def _signature(result: Result) -> str:
    rows = [[str(i), float(v), float(lim)] for i, v, lim in result.items[["item", "value", "limit"]].itertuples(index=False)]
    return hashlib.sha1(json.dumps(sorted(rows)).encode()).hexdigest()


def num(v: float) -> str:
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"


def email_content(results: list[Result]) -> tuple[str, str, tuple[list[str], list[list[str]]]]:
    """Subject, text and table of the alert email."""
    total = sum(len(r.items) for r in results)
    rows = [[r.rule.dataset, i, r.rule.column, num(v), num(lim)]
            for r in results for i, v, lim in r.items[["item", "value", "limit"]].itertuples(index=False)]
    body = t("Hello,\n\n{n} item(s) are below the alert threshold:", n=f"{total:,}")
    if total > MAX_ROWS_IN_EMAIL:
        body += " " + t("the {n} lowest are listed here.", n=MAX_ROWS_IN_EMAIL)
    head = [t("Dataset"), t("Item"), t("Column"), t("Current value"), t("Threshold")]
    names = ", ".join(dict.fromkeys(r.rule.dataset for r in results))
    return t("⚠️ Low quantity alert: {n} item(s) – {names}", n=f"{total:,}", names=names), body, \
        (head, rows[:MAX_ROWS_IN_EMAIL])


def run(datasets, load, force: bool = False) -> Outcome:
    """Check the rules of these datasets and email the managers.

    ``load(info)`` returns the data. The same situation is sent only once, unless ``force`` is set.
    """
    by_table = {d.table_name: d for d in datasets}
    results = []
    for rule in rules():
        if rule.enabled and rule.table in by_table:
            results.append(evaluate(load(by_table[rule.table]), rule))
    sent = settings.get("alerts_sent")
    low = [r for r in results if len(r.items)]
    resolved = {r.rule.id for r in results if not len(r.items) and not r.error} & set(sent)
    if resolved:                    # back to normal: a new fall must be announced again
        sent = {k: v for k, v in sent.items() if k not in resolved}
        settings.save(alerts_sent=sent)
    if not low:
        return Outcome(results, "none")
    if not settings.get("alerts_enabled") and not force:
        return Outcome(results, "disabled")
    news = low if force else [r for r in low if sent.get(r.rule.id) != _signature(r)]
    if not news:
        return Outcome(results, "already")
    if not mailer.is_configured():
        return Outcome(results, "no_account")
    subject, body, table = email_content(news)
    recipients = settings.get("recipients")
    try:
        refused = mailer.send(recipients, subject, body, table)
    except mailer.MailError as exc:
        return Outcome(results, "failed", str(exc))
    settings.save(alerts_sent={**sent, **{r.rule.id: _signature(r) for r in news}})
    reached = [r for r in recipients if r not in refused]
    return Outcome(results, "sent", ", ".join(reached)
                   + (" · " + t("Refused by the server: {refused}", refused=", ".join(refused)) if refused else ""))
