"""Lager syntetiske CSV-filer for Power BI og økonomimodulen. Alle enheter og beløp er oppdiktet.

Kjør: python -m src.database.generate_pbi   (skriver til data/syntetisk/PBI)

Filene har samme navn og kolonner som i data/raw/PBI. Skriptet overskriver aldri: finnes det CSV-filer i mappen,
stopper det. Året er fast, fordi faktafilen har 2026 i kolonnenavnene.

Budsjettet er periodisert etter sesong. Med flat tolvdel blir juni et kunstig merforbruk.
"""

import argparse
import csv
import logging
import random
import sys
from calendar import monthrange
from collections.abc import Iterable
from datetime import date, timedelta
from itertools import accumulate
from pathlib import Path

logger = logging.getLogger(__name__)

AAR = 2026
STANDARD_UT = Path("data/syntetisk/PBI")
MAANEDER = ("januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
            "november", "desember")
UKEDAGER = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
OMRADE = ("9", "Oppvekst (syntetisk)")

# Kode, navn, type, forbruk i forhold til budsjett, brutto årsbudsjett per funksjon.
# Kodene starter på 9, så de ikke kan forveksles med kodene i et ekte uttrekk.
ENHETER = (
    ("90110", "Furulia skole og SFO", "school", 1.030, {"202": 21_000_000, "215": 3_000_000}),
    ("90210", "Bjørkeli skole og SFO", "school", 0.975, {"202": 26_000_000, "215": 3_600_000}),
    ("90310", "Granstua ungdomsskole", "school", 1.040, {"202": 33_000_000}),
    ("90410", "Solbakken oppvekstsenter", "oppvekst", 1.015, {"201": 6_000_000, "202": 12_000_000, "215": 1_500_000}),
    ("90510", "Lyngmo barnehage", "kindergarten", 1.045, {"201": 7_200_000}),
    ("90610", "Tiurstien barnehage", "kindergarten", 0.970, {"201": 6_400_000}),
    ("90710", "Rognli voksenopplæring", "adult", 1.010, {"213": 7_500_000}),
    ("90810", "Enhet for familiestøtte", "family", 1.050, {"244": 9_000_000}),
)

# KOSTRA-funksjon: navn og kort beskrivelse.
FUNKSJONER = {
    "201": ("Barnehage", "Drift av kommunale barnehager"),
    "202": ("Grunnskole", "Undervisning i grunnskolen"),
    "213": ("Voksenopplæring", "Opplæring for voksne"),
    "215": ("Skolefritidstilbud", "SFO før og etter skoletid"),
    "244": ("Barnevernstjeneste", "Barnevernstjeneste og familiestøtte"),
}

LONN = ("1", "Lønn og sosiale utgifter")
KJOP = ("2", "Kjøp av varer og tjenester")
SALG = ("6", "Salgs- og leieinntekter")
REFUSJON = ("7", "Refusjoner")

# Vekt per måned, januar til desember.
FLAT = (1,) * 12
LONNSPROFIL = (100, 100, 100, 100, 100, 110, 85, 100, 100, 100, 100, 105)
STROMPROFIL = (15, 14, 12, 8, 6, 4, 3, 4, 6, 8, 10, 10)
BETALINGSPROFIL = (1, 1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1)  # juli er betalingsfri

# Konto: navn, artsnavn, hovedgruppe, hovedkategori, andel av brutto budsjett, forbruk i forhold til budsjett, profil.
# Inntekter har negativt beløp.
KONTOER = {
    "101000": ("Fastlønn", "Fastlønn", ("10", "Lønnsutgifter"), LONN, 0.640, 1.00, LONNSPROFIL),
    "102000": ("Vikar ved sykefravær", "Lønn til vikarer", ("10", "Lønnsutgifter"), LONN, 0.045, 1.22, LONNSPROFIL),
    "103000": ("Ekstrahjelp", "Lønn til ekstrahjelp", ("10", "Lønnsutgifter"), LONN, 0.015, 1.10, LONNSPROFIL),
    "104000": ("Overtidslønn", "Overtidslønn", ("10", "Lønnsutgifter"), LONN, 0.008, 1.30, LONNSPROFIL),
    "109000": ("Pensjon", "Pensjonsinnskudd", ("11", "Sosiale utgifter"), LONN, 0.095, 1.00, LONNSPROFIL),
    "109999": ("Arbeidsgiveravgift", "Arbeidsgiveravgift", ("11", "Sosiale utgifter"), LONN, 0.112, 1.01, LONNSPROFIL),
    "110500": ("Undervisningsmateriell", "Undervisningsmateriell", ("20", "Forbruksmateriell og kontorutgifter"), KJOP,
               0.025, 0.97, FLAT),
    "112090": ("Annet forbruksmateriell", "Annet forbruksmateriell, varer og tjenester",
               ("20", "Forbruksmateriell og kontorutgifter"), KJOP, 0.020, 1.03, FLAT),
    "118000": ("Strøm", "Strøm", ("21", "Reise, leie, strøm og avgifter"), KJOP, 0.022, 1.06, STROMPROFIL),
    "120000": ("Inventar og utstyr", "Kjøp og finansiell leie av driftsmidler",
               ("22", "Driftsmidler, inventar og vedlikehold"), KJOP, 0.018, 0.95, FLAT),
    "160000": ("Foreldrebetaling", "Brukerbetalinger", ("60", "Salgs- og leieinntekter"), SALG, -0.120, 0.98,
               BETALINGSPROFIL),
    "171000": ("Refusjon sykepenger", "Sykelønnsrefusjon", ("71", "Sykelønnsrefusjoner"), REFUSJON, -0.025, 1.20, FLAT),
}
BETALING_FUNKSJONER = ("201", "215")

