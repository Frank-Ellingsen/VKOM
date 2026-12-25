# Project Memory & Instructions: Power BI Reporting System (CLAUDE.md)

## 1. Persona & Domain Context
- **System**: Power BI reporting for municipal finance. Independent portfolio build with demonstration data, not commissioned by or affiliated with Vennesla kommune, which is the example.
- **Domain**: Municipal accounting, KOSTRA function reporting, budget variance tracking, and statutory compliance (Kommuneloven § 14-11 and § 28-1).
- **Primary Objective**: Maintain, optimize, and expand the Power BI reporting environment, DAX measure library, Star-Schema data model, and Smart Narrative automation.

---

## 2. Data Architecture (5-Dimension Star Schema)

All Power BI reports utilize a central 5-dimension Star Schema. Always maintain strict 1-to-many single-directional relationships from Dimension tables (`Dim_*`) to `fact_tbl`.

### Core Tables & Key Attributes
Source files: `data/raw/PBI/dim/*.csv` and `data/raw/PBI/fact/fact_tbl.csv` (semicolon-separated, UTF-8). The folder is set by the Power Query parameter `DataMappe`.

| Table Name | Type | Key | Main Attributes | Description |
| :--- | :--- | :--- | :--- | :--- |
| `fact_tbl` | **Fact** | - | `Ansvar`, `Funksjon`, `Prosjekt`, `Aktivitet`, `Konto`, `Dato`, `Periodisert_Budsjett`, `Budsjett_HIA`, `Arsbudsjett`, `Regnskap hiå. 2026`, `Avvik hiå.`, `Regnskap_tilgjengelig_tom` | Monthly snapshots (all columns hidden, use measures) |
| `Dim_Ansvar` | **Dimension** | `Ansvar_Kode` | `Enhet_Navn`, `Ansvar_Kode_Navn`, `Omrade_Navn`, `Enhet_Type` | Responsibility centers (5 digits) |
| `Dim_Funksjon` | **Dimension** | `KOSTRA_Funksjon_ID` | `KOSTRA_Funksjon_Navn`, `Funksjon_Kode_Navn`, `Hovedfunksjon_Kode_Navn` | KOSTRA functions (e.g., 202) |
| `Dim_Konto` | **Dimension** | `Kontokode_6Siffer` | `Konto_Kode_Navn`, `KOSTRA_Art_3Siffer`, `Hovedgruppe_Navn`, `Hovedkategori_Navn` | Chart of accounts (6 digits) |
| `Dim_Prosjekt` | **Dimension** | `Prosjekt_Kode` | `Prosjekt_Navn`, `Kategori` | Operational & capital project tracking |
| `Dim_Dato` | **Dimension** | `Dato` | `Aar`, `Maned`, `Maned_Navn`, `Kvartal`, `Aar_Maned`, `Maanedsslutt` | Calendar, marked as date table |

### Grain of `fact_tbl` (critical)
- One row per account string per month-end.
- `Budsjett_HIA`, `Regnskap hiå. 2026` and `Avvik hiå.` are **already accumulated**. `Arsbudsjett` is **repeated on all 12 months**. **Never sum these across months.** Read them from one month only, as the measures in section 4 do.
- Months after `Regnskap_tilgjengelig_tom` have `0` in actuals and variance. This means *no data*, not zero variance.
- Only `Periodisert_Budsjett` can be summed across months.
- `Prosjekt` is `0` in the fact file and `0000` in the dimension. Power Query pads the fact key to 4 digits.

---

## 3. Strict Accounting Rules & Domain Logic

1. **Variance Sign Convention (all DAX measures and visuals)**:
   - **Variance > 0 = MERFORBRUK (Over-budget / Deficit / Red Flag)**.
   - **Variance < 0 = MINDREFORBRUK (Under-budget / Surplus / Favorable)**.
   - *Formula*: `Avvik = Regnskap - Budsjett` (forecast: `Årsprognose - Årsbudsjett`). Never reverse this logic in DAX or visual formatting.
   - **Same sign in DuckDB**: `v_avvik_hovedoversikt`, `avvik_hia()` and the salary budget report also use `regnskap - budsjett`.
   - **Opposite sign in the source column**: `fact_tbl[Avvik hiå.]` is `budsjett - regnskap`. It is hidden and must not be used in measures.

