# ARCHITECTURE.md - Technical Architecture Specification

## System Name: Agentic AI Office Assistant

*Independent portfolio build · not commissioned by or affiliated with Vennesla kommune · demonstration data*

---

## 1. Executive Summary & Architectural Goals

The **Agentic AI Office Assistant** is designed as a secure, high-performance decision-support platform for municipal financial advisors (*økonomirådgivere*), with Vennesla kommune's public documents as the example. The system bridges the gap between structured accounting/payroll ERP systems (**Xledger**, **Framsikt**, **Visma GAT**), semi-structured reporting (Power BI, Excel), and unstructured legal/regulatory frameworks (Kommuneloven, Selvkostforskriften, Anskaffelsesforskriften, Vennesla Delegeringsreglement).

### Key Architectural Pillars:
1. **Embedded OLAP Execution**: Utilizing **DuckDB** for lightning-fast analytical queries over millions of ledger entries without needing heavy database server infrastructure.
2. **Legal Retrieval**: Hybrid keyword and embedding search in **DuckDB** over municipal laws, thresholds, and local bylaws, with paragraph-level citations.
3. **Privacy-Preserving Hybrid LLM Gateway**: Routing requests between a zero-data-retention local LLM (**Ollama**) for internal/sensitive data and cloud APIs (**Anthropic Claude**, **OpenAI GPT-4o**, **Google Gemini**) for complex analytical synthesis.
4. **Native Reporting Export**: Direct generation of Power BI semantic dataset views and formatted Excel workbooks.

---

## 2. High-Level System Architecture Diagram

```
+-----------------------------------------------------------------------------------+
|                                 USER INTERFACES                                   |
|   +--------------------------+   +-------------------+   +--------------------+   |
|   |  Interactive AI Chatbot  |   | Power BI Desktop  |   | Automated Excel    |   |
|   |  (FastAPI / React Web)   |   | (DirectQuery/Imp) |   | Reports (.xlsx)    |   |
+---+------------+-------------+---+---------+---------+---+---------+----------+---+
                 |                           |                       |
                 v                           v                       v
+-----------------------------------------------------------------------------------+
|                             ORCHESTRATION & AGENT ENGINE                          |
|   +---------------------------------------------------------------------------+   |
|   |                           Sub-Agent Router Engine                         |   |
|   |  +------------------+  +-------------------+  +------------------------+  |   |
|   |  | Financial Analyst|  | Legal Compliance  |  | KOSTRA & Report Writer |  |   |
|   |  +--------+---------+  +---------+---------+  +-----------+------------+  |   |
|   +-----------|----------------------|------------------------|---------------+   |
+---------------|----------------------|------------------------|-------------------+
                |                      |                        |
                v                      v                        v
+-----------------------------------------------------------------------------------+
|                               DATA & SERVICE LAYER                                |
|  +---------------------------+ +------------------------+ +---------------------+ |
|  |       DuckDB Engine       | | Regelverk (DuckDB)     | |  Hybrid LLM Gateway | |
|  |  (Xledger, Framsikt, GAT, | | (Kommuneloven,         | |  (Ollama Local vs | |
|  |   KOSTRA Fact Tables)     | |  Delegeringsreglement) | |   Claude/OpenAI)  | |
|  +---------------------------+ +------------------------+ +---------------------+ |
+-----------------------------------------------------------------------------------+
                                       ^
                                       | ETL / Pipeline API Ingestion
+--------------------------------------+--------------------------------------------+
|                              SOURCE MUNICIPAL SYSTEMS                             |
|       +--------------------+    +--------------------+    +--------------------+  |
|       |    Xledger ERP     |    |   Framsikt Budget  |    |     Visma GAT      |  |
|       |  (Accounting API)  |    |    (Budget API)    |    |   (Payroll/HR)     |  |
|       +--------------------+    +--------------------+    +--------------------+  |
+-----------------------------------------------------------------------------------+
```

---

## 3. Data Layer Specifications

### 3.1 Embedded OLAP Engine: DuckDB
- **Database File**: `data/duckdb/vennesla_okonomi.duckdb`
- **Role**: In-process SQL engine executed directly by Python services. Handles aggregation across millions of rows from Xledger transactions and Framsikt budget snapshots in milliseconds.
- **Key Views** (defined in `src/database/views.sql`):
  - `v_drift_maaned`: Combines `FactERPRegnskap` and the current budget version in `FactFramsiktBudsjett` with `UNION ALL` + `GROUP BY` per month and account string. The fact tables are never joined directly, since that repeats the budget once per ledger line.
  - `v_avvik_hovedoversikt`: Monthly variance per ansvar and art_gruppe, built on `v_drift_maaned`.
  - `avvik_hia(aar, maaned)`: Table macro for year-to-date variance, e.g. for tertial reports.
- **Planned Views** (not implemented):
  - `v_bemanning_overtid_analyse`: Combines `FactVismaGAT` with `FactERPRegnskap`, each aggregated to `(ansvar, periode)` before they are joined, to evaluate overtime costs against sick-leave trends.
  - `v_kostra_konsolidert`: Pre-calculates KOSTRA function and account mappings for SSB reporting validation.