# Skole, hovedtrinn, elevtimer, timer til tilrettelagt opplæring og særskilt norsk, ordinære lærertimer (som i GSI).
# Furulia har lite å gå på, slik at et kutt i stillinger bryter lærernormen. De andre har rom.
LAERERTIMER = (
    ("90110", "1-4", 116_000, 3_900, 2_000, 7_500),
    ("90110", "5-7", 100_000, 3_300, 1_500, 5_000),
    ("90210", "1-4", 128_000, 4_200, 1_800, 9_600),
    ("90210", "5-7", 120_000, 4_000, 1_200, 7_400),
    ("90310", "8-10", 296_000, 7_500, 2_500, 16_800),
    ("90410", "1-4", 52_000, 1_500, 500, 4_400),
    ("90410", "5-7", 48_000, 1_600, 400, 3_300),
)
LAERERTIMER_HODE = ["Ansvar", "Hovedtrinn", "Elevtimer", "Timer_tilrettelagt", "Timer_saerskilt_norsk", "Laerertimer"]

ANSVAR_HODE = ("Ansvar_Kode Enhet_Navn Ansvar_Navn Omrade_Kode Omrade_Navn Omrade_Kode_Navn Ansvar_Kode_Navn "
               "Enhet_Type Er_Aktiv").split()
FUNKSJON_HODE = ("KOSTRA_Funksjon_ID KOSTRA_Funksjon_Navn Funksjon_Kode_Navn KOSTRA_Funksjonsgruppe_Kode "
                 "KOSTRA_Funksjonsgruppe_Navn Funksjonsgruppe_Kode_Navn Tjenesteomrade_Kode Tjenesteomrade_Navn "
                 "Tjenesteomrade_Kode_Navn Hovedfunksjon_Kode Hovedfunksjon_Navn Hovedfunksjon_Kode_Navn "
                 "Regnskapsregel_Beskrivelse").split()
KONTO_HODE = ("Kontokode_6Siffer Kontonavn Konto_Kode_Navn KOSTRA_Art_4Siffer KOSTRA_Art_Navn KOSTRA_Art_4Siffer_Navn "
              "KOSTRA_Art_3Siffer Hovedgruppe_Kode Hovedgruppe_Navn Hovedgruppe_Kode_Navn Hovedkategori_Kode "
              "Hovedkategori_Navn Hovedkategori_Kode_Navn Kontoklasse_ID Kontoklasse_Navn Kontoklasse_Kode_Navn "
              "Regnskapsregel_Beskrivelse Er_Aktiv").split()
DATO_HODE = ("Dato DatoNokkel Aar Kvartal Maned Maned_Navn PeriodeNokkel Aar_Maned Uke Ukedag Ukedag_Navn Er_Helg "
             "Maanedsslutt").split()
FAKTA_HODE = ["Ansvar", "Funksjon", "Prosjekt", "Aktivitet", "Konto", "Periodisert_Budsjett", "Budsjett_HIA",
              "Arsbudsjett", "Dato", f"Rev.bud. hiå. {AAR}", f"Regnskap hiå. {AAR}", "Avvik hiå.", "Forbruks % hiå.",
              f"Rev.bud. {AAR} Avvik i kr (Budsjett - Regnskap)", "Regnskap_tilgjengelig_tom", "Regnskap_HIA_Status",
              "SnapshotDato"]


def med_navn(kode: str, navn: str) -> tuple[str, str, str]:
    return kode, navn, f"{kode} - {navn}"


def maanedsslutt(maaned: int) -> date:
    return date(AAR, maaned, monthrange(AAR, maaned)[1])


def fordel(aarsbelop: int, profil: tuple[int, ...]) -> list[int]:
    """Hele kroner per måned etter profilen. Summen er alltid lik årsbeløpet."""
    akkumulert = [round(aarsbelop * a / sum(profil)) for a in accumulate(profil)]
    return [naa - forrige for naa, forrige in zip(akkumulert, [0, *akkumulert])]


def ansvar_rader() -> list[list[object]]:
    return [[kode, navn, f"{kode} - {navn}", *med_navn(*OMRADE), f"{kode} - {navn}", type_, True]
            for kode, navn, type_, _, _ in ENHETER]


def funksjon_rader() -> list[list[object]]:
    return [[*med_navn(kode, navn), *med_navn(f"{kode}0", navn), *med_navn("20", "Oppvekst"),
             *med_navn("HF2", "Oppvekst, helse og omsorg"), beskrivelse]
            for kode, (navn, beskrivelse) in FUNKSJONER.items()]


