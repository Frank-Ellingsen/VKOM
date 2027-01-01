"""Tester XML-parseren med en oppdiktet lov, og at kilder uten sider vises riktig."""

import duckdb
import pytest

from src.okonomi.kontroll import Kontroll
from src.reporting.ai_ark import _kilde
from src.vector_search.config import Kilde, load_settings
from src.vector_search.ingest_laws import IngestError, check_sources, read_documents, write_index
from src.vector_search.lovdata import LovdataFormatfeil, les_lovdata
from src.vector_search.search import Regelverkssok

LANG = " ".join(["Dette er en setning i et langt ledd."] * 60)
LOV = f"""<!DOCTYPE html><html lang="nb"><head><title>Prøvelova</title></head><body>
<header class="documentHeader"><dl><dt class="dateInForce">I kraft</dt><dd class="dateInForce">2020-01-01</dd>
<dt class="lastChangeInForce">Endret</dt><dd class="lastChangeInForce">2026-07-01</dd></dl></header>
<main class="documentBody"><h1>Prøvelova</h1>
<section class="section"><h2>Første del</h2><section class="section"><h3>Kapittel 1. Innledning</h3>
<article class="legalArticle"><h4 class="legalArticleHeader"><span>§ 1-1</span>. <span>Formål</span></h4>
<article class="legalP">Loven<sup class="footnotereference">1</sup> gjelder for <a href="x">kommuner</a>:<ol>
<li data-name="a."><article class="listArticle"><article class="legalP">skoler, og</article></article></li>
<li data-name="b."><article class="listArticle"><article class="legalP">barnehager.</article></article></li></ol></article>
<article class="legalP">Andre ledd.</article>
<article class="changesToParent">Endret ved lov 1 juli 2026.</article>
<footer class="footnotes"><article class="footnote">Fra 2020.</article></footer></article>
<article class="legalArticle"><h4><span>§ 1-2</span>. <span>(Opphevet)</span></h4></article>
<article class="legalArticle"><h4><span>§ 1-2 a</span>. <span>Lang paragraf</span></h4>
<article class="legalP">{LANG}</article></article>
</section></section></main></body></html>"""


@pytest.fixture
def lov(tmp_path):
    (tmp_path / "nl-20200101-001.xml").write_text(LOV, encoding="utf-8")
    return Kilde(fil="nl-20200101-001.xml", inkluder=True, id="provelova", tittel="Prøvelova", type="lov")


def test_paragrafer_lister_og_versjon(lov, tmp_path):
    versjon, biter = les_lovdata(tmp_path / lov.fil)
    assert versjon == "2026-07-01"
    assert (biter[0].paragraf, biter[0].kapittel) == ("1-1", "Kapittel 1. Innledning")
    assert biter[0].tekst == ("§ 1-1. Formål\nLoven gjelder for kommuner:\na. skoler, og\nb. barnehager.\nAndre ledd.")
    assert {b.paragraf for b in biter} == {"1-1", "1-2a"}  # opphevet paragraf er ikke med


def test_lange_ledd_deles_ved_setningsslutt(lov, tmp_path):
    biter = [b for b in les_lovdata(tmp_path / lov.fil, 500)[1] if b.paragraf == "1-2a"]
    assert len(biter) > 1
    assert all(len(b.tekst) <= 500 and b.tekst.endswith(".") for b in biter)
    assert " ".join(" ".join(b.tekst for b in biter).split()) == f"§ 1-2 a. Lang paragraf {LANG}"


@pytest.mark.parametrize("innhold", ["<html><body>", "<html><body/></html>",
                                     '<html><body><main class="documentBody"><p>x</p></main></body></html>'])
def test_ukjent_format_stopper(tmp_path, innhold):
    fil = tmp_path / "nl-20200101-001.xml"
    fil.write_text(innhold, encoding="utf-8")
    with pytest.raises(LovdataFormatfeil):
        les_lovdata(fil)


def test_manglende_fil_forklarer_hva_som_skal_kjores(lov, tmp_path):
    with pytest.raises(IngestError, match="hent_lovdata"):
        check_sources([lov], tmp_path, tmp_path / "tom")


def test_kilde_uten_side_viser_paragraf(lov, tmp_path):
    assert check_sources([lov], tmp_path, tmp_path) == [lov]
    settings = load_settings()
    con = duckdb.connect()
    write_index(con, read_documents([lov], tmp_path, settings, tmp_path), 8)
    sok = Regelverkssok(con, settings, None, synonyms={})
    treff = sok.search("§ 1-1").treff[0]
    assert (treff.sider, treff.versjon, treff.seksjon) == ("", "2026-07-01", "§ 1-1. Formål")

    kontroll = Kontroll(sok)
    kontroll.cfg = {"hjemler": {"x": {"dok": "provelova", "paragraf": "1-1", "sitat": "Andre ledd"}}}
    hjemmel = kontroll.hjemmel("x")
    assert hjemmel["bekreftet"] and hjemmel["side"] is None
    kilde = _kilde({"dokument": "Prøvelova", "seksjon": treff.seksjon, "side": treff.sider, "utdrag": "x", "advarsel": None})
    assert kilde == "Prøvelova, § 1-1. Formål: «x»"