2. **Entity Formatting Standard**:
   - Always display units with code and name combined: use `Dim_Ansvar[Ansvar_Kode_Navn]` (e.g., `"20210 - Moseidmoen skole og SFO"`).

3. **Statutory Framework & Governance**:
   - Reference **Kommuneloven § 14-11** for coverage of overspending (*inndekning av merforbruk*) and **§ 28-1** for ROBEK registration.
   - Categorize accounts with `Dim_Konto[Hovedkategori_Navn]` and `Dim_Konto[Hovedgruppe_Navn]`. Do not hardcode account ranges.

---

## 4. DAX Coding Standards & Measure Patterns

### General DAX Rules
- **No Implicit Measures**: Never drag raw columns into visual fields. Always construct explicit DAX measures.
- **Error Handling**: Use `DIVIDE(numerator, denominator, 0)` to prevent division by zero.
- **Formatting**: Always format monetary measures as integer currency (`#,##0 "kr"`) and ratios as percentage (`0.0 %`). The percentage format multiplies by 100, so never add `* 100` in the measure. Charts show thousands: visual-level format `#,##0,` on the measure, display units off and "tusen kr" in the title.
- **Model culture**: Keep `culture: en-US` in `model.tmdl`. Power BI cannot change it on an existing model and the report will not open. Thousand separators follow the regional settings in Power BI Desktop.

### Standard Core DAX Library
Source of truth: `Kom-Rep-Project.SemanticModel/definition/tables/_Measures.tmdl`. Update that file first, then this copy.

```dax
-- Siste månedsslutt i utvalget som har regnskap. Blank når hele utvalget ligger etter siste avsluttede måned.
Rapportdato =
VAR _Forste = MIN ( Dim_Dato[Dato] )
VAR _Valgt = MAX ( Dim_Dato[Maanedsslutt] )
VAR _Lukket = CALCULATE ( MAX ( fact_tbl[Regnskap_tilgjengelig_tom] ), REMOVEFILTERS () )
RETURN
    IF ( _Forste <= _Lukket, MIN ( _Valgt, _Lukket ) )

-- Regnskap hittil i år per Rapportdato.
Regnskap HIÅ =
VAR _Dato = [Rapportdato]
RETURN
    CALCULATE (
        SUM ( fact_tbl[Regnskap hiå. 2026] ),
        REMOVEFILTERS ( Dim_Dato ),
        Dim_Dato[Dato] = _Dato
    )

-- Periodisert budsjett hittil i år per Rapportdato.
Budsjett HIÅ =
VAR _Dato = [Rapportdato]
RETURN
    CALCULATE (
        SUM ( fact_tbl[Budsjett_HIA] ),
        REMOVEFILTERS ( Dim_Dato ),
        Dim_Dato[Dato] = _Dato
    )

-- Regnskap minus budsjett. Positivt = merforbruk, negativt = mindreforbruk.
Avvik HIÅ kr = [Regnskap HIÅ] - [Budsjett HIÅ]

-- Regnskap i prosent av periodisert budsjett.
Forbruks % = DIVIDE ( [Regnskap HIÅ], [Budsjett HIÅ] )

-- Helårsbudsjett, hentet fra én måned fordi det gjentas på alle månedsrader.
Årsbudsjett =
VAR _Dato = MAX ( Dim_Dato[Maanedsslutt] )
RETURN
    CALCULATE (
        SUM ( fact_tbl[Arsbudsjett] ),
        REMOVEFILTERS ( Dim_Dato ),
        Dim_Dato[Dato] = _Dato
    )

-- Lineær fremskriving. Tar ikke hensyn til sesongvariasjon, f.eks. feriepenger.
Årsprognose kr =
VAR _Dato = [Rapportdato]
RETURN
    IF ( NOT ISBLANK ( _Dato ), DIVIDE ( [Regnskap HIÅ], MONTH ( _Dato ) ) * 12 )

-- Årsprognose minus årsbudsjett. Positivt = forventet merforbruk.
Forventet Årsavvik kr =
VAR _Prognose = [Årsprognose kr]
RETURN
    IF ( NOT ISBLANK ( _Prognose ), _Prognose - [Årsbudsjett] )

-- Fargekode til betinget formatering: rød ved merforbruk, grønn ved mindreforbruk.
Avvik farge =
VAR _Avvik = [Avvik HIÅ kr]
RETURN
    SWITCH ( TRUE (), ISBLANK ( _Avvik ), BLANK (), _Avvik > 0, "#C00000", _Avvik < 0, "#2E7D32", "#595959" )
```

