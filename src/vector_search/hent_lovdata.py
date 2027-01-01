"""Henter Lovdatas gratis datasett med gjeldende lover og sentrale forskrifter.

    python -m src.vector_search.hent_lovdata
    python -m src.vector_search.hent_lovdata --dokument LOV-2016-06-17-73 --dokument LOV-2018-06-22-83
    python -m src.vector_search.hent_lovdata --bare-uttrekk    # bruk arkivene som alt er hentet

Uten --dokument hentes XML-filene som står i config/rag_kilder.yaml. Arkivene lagres i data/lovdata/arkiv
og pakkes ikke ut, og dokumentene legges i data/lovdata/xml. Kjør src.vector_search.ingest_laws etterpå for å
oppdatere søket. Lokale forskrifter er ikke med i datasettene.
Forespørselen til Lovdata inneholder bare filnavnet. Dataene har lisensen NLOD 2.0: oppgi Lovdata som kilde.
"""

import argparse
import hashlib
import html
import json
import logging
import os
import re
import shutil
import sys
import tarfile
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from src.vector_search.config import ConfigError, load_sources

ROOT = Path(__file__).parents[2]
MAPPE = ROOT / "data" / "lovdata"
API = "https://api.lovdata.no/v1/publicData/get/"
ARKIV = {"nl": "gjeldende-lover.tar.bz2", "sf": "gjeldende-sentrale-forskrifter.tar.bz2"}
DOKUMENT = re.compile(r"(LOV|FOR)-(\d{4})-(\d{2})-(\d{2})(?:-(\d+))?", re.IGNORECASE)
FILNAVN = re.compile(r"(nl|sf)-(\d{8})-(\d+)(?:-nn)?\.xml")
Nokkel = tuple[str, str, int]  # (nl eller sf, ÅÅÅÅMMDD, nummer)

logger = logging.getLogger(__name__)


class LovdataFeil(Exception):
    """Datasettet kunne ikke hentes eller leses."""


def dokumentnokkel(dokument: str) -> Nokkel:
    m = DOKUMENT.fullmatch(dokument.strip())
    if not m:
        raise LovdataFeil(f"Ugyldig dokument-ID: {dokument}. Skriv for eksempel LOV-2016-06-17-73")
    return ("nl" if m[1].upper() == "LOV" else "sf", m[2] + m[3] + m[4], int(m[5] or 0))


def filnokkel(navn: str) -> Nokkel | None:
    m = FILNAVN.fullmatch(navn.rsplit("/", 1)[-1])
    return (m[1], m[2], int(m[3])) if m else None


def fra_kildelisten() -> list[str]:
    """Dokument-ID-ene til XML-filene i config/rag_kilder.yaml."""
    ider = []
    for fil in (k.fil for k in load_sources() if k.fra_lovdata):
        nokkel = filnokkel(fil)
        if not nokkel:
            raise LovdataFeil(f"{fil} i rag_kilder.yaml er ikke et filnavn fra Lovdata")
        art, dato, nummer = nokkel
        ider.append(f"{'LOV' if art == 'nl' else 'FOR'}-{dato[:4]}-{dato[4:6]}-{dato[6:]}" + (f"-{nummer}" if nummer else ""))
    return ider


def last_ned(url: str, mal: Path, timeout: float = 120) -> dict[str, str | int]:
    """Laster ned til en midlertidig fil. Et eldre arkiv erstattes bare av et komplett, lesbart arkiv."""
    mal.parent.mkdir(parents=True, exist_ok=True)
    midlertidig = mal.with_name(mal.name + ".del")
    foresporsel = urllib.request.Request(url, headers={"User-Agent": "kom-regelverk/1.0"})
    try:
        with urllib.request.urlopen(foresporsel, timeout=timeout) as svar, midlertidig.open("wb") as ut:
            shutil.copyfileobj(svar, ut, 1024 * 1024)
            ventet = svar.headers.get("Content-Length")
            endret = svar.headers.get("Last-Modified") or ""
        storrelse = midlertidig.stat().st_size
        if ventet and int(ventet) != storrelse:
            raise LovdataFeil(f"{url}: fikk {storrelse} av {ventet} byte")
        antall = sum(1 for navn in _navn(midlertidig) if filnokkel(navn))
        if not antall:
            raise LovdataFeil(f"{url}: fant ingen dokumenter i arkivet. Filnavnene kan være endret")
        with midlertidig.open("rb") as f:
            sjekksum = hashlib.file_digest(f, "sha256").hexdigest()
        os.replace(midlertidig, mal)
    except (urllib.error.URLError, OSError, EOFError, tarfile.TarError) as exc:
        raise LovdataFeil(f"{url}: {exc}") from exc
    finally:
        midlertidig.unlink(missing_ok=True)
    return {"url": url, "hentet": datetime.now().astimezone().isoformat(timespec="seconds"),
            "sist_endret_hos_lovdata": endret, "byte": storrelse, "sha256": sjekksum, "dokumenter": antall}


