"""Lærernormen: gruppestørrelse, handlingsrom og advarsel når et tiltak går ut over normen."""

import pytest

from src.database.generate_pbi import generer
from src.okonomi.kontroll import Kontroll
from src.okonomi.laerernorm import Laerernorm, Skoletrinn, les_laerernorm, main
from src.okonomi.plan import lag_plan
from src.okonomi.rapport import DataFeil, Okonomidata
from src.okonomi.utkast import fingeravtrykk

HODE = "Ansvar;Hovedtrinn;Elevtimer;Timer_tilrettelagt;Timer_saerskilt_norsk;Laerertimer"
AARSVERK = 650_000  # fastlønn per årsverk i config


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    mappe = tmp_path_factory.mktemp("pbi")
    generer(mappe)
    return Okonomidata(mappe)


@pytest.fixture
def skriv_fil(data):
    """Bytter ut innholdet i laerertimer.csv og setter det tilbake etterpå."""
    fil = data.mappe / "skole/laerertimer.csv"
    original = fil.read_bytes()
    yield lambda *rader: fil.write_text("\n".join([HODE, *rader]) + "\n", encoding="utf-8")
    fil.write_bytes(original)


def norm(*trinn: tuple[str, float, float]) -> Laerernorm:
    return Laerernorm([Skoletrinn("99001", t, elev, laerer) for t, elev, laerer in trinn])


def skole(kode: str = "99001", fastlonn_aar: float = 10_000_000) -> dict:
    base = {"variabel_lonn": 100_000.0, "innkjop": 50_000.0, "vakanse": fastlonn_aar / 12, "bemanningsplan": fastlonn_aar / 12}
    return {"kode": kode, "navn": f"Skole {kode}", "skole": True, "barnehage": False, "base": base}


def tiltak(aarsverk: float, type_: str = "bemanningsplan", kode: str = "99001", fastlonn_aar: float = 10_000_000) -> dict:
    return {"type": type_, "horisont": "lang", "kilde": "regel", "tittel": "T", "tekst": "T",
            "enheter": [{"kode": kode, "navn": "x", "belop": 1.0, "andel": aarsverk * AARSVERK / fastlonn_aar}]}


def test_group_size_excludes_special_and_language_hours(skriv_fil, data):
    skriv_fil("90110;1-4;100000;6000;4000;6000")
    [t] = les_laerernorm(data).trinn
    assert t.elevtimer == 90_000
    assert t.gruppestorrelse == 15.0 and t.margin_aarsverk == 0 and not t.brudd


@pytest.mark.parametrize("hovedtrinn, maks, arsramme", [("1-4", 15, 741), ("5-7", 20, 741), ("8-10", 20, 664)])
def test_limit_and_room_per_stage(hovedtrinn, maks, arsramme):
    t = Skoletrinn("99001", hovedtrinn, maks * 1000, 1000 + arsramme)
    assert t.margin_aarsverk == pytest.approx(1.0)
    assert not t.brudd
    assert Skoletrinn("99001", hovedtrinn, maks * 1000 + 1, 1000).brudd


@pytest.mark.parametrize("aarsverk, status", [(0.9, "vilkar"), (1.1, "avklar")])
def test_cut_beyond_the_room_must_be_clarified(monkeypatch, aarsverk, status):
    kontroll = Kontroll(None, norm(("1-4", 15_000, 1000 + 741)))
    monkeypatch.setattr(kontroll, "hjemmel", lambda n: {"id": n, "bekreftet": True, "dokument": n, "sted": "§ 1"})
    k = kontroll.vurder(tiltak(aarsverk), [skole()])
    assert k["status"] == status
    tekst = " ".join(k["begrunnelse"])
    assert "§ 12-19" in tekst and "1,0 årsverk" in tekst
    assert ("bryter det lærernormen" in tekst) is (status == "avklar")


def test_uneven_room_is_mentioned_when_one_stage_is_tight():
    linjer, brudd = norm(("1-4", 15_000, 1000 + 74.1), ("5-7", 20_000, 1000 + 1482)).vurder(tiltak(1.0), [skole()])
    assert not brudd
    assert "1-4" in linjer[0] and "fordel" in linjer[0]


