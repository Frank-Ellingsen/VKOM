"""Lager syntetiske CSV-uttrekk. Alle beløp, enheter og bilag er oppdiktet.

Dataene inneholder bevisst tilfellene som gir feil i naive avviksberegninger:
flere bilag per budsjettlinje, kostnad uten budsjett, to budsjettversjoner,
reversering og bilag bokført etter periodeslutt.
"""

import argparse
import csv
import logging
import random
import sys
from collections.abc import Iterable
from datetime import date
from pathlib import Path

logger = logging.getLogger(__name__)

KONTO = [
    ("101000", "Fastlønn", "Lønnsutgifter"),
    ("102000", "Lønn til vikarer", "Lønnsutgifter"),
    ("104000", "Overtidslønn", "Lønnsutgifter"),
    ("109000", "Pensjon", "Sosiale utgifter"),
    ("109900", "Arbeidsgiveravgift", "Sosiale utgifter"),
    ("112000", "Forbruksmateriell", "Kjøp av varer/tjenester"),
    ("118000", "Strøm", "Kjøp av varer/tjenester"),
    ("142900", "Mva. med rett til kompensasjon", "Overføringsutgifter"),
    ("159000", "Avskrivninger", "Avskrivninger"),
    ("160000", "Brukerbetalinger", "Salgsinntekter"),
    ("171000", "Sykelønnsrefusjon", "Refusjoner"),
    ("172900", "Kompensasjon for mva.", "Refusjoner"),
    ("199000", "Motpost avskrivninger", "Avskrivninger"),
    ("023000", "Vedlikehold, påkostning og nybygg", "Investeringsutgifter"),
    ("210000", "Motkonto bank (syntetisk)", "Balanse"),
]
ANSVAR = [
    ("1200", "Sentraladministrasjon (syntetisk)", "Administrasjon"),
    ("2100", "Barnehage A (syntetisk)", "Oppvekst"),
    ("2220", "Skole A (syntetisk)", "Oppvekst"),
    ("3100", "Omsorgssenter A (syntetisk)", "Helse og omsorg"),
    ("4100", "Kommunale bygg (syntetisk)", "Teknisk"),
]
FUNKSJON = [
    ("120", "Administrasjon", "Administrasjon"),
    ("201", "Barnehage", "Oppvekst"),
    ("202", "Grunnskole", "Oppvekst"),
    ("215", "Skolefritidstilbud", "Oppvekst"),
    ("222", "Skolelokaler", "Oppvekst"),
    ("253", "Helse- og omsorgstjenester i institusjon", "Helse og omsorg"),
    ("860", "Motpost avskrivninger", "Finans"),
]
# (ansvar, funksjon, konto, årsbudsjett i kroner, forventet forbruk i forhold til budsjett)
BUDSJETT = [
    ("1200", "120", "101000", 18_000_000, 0.99),
    ("1200", "120", "112000", 1_200_000, 0.95),
    ("2100", "201", "101000", 9_600_000, 1.00),
    ("2100", "201", "102000", 480_000, 1.20),
    ("2100", "201", "160000", -1_800_000, 0.96),
    ("2220", "202", "101000", 42_000_000, 1.01),
    ("2220", "202", "102000", 1_500_000, 1.45),
    ("2220", "202", "104000", 300_000, 1.30),
    ("2220", "202", "109000", 5_400_000, 1.01),
    ("2220", "202", "109900", 6_900_000, 1.01),
    ("2220", "202", "112000", 2_100_000, 0.97),
    ("2220", "202", "171000", -900_000, 1.35),
    ("3100", "253", "101000", 36_000_000, 1.00),
    ("3100", "253", "104000", 900_000, 1.60),
    ("3100", "253", "160000", -6_000_000, 1.02),
    ("4100", "222", "118000", 3_600_000, 1.10),
    ("2100", "201", "109000", 1_400_000, 1.00),
    ("2100", "201", "109900", 1_560_000, 1.00),
]
AVSKRIVNING_PER_MAANED = 250_000


class Ledger:
    """Samler bilag i øre. Hvert bilag får en motpost i balansen og summerer til null."""

    def __init__(self) -> None:
        self.rows: list[list[object]] = []
        self._next = 1

    def post(self, periode: int, dato: date, ore: int, konto: str, ansvar: str, funksjon: str,
             tekst: str, prosjekt: str = "", mva: str = "0") -> None:
        bilag = f"{periode // 100}-{self._next:06d}"
        self._next += 1
        self.rows.append([bilag, 1, dato.isoformat(), periode, konto, ansvar, funksjon,
                          prosjekt, "100", kroner(ore), mva, tekst])
        self.rows.append([bilag, 2, dato.isoformat(), periode, "210000", "", "", "", "",
                          kroner(-ore), "", "Motpost"])


def kroner(ore: int) -> str:
    sign = "-" if ore < 0 else ""
    return f"{sign}{abs(ore) // 100},{abs(ore) % 100:02d}"


