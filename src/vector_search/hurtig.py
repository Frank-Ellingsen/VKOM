"""Raskt regelverkssøk for appen: indeksen ligger i minnet, og embeddingmodellen holdes lastet.

Kopien i minnet gjør også at appen ikke låser databasefilen, så ingest_laws kan kjøres mens appen er åpen.
"""

import logging
import threading
from collections import OrderedDict
from pathlib import Path

import duckdb

from src.vector_search.config import ROOT, load_settings, load_synonyms
from src.vector_search.embed import Embedder, EmbeddingError, OllamaEmbedder
from src.vector_search.ingest_laws import load_fts
from src.vector_search.search import Regelverkssok, Sokeresultat

logger = logging.getLogger(__name__)
MAKS_HUSKET = 500


class HuskendeEmbedder:
    """Husker vektoren til de siste spørsmålene."""

    def __init__(self, indre: Embedder) -> None:
        self.indre, self.modell, self.dimensjon = indre, indre.modell, indre.dimensjon
        self._husket: OrderedDict[str, list[float]] = OrderedDict()
        self._laas = threading.Lock()

    def embed(self, texts: list[str]) -> list[list[float]]:
        with self._laas:
            mangler = [t for t in dict.fromkeys(texts) if t not in self._husket]
            funnet = {t: self._husket[t] for t in texts if t in self._husket}
        if mangler:
            funnet |= dict(zip(mangler, self.indre.embed(mangler)))
        with self._laas:
            for t in texts:
                self._husket[t] = funnet[t]
                self._husket.move_to_end(t)
            while len(self._husket) > MAKS_HUSKET:
                self._husket.popitem(last=False)
        return [funnet[t] for t in texts]


class Hurtigsok:
    def __init__(self, sti: Path | None = None, embedder: Embedder | None = None) -> None:
        self.settings = load_settings()
        self.sti = sti or ROOT / self.settings["database"]
        o = self.settings["ollama"]
        self.embedder = HuskendeEmbedder(embedder or OllamaEmbedder(
            o["url"], o["modell"], o["dimensjon"], o["oppslag_timeout_sekunder"], o["oppslag_hold_lastet"]))
        self.synonymer = load_synonyms()
        self._con: duckdb.DuckDBPyConnection | None = None
        self._endret: float | None = None
        self._laas = threading.Lock()

    def _kopi(self) -> duckdb.DuckDBPyConnection:
        """Indeksen i minnet. Leses på nytt når filen er endret."""
        if not self.sti.exists():
            raise FileNotFoundError(f"{self.sti} finnes ikke")
        with self._laas:
            endret = self.sti.stat().st_mtime
            if self._con is None or endret != self._endret:
                try:
                    con = duckdb.connect()
                    load_fts(con)
                    con.execute(f"ATTACH '{str(self.sti).replace(chr(39), chr(39) * 2)}' AS fil (READ_ONLY)")
                    con.execute("COPY FROM DATABASE fil TO memory")
                    con.execute("DETACH fil")
                except duckdb.Error as exc:
                    # Filen er låst mens ingest_laws skriver. Da brukes forrige kopi til neste spørsmål.
                    if self._con is None:
                        raise
                    logger.warning("Bruker forrige regelverksindeks: %s", exc)
                else:
                    self._con, self._endret = con, endret
            return self._con

    def sok(self, sporsmal: str, betydning: bool = True, k: int | None = None) -> Sokeresultat:
        # Egen peker per kall: FastAPI kjører endepunktene i flere tråder.
        with self._kopi().cursor() as peker:
            return Regelverkssok(peker, self.settings, self.embedder if betydning else None,
                                 self.synonymer).search(sporsmal, k=k)

    def i_minnet(self) -> Regelverkssok:
        """Fullt søk mot kopien i minnet, til lange kjøringer som ikke skal holde databasefilen låst."""
        return Regelverkssok(self._kopi(), self.settings, self.embedder, self.synonymer)

    def varm_opp(self) -> None:
        """Last indeks og modell før første spørsmål."""
        try:
            self._kopi()
            self.embedder.embed([self.settings["ollama"]["prefiks_sporsmal"] + "budsjett"])
        except (FileNotFoundError, duckdb.Error, EmbeddingError) as exc:
            logger.warning("Oppvarming av regelverkssøket stoppet: %s", exc)
