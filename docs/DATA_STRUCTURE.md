# DATA_STRUCTURE.md - Data Structure & Data Modeling Specification

## System: Agentic AI Office Assistant

*Independent portfolio build · not commissioned by or affiliated with Vennesla kommune · demonstration data*

---

## 1. DuckDB Relational Database Schema

The DuckDB instance (`data/duckdb/vennesla_okonomi.duckdb`) is structured around a **Conformed Multi-Fact Star Schema**. Fact tables remain separated by source system to preserve data granularity, but link to unified master dimension tables.

```
                  +-------------------+
                  |     DimKonto      |
                  +---------+---------+
                            |
 +-------------------+      |      +-----------------------+
 |    DimAnsvar      +------+------+     DimFunksjon       |
 +---------+---------+      |      +-----------+-----------+
           |                |                  |
           v                v                  v
 +---------+----------------+------------------+-----------+
 |                   FactERPRegnskap                       |
 |    (Granularity: Individual posted ledger journal line) |
 +--------------------------+------------------------------+
                            |
                            | Joined on conformed keys
                            v
 +--------------------------+------------------------------+
 |                  FactFramsiktBudsjett                   |
 |  (Granularity: Year x Month x Account String x Version)  |
 +--------------------------+------------------------------+
                            |
                            v
 +--------------------------+------------------------------+
 |                       FactVismaGAT                      |
 |    (Granularity: Year x Month x Ansvar x Hours/Absence) |
 +---------------------------------------------------------+
```

---

> **Source of truth:** [src/database/schema.sql](../src/database/schema.sql) and [src/database/views.sql](../src/database/views.sql).
> Keys are not enforced with `REFERENCES`; `src/database/quality.py` reports all unknown codes together.

### 1.1 Conformed Dimension Tables

#### `DimKonto` (6-digit Municipal Account Master)
```sql
CREATE TABLE DimKonto (
    konto_id VARCHAR(6) PRIMARY KEY,       -- e.g., '101000' (Fastlønn) or '112000' (Materiell)
    kontonavn VARCHAR(255) NOT NULL,        -- Account description
    kontoklasse INT NOT NULL,               -- 1=Drift, 0=Investering, 2=Balanse
    kostra_art VARCHAR(3),                  -- Digits 2-4 of konto_id, NULL for balance accounts
    art_gruppe VARCHAR(100) NOT NULL,       -- e.g., 'Lønnsutgifter', 'Kjøp av varer/tjenester'
    is_kostra_valid BOOLEAN DEFAULT TRUE    -- SSB KOSTRA validation flag
);
```

#### `DimAnsvar` (Organizational Unit / Sector)
```sql
CREATE TABLE DimAnsvar (
    ansvar_id VARCHAR(4) PRIMARY KEY,      -- e.g., '1200' (Sentraladministrasjon), '2220' (Skole)
    ansvarnavn VARCHAR(255) NOT NULL,       -- Unit description
    sektor VARCHAR(100) NOT NULL,           -- e.g., 'Oppvekst', 'Helse og omsorg', 'Teknisk'
    ledernavn VARCHAR(100)                  -- Unit manager / Budget owner
);
```

#### `DimFunksjon` (KOSTRA Function / Service Area)
```sql
CREATE TABLE DimFunksjon (
    funksjon_id VARCHAR(3) PRIMARY KEY,    -- e.g., '120' (Administrasjon), '202' (Grunnskole)
    funksjonsnavn VARCHAR(255) NOT NULL,    -- Service area description
    tjenesteomraade VARCHAR(100) NOT NULL,  -- High-level KOSTRA sector
    selvkost_relevant BOOLEAN DEFAULT FALSE -- True for VAR, byggesak, renovasjon (pbl/selvkost)
);
```

#### `DimProsjekt` & `DimAktivitet`
```sql
CREATE TABLE DimProsjekt (
    prosjekt_id VARCHAR(6) PRIMARY KEY,    -- e.g., '500123' (Skoleutbygging)
    prosjektnavn VARCHAR(255) NOT NULL,
    prosjektleder VARCHAR(100)
);

CREATE TABLE DimAktivitet (
    aktivitet_id VARCHAR(3) PRIMARY KEY,   -- e.g., '100' (Ordinær drift)
    aktivitetsnavn VARCHAR(255) NOT NULL
);
```

#### `DimBudsjettversjon` (Budget Version Control)
```sql
CREATE TABLE DimBudsjettversjon (
    aaret INT NOT NULL,
    budsjett_versjon VARCHAR(50) NOT NULL,
    er_gjeldende BOOLEAN NOT NULL,         -- Exactly one TRUE per year; only this version is reported
    PRIMARY KEY (aaret, budsjett_versjon)
);
```

