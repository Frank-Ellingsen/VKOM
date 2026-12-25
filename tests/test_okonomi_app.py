"""Tester for økonomimodulen: beregning, lovlighetskontroll, agent og server. Ingen test kaller en ekte modell."""

import asyncio
import copy
import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from src.agents.tiltaksagent import Tiltaksagent, rens
from src.app import server
from src.llm_gateway import gateway
from src.llm_gateway.gateway import ClaudeModell, LLMFeil, uten_grenser
from src.okonomi.config import ROOT, load_llm, load_tiltak
from src.okonomi.kontroll import Kontroll, skjerp, vernede_rettigheter
from src.okonomi.plan import lag_plan
from src.okonomi.rapport import _linje, rag
from src.okonomi.tiltak import kort_sikt, lang_sikt

INDEKS = ROOT / "data/vector_db/regelverk.duckdb"
DATA = ROOT / load_tiltak()["data_mappe"] / "fact/fact_tbl.csv"
krever_data = pytest.mark.skipif(not DATA.exists(), reason="Faktafilen finnes ikke")
krever_indeks = pytest.mark.skipif(not INDEKS.exists(), reason="Regelverksindeksen er ikke bygget")


def enhet(kode: str, navn: str, behov: float, skole: bool = False, barnehage: bool = False) -> dict:
    return {"kode": kode, "navn": navn, "type": "kindergarten" if barnehage else "school", "arsavvik": behov,
            "arsbudsjett": 10_000_000.0, "behov": max(behov, 0.0), "ledig": max(-behov, 0.0), "skole": skole,
            "barnehage": barnehage,
            "base": {"variabel_lonn": 100_000.0, "innkjop": 50_000.0, "vakanse": 400_000.0, "bemanningsplan": 400_000.0}}


ENHETER = [enhet("99001", "Testskolen", 600_000, skole=True), enhet("99002", "Testbarnehagen", 200_000, barnehage=True)]


def forslag(horisont: str = "kort", type_: str = "innkjop", andel: float = 10, tekst: str | None = None,
            enheter: tuple[str, ...] = ("E1",)) -> dict:
    return {"horisont": horisont, "type": type_, "enheter": list(enheter), "andel_prosent": andel,
            "tittel": "Samordne innkjøp", "tiltak": tekst or "Rektor samler alle bestillinger én gang i måneden.",
            "risiko": "Utsatt behov."}


class FalskModell:
    navn = "Falsk"

    def __init__(self, *svar: object) -> None:
        self.svarliste, self.meldinger = list(svar), []

    async def svar(self, system: str, melding: str, skjema: dict) -> dict:
        self.meldinger.append(melding)
        s = self.svarliste.pop(0)
        if isinstance(s, Exception):
            raise s
        return s


class FalskKontroll(Kontroll):
    """Bekrefter alle hjemler og gir ett fast utdrag per forslag."""

    def __init__(self) -> None:
        super().__init__(None)

    def hjemmel(self, navn: str) -> dict:
        return {"id": navn, "dokument": "Test", "sted": "§ 1", "sitat": "x", "bekreftet": True, "side": 1,
                "versjon": None, "advarsel": None}

    def relaterte(self, tekst: str, type_: str, berort: list[dict], antall: int = 2) -> list:
        return [SimpleNamespace(tittel="Testlov", seksjon="§ 1", sider="1", advarsel=None,
                                tekst="Kommunen skal sørge for forsvarlig bemanning til enhver tid.")]


def agent(modell: FalskModell, maaneder: int = 4) -> Tiltaksagent:
    satser = load_tiltak()["satser"]
    enheter = copy.deepcopy(ENHETER)
    kort = kort_sikt(enheter, enheter, maaneder, satser["tak"])
    return Tiltaksagent(modell, FalskKontroll(), enheter, kort, lang_sikt(enheter, kort["rest"], 1), satser["tak"])


INGEN = {"vurderinger": []}


# --- Beregning ---

