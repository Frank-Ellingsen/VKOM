"""Regelverkssøk: paragraf- og KOSTRA-kodeoppslag, ordsøk (BM25) og embedding, kombinert med RRF."""

import argparse
import logging
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from src.vector_search.chunk import normalize_paragraph
from src.vector_search.config import ROOT, load_settings, load_synonyms
from src.vector_search.embed import Embedder, EmbeddingError, OllamaEmbedder
from src.vector_search.ingest_laws import load_fts

logger = logging.getLogger(__name__)

PARAGRAF_I_SPORSMAL = re.compile(r"§\s*(\d+(?:-\d+)?(?:\s?[a-z](?![a-zæøå]))?)|\bartikkel\s+(\d+)", re.IGNORECASE)
KOSTRA_KODE = re.compile(r"\b(art|funksjon)\s+(\d{3})\b", re.IGNORECASE)
COLUMNS = ("bit_id, t.dok_id, k.tittel, t.seksjon, t.paragraf, t.side_fra, t.side_til, t.tekst, "
           "k.status, k.advarsel, k.fil, k.versjon, k.type, COALESCE(t.seksjon = k.innledning, FALSE)")


@dataclass(frozen=True)
class Treff:
    bit_id: str
    dok_id: str
    tittel: str
    seksjon: str
    paragraf: str | None
    side_fra: int
    side_til: int
    tekst: str
    status: str
    advarsel: str | None
    fil: str
    versjon: str | None
    type: str
    er_innledning: bool
    metode: str

    @property
    def sider(self) -> str:
        """Tom for kilder uten sider, som XML fra Lovdata."""
        if not self.side_fra:
            return ""
        return str(self.side_fra) if self.side_fra == self.side_til else f"{self.side_fra}-{self.side_til}"


@dataclass
class Sokeresultat:
    treff: list[Treff]
    merknader: list[str] = field(default_factory=list)