def _navn(arkiv: Path) -> list[str]:
    with tarfile.open(arkiv, "r:bz2") as tar:
        return [medlem.name for medlem in tar if medlem.isfile()]


def trekk_ut(arkiv: Path, onsket: set[Nokkel], ut: Path) -> dict[Path, Nokkel]:
    """Skriver bare de ønskede dokumentene. Mappestier i arkivet brukes ikke."""
    funnet: dict[Path, Nokkel] = {}
    ut.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(arkiv, "r|bz2") as tar:
            for medlem in tar:
                nokkel = filnokkel(medlem.name) if medlem.isfile() else None
                if nokkel in onsket and (kilde := tar.extractfile(medlem)):
                    fil = ut / medlem.name.rsplit("/", 1)[-1]
                    fil.write_bytes(kilde.read())
                    funnet[fil] = nokkel
    except (OSError, EOFError, tarfile.TarError) as exc:
        raise LovdataFeil(f"{arkiv.name}: {exc}") from exc
    return funnet


def metadata(tekst: str, felt: str) -> str:
    m = re.search(rf'<dd[^>]*class="{felt}"[^>]*>(.*?)</dd>', tekst, re.DOTALL | re.IGNORECASE)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", m[1])).split()) if m else "ikke oppgitt"


def kjor(dokumenter: list[str], mappe: Path = MAPPE, bare_uttrekk: bool = False, api: str = API) -> int:
    """Gir antallet dokumenter som ikke ble funnet."""
    onsket = {dokumentnokkel(d): d for d in dokumenter}
    arkivmappe, manifestfil = mappe / "arkiv", mappe / "manifest.json"
    if not bare_uttrekk:
        manifest = {}
        for navn in ARKIV.values():
            logger.info("Henter %s", navn)
            manifest[navn] = last_ned(api + navn, arkivmappe / navn)
            logger.info("  %s dokumenter, %.1f MB", manifest[navn]["dokumenter"], manifest[navn]["byte"] / 1e6)
        manifestfil.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    funnet: set[Nokkel] = set()
    for art in sorted({nokkel[0] for nokkel in onsket}):
        arkiv = arkivmappe / ARKIV[art]
        if not arkiv.is_file():
            raise LovdataFeil(f"Finner ikke {arkiv}. Kjør uten --bare-uttrekk først")
        for fil, nokkel in trekk_ut(arkiv, {n for n in onsket if n[0] == art}, mappe / "xml").items():
            funnet.add(nokkel)
            tekst = fil.read_text(encoding="utf-8", errors="replace")
            logger.info("%s: %s\n  Siste endring i kraft: %s\n  Fil: %s", onsket[nokkel], metadata(tekst, "title"),
                        metadata(tekst, "lastChangeInForce"), fil)
    mangler = [d for nokkel, d in onsket.items() if nokkel not in funnet]
    for dokument in mangler:
        logger.warning("%s finnes ikke i datasettet. Det kan være opphevet, lokalt eller feil skrevet", dokument)
    return len(mangler)


def main() -> int:
    parser = argparse.ArgumentParser(description="Henter gjeldende lover og sentrale forskrifter fra Lovdata")
    parser.add_argument("--dokument", action="append", metavar="ID", help="f.eks. LOV-2016-06-17-73. Kan gjentas")
    parser.add_argument("--bare-uttrekk", action="store_true", help="bruk arkivene som alt er hentet")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        return 1 if kjor(args.dokument or fra_kildelisten(), bare_uttrekk=args.bare_uttrekk) else 0
    except (LovdataFeil, ConfigError) as exc:
        logger.error("Feil: %s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
