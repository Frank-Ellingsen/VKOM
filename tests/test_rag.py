import hashlib
import math
import re
from pathlib import Path

import duckdb
import pymupdf
import pytest

from src.vector_search.chunk import chunk_lines
from src.vector_search.config import ROOT, Kilde, load_settings, load_sources
from src.vector_search.embed import EmbeddingError
from src.vector_search.extract import Line, is_noise
from src.vector_search.ingest_laws import LOVDATA_DIR, Dokument, check_sources, embed_missing, write_index
from src.vector_search.search import Regelverkssok

PDF_DIR = ROOT / "data" / "pdf"
SETTINGS = load_settings()


class FakeEmbedder:
    """Deterministisk ordpose-vektor: nok til å teste rekkefølge og fletting uten Ollama."""

    modell = "fake"
    dimensjon = 64

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise EmbeddingError("nede")
        vectors = []
        for text in texts:
            v = [0.0] * self.dimensjon
            for word in re.findall(r"\w+", text.lower()):
                v[int(hashlib.md5(word[:6].encode()).hexdigest(), 16) % self.dimensjon] += 1
            norm = math.sqrt(sum(x * x for x in v)) or 1
            vectors.append([x / norm for x in v])
        return vectors


def law(*rows: tuple[str, bool]) -> list[Line]:
    return [Line(text, page, 12.0, bold) for page, (text, bold) in enumerate(rows, start=1)]


# --- Kildelisten ---------------------------------------------------------------

@pytest.mark.skipif(not (PDF_DIR.exists() and LOVDATA_DIR.exists()), reason="data/pdf eller data/lovdata mangler")
def test_every_pdf_is_listed_once():
    included = check_sources(load_sources(), PDF_DIR)
    assert len(included) >= 30


@pytest.mark.skipif(not PDF_DIR.exists(), reason="data/pdf mangler")
def test_included_sources_have_distinct_text():
    fingerprints: dict[str, str] = {}
    for source in [s for s in load_sources() if s.inkluder and not s.fra_lovdata]:
        with pymupdf.open(PDF_DIR / source.fil) as doc:
            text = re.sub(r"\W", "", "".join(page.get_text() for page in doc))
        assert text, f"{source.fil} har ingen tekst"
        digest = hashlib.sha256(text.encode()).hexdigest()
        assert digest not in fingerprints, f"{source.fil} er lik {fingerprints.get(digest)}"
        fingerprints[digest] = source.fil


def test_sources_not_in_force_carry_a_warning():
    for source in load_sources():
        if source.inkluder and source.status != "gjeldende":
            assert source.advarsel, source.fil


# --- Tekstuttrekk og oppdeling -------------------------------------------------

@pytest.mark.parametrize("text", ["10/13/26, 1:56 PM", "https://lovdata.no/dokument/x",
                                  "Selvkostforskriften - Lovdata", "3/4", "Side 4 av 286",
                                  "§ 1-1 Hjemmel og formål ......................... 2"])
def test_page_furniture_is_noise(text):
    assert is_noise(text)


def test_paragraphs_ignore_cross_references_in_body_text():
    chunks = chunk_lines(law(
        ("Kapittel 14. Økonomiforvaltning", True),
        ("§ 14-1. Grunnleggende krav", True),
        ("Kommunen skal forvalte økonomien slik at den økonomiske handleevnen blir ivaretatt.", False),
        ("§ 14-2 første ledd gjelder tilsvarende.", False),
        ("§ 14-2. Kommunestyrets plikter", True),
        ("Kommunestyret skal selv vedta økonomiplanen og årsbudsjettet.", False),
        ("§ 7-2 a. (Opphevet)", True),
    ), "Kommuneloven", min_chars=10)
    assert [(c.paragraf, c.kapittel) for c in chunks] == [
        ("14-1", "Kapittel 14. Økonomiforvaltning"), ("14-2", "Kapittel 14. Økonomiforvaltning")]
    assert "§ 14-2 første ledd gjelder tilsvarende." in chunks[0].tekst
    assert chunks[0].tekst.startswith("Kapittel 14.")  # kapitteloverskriften følger første paragraf
    assert (chunks[0].side_fra, chunks[0].side_til) == (1, 4)