def split(total: int, parts: int) -> list[int]:
    share = int(total / parts)
    return [share] * (parts - 1) + [total - share * (parts - 1)]


def write_csv(path: Path, header: str, rows: Iterable[Iterable[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(header.split())
        writer.writerows(rows)
    logger.info("Skrev %s", path)


def build_ledger(year: int, months: int, rng: random.Random) -> Ledger:
    ledger = Ledger()
    for month in range(1, months + 1):
        periode = year * 100 + month
        for ansvar, funksjon, konto, annual, factor in BUDSJETT:
            total = round(annual * 100 / 12 * factor * rng.uniform(0.96, 1.04))
            for ore in split(total, rng.randint(2, 5)):
                ledger.post(periode, date(year, month, rng.randint(1, 28)), ore,
                            konto, ansvar, funksjon, "Syntetisk bilag")
        last = date(year, month, 28)
        depreciation = AVSKRIVNING_PER_MAANED * 100
        ledger.post(periode, last, depreciation, "159000", "4100", "222", "Avskrivning")
        ledger.post(periode, last, -depreciation, "199000", "4100", "860", "Motpost avskrivning")
        ledger.post(periode, last, 50_000_000, "023000", "4100", "222", "Byggearbeid", "500123")
        # Mva. er ikke budsjettert: kostnad og kompensasjon uten budsjettlinje.
        ledger.post(periode, last, 2_500_000, "142900", "2220", "202", "Mva.", mva="K1")
        ledger.post(periode, last, -2_500_000, "172900", "2220", "202", "Mva.-kompensasjon")
    first = year * 100 + 1
    # Kostnad uten budsjettlinje.
    ledger.post(first, date(year, 1, 15), 8_750_000, "112000", "4100", "222", "Ubudsjettert innkjøp")
    # Feilføring som reverseres med eget bilag.
    ledger.post(first, date(year, 1, 20), 1_234_567, "112000", "1200", "120", "Feilført faktura")
    ledger.post(first, date(year, 1, 25), -1_234_567, "112000", "1200", "120", "Reversering")
    # Tilhører januar, men er bokført i februar.
    ledger.post(first, date(year, 2, 5), 6_400_000, "118000", "4100", "222", "Strøm januar, sen faktura")
    return ledger


def build_budget(year: int) -> list[list[object]]:
    lines = [(a, f, k, annual, "") for a, f, k, annual, _ in BUDSJETT]
    lines += [("4100", "222", "159000", AVSKRIVNING_PER_MAANED * 12, ""),
              ("4100", "860", "199000", -AVSKRIVNING_PER_MAANED * 12, ""),
              ("4100", "222", "023000", 6_000_000, "500123")]
    rows: list[list[object]] = []
    for version, percent in ((f"Vedtatt_HOEP_{year}", 97), (f"Revidert_{year}", 100)):
        for ansvar, funksjon, konto, annual, prosjekt in lines:
            for month, ore in enumerate(split(annual * percent, 12), start=1):
                rows.append([f"{version}-{len(rows) + 1:05d}", year, month, version, konto,
                             ansvar, funksjon, prosjekt, "100", kroner(ore), ""])
    return rows


def build_gat(year: int, months: int, rng: random.Random) -> list[list[object]]:
    rows: list[list[object]] = []
    for month in range(1, months + 1):
        for ansvar, *_ in ANSVAR:
            rows.append([f"{year}{month:02d}-{ansvar}", year, month, ansvar,
                         kroner(rng.randint(300_000, 1_200_000)), kroner(rng.randint(2_000, 40_000)),
                         kroner(rng.randint(350, 1_100)), kroner(rng.randint(2_000_000, 20_000_000))])
    return rows


STILLING_HEADER = ("stilling_id aaret ansvar_id funksjon_id stillingskode tilsettingsprosent "
                   "lonnsprosent aarslonn opprykk_dato opprykk_aarslonn pensjonsordning "
                   "fra_dato til_dato er_vakant")
# Satsene er oppdiktet. Ekte satser: lønnsvekst fra statsbudsjettet, pensjon fra KLP/SPK,
# arbeidsgiveravgift etter kommunens sone.
LONN_PARAMETRE = ("12,00", "14,10", "16,00", "14,00", "101000", "109000", "109900")
# Grunnlønn før feriepenger og lønnsvekst, omtrent tilpasset budsjettet på konto 101000.
LONN_MAAL = {("2220", "202"): 36_500_000, ("2100", "201"): 8_350_000}


def build_positions(year: int, rng: random.Random) -> list[list[object]]:
    """Stillinger uten navn. Inneholder typetilfellene beregningen må håndtere."""
    rows: list[list[object]] = []
    start = date(year, 1, 1).isoformat()

    def add(ansvar: str, funksjon: str, kode: str, lonn: int, ordning: str, tils: str = "100,00",
            lonnspst: str = "100,00", fra: str = start, til: str = "", opprykk: str = "",
            opprykk_lonn: str = "", vakant: bool = False) -> int:
        rows.append([f"S{len(rows) + 1:04d}", year, ansvar, funksjon, kode, tils, lonnspst,
                     f"{lonn},00", opprykk, opprykk_lonn, ordning, fra, til, str(vakant).lower()])
        return round(lonn * float(lonnspst.replace(",", ".")) / 100)

    # Skole: ledelse, typetilfeller, assistenter med 11 % trekk, og lærere opp til målet.
    base = add("2220", "202", "rektor", 900_000, "SPK") + add("2220", "202", "inspektør", 820_000, "SPK")
    base += add("2220", "202", "lærer", 640_000, "SPK", opprykk=date(year, 3, 1).isoformat(),
                opprykk_lonn="665000,00")
    base += add("2220", "202", "lærer", 700_000, "SPK", til=date(year, 6, 30).isoformat())
    base += add("2220", "202", "lærer", 610_000, "SPK", fra=date(year, 8, 15).isoformat())
    base += add("2220", "202", "lærer", 650_000, "SPK", vakant=True)
    base += add("2220", "202", "assistent", 480_000, "KLP", tils="64,00", lonnspst="56,96")
    for _ in range(7):
        base += add("2220", "202", "assistent", rng.randint(460, 510) * 1000, "KLP", lonnspst="89,00")
    while base < LONN_MAAL[("2220", "202")]:
        base += add("2220", "202", "lærer", rng.randint(620, 760) * 1000, "SPK")
    # SFO: færre enn fem stillinger, skal skjules i delbare summer.
    for _ in range(3):
        add("2220", "215", "assistent", rng.randint(460, 500) * 1000, "KLP", tils="60,00", lonnspst="53,40")
    # Barnehage.
    base = add("2100", "201", "styrer", 760_000, "KLP")
    while base < LONN_MAAL[("2100", "201")]:
        kode, low, high = rng.choice([("barnehagelærer", 560, 650), ("fagarbeider", 500, 560),
                                      ("assistent", 450, 500)])
        base += add("2100", "201", kode, rng.randint(low, high) * 1000, "KLP")
    return rows


def generate(year: int, out: Path, months: int = 12, seed: int = 42) -> None:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "dim_konto.csv", "konto_id kontonavn art_gruppe", KONTO)
    write_csv(out / "dim_ansvar.csv", "ansvar_id ansvarnavn sektor", ANSVAR)
    write_csv(out / "dim_funksjon.csv", "funksjon_id funksjonsnavn tjenesteomraade selvkost_relevant",
              [(*row, "false") for row in FUNKSJON])
    write_csv(out / "dim_prosjekt.csv", "prosjekt_id prosjektnavn", [("500123", "Skoleutbygging (syntetisk)")])
    write_csv(out / "dim_aktivitet.csv", "aktivitet_id aktivitetsnavn", [("100", "Ordinær drift")])
    write_csv(out / "dim_budsjettversjon.csv", "aaret budsjett_versjon er_gjeldende",
              [(year, f"Vedtatt_HOEP_{year}", "false"), (year, f"Revidert_{year}", "true")])
    write_csv(out / f"erp_hovedbok_transaksjoner_{year}.csv",
              "bilag_id bilag_linje bokfoert_dato periode konto_id ansvar_id funksjon_id "
              "prosjekt_id aktivitet_id beloep mva_kode beskrivelse",
              build_ledger(year, months, rng).rows)
    write_csv(out / f"framsikt_detaljbudsjett_{year}.csv",
              "budsjett_id aaret maaned budsjett_versjon konto_id ansvar_id funksjon_id "
              "prosjekt_id aktivitet_id beloep_budsjett beloep_prognose",
              build_budget(year))
    write_csv(out / f"visma_gat_{year}.csv",
              "gat_record_id aaret maaned ansvar_id arbeidede_timer overtid_timer "
              "sykefravaer_prosent vikarkostnad_beregnet",
              build_gat(year, months, rng))
    write_csv(out / f"lonn_stillinger_{year}.csv", STILLING_HEADER,
              build_positions(year, random.Random(seed + 1)))
    write_csv(out / f"lonn_parametre_{year}.csv",
              "aaret lonnsvekst_prosent lonnsvekst_fra_maaned feriepenger_prosent aga_prosent "
              "pensjon_klp_prosent pensjon_spk_prosent konto_lonn konto_pensjon konto_aga",
              [(year, "4,00", 5, *LONN_PARAMETRE)])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--months", type=int, choices=range(1, 13), default=12,
                        help="antall måneder med regnskap (budsjettet dekker alltid hele året)")
    parser.add_argument("--out", type=Path, default=Path("data/raw"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--force", action="store_true", help="overskriv eksisterende CSV-filer")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    # Ekte uttrekk legges i samme mappe med samme filnavn, og må ikke overskrives.
    if not args.force and any(args.out.glob("*.csv")):
        logger.error("%s inneholder allerede CSV-filer. Bruk --force for å overskrive.", args.out)
        return 1
    try:
        generate(args.year, args.out, args.months, args.seed)
    except OSError as exc:
        logger.error("Kunne ikke skrive filene: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
