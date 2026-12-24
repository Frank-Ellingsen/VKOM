import re
import zipfile

import pytest
from openpyxl import load_workbook

from src.database.generate_pbi import generer
from src.okonomi.rapport import Okonomidata
from src.reporting.budsjettrapport_excel import build_workbook, filnavn, fjern_spor, lag_rapporter

ENHET = "90110"


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    mappe = tmp_path_factory.mktemp("pbi")
    generer(mappe)
    return Okonomidata(mappe)


@pytest.fixture(scope="module")
def filer(data, tmp_path_factory):
    ut = tmp_path_factory.mktemp("ut")
    return lag_rapporter(data, [None, ENHET], data.siste_maaned, ut, bruk_excel=False)


def test_dashboard_has_no_hardcoded_figures(filer):
    for fil in filer:
        wb = load_workbook(fil)
        for ark in ("Rapport", "Detaljer", "Beregning", "Kommentarer"):
            tall = [c.coordinate for rad in wb[ark].iter_rows() for c in rad if isinstance(c.value, (int, float))]
            assert not tall, f"{fil.name} {ark}: {tall}"


def test_unit_file_holds_only_its_own_data(data, filer):
    with zipfile.ZipFile(filer[1]) as z:
        innhold = " ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist())
    assert ENHET in innhold
    for e in data.enheter():
        if e["kode"] != ENHET:
            assert e["navn"] not in innhold and f"{e['kode']} - " not in innhold


def test_data_reconciles_with_economy_module(data, filer):
    for fil, enhet in zip(filer, (None, ENHET)):
        rader = list(load_workbook(fil)["Data"].iter_rows(min_row=2, values_only=True))
        total = data.rapport(enhet)["total"]
        hittil = [r for r in rader if r[4] <= data.siste_maaned]
        assert sum(r[5] for r in hittil) == pytest.approx(total["budsjett"])
        assert sum(r[6] for r in hittil) == pytest.approx(total["regnskap"])
        assert sum(r[5] for r in rader) == pytest.approx(total["arsbudsjett"])


def test_overspend_is_positive_and_month_is_selectable(data, filer):
    wb = load_workbook(filer[1])
    formler = {r[0]: r[1] for r in wb["Beregning"].iter_rows(min_row=5, max_row=16, max_col=2, values_only=True)}
    assert formler["Avvik"] == "=ROUND(kRegnskap-kBudsjett,2)"
    assert "tData[Vis],1" in formler["Regnskap"]  # følger slicerne
    valg = wb["Rapport"].data_validations.dataValidation[0]
    assert valg.formula1 == f"Forutsetninger!$A$20:$A${19 + data.siste_maaned}"


def test_formulas_only_use_defined_names_that_exist(filer):
    wb = load_workbook(filer[0])
    brukt = {n for ark in wb for rad in ark.iter_rows() for c in rad if isinstance(c.value, str) and c.value.startswith("=")
             for n in re.findall(r"\bk[A-Z]\w+", re.sub(r'"[^"]*"', "", c.value))}
    assert brukt and brukt <= set(wb.defined_names)


def test_existing_files_with_comments_are_not_overwritten(data, filer):
    foer = filer[1].read_bytes()
    with pytest.raises(FileExistsError):
        lag_rapporter(data, [ENHET], data.siste_maaned, filer[1].parent, bruk_excel=False)
    assert filer[1].read_bytes() == foer


def test_file_name_and_invalid_choices(data):
    assert re.fullmatch(rf"budsjettrapport_{data.aar}_08_{ENHET}_[\w-]+\.xlsx", filnavn(data, ENHET, 8))
    for valg in ({"enhet": "99999"}, {"maaned": data.siste_maaned + 1}):
        with pytest.raises(ValueError):
            build_workbook(data, **valg)


def test_user_name_and_path_are_removed_before_sharing(tmp_path):
    inn, ut = tmp_path / "inn.xlsx", tmp_path / "ut.xlsx"
    with zipfile.ZipFile(inn, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook><mc:AlternateContent a="1"><x15ac:absPath url="C:\\Users\\kari\\"/>'
                                      "</mc:AlternateContent><sheets/></workbook>")
        z.writestr("docProps/core.xml", "<cp:lastModifiedBy>Kari</cp:lastModifiedBy>")
    fjern_spor(inn, ut)
    with zipfile.ZipFile(ut) as z:
        assert z.read("xl/workbook.xml") == b"<workbook><sheets/></workbook>"
        assert z.read("docProps/core.xml") == b"<cp:lastModifiedBy>Budsjettrapport</cp:lastModifiedBy>"