def test_long_sections_are_split_at_sentence_end():
    sentence = "Dette er en setning i en lang paragraf som skal deles opp."
    chunks = chunk_lines(law(("§ 1. Formål", True), *[(sentence, False)] * 60), "Lov", max_chars=500)
    assert len(chunks) > 1
    assert all(len(c.tekst) <= 500 for c in chunks)
    assert all(c.paragraf == "1" for c in chunks)
    assert all(c.tekst.endswith(".") for c in chunks)


def test_short_headings_merge_into_next_section():
    lines = [Line("4 Kontoklasser", 1, 16.0, True), Line("4.1 Kontoklasser for kommunekassen", 1, 14.0, True)]
    lines += [Line("Kontoklasse 1 - Driftsregnskapet, kontoklasse 0 - Investeringsregnskapet, "
                   "kontoklasse 2 - Balanseregnskapet.", 1, 12.0, False)] * 3
    chunks = chunk_lines(lines, "Veileder")
    assert len(chunks) == 1
    assert chunks[0].seksjon == "4.1 Kontoklasser for kommunekassen"
    assert chunks[0].tekst.startswith("4 Kontoklasser")


def test_front_matter_gets_its_own_name_despite_multiline_title():
    rows = [Line("Lov om behandling av personopplysninger", 1, 17.2, True),
            Line("personvernforordning) [PVF, GDPR]", 1, 15.8, True)]
    rows += [Line("(1) Vern av fysiske personer i forbindelse med behandling av personopplysninger er en "
                  "grunnleggende rettighet.", 1, 11.2, False)] * 3
    rows += [Line("KAPITTEL I Alminnelige bestemmelser", 2, 15.0, True),
             Line("Artikkel 1. Formål og mål", 2, 11.2, True),
             Line("Denne forordning fastsetter regler om vern av fysiske personer.", 2, 11.2, False)]
    chunks = chunk_lines(rows, "GDPR", min_chars=10, innledning="Fortale")
    assert [(c.seksjon, c.paragraf, c.kapittel) for c in chunks] == [
        ("Fortale", None, None),
        ("Artikkel 1. Formål og mål", "art1", "KAPITTEL I Alminnelige bestemmelser")]
    assert chunks[0].tekst.startswith("Lov om behandling av personopplysninger")


def test_articles_are_treated_as_paragraphs():
    chunks = chunk_lines(law(("Artikkel 6. Behandlingens lovlighet", True),
                             ("Behandling er bare lovlig dersom minst ett av følgende vilkår er oppfylt.", False)),
                         "GDPR", min_chars=10)
    assert chunks[0].paragraf == "art6"


# --- Søk -----------------------------------------------------------------------

def _source(id_, title, type_="lov", status="gjeldende", advarsel=None, alias=()):
    return Kilde(fil=f"{id_}.pdf", inkluder=True, id=id_, tittel=title, type=type_, status=status,
                 advarsel=advarsel, alias=tuple(alias))


@pytest.fixture
def index(tmp_path: Path):
    def doc(source: Kilde, *sections: tuple[str, str]) -> Dokument:
        rows = []
        for heading, body in sections:
            rows += [(heading, True), (body, False)]
        return Dokument(source, "x", chunk_lines(law(*rows), source.tittel or "", min_chars=10))

    documents = [
        doc(_source("koml", "Kommuneloven", alias=["koml"]),
            ("§ 14-11. Dekning av merforbruk", "Merforbruk i driftsregnskapet skal dekkes inn året etter."),
            ("§ 14-14. Vilkår for å ta opp lån", "Kommuner kan ta opp lån til investeringer i bygninger."),
            ("§ 11-8. Hastesaker", "Formannskapet kan treffe vedtak i saker som skal avgjøres av kommunestyret.")),
        doc(_source("selv", "Selvkostforskriften"),
            ("§ 5. Kapitalkostnader", "Kalkylerenten er lik årets gjennomsnittlige 3-måneders NIBOR med "
                                      "et tillegg på 0,7 prosentpoeng."),
            ("§ 8. Håndtering av overskudd og underskudd", "Overskudd skal avsettes til et selvkostfond.")),
        doc(_source("fvl25", "Forvaltningsloven (2025)", status="ikke_i_kraft",
                    advarsel="Ikke i kraft", alias=["fvl"]),
            ("§ 14-11. Klagefrist", "Klagefristen er tre uker fra vedtaket ble mottatt.")),
        doc(_source("veileder_kontoplan_kostra", "Kontoplanveileder", type_="veileder"),
            ("429 Merverdiavgift som gir rett til merverdiavgiftskompensasjon", "Arten omfatter mva som gir rett "
                                                                                "til kompensasjon."),
            ("1429 Annet", "Skal ikke treffes av kodeoppslag.")),
    ]
    con = duckdb.connect(str(tmp_path / "test.duckdb"))
    write_index(con, documents, FakeEmbedder.dimensjon)
    embed_missing(con, FakeEmbedder(), "", 8)
    yield con
    con.close()