@krever_data
def test_tallene_er_de_samme_som_i_power_bi() -> None:
    if "20110" not in {e["kode"] for e in server.data().enheter()}:
        pytest.skip("Fasiten gjelder det opprinnelige datasettet, ikke data fra generate_pbi")
    r = server.data().rapport(None, 8)
    assert round(r["total"]["regnskap"]) == 105_401_654
    assert round(r["total"]["avvik"]) == 4_085_004
    assert [round(m["arsavvik"]) for m in r["metoder"]] == [4_085_004, 6_127_481, 6_276_775]
    for fra, udekket in ((9, 211_172), (12, 4_472_084)):
        _, kort, _, _ = server.planlegg(server.Valg(maaned=8, fra_maaned=fra))
        assert round(kort["udekket"]) == udekket


def test_inntektssvikt_vurderes_som_merforbruk() -> None:
    # Inntekt har negativt budsjett. Svikt på 5 av 10 mill. er like alvorlig som merforbruk på 5 av 10 mill.
    assert rag(5_000_000, -10_000_000) == rag(5_000_000, 10_000_000) == "rod"
    assert rag(150_000, -10_000_000) == "gul"
    assert rag(-150_000, -10_000_000) == "gronn"
    assert _linje(-5_000_000, -10_000_000, -15_000_000, 8)["avvik_andel"] == 0.5


@krever_data
@pytest.mark.parametrize("maaned", [1, 6, 8])
def test_maaneder_igjen_regnes_fra_siste_avsluttede_maaned(maaned) -> None:
    """Regnskap per 31.08 gir fire måneder, september til desember, uansett hvilken dag planen lages."""
    _, kort, _, _ = lag_plan(server.data(), None, maaned)
    assert (kort["fra_maaned"], kort["maaneder"]) == (maaned + 1, 12 - maaned)


def test_beregningen_bruker_ikke_dagens_dato() -> None:
    for fil in ("plan.py", "tiltak.py", "rapport.py", "prognose.py", "arsak.py"):
        kode = (ROOT / "src/okonomi" / fil).read_text(encoding="utf-8")
        assert "today" not in kode and "now(" not in kode, fil


# --- Lovlighetskontroll ---

@krever_indeks
def test_alle_hjemler_finnes_ordrett_i_regelverket() -> None:
    sok = server.aapne_sok(embedding=False)
    try:
        kontroll = Kontroll(sok)
        assert [h for h in load_tiltak()["hjemler"] if not kontroll.hjemmel(h)["bekreftet"]] == []
    finally:
        sok.con.close()


@krever_indeks
def test_regelsoket_holder_seg_til_relevante_kilder() -> None:
    sok = server.aapne_sok(embedding=False)
    try:
        kontroll = Kontroll(sok)
        treff = kontroll.relaterte("Kontroll av refusjoner av sykelønn", "refusjonskontroll", [ENHETER[0]], antall=5)
        kilder = load_tiltak()["regelsok"]
        assert treff and {t.dok_id for t in treff} <= {*kilder["alltid"], *kilder["skole"]}
        assert len({(t.dok_id, t.seksjon) for t in treff}) == len(treff)
    finally:
        sok.con.close()


def test_uten_indeks_kan_ingenting_godkjennes() -> None:
    a = {"type": "innkjop", "horisont": "kort", "kilde": "regel", "enheter": [], "tittel": "", "tekst": ""}
    assert Kontroll(None).vurder(a, ENHETER)["status"] == "avklar"


@pytest.mark.parametrize("tekst,stanset", [
    ("Reduser spesialundervisningen på alle trinn.", True),
    ("Kutt i individuell tilrettelegging.", True),
    ("Reduser vikarbruken uten å svekke spesialundervisningen.", False),
    ("Rektor samler bestillingene.", False),
    ("Skoleskyssen reduseres fra høsten.", True),
    ("Spesialundervisning kan kuttes ved skolene.", True),
    ("Begrens personlig assistanse til elevene.", True),
    ("Reduser ikke bare innkjøp, men også skoleskyss.", True),
    ("Innkjøp skal ikke økes, men skoleskyssen reduseres.", True),
    ("Bevar lærerne og kutt skoleskyss.", True),
    ("Skoleskyssen reduseres ikke.", False),
    ("Skoleskyssen skal ikke reduseres.", False),
    ("Behold skoleskyssen og reduser innkjøp.", False),
    ("Skoleskyssen skjermes, mens innkjøp reduseres.", False),
    ("Gjennomfør tiltaket uten at skoleskyssen reduseres.", False),
    ("Skjerm elevene mot kutt i spesialundervisning.", False),
])
def test_kutt_i_lovfestede_rettigheter(tekst: str, stanset: bool) -> None:
    assert bool(vernede_rettigheter(tekst)[0]) is stanset


