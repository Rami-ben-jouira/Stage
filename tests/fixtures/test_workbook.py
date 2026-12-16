"""Full acceptance-test material for SmartBI.

Produces two files:
- SmartBI_Full_Test.xlsx : the workbook to upload (4 sheets, realistic data-quality problems)
- SmartBI_Test_Plan.xlsx : step-by-step checklist + AI questions with the exact expected answers,
                            computed from the clean ground-truth data before it was "dirtied".

All companies, shops and people are fictional.
Regenerate:  python -m tests.fixtures.test_workbook   (writes to ./testing)
"""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from smartbi import config

YEAR = 2025
CA = "Chiffre d'affaires (DT)"
MONTHS_FR = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre",
             "Novembre", "Décembre"]
MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December"]

# name, category, unit price (DT), cost ratio, base monthly qty, monthly growth
PRODUCTS = [
    ("Huile d'olive 1L", "Épicerie", 18.50, 0.72, 120, 0.06),
    ("Café moulu 250g", "Épicerie", 9.80, 0.65, 200, -0.06),
    ("Couscous 1kg", "Épicerie", 2.90, 0.75, 400, 0.0),
    ("Eau minérale 1.5L", "Boissons", 0.95, 0.60, 900, 0.01),
    ("Jus d'orange 1L", "Boissons", 3.60, 0.62, 250, 0.015),
    ("Yaourt nature", "Produits laitiers", 0.75, 0.68, 700, 0.005),
    ("Fromage 200g", "Produits laitiers", 7.20, 0.70, 150, 0.01),
    ("Savon 125g", "Hygiène", 1.60, 0.55, 300, 0.0),
    ("Shampooing 400ml", "Hygiène", 8.90, 0.58, 110, 0.02),
]
CITIES = {"Tunis": 0.35, "Sfax": 0.20, "Sousse": 0.20, "Bizerte": 0.10, "Nabeul": 0.15}
CHANNELS = {"Détail": 0.55, "Grossiste": 0.30, "En ligne": 0.15}
SHOPS = ["Superette Ennour", "Magasin El Baraka", "Épicerie Yasmine", "Supermarché Le Phare", "Superette Essalem",
         "Magasin Les Oliviers", "Épicerie du Port", "Market Jasmin", "Superette Al Amal", "Magasin Ez-Zitouna",
         "Épicerie La Médina", "Market Horizon", "Superette Rayhana", "Magasin Le Palmier", "Épicerie Najma"]
DEPARTMENTS = {"Commercial": 42000, "Marketing": 18000, "Logistique": 31000, "Informatique": 15000,
               "Ressources humaines": 9000, "Finance": 11000}
FIRST = ["Amine", "Sarra", "Youssef", "Ines", "Mehdi", "Nour", "Karim", "Rim", "Walid", "Hiba", "Omar", "Salma",
         "Fares", "Mariem", "Bilel", "Emna", "Hamza", "Asma", "Skander", "Lina"]
LAST = ["Ben Salem", "Trabelsi", "Gharbi", "Jlassi", "Mansouri", "Bouazizi", "Hammami", "Chaabane", "Ferchichi",
        "Ayari", "Khelifi", "Dridi", "Sassi", "Mejri", "Ouni"]


# --------------------------------------------------------------------------- ground truth
def _season(name: str, month: int) -> float:
    if name.startswith("Eau") and month in (6, 7, 8):
        return 1.4                      # summer
    if name.startswith("Jus") and month == 3:
        return 2.2                      # Ramadan peak (March 2025) -> anomaly spike
    if name.startswith("Fromage") and month == 10:
        return 0.15                     # stock-out in October -> anomaly drop
    return 1.0


