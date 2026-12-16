"""Storage layer: Microsoft Access (via ODBC) with a SQLite fallback.

Every imported Excel sheet becomes one table (``ds_<name>``). Metadata tables
(prefixed ``sbi_``) describe datasets, their columns, the data-quality log of
each import and the generated reports.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

import numpy as np
import pandas as pd

from . import config

ACCESS_DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
log = logging.getLogger("smartbi.db")
META_TABLES = ("sbi_datasets", "sbi_columns", "sbi_import_log", "sbi_reports")


class DatabaseError(RuntimeError):
    pass


# --------------------------------------------------------------------------- helpers
def strip_accents(text: str) -> str:
    """'Catégorie' -> 'Categorie', 'Quantité' -> 'Quantite'."""
    normalized = unicodedata.normalize("NFKD", str(text))
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def slugify(text: str, max_len: int = 50) -> str:
    """Turn any label into a safe SQL identifier: letters, digits and underscores."""
    s = re.sub(r"[^0-9a-zA-Z]+", "_", strip_accents(text)).strip("_").lower()
    if not s:
        s = "data"
    if s[0].isdigit():
        s = "t_" + s
    return s[:max_len]


def safe_column_names(columns: Iterable[Any]) -> list[str]:
    """Sanitize and de-duplicate column names (kept readable, e.g. 'Unit Price' -> 'Unit_Price')."""
    out: list[str] = []
    seen: dict[str, int] = {}
    for i, col in enumerate(columns):
        name = str(col).strip()
        if not name or name.lower().startswith("unnamed"):
            name = f"Column_{i + 1}"
        name = re.sub(r"[^0-9a-zA-Z]+", "_", strip_accents(name)).strip("_") or f"Column_{i + 1}"
        if name[0].isdigit():
            name = "c_" + name
        name = name[:60]
        key = name.lower()
        if key in seen:
            seen[key] += 1
            name = f"{name}_{seen[key]}"
        else:
            seen[key] = 1
        out.append(name)
    return out


def _to_python(value: Any) -> Any:
    """Convert numpy/pandas scalars to plain Python values accepted by DB drivers."""
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp, dt.datetime)):
        if pd.isna(value):
            return None
        return pd.Timestamp(value).to_pydatetime().replace(tzinfo=None)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return None if math.isnan(value) else float(value)
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def column_kind(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "bool"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime"
    if pd.api.types.is_integer_dtype(series):
        return "int"
    if pd.api.types.is_numeric_dtype(series):
        return "float"
    return "text"


@dataclass
class DatasetInfo:
    dataset_id: int
    name: str
    table_name: str
    source_file: str | None
    sheet_name: str | None
    row_count: int
    col_count: int
    quality_score: float | None
    imported_at: dt.datetime | None


# --------------------------------------------------------------------------- base class
class Database:
    dialect = "generic"
    backend_label = "generic"

    # DDL type names, overridden by subclasses
    T_PK = T_INT = T_REAL = T_TEXT = T_MEMO = T_DT = T_BOOL = ""

    def __init__(self, path: Path):
        self.path = Path(path)

    # -- connection -------------------------------------------------------------
    @contextmanager
    def connect(self, readonly: bool = False) -> Iterator[Any]:  # pragma: no cover - abstract
        raise NotImplementedError
        yield

    def _list_tables(self, conn) -> list[str]:  # pragma: no cover - abstract
        raise NotImplementedError

    def _last_id(self, cursor) -> int:  # pragma: no cover - abstract
        raise NotImplementedError

    def quote(self, name: str) -> str:
        return f"[{name}]"

    def _encode(self, value: Any) -> Any:
        return _to_python(value)

    # -- schema -----------------------------------------------------------------
    def init_schema(self) -> None:
        ddl = {
            "sbi_datasets": f"""CREATE TABLE sbi_datasets (
                dataset_id {self.T_PK},
                name {self.T_TEXT} NOT NULL,
                table_name {self.T_TEXT} NOT NULL,
                source_file {self.T_TEXT},
                sheet_name {self.T_TEXT},
                row_count {self.T_INT},
                col_count {self.T_INT},
                quality_score {self.T_REAL},
                imported_at {self.T_DT},
                CONSTRAINT uq_dataset_table UNIQUE (table_name))""",
            "sbi_columns": f"""CREATE TABLE sbi_columns (
                column_id {self.T_PK},
                dataset_id {self.T_INT} NOT NULL,
                column_name {self.T_TEXT} NOT NULL,
                original_name {self.T_TEXT},
                data_type {self.T_TEXT},
                position_no {self.T_INT},
                CONSTRAINT fk_columns_dataset FOREIGN KEY (dataset_id)
                    REFERENCES sbi_datasets (dataset_id))""",
            "sbi_import_log": f"""CREATE TABLE sbi_import_log (
                log_id {self.T_PK},
                dataset_id {self.T_INT} NOT NULL,
                log_type {self.T_TEXT},
                category {self.T_TEXT},
                column_name {self.T_TEXT},
                details {self.T_MEMO},
                affected_rows {self.T_INT},
                logged_at {self.T_DT},
                CONSTRAINT fk_log_dataset FOREIGN KEY (dataset_id)
                    REFERENCES sbi_datasets (dataset_id))""",
            "sbi_reports": f"""CREATE TABLE sbi_reports (
                report_id {self.T_PK},
                dataset_id {self.T_INT},
                report_type {self.T_TEXT},
                file_path {self.T_MEMO},
                created_at {self.T_DT},
                CONSTRAINT fk_reports_dataset FOREIGN KEY (dataset_id)
                    REFERENCES sbi_datasets (dataset_id))""",
        }
        with self.connect() as conn:
            existing = {t.lower() for t in self._list_tables(conn)}
            cur = conn.cursor()
            for table in META_TABLES:
                if table not in existing:
                    cur.execute(ddl[table])
            conn.commit()

    def _sql_type(self, kind: str, series: pd.Series) -> str:
        if kind == "bool":
            return self.T_BOOL
        if kind == "datetime":
            return self.T_DT
        if kind == "int":
            s = series.dropna()
            if s.empty or (s.abs().max() < 2**31):
                return self.T_INT
            return self.T_REAL
        if kind == "float":
            return self.T_REAL
        max_len = series.dropna().astype(str).str.len().max() if series.notna().any() else 0
        return self.T_MEMO if (max_len or 0) > 255 else self.T_TEXT

    # -- data tables ------------------------------------------------------------
    def table_exists(self, table_name: str) -> bool:
        with self.connect() as conn:
            return table_name.lower() in {t.lower() for t in self._list_tables(conn)}

    def write_table(self, df: pd.DataFrame, table_name: str) -> None:
        """(Re)create ``table_name`` from a DataFrame and bulk insert its rows."""
        df = df.copy()
        df.columns = safe_column_names(df.columns)
        kinds = {c: column_kind(df[c]) for c in df.columns}
        col_defs = ", ".join(
            f"{self.quote(c)} {self._sql_type(kinds[c], df[c])}" for c in df.columns
        )
        placeholders = ", ".join("?" for _ in df.columns)
        cols_sql = ", ".join(self.quote(c) for c in df.columns)
        rows = [
            tuple(self._encode(v) for v in row)
            for row in df.astype(object).itertuples(index=False, name=None)
        ]
        with self.connect() as conn:
            cur = conn.cursor()
            if table_name.lower() in {t.lower() for t in self._list_tables(conn)}:
                cur.execute(f"DROP TABLE {self.quote(table_name)}")
            cur.execute(f"CREATE TABLE {self.quote(table_name)} ({col_defs})")
            if rows:
                sql = f"INSERT INTO {self.quote(table_name)} ({cols_sql}) VALUES ({placeholders})"
                for start in range(0, len(rows), 1000):
                    cur.executemany(sql, rows[start:start + 1000])
            conn.commit()

    def drop_table(self, table_name: str) -> None:
        with self.connect() as conn:
            if table_name.lower() in {t.lower() for t in self._list_tables(conn)}:
                conn.cursor().execute(f"DROP TABLE {self.quote(table_name)}")
                conn.commit()

    def query(self, sql: str, params: tuple | list = (), readonly: bool = False,
              max_rows: int | None = None) -> pd.DataFrame:
        with self.connect(readonly=readonly) as conn:
            cur = conn.cursor()
            cur.execute(sql, params) if params else cur.execute(sql)
            if cur.description is None:
                return pd.DataFrame()
            cols = [d[0] for d in cur.description]
            data = cur.fetchmany(max_rows) if max_rows else cur.fetchall()
            return pd.DataFrame([tuple(r) for r in data], columns=cols)

    def read_table(self, table_name: str, dataset_id: int | None = None) -> pd.DataFrame:
        df = self.query(f"SELECT * FROM {self.quote(table_name)}")
        if dataset_id is not None:
            types = self.column_types(dataset_id)
            for col, kind in types.items():
                if col not in df.columns:
                    continue
                if kind == "datetime":
                    df[col] = pd.to_datetime(df[col], errors="coerce")
                elif kind in ("int", "float"):
                    df[col] = pd.to_numeric(df[col], errors="coerce")
                elif kind == "bool":
                    df[col] = df[col].astype("boolean")
        return df

    # -- metadata ---------------------------------------------------------------
    def register_dataset(self, df: pd.DataFrame, name: str, source_file: str | None,
                         sheet_name: str | None, quality_score: float | None,
                         original_columns: list[str] | None = None,
                         log_entries: list[dict] | None = None,
                         replace: bool = True) -> DatasetInfo:
        """Store a cleaned DataFrame as a new dataset (table + metadata + import log)."""
        table_name = "ds_" + slugify(name)
        existing = self.get_dataset_by_table(table_name)
        if existing:
            if not replace:
                raise DatabaseError(f"A dataset named '{name}' already exists.")
            self.delete_dataset(existing.dataset_id)

        df = df.copy()
        df.columns = safe_column_names(df.columns)
        self.write_table(df, table_name)
        now = dt.datetime.now().replace(microsecond=0)
        with self.connect() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO sbi_datasets (name, table_name, source_file, sheet_name, row_count, "
                "col_count, quality_score, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (name, table_name, source_file, sheet_name, int(len(df)), int(df.shape[1]),
                 None if quality_score is None else float(quality_score), self._encode(now)),
            )
            dataset_id = self._last_id(cur)
            originals = original_columns or list(df.columns)
            cur.executemany(
                "INSERT INTO sbi_columns (dataset_id, column_name, original_name, data_type, position_no) "
                "VALUES (?, ?, ?, ?, ?)",
                [(dataset_id, c, str(originals[i]) if i < len(originals) else c,
                  column_kind(df[c]), i) for i, c in enumerate(df.columns)],
            )
            for entry in log_entries or []:
                cur.execute(
                    "INSERT INTO sbi_import_log (dataset_id, log_type, category, column_name, details, "
                    "affected_rows, logged_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (dataset_id, entry.get("log_type", "info"), entry.get("category", ""),
                     entry.get("column") or None, str(entry.get("details", "")),
                     int(entry.get("affected_rows") or 0), self._encode(now)),
                )
            conn.commit()
        info = self.get_dataset(dataset_id)
        assert info is not None
        log.info("Dataset saved: %s -> %s (%d rows, %d columns)", name, table_name, len(df), df.shape[1])
        return info

    def _row_to_info(self, row: pd.Series) -> DatasetInfo:
        imported = row.get("imported_at")
        return DatasetInfo(
            dataset_id=int(row["dataset_id"]), name=row["name"], table_name=row["table_name"],
            source_file=row.get("source_file"), sheet_name=row.get("sheet_name"),
            row_count=int(row["row_count"] or 0), col_count=int(row["col_count"] or 0),
            quality_score=None if pd.isna(row.get("quality_score")) else float(row["quality_score"]),
            imported_at=pd.to_datetime(imported) if imported is not None else None,
        )

    def list_datasets(self) -> list[DatasetInfo]:
        df = self.query("SELECT * FROM sbi_datasets ORDER BY dataset_id DESC")
        return [self._row_to_info(r) for _, r in df.iterrows()]

    def get_dataset(self, dataset_id: int) -> DatasetInfo | None:
        df = self.query("SELECT * FROM sbi_datasets WHERE dataset_id = ?", (int(dataset_id),))
        return None if df.empty else self._row_to_info(df.iloc[0])

    def get_dataset_by_table(self, table_name: str) -> DatasetInfo | None:
        df = self.query("SELECT * FROM sbi_datasets WHERE table_name = ?", (table_name,))
        return None if df.empty else self._row_to_info(df.iloc[0])

    def column_types(self, dataset_id: int) -> dict[str, str]:
        df = self.query(
            "SELECT column_name, data_type FROM sbi_columns WHERE dataset_id = ? ORDER BY position_no",
            (int(dataset_id),),
        )
        return dict(zip(df["column_name"], df["data_type"])) if not df.empty else {}

    def original_titles(self, dataset_id: int) -> dict[str, str]:
        """Column name in the database -> title in the Excel file."""
        df = self.query("SELECT column_name, original_name FROM sbi_columns WHERE dataset_id = ?", (int(dataset_id),))
        return {} if df.empty else {c: (o or c) for c, o in zip(df["column_name"], df["original_name"])}

    def import_log(self, dataset_id: int) -> pd.DataFrame:
        return self.query(
            "SELECT log_type, category, column_name, details, affected_rows, logged_at "
            "FROM sbi_import_log WHERE dataset_id = ? ORDER BY log_id",
            (int(dataset_id),),
        )

    def log_report(self, dataset_id: int | None, report_type: str, file_path: str) -> None:
        with self.connect() as conn:
            conn.cursor().execute(
                "INSERT INTO sbi_reports (dataset_id, report_type, file_path, created_at) VALUES (?, ?, ?, ?)",
                (dataset_id, report_type, file_path,
                 self._encode(dt.datetime.now().replace(microsecond=0))),
            )
            conn.commit()

    def list_reports(self) -> pd.DataFrame:
        return self.query(
            "SELECT r.report_id, d.name AS dataset, r.report_type, r.file_path, r.created_at "
            "FROM sbi_reports AS r LEFT JOIN sbi_datasets AS d ON r.dataset_id = d.dataset_id "
            "ORDER BY r.report_id DESC"
        )

    def delete_dataset(self, dataset_id: int) -> None:
        info = self.get_dataset(dataset_id)
        if info is None:
            return
        log.info("Dataset deleted: %s (%s)", info.name, info.table_name)
        with self.connect() as conn:
            cur = conn.cursor()
            for table in ("sbi_columns", "sbi_import_log", "sbi_reports"):
                cur.execute(f"DELETE FROM {table} WHERE dataset_id = ?", (int(dataset_id),))
            cur.execute("DELETE FROM sbi_datasets WHERE dataset_id = ?", (int(dataset_id),))
            conn.commit()
        self.drop_table(info.table_name)

    def delete_all(self) -> int:
        """Delete every dataset with its metadata, log and report history. Returns the number of datasets."""
        datasets = self.list_datasets()
        for info in datasets:
            self.delete_dataset(info.dataset_id)
        with self.connect() as conn:
            conn.cursor().execute("DELETE FROM sbi_reports")
            conn.commit()
            leftovers = [t for t in self._list_tables(conn) if t.lower().startswith("ds_")]
        for table in leftovers:      # tables without metadata, e.g. after an interrupted import
            self.drop_table(table)
        log.info("Database emptied: %d dataset(s) deleted", len(datasets))
        return len(datasets)


# --------------------------------------------------------------------------- Access
class AccessDatabase(Database):
    dialect = "access"
    backend_label = "Microsoft Access"
    T_PK = "COUNTER PRIMARY KEY"
    T_INT = "LONG"
    T_REAL = "DOUBLE"
    T_TEXT = "TEXT(255)"
    T_MEMO = "LONGTEXT"
    T_DT = "DATETIME"
    T_BOOL = "BIT"

    def __init__(self, path: Path):
        super().__init__(path)
        if not self.path.exists():
            self._create_file()

    def _create_file(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            import win32com.client  # type: ignore
        except ImportError as exc:  # pragma: no cover - platform specific
            raise DatabaseError("pywin32 is required to create a new Access database.") from exc
        catalog = win32com.client.Dispatch("ADOX.Catalog")
        catalog.Create(f"Provider=Microsoft.ACE.OLEDB.12.0;Data Source={self.path.resolve()}")
        catalog.ActiveConnection.Close()

    @contextmanager
    def connect(self, readonly: bool = False):
        import pyodbc  # type: ignore

        conn_str = f"DRIVER={{{ACCESS_DRIVER}}};DBQ={self.path.resolve()};"
        if readonly:
            conn_str += "ReadOnly=1;"
        conn = pyodbc.connect(conn_str, autocommit=False)
        try:
            yield conn
        finally:
            conn.close()

    def _list_tables(self, conn) -> list[str]:
        return [t.table_name for t in conn.cursor().tables(tableType="TABLE")]

    def _last_id(self, cursor) -> int:
        return int(cursor.execute("SELECT @@IDENTITY").fetchone()[0])


# --------------------------------------------------------------------------- SQLite
class SQLiteDatabase(Database):
    dialect = "sqlite"
    backend_label = "SQLite (fallback)"
    T_PK = "INTEGER PRIMARY KEY AUTOINCREMENT"
    T_INT = "INTEGER"
    T_REAL = "REAL"
    T_TEXT = "TEXT"
    T_MEMO = "TEXT"
    T_DT = "TIMESTAMP"
    T_BOOL = "INTEGER"

    def quote(self, name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    def _encode(self, value: Any) -> Any:
        value = _to_python(value)
        if isinstance(value, dt.datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S")
        return value

    @contextmanager
    def connect(self, readonly: bool = False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if readonly:
            conn = sqlite3.connect(f"file:{self.path.resolve().as_posix()}?mode=ro", uri=True)
        else:
            conn = sqlite3.connect(str(self.path))
            conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def _list_tables(self, conn) -> list[str]:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        return [r[0] for r in rows if not r[0].startswith("sqlite_")]

    def _last_id(self, cursor) -> int:
        return int(cursor.lastrowid)


# --------------------------------------------------------------------------- factory
def access_available() -> bool:
    try:
        import pyodbc  # type: ignore

        return ACCESS_DRIVER in pyodbc.drivers()
    except Exception:
        return False


def get_database(backend: str | None = None, path: Path | None = None) -> Database:
    backend = (backend or config.DB_BACKEND).lower()
    if backend == "access" or (backend == "auto" and access_available()):
        db: Database = AccessDatabase(path or config.ACCESS_DB_PATH)
    else:
        db = SQLiteDatabase(path or config.SQLITE_DB_PATH)
    db.init_schema()
    return db
