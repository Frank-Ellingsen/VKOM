# CLAUDE.md - Developer & Agent Guide for the Municipal Finance Assistant

*Independent portfolio build · not commissioned by or affiliated with Vennesla kommune · demonstration data*

## 1. Project Overview & Context
This repository contains the source code, data pipelines, analytical schemas, and agentic workflows for the **Agentic AI Office Assistant** for a municipal financial advisor (*økonomirådgiver*). It is an independent portfolio project. Vennesla kommune's public documents are used as the example. Never write that it is developed for, or used by, the municipality.

The assistant combines:
- **DuckDB**: Fast, in-process OLAP database for Xledger (ERP), Framsikt (budget/prognosis), Visma GAT (payroll/absence), and KOSTRA data.
- **Regulation search (DuckDB)**: Hybrid keyword and embedding search across municipal regulations, Kommuneloven, Selvkostforskriften, Anskaffelsesforskriften, and Vennesla local bylaws/delegation rules.
- **Hybrid LLM Gateway**: Local LLM execution via Ollama (Llama 3 / Mistral) for privacy-sensitive data, with fallback/escalation to external cloud APIs (Anthropic Claude, OpenAI, Google Gemini) using API keys.
- **Reporting Services**: Power BI DirectQuery/Import datasets and automated Excel report generation (`openpyxl` / `XlsxWriter`).

---

## 2. Directory & Repository Structure

```
├── CLAUDE.md                     # Guidance for Claude Code (this file)
├── README.md                     # What the project is, install and run
├── config/                       # Rules, sources and model routing (YAML and JSON)
├── data/                         # Never in Git: may contain personal data
│   ├── raw/                      # Source extracts. raw/PBI holds the CSV files for Power BI
│   ├── pdf/                      # Regulations, listed in config/rag_kilder.yaml
│   ├── duckdb/, vector_db/       # Databases, can be rebuilt
│   └── lonnsbudsjett/, anbefalinger/, audit_logs/   # Results and logs
├── docs/
│   ├── ARCHITECTURE.md           # Technical architecture
│   ├── DATA_STRUCTURE.md         # DuckDB schema and Power BI data model
│   └── CLAUDE_PROMPTS_AND_AGENTS.md  # Agent prompts and routing (specification)
├── powerbi/                      # Power BI project (PBIP), with its own CLAUDE.md
├── src/
│   ├── agents/                   # Agent for proposed measures
│   ├── app/                      # Local web app, pages in static/
│   ├── dashboard/                # Streamlit views, chart specs and shareable HTML report
│   ├── database/                 # Schema, ingestion, quality checks, SQL views
│   ├── llm_gateway/              # Client for local and cloud models
│   ├── okonomi/                  # Economy module: figures, measures and checks
│   ├── reporting/                # Excel reports
│   └── vector_search/            # PDF extraction, chunking, embeddings and search
├── streamlit_app.py             # Variance analysis app, one tab per budget owner
├── tests/
├── requirements.txt              # Direct dependencies
└── requirements.lock.txt         # Exact versions that the tests passed with
```

---

## 3. Tech Stack & Environment Setup

### Core Python Environment
- Python 3.12+ (the locked numpy and networkx versions need it)
- Key Libraries: `duckdb`, `pymupdf`, `PyYAML`, `ollama`, `anthropic`, `openai`, `google-genai`, `pandas`, `openpyxl`, `pyarrow`, `pydantic`, `fastapi`, `pytest`

### Quick Setup Commands (PowerShell)
Implemented: the finance database (`src/database/`) and regulation search (`src/vector_search/`). Reporting has three Excel reports: salary budget (`src/reporting/lonnsbudsjett_excel.py`), monthly variance per unit (`src/reporting/avviksrapport_excel.py`) and a dashboard per budget owner (`src/reporting/budsjettrapport_excel.py`). The local web app (`src/app/`) serves the regulation assistant and the economy module (`src/okonomi/`), with AI proposals from `src/agents/tiltaksagent.py` through `src/llm_gateway/gateway.py`. Other agents are still specifications.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock.txt

# Synthetic data (refuses to overwrite existing CSV files without --force)
python -m src.database.generate_synthetic --year 2026 --out data/raw

# Synthetic files for Power BI and the economy module, to data/syntetisk/PBI. Never overwrites.
# In a fresh clone, add --out data/raw/PBI
python -m src.database.generate_pbi

# Build everything: schema, ingestion and quality checks (exit code 1 on errors)
python -m src.database.build

# Or step by step
python -m src.database.init_duckdb --db-path data/duckdb/vennesla_okonomi.duckdb
python -m src.database.ingest --db-path data/duckdb/vennesla_okonomi.duckdb --raw data/raw
python -m src.database.quality --db-path data/duckdb/vennesla_okonomi.duckdb

