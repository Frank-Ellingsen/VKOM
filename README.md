# Office assistant for municipal finance

*Independent portfolio build · not commissioned by or affiliated with Vennesla kommune · demonstration data*

[Read the short version: which units will overspend, and what can be done?](https://frank-ellingsen.github.io/municipal-finance/) · [Portfolio](https://frank-ellingsen.github.io/)

Decision support for a municipal financial advisor (økonomirådgiver), modelled on a Norwegian municipality's public budget documents: a DuckDB finance database, search in laws and local regulations, a local web app, a variance analysis app with one tab per budget owner, Excel reports and a Power BI report.

It only supports decisions. It never posts transactions or submits reports.

## Screenshots

The figures are invented and the unit names are replaced.

**Web app:** status for all units, with forecast, simulation and proposed measures on the other tabs.

![Web app showing accounts against budget, and variance per unit](docs/images/webapp.png)

**Excel dashboard:** one file per budget owner with only their own data. The buttons filter every card, chart and table.

![Excel dashboard with slicers, key figures and charts for one school](docs/images/excel-budget-dashboard.png)

**Excel table report:** monthly variance report where every figure is a live formula.

![Excel report with budget, accounts, variance, status and forecast per unit](docs/images/excel-variance-report.png)

## Data flow

The project has two separate data sets. They use different code lengths for `Ansvar` and `Prosjekt`, so they are never joined.

```mermaid
flowchart LR
    subgraph K["Sources, never in Git"]
        direction TB
        RAW["data/raw/*.csv<br/>ledger, budget, hours, payroll"]
        PBI["data/raw/PBI/*.csv<br/>monthly snapshots"]
        PDF["data/pdf<br/>laws and local regulations"]
    end

    subgraph B["Processing"]
        direction TB
        ING["ingest and quality checks<br/>src/database"]
        DB[("Finance database<br/>DuckDB")]
        OKO["Economy module<br/>src/okonomi"]
        SEM["Power BI semantic model<br/>Power Query and DAX"]
        RAG["Extract, chunk and embed<br/>src/vector_search"]
        IDX[("Regulation index<br/>DuckDB")]
        UTK["Saved AI drafts<br/>src/agents, optional"]
    end

    subgraph R["Results"]
        direction TB
        LONN["Salary budget<br/>CSV draft and Excel"]
        BUD["Budget report per budget owner<br/>Excel with slicers"]
        AVV["Monthly variance report<br/>Excel"]
        WEB["Web app<br/>forecast, simulation, measures, lookup"]
        ANA["Variance analysis app<br/>causes, forecast, measures"]
        REP["Power BI report"]
        SOK["Regulation search<br/>command line"]
    end

    LLM["Language model<br/>local Ollama, Claude optional"]
    HUM{{"Advisor and budget owner<br/>decide"}}

    RAW --> ING --> DB --> LONN
    PBI --> OKO
    PBI --> SEM --> REP
    OKO --> BUD
    OKO --> AVV
    OKO --> WEB
    OKO --> ANA
    OKO -->|"analysis files"| REP
    OKO --> UTK
    PDF --> RAG --> IDX --> SOK
    IDX -->|"legal basis, quoted word for word"| WEB
    IDX --> UTK
    WEB <-->|"no unit names or codes"| LLM
    UTK <-->|"no unit names or codes"| LLM
    UTK -.->|"separate tab or page"| BUD & AVV & ANA & REP
    BUD --> HUM
    WEB --> HUM
    ANA --> HUM
    REP --> HUM
    AVV --> HUM
    LONN --> HUM
```

## Data model

### Reporting model: Power BI, web app and Excel reports

A star schema with one fact table. Every relationship is one-to-many, from dimension to fact.

```mermaid
erDiagram
    Dim_Ansvar   ||--o{ fact_tbl : "Ansvar"
    Dim_Funksjon ||--o{ fact_tbl : "Funksjon"
    Dim_Konto    ||--o{ fact_tbl : "Konto"
    Dim_Prosjekt ||--o{ fact_tbl : "Prosjekt"
    Dim_Dato     ||--o{ fact_tbl : "Dato"

    fact_tbl {
        string Ansvar FK
        string Funksjon FK
        string Konto FK
        string Prosjekt FK
        date Dato FK "month-end"
        string Aktivitet
        decimal Periodisert_Budsjett "one month, can be summed"
        decimal Budsjett_HIA "accumulated, never sum over months"
        decimal Regnskap_HIA "accumulated, column Regnskap hiå. 2026"
        decimal Arsbudsjett "repeated on all 12 months"
        date Regnskap_tilgjengelig_tom "last closed month"
    }
    Dim_Ansvar {
        string Ansvar_Kode PK "5 digits"
        string Enhet_Navn
        string Omrade_Navn
        string Enhet_Type
    }
    Dim_Funksjon {
        string KOSTRA_Funksjon_ID PK "3 digits"
        string KOSTRA_Funksjon_Navn
        string Hovedfunksjon_Navn
    }
    Dim_Konto {
        string Kontokode_6Siffer PK "6 digits"
        string Kontonavn
        string KOSTRA_Art_3Siffer
        string Hovedkategori_Navn
    }
    Dim_Prosjekt {
        string Prosjekt_Kode PK "4 digits"
        string Prosjekt_Navn
        string Kategori
    }
    Dim_Dato {
        date Dato PK
        int Aar
        int Maned
        date Maanedsslutt
    }
```

Variance is always actual minus budget, so overspending is positive.

### Finance database: DuckDB

Several fact tables share the same dimensions. The keys are not enforced by the database. The quality checks report unknown codes instead.

```mermaid
erDiagram
    DimAnsvar    ||--o{ FactERPRegnskap : "ansvar_id"
    DimKonto     ||--o{ FactERPRegnskap : "konto_id"
    DimFunksjon  ||--o{ FactERPRegnskap : "funksjon_id"
    DimProsjekt  ||--o{ FactERPRegnskap : "prosjekt_id"
    DimAktivitet ||--o{ FactERPRegnskap : "aktivitet_id"
    DimAnsvar    ||--o{ FactFramsiktBudsjett : "ansvar_id"
    DimKonto     ||--o{ FactFramsiktBudsjett : "konto_id"
    DimFunksjon  ||--o{ FactFramsiktBudsjett : "funksjon_id"
    DimProsjekt  ||--o{ FactFramsiktBudsjett : "prosjekt_id"
    DimAktivitet ||--o{ FactFramsiktBudsjett : "aktivitet_id"
    DimBudsjettversjon ||--o{ FactFramsiktBudsjett : "aaret, budsjett_versjon"
    DimAnsvar    ||--o{ FactVismaGAT : "ansvar_id"
    DimAnsvar    ||--o{ LonnStilling : "ansvar_id"
    DimFunksjon  ||--o{ LonnStilling : "funksjon_id"
    LonnParameter ||--o{ LonnStilling : "aaret"

    FactERPRegnskap {
        string bilag_id PK
        int bilag_linje PK
        int periode "YYYYMM"
        decimal beloep "cost positive, income negative"
    }
    FactFramsiktBudsjett {
        string budsjett_id PK
        int aaret
        int maaned
        decimal beloep_budsjett
        decimal beloep_prognose
    }
    FactVismaGAT {
        string gat_record_id PK
        int aaret
        int maaned
        decimal arbeidede_timer
        decimal overtid_timer
        decimal sykefravaer_prosent
    }
    LonnStilling {
        int aaret PK
        string stilling_id PK
        decimal lonnsprosent
        decimal aarslonn "personal data, local only"
    }
    LonnParameter {
        int aaret PK
        decimal feriepenger_prosent
        decimal aga_prosent
    }
    DimBudsjettversjon {
        int aaret PK
        string budsjett_versjon PK
        bool er_gjeldende "one per year"
    }
    DimAnsvar {
        string ansvar_id PK "4 digits"
        string ansvarnavn
        string sektor
    }
    DimKonto {
        string konto_id PK "6 digits"
        string kontonavn
        string kostra_art
    }
    DimFunksjon {
        string funksjon_id PK "3 digits"
        string funksjonsnavn
    }
    DimProsjekt {
        string prosjekt_id PK "6 digits"
        string prosjektnavn
    }
    DimAktivitet {
        string aktivitet_id PK "3 digits"
        string aktivitetsnavn
    }
```

All columns are listed in [Data structure](docs/DATA_STRUCTURE.md).

## Install

Needs Python 3.12 or later.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock.txt
```

`requirements.txt` lists the direct dependencies. After changing it, install it, run the tests, and update the lock file:

```powershell
pip freeze | Out-File requirements.lock.txt -Encoding utf8
```

## Data

Nothing in `data/` is in Git, because it can contain personal data. A fresh clone needs:

| Folder | Content |
|---|---|
| `data/raw` | Extracts from Xledger, Framsikt and Visma GAT, or synthetic data from the command below |
| `data/raw/PBI` | CSV files for Power BI and the economy module, or synthetic data from the command below |
| `data/pdf` | The PDF files listed in `config/rag_kilder.yaml` |
| `data/lovdata` | Current acts from Lovdata (NLOD 2.0), fetched with the command below |

```powershell
python -m src.database.generate_synthetic --year 2026 --out data/raw
python -m src.database.generate_pbi --out data/raw/PBI
python -m src.database.build
python -m src.vector_search.hent_lovdata
python -m src.vector_search.ingest_laws   # first run takes hours on CPU
```

`generate_pbi` never overwrites files. Without `--out` it writes to `data/syntetisk/PBI`, next to any data you already have. To use that folder, change `data_mappe` in `config/tiltak.yaml`, and `DataMappe` in Power BI.

## Run

```powershell
python -m src.app.server   # http://127.0.0.1:8000
streamlit run streamlit_app.py   # variance analysis, http://127.0.0.1:8501
python -m src.reporting.budsjettrapport_excel # Excel dashboard per budget owner to data/budsjettrapport/
python -m src.reporting.avviksrapport_excel   # Excel table report to data/avviksrapport/
pytest
```

The variance analysis app has one tab for all units and one tab per budget owner. Each tab shows:

- **Oversikt:** key figures and a short explanation of the variance.
- **Årsaker:** the variance split by account, service and month, and into a level shared by all units and the unit's own part. Every split adds up to the reported variance.
- **Prognose:** five simple forecast methods with a backtest, and an 80 % interval. There is only one year of data, so seasonality across years cannot be estimated.
- **Tiltak:** rule-based measures with legal basis, a simulator, and AI proposals from saved drafts. The app never calls a model.

The address in the browser opens the same tab and view. **Del** downloads an HTML file with only that unit's data. The app has no login and shows every unit, so it only listens on this machine. Share the files, not the app.

Both budget reports can include a separate tab with AI recommendations. The AI step runs on its own and saves a draft, and the report only reads that draft. Figures, caps, status and legal basis come from fixed rules, and no other sheet uses the AI tab.

```powershell
python -m src.agents.lag_utkast --modell lokal                    # Ollama. Use claude for the cloud model
python -m src.reporting.budsjettrapport_excel --ai-utkast lokal
```

`python -m src.reporting.ai_ark_i_fil <files or folders> --ai-utkast lokal` adds the same tab to workbooks that already exist. It needs Excel for Windows, backs up each file first, and skips files whose figures differ from the source. The tab lists the regulations found by the search for each measure. Add `--prognose` for the tab "Prognoseanalyse": total budget, salaries and other costs per budget owner, with five forecast methods and an 80 % range. It uses fixed formulas, not a language model. The salary budget workbook gets the forecast from its own figures, but no AI proposals, because it has another data source.

The dashboard needs Excel for Windows to add the slicers and calculate the values. `--uten-excel` skips that step. Files that already exist are never replaced without `--overskriv`, because they can contain comments from the budget owner.

The lookup page (`/oppslag`) searches figures and regulations while you type. It runs locally and uses fixed rules, keyword search and embeddings, with no language model. **Lag svar** is optional and sends the question, the figures and the excerpts to Claude or Gemini. Unit names and codes are replaced with neutral keys first.

AI proposals use a local Ollama model by default. Claude needs `ANTHROPIC_API_KEY` and Gemini needs `GEMINI_API_KEY`, both as environment variables. The app does not read `.env` files.

For Power BI, open `powerbi/Kom-Rep-Project.pbip`. If the project is not in `C:\dev\kom`, change the parameter `DataMappe`.

The pages "Årsaksanalyse" (root causes, unusual months, 80 % forecast range) and "AI-forslag" (saved AI proposals, kept apart from all figures) read files from `python -m src.reporting.pbi_analyse`. Run it before you refresh the report. A status card turns red when the files do not match the accounts.

## Tests

`pytest` runs everything. GitHub Actions runs the tests on Windows with Python 3.12 and 3.14 for each pull request, with synthetic data. Tests that need the regulation index or Ollama are skipped there.

The tests also check the rules for AI: the data, rule and report code never imports AI code, no Power BI measure uses the AI proposals, and a file for one unit never contains another unit's name, code or figures.

## More

- [Architecture](docs/ARCHITECTURE.md)
- [Data structure](docs/DATA_STRUCTURE.md)
- [Agent prompts](docs/CLAUDE_PROMPTS_AND_AGENTS.md)
- [Power BI rules](powerbi/CLAUDE.md)
