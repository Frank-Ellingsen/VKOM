"""Bygger regelverksindeksen fra PDF-ene og Lovdata-filene i kildelisten.

Embeddinger lagres per tekst-hash og modell og beholdes mellom kjøringer, så bare
nye eller endrede tekstbiter embeddes på nytt. Avbrutt kjøring kan startes igjen.
"""

import argparse
import hashlib
import logging
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

import duckdb

from src.vector_search.chunk import Tekstbit, chunk_lines
from src.vector_search.config import ROOT, ConfigError, Kilde, load_settings, load_sources
from src.vector_search.embed import Embedder, EmbeddingError, OllamaEmbedder
from src.vector_search.extract import extract_lines
from src.vector_search.hent_lovdata import MAPPE
from src.vector_search.lovdata import LovdataFormatfeil, les_lovdata

logger = logging.getLogger(__name__)
LOVDATA_DIR = MAPPE / "xml"

STOPPORD = (
    "og i det som er en et ei til på av for med at kan den de ikke om fra eller være vi hva hvor "
    "når hvem hvordan blir ved etter så seg sin du jeg man dette hvis vår vårt våre har hadde skal "
    "må bli ble denne disse noe noen mer mest også da enn eget egen kommunen"
).split()


class IngestError(Exception):
    """Indeksen kunne ikke bygges."""


@dataclass(frozen=True)
class Dokument:
    kilde: Kilde
    sha256: str
    biter: list[Tekstbit]


def search_text(kilde: Kilde, bit: Tekstbit) -> str:
    """Teksten som søkes i og embeddes: kildetittel og overskrifter foran selve teksten."""
    header = [kilde.tittel or "", bit.kapittel or "", bit.seksjon]
    lines = [h for i, h in enumerate(header) if h and h not in header[:i]]
    return "\n".join(lines + [bit.tekst])


def check_sources(sources: list[Kilde], pdf_dir: Path, lovdata_dir: Path = LOVDATA_DIR) -> list[Kilde]:
    listed = [s.fil for s in sources if not s.fra_lovdata]
    lovdata = [s.fil for s in sources if s.fra_lovdata]
    on_disk = sorted(p.name for p in pdf_dir.iterdir() if p.suffix.lower() == ".pdf")
    problems = [f"ikke i kildelisten: {f}" for f in on_disk if f not in listed]
    problems += [f"finnes ikke i {pdf_dir}: {f}" for f in listed if f not in on_disk]
    problems += [f"finnes ikke i {lovdata_dir}: {f}. Kjør python -m src.vector_search.hent_lovdata"
                 for f in lovdata if not (lovdata_dir / f).is_file()]
    alle = listed + lovdata
    problems += [f"oppført flere ganger: {f}" for f in set(alle) if alle.count(f) > 1]
    if problems:
        raise IngestError("Kildelisten stemmer ikke med mappen:\n  " + "\n  ".join(problems))
    return [s for s in sources if s.inkluder]


def read_documents(sources: list[Kilde], pdf_dir: Path, settings: dict,
                   lovdata_dir: Path = LOVDATA_DIR) -> list[Dokument]:
    documents = []
    for source in sources:
        path = (lovdata_dir if source.fra_lovdata else pdf_dir) / source.fil
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if source.fra_lovdata:
            versjon, chunks = les_lovdata(path, settings["oppdeling"]["maks_tegn"])
            source = replace(source, versjon=versjon)
        else:
            chunks = chunk_lines(extract_lines(path), source.tittel or source.fil,
                                 settings["oppdeling"]["maks_tegn"], settings["oppdeling"]["min_tegn"],
                                 source.innledning)
        if not chunks:
            raise IngestError(f"{source.fil}: ingen tekst funnet")
        logger.info("%s: %d tekstbiter", source.id, len(chunks))
        documents.append(Dokument(source, digest, chunks))
    return documents