# Salary budget for schools and kindergartens (needs lonn_*.csv in data/raw; exit code 1 if the
# YTD control fails). The CSV is a draft for manual import into Framsikt, never imported automatically.
python -m src.database.lonnsbudsjett --aar 2026 --maaned 8 --csv data/lonnsbudsjett/utkast_2026.csv
# Excel report (summary, control, forecast, months, assumptions) to data/lonnsbudsjett/
python -m src.reporting.lonnsbudsjett_excel --aar 2026 --maaned 8
# Monthly variance report per unit to data/avviksrapport/, with live formulas (needs data/raw/PBI).
# --enhet makes a file with only that unit's data. Open and save once in Excel before sharing.
python -m src.reporting.avviksrapport_excel
python -m src.reporting.avviksrapport_excel --enhet 20610
# Dashboard like Power BI: one file per unit plus a combined file, to data/budsjettrapport/. Needs Excel on Windows for
# slicers and calculated values (--uten-excel skips it). Existing files may hold comments: --overskriv replaces them.
python -m src.reporting.budsjettrapport_excel
# Optional tab "AI-anbefalinger" in both reports. Step 1 calls the model and saves a draft per unit (JSON in
# data/anbefalinger/excel/). Step 2 only reads the draft. --modell lokal (Ollama) or claude.
python -m src.agents.lag_utkast --modell lokal
python -m src.reporting.budsjettrapport_excel --ai-utkast lokal
python -m src.reporting.avviksrapport_excel --ai-utkast lokal
# Or add the tab to workbooks that already exist (keeps slicers and comments, backs up to data/sikkerhetskopi/).
# Skips files that are open, have other figures than the source, or have human reviews in the tab.
python -m src.reporting.ai_ark_i_fil "Statusrapport HIÅ.xlsx" Excel --ai-utkast lokal
# --prognose adds the tab "Prognoseanalyse" (total, salaries, other costs per unit). Fixed formulas, no model.
# The salary budget workbook has another data source, so it gets the forecast from its own figures and no AI tab.
python -m src.reporting.ai_ark_i_fil "Statusrapport HIÅ.xlsx" Excel --prognose --ai-utkast lokal

# CSV files for the pages "Årsaksanalyse" and "AI-forslag" in Power BI, to data/raw/PBI/analyse/.
# Run it after new accounts or new AI drafts, before refreshing the report. Never calls a model.
python -m src.reporting.pbi_analyse

# Regulation search: every PDF in data/pdf must be listed in config/rag_kilder.yaml.
# .xml sources are current acts from Lovdata. Fetch them before ingest_laws; they have no page numbers.
# First run embeds all chunks (hours on CPU); later runs embed only changed chunks.
python -m src.vector_search.hent_lovdata
python -m src.vector_search.ingest_laws
python -m src.vector_search.ingest_laws --uten-embedding   # keyword search only, about 1 minute
python -m src.vector_search.search "Hvor fort må et underskudd dekkes inn?"
python -m src.vector_search.search "koml § 14-11" --hele-teksten

# Local web app on http://127.0.0.1:8000 (no login, so it only listens on this machine)
python -m src.app.server

# Teacher norm per school and stage (exit code 1 on a breach). Needs skole/laerertimer.csv in the Power BI folder, with
# hours from GSI. generate_pbi makes a synthetic file. Without the file, measures are checked as before.
python -m src.okonomi.laerernorm

# Variance analysis on http://127.0.0.1:8501: root causes, forecast, measures and saved AI drafts per unit
streamlit run streamlit_app.py