class Regelverkssok:
    def __init__(self, con: duckdb.DuckDBPyConnection, settings: dict,
                 embedder: Embedder | None = None, synonyms: dict[str, list[str]] | None = None) -> None:
        self.con = con
        self.settings = settings
        self.embedder = embedder
        self.synonyms = synonyms if synonyms is not None else load_synonyms()
        load_fts(con)
        self.aliases: dict[str, list[str]] = {}
        for dok_id, aliases in con.execute("SELECT dok_id, alias FROM kilder").fetchall():
            for alias in aliases or []:
                self.aliases.setdefault(alias, []).append(dok_id)

    def _filters(self, statuser: Sequence[str] | None, typer: Sequence[str] | None,
                 jurisdiksjon: str | None, dok_ider: Sequence[str] | None) -> tuple[str, list]:
        clauses, params = [], []
        for column, values in (("k.status", statuser), ("k.type", typer), ("k.dok_id", dok_ider)):
            if values:
                clauses.append(f"{column} IN ({', '.join('?' * len(values))})")
                params.extend(values)
        if jurisdiksjon:
            clauses.append("k.jurisdiksjon = ?")
            params.append(jurisdiksjon)
        return (" AND ".join(clauses) or "TRUE"), params

    def _documents_named(self, question: str) -> list[str]:
        text = question.lower()
        found = [doc for alias, docs in self.aliases.items()
                 if re.search(rf"(?<![\wæøå]){re.escape(alias)}(?![\wæøå])", text) for doc in docs]
        return sorted(set(found))

    def _expand(self, question: str) -> str:
        text = question.lower()
        extra = [w for key, words in self.synonyms.items()
                 if re.search(rf"(?<![\wæøå]){re.escape(key)}(?![\wæøå])", text) for w in words]
        return " ".join([question, *extra])

    def _rows(self, sql: str, params: list, method: str) -> list[Treff]:
        return [Treff(*row, metode=method) for row in self.con.execute(sql, params).fetchall()]

    def search(self, sporsmal: str, *, k: int | None = None, statuser: Sequence[str] | None = ("gjeldende",),
               typer: Sequence[str] | None = None, jurisdiksjon: str | None = None,
               dok_ider: Sequence[str] | None = None) -> Sokeresultat:
        cfg = self.settings["sok"]
        k = k or cfg["antall"]
        candidates = max(cfg["kandidater"], k)
        result = Sokeresultat([])
        where, params = self._filters(statuser, typer, jurisdiksjon, dok_ider)
        base = f"FROM tekstbiter t JOIN kilder k USING (dok_id) WHERE {where}"

        # 1. Direkte paragrafoppslag, f.eks. «koml § 14-11».
        exact: list[Treff] = []
        refs = [normalize_paragraph(m[1]) if m[1] else f"art{m[2]}" for m in PARAGRAF_I_SPORSMAL.finditer(sporsmal)]
        if refs:
            named = self._documents_named(sporsmal)
            doc_clause = f" AND t.dok_id IN ({', '.join('?' * len(named))})" if named else ""
            exact = self._rows(
                f"SELECT {COLUMNS} {base} AND t.paragraf IN ({', '.join('?' * len(refs))}){doc_clause} "
                "ORDER BY t.dok_id, t.nr", params + refs + named, "paragraf")

        # Direkte oppslag av KOSTRA-art eller -funksjon, f.eks. «art 429».
        codes = [m[2] for m in KOSTRA_KODE.finditer(sporsmal)]
        if codes and cfg.get("kostra_kodeverk"):
            patterns = [p for code in codes for p in (f"{code} %", f"Art {code} %")]
            exact += self._rows(
                f"SELECT {COLUMNS} {base} AND t.dok_id = ? AND ({' OR '.join(['t.seksjon LIKE ?'] * len(patterns))}) "
                "ORDER BY t.nr", params + [cfg["kostra_kodeverk"]] + patterns, "kode")

        # 2. Ordsøk med synonymer.
        ranked: list[list[Treff]] = []
        ranked.append(self._rows(
            f"SELECT {COLUMNS} FROM (SELECT *, fts_main_tekstbiter.match_bm25(bit_id, ?) AS score "
            f"FROM tekstbiter) t JOIN kilder k USING (dok_id) WHERE {where} AND score IS NOT NULL "
            "ORDER BY score DESC LIMIT ?", [self._expand(sporsmal)] + params + [candidates], "ord"))

        # 3. Embedding.
        if self.embedder is None:
            result.merknader.append("Embedding er ikke konfigurert: bare ordsøk")
        else:
            try:
                vector = self.embedder.embed([self.settings["ollama"]["prefiks_sporsmal"] + sporsmal])[0]
                dim = self.embedder.dimensjon
                # Vektoren sendes som tekst: DuckDB bruker rundt 400 ms på å ta imot en liste med 768 tall.
                ranked.append(self._rows(
                    f"SELECT {COLUMNS} FROM tekstbiter t JOIN kilder k USING (dok_id) "
                    f"JOIN embeddinger e ON e.sha256 = t.sha256 AND e.modell = ? WHERE {where} "
                    f"ORDER BY array_cosine_similarity(e.vektor, ?::FLOAT[{dim}]) DESC LIMIT ?",
                    [self.embedder.modell] + params + [str(vector), candidates], "embedding"))
            except EmbeddingError as exc:
                logger.warning("%s", exc)
                result.merknader.append("Embedding utilgjengelig: bare ordsøk")

        weights = cfg.get("vekter", {})

        def weight(hit: Treff) -> float:
            w = weights.get("type", {}).get(hit.type, 1.0)
            return w * weights.get("innledning", 1.0) if hit.er_innledning else w

        scores: dict[str, float] = {}
        by_id: dict[str, Treff] = {}
        for hits in ranked:
            for position, hit in enumerate(hits):
                scores[hit.bit_id] = scores.get(hit.bit_id, 0) + 1 / (cfg["rrf_k"] + position + 1)
                by_id.setdefault(hit.bit_id, hit)
        fused = sorted(by_id.values(), key=lambda h: -scores[h.bit_id] * weight(h))
        seen = {h.bit_id for h in exact}
        result.treff = (exact + [h for h in fused if h.bit_id not in seen])[:k]
        return result


def open_search(db_path: Path | None = None, use_embedding: bool = True) -> Regelverkssok:
    settings = load_settings()
    path = db_path or ROOT / settings["database"]
    if not path.exists():
        raise FileNotFoundError(f"{path} finnes ikke. Kjør python -m src.vector_search.ingest_laws først.")
    con = duckdb.connect(str(path), read_only=True)
    embedder = OllamaEmbedder.from_settings(settings) if use_embedding else None
    return Regelverkssok(con, settings, embedder)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sporsmal")
    parser.add_argument("-k", type=int, default=None)
    parser.add_argument("--type", action="append", choices=["lov", "forskrift", "lokal", "veileder", "tariff"])
    parser.add_argument("--alle-statuser", action="store_true", help="ta med regelverk som ikke er i kraft")
    parser.add_argument("--uten-embedding", action="store_true")
    parser.add_argument("--hele-teksten", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        search = open_search(use_embedding=not args.uten_embedding)
        result = search.search(args.sporsmal, k=args.k, typer=args.type,
                               statuser=None if args.alle_statuser else ("gjeldende",))
    except (FileNotFoundError, duckdb.Error) as exc:
        logger.error("%s", exc)
        return 1
    for note in result.merknader:
        print(f"Merk: {note}")
    for n, hit in enumerate(result.treff, start=1):
        print(f"\n{n}. {hit.tittel} – {hit.seksjon}  ({f's. {hit.sider}, ' if hit.sider else ''}{hit.metode})")
        if hit.status != "gjeldende":
            print(f"   STATUS: {hit.status}")
        if hit.advarsel:
            print(f"   ADVARSEL: {hit.advarsel}")
        body = hit.tekst if args.hele_teksten else hit.tekst[:400].replace("\n", " ") + "…"
        print(f"   {body}")
    if not result.treff:
        print("Ingen treff.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