def create_schema(con: duckdb.DuckDBPyConnection, dimension: int) -> None:
    con.execute(f"""
        CREATE TABLE IF NOT EXISTS kilder (
            dok_id VARCHAR PRIMARY KEY, fil VARCHAR NOT NULL, tittel VARCHAR NOT NULL,
            type VARCHAR NOT NULL, status VARCHAR NOT NULL, jurisdiksjon VARCHAR NOT NULL,
            versjon VARCHAR, advarsel VARCHAR, alias VARCHAR[], sha256 VARCHAR NOT NULL);
        ALTER TABLE kilder ADD COLUMN IF NOT EXISTS innledning VARCHAR;
        CREATE TABLE IF NOT EXISTS tekstbiter (
            bit_id VARCHAR PRIMARY KEY, dok_id VARCHAR NOT NULL, nr INTEGER NOT NULL,
            seksjon VARCHAR NOT NULL, paragraf VARCHAR, kapittel VARCHAR,
            side_fra INTEGER NOT NULL, side_til INTEGER NOT NULL,
            tekst VARCHAR NOT NULL, sok_tekst VARCHAR NOT NULL, sha256 VARCHAR NOT NULL);
        CREATE TABLE IF NOT EXISTS embeddinger (
            sha256 VARCHAR NOT NULL, modell VARCHAR NOT NULL, vektor FLOAT[{dimension}] NOT NULL,
            PRIMARY KEY (sha256, modell));
        CREATE OR REPLACE TABLE stoppord AS SELECT unnest(?::VARCHAR[]) AS sw;
    """, [STOPPORD])


def load_fts(con: duckdb.DuckDBPyConnection) -> None:
    try:
        con.execute("LOAD fts")
    except duckdb.Error:
        con.execute("INSTALL fts")
        con.execute("LOAD fts")


def write_index(con: duckdb.DuckDBPyConnection, documents: list[Dokument], dimension: int) -> None:
    create_schema(con, dimension)
    con.execute("BEGIN")
    try:
        con.execute("DELETE FROM tekstbiter")
        con.execute("DELETE FROM kilder")
        for doc in documents:
            s = doc.kilde
            con.execute("INSERT INTO kilder (dok_id, fil, tittel, type, status, jurisdiksjon, versjon, advarsel, "
                        "alias, sha256, innledning) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [s.id, s.fil, s.tittel, s.type, s.status, s.jurisdiksjon, s.versjon,
                         s.advarsel, list(s.alias), doc.sha256, s.innledning])
            rows = []
            for bit in doc.biter:
                text = search_text(s, bit)
                rows.append([f"{s.id}:{bit.nr:04d}", s.id, bit.nr, bit.seksjon, bit.paragraf, bit.kapittel,
                             bit.side_fra, bit.side_til, bit.tekst, text,
                             hashlib.sha256(text.encode("utf-8")).hexdigest()])
            con.executemany("INSERT INTO tekstbiter VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    load_fts(con)
    con.execute("PRAGMA create_fts_index('tekstbiter', 'bit_id', 'sok_tekst', "
                "stemmer = 'norwegian', stopwords = 'stoppord', overwrite = 1)")


def embed_missing(con: duckdb.DuckDBPyConnection, embedder: Embedder, prefix: str, batch: int) -> int:
    missing = con.execute("""
        SELECT DISTINCT t.sha256, t.sok_tekst FROM tekstbiter t
        ANTI JOIN (SELECT sha256 FROM embeddinger WHERE modell = ?) e USING (sha256)""",
                          [embedder.modell]).fetchall()
    if not missing:
        logger.info("Alle tekstbiter har embedding")
        return 0
    logger.info("Embedder %d tekstbiter med %s", len(missing), embedder.modell)
    start = time.monotonic()
    for i in range(0, len(missing), batch):
        part = missing[i:i + batch]
        vectors = embedder.embed([prefix + text for _, text in part])
        con.executemany("INSERT OR REPLACE INTO embeddinger VALUES (?, ?, ?)",
                        [[sha, embedder.modell, vec] for (sha, _), vec in zip(part, vectors)])
        done = i + len(part)
        rate = (time.monotonic() - start) / done
        logger.info("  %d/%d (ca. %d min igjen)", done, len(missing), round(rate * (len(missing) - done) / 60))
    return len(missing)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    settings = load_settings()
    parser.add_argument("--data-dir", type=Path, default=ROOT / settings["pdf_mappe"])
    parser.add_argument("--db-path", type=Path, default=ROOT / settings["database"])
    parser.add_argument("--uten-embedding", action="store_true", help="bare ordsøk; embedding kan tas senere")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        sources = check_sources(load_sources(), args.data_dir)
        documents = read_documents(sources, args.data_dir, settings)
        args.db_path.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(args.db_path)) as con:
            write_index(con, documents, settings["ollama"]["dimensjon"])
            logger.info("Indeks skrevet: %d kilder, %d tekstbiter", len(documents),
                        sum(len(d.biter) for d in documents))
            if not args.uten_embedding:
                embed_missing(con, OllamaEmbedder.from_settings(settings),
                              settings["ollama"]["prefiks_dokument"], settings["ollama"]["batch"])
    except (IngestError, ConfigError, LovdataFormatfeil, EmbeddingError, duckdb.Error, OSError) as exc:
        logger.error("Indekseringen stoppet: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