pytest tests/
```

Economy module rules:
- Keep AI separate from data and rules. `src/okonomi`, `src/reporting`, `src/database` and `src/dashboard` must never import `src/agents`, `src/llm_gateway` or a model SDK (`tests/test_ai_ark.py` checks this). The only link is the saved draft in `src/okonomi/utkast.py`, which is rejected when figures or rules have changed. No formula may refer to the AI tab.
- The model only picks measure type, units and percentage. Code calculates amounts, applies caps and sets status, deciding body and legal basis from `config/tiltak.yaml`.
- Every legal basis in `config/tiltak.yaml` must have a quote that exists verbatim in the regulation index. `tests/test_okonomi_app.py` checks this. Unconfirmed quotes give the status "Må avklares".
- The teacher norm (`src/okonomi/laerernorm.py`, `config/laerernorm.yaml`) can only make the status of a staffing cut stricter, never stop it. The pay per teacher position is an assumption.
- Prompts must never contain unit names or codes. `Tiltaksagent.sjekk_anonym` stops the call if they do.
- `src/okonomi/arsak.py` and `src/okonomi/prognose.py` hold the analysis. Every split must add up to the reported variance, and the linear forecast stays the official one, as in Power BI. Limits and check questions are in `config/analyse.yaml`.
- In Power BI, the table `AI_Forslag` is shown only on the page "AI-forslag". No DAX measure may use it, and stopped or outdated proposals are never exported (`tests/test_pbi_analyse.py` checks this).
- A shared file for one unit (`src/dashboard/delbar.py`) must never contain another unit's name, code or figures (`tests/test_dashboard.py` checks this).
- The lookup page (`/oppslag`) interprets figures with fixed rules in `src/okonomi/oppslag.py`. Only "Lag svar" calls a cloud model (`src/agents/oppslagssvar.py`, models under `oppslag` in `config/llm_routing.yaml`). API keys come from environment variables, not `.env`.
- Set `budsjettforslag.vedtatt: true` only after checking the council minutes.

Ollama: two servers listen on port 11434 on this machine. Only `[::1]` has `nomic-embed-text`, so `config/rag.yaml` sets that address explicitly.

---

## 4. Coding Standards & Conventions

### Python Code Style
- Follow **PEP 8** standards with explicit type annotations (`typing.Dict`, `typing.List`, `Optional`, `Pydantic` models).
- Use **async/await** for API calls and IO operations.
- Always encapsulate DuckDB queries inside parametrized parameterized statements to prevent SQL injection or bad formatting.
- Handle numeric currency values as `Decimal` or `float64` rounded strictly to 2 decimal places (NO currency symbols stored in raw numeric DB columns).

### Norwegian Municipal Financial Domain Rules
- **Kontostreng**: Code lengths differ between the two datasets. Never join them on `Ansvar` or `Prosjekt` without a mapping.
  - DuckDB (`data/raw/*.csv`): `Konto` 6 digits, `Ansvar` 4, `Funksjon` 3, `Prosjekt` 6, `Aktivitet` 3.
  - Power BI (`data/raw/PBI`): `Konto` 6 digits, `Ansvar` 5, `Funksjon` 3, `Prosjekt` 4 (`0` in the fact file, padded by Power Query). See `powerbi/CLAUDE.md`.
- **KOSTRA Regulations**:
  - Operating expenditures (*driftsregnskap*): Kontoklasse 1 (kasse) / 3 (konsolidert).
  - Capital investments (*investeringsregnskap*): Kontoklasse 0 (kasse) / 4 (konsolidert).
  - Balance sheet (*balanseregnskap*): Kontoklasse 2 (kasse) / 5 (konsolidert).
- **Two-Source Principle**:
  - `Xledger` is master for actual posted accounting transactions (*bokført regnskap*).
  - `Framsikt` is master for budget (*opprinnelig budsjett*), budget revisions (*revidert budsjett*), and forecasts (*prognoser*).
  - `Visma GAT` is master for shift schedules, worked hours, overtime, and absence data.

---

## 5. Security, GDPR & Compliance Guidelines

1. **Strict Data Classification**:
   - **Public Data** (KOSTRA accounts, public budgets, general tax rates, threshold values): Eligible for external Cloud AI APIs (Anthropic Claude / OpenAI / Google Gemini).
   - **Internal Non-Sensitive Data** (Internal unit budget variance, aggregated payroll sums per unit): Eligible for cloud APIs with anonymized organization keys, or Local LLM.
   - **Sensitive Personal Data (GDPR)** (Individual employee sick leave notes, student names, individual social support payments / *ytelse til livsopphold*): **NEVER** transmit to external APIs. Process exclusively via Local Ollama instance or strip PII prior to vector indexing.
2. **Human-in-the-Loop Constraint**:
   - The AI Assistant is purely a decision-support tool (*beslutningsstøtte*).
   - The assistant **CANNOT** directly execute accounting transactions, sign contracts, or submit official reports without explicit advisor approval.
   - All generated municipal board documents (*saksframlegg*) must highlight delegated authority references (§ 4-1 in Vennesla Delegeringsreglement).

---

## 6. Development Workflow for Claude Code

When working with Claude Code in this repository:
- Run `pytest` before committing any code changes.
- Check that DuckDB schema migrations are backward compatible.
- Verify that vector search queries include proper metadata filters (e.g. `jurisdiction: 'Vennesla'`, `document_type: 'delegeringsreglement'`).
- Ensure all Excel exports format numbers with Norwegian locale separators (`1 000,00 kr` formatting in Excel XML without destroying underlying raw numeric values).
