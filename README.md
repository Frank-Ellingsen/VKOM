# Office assistant for municipal finance

*Independent portfolio build · not commissioned by or affiliated with Vennesla kommune · demonstration data*

Portfolio: https://frank-ellingsen.github.io/datafrank.github.io/

Decision support for a municipal financial advisor (økonomirådgiver), modelled on a Norwegian municipality's public budget documents: a DuckDB finance database, search in laws and local regulations, a local web app, Excel reports and a Power BI report.

It only supports decisions. It never posts transactions or submits reports.

## Install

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
| `data/raw/PBI` | CSV files for Power BI and the economy module |
| `data/pdf` | The PDF files listed in `config/rag_kilder.yaml` |

```powershell
python -m src.database.generate_synthetic --year 2026 --out data/raw
python -m src.database.build
python -m src.vector_search.ingest_laws   # first run takes hours on CPU
```

## Run

```powershell
python -m src.app.server   # http://127.0.0.1:8000
pytest
```

AI proposals use a local Ollama model by default. Claude is optional and needs `ANTHROPIC_API_KEY` as an environment variable.

For Power BI, open `powerbi/Kom-Rep-Project.pbip`. If the project is not in `C:\dev\kom`, change the parameter `DataMappe`.

## More

- [Architecture](docs/ARCHITECTURE.md)
- [Data structure](docs/DATA_STRUCTURE.md)
- [Agent prompts](docs/CLAUDE_PROMPTS_AND_AGENTS.md)
- [Power BI rules](powerbi/CLAUDE.md)