def test_modellen_kan_bare_skjerpe_status() -> None:
    for status, ventet in (("administrativ", "avklar"), ("politisk", "politisk"), ("stanset", "stanset")):
        k = {"status": status, "etikett": "", "begrunnelse": []}
        skjerp(k, "grunn")
        assert k["status"] == ventet


# --- Agent ---

def test_koden_setter_tak_og_belop() -> None:
    r = asyncio.run(agent(FalskModell({"forslag": [forslag(andel=90), forslag(andel=90)]}, INGEN)).kjor())
    # Taket på 30 % gjelder samlet, også når modellen foreslår samme kutt to ganger.
    assert [a["belop"] or 0 for a in r["tiltak"]] == [60_000, 0]
    assert "Taket er 30 %" in r["tiltak"][0]["merknader"][0]


def test_andel_som_brok_forkastes() -> None:
    with pytest.raises(LLMFeil):
        asyncio.run(agent(FalskModell({"forslag": [forslag(andel=0.5)]})).kjor())


def test_alle_gir_effekt_i_hver_enhet() -> None:
    r = asyncio.run(agent(FalskModell({"forslag": [forslag(enheter=("ALLE", "E1"))]}, INGEN)).kjor())
    assert [e["belop"] for e in r["tiltak"][0]["enheter"]] == [20_000, 20_000]


def test_ingen_driftsinnsparing_uten_gjenstaende_maaneder() -> None:
    ag = agent(FalskModell({"forslag": [forslag(type_="refusjonskontroll")]}, INGEN), maaneder=0)
    assert not {"variabel_lonn", "innkjop", "vakanse"} & set(ag.typer["kort"])
    assert asyncio.run(ag.kjor())["balanse"]["kort"]["dekket"] == 0


def test_navn_og_koder_sendes_aldri_til_modellen() -> None:
    m = FalskModell({"forslag": [forslag(tekst="Rektor ved E1 samler alle bestillinger.")]}, INGEN)
    r = asyncio.run(agent(m).kjor())
    assert "Testskolen" in r["tiltak"][0]["tekst"]
    for melding in m.meldinger:
        assert not any(x in melding for x in ("Testskolen", "Testbarnehagen", "99001", "Vennesla"))
    with pytest.raises(LLMFeil):
        agent(m).sjekk_anonym("Gjelder testskolen")


def test_stanset_forslag_erstattes_og_teller_ikke() -> None:
    ulovlig = forslag(tekst="Reduser spesialundervisningen på alle trinn.", andel=30)
    m = FalskModell({"forslag": [ulovlig]}, {"forslag": [forslag(type_="variabel_lonn", andel=10)]}, INGEN)
    r = asyncio.run(agent(m).kjor())
    assert [a["kontroll"]["status"] for a in r["tiltak"]] == ["stanset", "vilkar"]
    assert r["balanse"]["kort"]["dekket"] == 40_000


def test_stanset_forslag_bruker_ikke_av_taket() -> None:
    ulovlig = forslag(tekst="Reduser spesialundervisningen på alle trinn.", andel=30)
    m = FalskModell({"forslag": [ulovlig]}, {"forslag": [forslag(andel=30)]}, INGEN)
    r = asyncio.run(agent(m).kjor())
    assert [a["kontroll"]["status"] for a in r["tiltak"]] == ["stanset", "administrativ"]
    assert r["tiltak"][1]["belop"] == r["balanse"]["kort"]["dekket"] == 60_000


@pytest.mark.parametrize("sitat,status", [("skal sørge for forsvarlig bemanning", "avklar"),
                                           ("dette står ikke i utdraget", "administrativ")])
def test_innvending_krever_ekte_sitat(sitat: str, status: str) -> None:
    v = {"forslag": 1, "utfall": "innvending", "kilde": "K1", "sitat": sitat, "grunn": "Må avklares."}
    r = asyncio.run(agent(FalskModell({"forslag": [forslag()]}, {"vurderinger": [v]})).kjor())
    assert r["tiltak"][0]["kontroll"]["status"] == status