### 3.2 Regulation Search (`src/vector_search/`)
- **Store**: `data/vector_db/regelverk.duckdb`, separate from the finance database. DuckDB replaces ChromaDB: about 3 000 vectors fit comfortably in `array_cosine_similarity`, and ChromaDB would add more than 60 dependencies.
- **Sources**: `config/rag_kilder.yaml` lists every PDF in `data/pdf` with type (`lov`, `forskrift`, `lokal`, `veileder`, `tariff`), status, version date and warnings. Duplicates, scans without text, expired agreements and non-regulatory documents are excluded with a stated reason.
- **Chunking**: by paragraph (`§ 14-14`), GDPR article or numbered heading; at most 1 500 characters, split at sentence ends. Each chunk is prefixed with source title, chapter and heading.
- **Retrieval** (`search.py`):
  1. Direct lookup of paragraphs (`koml § 14-11`) and KOSTRA codes (`art 429`, `funksjon 202`).
  2. BM25 via DuckDB `fts` with Norwegian stemming and a synonym list (`config/rag_synonymer.yaml`).
  3. Embedding search with `nomic-embed-text` via local Ollama.
  4. Reciprocal Rank Fusion. Sources that are not in force are excluded unless requested; warnings follow every hit.
- **Quality gate**: `tests/rag_eval.yaml` (42 questions with verified answers); `tests/test_rag_eval.py` requires at least 80 % of answers in the top 5.
- **Not implemented**: answer generation by an LLM, and a collection of past saksframlegg.

---

## 4. Hybrid LLM Gateway & Provider API Integration

To combine municipal privacy constraints with state-of-the-art AI reasoning, the system implements an adaptive **Hybrid LLM Gateway** (`src/llm_gateway/router.py`).

### 4.1 Routing Matrix

| Sensitivity Level | Data Included | Primary Model | Execution Location | API Key Required |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1: High Privacy (GDPR)** | Person-level sick leave (GAT), individual social support (*ytelse til livsopphold*), employee IDs | `ollama/llama3.2:3b` / `mistral-small` | **Local Infrastructure** | No |
| **Tier 2: Internal Municipal** | Unit budget variances, internal rents, departmental overtime totals | `ollama` or `anthropic/claude-3-5-sonnet` (Anonymized) | Local / Cloud | Optional API Key |
| **Tier 3: Public / Regulatory** | Public threshold lookups, KOSTRA rules, drafting public saksframlegg text | `anthropic/claude-3-5-sonnet`, `openai/gpt-4o`, `google/gemini-1.5-pro` | **Cloud AI API** | Yes (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`) |

### 4.2 Unified LLM Gateway Interface Example (`src/llm_gateway/router.py`)

```python
import os
from typing import Dict, Any, Optional
import ollama
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI
import google.generativeai as genai

class HybridLLMGateway:
    def __init__(self):
        self.anthropic_key = os.getenv("ANTHROPIC_API_KEY")
        self.openai_key = os.getenv("OPENAI_API_KEY")
        self.gemini_key = os.getenv("GEMINI_API_KEY")
        
    async def generate_response(
        self, 
        prompt: str, 
        sensitivity: str = "TIER_1", 
        preferred_provider: str = "local"
    ) -> str:
        # Tier 1 MUST stay strictly local for GDPR compliance
        if sensitivity == "TIER_1" or preferred_provider == "ollama":
            response = ollama.chat(
                model="llama3.2:3b-instruct-q8_0",
                messages=[{"role": "user", "content": prompt}]
            )
            return response["message"]["content"]
            
        elif preferred_provider == "anthropic" and self.anthropic_key:
            client = AsyncAnthropic(api_key=self.anthropic_key)
            msg = await client.messages.create(
                model="claude-3-5-sonnet-20241022",
                max_tokens=4000,
                messages=[{"role": "user", "content": prompt}]
            )
            return msg.content[0].text

        elif preferred_provider == "openai" and self.openai_key:
            client = AsyncOpenAI(api_key=self.openai_key)
            res = await client.chat.completions.create(
                model="gpt-4o",
                messages=[{"role": "user", "content": prompt}]
            )
            return res.choices[0].message.content

        elif preferred_provider == "gemini" and self.gemini_key:
            genai.configure(api_key=self.gemini_key)
            model = genai.GenerativeModel("gemini-1.5-pro")
            res = model.generate_content(prompt)
            return res.text
            
        # Default fallback to local Ollama if keys are missing
        response = ollama.chat(model="llama3.2:3b-instruct-q8_0", messages=[{"role": "user", "content": prompt}])
        return response["message"]["content"]
```

---

## 5. Reporting Engine Integration

### 5.1 Power BI Integration
- **DirectQuery / Import Pipeline**: DuckDB exports parquet files or exposes a lightweight PostgreSQL-compatible port (via `duckdb-pg-server`) or ODBC driver for Power BI Desktop/Service.
- **Star Schema Design**:
  - `FactERPRegnskap` & `FactFramsiktBudsjett` linked to shared conformed dimensions: `DimKonto`, `DimAnsvar`, `DimFunksjon`, `DimProsjekt`, `DimAktivitet`, `DimDato`. `DimBudsjettversjon` selects the current budget version.
- **DAX Metrics Pre-configured**:
  - `Netto Driftsresultat % = DIVIDE([Netto Driftsresultat], [Brutto Driftsinntekter], 0)`
  - `Budsjettavvik Kr = [Faktisk Bokført] - [Periodisert Budsjett]`

### 5.2 Excel Reporting Pipeline
- Automated generation of `.xlsx` workbooks via `openpyxl`.
- Pre-built templates for:
  1. **Selvkostkalkyle (Selvkostforskriften § 5)**: Automated calculation of NIBOR 3M + 0.7% interest on capital rest value.
  2. **Internt salg vs. Ekstern fakturering**: Validation of MVA-exempt internal transactions vs. external leasing.
  3. **Månedleg Avviksrapport**: Tabular breakdown per unit with auto-generated text explanations.

---

## 6. Security, Logging & Auditability

1. **Audit Log**: Every query executed against DuckDB and every prompt sent to external AI providers is logged in `data/audit_logs/assistant_audit.jsonl` with timestamp, user ID, data classification tier, and token consumption.
2. **Role-Based Access Control (RBAC)**: Advisors only receive data filtered by their authorized municipal sector (`Ansvar` range).
