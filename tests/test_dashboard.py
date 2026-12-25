"""Årsaksanalyse, prognose og Streamlit-appen. Kjører på syntetiske data, uten språkmodell og uten regelverksindeks."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.dashboard import figurer, grunnlag
from src.dashboard.delbar import lag_html
from src.dashboard.tekst import etikett, funn, kr, prosent, ren
from src.database.generate_pbi import generer
from src.okonomi import utkast
from src.okonomi.arsak import arsaker, monster
from src.okonomi.kontroll import Kontroll
from src.okonomi.plan import lag_plan
from src.okonomi.prognose import HOVEDMETODE, METODER, ettertest, kontrollgrenser, prognose
from src.okonomi.rapport import Okonomidata

APP = str(Path(__file__).parents[1] / "streamlit_app.py")


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    mappe = tmp_path_factory.mktemp("pbi")
    generer(mappe)
    return Okonomidata(mappe)


@pytest.fixture(scope="module")
def koder(data):
    return [None, *(e["kode"] for e in data.enheter())]


def _plan(d, enhet):
    enheter, kort, lang, _ = lag_plan(d, enhet)
    for a in kort["tiltak"] + lang["tiltak"]:
        a["kontroll"] = Kontroll(None).vurder(a, enheter)
    return {"enheter": enheter, "kort": kort, "lang": lang, "indeks": False}


def _analyse(d, enhet):
    return {"rapport": d.rapport(enhet), "arsak": arsaker(d, enhet), "prognose": prognose(d, enhet)}


def _forslag(kode, status="administrativ", tittel="Samordne innkjøp"):
    kontroll = {"status": status, "etikett": "Kan besluttes administrativt", "organ": "Kommunedirektøren",
                "begrunnelse": [], "hjemler": [], "relaterte": []}
    return {"type": "innkjop", "horisont": "lang", "tittel": tittel, "tekst": "Tekst [lenke](http://x)", "risiko": "R",
            "belop": 1000.0, "andel": 0.05, "gjelder": [kode], "gjelder_navn": ["x"], "merknader": [], "kontroll": kontroll}


def test_every_split_adds_up_to_the_reported_variance(data, koder):
    for enhet in koder:
        a, rapport = arsaker(data, enhet), data.rapport(enhet)
        fasit = pytest.approx(rapport["total"]["avvik"], abs=0.1)
        assert a["total"]["avvik"] == fasit
        assert a["total"]["niva"] + a["total"]["periodisering"] == fasit
        for del_ in ("per_konto", "per_funksjon", "per_enhet"):
            assert sum(x["avvik"] for x in a[del_]) == fasit
        assert sum(x["felles"] + x["eget"] for x in a["felles_eget"]) == fasit
        assert {x["kode"]: x["avvik"] for x in rapport["per_konto"]} == pytest.approx(
            {x["kode"]: x["avvik"] for x in a["per_konto"]}, abs=0.1)
    # For kommunen samlet er alt felles, så enhetenes egne avvik går i null.
    assert sum(x["eget"] for x in arsaker(data)["felles_eget"]) == pytest.approx(0, abs=0.1)


def test_forecast_matches_the_official_methods(data, koder):
    for enhet in koder:
        egne = {m["navn"]: m["arsavvik"] for m in prognose(data, enhet)["metoder"]}
        for m in data.rapport(enhet)["metoder"]:
            assert egne[m["navn"]] == pytest.approx(m["arsavvik"], abs=0.1)
    assert HOVEDMETODE in METODER


def test_interval_starts_at_known_figures_and_widens(data):
    kurve = prognose(data)["kurve"]
    bredde = [k["ovre"] - k["nedre"] for k in kurve]
    assert [k["kjent"] for k in kurve] == [True] * 8 + [False] * 4
    assert set(bredde[:8]) == {0} and bredde[8] > 0 and bredde[8:] == sorted(bredde[8:])


def test_interval_matches_hand_calculation(monkeypatch):
    class D:
        siste_maaned = 3

        def kontroller_valg(self, e, m):
            return 3

        def maanedslinjer(self, e):
            return [(*[""] * 6, m, 100.0, {1: 100.0, 2: 110.0, 3: 120.0}.get(m)) for m in range(1, 13)]
    neste = prognose(D())["kurve"][3]
    # Snitt 110, standardavvik 10, t(2) = 1,886 og én måned fram: 1,886 * 10 * sqrt(1 + 1/3) = 21,78.
    assert neste["avvik"] == 40
    assert neste["ovre"] - neste["avvik"] == pytest.approx(21.78, abs=0.01)


def test_backtest_never_sees_the_month_it_predicts():
    flat = {m: 100.0 for m in range(1, 9)}
    assert set(ettertest(flat, flat).values()) == {0}
    hopp = flat | {8: 200.0}
    # Åttende måned testes fra seks startpunkter av tolv i alt, alltid med historikk på 100: feilen er 100 hver gang.
    antall = sum(m - 2 for m in (3, 4, 5, 8))
    assert ettertest(hopp, flat)[HOVEDMETODE] == pytest.approx(600 / antall, abs=0.01)


def test_control_limits_and_patterns():
    k = kontrollgrenser({1: 10, 2: 12, 3: 10, 4: 12, 5: 10, 6: 90, 7: -70, 8: 12})
    assert k["signaler"] == [6, 7] and k["snitt"] == 11
    assert monster({1: 10, 2: 12, 3: 11}, 100) == "varig"
    assert monster({1: 1, 2: -1, 3: 60, 4: -1}, 100) == "enkelt"
    assert monster({1: 0.1, 2: 0.1}, 100) == "nar"
    assert monster({1: 30, 2: -20, 3: 25, 4: -5, 5: 10}, 100) == "varierende"


def test_waterfall_ends_at_the_total_and_can_cross_zero():
    df = figurer.fossefall([("a", 100), ("b", -150), ("c", 30)], "Sum", figurer.LYS)["dataset"]["source"].fillna(0)
    synlig = df[[figurer.OVER, figurer.UNDER, "sum"]].sum(axis=1)
    under = df[[f"{n} under" for n in (figurer.OVER, figurer.UNDER, "sum")]].sum(axis=1)
    assert list(synlig) == [100, 100, 0, 0]
    assert list(under) == [0, -50, -30, -20]
    assert list(df["løft"]) == [0, 0, -20, 0]


def test_overspend_is_positive_and_red(data):
    assert kr(1234.5, True) == "+1\u00a0234\u00a0kr" and kr(-1000, True) == "−1\u00a0000\u00a0kr"
    assert prosent(0.0444, True) == "+4,4\u00a0%" and kr(-0.2, True) == "0\u00a0kr"
    spek = figurer.rangering([("a", 5.0), ("b", -5.0)], figurer.LYS)
    over = next(s for s in spek["series"] if s["name"] == figurer.OVER)
    assert over["itemStyle"]["color"] == figurer.LYS.over
    assert list(spek["dataset"]["source"][figurer.OVER].dropna()) == [5]


def test_model_text_is_never_markdown_or_html():
    assert ren("[x](http://y) <b>") == r"\[x\]\(http\://y\) \<b\>"


def test_shared_file_has_no_other_unit_and_no_scripts(data):
    navn = {e["kode"]: e for e in data.enheter()}
    for kode, enhet in navn.items():
        u = {"laget": "2026-12-25T10:00:00", "resultat": {"modell": "X", "tiltak": [
            _forslag(kode, tittel="<script>alert(1)</script>"), _forslag(kode, "stanset", "Skjult forslag")]}}
        html = lag_html(enhet, _analyse(data, kode), _plan(data, kode), u)
        assert etikett(enhet) in html and "<script" not in html and "Skjult forslag" not in html
        assert "http" not in html.replace("[lenke](http://x)", "")
        for annen, e in navn.items():
            assert annen == kode or (e["navn"] not in html and annen not in html)


def test_findings_do_not_claim_overspend_when_there_is_none(data):
    a, p = arsaker(data), prognose(data)
    a["total"]["avvik"] = -10.0
    assert len(funn(a, p)) == 1 and "under budsjettet" in funn(a, p)[0][1]


@pytest.fixture
def app(data, tmp_path, monkeypatch):
    """Appen med syntetiske data, uten indeks, og med utkast i en egen mappe."""
    monkeypatch.setattr(utkast, "ROOT", tmp_path)
    monkeypatch.setattr(grunnlag, "versjon", lambda: 1.0)
    monkeypatch.setattr(grunnlag, "data", lambda v: data)
    monkeypatch.setattr(grunnlag, "analyse", lambda v, e: _analyse(data, e))
    monkeypatch.setattr(grunnlag, "plan", lambda v, e: _plan(data, e))

    def kjor(fane=None, visning=None):
        at = AppTest.from_file(APP, default_timeout=60)
        for n, v in (("enhet", fane), ("visning", visning)):
            if v:
                at.query_params[n] = v
        at.run()
        assert not at.exception, [e.message for e in at.exception]
        return at
    return kjor


def test_app_has_one_tab_per_budget_owner(app, data):
    etiketter = [t.label for t in app().tabs]
    assert etiketter == ["Alle enheter", *(etikett(e) for e in data.enheter())]


@pytest.mark.parametrize("visning", ["Oversikt", "Årsaker", "Prognose", "Tiltak"])
def test_every_view_opens_from_a_link(app, data, visning):
    for fane in ("Alle enheter", etikett(data.enheter()[0])):
        at = app(fane, visning)
        assert at.segmented_control(key="visning").value == visning
        assert at.echarts_chart
    enhet = data.enheter()[0]
    if visning == "Oversikt":
        assert at.metric[0].value == kr(data.rapport(enhet["kode"])["total"]["avvik"], True)


def test_ai_text_is_shown_only_from_a_valid_draft(app, data):
    enhet = data.enheter()[0]
    assert any("ikke noe AI-utkast" in i.value for i in app(etikett(enhet), "Tiltak").info)
    fil = utkast.skriv_utkast(data, enhet["kode"], 8, "lokal", {"modell": "X", "merknader": [], "tiltak": [
        _forslag(enhet["kode"]), _forslag(enhet["kode"], "stanset", "Skjult forslag")]})
    tekst = " ".join(m.value for m in app(etikett(enhet), "Tiltak").markdown)
    assert "Samordne innkjøp" in tekst and "Skjult forslag" not in tekst
    u = json.loads(fil.read_text(encoding="utf-8"))
    fil.write_text(json.dumps(u | {"fingeravtrykk": "gammelt"}), encoding="utf-8")
    at = app(etikett(enhet), "Tiltak")
    assert any("utdatert" in i.value for i in at.info)
    assert "Samordne innkjøp" not in " ".join(m.value for m in at.markdown)


def test_short_term_measures_count_the_months_left_after_the_accounts(app, data):
    enhet = max(data.grunnlag(), key=lambda e: e["behov"])
    at = app(etikett(enhet), "Tiltak")
    assert data.siste_maaned == 8
    assert "for 4 måneder: september til desember" in " ".join(m.value for m in at.markdown)
    assert not any("ingen beregnet innsparing" in i.value for i in at.info)


def test_simulator_lowers_the_forecast(app, data):
    enhet = max(data.grunnlag(), key=lambda e: e["behov"])
    at = app(etikett(enhet), "Tiltak")
    at.slider(key="sim_innkjop").set_value(10).run()
    spart = enhet["base"]["innkjop"] * 0.10 * (12 - data.siste_maaned)
    assert any(kr(enhet["arsavvik"] - spart, True) in m.value for m in at.markdown)