#### `DimDato` (Time Calendar Dimension)
```sql
CREATE TABLE DimDato (
    dato_key INT PRIMARY KEY,              -- YYYYMMDD
    dato DATE NOT NULL,
    aaret INT NOT NULL,                    -- e.g., 2026
    maaned INT NOT NULL,                   -- 1 to 12
    maaned_navn VARCHAR(20) NOT NULL,      -- e.g., 'Januar', 'Februar'
    kvartal INT NOT NULL,                  -- 1 to 4
    tertial INT NOT NULL                   -- 1 to 3 (Tertial 1, 2, 3)
);
```

---

### 1.2 Fact Tables

#### `FactERPRegnskap` (Actuals from Xledger ERP)
```sql
CREATE TABLE FactERPRegnskap (
    bilag_id VARCHAR(50) NOT NULL,          -- Voucher ID / Bilagsnummer
    bilag_linje INT NOT NULL,               -- Line number
    bokfoert_dato DATE NOT NULL,
    periode INT NOT NULL,                   -- YYYYMM, decides the reporting month (not bokfoert_dato)
    konto_id VARCHAR(6),
    ansvar_id VARCHAR(4),
    funksjon_id VARCHAR(3),
    prosjekt_id VARCHAR(6),
    aktivitet_id VARCHAR(3),
    beloep DECIMAL(18, 2) NOT NULL,         -- Amount (+ = Expense, - = Revenue)
    mva_kode VARCHAR(10),                   -- e.g., 'K1' (Kompensasjon 25%), '0' (Ingen MVA)
    beskrivelse TEXT,                       -- Transaction text / Invoice detail
    PRIMARY KEY (bilag_id, bilag_linje)
);
```

#### `FactFramsiktBudsjett` (Budget & Forecasts from Framsikt)
```sql
CREATE TABLE FactFramsiktBudsjett (
    budsjett_id VARCHAR(50) PRIMARY KEY,
    aaret INT NOT NULL,
    maaned INT NOT NULL,
    budsjett_versjon VARCHAR(50) NOT NULL, -- e.g., 'Vedtatt_HOEP_2026', 'Prognose_T1'
    konto_id VARCHAR(6),
    ansvar_id VARCHAR(4),
    funksjon_id VARCHAR(3),
    prosjekt_id VARCHAR(6),
    aktivitet_id VARCHAR(3),
    beloep_budsjett DECIMAL(18, 2) NOT NULL,
    beloep_prognose DECIMAL(18, 2)         -- NULL = no forecast
);
```

#### `FactVismaGAT` (Payroll, Overtime & Absence from Visma GAT)
```sql
CREATE TABLE FactVismaGAT (
    gat_record_id VARCHAR(50) PRIMARY KEY,
    aaret INT NOT NULL,
    maaned INT NOT NULL,
    ansvar_id VARCHAR(4),
    arbeidede_timer DECIMAL(10, 2) NOT NULL,
    overtid_timer DECIMAL(10, 2) NOT NULL,
    sykefravaer_prosent DECIMAL(5, 2) NOT NULL,
    vikarkostnad_beregnet DECIMAL(18, 2) NOT NULL
);
```

---

### 1.3 Analytical SQL Views in DuckDB

Full definitions are in [src/database/views.sql](../src/database/views.sql). All views cover kontoklasse 1 (drift) and the current budget version only.

| Object | Grain | Use |
| :--- | :--- | :--- |
| `v_drift_maaned` | Month x full account string | Shared base for all variance reporting |
| `v_avvik_hovedoversikt` | Month x ansvar x art_gruppe | Monthly variance |
| `avvik_hia(aar, maaned)` | Ansvar x art_gruppe | Year to date, e.g. `FROM avvik_hia(2026, 8)` for tertial 2 |

**Do not join the two fact tables on the account string.** A join repeats the budget once per ledger line and drops costs without a budget line. The base view uses `UNION ALL` followed by `GROUP BY`.

- Positive `avvik_kr` = overspending or revenue shortfall.
- `avvik_prosent` is `NULL` when there is no budget.

### 1.4 Salary Budget (Skole og barnehage)

Tables are in [src/database/schema.sql](../src/database/schema.sql), calculation in [src/database/lonn.sql](../src/database/lonn.sql), command in [src/database/lonnsbudsjett.py](../src/database/lonnsbudsjett.py). Input files are optional: `lonn_stillinger_<år>.csv` (positions from the payroll system) and `lonn_parametre_<år>.csv` (rates and accounts).

| Object | Grain | Use |
| :--- | :--- | :--- |
| `LonnStilling` | Position x year | Payroll extract. **Personal data: local only, never to an LLM or the regulation index.** |
| `LonnParameter` | Year | Pay rise and month, holiday pay, AGA, KLP/SPK rates, accounts for salary/pension/AGA |
| `v_lonn_stilling_maaned` | Position x month | Calculation (personal data) |
| `v_lonnsbudsjett_maaned` | Month x ansvar x funksjon x konto | Calculated budget |
| `v_lonn_avvik_maaned` | Month x ansvar x funksjon x konto | Calculated vs current budget vs ledger, salary accounts (art 010-099, 710), ansvar with positions only |
| `lonnsprognose(aar, maaned)` | Ansvar x funksjon x konto | Year forecast: ledger YTD + calculated rest for calculated accounts, linear for others |
| `lonnsbudsjett_delbar(aar, min)` | Ansvar x funksjon x year | The only shareable output. Groups below `min` positions are merged per ansvar, and dropped if still below |