### RAG and Narrative Measures
Definitions are in `_Measures.tmdl`. The RAG rule and narrative layout come from the earlier `kom pbi project`.

| Measure | Description |
| :--- | :--- |
| `Avvik %` | Avvik i prosent av budsjett hittil i år. Positivt = merforbruk. |
| `RAG Toleranse %` | Merforbruk inntil denne andelen gir gul status. |
| `RAG Toleranse kr` | Merforbruk inntil dette beløpet gir gul status. |
| `RAG farge` | Grønn: ikke merforbruk. Gul: merforbruk innenfor en av toleransene. Rød: over begge. |
| `RAG tekstfarge` | Lesbar tekstfarge oppå RAG farge. |
| `RAG status` | Samme regel som RAG farge, som tekst. Blank uten data, så tomme rader ikke vises i matrisene. |
| `Narrativ kontekst` | Valgt periode, enhet, funksjon og konto. |
| `Narrativ hovedstatus` | Regnskap, budsjett og avvik hittil i år i tekst. |
| `Narrativ topp 3 enheter` | De tre enhetene med størst merforbruk. |
| `Narrativ topp 3 funksjoner` | De tre funksjonene med størst merforbruk. |
| `Narrativ topp 3 kontoer` | De tre kontoene med størst merforbruk. |
| `Narrativ prognose` | Lineær årsprognose og nødvendig innsparing per gjenstående måned. |
| `Narrativ kort` | Kort tekst til rapportsiden: hovedstatus, topp 3 kontoer og prognose. |
| `Narrativ samlet` | Alle narrativmålene i ett tekstkort. |

### Forecast Measures
Definitions are in `_Measures.tmdl`. `Prognosemetode` is a disconnected table (no relationships) that selects the method.

| Measure | Description |
| :--- | :--- |
| `Siste regnskapsdato` | Siste avsluttede måned, uavhengig av filtre. |
| `Budsjett måned` | Periodisert budsjett for måneden alene. |
| `Regnskap måned` | Regnskap for måneden alene. Blank etter siste avsluttede måned. |
| `Avvik framskrevet` | Akkumulert avvik fra siste avsluttede måned og ut året ved lineær framskriving. |
| `Prognose restbudsjett` | Regnskap hittil i år pluss budsjettet for resten av året. Forutsetter at resten av året går i balanse. |
| `Prognose normalmåneder` | Regnskap hittil i år pluss månedssnitt for resten av året. Juni (feriepenger) og juli (ferie) er utelatt fra snittet. |
| `Årsprognose per metode` | Årsprognose for valgt rad i Prognosemetode. |
| `Årsavvik per metode` | Årsprognose minus årsbudsjett for valgt metode. Positivt = merforbruk. |
| `Forventet årsavvik farge` | Fargekode til kortene: rød ved merforbruk, grønn ved mindreforbruk. |
| `Forventet årsavvik %` | Forventet årsavvik (lineært) i prosent av årsbudsjettet. |
| `Nødvendig innsparing per måned` | Lavere forbruk per gjenstående måned som trengs for balanse, mot lineær framskriving. Blank uten forventet merforbruk. |

### Action Measures (`Tiltak`)
Savings are calculated against the linear forecast: monthly average so far x reduction x remaining months. Recommendations are solved per unit in fixed order (variable pay, purchases, vacancies), each up to a cap (`Maks ... %`). The caps are assumptions. `pVariabelLonn`, `pInnkjop`, `pVakanse`, `pForsinkelse` and `Tiltakstrinn` are disconnected tables.

