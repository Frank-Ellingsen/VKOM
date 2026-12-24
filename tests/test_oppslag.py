"""Tester for oppslagssiden: tolking, tall, hurtigsøk, anonymisering og svar fra modell. Ingen test kaller en ekte modell."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from src.agents import oppslagssvar
from src.agents.oppslagssvar import lag_melding, strom_svar, ukjente_belop
from src.app import server
from src.database import generate_pbi
from src.llm_gateway import gateway
from src.llm_gateway.gateway import LLMFeil, Overbelastet, strom_gemini
from src.okonomi.config import ROOT, load_llm
from src.okonomi.oppslag import anonymiser, slaa_opp, tolk
from src.okonomi.rapport import Okonomidata
from src.vector_search.embed import EmbeddingError
from src.vector_search.hurtig import HuskendeEmbedder, Hurtigsok

INDEKS = ROOT / "data/vector_db/regelverk.duckdb"
krever_indeks = pytest.mark.skipif(not INDEKS.exists(), reason="Regelverksindeksen er ikke bygget")


@pytest.fixture(scope="module")
def d(tmp_path_factory: pytest.TempPathFactory) -> Okonomidata:
    mappe = tmp_path_factory.mktemp("pbi")
    generate_pbi.generer(mappe)
    return Okonomidata(mappe)


@pytest.fixture(autouse=True)
def uten_logg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway, "_logg", lambda *a: None)


def test_enhet_paa_navn_kode_og_del_av_navn(d: Okonomidata) -> None:
    for e in d.enheter():
        for q in (e["navn"], e["kode"], f"Hvor mye har {e['navn']} brukt?"):
            assert tolk(d, q)["enheter"] == [e["kode"]], q


def test_tallene_stemmer_med_rapporten(d: Okonomidata) -> None:
    e = d.enheter()[0]
    for maaned in (1, 3, d.siste_maaned):
        navn = ("januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
                "november", "desember")[maaned - 1]
        svar, fasit = slaa_opp(d, f"{e['kode']} i {navn}"), d.rapport(e["kode"], maaned)
        assert svar["total"] == fasit["total"]
        assert {x["kode"]: x for x in svar["linjer"]} == {x["kode"]: x for x in fasit["per_konto"]}
        forrige = d.rapport(e["kode"], maaned - 1)["total"]["regnskap"] if maaned > 1 else 0
        assert svar["maaned_alene"]["regnskap"] == pytest.approx(fasit["total"]["regnskap"] - forrige, abs=0.01)


def test_rangering_og_topp(d: Okonomidata) -> None:
    fasit = d.rapport()["per_enhet"]
    svar = slaa_opp(d, "topp 3 enheter med størst merforbruk")
    assert [x["kode"] for x in svar["linjer"]] == [x["kode"] for x in fasit[:3]]
    assert svar["flere"] == len(fasit) - 3 and svar["total"] == d.rapport()["total"]
    assert slaa_opp(d, "Hvilken enhet har minst avvik?")["linjer"][0]["avvik"] == min(x["avvik"] for x in fasit)


@pytest.mark.parametrize("q", ["Hvor fort må et underskudd dekkes inn?", "koml § 14-11", "art 429",
                               "Hvem kan omdisponere budsjettet?", "Krav til bemanning i barnehager",
                               "Når skal kommunestyret vedta økonomiplan og årsbudsjett?"])
def test_regelspoersmaal_gir_ikke_tall(d: Okonomidata, q: str) -> None:
    assert slaa_opp(d, q) is None


def test_uavsluttet_maaned_og_annet_aar_gir_merknad(d: Okonomidata) -> None:
    svar = slaa_opp(d, f"merforbruk i desember {d.aar - 1}")
    assert svar["maaned"] == d.siste_maaned and svar["maaned_alene"] is None and len(svar["merknader"]) == 2


def test_anonymisering_dekker_alle_enheter(d: Okonomidata) -> None:
    for e in d.enheter():
        melding, nokler = lag_melding(d, f"Hvordan ligger {e['navn']} ({e['kode']}) an?", slaa_opp(d, e["navn"]), [])
        assert e["navn"].lower() not in melding.lower() and e["kode"] not in melding
        assert e["navn"] in nokler.values()
    alle, _ = lag_melding(d, "merforbruk", slaa_opp(d, "merforbruk"), [])
    assert not [e for e in d.enheter() if e["navn"].lower() in alle.lower()]
    assert "101000" in anonymiser(d, "konto 101000")[0]


@pytest.mark.parametrize("q", ["Hva tjener 010190 12345?", "send til ola@eksempel.no", "ring 91 23 45 67"])
def test_personopplysninger_stanses(d: Okonomidata, q: str) -> None:
    with pytest.raises(ValueError, match="personopplysninger"):
        lag_melding(d, q, None, [])


@pytest.mark.parametrize("q", ["Hvilken rute for 45 000 000 kr?", "koml § 14-11", "avvik på 1 234 567 kr", "25000000 kr"])
def test_belop_stanses_ikke(d: Okonomidata, q: str) -> None:
    assert q in lag_melding(d, q, None, [])[0]


def test_ukjente_belop() -> None:
    assert ukjente_belop("Avviket er 1\u00a0234 kr, ikke 9 999 kr.", "avvik 1 234") == ["9 999"]


def _kjor(modell: str = "gemini") -> list[dict]:
    async def alle() -> list[dict]:
        return [json.loads(x) async for x in strom_svar(modell, "avvik 1 234", {"E1": "Navn"}, [])]
    return asyncio.run(alle())


def test_reserve_brukes_bare_foer_foerste_tekst(monkeypatch: pytest.MonkeyPatch) -> None:
    brukt = []

    async def full(c: dict, *_: str):
        brukt.append(c["modell"])
        if len(brukt) == 1:
            raise Overbelastet("full")
        yield "Avviket er 1 234."
    monkeypatch.setitem(oppslagssvar.STROMMER, "gemini", full)
    cfg = load_llm()["oppslag"]["gemini"]
    assert [x["type"] for x in _kjor()] == ["start", "merknad", "tekst", "slutt"]
    assert brukt == [cfg["modell"], cfg["reserve"]["modell"]]

    async def halv(c: dict, *_: str):
        yield "Avv"
        raise Overbelastet("full")
    monkeypatch.setitem(oppslagssvar.STROMMER, "gemini", halv)
    assert [x["type"] for x in _kjor()] == ["start", "tekst", "feil"]


def _gemini(svar: httpx.Response, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("GEMINI_API_KEY", "test")

    async def alle() -> str:
        transport = httpx.MockTransport(lambda _: svar)
        return "".join([t async for t in strom_gemini(load_llm()["oppslag"]["gemini"], "s", "m", transport)])
    return asyncio.run(alle())


def test_gemini_strom_og_feil(monkeypatch: pytest.MonkeyPatch) -> None:
    def linje(slutt: str | None, *deler: dict) -> str:
        return "data: " + json.dumps({"candidates": [{"content": {"parts": list(deler)}, "finishReason": slutt}]}) + "\n\n"
    ok = linje(None, {"text": "tanke", "thought": True}, {"text": "Hei "}) + linje("STOP", {"text": "du"})
    assert _gemini(httpx.Response(200, text=ok), monkeypatch) == "Hei du"
    with pytest.raises(LLMFeil, match="avkortet"):
        _gemini(httpx.Response(200, text=linje("MAX_TOKENS", {"text": "x"})), monkeypatch)
    with pytest.raises(LLMFeil, match="SAFETY"):
        _gemini(httpx.Response(200, text=linje("SAFETY")), monkeypatch)
    with pytest.raises(Overbelastet):
        _gemini(httpx.Response(503, text="{}"), monkeypatch)
    with pytest.raises(LLMFeil, match="API-nøkkelen"):
        _gemini(httpx.Response(400, text='{"error": "API_KEY_INVALID"}'), monkeypatch)


class TellendeEmbedder:
    modell, dimensjon = "nomic-embed-text", 768

    def __init__(self, feil: bool = False) -> None:
        self.antall, self.feil = 0, feil

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.antall += 1
        if self.feil:
            raise EmbeddingError("nede")
        return [[1.0] * 768 for _ in texts]


def test_embedder_husker_spoersmaal() -> None:
    indre = TellendeEmbedder()
    husk = HuskendeEmbedder(indre)
    assert husk.embed(["a"]) == husk.embed(["a"]) and indre.antall == 1


@krever_indeks
def test_hurtigsok_laaser_ikke_filen_og_taaler_at_ollama_er_nede() -> None:
    sok = Hurtigsok(embedder=TellendeEmbedder(feil=True))
    funn = sok.sok("koml § 14-11")
    assert (funn.treff[0].dok_id, funn.treff[0].paragraf) == ("kommuneloven", "14-11") and funn.merknader
    with INDEKS.open("r+b"):
        pass


def test_endepunkter(d: Okonomidata, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(server, "data", lambda: d)
    monkeypatch.setattr(server, "_hurtigsok", Hurtigsok(tmp_path / "mangler.duckdb"))
    k = TestClient(server.app)
    side = k.get("/oppslag")
    assert side.status_code == 200 and 'href="/oppslag"' in k.get("/").text and 'href="/oppslag"' in k.get("/okonomi").text
    assert k.get("/api/oppslag/tall", params={"q": "merforbruk"}).json()["svar"]["total"]
    assert k.get("/api/oppslag/tall", params={"q": "a"}).status_code == 400
    assert k.get("/api/oppslag/regelverk", params={"q": "budsjett"}).status_code == 503
    assert {m["id"] for m in k.get("/api/oppslag/modeller").json()} == {"claude", "gemini"}
    assert k.post("/api/oppslag/svar", json={"q": "budsjett", "modell": "x"}).status_code == 400
    assert k.post("/api/oppslag/svar", json={"q": "ring 91 23 45 67"}).status_code == 400
    assert k.post("/api/oppslag/svar", json={"q": "budsjett"}, headers={"origin": "http://annen.no"}).status_code == 403
