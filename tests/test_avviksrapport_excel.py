import csv
from calendar import monthrange

import pytest
from openpyxl import load_workbook

from src.okonomi.rapport import Okonomidata
from src.reporting.avviksrapport_excel import KR, build_workbook

LUKKET = 8
# Ansvar, funksjon, konto, budsjett per måned, regnskap per måned
STRENGER = [("20110", "202", "101000", 1000, 1100), ("20110", "211", "105000", 200, 150),
            ("20210", "202", "101000", 500, 500), ("20210", "202", "177000", -300, -250)]


def skriv(sti, hode, rader):
    sti.parent.mkdir(parents=True, exist_ok=True)
    with sti.open("w", newline="", encoding="utf-8") as fil:
        csv.writer(fil, delimiter=";").writerows([hode, *rader])


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    mappe = tmp_path_factory.mktemp("pbi")
    skriv(mappe / "dim/dim_ansvar.csv", ["Ansvar_Kode", "Enhet_Navn", "Enhet_Type"],
          [["20110", "Skole A", "school"], ["20210", "Skole B", "school"]])
    skriv(mappe / "dim/dim_funksjon.csv", ["KOSTRA_Funksjon_ID", "KOSTRA_Funksjon_Navn"],
          [["202", "Grunnskole"], ["211", "SFO"]])
    skriv(mappe / "dim/dim_konto.csv", ["Kontokode_6Siffer", "Kontonavn", "KOSTRA_Art_4Siffer", "Hovedkategori_Navn"],
          [["101000", "Fastlønn", "1010", "Lønn"], ["105000", "Annen lønn", "1050", "Lønn"],
           ["177000", "Refusjon", "1770", "Inntekter"]])
    rader = []
    for ansvar, funksjon, konto, budsjett, regnskap in STRENGER:
        for m in range(1, 13):
            rader.append([ansvar, funksjon, konto, budsjett * m, budsjett * 12, f"2026-{m:02d}-{monthrange(2026, m)[1]}",
                          regnskap * m if m <= LUKKET else 0, f"2026-{LUKKET:02d}-31"])
    skriv(mappe / "fact/fact_tbl.csv", ["Ansvar", "Funksjon", "Konto", "Budsjett_HIA", "Arsbudsjett", "Dato",
                                        "Regnskap hiå. 2026", "Regnskap_tilgjengelig_tom"], rader)
    return Okonomidata(mappe)


@pytest.fixture(scope="module")
def wb(data, tmp_path_factory):
    sti = tmp_path_factory.mktemp("ut") / "rapport.xlsx"
    build_workbook(data).save(sti)
    return load_workbook(sti)


def test_month_lines_are_not_accumulated_and_reconcile(data):
    linjer = data.maanedslinjer()
    assert len(linjer) == len(STRENGER) * 12
    assert {rad[7] for rad in linjer if rad[0] == "20110" and rad[4] == "101000"} == {1000}
    assert all((rad[8] is None) == (rad[6] > LUKKET) for rad in linjer)
    total = data.rapport()["total"]
    assert sum(rad[8] or 0 for rad in linjer) == pytest.approx(total["regnskap"])
    assert sum(rad[7] for rad in linjer if rad[6] <= LUKKET) == pytest.approx(total["budsjett"])
    assert sum(rad[7] for rad in linjer) == pytest.approx(total["arsbudsjett"])


def test_sheets_and_selectors(wb):
    assert wb.sheetnames == ["Sammendrag", "Enhet", "Data", "Kontroll", "Forutsetninger"]
    assert wb["Sammendrag"]["C4"].value == LUKKET
    assert wb["Sammendrag"].data_validations.dataValidation[0].formula1 == '"1,2,3,4,5,6,7,8"'
    assert wb["Data"].tables["Avviksdata"].ref == f"A1:J{len(STRENGER) * 12 + 1}"


def test_amounts_are_formulas_with_overspend_positive(wb):
    ws = wb["Sammendrag"]
    for rad in (11, 12):
        assert all(str(ws[f"{kol}{rad}"].value).startswith("=") for kol in "CDEFGHIJ")
        assert ws[f"E{rad}"].value == f"=ROUND(D{rad}-C{rad},2)"
    assert wb["Data"]["J2"].value == '=IF(I2="","",I2-H2)'
    assert wb["Data"]["H2"].number_format == KR == '#,##0.00 "kr"'


def test_control_sheet_holds_source_figures(data, wb):
    kilde = {(r[0], r[2]): r[3] for r in wb["Kontroll"].iter_rows(min_row=7, values_only=True)}
    for e in data.rapport()["per_enhet"]:
        assert kilde[e["kode"], "Regnskap hittil"] == e["regnskap"]
        assert kilde[e["kode"], "Årsbudsjett"] == e["arsbudsjett"]


def test_single_unit_file_has_no_other_units(data):
    wb = build_workbook(data, enhet="20110")
    tekst = " ".join(str(v) for ws in wb for rad in ws.iter_rows(values_only=True) for v in rad if v is not None)
    assert "Skole A" in tekst
    assert not any(ord_ in tekst for ord_ in ("20210", "Skole B", "Refusjon"))


@pytest.mark.parametrize("valg", [{"maaned": 9}, {"enhet": "99999"}])
def test_invalid_choice_is_rejected(data, valg):
    with pytest.raises(ValueError):
        build_workbook(data, **valg)