| Measure | Description |
| :--- | :--- |
| `Valgt variabel lønn %` | Valgt reduksjon på skyveknappen. |
| `Valgt innkjøp %` | Valgt reduksjon på skyveknappen. |
| `Valgt vakanse %` | Valgt vakanse på skyveknappen, i prosent av fastlønn. |
| `Maks variabel lønn %` | Tak for anbefalt reduksjon. Forutsetning som kan endres. |
| `Maks innkjøp %` | Tak for anbefalt reduksjon. Forutsetning som kan endres. |
| `Maks vakanse %` | Tak for anbefalt vakanse. Forutsetning som kan endres. |
| `Tiltaksmåneder` | Måneder igjen av året der tiltakene virker, etter valgt forsinkelse. |
| `Grunnlag variabel lønn` | Snitt per måned: vikar, ekstrahjelp, overtid, annen lønn og innleid vikar (art 1020, 1030, 1040, 1050, 1271). |
| `Grunnlag innkjøp` | Snitt per måned: varer og tjenester uten strøm, leie og innleid vikar. |
| `Grunnlag fastlønn` | Snitt per måned: fastlønn (art 1010). Pensjon og arbeidsgiveravgift er ikke med. |
| `Sim. variabel lønn kr` | Innsparing med valgt reduksjon. |
| `Sim. innkjøp kr` | Innsparing med valgt reduksjon. |
| `Sim. vakanse kr` | Innsparing med valgt vakanse. |
| `Simulert innsparing` | Sum av de valgte tiltakene. |
| `Simulert årsavvik` | Forventet årsavvik etter valgte tiltak. Positivt = merforbruk. |
| `Simulert årsavvik farge` | Rød ved merforbruk, grønn ved balanse eller mindreforbruk. |
| `Tiltakstrinn kr` | Verdi per trinn i fossefallet fra forventet avvik til avvik med valgte tiltak. |
| `Behov per enhet` | Forventet merforbruk. Hjelpemål som bare skal brukes per enhet. |
| `Behov for innsparing kr` | Sum av forventet merforbruk per enhet. Mindreforbruk i én enhet trekkes ikke fra en annen. |
| `Ledig ramme kr` | Sum av forventet mindreforbruk per enhet. |
| `Anbefalt variabel lønn kr` | Prioritet 1: dekker behovet inntil taket, per enhet. |
| `Anbefalt innkjøp kr` | Prioritet 2: dekker resten inntil taket, per enhet. |
| `Anbefalt vakanse kr` | Prioritet 3: dekker resten inntil taket, per enhet. |
| `Anbefalt innsparing kr` | Sum av de anbefalte tiltakene. |
| `Udekket behov kr` | Behov som gjenstår når alle tiltak er på taket. |
| `Anbefalt variabel lønn %` | Anbefalt reduksjon i resten av året. |
| `Anbefalt innkjøp %` | Anbefalt reduksjon i resten av året. |
| `Anbefalt vakanse %` | Anbefalt vakanse i prosent av fastlønn i resten av året. |
| `Anbefalinger EOY` | Skriftlige anbefalinger for å nå null avvik ved årsslutt. Faste regler i DAX, ingen språkmodell. |

### Control Figures (no filters, accounts closed through August 2026)
| Measure | Expected |
| :--- | ---: |
| `Regnskap HIÅ` | 105 401 654 |
| `Budsjett HIÅ` | 101 316 650 |
| `Avvik HIÅ kr` | 4 085 004 |
| `Forbruks %` | 104.0 % |
| `Årsbudsjett` | 151 975 000 |
| `Årsprognose kr` | 158 102 481 |
| `Forventet Årsavvik kr` | 6 127 481 |

---

## 5. Power BI Visual System & Layout Rules

### Canvas Grid Architecture (16:9 Standard Dashboard)
1. **Header & Filter Slice (Top 10% height)**:
   - Slicers for `Dim_Ansvar[Omrade_Navn]`, `Dim_Ansvar[Ansvar_Kode_Navn]`, `Dim_Funksjon[Funksjon_Kode_Navn]`, `Dim_Dato[Maned_Navn]`.
2. **KPI Summary Cards (Height 15%)**:
   - 4 Card Visuals: `[Regnskap HIÅ]`, `[Budsjett HIÅ]`, `[Avvik HIÅ kr]` (conditional color from `[Avvik farge]`; `[RAG farge]` is for bars and cell backgrounds, its yellow is unreadable as text), `[Forbruks %]`.
3. **Analytical Charts (Height 45%)**:
   - **Left Visual**: Waterfall Chart of variance drivers grouped by account group (`Dim_Konto[Hovedgruppe_Navn]`), drill down to `Dim_Konto[Konto_Kode_Navn]`.
   - **Right Visual**: Top 5 Deficit Units (Horizontal Bar Chart sorting `[Avvik HIÅ kr]` descending).
