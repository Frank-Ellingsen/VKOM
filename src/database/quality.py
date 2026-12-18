"""Kontrollerer databasen. Feil gir exit-kode 1, advarsler gjør ikke det."""

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import duckdb

from src.database.ingest import SOURCES, scope_label, table_totals

logger = logging.getLogger(__name__)
KOSTRA_PATH = Path(__file__).parents[2] / "config" / "kostra_mapping.json"

DIMENSIONS = {
    "konto_id": "DimKonto",
    "ansvar_id": "DimAnsvar",
    "funksjon_id": "DimFunksjon",
    "prosjekt_id": "DimProsjekt",
    "aktivitet_id": "DimAktivitet",
}
FACTS = {
    "FactERPRegnskap": tuple(DIMENSIONS),
    "FactFramsiktBudsjett": tuple(DIMENSIONS),
    "FactVismaGAT": ("ansvar_id",),
    "LonnStilling": ("ansvar_id", "funksjon_id"),
}


@dataclass(frozen=True)
class Finding:
    is_error: bool
    check: str
    detail: str


def check_has_data(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    return [Finding(True, "tom tabell", table)
            for table in ("FactERPRegnskap", "FactFramsiktBudsjett")
            if con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0]


def check_unknown_keys(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    findings = []
    for table, columns in FACTS.items():
        for column in columns:
            rows = con.execute(
                f"SELECT {column}, COUNT(*) FROM {table} ANTI JOIN {DIMENSIONS[column]} "
                f"USING ({column}) WHERE {column} IS NOT NULL GROUP BY 1 ORDER BY 1").fetchall()
            findings += [Finding(True, "ukjent kode", f"{table}.{column} = {code} ({n} rader)")
                         for code, n in rows]
    return findings


def check_missing_segments(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    """Drift og investering skal ha både ansvar og funksjon."""
    findings = []
    for table in ("FactERPRegnskap", "FactFramsiktBudsjett"):
        n = con.execute(
            f"SELECT COUNT(*) FROM {table} WHERE left(konto_id, 1) IN ('0', '1') "
            "AND (ansvar_id IS NULL OR funksjon_id IS NULL)").fetchone()[0]
        if n:
            findings.append(Finding(True, "mangler ansvar/funksjon", f"{table}: {n} rader"))
    return findings


def check_budget_versions(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    findings = [
        Finding(True, "budsjettversjon", f"{year} har {n} gjeldende versjoner, skal ha 1")
        for year, n in con.execute("""
            WITH aar AS (
                SELECT aaret FROM FactFramsiktBudsjett
                UNION SELECT periode // 100 FROM FactERPRegnskap
                UNION SELECT aaret FROM DimBudsjettversjon
            )
            SELECT aar.aaret, COUNT(v.aaret) FROM aar
            LEFT JOIN DimBudsjettversjon v ON v.aaret = aar.aaret AND v.er_gjeldende
            GROUP BY 1 HAVING COUNT(v.aaret) <> 1 ORDER BY 1""").fetchall()]
    findings += [
        Finding(True, "budsjettversjon", f"{version} ({year}) finnes ikke i DimBudsjettversjon")
        for year, version in con.execute("""
            SELECT DISTINCT aaret, budsjett_versjon FROM FactFramsiktBudsjett
            ANTI JOIN DimBudsjettversjon USING (aaret, budsjett_versjon) ORDER BY ALL""").fetchall()]
    findings += [
        Finding(True, "budsjettversjon", f"gjeldende versjon {version} ({year}) har ingen budsjettlinjer")
        for year, version in con.execute("""
            SELECT aaret, budsjett_versjon FROM DimBudsjettversjon
            ANTI JOIN FactFramsiktBudsjett USING (aaret, budsjett_versjon)
            WHERE er_gjeldende ORDER BY ALL""").fetchall()]
    return findings


def check_reconciliation(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    """Faktatabellene skal være lik siste fil som ble lastet for hvert omfang."""
    findings = []
    for source in SOURCES:
        if not source.amount:
            continue
        logged = {scope: (n, total) for scope, n, total in con.execute(
            "SELECT omfang, antall_rader, sum_beloep FROM etl_logg WHERE tabell = ? "
            "QUALIFY row_number() OVER (PARTITION BY omfang ORDER BY logg_id DESC) = 1",
            [source.table]).fetchall()}
        actual = {scope_label(key): value for key, value in table_totals(con, source).items()}
        for scope in sorted(logged.keys() | actual.keys()):
            if logged.get(scope) != actual.get(scope):
                findings.append(Finding(
                    True, "avstemming",
                    f"{source.table} {scope}: fil {logged.get(scope)}, database {actual.get(scope)}"))
    return findings


def check_kostra(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    rules = json.loads(KOSTRA_PATH.read_text(encoding="utf-8"))["regler"]
    combinations = con.execute("""
        SELECT DISTINCT k.kontoklasse, k.kostra_art, f.funksjon_id
        FROM (SELECT konto_id, funksjon_id FROM FactERPRegnskap
              UNION SELECT konto_id, funksjon_id FROM FactFramsiktBudsjett) f
        JOIN DimKonto k USING (konto_id)""").fetchall()
    findings = set()
    for account_class, art, function in combinations:
        codes = {"art": art, "funksjon": function}
        for rule in rules:
            code = codes[rule["dimensjon"]]
            if rule["kontoklasse"] == account_class and code in rule["koder"]:
                findings.add(Finding(
                    rule["nivaa"] == "ugyldig", f"KOSTRA {rule['nivaa']}",
                    f"{rule['dimensjon']} {code} i kontoklasse {account_class} "
                    f"(veileder pkt. {rule['punkt']}, s. {rule['side']})"))
    return sorted(findings, key=lambda f: f.detail)


def check_depreciation(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    """Avskrivninger (art 590) skal motposteres på art 990, funksjon 860."""
    rows = con.execute("""
        SELECT r.periode // 100,
               COALESCE(SUM(r.beloep) FILTER (k.kostra_art = '590'), 0),
               COALESCE(SUM(r.beloep) FILTER (k.kostra_art = '990' AND r.funksjon_id = '860'), 0)
        FROM FactERPRegnskap r JOIN DimKonto k USING (konto_id)
        WHERE k.kontoklasse = 1 AND k.kostra_art IN ('590', '990')
        GROUP BY 1 ORDER BY 1""").fetchall()
    return [Finding(True, "avskrivninger", f"{year}: art 590 = {cost}, motpost 990/860 = {offset}")
            for year, cost, offset in rows if cost + offset != 0]


LONN_REGLER = {
    "tilsettingsprosent utenfor 0-100": "tilsettingsprosent <= 0 OR tilsettingsprosent > 100",
    "lønnsprosent utenfor 0-tilsettingsprosent": "lonnsprosent < 0 OR lonnsprosent > tilsettingsprosent",
    "ukjent pensjonsordning (KLP/SPK)": "pensjonsordning NOT IN ('KLP', 'SPK')",
    "til_dato før fra_dato": "til_dato < fra_dato",
    "opprykk_dato og opprykk_aarslonn må fylles sammen": "(opprykk_dato IS NULL) <> (opprykk_aarslonn IS NULL)",
}


def check_salary(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    """Stillinger og satser for lønnsbudsjettet. Viser stilling-ID, ikke lønn."""
    findings = []
    for rule, condition in LONN_REGLER.items():
        ids = [r[0] for r in con.execute(
            f"SELECT aaret || '/' || stilling_id FROM LonnStilling WHERE {condition} ORDER BY 1").fetchall()]
        if ids:
            findings.append(Finding(True, "lønn", f"{rule}: {', '.join(ids[:10])}"
                                    + (f" (+{len(ids) - 10})" if len(ids) > 10 else "")))
    findings += [Finding(True, "lønn", f"{year}: stillinger uten lønnsparametre ({n})")
                 for year, n in con.execute(
                     "SELECT aaret, COUNT(*) FROM LonnStilling ANTI JOIN LonnParameter USING (aaret) "
                     "GROUP BY 1 ORDER BY 1").fetchall()]
    findings += [Finding(True, "lønn", f"{year}: {column} = {konto} finnes ikke i DimKonto")
                 for year, column, konto in con.execute("""
                     SELECT aaret, kolonne, konto_id FROM (
                         UNPIVOT LonnParameter ON konto_lonn, konto_pensjon, konto_aga
                         INTO NAME kolonne VALUE konto_id)
                     ANTI JOIN DimKonto USING (konto_id) ORDER BY ALL""").fetchall()]
    return findings


CHECKS = (check_has_data, check_unknown_keys, check_missing_segments, check_budget_versions,
          check_reconciliation, check_kostra, check_depreciation, check_salary)


def run_checks(con: duckdb.DuckDBPyConnection) -> list[Finding]:
    return [finding for check in CHECKS for finding in check(con)]


def report(findings: list[Finding]) -> int:
    for finding in findings:
        logger.log(logging.ERROR if finding.is_error else logging.WARNING,
                   "%s: %s", finding.check, finding.detail)
    errors = sum(f.is_error for f in findings)
    logger.info("Kontroll ferdig: %d feil, %d advarsler", errors, len(findings) - errors)
    return 1 if errors else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-path", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        with duckdb.connect(str(args.db_path), read_only=True) as con:
            return report(run_checks(con))
    except (duckdb.Error, OSError) as exc:
        logger.error("Kontrollen kunne ikke kjøres: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
