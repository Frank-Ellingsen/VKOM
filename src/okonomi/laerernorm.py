"""Lærernormen: gruppestørrelse per skole og hovedtrinn, og hvor mye et stillingskutt tåler.

Kjør: python -m src.okonomi.laerernorm   (exit-kode 1 når minst ett hovedtrinn bryter normen)

Reglene ligger i config/laerernorm.yaml. Timene kommer fra GSI via skole/laerertimer.csv i Power BI-mappen.
Filen er valgfri. Vurderingen er forsiktig: hele kuttet antas å tas fra ordinær undervisning.
"""

import argparse
import csv
import logging
import sys
from dataclasses import dataclass
from functools import lru_cache
from math import isfinite
from pathlib import Path

import yaml

from src.okonomi.config import ROOT
from src.okonomi.rapport import DataFeil, Okonomidata

logger = logging.getLogger(__name__)
KOLONNER = ("Ansvar", "Hovedtrinn", "Elevtimer", "Timer_tilrettelagt", "Timer_saerskilt_norsk", "Laerertimer")
STILLINGSTILTAK = ("vakanse", "bemanningsplan")


@lru_cache
def load_regler() -> dict:
    return yaml.safe_load((ROOT / "config" / "laerernorm.yaml").read_text(encoding="utf-8"))


def tall(verdi: float, desimaler: int = 1) -> str:
    return f"{verdi:.{desimaler}f}".replace(".", ",")


@dataclass(frozen=True)
class Skoletrinn:
    ansvar: str
    hovedtrinn: str
    elevtimer: float  # uten tilrettelagt opplæring og særskilt norsk
    laerertimer: float  # ordinær undervisning

    @property
    def maks(self) -> float:
        return load_regler()["hovedtrinn"][self.hovedtrinn]["maks_elever"]

    @property
    def gruppestorrelse(self) -> float:
        return self.elevtimer / self.laerertimer

    @property
    def margin_aarsverk(self) -> float:
        """Årsverk som kan tas ut av ordinær undervisning før normen brytes. Negativt når den allerede er brutt."""
        arsramme = load_regler()["hovedtrinn"][self.hovedtrinn]["arsramme"]
        return (self.laerertimer - self.elevtimer / self.maks) / arsramme

    @property
    def brudd(self) -> bool:
        return self.elevtimer > self.maks * self.laerertimer


class Laerernorm:
    def __init__(self, trinn: list[Skoletrinn]) -> None:
        self.trinn = trinn

    def vurder(self, tiltak: dict, enheter: list[dict]) -> tuple[list[str], bool]:
        """Én linje per berørt skole, og om normen er eller blir brutt. Bare kutt i faste stillinger vurderes."""
        if tiltak["type"] not in STILLINGSTILTAK:
            return [], False
        per_kode = {e["kode"]: e for e in enheter if e["skole"]}
        svar = [self._vurder_skole(per_kode[x["kode"]], tiltak["type"], x["andel"])
                for x in tiltak["enheter"] if x["kode"] in per_kode and x["andel"]]
        return [linje for linje, _ in svar], any(brudd for _, brudd in svar)

    def _vurder_skole(self, enhet: dict, type_: str, andel: float) -> tuple[str, bool]:
        regler = load_regler()
        start = f"{enhet['navn']}, lærernormen ({regler['hjemmel']}): "
        trinn = [t for t in self.trinn if t.ansvar == enhet["kode"]]
        if not trinn:
            return start + "ikke kontrollert, fordi lærertimer mangler for skolen.", False
        brutt = [t for t in trinn if t.brudd]
        if brutt:
            liste = ", ".join(f"{t.hovedtrinn}. trinn har {tall(t.gruppestorrelse)} elever per lærer (maks {t.maks})" for t in brutt)
            return start + f"allerede brutt før kuttet. {liste}.", True
        kutt = andel * enhet["base"][type_] * 12 / regler["fastlonn_per_aarsverk"]
        rom = sum(t.margin_aarsverk for t in trinn)
        trangest = min(trinn, key=lambda t: t.margin_aarsverk)
        tekst = f"kuttet tilsvarer {tall(kutt)} årsverk, og det er rom for {tall(rom)} årsverk"
        if kutt > rom:
            return start + tekst + ". Tas hele kuttet fra ordinær undervisning, bryter det lærernormen.", True
        if kutt > trangest.margin_aarsverk:
            return (start + tekst + f", men bare {tall(trangest.margin_aarsverk)} på {trangest.hovedtrinn}. trinn. "
                    "Kuttet må fordeles mellom trinnene."), False
        return start + tekst + ". Kuttet er innenfor normen.", False


