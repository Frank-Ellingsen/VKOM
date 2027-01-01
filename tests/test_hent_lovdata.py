"""Tester nedlastingen fra Lovdata med oppdiktede arkiver. Går aldri på nett."""

import io
import json
import tarfile

import pytest

from src.vector_search import hent_lovdata as hl

XML = ('<html><header><dl><dd class="title">Lov om pr&oslash;ving</dd>'
       '<dd class="lastChangeInForce">2026-07-01</dd></dl></header></html>')


def lag_arkiv(fil, navn):
    fil.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fil, "w:bz2") as tar:
        for n in navn:
            info = tarfile.TarInfo(n)
            info.size = len(XML)
            tar.addfile(info, io.BytesIO(XML.encode()))


@pytest.fixture
def kilde(tmp_path):
    mappe = tmp_path / "kilde"
    lag_arkiv(mappe / hl.ARKIV["nl"], ["nl/nl-20160617-073.xml", "nl/nl-20180622-083.xml"])
    lag_arkiv(mappe / hl.ARKIV["sf"], ["sf/sf-20190607-0714.xml"])
    return mappe


def test_dokumentnokkel():
    assert hl.dokumentnokkel("lov-2016-06-17-73") == hl.filnokkel("nl/nl-20160617-073.xml")
    assert hl.dokumentnokkel("FOR-2019-06-07-714") == hl.filnokkel("sf-20190607-0714.xml")
    with pytest.raises(hl.LovdataFeil):
        hl.dokumentnokkel("anskaffelsesloven")


def test_henter_og_trekker_ut_bare_onskede(kilde, tmp_path):
    ut = tmp_path / "ut"
    assert hl.kjor(["LOV-2016-06-17-73", "FOR-2019-06-07-714"], ut, api=kilde.as_uri() + "/") == 0
    assert {f.name for f in (ut / "xml").iterdir()} == {"nl-20160617-073.xml", "sf-20190607-0714.xml"}
    manifest = json.loads((ut / "manifest.json").read_text(encoding="utf-8"))
    assert manifest[hl.ARKIV["nl"]]["dokumenter"] == 2
    assert not list((ut / "arkiv").glob("*.del"))


def test_manglende_dokument_telles(kilde, tmp_path):
    assert hl.kjor(["LOV-1999-01-01-1"], tmp_path / "ut", api=kilde.as_uri() + "/") == 1


def test_odelagt_nedlasting_beholder_gammelt_arkiv(kilde, tmp_path):
    ut = tmp_path / "ut"
    hl.kjor(["LOV-2016-06-17-73"], ut, api=kilde.as_uri() + "/")
    arkiv = ut / "arkiv" / hl.ARKIV["nl"]
    for_ = arkiv.read_bytes()
    (kilde / hl.ARKIV["nl"]).write_bytes(for_[: len(for_) // 2])
    with pytest.raises(hl.LovdataFeil):
        hl.kjor(["LOV-2016-06-17-73"], ut, api=kilde.as_uri() + "/")
    assert arkiv.read_bytes() == for_
    assert not list(arkiv.parent.glob("*.del"))


def test_stier_i_arkivet_brukes_ikke(tmp_path):
    arkiv = tmp_path / "a.tar.bz2"
    lag_arkiv(arkiv, ["../../nl-20160617-073.xml"])
    funnet = hl.trekk_ut(arkiv, {("nl", "20160617", 73)}, tmp_path / "xml")
    assert list(funnet) == [tmp_path / "xml" / "nl-20160617-073.xml"]


def test_standard_er_kildelisten():
    assert {"LOV-2016-06-17-73", "LOV-2023-06-09-30"} <= set(hl.fra_kildelisten())


def test_metadata():
    assert hl.metadata(XML, "title") == "Lov om prøving"
    assert hl.metadata(XML, "lastChangeInForce") == "2026-07-01"
    assert hl.metadata(XML, "finnes_ikke") == "ikke oppgitt"
