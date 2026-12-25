"""AI-delen skal være adskilt fra data og regler, og arket skal ikke påvirke rapporttallene."""

import ast
from pathlib import Path

import pytest
from openpyxl import load_workbook

from src.agents.lag_utkast import lag_utkast
from src.database.generate_pbi import generer
from src.llm_gateway.gateway import LLMFeil
from src.okonomi import utkast
from src.okonomi.config import ROOT
from src.okonomi.kontroll import Kontroll
from src.okonomi.rapport import Okonomidata
from src.okonomi.utkast import UtkastFeil, les_utkast, skriv_utkast
from src.reporting import avviksrapport_excel, budsjettrapport_excel
from src.reporting.ai_ark import ARK, HODERAD, legg_til_ai_ark

FORSLAG = {"forslag": [{"horisont": "lang", "type": "innkjop", "enheter": ["ALLE"], "andel_prosent": 5,
                        "tittel": "=1+1 Samordne innkjøp", "tiltak": "Leder samler bestillinger én gang i måneden.",
                        "risiko": "Utsatt behov."}]}


class FalskModell:
    navn = "Falsk"

    def __init__(self, feil: bool = False) -> None:
        self.kall, self.feil = 0, feil

    async def svar(self, system: str, melding: str, skjema: dict) -> dict:
        self.kall += 1
        if self.feil:
            raise LLMFeil("nede")
        return FORSLAG


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    mappe = tmp_path_factory.mktemp("pbi")
    generer(mappe)
    return Okonomidata(mappe)


@pytest.fixture
def mappe(tmp_path, monkeypatch):
    """Utkastene skrives til en egen mappe, aldri til data/."""
    monkeypatch.setattr(utkast, "ROOT", tmp_path)
    return tmp_path


@pytest.fixture
def enhet(data):
    return max(data.grunnlag(), key=lambda e: e["behov"])["kode"]


def _importer(fil: Path) -> set[str]:
    ut = set()
    for node in ast.walk(ast.parse(fil.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            ut |= {n.name for n in node.names}
        elif isinstance(node, ast.ImportFrom):
            ut |= {node.module or ""} | {f"{node.module}.{n.name}" for n in node.names}
    return ut


@pytest.mark.parametrize("lag", ["okonomi", "reporting", "database", "dashboard"])
def test_data_rules_and_reports_never_import_ai(lag):
    forbudt = ("src.agents", "src.llm_gateway", "anthropic", "openai", "google", "ollama")
    for fil in (ROOT / "src" / lag).glob("*.py"):
        brudd = {i for i in _importer(fil) if any(i == f or i.startswith(f + ".") for f in forbudt)}
        assert not brudd, f"{fil.name}: {brudd}"


def _celler(wb):
    return {(ws.title, c.coordinate): c.value for ws in wb if ws.title != ARK for rad in ws.iter_rows() for c in rad}


@pytest.mark.parametrize("bygg", [lambda d, e: budsjettrapport_excel.build_workbook(d, e),
                                  lambda d, e: avviksrapport_excel.build_workbook(d, enhet=e)])
def test_ai_sheet_changes_no_other_sheet(data, mappe, enhet, bygg):
    assert lag_utkast(data, [enhet], 8, "lokal", FalskModell(), Kontroll(None)) == []
    uten, med = bygg(data, enhet), bygg(data, enhet)
    legg_til_ai_ark(med, data, enhet, 8, "lokal")
    assert med.sheetnames == [*uten.sheetnames, ARK]
    assert _celler(med) == _celler(uten)
    assert not any(ARK in str(v) for v in _celler(med).values())
    assert not any(ARK in n.attr_text for n in med.defined_names.values())


def test_sheet_content_is_static_text_and_rule_based_amounts(data, mappe, enhet, tmp_path):
    lag_utkast(data, [enhet], 8, "lokal", FalskModell(), Kontroll(None))
    a = les_utkast(data, enhet, 8, "lokal")["resultat"]["tiltak"][0]
    wb = budsjettrapport_excel.build_workbook(data, enhet)
    legg_til_ai_ark(wb, data, enhet, 8, "lokal")
    wb.save(tmp_path / "x.xlsx")
    ws = load_workbook(tmp_path / "x.xlsx")[ARK]
    assert ws.cell(HODERAD + 1, 2).value.startswith("=1+1")
    assert all(c.data_type != "f" for rad in ws.iter_rows() for c in rad)  # modelltekst blir aldri en formel
    base = next(e for e in data.grunnlag() if e["kode"] == enhet)["base"]["innkjop"]
    assert ws.cell(HODERAD + 1, 6).value == a["belop"] == pytest.approx(base * 0.05 * 12, abs=0.01)
    assert ws.cell(HODERAD + 1, 7).value == "Må avklares"  # uten indeks er ingen hjemmel bekreftet


def test_valid_draft_is_reused_and_stale_draft_is_rejected(data, mappe, enhet, monkeypatch):
    modell = FalskModell()
    lag_utkast(data, [enhet], 8, "lokal", modell, Kontroll(None))
    kall = modell.kall
    lag_utkast(data, [enhet], 8, "lokal", modell, Kontroll(None))
    assert modell.kall == kall
    monkeypatch.setattr(utkast, "fingeravtrykk", lambda *a: "endret")
    with pytest.raises(UtkastFeil, match="utdatert"):
        les_utkast(data, enhet, 8, "lokal")


def test_draft_for_other_units_is_rejected(data, mappe, enhet):
    skriv_utkast(data, enhet, 8, "lokal", {"modell": "x", "merknader": [], "tiltak": [{"gjelder": [enhet, "99999"]}]})
    with pytest.raises(UtkastFeil, match="annen enhet"):
        les_utkast(data, enhet, 8, "lokal")


def test_report_is_made_without_draft_and_model_failure_is_reported(data, mappe, enhet):
    assert lag_utkast(data, [enhet], 8, "lokal", FalskModell(feil=True), Kontroll(None)) == [enhet]
    wb = budsjettrapport_excel.build_workbook(data, enhet)
    legg_til_ai_ark(wb, data, enhet, 8, "lokal")
    assert "ikke noe AI-utkast" in wb[ARK]["A4"].value
