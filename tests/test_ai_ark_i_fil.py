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
from src.reporting.prognose_ark import PROGNOSEARK, legg_til_lonnsprognose, legg_til_prognose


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


# --- Prognoseanalyse ---

def _rader(ws):
    hode = next(c.row for c in ws["A"] if c.value == "Ansvar")
    ut = []
    for r in ws.iter_rows(min_row=hode + 1, values_only=True):
        if r[1] is None:
            return ut
        ut.append(r)
    return ut


def test_forecast_tab_has_total_salary_and_other_for_every_unit(data):
    wb = Workbook()
    legg_til_prognose(wb, data, None, 8)
    rader = _rader(wb[PROGNOSEARK])
    navn = [f"{e['kode']} - {e['navn']}" for e in data.enheter()]
    assert [r[0] for r in rader if r[1] == "Totalt"] == ["Alle enheter", *navn]
    for n, enhet in zip(["Alle enheter", *navn], [None, *(e["kode"] for e in data.enheter())]):
        total, lonn, andre = [r for r in rader if r[0] == n]
        assert lonn[1] == "Lønn og sosiale utgifter"
        for kol in range(2, 7):  # beløpene summerer. Intervallene gjør det ikke.
            assert lonn[kol] + andre[kol] == pytest.approx(total[kol], abs=0.05)
        fasit = data.rapport(enhet, 8)["total"]
        assert (total[4], total[5]) == (pytest.approx(fasit["avvik"], abs=0.05), pytest.approx(fasit["arsavvik"], abs=0.05))
    assert not [c for rad in wb[PROGNOSEARK].iter_rows() for c in rad if c.data_type == "f"]


def test_forecast_tab_for_one_unit_shows_no_other_unit(data, enhet):
    wb = Workbook()
    legg_til_prognose(wb, data, enhet, 8)
    tekst = " ".join(str(v) for r in wb[PROGNOSEARK].iter_rows(values_only=True) for v in r if v is not None)
    andre = [e for e in data.enheter() if e["kode"] != enhet]
    assert not [e for e in andre if e["navn"] in tekst or e["kode"] in tekst.split()]
    assert len(wb[PROGNOSEARK]._charts) == 2


def test_forecast_can_be_inserted_without_an_ai_draft(data, fil, tmp_path):
    j = klargjor(fil, 0, data, 8, None, tmp_path, med_prognose=True)
    assert j["jobb"]["navn"] == [PROGNOSEARK]
    j = klargjor(fil, 1, data, 8, "lokal", tmp_path, med_prognose=True)
    assert j["jobb"]["navn"] == [PROGNOSEARK, ARK]


def _lonnsbudsjett(hittil=880):
    wb = Workbook()
    s = wb.active
    s.title = "Sammendrag"
    s["A1"], s["A2"] = "Lønnsbudsjett 2026: test", "Regnskap til og med måned 8. Generert nå."
    s.append([])
    s.append(["Ansvar", "Navn", "Budsjett alle lønnskonti", "Regnskap hittil"])
    s.append(["2100", "Barnehage A", 1200, hittil])
    m = wb.create_sheet("Måned")
    m["A1"] = "Tittel"
    m.append([])
    m.append(["Måned", "Ansvar", "Konto", "Budsjett", "Regnskap"])
    for i in range(1, 13):
        m.append([i, "2100", "101000", 100, 110 if i <= 8 else 999])  # posteringer etter august skal ikke være med
    return wb


def test_salary_budget_uses_its_own_figures_up_to_its_own_closing_month(data, tmp_path):
    wb = Workbook()
    legg_til_lonnsprognose(wb, _lonnsbudsjett())
    rader = _rader(wb[PROGNOSEARK])
    assert [r[0] for r in rader] == ["Alle ansvar i lønnsbudsjettet", "2100 - Barnehage A"]
    assert rader[1][2:6] == (1200, 880, 80, 120)
    with pytest.raises(ValueError, match="stemmer ikke"):
        legg_til_lonnsprognose(Workbook(), _lonnsbudsjett(hittil=900))
    sti = tmp_path / "lonn.xlsx"
    _lonnsbudsjett().save(sti)
    assert klargjor(sti, 7, data, 8, "lokal", tmp_path, med_prognose=True)["jobb"]["navn"] == [PROGNOSEARK]
    with pytest.raises(HoppOver, match="annen datakilde"):
        klargjor(sti, 8, data, 8, "lokal", tmp_path)
