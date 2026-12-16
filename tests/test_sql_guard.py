import pytest

from smartbi.sql_guard import UnsafeQueryError, referenced_tables, validate_select

ALLOWED = {"ds_sales", "ds_expenses"}


@pytest.mark.parametrize("sql", [
    "SELECT * FROM [ds_sales]",
    "SELECT TOP 5 [Product], Sum([Revenue]) AS [Total] FROM [ds_sales] GROUP BY [Product] ORDER BY Sum([Revenue]) DESC",
    "SELECT s.[Product] FROM [ds_sales] AS s INNER JOIN [ds_expenses] AS e ON s.[Month] = e.[Month]",
    "SELECT COUNT(*) FROM (SELECT DISTINCT [Customer] FROM [ds_sales]) AS q",
    "SELECT * FROM ds_sales WHERE [Product] = 'x; DROP TABLE y'",
    "SELECT * FROM ds_sales WHERE [Region] IN ('North', 'South')",
    "```sql\nSELECT * FROM ds_sales;\n```",
    'WITH t AS (SELECT * FROM "ds_sales") SELECT * FROM t',
])
def test_accepts_safe_selects(sql):
    assert validate_select(sql, ALLOWED)


@pytest.mark.parametrize("sql", [
    "DELETE FROM ds_sales",
    "DROP TABLE ds_sales",
    "SELECT * FROM ds_sales; DROP TABLE ds_sales",
    "SELECT * INTO copy FROM ds_sales",
    "SELECT * FROM sbi_datasets",
    "SELECT * FROM ds_sales a, secret b",
    "SELECT * FROM ds_sales a INNER JOIN ds_expenses b ON a.x = b.x, secret c",
    "SELECT * FROM ds_sales WHERE x IN (SELECT y FROM secret)",
    "SELECT * FROM ds_sales -- comment",
    "SELECT * FROM [Excel 8.0;DATABASE=C:\\x.xls].[Sheet1$]",
    "SELECT * FROM ds_sales IN 'C:\\other.accdb'",
    "UPDATE ds_sales SET [Revenue] = 0",
    "SELECT 1",
    "",
])
def test_rejects_unsafe_queries(sql):
    with pytest.raises(UnsafeQueryError):
        validate_select(sql, ALLOWED)


def test_referenced_tables_with_joins_and_subqueries():
    sql = ("SELECT * FROM a INNER JOIN b ON a.x = b.x LEFT JOIN (SELECT * FROM c) AS q ON q.y = a.y, d "
           "WHERE a.z IN (SELECT z FROM e)")
    assert referenced_tables(sql) == {"a", "b", "c", "d", "e"}