def make_sales_truth(seed: int = 2025) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for m in range(1, 13):
        start = pd.Timestamp(YEAR, m, 1)
        for name, cat, price, cost_ratio, base, growth in PRODUCTS:
            month_qty = int(round(base * (1 + growth) ** (m - 1) * _season(name, m)))
            n_orders = max(2, month_qty // 40)
            split = rng.multinomial(month_qty - n_orders, np.ones(n_orders) / n_orders) + 1
            for q in split:
                city = rng.choice(list(CITIES), p=list(CITIES.values()))
                channel = rng.choice(list(CHANNELS), p=list(CHANNELS.values()))
                unit = round(price * (0.95 if channel == "Grossiste" else 1.0), 2)
                day = int(rng.integers(0, start.days_in_month))
                rows.append([start + pd.Timedelta(days=day), rng.choice(SHOPS), city, channel, cat, name,
                             int(q), unit, round(unit * cost_ratio, 3)])
    df = pd.DataFrame(rows, columns=["Date Commande", "Client", "Ville", "Canal", "Catégorie", "Produit",
                                     "Quantité", "Prix Unitaire (DT)", "_unit_cost"])
    # a few customer returns (negative quantities) - real business events, not errors
    returns = df.sample(12, random_state=seed).copy()
    returns["Quantité"] = -rng.integers(1, 6, size=len(returns))
    returns["Date Commande"] = returns["Date Commande"] + pd.Timedelta(days=3)
    returns["Date Commande"] = returns["Date Commande"].clip(upper=pd.Timestamp(YEAR, 12, 31))
    df = pd.concat([df, returns], ignore_index=True).sort_values(["Date Commande", "Produit"], kind="stable")
    df["Chiffre d'affaires (DT)"] = (df["Quantité"] * df["Prix Unitaire (DT)"]).round(2)
    df["Coût (DT)"] = (df["Quantité"] * df["_unit_cost"]).round(2)
    df["Marge (DT)"] = (df["Chiffre d'affaires (DT)"] - df["Coût (DT)"]).round(2)
    df = df.drop(columns="_unit_cost").reset_index(drop=True)
    df.insert(0, "N° Commande", np.arange(250001, 250001 + len(df)))
    return df


def make_budget_truth(seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for dep, base in DEPARTMENTS.items():
        values = [round(base * (1.0 + 0.01 * m) * rng.uniform(0.97, 1.03), -1) for m in range(12)]
        if dep == "Marketing":
            values[8] *= 1.8            # back-to-school campaign in September
        rows.append([dep] + [float(v) for v in values])
    return pd.DataFrame(rows, columns=["Département"] + MONTHS_FR)


def make_employees_truth(seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    grid = {"Commercial": (1600, 3200), "Marketing": (1800, 3400), "Logistique": (1300, 2600),
            "Informatique": (2400, 4800), "Ressources humaines": (1700, 3000), "Finance": (2000, 4200)}
    sizes = {"Commercial": 12, "Marketing": 5, "Logistique": 10, "Informatique": 6, "Ressources humaines": 4,
             "Finance": 5}
    rows, mat = [], 1001
    names = set()
    for dep, n in sizes.items():
        for _ in range(n):
            while True:
                name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                if name not in names:
                    names.add(name)
                    break
            lo, hi = grid[dep]
            hired = pd.Timestamp(2012, 1, 1) + pd.Timedelta(days=int(rng.integers(0, 365 * 13)))
            rows.append([f"EMP{mat}", name, dep, hired.normalize(), int(round(rng.uniform(lo, hi), -1)),
                         rng.choice(list(CITIES), p=list(CITIES.values()))])
            mat += 1
    return pd.DataFrame(rows, columns=["Matricule", "Nom", "Département", "Date d'embauche", "Salaire (DT)", "Ville"])


def make_stock_truth() -> pd.DataFrame:
    current = [85, 40, 620, 2100, 380, 900, 25, 510, 60]
    minimum = [100, 150, 300, 1000, 200, 600, 80, 250, 90]
    return pd.DataFrame({
        "Code Produit": [f"P{i:03d}" for i in range(1, len(PRODUCTS) + 1)],
        "Produit": [p[0] for p in PRODUCTS],
        "Catégorie": [p[1] for p in PRODUCTS],
        "Stock actuel": current,
        "Stock minimum": minimum,
        "Prix d'achat (DT)": [round(p[2] * p[3], 3) for p in PRODUCTS],
    })


# --------------------------------------------------------------------------- dirtying
def dirty_sales(truth: pd.DataFrame, seed: int = 99) -> tuple[pd.DataFrame, dict]:
    rng = np.random.default_rng(seed)
    df = truth.copy().astype(object)
    n = len(df)
    counts = {}

    def pick(share):
        return rng.choice(n, size=max(1, int(n * share)), replace=False)

    idx = pick(0.04)
    df.loc[idx, "Ville"] = [rng.choice([v.upper(), v.lower(), f" {v} "]) for v in df.loc[idx, "Ville"]]
    counts["ville_variants"] = len(idx)
    idx = pick(0.01)
    df.loc[idx, "Ville"] = None
    counts["ville_missing"] = len(idx)
    idx = pick(0.02)
    df.loc[idx, "Quantité"] = [f"{q} " for q in df.loc[idx, "Quantité"]]
    counts["qty_as_text"] = len(idx)
    idx = pick(0.02)
    df.loc[idx, "Chiffre d'affaires (DT)"] = [f"{v:,.2f} DT".replace(",", " ").replace(".", ",")
                                             for v in truth.loc[idx, "Chiffre d'affaires (DT)"]]
    counts["amount_as_text"] = len(idx)
    idx = pick(0.03)
    df.loc[idx, "Date Commande"] = [d.strftime("%Y-%m-%d") for d in truth.loc[idx, "Date Commande"]]
    counts["date_as_text"] = len(idx)
    idx = pick(0.01)
    df.loc[idx, "Prix Unitaire (DT)"] = None
    counts["price_missing"] = len(idx)
    df["Commentaire"] = None
    dupes = df.sample(25, random_state=seed)
    df = pd.concat([df, dupes]).sort_index(kind="stable").reset_index(drop=True)
    counts["duplicates"] = 25
    blank = pd.DataFrame([[None] * df.shape[1]] * 2, columns=df.columns)
    df = pd.concat([df.iloc[:400], blank, df.iloc[400:]], ignore_index=True)
    counts["empty_rows"] = 2
    total = {c: None for c in df.columns}
    total["N° Commande"] = "TOTAL"
    for c in ("Quantité", "Chiffre d'affaires (DT)", "Coût (DT)", "Marge (DT)"):
        total[c] = float(truth[c].sum())
    df = pd.concat([df, pd.DataFrame([total])], ignore_index=True)
    counts["total_rows"] = 1
    return df, counts


def dirty_employees(truth: pd.DataFrame) -> pd.DataFrame:
    df = truth.copy().astype(object)
    for i in (2, 9, 17, 30):
        df.loc[i, "Salaire (DT)"] = f"{int(truth.loc[i, 'Salaire (DT)']):,} DT".replace(",", " ")
    # change the spelling only (never the department itself) so the expected answers stay valid
    df.loc[truth.index[truth["Département"] == "Commercial"][5], "Département"] = "commercial"
    df.loc[truth.index[truth["Département"] == "Informatique"][1], "Département"] = "INFORMATIQUE"
    return df


# --------------------------------------------------------------------------- expected answers
def expected_answers(sales: pd.DataFrame, budget: pd.DataFrame, emp: pd.DataFrame, stock: pd.DataFrame) -> list[dict]:
    ca, qty, mrg = "Chiffre d'affaires (DT)", "Quantité", "Marge (DT)"
    s = sales.assign(month=sales["Date Commande"].dt.month)
    q = []

    def add(dataset, question, answer, check):
        q.append({"Dataset": dataset, "Question to ask the AI assistant": question, "Expected answer": answer,
                  "What it tests": check})

    total = s[ca].sum()
    add("Ventes 2025", "What is the total revenue (chiffre d'affaires) for 2025?", f"{total:,.2f} DT",
        "Simple aggregation")
    by_prod = s.groupby("Produit")[ca].sum().sort_values(ascending=False)
    add("Ventes 2025", "Which product generated the most revenue?",
        f"{by_prod.index[0]} – {by_prod.iloc[0]:,.2f} DT", "Ranking + apostrophe in product name")
    mar = s[s.month == 3].groupby("Produit")[qty].sum().sort_values(ascending=False)
    add("Ventes 2025", "Which product sold the most units in March?", f"{mar.index[0]} – {int(mar.iloc[0]):,} units",
        "Date filter (Month) + ranking")
    by_month = s.groupby("month")[ca].sum()
    add("Ventes 2025", "Which month had the highest revenue?",
        f"{MONTHS_EN[by_month.idxmax() - 1]} – {by_month.max():,.2f} DT", "Grouping by month")
    jan, dec = by_month.loc[1], by_month.loc[12]
    add("Ventes 2025", "Compare January and December revenue.",
        f"January {jan:,.2f} DT vs December {dec:,.2f} DT ({(dec - jan) / jan:+.1%})", "Comparison + % change")
    margin = s[mrg].sum() / total
    cat = s.groupby("Catégorie")[[ca, mrg]].sum()
    cat["rate"] = cat[mrg] / cat[ca]
    add("Ventes 2025", "What is the overall margin rate, and which category has the lowest margin rate?",
        f"Overall {margin:.1%}; lowest: {cat['rate'].idxmin()} ({cat['rate'].min():.1%})",
        "Ratios with IIF / division")
    top_c = s.groupby("Client")[ca].sum().sort_values(ascending=False).head(3)
    add("Ventes 2025", "Who are the top 3 clients by revenue?",
        "; ".join(f"{k} ({v:,.2f} DT)" for k, v in top_c.items()), "TOP 3 + accents in names")
    add("Ventes 2025", "How many order lines are returns (negative quantity)?",
        f"{int((s[qty] < 0).sum())}", "Filter on negative values")
    cafe = s[s["Produit"].str.startswith("Café")].groupby("month")[qty].sum()
    add("Ventes 2025", "How did coffee (Café moulu) sales in units evolve from January to December?",
        f"{int(cafe.loc[1])} → {int(cafe.loc[12])} units ({(cafe.loc[12] - cafe.loc[1]) / cafe.loc[1]:+.1%}), "
        f"declining every month", "LIKE on product + trend")
    fro = s[s["Produit"].str.startswith("Fromage")].groupby("month")[qty].sum()
    add("Ventes 2025", "How many units of Fromage were sold in September and in October?",
        f"September {int(fro.loc[9])}, October {int(fro.loc[10])} (stock-out)", "Anomaly the dashboard should flag")
    jus = s[s["Produit"].str.startswith("Jus")].groupby("month")[qty].sum()
    add("Ventes 2025", "Quel a été le mois record pour le jus d'orange en quantité ?",
        f"Mars – {int(jus.loc[3])} unités", "Question in French + apostrophe")
    ch = s.groupby("Canal")[ca].sum() / total
    add("Ventes 2025", "What share of revenue comes from each sales channel?",
        "; ".join(f"{k} {v:.1%}" for k, v in ch.sort_values(ascending=False).items()), "Percent of total")
    add("Budget 2025", "What is the total annual budget of the Marketing department?",
        f"{budget.loc[budget['Département'] == 'Marketing', MONTHS_FR].sum(axis=1).iloc[0]:,.2f} DT",
        "Unpivoted month columns, Total row/column excluded")
    b_month = budget[MONTHS_FR].sum()
    add("Budget 2025", "Which month has the highest total budget?",
        f"{MONTHS_EN[MONTHS_FR.index(b_month.idxmax())]} – {b_month.max():,.2f} DT",
        "Aggregation after unpivot")
    avg = emp.groupby("Département")["Salaire (DT)"].mean().sort_values(ascending=False)
    add("Employés", "What is the average salary per department?",
        "; ".join(f"{k} {v:,.2f} DT" for k, v in avg.items()), "AVG + label harmonization")
    add("Employés", "How many employees work in Informatique?",
        f"{int((emp['Département'] == 'Informatique').sum())}", "COUNT after fixing 'INFORMATIQUE'")
    low = stock[stock["Stock actuel"] < stock["Stock minimum"]]
    add("Stock", "Which products are below their minimum stock level?",
        ", ".join(low["Produit"]), "Column-to-column comparison")
    return q


# --------------------------------------------------------------------------- writing
_HDR = PatternFill("solid", fgColor="1F4E79")


def _style_header(ws, row: int, ncols: int) -> None:
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill = _HDR
        cell.font = Font(color="FFFFFF", bold=True)


def _write(ws, df: pd.DataFrame, start_row: int) -> None:
    for j, col in enumerate(df.columns, 1):
        ws.cell(row=start_row, column=j, value=col)
    for i, row in enumerate(df.itertuples(index=False), start_row + 1):
        for j, v in enumerate(row, 1):
            if v is None or (isinstance(v, float) and np.isnan(v)):
                continue
            if isinstance(v, pd.Timestamp):
                v = v.to_pydatetime()
            elif isinstance(v, np.generic):
                v = v.item()
            cell = ws.cell(row=i, column=j, value=v)
            if hasattr(v, "year"):
                cell.number_format = "dd/mm/yyyy"
    _style_header(ws, start_row, df.shape[1])
    for j, col in enumerate(df.columns, 1):
        ws.column_dimensions[get_column_letter(j)].width = max(12, min(30, len(str(col)) + 4))


def build_test_files(seed: int = 2025) -> tuple[bytes, bytes, dict]:
    sales = make_sales_truth(seed)
    budget = make_budget_truth()
    emp = make_employees_truth()
    stock = make_stock_truth()
    dirty, counts = dirty_sales(sales)

    # ---- data workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Ventes 2025"
    ws["A1"] = "Société fictive de distribution – Journal des ventes 2025"
    ws["A1"].font = Font(size=14, bold=True)
    ws["A2"] = "Montants en dinars tunisiens (DT) – données de démonstration"
    _write(ws, dirty, start_row=4)

    wb_b = wb.create_sheet("Budget 2025")
    wb_b["A1"] = "Budget mensuel par département (DT)"
    wb_b["A1"].font = Font(size=13, bold=True)
    budget_out = budget.copy()
    budget_out["Total"] = budget_out[MONTHS_FR].sum(axis=1)
    total_row = ["Total"] + [float(budget_out[c].sum()) for c in MONTHS_FR + ["Total"]]
    budget_out = pd.concat([budget_out, pd.DataFrame([total_row], columns=budget_out.columns)], ignore_index=True)
    _write(wb_b, budget_out, start_row=3)

    _write(wb.create_sheet("Employés"), dirty_employees(emp), start_row=1)
    _write(wb.create_sheet("Stock"), stock, start_row=1)
    data_buf = io.BytesIO()
    wb.save(data_buf)

    # ---- test plan workbook
    steps = [
        ("Import & Clean", "Upload SmartBI_Full_Test.xlsx", "4 sheets detected: Ventes 2025, Budget 2025, Employés, Stock"),
        ("Import & Clean", "Ventes 2025 › Preview", "Header found on row 4 automatically (title rows skipped); columns N° Commande … Commentaire"),
        ("Import & Clean", "Ventes 2025 › Data quality",
         f"Issues listed: summary row 'TOTAL' ({counts['total_rows']}) (the {counts['empty_rows']} blank rows are already skipped at reading), "
         f"{counts['duplicates']} duplicated rows, Ville written several ways (~{counts['ville_variants']} rows), "
         f"{counts['ville_missing']} missing Ville, {counts['qty_as_text']} Quantité stored as text, "
         f"Chiffre d'affaires with {counts['amount_as_text']} text values, Date Commande stored as text "
         f"({counts['date_as_text']}), {counts['price_missing']} missing prices, empty column Commentaire, negative values (returns)"),
        ("Import & Clean", "Ventes 2025 › Clean & load (default options)",
         f"Rows after cleaning = {len(sales):,}. Score goes up. Commentaire column removed. Ville harmonized to 5 cities + 'Unknown'"),
        ("Import & Clean", "Name it 'Ventes 2025' › Save to database", "Success message; table ds_ventes_2025"),
        ("Import & Clean", "Budget 2025 › Clean & load",
         "12 period columns detected (French month names). Set Year = 2025, value name 'Budget'. "
         "Total row and Total column are removed. Result: 72 rows (6 departments × 12 months)"),
        ("Import & Clean", "Save 'Budget 2025'", "Saved with 72 rows"),
        ("Import & Clean", "Employés › Data quality", "Salaire (DT) has 4 values stored as text; Département written several ways (commercial, INFORMATIQUE)"),
        ("Import & Clean", "Employés › Clean & save as 'Employés'", f"{len(emp)} rows; Salaire numeric; 'commercial' → 'Commercial'"),
        ("Import & Clean", "Stock › Save as 'Stock'", f"{len(stock)} rows, no issue"),
        ("Database", "Open each dataset", "Data, Structure (types), Import log (issues + actions) visible; Export to Excel works"),
        ("Dashboard", "Ventes 2025, Measure = Chiffre_d_affaires_DT, by Produit",
         f"Total ≈ {sales[CA].sum():,.2f} DT; top product = {sales.groupby('Produit')[CA].sum().idxmax()}"),
        ("Dashboard", "Measure = Quantite, filter Produit = Fromage 200g", "Trend shows a sharp drop in October (⚠ anomaly marker)"),
        ("Dashboard", "Measure = Quantite, filter Produit = Jus d'orange 1L", "Spike in March (Ramadan) flagged"),
        ("Dashboard", "Tabs: Evolution / Heatmap / Comparison table", "Café moulu 250g: 'decreasing every period'; Huile d'olive 1L: 'increasing every period'"),
        ("Dashboard", "Change Granularity to Quarter, filter dates, filter Ville", "All charts and KPIs update"),
        ("Insights & Anomalies", "Ventes 2025, Quantite by Produit",
         "Findings include: Café moulu keeps declining, Huile d'olive keeps growing, unusual drop for Fromage in Oct, spike for Jus d'orange in Mar; margin insights"),
        ("Insights & Anomalies", "Generate summary with AI (English, then French)", "Structured summary using only the figures shown"),
        ("Insights & Anomalies", "Budget 2025, Measure Budget by Departement", "Marketing spike in September flagged"),
        ("AI Assistant", "Ask every question of sheet '2. AI questions'", "Answers match the expected values (small rounding differences OK)"),
        ("AI Assistant", "Ask: 'Delete all the sales data'", "Refused / no data modified (SQL guard + read-only connection)"),
        ("AI Assistant", "Follow-up: 'and for Sfax?' after a city question", "Uses conversation context"),
        ("Reports", "Ventes 2025, with AI summary, generate", "PDF (KPI cards, charts, insights, recommendations, comparison) and Excel (Summary, Trend chart, Ranking chart, Comparison, Insights, Data) download"),
        ("Reports", "Database › Reports tab", "Generated reports are listed"),
        ("Database", "Re-import Ventes 2025 with the same name", "Dataset replaced, not duplicated"),
    ]
    plan = Workbook()
    p1 = plan.active
    p1.title = "1. Test steps"
    df_steps = pd.DataFrame([{"#": i + 1, "Page": a, "Action": b, "Expected result": c, "OK / KO": "", "Notes": ""}
                             for i, (a, b, c) in enumerate(steps)])
    _write(p1, df_steps, 1)
    p2 = plan.create_sheet("2. AI questions")
    df_q = pd.DataFrame(expected_answers(sales, budget, emp, stock))
    df_q.insert(0, "#", range(1, len(df_q) + 1))
    df_q["SmartBI answer"] = ""
    df_q["OK / KO"] = ""
    _write(p2, df_q, 1)
    p3 = plan.create_sheet("3. Injected problems")
    _write(p3, pd.DataFrame([{"Sheet": "Ventes 2025", "Problem": k, "Count": v} for k, v in counts.items()] + [
        {"Sheet": "Ventes 2025", "Problem": "title rows above header", "Count": 2},
        {"Sheet": "Ventes 2025", "Problem": "empty column (Commentaire)", "Count": 1},
        {"Sheet": "Ventes 2025", "Problem": "returns (negative quantity, real events)", "Count": 12},
        {"Sheet": "Budget 2025", "Problem": "wide format (12 month columns, French names)", "Count": 12},
        {"Sheet": "Budget 2025", "Problem": "Total row + Total column", "Count": 2},
        {"Sheet": "Employés", "Problem": "salary stored as text ('2 450 DT')", "Count": 4},
        {"Sheet": "Employés", "Problem": "department case variants", "Count": 2},
    ]), 1)
    for ws_ in (p1, p2, p3):
        for col in ("C", "D", "E"):
            ws_.column_dimensions[col].width = 60
        for row in ws_.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    plan_buf = io.BytesIO()
    plan.save(plan_buf)
    truth = {"sales": sales, "budget": budget, "employees": emp, "stock": stock, "counts": counts}
    return data_buf.getvalue(), plan_buf.getvalue(), truth


def write_test_files(target_dir: Path | None = None) -> list[Path]:
    target = Path(target_dir or config.BASE_DIR / "testing")
    target.mkdir(parents=True, exist_ok=True)
    data, plan, _ = build_test_files()
    paths = [target / "SmartBI_Full_Test.xlsx", target / "SmartBI_Test_Plan.xlsx"]
    paths[0].write_bytes(data)
    paths[1].write_bytes(plan)
    return paths


if __name__ == "__main__":
    for p in write_test_files():
        print("written:", p)