def test_feil_i_juridisk_gjennomgang_beholder_regelkontrollen() -> None:
    r = asyncio.run(agent(FalskModell({"forslag": [forslag()]}, LLMFeil("nede"))).kjor())
    assert r["tiltak"][0]["kontroll"]["status"] == "administrativ" and "ikke fullført" in r["merknader"][0]


def test_belop_fra_modellen_fjernes() -> None:
    assert rens("Samle innkjøp. Det sparer 200 000 kr. Start i september.") == ("Samle innkjøp. Start i september.", True)
    assert rens("Reduser bemanningen med fem prosent.") == ("", True)
    assert rens("Samle innkjøp for 4 trinn.") == ("Samle innkjøp for 4 trinn.", False)


# --- Modellkobling ---

def claude(stop: str, tekst: str, kall: dict) -> ClaudeModell:
    async def create(**kw: object) -> SimpleNamespace:
        kall.update(kw)
        return SimpleNamespace(stop_reason=stop, usage=SimpleNamespace(input_tokens=1, output_tokens=2),
                               content=[SimpleNamespace(type="text", text=tekst)])
    klient = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    return ClaudeModell(load_llm()["leverandorer"]["claude"], klient)


def test_claude_svar_avslag_og_logg(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(gateway, "ROOT", tmp_path)
    kall: dict = {}
    skjema = {"type": "array", "maxItems": 2, "items": {"type": "string", "maxLength": 5}}
    assert asyncio.run(claude("end_turn", '{"a": 1}', kall).svar("s", "hemmelig melding", skjema)) == {"a": 1}
    assert kall["output_config"]["format"]["schema"] == uten_grenser(skjema) == {"type": "array", "items": {"type": "string"}}
    for stop in ("refusal", "max_tokens"):
        with pytest.raises(LLMFeil):
            asyncio.run(claude(stop, "{", {}).svar("s", "m", skjema))
    logg = (tmp_path / load_llm()["logg"]).read_text(encoding="utf-8")
    assert len(logg.splitlines()) == 3 and "hemmelig" not in logg


def test_manglende_kreditt_gir_forstaelig_melding(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(gateway, "ROOT", tmp_path)
    svar = httpx.Response(400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))

    async def create(**_: object) -> None:
        raise anthropic.BadRequestError("Your credit balance is too low", response=svar, body=None)
    klient = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    with pytest.raises(LLMFeil, match="mangler kreditt"):
        asyncio.run(ClaudeModell(load_llm()["leverandorer"]["claude"], klient).svar("s", "m", {}))


# --- Server ---

@pytest.fixture
def klient(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setattr(server, "_lagre", lambda jobb: (tmp_path / "jobb.json").write_text(json.dumps(jobb)))
    with TestClient(server.app) as k:
        yield k


def test_sidene_og_vertskontroll(klient: TestClient) -> None:
    assert 'class="appnav"' in klient.get("/").text
    assert klient.get("/okonomi").status_code == 200
    assert klient.get("/okonomi", headers={"host": "ond.example"}).status_code == 400
    assert klient.post("/api/anbefalinger", json={}, headers={"origin": "https://ond.example"}).status_code == 403


@krever_data
def test_api_for_tiltak_og_ugyldige_valg(klient: TestClient) -> None:
    r = klient.get("/api/tiltak", params={"maaned": 8, "fra_maaned": 9}).json()
    assert all(a["kontroll"]["status"] for h in ("kort", "lang") for a in r[h]["tiltak"])
    for sti in ("/api/tiltak?niva=x", "/api/tiltak?fra_maaned=3", "/api/tiltak?inndekning_aar=9",
                "/api/rapport?enhet=finnesikke", "/api/simuler?innkjop=2"):
        assert klient.get(sti).status_code == 400, sti


@krever_data
def test_ai_jobb_fra_start_til_resultat(klient: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "aapne_sok", lambda embedding: None)
    monkeypatch.setattr(server, "lag_modell", lambda navn: FalskModell({"forslag": [forslag()]}))
    jobb = klient.post("/api/anbefalinger", json={"maaned": 8, "fra_maaned": 9}).json()
    for _ in range(50):
        svar = klient.get(f"/api/anbefalinger/{jobb['id']}").json()
        if svar["status"] != "kjorer":
            break
    assert svar["status"] == "ferdig"
    # Uten regelverksindeks er ingenting bekreftet.
    assert svar["resultat"]["tiltak"][0]["kontroll"]["status"] == "avklar"
