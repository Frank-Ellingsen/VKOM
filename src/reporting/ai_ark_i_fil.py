"""Setter arkene Prognoseanalyse og AI-anbefalinger inn i arbeidsbøker som finnes fra før. Kaller aldri en modell.

Start: python -m src.reporting.ai_ark_i_fil "Statusrapport HIÅ.xlsx" Excel --prognose --ai-utkast lokal
Prognosen er faste formler (src/okonomi/prognose.py). AI-utkastene står i et eget ark, og ingen av arkene bruker det andre.
Utkastene lages først med python -m src.agents.lag_utkast. Excel gjør innsettingen, fordi openpyxl ville fjernet slicere.
En fil endres bare når tallene i arket Data stemmer med kilden, og når alle andre ark er uendret etterpå. Originalen
kopieres til data/sikkerhetskopi/ først. Ark med samme navn blir erstattet, men ikke et AI-ark som noen har skrevet i.
"""

import argparse
import hashlib
import json
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
import warnings
import zipfile
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook

from src.okonomi.config import ROOT
from src.okonomi.rapport import DataFeil, Okonomidata
from src.okonomi.utkast import UtkastFeil, les_utkast
from src.reporting.ai_ark import ARK, HODERAD, ai_valg, legg_til_ai_ark
from src.reporting.budsjettrapport_excel import fjern_spor
from src.reporting.prognose_ark import PROGNOSEARK, er_lonnsbudsjett, legg_til_lonnsprognose, legg_til_prognose

logger = logging.getLogger(__name__)

SETT_INN = Path(__file__).with_name("ai_ark_i_fil.ps1")
NYE = (PROGNOSEARK, ARK)
VURDERING = ("Beslutning", "Vurdert av", "Kommentar")
DELER = ("slicers/", "slicerCaches/", "charts/chart", "tables/", "pivotTables/", "drawings/drawing", "comments")


class HoppOver(Exception):
    """Filen skal ikke endres. Teksten forklarer hvorfor."""


def _sum(verdier: list) -> float:
    return sum(v for v in verdier if isinstance(v, (int, float)))


def finn_enhet(wb: Workbook, d: Okonomidata, maaned: int) -> str | None:
    """Enheten filen gjelder (None = alle), etter kontroll av at tallene er de samme som i kilden."""
    if "Data" not in wb.sheetnames:
        raise HoppOver("mangler arket Data, så tallene kan ikke kontrolleres mot kilden")
    hode, *rader = wb["Data"].iter_rows(values_only=True)
    kol = {navn: i for i, navn in enumerate(hode) if navn}
    if not {"Enhet", "Måned"} <= kol.keys():
        raise HoppOver("arket Data har ukjente kolonner")
    felt = kol.get("Ansvar", kol["Enhet"])
    koder = {str(r[felt]).split(" - ")[0] for r in rader if r[felt] is not None}
    kjente = {e["kode"] for e in d.enheter()}
    if koder == kjente:
        enhet = None
    elif len(koder) == 1 and koder <= kjente:
        enhet = koder.pop()
    else:
        raise HoppOver("enhetene i filen stemmer ikke med kilden")
    if {"Regnskap HIÅ", "Budsjett HIÅ"} <= kol.keys():  # akkumulert: les bare én måned
        utvalg = [r for r in rader if r[kol["Måned"]] == maaned]
        navn = ("Regnskap HIÅ", "Budsjett HIÅ")
    elif {"Regnskap", "Budsjett"} <= kol.keys():
        utvalg = [r for r in rader if isinstance(r[kol["Måned"]], (int, float)) and r[kol["Måned"]] <= maaned]
        navn = ("Regnskap", "Budsjett")
    else:
        raise HoppOver("arket Data mangler regnskap eller budsjett")
    total = d.rapport(enhet, maaned)["total"]
    for kolonne, fasit in zip(navn, (total["regnskap"], total["budsjett"])):
        if abs(_sum([r[kol[kolonne]] for r in utvalg]) - fasit) > 1:
            raise HoppOver(f"{kolonne} i filen stemmer ikke med kilden")
    return enhet


def har_vurderinger(wb: Workbook) -> bool:
    if ARK not in wb.sheetnames:
        return False
    ws = wb[ARK]
    kolonner = [c.column for c in ws[HODERAD] if c.value in VURDERING]
    return any(ws.cell(rad, k).value not in (None, "") for rad in range(HODERAD + 1, ws.max_row + 1) for k in kolonner)


def _les(fil: Path, verdier: bool) -> Workbook:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # openpyxl varsler om deler den ikke leser. Filen lagres aldri herfra.
        return load_workbook(fil, data_only=verdier)


def _lik(a: object, b: object) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)
    return a == b


def _innhold(v: object) -> object:
    return (v.ref, v.text) if hasattr(v, "text") and hasattr(v, "ref") else v  # matriseformler


def endringer(foer: Path, etter: Path) -> list[str]:
    """Alt som er ulikt utenom arkene som settes inn. Tom liste betyr at resten av arbeidsboken er uendret."""
    ut = []
    with zipfile.ZipFile(foer) as a, zipfile.ZipFile(etter) as b:
        for del_ in DELER:
            antall = [sum(del_ in n and "_rels" not in n for n in z.namelist()) for z in (a, b)]
            if antall[0] > antall[1]:
                ut.append(f"{del_} {antall[0]} -> {antall[1]}")
    for verdier in (False, True):
        a, b = _les(foer, verdier), _les(etter, verdier)
        if [n for n in a.sheetnames if n not in NYE] != [n for n in b.sheetnames if n not in NYE]:
            return [*ut, "arkene er ikke de samme"]
        for navn in a.sheetnames:
            if navn in NYE:
                continue
            for rad in a[navn].iter_rows():
                for c in rad:
                    if c.value is None:  # formler uten lagret verdi blir regnet ut av Excel
                        continue
                    if not _lik(_innhold(c.value), _innhold(b[navn][c.coordinate].value)):
                        ut.append(f"{navn}!{c.coordinate}")
    return ut


