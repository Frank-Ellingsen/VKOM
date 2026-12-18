"""Laster CSV-uttrekk (semikolon, UTF-8) inn i DuckDB.

Kolonnenavnene er en designhypotese til ekte uttrekk foreligger. Tilpasninger til
Xledger, Framsikt og GAT skal gjøres i SOURCES, ikke i skjema eller visninger.

En fil erstatter hele omfanget den dekker: periode for regnskap og GAT, år og
versjon for budsjett, hele tabellen for dimensjoner. Filen må derfor være komplett
for omfanget sitt.
"""

import argparse
import csv
import hashlib
import logging
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)

AMOUNT_RE = re.compile(r"[+-]?\d+([.,]\d{1,2})?")
SPACES = str.maketrans("", "", "   ")


class IngestError(Exception):
    """Filen kan ikke lastes. Ingenting fra filen er lagret."""


@dataclass(frozen=True)
class Source:
    pattern: str
    table: str
    columns: dict[str, str]  # kolonne -> text | int | bool | date | amount
    scope: tuple[str, ...] = ()  # kolonnene som avgrenser hva filen erstatter
    amount: str | None = None  # kolonnen som avstemmes
    optional: bool = False  # mangler filen, hoppes kilden over


SOURCES: tuple[Source, ...] = (
    Source("dim_konto.csv", "DimKonto",
           {"konto_id": "text", "kontonavn": "text", "art_gruppe": "text"}),
    Source("dim_ansvar.csv", "DimAnsvar",
           {"ansvar_id": "text", "ansvarnavn": "text", "sektor": "text"}),
    Source("dim_funksjon.csv", "DimFunksjon",
           {"funksjon_id": "text", "funksjonsnavn": "text",
            "tjenesteomraade": "text", "selvkost_relevant": "bool"}),
    Source("dim_prosjekt.csv", "DimProsjekt",
           {"prosjekt_id": "text", "prosjektnavn": "text"}),
    Source("dim_aktivitet.csv", "DimAktivitet",
           {"aktivitet_id": "text", "aktivitetsnavn": "text"}),
    Source("dim_budsjettversjon.csv", "DimBudsjettversjon",
           {"aaret": "int", "budsjett_versjon": "text", "er_gjeldende": "bool"}),
    Source("erp_hovedbok_transaksjoner_*.csv", "FactERPRegnskap",
           {"bilag_id": "text", "bilag_linje": "int", "bokfoert_dato": "date",
            "periode": "int", "konto_id": "text", "ansvar_id": "text",
            "funksjon_id": "text", "prosjekt_id": "text", "aktivitet_id": "text",
            "beloep": "amount", "mva_kode": "text", "beskrivelse": "text"},
           scope=("periode",), amount="beloep"),
    Source("framsikt_detaljbudsjett_*.csv", "FactFramsiktBudsjett",
           {"budsjett_id": "text", "aaret": "int", "maaned": "int",
            "budsjett_versjon": "text", "konto_id": "text", "ansvar_id": "text",
            "funksjon_id": "text", "prosjekt_id": "text", "aktivitet_id": "text",
            "beloep_budsjett": "amount", "beloep_prognose": "amount"},
           scope=("aaret", "budsjett_versjon"), amount="beloep_budsjett"),
    Source("visma_gat_*.csv", "FactVismaGAT",
           {"gat_record_id": "text", "aaret": "int", "maaned": "int",
            "ansvar_id": "text", "arbeidede_timer": "amount",
            "overtid_timer": "amount", "sykefravaer_prosent": "amount",
            "vikarkostnad_beregnet": "amount"},
           scope=("aaret", "maaned"), amount="vikarkostnad_beregnet"),
    # Lønnsbudsjett: uttrekk fra lønnssystemet og satser per år. Valgfrie.
    Source("lonn_stillinger_*.csv", "LonnStilling",
           {"stilling_id": "text", "aaret": "int", "ansvar_id": "text", "funksjon_id": "text",
            "stillingskode": "text", "tilsettingsprosent": "amount", "lonnsprosent": "amount",
            "aarslonn": "amount", "opprykk_dato": "date", "opprykk_aarslonn": "amount",
            "pensjonsordning": "text", "fra_dato": "date", "til_dato": "date", "er_vakant": "bool"},
           scope=("aaret",), amount="aarslonn", optional=True),
    Source("lonn_parametre_*.csv", "LonnParameter",
           {"aaret": "int", "lonnsvekst_prosent": "amount", "lonnsvekst_fra_maaned": "int",
            "feriepenger_prosent": "amount", "aga_prosent": "amount",
            "pensjon_klp_prosent": "amount", "pensjon_spk_prosent": "amount",
            "konto_lonn": "text", "konto_pensjon": "text", "konto_aga": "text"},
           scope=("aaret",), optional=True),
)

# Antakelse: første siffer er kontoklasse, siffer 2-4 er KOSTRA-art (ikke for balanse).
DERIVED: dict[str, dict[str, str]] = {
    "DimKonto": {
        "kontoklasse": "CAST(left(trim(konto_id), 1) AS INTEGER)",
        "kostra_art": "CASE WHEN left(trim(konto_id), 1) IN ('0', '1') "
                      "THEN substr(trim(konto_id), 2, 3) END",
    },
}

ScopeTotals = dict[tuple[str, ...], tuple[int, Decimal]]


def _clean_amount(value: str) -> str:
    return value.translate(SPACES).replace("−", "-")


def scope_label(values: tuple[str, ...]) -> str:
    return "|".join(values) or "alle"