def _timer(rad: dict, kolonne: str, sted: str) -> float:
    try:
        verdi = float((rad[kolonne] or "").replace(",", "."))
    except ValueError:
        verdi = float("nan")
    if not isfinite(verdi):
        raise DataFeil(f"{sted}: {kolonne} er ikke et tall")
    return verdi


def les_laerernorm(d: Okonomidata) -> Laerernorm | None:
    """Timene fra laerertimer.csv, eller None når filen ikke finnes. En ugyldig fil stopper med DataFeil."""
    regler = load_regler()
    fil = d.mappe / regler["fil"]
    if not fil.exists():
        return None
    try:
        with fil.open(encoding="utf-8-sig", newline="") as inn:
            leser = csv.DictReader(inn, delimiter=";")
            mangler = [k for k in KOLONNER if k not in (leser.fieldnames or [])]
            if mangler:
                raise DataFeil(f"{fil.name} mangler kolonnene {', '.join(mangler)}")
            rader = list(leser)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise DataFeil(f"Kunne ikke lese {fil}: {exc}") from exc
    kjente = {e["kode"] for e in d.enheter()}
    trinn: dict[tuple[str, str], Skoletrinn] = {}
    for nr, rad in enumerate(rader, start=2):
        sted, nokkel = f"{fil.name} linje {nr}", (rad["Ansvar"], rad["Hovedtrinn"])
        if nokkel[0] not in kjente:
            raise DataFeil(f"{sted}: ukjent ansvar {nokkel[0]}")
        if nokkel[1] not in regler["hovedtrinn"]:
            raise DataFeil(f"{sted}: hovedtrinn må være {', '.join(regler['hovedtrinn'])}")
        if nokkel in trinn:
            raise DataFeil(f"{sted}: samme skole og trinn står to ganger")
        elev, tilrettelagt, norsk, laerer = (_timer(rad, k, sted) for k in KOLONNER[2:])
        if laerer <= 0:
            raise DataFeil(f"{sted}: lærertimer må være over 0")
        if min(elev, tilrettelagt, norsk) < 0 or tilrettelagt + norsk > elev:
            raise DataFeil(f"{sted}: elevtimer må være minst like store som timene som trekkes fra, og ingen kan være negative")
        trinn[nokkel] = Skoletrinn(*nokkel, elev - tilrettelagt - norsk, laerer)
    return Laerernorm(list(trinn.values()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mappe", type=Path, help="mappe med Power BI-filene (standard: data_mappe i config/tiltak.yaml)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        d = Okonomidata(args.mappe)
        norm = les_laerernorm(d)
    except DataFeil as exc:
        logger.error("%s", exc)
        return 1
    if norm is None:
        logger.error("Finner ikke %s i %s", load_regler()["fil"], d.mappe)
        return 1
    navn = {e["kode"]: e["navn"] for e in d.enheter()}
    print(f"{'Skole':<32}{'Trinn':>6}{'Elever per lærer':>18}{'Maks':>6}{'Rom i årsverk':>15}  Status")
    for t in norm.trinn:
        print(f"{navn[t.ansvar]:<32}{t.hovedtrinn:>6}{tall(t.gruppestorrelse):>18}{t.maks:>6}{tall(t.margin_aarsverk):>15}  "
              f"{'Brudd' if t.brudd else 'Innenfor'}")
    return 1 if any(t.brudd for t in norm.trinn) else 0


if __name__ == "__main__":
    sys.exit(main())