def _hash(fil: Path) -> str:
    return hashlib.sha256(fil.read_bytes()).hexdigest()


def finn_filer(stier: list[Path]) -> list[Path]:
    filer = []
    for sti in stier:
        if not sti.exists():
            raise FileNotFoundError(f"Finner ikke {sti}")
        filer += sorted(sti.glob("*.xlsx")) if sti.is_dir() else [sti]
    return [f for f in dict.fromkeys(filer) if not f.name.startswith("~$")]


def klargjor(fil: Path, nr: int, d: Okonomidata, maaned: int, modell: str | None, tmp: Path,
             med_prognose: bool = False) -> dict:
    if (fil.parent / f"~${fil.name}").exists():
        raise HoppOver("filen er åpen i Excel. Lukk den og kjør på nytt")
    kopi, ark = tmp / f"{nr}_bok.xlsx", tmp / f"{nr}_ark.xlsx"
    shutil.copy2(fil, kopi)
    wb = _les(kopi, verdier=True)
    ny = Workbook()
    if er_lonnsbudsjett(wb):  # egen datakilde med egne enheter: AI-utkastene gjelder ikke denne
        if not med_prognose:
            raise HoppOver("lønnsbudsjettet har en annen datakilde enn AI-utkastene. Bruk --prognose")
        if modell:
            logger.warning("%s: får bare prognosen, for AI-utkastene gjelder andre enheter", fil.name)
        try:
            legg_til_lonnsprognose(ny, wb)
        except ValueError as exc:
            raise HoppOver(str(exc)) from exc
    else:
        if modell and har_vurderinger(wb):
            raise HoppOver("AI-arket inneholder vurderinger som ville gått tapt")
        enhet = finn_enhet(wb, d, maaned)
        if med_prognose:
            legg_til_prognose(ny, d, enhet, maaned)
        if modell:
            try:
                les_utkast(d, enhet, maaned, modell)
            except UtkastFeil as exc:
                raise HoppOver(str(exc)) from exc
            legg_til_ai_ark(ny, d, enhet, maaned, modell)
    ny.remove(ny.worksheets[0])
    navn = ny.sheetnames
    ny.save(ark)
    foer = tmp / f"{nr}_foer.xlsx"
    shutil.copy2(kopi, foer)
    return {"fil": fil, "foer": foer, "hash": _hash(kopi), "jobb": {"bok": str(kopi), "ark": str(ark), "navn": navn}}


def sett_inn(jobber: list[dict], tmp: Path) -> None:
    jobbfil = tmp / "jobber.json"
    jobbfil.write_text(json.dumps([j["jobb"] for j in jobber], ensure_ascii=False), encoding="utf-8-sig")
    svar = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SETT_INN), str(jobbfil)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90 + 45 * len(jobber))
    if svar.returncode:
        raise RuntimeError(f"Excel kunne ikke sette inn arket: {(svar.stderr or svar.stdout).strip()[:600]}")


def erstatt(j: dict, sikkerhet: Path) -> None:
    fil, ferdig = j["fil"], Path(j["jobb"]["bok"])
    if avvik := endringer(j["foer"], ferdig):
        raise HoppOver(f"andre deler av filen ble endret ({', '.join(avvik[:3])})")
    if _hash(fil) != j["hash"]:
        raise HoppOver("filen ble endret mens arket ble laget")
    sikkerhet.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fil, sikkerhet / fil.name)
    renset = fil.with_name(f"{fil.stem}.ny.tmp")
    try:
        fjern_spor(ferdig, renset)
        os.replace(renset, fil)
    finally:
        renset.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("stier", nargs="+", type=Path, help="arbeidsbøker eller mapper med arbeidsbøker")
    parser.add_argument("--ai-utkast", choices=ai_valg(), help="sett inn AI-anbefalinger fra denne modellens utkast")
    parser.add_argument("--prognose", action="store_true", help="sett inn prognose for totalen, lønn og andre utgifter")
    parser.add_argument("--maaned", type=int, choices=range(1, 13), help="standard: siste avsluttede måned")
    args = parser.parse_args()
    if not (args.prognose or args.ai_utkast):
        parser.error("velg --prognose, --ai-utkast eller begge")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    hoppet = 0
    try:
        d = Okonomidata()
        maaned = d.kontroller_valg(None, args.maaned)
        filer = finn_filer(args.stier)
        sikkerhet = ROOT / "data" / "sikkerhetskopi" / f"{datetime.now():%Y-%m-%d_%H%M%S}"
        with tempfile.TemporaryDirectory() as mappe:
            tmp, jobber = Path(mappe), []
            for nr, fil in enumerate(filer):
                try:
                    jobber.append(klargjor(fil, nr, d, maaned, args.ai_utkast, tmp, args.prognose))
                except (HoppOver, PermissionError) as exc:
                    logger.warning("Hoppet over %s: %s", fil.name, exc)
                    hoppet += 1
            if jobber:
                sett_inn(jobber, tmp)
            for j in jobber:
                try:
                    erstatt(j, sikkerhet)
                    logger.info("Oppdaterte %s", j["fil"])
                except (HoppOver, PermissionError) as exc:
                    logger.warning("Hoppet over %s: %s", j["fil"].name, exc)
                    hoppet += 1
        if sikkerhet.exists():
            logger.info("Originalene ligger i %s", sikkerhet)
    except (DataFeil, ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        logger.error("Stoppet: %s", exc)
        return 1
    return 1 if hoppet else 0


if __name__ == "__main__":
    sys.exit(main())