def konto_rader() -> list[list[object]]:
    return [[*med_navn(kode, navn), *med_navn(kode[:4], art), kode[1:4], *med_navn(*gruppe), *med_navn(*kategori),
             *med_navn("1", "Drift"), "Syntetisk konto", True]
            for kode, (navn, art, gruppe, kategori, *_) in KONTOER.items()]


def dato_rader() -> list[list[object]]:
    rader = []
    dag = date(AAR, 1, 1)
    while dag.year == AAR:
        ukedag = dag.isoweekday()
        rader.append([dag.isoformat(), f"{dag:%Y%m%d}", AAR, f"K{(dag.month + 2) // 3}", dag.month,
                      MAANEDER[dag.month - 1], f"{dag:%Y%m}", f"{dag:%Y-%m}", dag.isocalendar().week, ukedag,
                      UKEDAGER[ukedag - 1], ukedag > 5, maanedsslutt(dag.month).isoformat()])
        dag += timedelta(days=1)
    return rader


def fakta_rader(siste_maaned: int, rng: random.Random) -> list[list[object]]:
    """Én rad per kontostreng og månedsslutt. Beløp hittil i år er akkumulert, årsbudsjettet gjentas hver måned."""
    lukket = maanedsslutt(siste_maaned)
    fast = [lukket.isoformat(), f"Komplett per {MAANEDER[siste_maaned - 1][:3]}", (lukket + timedelta(days=1)).isoformat()]
    rader: list[list[object]] = []
    for ansvar, _, _, enhetsfaktor, funksjoner in ENHETER:
        for funksjon, brutto in funksjoner.items():
            for konto, (_, _, _, _, andel, kontofaktor, profil) in KONTOER.items():
                if konto == "160000" and funksjon not in BETALING_FUNKSJONER:
                    continue
                aarsbudsjett = round(brutto * andel / 1000) * 1000
                # Enhetens forbruksnivå gjelder bare utgiftene.
                faktor = kontofaktor * (enhetsfaktor if aarsbudsjett > 0 else 1)
                budsjett_hia = regnskap_hia = 0
                for maaned, budsjett in enumerate(fordel(aarsbudsjett, profil), start=1):
                    budsjett_hia += budsjett
                    har_regnskap = maaned <= siste_maaned
                    if har_regnskap:
                        regnskap_hia += round(budsjett * faktor * rng.uniform(0.97, 1.03))
                    regnskap = regnskap_hia if har_regnskap else 0
                    # Kildens avvikskolonner er budsjett - regnskap, motsatt av rapportene. Rapportene leser dem ikke.
                    kildeavvik = budsjett_hia - regnskap if har_regnskap else 0
                    prosent = round(100 * regnskap / budsjett_hia, 1) if har_regnskap else 0.0
                    rader.append([ansvar, funksjon, 0, 0, konto, budsjett, budsjett_hia, aarsbudsjett,
                                  maanedsslutt(maaned).isoformat(), budsjett_hia, regnskap, kildeavvik, prosent,
                                  kildeavvik, fast[0], fast[1] if har_regnskap else "Ubehandlet", fast[2]])
    return rader


def skriv(sti: Path, hode: list[str], rader: Iterable[Iterable[object]]) -> None:
    sti.parent.mkdir(parents=True, exist_ok=True)
    # Modus x: en eksisterende fil gir feil, den blir aldri overskrevet.
    with sti.open("x", encoding="utf-8-sig", newline="") as fil:
        skriver = csv.writer(fil, delimiter=";")
        skriver.writerow(hode)
        skriver.writerows(rader)
    logger.info("Skrev %s", sti)


def generer(ut: Path, siste_maaned: int = 8, seed: int = 42) -> None:
    if any(ut.rglob("*.csv")):
        raise FileExistsError(f"{ut} inneholder allerede CSV-filer. Velg en annen mappe med --out.")
    skriv(ut / "dim/dim_ansvar.csv", ANSVAR_HODE, ansvar_rader())
    skriv(ut / "dim/dim_funksjon.csv", FUNKSJON_HODE, funksjon_rader())
    skriv(ut / "dim/dim_konto.csv", KONTO_HODE, konto_rader())
    skriv(ut / "dim/dim_prosjekt.csv", ["Prosjekt_Kode", "Prosjekt_Navn", "Kategori", "Er_Aktiv"],
          [["0000", "Ordinær drift", "Drift", True]])
    skriv(ut / "dim/Dim_Dato.csv", DATO_HODE, dato_rader())
    skriv(ut / "skole/laerertimer.csv", LAERERTIMER_HODE, LAERERTIMER)
    skriv(ut / "fact/fact_tbl.csv", FAKTA_HODE, fakta_rader(siste_maaned, random.Random(seed)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=STANDARD_UT)
    parser.add_argument("--maaned", type=int, choices=range(1, 13), default=8, help="siste måned med regnskap")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        generer(args.out, args.maaned, args.seed)
    except OSError as exc:
        logger.error("Kunne ikke lage filene: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
