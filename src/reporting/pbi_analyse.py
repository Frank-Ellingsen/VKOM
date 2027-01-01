"""Skriver årsaksanalyse, prognose og lagrede AI-utkast som CSV-filer til Power BI-rapporten.

Kjør på nytt når regnskapet er oppdatert, og oppdater deretter rapporten i Power BI. Tallene kommer fra faste
regler. Forslagene fra språkmodellen ligger i en egen fil som ingen DAX-mål bruker, og modellen kalles aldri her.
"""

import argparse
import csv
import logging
import sys
from calendar import monthrange
from datetime import date
from pathlib import Path

from src.okonomi.arsak import celler
from src.okonomi.config import load_llm
from src.okonomi.prognose import prognose
from src.okonomi.rapport import DataFeil, Okonomidata
from src.okonomi.utkast import UtkastFeil, les_utkast

logger = logging.getLogger(__name__)

SAMLET = "samlet"
HODER = {
    "arsak.csv": ["Ansvar", "Funksjon", "Konto", "Dato", "Arsbudsjett", "Avvik", "Niva", "Periodisering", "Felles", "Eget"],
    "prognose.csv": ["Enhet", "Dato", "Avvik", "Nedre", "Ovre"],
    "metoder.csv": ["Enhet", "Nr", "Metode", "Arsavvik", "Feil"],
    "ai_forslag.csv": ["Ansvar", "Enhet", "Nr", "Horisont", "Tiltak", "Beskrivelse", "Risiko", "Belop", "Status",
                       "Organ", "Hjemler", "Merknader", "Modell", "Laget"],
}


def _maanedsslutt(aar: int, maaned: int) -> str:
    return date(aar, maaned, monthrange(aar, maaned)[1]).isoformat()


def _arsak(d: Okonomidata) -> list[list]:
    dato = _maanedsslutt(d.aar, d.siste_maaned)
    return [[c["ansvar"], c["funksjon"], c["konto"], dato, c["arsbudsjett"], c["avvik"], c["niva"],
             c["periodisering"], c["felles"], c["eget"]] for c in celler(d)]


def _prognoser(d: Okonomidata) -> tuple[list[list], list[list]]:
    """Intervallet for alle enheter samlet er ikke summen av intervallene per enhet, og beregnes derfor for seg."""
    kurver, metoder = [], []
    for enhet in [None, *(e["kode"] for e in d.enheter())]:
        p, kode = prognose(d, enhet), enhet or SAMLET
        kurver += [[kode, _maanedsslutt(d.aar, k["maaned"]), k["avvik"], k["nedre"], k["ovre"]] for k in p["kurve"]]
        metoder += [[kode, nr, m["navn"], m["arsavvik"], m["feil"]] for nr, m in enumerate(p["metoder"], 1)]
    return kurver, metoder


def _hjemmel(h: dict) -> str:
    return f"{h['dokument']} {h['sted']}" + (
        f", side {h['side']}"
        if h["bekreftet"] and h["side"]
        else " (ikke bekreftet)"
    )


def _ai_forslag(d: Okonomidata, mappe: Path | None = None) -> list[list]:
    """Gyldige utkast per enhet. Samleutkastet er utelatt, fordi beløpene der overlapper med enhetenes."""
    rader = []
    for e in d.enheter():
        funnet = False
        for modell in load_llm()["leverandorer"]:
            try:
                u = les_utkast(d, e["kode"], d.siste_maaned, modell, mappe)
            except UtkastFeil as exc:
                logger.debug("%s %s: %s", e["kode"], modell, exc)
                continue
            funnet = True
            aktive = [a for a in u["resultat"]["tiltak"] if a["kontroll"]["status"] != "stanset"]
            for nr, a in enumerate(aktive, 1):
                k = a["kontroll"]
                rader.append([e["kode"], f"{e['kode']} - {e['navn']}", nr,
                              "Kort sikt" if a["horisont"] == "kort" else "Lang sikt", a["tittel"], a["tekst"], a["risiko"],
                              a["belop"], k["etikett"], k["organ"], "; ".join(_hjemmel(h) for h in k["hjemler"]),
                              " ".join([*a["merknader"], *k["begrunnelse"]]), u["resultat"]["modell"], u["laget"][:10]])
        if not funnet:
            logger.warning("%s: ikke noe gyldig AI-utkast", e["kode"])
    return rader


def _skriv(fil: Path, hode: list[str], rader: list[list]) -> None:
    """Skriver til en kladd først, slik at Power BI aldri leser en halv fil. Linjeskift i tekst fjernes."""
    kladd = fil.with_suffix(".tmp")
    with kladd.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(hode)
        w.writerows([" ".join(v.split()) if isinstance(v, str) else v for v in rad] for rad in rader)
    kladd.replace(fil)


def eksporter(d: Okonomidata, ut: Path | None = None, utkast: Path | None = None) -> dict[str, int]:
    """Skriver filene og gir antall rader per fil. Standardmappen er analyse/ ved siden av fact/ og dim/."""
    ut = ut or d.mappe / "analyse"
    kurver, metoder = _prognoser(d)
    innhold = dict(zip(HODER, (_arsak(d), kurver, metoder, _ai_forslag(d, utkast))))
    ut.mkdir(parents=True, exist_ok=True)
    for navn, rader in innhold.items():
        _skriv(ut / navn, HODER[navn], rader)
    return {navn: len(rader) for navn, rader in innhold.items()}


def main() -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        d = Okonomidata()
        for navn, antall in eksporter(d).items():
            logger.info("%s: %d rader", d.mappe / "analyse" / navn, antall)
    except (DataFeil, OSError) as exc:
        logger.error("Filene til Power BI kunne ikke lages: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
