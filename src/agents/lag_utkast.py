"""Lager AI-utkast til Excel-rapportene. Kjøres for seg, før rapportene.

Start: python -m src.agents.lag_utkast --modell lokal
Leser tall og regler fra src/okonomi og skriver JSON til data/anbefalinger/excel/. Endrer verken data eller rapporter.
Hver enhet får sin egen kjøring, så en enhetsfil aldri kan inneholde forslag som gjelder andre.
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

import duckdb

from src.agents.tiltaksagent import Tiltaksagent
from src.llm_gateway.gateway import LLMFeil, Modell, lag_modell
from src.okonomi.config import load_llm
from src.okonomi.kontroll import Kontroll
from src.okonomi.laerernorm import les_laerernorm
from src.okonomi.plan import lag_plan
from src.okonomi.rapport import DataFeil, Okonomidata
from src.okonomi.utkast import UtkastFeil, les_utkast, skriv_utkast
from src.vector_search.config import load_settings
from src.vector_search.embed import OllamaEmbedder
from src.vector_search.hurtig import Hurtigsok

logger = logging.getLogger(__name__)


def lag_utkast(d: Okonomidata, enheter: list[str | None], maaned: int, navn: str, modell: Modell, kontroll: Kontroll,
               paa_nytt: bool = False, mappe: Path | None = None) -> list[str]:
    """Ett utkast per enhet (None = samlet). Returnerer enhetene som feilet. Gyldige utkast gjenbrukes."""
    feilet = []
    for nr, enhet in enumerate(enheter, 1):
        merke = f"[{nr}/{len(enheter)}] {enhet or 'samlet'}"
        if not paa_nytt:
            try:
                les_utkast(d, enhet, maaned, navn, mappe)
                logger.info("%s: gyldig utkast finnes", merke)
                continue
            except UtkastFeil:
                pass
        try:
            valgt, kort, lang, satser = lag_plan(d, enhet, maaned)
            agent = Tiltaksagent(modell, kontroll, valgt, kort, lang, satser,
                                 lambda steg, m=merke: logger.info("%s: %s", m, steg))
            fil = skriv_utkast(d, enhet, maaned, navn, asyncio.run(agent.kjor()), mappe)
            logger.info("%s: skrev %s", merke, fil)
        except LLMFeil as exc:
            logger.error("%s: %s", merke, exc)
            feilet.append(enhet or "samlet")
    return feilet


def main() -> int:
    llm = load_llm()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--modell", choices=list(llm["leverandorer"]), default=llm["standard"],
                        help="lokal = Ollama på maskinen, claude = sky (krever ANTHROPIC_API_KEY)")
    parser.add_argument("--maaned", type=int, choices=range(1, 13), help="standard: siste avsluttede måned")
    parser.add_argument("--enhet", help="ansvar, f.eks. 20610. Standard: samlet og alle enheter. Bruk «samlet» for bare den")
    parser.add_argument("--data", type=Path, help="mappe med Power BI-filene, f.eks. data/syntetisk/PBI")
    parser.add_argument("--paa-nytt", action="store_true", help="spør modellen på nytt selv om gyldig utkast finnes")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    sok = None
    try:
        d = Okonomidata(args.data)
        enhet = None if args.enhet == "samlet" else args.enhet
        maaned = d.kontroller_valg(enhet, args.maaned)
        enheter = [enhet] if args.enhet else [None, *(e["kode"] for e in d.enheter())]
        try:
            # Kopi i minnet: kjøringen kan ta timer, og filen skal kunne brukes av andre imens.
            sok = Hurtigsok(embedder=OllamaEmbedder.from_settings(load_settings())).i_minnet()
        except (FileNotFoundError, duckdb.Error) as exc:
            logger.warning("Regelverksindeksen mangler, så ingen hjemler kan bekreftes: %s", exc)
        feilet = lag_utkast(d, enheter, maaned, args.modell, lag_modell(args.modell), Kontroll(sok, les_laerernorm(d)), args.paa_nytt)
    except (DataFeil, ValueError, OSError) as exc:
        logger.error("Utkastene kunne ikke lages: %s", exc)
        return 1
    finally:
        if sok:
            sok.con.close()
    if feilet:
        logger.error("Mangler utkast for: %s", ", ".join(feilet))
    return 1 if feilet else 0


if __name__ == "__main__":
    sys.exit(main())