def read_control_totals(path: Path, source: Source) -> ScopeTotals:
    """Validerer filen og summerer den uavhengig av DuckDB, som kontrollgrunnlag."""
    totals: dict[tuple[str, ...], list] = defaultdict(lambda: [0, Decimal(0)])
    amounts = [c for c, kind in source.columns.items() if kind == "amount"]
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        missing = source.columns.keys() - set(reader.fieldnames or [])
        if missing:
            raise IngestError(f"{path.name}: mangler kolonner: {', '.join(sorted(missing))}")
        for row in reader:
            for column in amounts:
                value = _clean_amount(row[column] or "")
                if value and not AMOUNT_RE.fullmatch(value):
                    raise IngestError(
                        f"{path.name} linje {reader.line_num}: ugyldig tall i {column}: {row[column]!r}")
            entry = totals[tuple((row[c] or "").strip() for c in source.scope)]
            entry[0] += 1
            if source.amount:
                value = _clean_amount(row[source.amount] or "")
                entry[1] += Decimal(value.replace(",", ".") or "0")
    if not totals:
        raise IngestError(f"{path.name}: filen har ingen rader")
    return {key: (count, total) for key, (count, total) in totals.items()}


def _expression(column: str, kind: str) -> str:
    text = f"NULLIF(trim({column}), '')"
    if kind == "text":
        return text
    if kind == "int":
        return f"CAST({text} AS INTEGER)"
    if kind == "bool":
        return f"CAST({text} AS BOOLEAN)"
    if kind == "date":
        # Feiler på ukjent format i stedet for å gi NULL.
        return (f"CASE WHEN {text} LIKE '__.__.____' THEN CAST(strptime({text}, '%d.%m.%Y') AS DATE) "
                f"ELSE CAST({text} AS DATE) END")
    if kind == "amount":
        return (f"CAST(replace(replace(regexp_replace({text}, '[   ]', '', 'g'), "
                f"'−', '-'), ',', '.') AS DECIMAL(18, 2))")
    raise ValueError(f"Ukjent kolonnetype: {kind}")


def table_totals(con: duckdb.DuckDBPyConnection, source: Source) -> ScopeTotals:
    """Antall rader og sum per omfang slik det ligger i databasen."""
    keys = [f"CAST({c} AS VARCHAR)" for c in source.scope]
    amount = f"SUM({source.amount})" if source.amount else "0"
    group = f"GROUP BY {', '.join(keys)}" if keys else ""
    rows = con.execute(
        f"SELECT {', '.join([*keys, 'COUNT(*)', amount])} FROM {source.table} {group}").fetchall()
    return {tuple(r[:-2]): (r[-2], Decimal(r[-1] or 0)) for r in rows}


def load_file(con: duckdb.DuckDBPyConnection, path: Path, source: Source) -> int:
    """Laster én fil i én transaksjon. Returnerer antall rader."""
    expected = read_control_totals(path, source)
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    fields = {c: _expression(c, kind) for c, kind in source.columns.items()}
    fields |= DERIVED.get(source.table, {})

    con.execute("BEGIN")
    try:
        con.execute(
            "CREATE OR REPLACE TEMP TABLE stg AS SELECT * FROM read_csv(?, delim=';', "
            "header=true, all_varchar=true, quote='\"', escape='\"')", [str(path)])
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE ny AS "
            f"SELECT {', '.join(f'{expr} AS {c}' for c, expr in fields.items())} FROM stg")
        if source.scope:
            match = " AND ".join(f"t.{c} = ny.{c}" for c in source.scope)
            con.execute(f"DELETE FROM {source.table} AS t WHERE EXISTS (SELECT 1 FROM ny WHERE {match})")
        else:
            con.execute(f"DELETE FROM {source.table}")
        con.execute(f"INSERT INTO {source.table} BY NAME SELECT * FROM ny")

        actual = table_totals(con, source)
        for key, (count, total) in expected.items():
            if actual.get(key) != (count, total):
                raise IngestError(
                    f"{path.name} {scope_label(key)}: avstemming feilet, "
                    f"fil {(count, total)}, database {actual.get(key)}")
            con.execute(
                "INSERT INTO etl_logg (tabell, omfang, filnavn, sha256, antall_rader, sum_beloep) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [source.table, scope_label(key), path.name, digest, count,
                 total if source.amount else None])
        con.execute("COMMIT")
    except Exception as exc:
        con.execute("ROLLBACK")
        if isinstance(exc, duckdb.Error):
            raise IngestError(f"{path.name}: {exc}") from exc
        raise
    rows = sum(count for count, _ in expected.values())
    logger.info("%s: %d rader til %s", path.name, rows, source.table)
    return rows


def ingest_directory(con: duckdb.DuckDBPyConnection, raw_dir: Path) -> None:
    matches = [(source, sorted(raw_dir.glob(source.pattern))) for source in SOURCES]
    absent = [source.pattern for source, files in matches if not files and not source.optional]
    if absent:
        raise IngestError(f"Fant ikke filer i {raw_dir}: {', '.join(absent)}")
    # To filer for samme omfang ville stille overskrevet hverandre.
    for source, files in matches:
        seen: dict[tuple[str, ...], str] = {}
        for path in files:
            for key in read_control_totals(path, source):
                if key in seen:
                    raise IngestError(f"{path.name} og {seen[key]} dekker begge {scope_label(key)}")
                seen[key] = path.name
    for source, files in matches:
        for path in files:
            load_file(con, path, source)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db-path", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if not args.db_path.exists():
        logger.error("Databasen finnes ikke: %s. Kjør init_duckdb først.", args.db_path)
        return 1
    try:
        with duckdb.connect(str(args.db_path)) as con:
            ingest_directory(con, args.raw)
    except (IngestError, duckdb.Error, OSError, UnicodeDecodeError) as exc:
        logger.error("Innlesing stoppet: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
