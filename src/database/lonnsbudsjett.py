"""Lønnsbudsjett for skoler og barnehager: beregning, avvik, prognose og kontroll.

Beregningen ligger i lonn.sql. Denne modulen leser resultatet, skriver et utkast
til budsjettfil og flagger avvik. Den skriver ikke til Framsikt: utkastet importeres
manuelt av rådgiver etter kontroll.
"""

import argparse
import csv
import logging
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import duckdb
import yaml

logger = logging.getLogger(__name__)
CONFIG_PATH = Path(__file__).parents[2] / "config" / "lonnsbudsjett.yaml"


@dataclass(frozen=True)
class Ansvarslinje:
    ansvar_id: str
    beregnet_aar: Decimal  # konti som beregnes fra stillinger
    budsjett_beregnede: Decimal  # budsjett på de samme kontiene
    budsjett_aar: Decimal  # alle lønnskonti
    regnskap_hia: Decimal
    prognose: Decimal  # alle lønnskonti

    @property
    def budsjettavvik(self) -> Decimal:
        return self.beregnet_aar - self.budsjett_beregnede


@dataclass(frozen=True)
class Kontrollfunn:
    ansvar_id: str
    konto_id: str
    regnskap_hia: Decimal
    beregnet_hia: Decimal
    avvik_prosent: float | None  # None: ingen beregnet lønn å sammenligne med


def load_config(path: Path = CONFIG_PATH) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def per_ansvar(con: duckdb.DuckDBPyConnection, aar: int, maaned: int) -> list[Ansvarslinje]:
    rows = con.execute("""
        SELECT ansvar_id,
               COALESCE(SUM(beregnet_aar) FILTER (fra_stillinger), 0),
               COALESCE(SUM(budsjett_aar) FILTER (fra_stillinger), 0),
               SUM(budsjett_aar), SUM(regnskap_hia), SUM(prognose)
        FROM lonnsprognose(?, ?)
        GROUP BY ansvar_id ORDER BY ansvar_id""", [aar, maaned]).fetchall()
    return [Ansvarslinje(*row) for row in rows]


def kontroll(con: duckdb.DuckDBPyConnection, aar: int, maaned: int, terskel: float) -> list[Kontrollfunn]:
    """Regnskap mot beregnet hittil i år per ansvar og beregnet konto, over terskel.

    Store avvik tyder på manglende stillinger, feil lønn i stillingsfilen eller at
    pensjon/arbeidsgiveravgift føres på et annet ansvar.
    """
    rows = con.execute("""
        SELECT ansvar_id, konto_id, SUM(regnskap_hia), SUM(beregnet_hia),
               100 * (SUM(regnskap_hia) - SUM(beregnet_hia)) / NULLIF(SUM(beregnet_hia), 0)
        FROM lonnsprognose(?, ?)
        WHERE fra_stillinger
        GROUP BY ALL ORDER BY ALL""", [aar, maaned]).fetchall()
    funn = [Kontrollfunn(a, k, r, b, None if p is None else float(p)) for a, k, r, b, p in rows]
    return [f for f in funn if f.avvik_prosent is None or abs(f.avvik_prosent) > terskel]


def delbar(con: duckdb.DuckDBPyConnection, aar: int, minste_gruppe: int) -> list[tuple]:
    """Årssummer uten stilling-ID og uten små grupper. Det eneste som kan deles videre."""
    return con.execute("FROM lonnsbudsjett_delbar(?, ?) ORDER BY ansvar_id, funksjon_id NULLS LAST",
                       [aar, minste_gruppe]).fetchall()


def norsk(value: Decimal) -> str:
    """1234567.8 -> '1234567,80' (for CSV)."""
    return f"{value:.2f}".replace(".", ",")


def kr(value: Decimal | float) -> str:
    """Heltall kroner med mellomrom som tusenskille, for visning i terminal."""
    return f"{value:,.0f}".replace(",", " ")