Calculation per position and month: `årslønn (or opprykk_aarslonn from the month of opprykk_dato) / 12 x lonnsprosent x share of days active x (1 + pay rise from its month)`. Holiday pay is accrued monthly on the salary account; pension is on base pay; AGA is on salary + holiday pay + pension.

Excel report ([src/reporting/lonnsbudsjett_excel.py](../src/reporting/lonnsbudsjett_excel.py)): an internal working document for the advisor. Groups below `minste_gruppe` positions are **marked, not merged** (decided by the advisor), so the report reconciles with Framsikt and the ledger. Anything shared further, including with an LLM, must come from `lonnsbudsjett_delbar`.

Assumptions to confirm against the real payroll extract: `aarslonn` is 100 % pay per 1 January before this year's settlement; the pay rise also applies to opprykk; holiday pay is accrued monthly, not paid in June.

---

## 2. Vector Database Metadata & Collection Schema

> **Superseded:** regulation search is implemented in DuckDB (`data/vector_db/regelverk.duckdb`); see ARCHITECTURE.md § 3.2. The tables are `kilder`, `tekstbiter` and `embeddinger`. The metadata example below is the original design.

Originally planned for **ChromaDB** (`data/vector_db/chroma_store/`).

### Document Metadata Schema
```json
{
  "document_id": "vennesla_delegering_2025_sec_4_1",
  "title": "Delegeringsreglement for Vennesla kommune - Kapittel 4: Formannskapet",
  "legal_source": "Delegeringsreglement Vennesla",
  "paragraph_ref": "§ 4-1 nr. 3",
  "topic": "Budsjettomdisponering mellom virksomheter",
  "jurisdiction": "Vennesla kommune",
  "effective_date": "2025-10-30",
  "authority_level": "Formannskapet / Kommunestyret",
  "chunk_text": "Formannskapet kan omdisponere beløp mellom virksomheter og formål innen sitt ansvarsområde..."
}
```

---

## 3. Power BI Data Model & DAX Formulas

### Star Schema Relationships:
- `FactERPRegnskap[konto_id]` `*1` -> `DimKonto[konto_id]`
- `FactERPRegnskap[ansvar_id]` `*1` -> `DimAnsvar[ansvar_id]`
- `FactERPRegnskap[funksjon_id]` `*1` -> `DimFunksjon[funksjon_id]`
- `FactFramsiktBudsjett[ansvar_id]` `*1` -> `DimAnsvar[ansvar_id]`

### Core DAX Measures:
```dax
// 1. Bokført Regnskap Hittil i År (HIÅ)
Bokført Regnskap HIÅ = 
CALCULATE(
    SUM(FactERPRegnskap[beloep]),
    DATESYTD(DimDato[dato])
)

// 2. Periodisert Budsjett HIÅ
Budsjett HIÅ = 
CALCULATE(
    SUM(FactFramsiktBudsjett[beloep_budsjett]),
    DATESYTD(DimDato[dato])
)

// 3. Budsjettavvik i Kroner
Budsjettavvik = [Bokført Regnskap HIÅ] - [Budsjett HIÅ]

// 4. Overforbruk Indikator (Fargekodet for KPI-Kort)
Avvik_Status_KPI = 
SWITCH(
    TRUE(),
    [Budsjettavvik] > 100000, "RØD (Merforbruk)",
    [Budsjettavvik] < -50000, "GRØNN (Mindreforbruk)",
    "GUL (I rute)"
)
```

---

## 4. Excel Report Export Specification (`.xlsx`)

The variance report ([src/reporting/avviksrapport_excel.py](../src/reporting/avviksrapport_excel.py)) reads the Power BI files through `src/okonomi/rapport.py`. The sheets are `Sammendrag`, `Enhet`, `Data`, `Kontroll` and `Forutsetninger`. Month and unit are selected in the workbook, and every figure is a formula over `Data`, which holds amounts per month (not accumulated) and can feed a pivot table. `Kontroll` reconciles the formulas with the economy module. The summary text is a formula, not AI-generated.

When generating automated Excel workbooks for unit managers (*virksomhetsledere*):
1. **Formatting Locale**: Norwegian Currency (`#,##0.00 "kr"`), Dates (`dd.mm.yyyy`).
2. **Sheet 1**: Executive Summary KPI Dashboard with chart visuals.
3. **Sheet 2**: Detailed Ledger Lines (`FactERPRegnskap`) with drill-down capability.
4. **Sheet 3**: Auto-generated text narrative with AI analysis of main variance drivers.
