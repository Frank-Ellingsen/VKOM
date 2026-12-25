"""Analysefilene til Power BI skal stemme med økonomimodulen, og rapporten skal bare vise til felt som finnes."""

import csv
import json
import re

import pytest

from src.database.generate_pbi import generer
from src.okonomi.arsak import arsaker, celler
from src.okonomi.config import ROOT, load_llm
from src.okonomi.prognose import prognose
from src.okonomi.rapport import Okonomidata
from src.okonomi.utkast import skriv_utkast
from src.reporting.pbi_analyse import HODER, SAMLET, eksporter

MODELL = ROOT / "powerbi/Kom-Rep-Project.SemanticModel/definition"
SIDER = ROOT / "powerbi/Kom-Rep-Project.Report/definition/pages"
TABELLER = {"arsak.csv": "Analyse_Arsak", "prognose.csv": "Analyse_Prognose", "metoder.csv": "Analyse_Metode",
            "ai_forslag.csv": "AI_Forslag"}


def _les(fil):
    with fil.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def _tiltak(status, tittel, gjelder):
    return {"horisont": "kort", "tittel": tittel, "tekst": "Første linje;\nandre linje", "risiko": '=1+1 "sitat"',
            "belop": None, "gjelder": [gjelder], "gjelder_navn": ["x"], "merknader": [],
            "kontroll": {"status": status, "etikett": "Må avklares", "organ": "Rådmann", "begrunnelse": ["Grunn"],
                         "hjemler": [{"dokument": "Reglement", "sted": "§ 1", "side": 2, "bekreftet": False}]}}


@pytest.fixture(scope="module")
def d(tmp_path_factory):
    mappe = tmp_path_factory.mktemp("pbi")
    generer(mappe)
    return Okonomidata(mappe)


@pytest.fixture(scope="module")
def filer(d, tmp_path_factory):
    ut, utkast = tmp_path_factory.mktemp("analyse"), tmp_path_factory.mktemp("utkast")
    modell, (forste, andre, *_) = next(iter(load_llm()["leverandorer"])), [e["kode"] for e in d.enheter()]
    skriv_utkast(d, forste, d.siste_maaned, modell, {"modell": "Testmodell", "merknader": [], "tiltak": [
        _tiltak("avklar", "Vises", forste), _tiltak("stanset", "Stanset", forste)]}, utkast)
    skriv_utkast(d, None, d.siste_maaned, modell, {"modell": "Testmodell", "merknader": [], "tiltak": [
        _tiltak("avklar", "Samlet", forste)]}, utkast)
    fil = skriv_utkast(d, andre, d.siste_maaned, modell, {"modell": "Testmodell", "merknader": [], "tiltak": [
        _tiltak("avklar", "Utdatert", andre)]}, utkast)
    innhold = json.loads(fil.read_text(encoding="utf-8")) | {"fingeravtrykk": "gammelt"}
    fil.write_text(json.dumps(innhold), encoding="utf-8")
    eksporter(d, ut, utkast)
    return {navn: _les(ut / navn) for navn in HODER} | {"mappe": ut}


@pytest.mark.parametrize("enhet_nr", [None, 0, 3])
def test_cellene_summerer_til_aarsaksanalysen(d, enhet_nr):
    enhet = None if enhet_nr is None else d.enheter()[enhet_nr]["kode"]
    a = arsaker(d, enhet)
    valgte = [c for c in celler(d) if enhet in (None, c["ansvar"])]
    for felt in ("avvik", "niva", "periodisering"):
        assert sum(c[felt] for c in valgte) == pytest.approx(a["total"][felt], abs=1)
    for felt in ("felles", "eget"):
        assert sum(c[felt] for c in valgte) == pytest.approx(sum(x[felt] for x in a["felles_eget"]), abs=1)
    assert sum(c["arsbudsjett"] for c in valgte) == pytest.approx(d.rapport(enhet)["total"]["arsbudsjett"], abs=1)


def test_hver_oppdeling_gaar_opp_paa_hver_rad(filer):
    for r in filer["arsak.csv"]:
        v = {k: float(r[k]) for k in HODER["arsak.csv"][4:]}
        assert v["Niva"] + v["Periodisering"] == pytest.approx(v["Avvik"], abs=0.011)
        assert v["Felles"] + v["Eget"] == pytest.approx(v["Avvik"], abs=0.011)


