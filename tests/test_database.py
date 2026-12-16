import pandas as pd
import pytest


def test_register_read_and_delete(db, pfe_long):
    info = db.register_dataset(pfe_long, "PFE Example", "pfe.xlsx", "Sheet1", 95.0,
                               log_entries=[{"log_type": "action", "category": "reshape", "details": "x"}])
    assert info.table_name == "ds_pfe_example" and info.row_count == 12
    back = db.read_table(info.table_name, info.dataset_id)
    assert pd.api.types.is_datetime64_any_dtype(back["Period"])
    assert back["Units_Sold"].sum() == 1580
    assert len(db.import_log(info.dataset_id)) == 1
    assert [d.name for d in db.list_datasets()] == ["PFE Example"]

    # re-import with the same name replaces the dataset
    info2 = db.register_dataset(pfe_long.head(4), "PFE Example", "pfe.xlsx", "Sheet1", 90.0)
    assert len(db.list_datasets()) == 1 and info2.row_count == 4

    db.delete_dataset(info2.dataset_id)
    assert db.list_datasets() == []
    assert not db.table_exists("ds_pfe_example")


def test_column_names_are_sanitized(db):
    df = pd.DataFrame({"Unit Price (€)": [1.5], "Date": [pd.Timestamp("2025-01-01")], "1st": ["a"]})
    info = db.register_dataset(df, "Weird names", None, None, None)
    assert list(db.read_table(info.table_name, info.dataset_id).columns) == ["Unit_Price", "Date", "c_1st"]


def test_readonly_connection_blocks_writes(db, pfe_long):
    info = db.register_dataset(pfe_long, "RO", None, None, None)
    with pytest.raises(Exception):
        db.query(f"DELETE FROM {db.quote(info.table_name)}", readonly=True)
    assert len(db.read_table(info.table_name)) == 12


def test_dialect_specific_query(db, pfe_long):
    info = db.register_dataset(pfe_long, "PFE", None, None, None)
    t = db.quote(info.table_name)
    if db.dialect == "access":
        sql = f"SELECT TOP 1 [Product], Sum([Units_Sold]) AS [Total] FROM {t} WHERE Month([Period]) = 3 " \
              f"GROUP BY [Product] ORDER BY Sum([Units_Sold]) DESC"
    else:
        sql = f"SELECT Product, SUM(Units_Sold) AS Total FROM {t} WHERE strftime('%m', Period) = '03' " \
              f"GROUP BY Product ORDER BY Total DESC LIMIT 1"
    res = db.query(sql, readonly=True)
    assert res.iloc[0, 0] == "Mouse" and res.iloc[0, 1] == 300


def test_delete_all_empties_the_database(db, pfe_long):
    for name in ("A", "B"):
        info = db.register_dataset(pfe_long, name, None, None, None)
        db.log_report(info.dataset_id, "pdf", "x.pdf")
    db.log_report(None, "pdf", "y.pdf")
    db.write_table(pfe_long, "ds_orphan")
    assert db.delete_all() == 2
    assert db.list_datasets() == [] and db.list_reports().empty
    assert not any(db.table_exists(t) for t in ("ds_a", "ds_b", "ds_orphan"))
    assert db.register_dataset(pfe_long, "A", None, None, None).row_count == len(pfe_long)   # still usable
