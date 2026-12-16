"""Validation of AI-generated SQL before it touches the database.

Defence in depth:
1. this validator only accepts a single read-only SELECT on allowed tables;
2. the query then runs on a read-only database connection;
3. the number of returned rows is capped.
"""
from __future__ import annotations

import re

FORBIDDEN = {
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "TRUNCATE", "MERGE",
    "EXEC", "EXECUTE", "GRANT", "REVOKE", "ATTACH", "DETACH", "PRAGMA", "VACUUM", "INTO",
    "PROCEDURE", "TRANSFORM", "PARAMETERS", "SHELL", "OPENROWSET", "OPENDATASOURCE", "LOAD_EXTENSION",
}
_CLAUSE_END = {"WHERE", "GROUP", "ORDER", "HAVING", "UNION", "LIMIT", "EXCEPT", "INTERSECT"}
_TOKEN = re.compile(r"\[[^\]]*\]|\"[^\"]*\"|`[^`]*`|'(?:[^']|'')*'|\w+|[(),.;*]|\S")


class UnsafeQueryError(ValueError):
    pass


def strip_code_fences(sql: str) -> str:
    sql = sql.strip()
    m = re.search(r"```(?:sql)?\s*(.*?)```", sql, re.S | re.I)
    if m:
        sql = m.group(1)
    return sql.strip().rstrip(";").strip()


def _unquote(tok: str) -> str:
    if tok[:1] in "[\"`" and len(tok) >= 2:
        return tok[1:-1]
    return tok


def referenced_tables(sql: str) -> set[str]:
    """Return table names referenced after FROM / JOIN (including comma-separated FROM lists)."""
    tokens = _TOKEN.findall(sql)
    tables: set[str] = set()
    depth = 0
    expect_table = False
    in_from: dict[int, bool] = {}     # depth -> currently inside a FROM clause at that depth
    for tok in tokens:
        up = tok.upper()
        if tok == "(":
            depth += 1
            if expect_table:
                expect_table = False      # sub-query used as a table source
                in_from[depth - 1] = True
            continue
        if tok == ")":
            in_from.pop(depth, None)
            depth -= 1
            continue
        if up in ("FROM", "JOIN"):
            expect_table = True
            in_from[depth] = True
            continue
        if expect_table:
            if tok.startswith("'"):
                raise UnsafeQueryError("String literals are not allowed as table sources.")
            tables.add(_unquote(tok))
            expect_table = False
            continue
        if in_from.get(depth):
            # inside a FROM clause: a comma at this depth always introduces another table
            # (commas in ON conditions / function calls sit deeper, inside parentheses)
            if tok == ",":
                expect_table = True
            elif up in _CLAUSE_END:
                in_from[depth] = False
    return tables


def validate_select(sql: str, allowed_tables: set[str] | list[str]) -> str:
    """Return a cleaned SQL string or raise UnsafeQueryError."""
    sql = strip_code_fences(sql)
    if not sql:
        raise UnsafeQueryError("Empty query.")
    if "--" in sql or "/*" in sql:
        raise UnsafeQueryError("SQL comments are not allowed.")
    # Access lets a bracketed name point to an external database/file: [Excel 8.0;DATABASE=...]
    if re.search(r"\[[^\]]*[;=][^\]]*\]", sql):
        raise UnsafeQueryError("External data sources are not allowed.")

    without_strings = re.sub(r"'(?:[^']|'')*'", "''", sql)
    without_idents = re.sub(r"\[[^\]]*\]|\"[^\"]*\"|`[^`]*`", "x", without_strings)
    if ";" in without_idents:
        raise UnsafeQueryError("Only one statement is allowed.")
    first = without_idents.lstrip("( \n\t").split(None, 1)[0].upper() if without_idents.strip() else ""
    if first not in ("SELECT", "WITH"):
        raise UnsafeQueryError("Only SELECT queries are allowed.")
    words = {w.upper() for w in re.findall(r"\b\w+\b", without_idents)}
    bad = words & FORBIDDEN
    if bad:
        raise UnsafeQueryError(f"Forbidden keyword(s): {', '.join(sorted(bad))}.")
    # Access: "FROM table IN 'other.accdb'" reads another database file
    if re.search(r"\bIN\s*''", without_strings, re.I):
        raise UnsafeQueryError("External database references are not allowed.")

    allowed = {t.lower() for t in allowed_tables}
    cte_names = {m.lower() for m in re.findall(r"(?:WITH|,)\s*(\w+)\s+AS\s*\(", without_idents, re.I)}
    tables = {t.lower() for t in referenced_tables(without_strings)}
    unknown = tables - allowed - cte_names
    if unknown:
        raise UnsafeQueryError(f"Query uses table(s) that are not allowed: {', '.join(sorted(unknown))}.")
    if not tables:
        raise UnsafeQueryError("The query must read from at least one dataset table.")
    return sql
