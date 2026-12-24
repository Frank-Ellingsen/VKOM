"""De syntetiske Power BI-filene skal følge reglene for faktatabellen og kunne brukes av økonomimodulen."""

import re

import duckdb
import pytest

from src.database.generate_pbi import FAKTA_HODE, fordel, generer
from src.okonomi.config import ROOT
from src.okonomi.rapport import Okonomidata

LUKKET = 8
TABELLER = ROOT / "powerbi/Kom-Rep-Project.SemanticModel/definition/tables"
FILER = {"Dim_Ansvar": "dim/dim_ansvar.csv", "Dim_Funksjon": "dim/dim_funksjon.csv", "Dim_Konto": "dim/dim_konto.csv",
         "Dim_Prosjekt": "dim/dim_prosjekt.csv", "Dim_Dato": "dim/Dim_Dato.csv", "fact_tbl": "fact/fact_tbl.csv"}


@pytest.fixture(scope="module")
def mappe(tmp_path_factory):
    ut = tmp_path_factory.mktemp("pbi")
    generer(ut, LUKKET)
    return ut


@pytest.fixture(scope="module")
def con(mappe):
    with duckdb.connect() as c:
        c.read_csv(str(mappe / FILER["fact_tbl"]), sep=";", header=True).create("f")
        yield c


@pytest.mark.parametrize("tabell", FILER)
def test_kolonnene_power_query_leser_finnes(mappe, tabell):
    m = (TABELLER / f"{tabell}.tmdl").read_text(encoding="utf-8")
    kolonner = set(re.findall(r'\{"([^"]+)", (?:type|Int64|Currency)', m))
    hode = (mappe / FILER[tabell]).read_text(encoding="utf-8-sig").splitlines()[0].split(";")
    assert kolonner and kolonner <= set(hode)


def test_hittil_i_aar_er_akkumulert_og_ender_paa_aarsbudsjettet(con):
    feil = con.execute("""
        SELECT count(*) FROM (
            SELECT *, sum(Periodisert_Budsjett) OVER (PARTITION BY Ansvar, Funksjon, Konto ORDER BY Dato) AS akkumulert
            FROM f)
        WHERE akkumulert <> Budsjett_HIA OR (month(Dato) = 12 AND Budsjett_HIA <> Arsbudsjett)""").fetchone()[0]
    assert feil == 0
    rader, strenger, unike = con.execute("SELECT count(*), count(DISTINCT (Ansvar, Funksjon, Konto)), "
                                         "count(DISTINCT (Ansvar, Funksjon, Konto, Dato)) FROM f").fetchone()
    assert rader == strenger * 12 == unike


def test_kilden_har_motsatt_fortegn_og_null_etter_siste_maaned(con):
    regnskap, avvik = '"Regnskap hiå. 2026"', '"Avvik hiå."'
    assert con.execute(f"SELECT count(*) FROM f WHERE month(Dato) <= {LUKKET} "
                       f"AND {avvik} <> Budsjett_HIA - {regnskap}").fetchone()[0] == 0
    assert con.execute(f"SELECT count(*) FROM f WHERE month(Dato) > {LUKKET} "
                       f"AND ({regnskap} <> 0 OR {avvik} <> 0)").fetchone()[0] == 0


def test_okonomimodulen_kan_bruke_filene(mappe):
    d = Okonomidata(mappe)
    r = d.rapport()
    assert (d.aar, d.siste_maaned) == (2026, LUKKET)
    assert r["total"]["avvik"] == pytest.approx(r["total"]["regnskap"] - r["total"]["budsjett"], abs=0.01)
    enheter = d.grunnlag()
    assert any(e["behov"] for e in enheter) and any(e["ledig"] for e in enheter)  # begge fortegn er med
    assert any(e["skole"] for e in enheter) and any(e["barnehage"] for e in enheter)


def test_juni_er_ikke_et_kunstig_merforbruk(mappe):
    d = Okonomidata(mappe)
    mai, juni = (d.rapport(None, m)["total"]["avvik_andel"] for m in (5, 6))
    assert juni == pytest.approx(mai, abs=0.01)


def test_overskriver_aldri(tmp_path):
    egen = tmp_path / "fact/fact_tbl.csv"
    egen.parent.mkdir()
    egen.write_text("mine tall", encoding="utf-8")
    with pytest.raises(FileExistsError):
        generer(tmp_path)
    assert egen.read_text(encoding="utf-8") == "mine tall"
    assert not (tmp_path / "dim").exists()


def test_samme_seed_gir_samme_fil(mappe, tmp_path):
    generer(tmp_path, LUKKET)
    assert (tmp_path / FILER["fact_tbl"]).read_bytes() == (mappe / FILER["fact_tbl"]).read_bytes()


def test_kolonnenavnene_i_fakta_er_unike():
    assert len(FAKTA_HODE) == len(set(FAKTA_HODE)) == 17


@pytest.mark.parametrize("belop", [1_000_003, -1_000_003, 7])
def test_fordeling_beholder_summen(belop):
    assert sum(fordel(belop, (1, 0, 3, 5))) == belop
