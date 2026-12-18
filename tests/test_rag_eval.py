"""Kvalitetsmål for regelverkssøket mot den bygde indeksen.

Kjøres bare når indeksen og Ollama er tilgjengelige; ellers hoppes testene over.
"""

from pathlib import Path

import duckdb
import pytest
import yaml

from src.vector_search.config import ROOT, load_settings
from src.vector_search.embed import EmbeddingError, OllamaEmbedder
from src.vector_search.search import Regelverkssok, Treff

EVAL = yaml.safe_load((Path(__file__).parent / "rag_eval.yaml").read_text(encoding="utf-8"))["sporsmal"]
MIN_RECALL_AT_5 = 0.8
SETTINGS = load_settings()
DB_PATH = ROOT / SETTINGS["database"]


def matches(hit: Treff, expected: dict) -> bool:
    if hit.dok_id != expected["dok"]:
        return False
    if "paragraf" in expected:
        return hit.paragraf == expected["paragraf"]
    if "seksjon" in expected:
        return expected["seksjon"].lower() in hit.seksjon.lower()
    if "tekst" in expected:
        return expected["tekst"].lower() in hit.tekst.lower()
    return True


@pytest.fixture(scope="module")
def con():
    if not DB_PATH.exists():
        pytest.skip(f"{DB_PATH} finnes ikke; kjør python -m src.vector_search.ingest_laws")
    connection = duckdb.connect(str(DB_PATH), read_only=True)
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def search(con):
    embedder = OllamaEmbedder.from_settings(SETTINGS)
    try:
        embedder.embed(["test"])
    except EmbeddingError as exc:
        pytest.skip(f"Ollama er ikke tilgjengelig: {exc}")
    missing = con.execute("SELECT COUNT(*) FROM tekstbiter t ANTI JOIN (SELECT sha256 FROM embeddinger "
                          "WHERE modell = ?) e USING (sha256)", [embedder.modell]).fetchone()[0]
    if missing:
        pytest.skip(f"{missing} tekstbiter mangler embedding; kjør ingest_laws ferdig")
    return Regelverkssok(con, SETTINGS, embedder)


def test_every_expected_answer_exists_in_index(con):
    rows = con.execute("SELECT dok_id, paragraf, seksjon, tekst FROM tekstbiter").fetchall()
    for item in EVAL:
        assert any(
            dok == e["dok"]
            and ("paragraf" not in e or par == e["paragraf"])
            and ("seksjon" not in e or e["seksjon"].lower() in sek.lower())
            and ("tekst" not in e or e["tekst"].lower() in txt.lower())
            for e in item["forventet"] for dok, par, sek, txt in rows
        ), f"Fasit finnes ikke i indeksen: {item['sporsmal']}"


def test_recall_at_5(search):
    misses = []
    for item in EVAL:
        hits = search.search(item["sporsmal"], k=5).treff
        if not any(matches(h, e) for h in hits for e in item["forventet"]):
            misses.append(f"{item['sporsmal']} -> {[(h.dok_id, h.paragraf or h.seksjon[:30]) for h in hits[:3]]}")
    recall = 1 - len(misses) / len(EVAL)
    print(f"\nTreff blant topp 5: {len(EVAL) - len(misses)}/{len(EVAL)} ({recall:.0%})")
    for name in sorted({item.get("sett", "utvikling") for item in EVAL}):
        items = [i for i in EVAL if i.get("sett", "utvikling") == name]
        hit = sum(not any(m.startswith(i["sporsmal"] + " ->") for m in misses) for i in items)
        print(f"  {name}: {hit}/{len(items)}")
    for miss in misses:
        print(f"  BOM: {miss}")
    assert recall >= MIN_RECALL_AT_5, f"{recall:.0%} < {MIN_RECALL_AT_5:.0%}"


def test_paragraph_lookup_is_exact(search):
    hit = search.search("Hva sier koml § 14-11?").treff[0]
    assert (hit.dok_id, hit.paragraf) == ("kommuneloven", "14-11")
