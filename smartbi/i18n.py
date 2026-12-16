"""Interface languages: English (source), French, German and Arabic.

``t("Text with {name}", name=...)`` translates a text of the interface. The English text is the key; the
translations are in smartbi/locales/<language>.json. ``tx`` translates messages that the cleaning engine writes in
English because they are also stored in the database.
"""
from __future__ import annotations

import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from . import settings

log = logging.getLogger("smartbi.i18n")
LANGUAGES = {"en": "English", "fr": "Français", "de": "Deutsch", "ar": "العربية"}
ENGLISH_NAMES = {"en": "English", "fr": "French", "de": "German", "ar": "Arabic"}      # used in AI prompts
LOCALES = Path(__file__).parent / "locales"
_override: ContextVar[str | None] = ContextVar("sbi_language", default=None)

# Messages of the cleaning engine (etl.py), translated when they are displayed.
ENGINE_MESSAGES = [
    "{n} completely empty rows",
    "{n} summary row(s) such as 'Total' mixed with the data (would be counted twice)",
    "{n} duplicated rows",
    "Column is completely empty",
    "{n} missing values ({p})",
    "Numeric column with {n} values stored as text",
    "Numeric column with {n} values stored as text, {b} not convertible",
    "{n} dates stored as text",
    "{n} dates stored as text ({b} invalid)",
    "{n} labels written in several ways (e.g. {examples})",
    "{n} extreme values (outside 3×IQR)",
    "{n} negative values in a mostly positive column",
    "Removed {n} summary row(s) (Total / Somme)",
    "Removed {n} empty rows",
    "Removed empty column",
    "Trimmed spaces in {n} values",
    "Dropped summary column(s) {columns} (recomputed from the periods)",
    "Unpivoted {n} period columns into rows ({a} → {b} rows)",
    "Converted to number",
    "Converted to number ({n} invalid values set to empty)",
    "Converted to date",
    "Converted to date ({n} invalid values set to empty)",
    "Harmonized {n} label variants",
    "Removed {n} duplicated rows",
    "Dropped {n} rows with missing values",
    "Filled {n} missing values with {value}",
    "Manual fixes: {a} cell(s) edited, {b} row(s) deleted, {c} row(s) added",
    "Remove summary rows (Total / Somme)", "Remove empty rows", "Remove empty column", "Remove summary column (Total)",
    "Trim extra spaces", "Turn period columns into rows", "Fix data type", "Harmonize label spellings",
    "Remove duplicated rows", "Fill missing values", "Drop rows with missing values",
    "increasing every period", "decreasing every period", "stable", "overall increase", "overall decrease",
]

# Words that reach t() through a variable (labels of the calculations, kinds of insights...).
DYNAMIC = [
    "Total", "Average", "Count", "Maximum", "Minimum", "Day", "Week", "Month", "Quarter", "Year",
    "day", "week", "month", "quarter", "year", "period", "Upload", "Clean", "Save", "Dashboard", "Insights", "Ask AI",
    "Report", "trend", "ranking", "concentration", "anomaly", "momentum", "margin", "positive", "negative", "warning",
    "info", "Positive", "Negative", "Attention", "Info", "high", "medium", "low", "spike", "drop",
    "🔴 High priority", "🟠 Medium priority", "🟢 Low priority", "— row removed —", "Empty column", "Total column",
    "Your original Excel files and the PDF / Excel reports already generated are not touched.",
]

MONTHS = {
    "fr": ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."],
    "de": ["Jan.", "Feb.", "März", "Apr.", "Mai", "Juni", "Juli", "Aug.", "Sept.", "Okt.", "Nov.", "Dez."],
    "ar": ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر",
           "ديسمبر"],
}
_MONTH = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b")
_MONTH_NO = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def lang() -> str:
    code = _override.get() or settings.get("language")
    return code if code in LANGUAGES else "en"


@contextmanager
def use_lang(code: str):
    """Write something (a report, an email) in another language than the interface."""
    token = _override.set(code)
    try:
        yield
    finally:
        _override.reset(token)


def is_rtl() -> bool:
    return lang() == "ar"


@lru_cache(maxsize=None)
def catalog(code: str) -> dict[str, str]:
    return {} if code == "en" else json.loads((LOCALES / f"{code}.json").read_text(encoding="utf-8"))


def t(text: str, /, **values) -> str:
    translated = catalog(lang()).get(text, text)
    return translated.format(**values) if values else translated


@lru_cache(maxsize=None)
def _patterns() -> list[tuple[re.Pattern, str]]:
    out = []
    for message in sorted(ENGINE_MESSAGES, key=lambda m: -len(re.sub(r"{\w+}", "", m))):
        parts = re.split(r"{(\w+)}", message)
        if len(parts) > 1:
            out.append((re.compile("".join(re.escape(p) if i % 2 == 0 else f"(?P<{p}>.+?)"
                                           for i, p in enumerate(parts)), re.S), message))
    return out


@lru_cache(maxsize=4096)
def _tx(code: str, text: str) -> str:
    words = catalog(code)
    if text in words:
        return words[text]
    for pattern, message in _patterns():
        found = pattern.fullmatch(text)
        if found:
            return words.get(message, message).format(**found.groupdict())
    return text


def tx(text) -> str:
    """Translate a message written in English by the cleaning engine; unknown texts are returned unchanged."""
    code = lang()
    return str(text) if code == "en" else _tx(code, str(text))


def tdate(value, pattern: str = "%b %Y") -> str:
    """Date with the month name in the current language."""
    text, code = value.strftime(pattern), lang()
    return text if code == "en" else _MONTH.sub(lambda m: MONTHS[code][_MONTH_NO[m.group(1)]], text)