4. **Detail Matrix & AI Narrative (Height 30%)**:
   - **Matrix Visual**: Drilldown hierarchy `Omrade_Navn` -> `Ansvar_Kode_Navn` -> `Konto_Kode_Navn`.
   - **Smart Narrative Visual**: Card with `[Narrativ kort]` (`[Narrativ samlet]` is the full version and needs a taller card). Deterministic text built in DAX, no LLM.

### Forecast Page (`Årsprognose`)
- Slicers: area, unit, function, account group. No month slicer: the forecast always starts from the last closed month.
- Cards: `[Årsbudsjett]`, `[Årsprognose kr]`, `[Forventet Årsavvik kr]`, `[Nødvendig innsparing per måned]`.
- Charts: accumulated variance with projection (line), budget and actuals per month (columns), year-end variance by method (bars).
- Matrix: `Ansvar_Kode_Navn` -> `Konto_Kode_Navn`, linear forecast.

### Unit Page (`Enhetsrapport`)
- Drillthrough page on `Dim_Ansvar[Ansvar_Kode_Navn]`: right-click a unit in any visual that uses this column. It is also visible as a normal page with its own unit slicer.
- Header: `[Valgt enhet]`, unit and function slicers, back button.
- Cards: `[Avvik HIÅ kr]`, `[Forbruks %]`, `[Forventet Årsavvik kr]`, `[Nødvendig innsparing per måned]`.
- Charts: accumulated variance with projection, budget and actuals per month, variance per account.
- Matrix: `Funksjon_Kode_Navn` -> `Konto_Kode_Navn`. Card: `[Narrativ kort]`.

### Action Page (`Tiltak og balanse`)
- Slicers: area, unit, months before the actions take effect. Sliders: variable pay, purchases, vacancies.
- Cards: variance without actions, simulated savings, variance with selected actions (target 0), need not covered by the recommendations.
- Waterfall from forecast variance to result. Matrix with recommended actions per unit. Text card `[Anbefalinger EOY]`.
- Legal references in the text: kommuneloven § 14-5 and § 14-11, delegeringsreglementet § 4-1 c, økonomireglementet kap. 3, barnehageloven §§ 25 and 26. Check them when the rules change.

### Root Cause Page (`Årsaksanalyse`)
- Run `python -m src.reporting.pbi_analyse` before refresh. It writes four CSV files to `DataMappe & "analyse\"`. If a file is missing, its table is empty and the rest of the report still refreshes.
- `[Analysefiler status]` compares the files with the accounts per unit, function and account. Red text means the files are missing or outdated.
- Slicers: area, unit, account group. No month slicer: the analysis always uses the last closed month.
- Cards: `[Avvik HIÅ kr]`, `[Varig nivå kr]`, `[Juni og juli kr]` (level + June and July = variance), `[Årsavvik intervall]`.
- Decomposition tree on `[Avvik HIÅ kr]` by account, unit and function. Line chart of `[Avvik måned]` with built-in anomaly detection, which needs a single series and the date axis `Dim_Dato[Maanedsstart]` (month-end dates put each point at the next month's label).
- Matrix: lasting level, June and July, shared and own part. Shared + own = variance.
- `Analyse_Prognose` and `Analyse_Metode` have no relationships, because an 80 % range cannot be summed over units. `[Analyseutvalg]` picks the row set: all units or one unit. Other selections give blank values.
- The linear forecast `[Forventet Årsavvik kr]` is still the official one.

### AI Page (`AI-forslag`)
- Purple heading. Shows `AI_Forslag`: saved proposals per unit, never recalculated in Power BI. No measure and no other page may use this table.
- The combined draft is left out, because its amounts overlap with those of the units.

---

## 6. Power BI Developer Tools & Automation

- **Tabular Editor (CSX Scripts)**: Use Tabular Editor C# scripts (`tabular_editor_excel_setup.cs`) for bulk measure deployment, display folder organization, and formatting.
- **Power BI Project Format (.pbip)**: Maintain source code in PBIP format for Git versioning.
- **Row-Level Security (RLS)**: Implement RLS roles based on `Dim_Ansvar[Ansvar_Kode]` to restrict unit manager views to their own units. `Omrade_Kode` is not enough: all units are currently in the same area. Not implemented yet.