def export_csv(con: duckdb.DuckDBPyConnection, aar: int, path: Path) -> int:
    """Utkast til budsjettlinjer per måned. Kolonnene som i Framsikt-uttrekket."""
    rows = con.execute("""
        SELECT aaret, maaned, konto_id, ansvar_id, funksjon_id, beregnet
        FROM v_lonnsbudsjett_maaned WHERE aaret = ? ORDER BY ALL""", [aar]).fetchall()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["aaret", "maaned", "konto_id", "ansvar_id", "funksjon_id", "beloep_budsjett"])
        writer.writerows([*row[:5], norsk(row[5])] for row in rows)
    logger.info("Skrev %d linjer til %s", len(rows), path)
    return len(rows)


def report(lines: list[Ansvarslinje], funn: list[Kontrollfunn], aar: int, maaned: int,
           terskel: float) -> None:
    print(f"\nLønnsbudsjett {aar}, regnskap til og med måned {maaned} (kroner)\n")
    row = "{:<8}{:>13}{:>13}{:>13}  |{:>13}{:>13}{:>13}{:>13}"
    print("Venstre: fastlønn, pensjon og arbeidsgiveravgift. Høyre: alle lønnskonti.\n")
    print(row.format("Ansvar", "Beregnet", "Budsjett", "Differanse",
                     "Budsjett", "Regnskap HIÅ", "Prognose", "Prog.avvik"))
    for line in lines:
        print(row.format(
            line.ansvar_id, kr(line.beregnet_aar), kr(line.budsjett_beregnede), kr(line.budsjettavvik),
            kr(line.budsjett_aar), kr(line.regnskap_hia), kr(line.prognose),
            kr(line.prognose - line.budsjett_aar)))
    print("\nAlle lønnskonti: art 010-099 og 710. Vikar, overtid og refusjoner framskrives lineært.")
    print("Positiv differanse/prognoseavvik = merforbruk.\n")
    for f in funn:
        if f.avvik_prosent is None:
            print(f"Kontroll {f.ansvar_id}/{f.konto_id}: regnskap {kr(f.regnskap_hia)}, ingen beregnet lønn hittil")
        else:
            print(f"Kontroll {f.ansvar_id}/{f.konto_id}: regnskap {kr(f.regnskap_hia)} avviker "
                  f"{f.avvik_prosent:+.1f} % fra beregnet {kr(f.beregnet_hia)} hittil i år")
    if funn:
        print(f"\n{len(funn)} avvik over {terskel:g} %. Sjekk stillingsfilen og konteringen før utkastet brukes.")
    else:
        print(f"Kontroll: regnskap hittil i år er innenfor {terskel:g} % av beregnet på alle ansvar og konti.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--aar", type=int, required=True)
    parser.add_argument("--maaned", type=int, choices=range(1, 13), required=True,
                        help="siste måned med regnskap")
    parser.add_argument("--db-path", type=Path, default=Path("data/duckdb/vennesla_okonomi.duckdb"))
    parser.add_argument("--csv", type=Path, help="skriv utkast til budsjettlinjer hit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        cfg = load_config()
        with duckdb.connect(str(args.db_path), read_only=True) as con:
            if not con.execute("SELECT COUNT(*) FROM LonnStilling WHERE aaret = ?", [args.aar]).fetchone()[0]:
                logger.error("Ingen stillinger for %d. Legg lonn_stillinger_%d.csv i data/raw og bygg på nytt.",
                             args.aar, args.aar)
                return 1
            terskel = float(cfg["kontroll_terskel_prosent"])
            funn = kontroll(con, args.aar, args.maaned, terskel)
            report(per_ansvar(con, args.aar, args.maaned), funn, args.aar, args.maaned, terskel)
            if args.csv:
                export_csv(con, args.aar, args.csv)
    except (duckdb.Error, OSError, yaml.YAMLError, KeyError) as exc:
        logger.error("Lønnsbudsjettet kunne ikke beregnes: %s", exc)
        return 1
    return 1 if funn else 0


if __name__ == "__main__":
    sys.exit(main())