def test_prognosen_er_beregnet_for_hver_enhet_og_samlet(d, filer):
    koder = {SAMLET, *(e["kode"] for e in d.enheter())}
    assert {r["Enhet"] for r in filer["prognose.csv"]} == {r["Enhet"] for r in filer["metoder.csv"]} == koder
    assert len(filer["prognose.csv"]) == len(koder) * 12
    siste = [r for r in filer["prognose.csv"] if r["Enhet"] == SAMLET][-1]
    fasit = prognose(d)["kurve"][-1]
    assert (float(siste["Nedre"]), float(siste["Avvik"]), float(siste["Ovre"])) == (fasit["nedre"], fasit["avvik"], fasit["ovre"])


def test_bare_gyldige_ai_forslag_er_med(filer):
    rader = filer["ai_forslag.csv"]
    assert [r["Tiltak"] for r in rader] == ["Vises"]  # ikke stansede, utdaterte eller samlede
    assert rader[0]["Beskrivelse"] == "Første linje; andre linje" and rader[0]["Risiko"] == '=1+1 "sitat"'
    assert rader[0]["Hjemler"] == "Reglement § 1 (ikke bekreftet)" and rader[0]["Belop"] == ""
    assert not list(filer["mappe"].glob("*.tmp"))


@pytest.mark.parametrize("fil", HODER)
def test_kolonnene_i_filene_er_de_samme_som_i_modellen(fil):
    tmdl = (MODELL / "tables" / f"{TABELLER[fil]}.tmdl").read_text(encoding="utf-8")
    assert re.findall(r"sourceColumn: (\w+)", tmdl) == HODER[fil]
    assert re.findall(r'\{"(\w+)", (?:type|Int64|Currency)', tmdl) == HODER[fil]
    assert fil in tmdl


def _modellen():
    felt = {}
    for f in (MODELL / "tables").glob("*.tmdl"):
        t = f.read_text(encoding="utf-8")
        navn = re.search(r"^table '?([^'\n]+?)'?$", t, re.M)[1]
        felt[navn] = {a or b for a, b in re.findall(r"^\t(?:column|measure) (?:'([^']+)'|([^\s=]+))", t, re.M)}
    return felt


def _felter(o):
    if isinstance(o, dict):
        for typ in ("Column", "Measure"):
            kilde = o.get(typ, {}).get("Expression", {}).get("SourceRef", {}) if isinstance(o.get(typ), dict) else {}
            if "Entity" in kilde:  # filtre bruker alias (Source) som er definert i samme filter
                yield kilde["Entity"], o[typ]["Property"]
        for v in o.values():
            yield from _felter(v)
    elif isinstance(o, list):
        for v in o:
            yield from _felter(v)


def test_alle_visualer_viser_til_felt_som_finnes():
    modell, visualer = _modellen(), list(SIDER.glob("*/visuals/*/visual.json"))
    assert len(visualer) > 40
    mangler = {(f.parent.name, *r) for f in visualer for r in _felter(json.loads(f.read_text(encoding="utf-8")))
               if r[1] not in modell.get(r[0], ())}
    assert not mangler


def test_sidene_i_rekkefolgen_finnes():
    rekke = json.loads((SIDER / "pages.json").read_text(encoding="utf-8"))["pageOrder"]
    assert sorted(rekke) == sorted(f.parent.name for f in SIDER.glob("*/page.json"))


def test_ai_tabellen_er_adskilt_fra_tall_og_regler():
    """Ingen DAX bruker AI_Forslag, og bare den egne AI-siden viser den."""
    for f in (MODELL / "tables").glob("*.tmdl"):
        if f.stem != "AI_Forslag":
            assert "AI_Forslag" not in f.read_text(encoding="utf-8"), f.name
    sider = {f.parents[2].name for f in SIDER.glob("*/visuals/*/visual.json") if "AI_Forslag" in f.read_text(encoding="utf-8")}
    navn = [json.loads((SIDER / s / "page.json").read_text(encoding="utf-8"))["displayName"] for s in sider]
    assert navn == ["AI-forslag"]