def test_existing_breach_is_not_offset_by_another_stage():
    """Ledige timer på 5.-7. trinn retter ikke opp et brudd på 1.-4. trinn."""
    linjer, brudd = norm(("1-4", 15_000, 900), ("5-7", 20_000, 3000)).vurder(tiltak(0.1), [skole()])
    assert brudd and "allerede" in linjer[0] and "16,7" in linjer[0]


def test_only_permanent_positions_and_schools_are_checked():
    n = norm(("1-4", 15_000, 1000))
    assert n.vurder(tiltak(5, "variabel_lonn"), [skole()]) == ([], False)
    assert n.vurder(tiltak(5), [skole() | {"skole": False}]) == ([], False)


def test_school_without_hours_is_reported_as_not_checked():
    linjer, brudd = norm(("1-4", 15_000, 1000)).vurder(tiltak(1, kode="99002"), [skole("99002")])
    assert not brudd and "ikke kontrollert" in linjer[0]


def test_missing_file_changes_nothing(data):
    fil = data.mappe / "skole/laerertimer.csv"
    borte = fil.with_suffix(".borte")
    med = fingeravtrykk(data, 8)
    fil.rename(borte)
    try:
        assert les_laerernorm(data) is None
        assert fingeravtrykk(data, 8) != med
    finally:
        borte.rename(fil)
    assert fingeravtrykk(data, 8) == med


@pytest.mark.parametrize("rad, melding", [
    ("90110;1-7;100;0;0;10", "hovedtrinn"),
    ("99999;1-4;100;0;0;10", "ukjent ansvar"),
    ("90110;1-4;100;0;0;0", "lærertimer"),
    ("90110;1-4;100;60;60;10", "elevtimer"),
    ("90110;1-4;100;-5;0;10", "elevtimer"),
    ("90110;1-4;abc;0;0;10", "tall"),
    ("90110;1-4;nan;0;0;10", "tall"),
    ("90110;1-4;100;0;0", "tall"),
    ("90110;1-4;100;0;0;10\n90110;1-4;100;0;0;10", "to ganger"),
])
def test_invalid_rows_stop_with_a_clear_message(skriv_fil, data, rad, melding):
    skriv_fil(rad)
    with pytest.raises(DataFeil, match=melding):
        les_laerernorm(data)


def test_decimal_comma_is_accepted(skriv_fil, data):
    skriv_fil("90110;1-4;100,5;0;0;10")
    assert les_laerernorm(data).trinn[0].elevtimer == 100.5


def test_missing_column_stops(data, skriv_fil):
    (data.mappe / "skole/laerertimer.csv").write_text("Ansvar;Hovedtrinn\n90110;1-4\n", encoding="utf-8")
    with pytest.raises(DataFeil, match="Elevtimer"):
        les_laerernorm(data)


def test_demo_data_warns_for_at_least_one_school(data):
    """Demoen skal vise poenget: samme kuttsats er trygg på én skole og bryter normen på en annen."""
    n = les_laerernorm(data)
    enheter, kort, lang, _ = lag_plan(data)
    assert {t.ansvar for t in n.trinn} == {e["kode"] for e in enheter if e["skole"]}
    svar = [n.vurder(a, enheter) for a in kort["tiltak"] + lang["tiltak"]]
    assert any(brudd for _, brudd in svar)
    assert any("innenfor" in linje for linjer, _ in svar for linje in linjer)


def test_plan_for_one_unit_never_names_another(data):
    n = les_laerernorm(data)
    navn = {e["kode"]: e["navn"] for e in data.enheter()}
    enheter, kort, lang, _ = lag_plan(data, "90110")
    tekst = " ".join(linje for a in kort["tiltak"] + lang["tiltak"] for linje in n.vurder(a, enheter)[0])
    assert navn["90110"] in tekst
    assert not any(v in tekst for k, v in navn.items() if k != "90110")


def test_command_line(data, skriv_fil, capsys):
    assert main(["--mappe", str(data.mappe)]) == 0
    assert "Furulia" in capsys.readouterr().out
    skriv_fil("90110;1-4;16000;0;0;1000")
    assert main(["--mappe", str(data.mappe)]) == 1
    assert "Brudd" in capsys.readouterr().out