def searcher(con, embedder=None) -> Regelverkssok:
    settings = {**SETTINGS, "ollama": {**SETTINGS["ollama"], "prefiks_sporsmal": ""}}
    return Regelverkssok(con, settings, embedder or FakeEmbedder(), synonyms={"underskudd": ["merforbruk"]})


def test_paragraph_lookup_comes_first(index):
    hits = searcher(index).search("Hva sier koml § 14-11?").treff
    assert (hits[0].dok_id, hits[0].paragraf, hits[0].metode) == ("koml", "14-11", "paragraf")


def test_not_in_force_is_excluded_by_default_and_flagged_when_asked(index):
    s = searcher(index)
    assert all(h.dok_id != "fvl25" for h in s.search("klagefrist tre uker").treff)
    hits = s.search("klagefrist tre uker", statuser=None).treff
    assert hits[0].dok_id == "fvl25"
    assert hits[0].status == "ikke_i_kraft" and hits[0].advarsel == "Ikke i kraft"


def test_synonyms_reach_legal_terms(index):
    hits = searcher(index, FakeEmbedder(fail=True)).search("Hvor fort må et underskudd dekkes?").treff
    assert hits[0].paragraf == "14-11"


def test_falls_back_to_keywords_when_embedding_fails(index):
    result = searcher(index, FakeEmbedder(fail=True)).search("kalkylerente NIBOR")
    assert result.treff[0].dok_id == "selv"
    assert result.merknader == ["Embedding utilgjengelig: bare ordsøk"]


def test_filters_by_document_type(index):
    assert searcher(index).search("kommunestyret", typer=["forskrift"]).treff == [] or all(
        h.dok_id == "selv" for h in searcher(index).search("kommunestyret", typer=["forskrift"]).treff)


def test_hits_carry_source_page_and_text(index):
    hit = searcher(index).search("§ 5 kalkylerente").treff[0]
    assert hit.tittel == "Selvkostforskriften"
    assert hit.side_fra >= 1 and "NIBOR" in hit.tekst


def test_kostra_code_lookup(index):
    hits = searcher(index).search("Hva skal føres på art 429?").treff
    assert (hits[0].seksjon.startswith("429 "), hits[0].metode) == (True, "kode")
    assert all(not h.seksjon.startswith("1429") or h.metode != "kode" for h in hits)


def test_guides_rank_below_binding_text_with_equal_relevance(index):
    settings = {**SETTINGS, "ollama": {**SETTINGS["ollama"], "prefiks_sporsmal": ""},
                "sok": {**SETTINGS["sok"], "vekter": {"type": {"veileder": 0.1}}}}
    con = index
    con.execute("UPDATE tekstbiter SET sok_tekst = 'kalkylerente nibor' WHERE dok_id IN ('selv', 'veileder_kontoplan_kostra') "
                "AND nr = 1")
    s = Regelverkssok(con, settings, FakeEmbedder(fail=True), synonyms={})
    con.execute("PRAGMA create_fts_index('tekstbiter', 'bit_id', 'sok_tekst', stemmer = 'norwegian', "
                "stopwords = 'stoppord', overwrite = 1)")
    order = [h.dok_id for h in s.search("kalkylerente nibor").treff]
    assert order.index("selv") < order.index("veileder_kontoplan_kostra")
