"""Innsetting i eksisterende arbeidsbøker: feil fil, feil tall eller andres arbeid skal aldri overskrives."""

import shutil

import pytest
from openpyxl import Workbook, load_workbook

from src.database.generate_pbi import generer
from src.okonomi import utkast
from src.okonomi.rapport import Okonomidata
from src.okonomi.utkast import skriv_utkast
from src.reporting.ai_ark import ARK, HODERAD
from src.reporting.ai_ark_i_fil import HoppOver, endringer, erstatt, finn_enhet, klargjor
from src.reporting.avviksrapport_excel import build_workbook


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    mappe = tmp_path_factory.mktemp("pbi")
    generer(mappe)
    return Okonomidata(mappe)


@pytest.fixture
def enhet(data):
    return data.enheter()[0]["kode"]


@pytest.fixture
def fil(data, enhet, tmp_path, monkeypatch):
    monkeypatch.setattr(utkast, "ROOT", tmp_path)
    kontroll = {"status": "administrativ", "etikett": "Ok", "organ": "X", "hjemler": [], "begrunnelse": [], "relaterte": [
        {"dokument": "Testlov", "seksjon": "§ 1", "side": "3", "utdrag": "Kommunen skal " + "x " * 300, "advarsel": None}]}
    skriv_utkast(data, enhet, 8, "lokal", {"modell": "Falsk", "merknader": [], "tiltak": [
        {"horisont": "lang", "tittel": "Tiltak", "tekst": "Tekst", "risiko": "", "gjelder": [enhet], "gjelder_navn": ["A"],
         "belop": 1.0, "merknader": [], "kontroll": kontroll}]})
    sti = tmp_path / "rapport.xlsx"
    build_workbook(data, enhet=enhet).save(sti)
    return sti


def test_unit_is_found_and_changed_figures_are_rejected(data, enhet, fil):
    assert finn_enhet(load_workbook(fil), data, 8) == enhet
    assert finn_enhet(build_workbook(data), data, 8) is None
    wb = load_workbook(fil)
    wb["Data"]["I2"] = wb["Data"]["I2"].value + 100
    with pytest.raises(HoppOver, match="stemmer ikke"):
        finn_enhet(wb, data, 8)
    with pytest.raises(HoppOver, match="mangler arket Data"):
        finn_enhet(Workbook(), data, 8)


def test_open_file_missing_draft_and_human_review_are_skipped(data, enhet, fil, tmp_path):
    with pytest.raises(HoppOver, match="ikke noe AI-utkast"):
        klargjor(fil, 0, data, 8, "claude", tmp_path)
    laas = fil.with_name("~$rapport.xlsx")
    laas.touch()
    with pytest.raises(HoppOver, match="åpen i Excel"):
        klargjor(fil, 0, data, 8, "lokal", tmp_path)
    laas.unlink()
    wb = load_workbook(fil)
    ws = wb.create_sheet(ARK)
    ws.cell(HODERAD, 12, "Beslutning")
    ws.cell(HODERAD + 1, 12, "Godkjent")
    wb.save(fil)
    with pytest.raises(HoppOver, match="vurderinger"):
        klargjor(fil, 0, data, 8, "lokal", tmp_path)


def test_file_is_replaced_only_when_nothing_else_changed(data, fil, tmp_path, monkeypatch):
    original = fil.read_bytes()
    j = klargjor(fil, 0, data, 8, "lokal", tmp_path)
    kilde = load_workbook(j["jobb"]["ark"])[ARK]
    assert "Testlov, side 3: «Kommunen skal" in kilde.cell(HODERAD + 1, 11).value
    ferdig = load_workbook(j["jobb"]["bok"])
    ferdig.create_sheet(ARK)
    ferdig.save(j["jobb"]["bok"])
    assert endringer(j["foer"], tmp_path / "0_bok.xlsx") == []
    erstatt(j, tmp_path / "sikkerhet")
    assert ARK in load_workbook(fil).sheetnames
    assert (tmp_path / "sikkerhet" / fil.name).read_bytes() == original

    j = klargjor(fil, 1, data, 8, "lokal", tmp_path)
    ferdig = load_workbook(j["jobb"]["bok"])
    ferdig["Data"]["H2"] = 1
    ferdig.save(j["jobb"]["bok"])
    foer = fil.read_bytes()
    with pytest.raises(HoppOver, match="Data!H2"):
        erstatt(j, tmp_path / "sikkerhet2")
    shutil.copy2(j["foer"], j["jobb"]["bok"])
    fil.write_bytes(foer + b" ")
    with pytest.raises(HoppOver, match="endret mens"):
        erstatt(j, tmp_path / "sikkerhet2")
    assert fil.read_bytes() == foer + b" "
