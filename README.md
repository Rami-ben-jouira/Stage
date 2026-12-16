# SmartBI — AI-Powered Business Intelligence & Automated Reporting Assistant

SmartBI turns raw Excel files into a clean, centralized **Microsoft Access** database, interactive
dashboards, automatic insights (trends, anomalies, recommendations), natural-language Q&A powered by
**Groq** LLMs, and one-click **PDF / Excel** management reports.

## Installation

```bash
pip install -r requirements.txt
copy .env.example .env          # then set GROQ_API_KEY (and optionally GROQ_MODEL)
```

Requirements:
- Windows with Python 3.10+ (64-bit) and the **Microsoft Access Database Engine** (ODBC driver
  "Microsoft Access Driver (*.mdb, *.accdb)", same bitness as Python). The `.accdb` database is created
  automatically on first start.
- Without the Access driver (or with `SMARTBI_DB_BACKEND=sqlite`), SmartBI uses SQLite instead.

## Running

- Double-click **`run_smartbi.bat`**, or
- `python main.py`, or `streamlit run app.py`

The app opens at http://localhost:8501. Start on **Import** and upload an Excel or CSV file. The app then guides
you through cleaning, saving, the dashboard, insights, the AI assistant and the report.

## Operations

| Item | Location / setting |
|---|---|
| Database | `database/smartbi.accdb` (back it up regularly; close it in Access while SmartBI runs) |
| Generated reports | `reports/` |
| Application log | `logs/smartbi.log` (rotating, 5 × 2 MB). It includes an audit trail of every AI-generated SQL query |
| Configuration | `.env` (secrets, database backend, AI model) and `.streamlit/config.toml` (server and theme) |
| Language, recipients, alerts, mail server | Settings page → `data/settings.json` (never contains a password) |
| Upload limit | 200 MB per file (`server.maxUploadSize`) |

Security notes:
- The Groq API key stays on the server (`.env`) and is never sent to the browser. Users can only type a key in
  the sidebar when the server has none, and that key lasts for their session only.
- Error details are hidden from users (`client.showErrorDetails = "none"`) and written to the log instead.
- The AI can only run validated, read-only `SELECT` queries on the datasets the user selected (see below).
- The password of the email account is kept by Windows Credential Manager, or in `.env` (`SMARTBI_SMTP_PASSWORD`).
  Emails always use an encrypted connection.
- SmartBI has no login: anyone who can open it can change the settings and send emails. Run it on a trusted network, or put it behind your company's reverse proxy / SSO.

## Languages, alerts and email

Everything is set on the **Settings** page:

1. **Language**: English, French, German or Arabic (right to left), for the whole application. Each report can use
   another language. Translations are in `smartbi/locales/*.json`; the key is the English text.
2. **Recipients**: one email goes to all the managers at once. The first address comes from `SMARTBI_MANAGER_EMAIL`.
3. **Low-quantity alerts**: choose a dataset, a quantity, and either a fixed threshold or a threshold column
   (e.g. `Stock_minimum`), per row or per group. Alerts are checked each time a dataset is saved; the same
   situation is sent only once.
4. **Email account**: for Gmail, turn on 2-step verification, create an app password at
   <https://myaccount.google.com/apppasswords>, paste it, then send a test email.

## Features

