"""Generate realistic (fictional) business Excel files for demos and tests.

The sales workbook intentionally contains data-quality problems (title rows above
the header, duplicates, missing values, inconsistent labels, numbers stored as
text) so the ETL module has something to detect and fix.

Used by the test-suite only (not part of the application).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from smartbi import config

PRODUCTS = [
    # name, category, unit price, unit cost, base monthly qty, monthly growth, seasonality strength
    ("Laptop", "Computers", 850, 690, 60, 0.004, 0.35),
    ("Monitor", "Computers", 210, 150, 45, 0.030, 0.10),
    ("Keyboard", "Accessories", 35, 21, 90, -0.035, 0.05),
    ("Mouse", "Accessories", 18, 8, 120, 0.040, 0.05),
    ("Headset", "Audio", 60, 37, 50, 0.010, 0.15),
    ("Webcam", "Accessories", 55, 34, 35, -0.010, 0.05),
    ("Printer", "Office", 180, 142, 20, -0.005, 0.10),
    ("Desk Chair", "Furniture", 140, 88, 25, 0.008, 0.10),
    ("USB-C Hub", "Accessories", 40, 21, 55, 0.025, 0.05),
    ("Smartphone", "Mobile", 420, 352, 40, 0.012, 0.30),
]
REGIONS = {"North": 1.2, "South": 0.9, "East": 1.0, "West": 0.8, "Center": 1.1}
CHANNELS = {"Online": 0.45, "Store": 0.35, "Distributor": 0.20}
_PREFIX = ["Atlas", "Nova", "Cedar", "Orion", "Blue Harbor", "Summit", "Pioneer", "Maple", "Vertex", "Sahara",
           "Lumen", "Delta", "Horizon", "Granite", "Coral"]
_SUFFIX = ["Retail", "Office Supply", "Tech Store", "Trading", "Solutions"]


def _customers(rng: np.random.Generator, n: int = 45) -> list[str]:
    names = {f"{rng.choice(_PREFIX)} {rng.choice(_SUFFIX)}" for _ in range(n * 3)}
    return sorted(names)[:n]


def make_sales(seed: int = 7, start: str = "2024-01-01", months: int = 24) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    customers = _customers(rng)
    rows = []
    order_id = 10000
    month_starts = pd.date_range(start, periods=months, freq="MS")
    for m_idx, month in enumerate(month_starts):
        days = pd.Timedelta(days=month.days_in_month)
        for name, cat, price, cost, base, growth, season in PRODUCTS:
            seasonal = 1 + season * (np.sin((month.month - 3) / 12 * 2 * np.pi) * 0.4
                                     + (0.8 if month.month in (9, 11, 12) else 0))
            expected_qty = base * (1 + growth) ** m_idx * seasonal
            n_orders = max(1, rng.poisson(max(expected_qty / 6, 1)))
            qtys = rng.multinomial(int(round(expected_qty)), np.ones(n_orders) / n_orders)
            for q in qtys:
                if q <= 0:
                    continue
                order_id += 1
                region = rng.choice(list(REGIONS), p=np.array(list(REGIONS.values())) / sum(REGIONS.values()))
                channel = rng.choice(list(CHANNELS), p=list(CHANNELS.values()))
                unit_price = round(price * rng.uniform(0.95, 1.05) * (0.97 if channel == "Distributor" else 1), 2)
                date = month + pd.Timedelta(seconds=int(rng.uniform(0, days.total_seconds())))
                rows.append([order_id, date.normalize(), rng.choice(customers), region, channel, cat, name,
                             int(q), unit_price, cost])
    df = pd.DataFrame(rows, columns=["Order ID", "Order Date", "Customer", "Region", "Channel", "Category",
                                     "Product", "Quantity", "Unit Price", "Unit Cost"])
    # Business event / anomaly: a bulk order of monitors in July 2025
    spike = pd.DataFrame([[order_id + 1, pd.Timestamp("2025-07-15"), customers[0], "North", "Distributor",
                           "Computers", "Monitor", 420, 189.0, 150]], columns=df.columns)
    df = pd.concat([df, spike], ignore_index=True)
    df["Revenue"] = (df["Quantity"] * df["Unit Price"]).round(2)
    df["Cost"] = (df["Quantity"] * df["Unit Cost"]).round(2)
    df["Profit"] = (df["Revenue"] - df["Cost"]).round(2)
    df = df.drop(columns=["Unit Cost"]).sort_values("Order Date").reset_index(drop=True)
    return df


def add_quality_problems(df: pd.DataFrame, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dirty = df.copy().astype({"Quantity": object, "Unit Price": object, "Region": object})
    n = len(dirty)
    idx = rng.choice(n, size=int(n * 0.03), replace=False)
    dirty.loc[idx, "Region"] = [rng.choice([r.upper(), r.lower(), f" {r}"]) for r in dirty.loc[idx, "Region"]]
    idx = rng.choice(n, size=int(n * 0.015), replace=False)
    dirty.loc[idx, "Region"] = None
    idx = rng.choice(n, size=int(n * 0.01), replace=False)
    dirty.loc[idx, "Quantity"] = [f"{q} " for q in dirty.loc[idx, "Quantity"]]
    idx = rng.choice(n, size=int(n * 0.008), replace=False)
    dirty.loc[idx, "Unit Price"] = None
    idx = rng.choice(n, size=int(n * 0.02), replace=False)
    dirty.loc[idx, "Product"] = [f"{p} " for p in dirty.loc[idx, "Product"]]
    dupes = dirty.sample(20, random_state=seed)
    dirty = pd.concat([dirty, dupes]).sort_values("Order Date").reset_index(drop=True)
    return dirty


def make_expenses(seed: int = 3, start: str = "2024-01-01", months: int = 24) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    departments = {"Marketing": 18000, "Sales": 26000, "Logistics": 21000, "IT": 15000, "HR": 9000}
    types = {"Salaries": 0.6, "Operations": 0.25, "Travel": 0.08, "Training": 0.07}
    rows = []
    for m_idx, month in enumerate(pd.date_range(start, periods=months, freq="MS")):
        for dep, base in departments.items():
            for t, share in types.items():
                budget = round(base * share * (1.01 ** m_idx), -1)
                amount = budget * rng.normal(1.0, 0.06)
                if dep == "Logistics" and t == "Operations" and month >= pd.Timestamp("2025-04-01"):
                    amount *= 1.35  # fuel / transport cost overrun
                rows.append([month, dep, t, round(amount, 2), budget])
    return pd.DataFrame(rows, columns=["Month", "Department", "Expense Type", "Amount", "Budget"])


def make_pfe_example() -> pd.DataFrame:
    return pd.DataFrame({
        "Product": ["Laptop", "Mouse", "Keyboard", "Monitor"],
        "January": [120, 200, 100, 50],
        "February": [150, 250, 80, 70],
        "March": [90, 300, 60, 110],
    })


def write_samples(target_dir: Path | None = None) -> list[Path]:
    target = Path(target_dir or config.DATA_DIR)
    target.mkdir(parents=True, exist_ok=True)
    sales_path = target / "sample_company_data.xlsx"
    with pd.ExcelWriter(sales_path, engine="openpyxl", datetime_format="yyyy-mm-dd") as writer:
        sales = add_quality_problems(make_sales())
        sales.to_excel(writer, sheet_name="Sales", index=False, startrow=2)
        make_expenses().to_excel(writer, sheet_name="Expenses", index=False)
        ws = writer.sheets["Sales"]
        ws["A1"] = "Fictional IT equipment distributor - Sales journal 2024-2025 (demo data)"
    example_path = target / "pfe_example_sales.xlsx"
    make_pfe_example().to_excel(example_path, index=False, sheet_name="Sales Q1")
    return [sales_path, example_path]


if __name__ == "__main__":
    for p in write_samples():
        print("written:", p)