| Module | What it does | Code |
|---|---|---|
| Excel import | Reads every sheet of `.xlsx/.xls/.csv`, skips title rows, detects the real header | `smartbi/etl.py` |
| File description | Paragraph about the selected sheet, its column titles and row titles. AI draft → AI review → check in code of every title and number; computed without AI when it fails or is switched off | `smartbi/describe.py` |
| Data quality | Missing values, duplicates, numbers/dates stored as text, inconsistent labels, outliers → 0-100 score | `etl.profile` |
| Cleaning (ETL) | Trim, type conversion (incl. `1 200,50 €`), label harmonization, de-duplication, missing-value strategy, **wide → long** reshaping of month columns (EN/FR month names, `2025-03`, `Q1`) | `etl.clean_with_changes` |
| Review & manual fixes | Edit, delete or add rows yourself first (only rows with problems are shown), then preview every automatic correction (before → after) grouped by type and column, and untick the groups you want to leave untouched. Manual edits are recorded in the import log | `views/import_clean.py` |
| Access database | One table per dataset + metadata tables with PK/FK constraints and the full import log | `smartbi/database.py` |
| Light / dark mode | Button in the top bar; the choice is remembered by the browser. Charts use a palette validated for each surface | `.streamlit/config.toml`, `smartbi/charts.py` |
| Delete saved data | Delete a dataset from the left menu or the Home page; on the Data page, delete several or empty the whole database (typed confirmation) | `views/database_view.py` |
| Analysis | Automatic column roles (date / measure / dimension / id), KPIs, time series, rankings, period comparison, heatmaps | `smartbi/analysis.py` |
| Dashboard | KPI tiles, trend with anomaly markers, ranking, evolution by category, heatmap, comparison table, filters | `views/dashboard.py` |
| Calculated figures | Profit, revenue and cost found from the columns (price, margin, quantity), the user's own calculations, and a purchase simulator. A stock list gives *potential* profit, never presented as sales | `smartbi/calc.py` |
| Explanation & verification | Every setting has a **?** (details behind **＋**). A paragraph says what the result means; each chart is compared with an independent SQL query of the database | `smartbi/explain.py` |
| Insights | Trend (regression), momentum (MoM / YoY), anomaly detection (median/MAD and Tukey's fences must agree; unfinished periods are ignored), concentration (Pareto), margin analysis | `smartbi/insights.py` |
| Recommendations | Rule-based actions derived from the insights + AI executive summary (EN / FR / DE / AR) | `insights.generate_recommendations` |
| AI assistant | Natural language → SQL (Access dialect) → validated → executed read-only → explained answer + chart | `smartbi/ai_assistant.py` |
| AI panel options | **Direct answer** (one sentence), **Show the SQL**, and lessons (“teach me how to…”): the steps are built from the checked view, with the exact names on screen | `smartbi/ai_panel.py` |
| AI panel | Docked on the right of the Dashboard and Insights pages. Understands requests such as "only Tunis, March, per week", checks every column, value and date against the data, and asks for confirmation before changing the view (Apply / Cancel / Undo). Questions about the file itself are answered from facts computed on the sheet, and their figures are checked in code. When the daily Groq quota of the chosen model is finished, the models of `GROQ_FALLBACK_MODELS` take over. The panel can be reduced without losing the conversation. The view is shared by Dashboard, Insights and Reports | `smartbi/ai_panel.py`, `smartbi/view.py` |
| Languages | Interface, insights, reports and emails in English, French, German and Arabic | `smartbi/i18n.py`, `smartbi/locales/` |
| Alerts | Email to the managers when a quantity is below its threshold | `smartbi/alerts.py`, `views/settings.py` |
| Report by email | Sends the PDF and/or Excel report to one or several recipients | `smartbi/mailer.py`, `views/reports.py` |
| Reporting | PDF (ReportLab, charts, KPI cards, insights, recommendations) and Excel (native Excel charts, data sheets) | `smartbi/reporting.py` |

## Architecture

```
            ┌───────────────────────── Streamlit UI (app.py, views/) ─────────────────────────┐
 Excel ───► │ Import & Clean │ Database │ Dashboard │ Insights │ AI Assistant │ Reports       │
            └───────┬──────────────┬──────────┬───────────┬────────────┬─────────────┬──────┘
                    ▼              │          ▼           ▼            ▼             ▼
               etl.py (ETL)        │    analysis.py   insights.py  ai_assistant.py  reporting.py
                    │              │          ▲           ▲         │    ▲   │        (PDF/XLSX)
                    ▼              ▼          │           │         ▼    │   ▼
               database.py  ◄──── Microsoft Access (.accdb) ────► sql_guard.py   Groq API (LLM)
```

### Database schema

| Table | Purpose |
|---|---|
| `sbi_datasets` | One row per imported dataset (name, table, source file/sheet, rows, quality score, date) |
| `sbi_columns` | Column dictionary of each dataset (FK → `sbi_datasets`) |
| `sbi_import_log` | Detected quality issues and cleaning actions (FK → `sbi_datasets`) |
| `sbi_reports` | Generated reports (FK → `sbi_datasets`) |
| `ds_<name>` | The cleaned business data of each dataset |

### How the AI assistant stays safe

1. The LLM only sees the **schema** (column names, types, ranges, category values), never the full data.
2. It must answer with JSON: `{"type":"sql", "sql": ...}` or a plain answer.
3. `sql_guard.validate_select` accepts a single `SELECT` only. It rejects DML/DDL, `SELECT INTO`, comments,
   multiple statements, external sources (`[Excel 8.0;DATABASE=…]`, `IN 'file.accdb'`) and any table that is not one of
   the selected datasets. It also checks joins, sub-queries and comma-joins.
4. The query runs on a **read-only** connection (`ReadOnly=1`) with a row cap.
5. When a query is rejected or fails, the error goes back to the model, which gets up to 2 retries to fix it.
6. A second LLM call explains the actual result. The prompt forbids inventing numbers.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The test suite covers:
- the ETL, the SQL guard (including attack cases), and the analysis and insights code;
- both database backends (Access and SQLite);
- the assistant pipeline with a scripted fake LLM (no API key needed);
- the threshold alerts and emails with a fake mail server (no real email is sent);
- the translations (nothing missing, same placeholders);
- a headless render of every page in the four languages.

The test data generators live in `tests/fixtures/` and are not part of the application.

**Acceptance testing:** `testing/SmartBI_Full_Test.xlsx` is a 4-sheet workbook with planted data problems.
`testing/SmartBI_Test_Plan.xlsx` lists the test steps and the AI questions with their exact expected answers.
Regenerate both with `python -m tests.fixtures.test_workbook`.

## Project layout

```
app.py                 Streamlit entry point (navigation, logging, error handling)
main.py                Launcher (python main.py)
run_smartbi.bat        Windows double-click launcher
smartbi/
  config.py            Settings (.env)
  calc.py              Calculated figures (profit, revenue, own formulas)
  explain.py           Paragraph under the filters, verification of the charts
  etl.py               Import, profiling, cleaning, reshaping
  database.py          Access / SQLite storage + metadata
  analysis.py          Column roles, KPIs, time series, rankings
  insights.py          Anomalies, insights, recommendations
  sql_guard.py         Validation of AI-generated SQL
  ai_panel.py          AI panel next to the dashboard (proposal, confirmation, undo)
  describe.py          Verified description of an uploaded sheet
  view.py              Shared dashboard view: filters, checks of the AI actions
  ai_assistant.py      Groq integration (text-to-SQL, explanations, summaries)
  reporting.py         PDF and Excel reports
  i18n.py, locales/    Translations (French, German, Arabic)
  settings.py          Choices of the Settings page
  alerts.py            Low-quantity alerts
  mailer.py            Sending emails (SMTP)
  charts.py            Plotly chart builders
  ui.py                Shared Streamlit helpers
views/                 One file per page
tests/                 pytest suite (+ fixtures/ test data generators)
testing/               acceptance-test workbook and test plan
database/  reports/  logs/
```

## Suggested PFE planning (4 months)

| Month | Work |
|---|---|
| 1 | Requirements, specifications, UML (use cases, classes, sequence for the AI flow), database design |
| 2 | ETL (import, profiling, cleaning), Access integration, processing engine |
| 3 | Dashboards, KPIs, insights/anomalies, AI assistant, automatic reports |
| 4 | Testing (incl. AI accuracy on a question benchmark), optimization, deployment, documentation, defense |
