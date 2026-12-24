"""Lokal webapp: regelverksassistenten og økonomimodulen.

Start: python -m src.app.server   (http://127.0.0.1:8000)
Appen har ingen innlogging og lytter derfor bare på egen maskin.
"""

import argparse
import asyncio
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import date, datetime
from pathlib import Path

import duckdb
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.agents.oppslagssvar import lag_melding, strom_svar
from src.agents.tiltaksagent import Tiltaksagent
from src.llm_gateway.gateway import LLMFeil, gemini_nokkel, lag_modell
from src.okonomi.config import ROOT, load_llm, load_tiltak
from src.okonomi.kontroll import Kontroll
from src.okonomi.oppslag import slaa_opp
from src.okonomi.rapport import DataFeil, Okonomidata
from src.okonomi.tiltak import forste_tiltaksmaaned, kort_sikt, lang_sikt, simuler
from src.vector_search.hurtig import Hurtigsok
from src.vector_search.search import Regelverkssok, open_search

logger = logging.getLogger(__name__)
STATISK = Path(__file__).parent / "static"
ASSISTENT = STATISK / "assistent.html"
INNSKUDD = ('<link rel="stylesheet" href="/static/skall.css"><script src="/static/skall.js"></script>'
            '<nav class="appnav" aria-label="Moduler"><a href="/oppslag">Oppslag</a>'
            '<a href="/" aria-current="page">Regelverk</a><a href="/okonomi">Økonomi</a></nav>')

app = FastAPI(title="Økonomirådgiverens assistent", docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
app.mount("/static", StaticFiles(directory=STATISK), name="static")

_data: tuple[float, Okonomidata] | None = None
_jobber: dict[str, dict] = {}
_oppgaver: dict[str, asyncio.Task] = {}
_hurtigsok = Hurtigsok()


def data() -> Okonomidata:
    """Les CSV-filene på nytt når faktafilen er endret."""
    global _data
    fil = ROOT / load_tiltak()["data_mappe"] / "fact/fact_tbl.csv"
    if not fil.exists():
        raise DataFeil(f"Finner ikke {fil}")
    endret = fil.stat().st_mtime
    if _data is None or _data[0] != endret:
        _data = (endret, Okonomidata())
    return _data[1]


def aapne_sok(embedding: bool) -> Regelverkssok | None:
    try:
        return open_search(use_embedding=embedding)
    except (FileNotFoundError, duckdb.Error) as exc:
        logger.warning("Regelverksindeksen er ikke tilgjengelig: %s", exc)
        return None


@app.exception_handler(DataFeil)
async def _datafeil(_: Request, exc: DataFeil) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(ValueError)
async def _verdifeil(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.middleware("http")
async def _bare_egen_side(request: Request, call_next):
    # En fremmed nettside i samme nettleser skal ikke kunne starte kjøringer.
    opphav = request.headers.get("origin")
    if request.method != "GET" and opphav and opphav.split("://")[-1] != request.headers.get("host"):
        return JSONResponse({"detail": "Forespørselen kom fra en annen side."}, status_code=403)
    svar = await call_next(request)
    svar.headers["Cache-Control"] = "no-store"
    return svar


@app.get("/", response_class=HTMLResponse)
def regelverk() -> str:
    return ASSISTENT.read_text(encoding="utf-8").replace("<body>", "<body>" + INNSKUDD, 1)


@app.get("/okonomi")
def okonomi() -> FileResponse:
    return FileResponse(STATISK / "okonomi.html")


@app.get("/oppslag")
def oppslag() -> FileResponse:
    return FileResponse(STATISK / "oppslag.html")


def _sporsmal(q: str) -> str:
    q = q.strip()
    if not 2 <= len(q) <= 300:
        raise ValueError("Spørsmålet må ha mellom 2 og 300 tegn")
    return q


@app.get("/api/oppslag/tall")
def oppslag_tall(q: str) -> dict:
    """Tall som passer til spørsmålet. Tolkes med faste regler, uten språkmodell."""
    start = time.perf_counter()
    svar = slaa_opp(data(), _sporsmal(q))
    return {"svar": svar, "ms": round((time.perf_counter() - start) * 1000)}


@app.get("/api/oppslag/regelverk")
def oppslag_regelverk(q: str, betydning: bool = False) -> dict:
    """Ordrette utdrag fra regelverket. betydning=True tar også med embeddingsøket."""
    q, start = _sporsmal(q), time.perf_counter()
    try:
        funn = _hurtigsok.sok(q, betydning)
    except (FileNotFoundError, duckdb.Error) as exc:
        logger.warning("Regelverksindeksen er ikke tilgjengelig: %s", exc)
        raise HTTPException(503, "Regelverksindeksen er ikke tilgjengelig. "
                                 "Kjør python -m src.vector_search.ingest_laws.") from exc
    treff = [{"dokument": t.tittel, "sted": t.seksjon, "sider": t.sider, "tekst": t.tekst, "type": t.type,
              "versjon": t.versjon, "advarsel": t.advarsel, "metode": t.metode} for t in funn.treff]
    return {"treff": treff, "merknader": funn.merknader if betydning else [],
            "ms": round((time.perf_counter() - start) * 1000)}


def _claude_klar() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


@app.get("/api/oppslag/modeller")
def oppslag_modeller() -> list[dict]:
    klar = {"claude": _claude_klar(), "gemini": bool(gemini_nokkel())}
    return [{"id": k, "navn": v["navn"], "klar": klar[k]} for k, v in load_llm()["oppslag"].items()]


class Svarbestilling(BaseModel):
    q: str
    modell: str = "claude"


@app.post("/api/oppslag/svar")
def oppslag_svar(b: Svarbestilling) -> StreamingResponse:
    """Formulert svar fra Claude eller Gemini, bygget bare på tallene og utdragene fra oppslaget. Én JSON per linje."""
    if b.modell not in load_llm()["oppslag"]:
        raise ValueError(f"Ukjent modell: {b.modell}")
    q = _sporsmal(b.q)
    try:
        treff = _hurtigsok.sok(q).treff
    except (FileNotFoundError, duckdb.Error) as exc:
        logger.warning("Regelverksindeksen er ikke tilgjengelig: %s", exc)
        treff = []
    d = data()
    melding, nokler = lag_melding(d, q, slaa_opp(d, q), treff)
    kilder = [{"dokument": t.tittel, "sted": t.seksjon, "sider": t.sider} for t in treff]
    return StreamingResponse(strom_svar(b.modell, melding, nokler, kilder), media_type="application/x-ndjson")


@app.get("/api/meta")
def meta() -> dict:
    d = data()
    llm = load_llm()
    claude_klar = _claude_klar()
    return {"aar": d.aar, "siste_maaned": d.siste_maaned, "enheter": d.enheter(), "i_dag": date.today().isoformat(),
            "satser": load_tiltak()["satser"], "standardmodell": llm["standard"],
            "modeller": [{"id": k, "navn": v["navn"], "sky": k == "claude", "klar": k != "claude" or claude_klar}
                         for k, v in llm["leverandorer"].items()]}


@app.get("/api/rapport")
def rapport(enhet: str | None = None, maaned: int | None = None) -> dict:
    return data().rapport(enhet or None, maaned)


class Valg(BaseModel):
    enhet: str | None = None
    maaned: int | None = None
    fra_maaned: int | None = None
    niva: str = "tak"
    inndekning_aar: int = 1


def planlegg(v: Valg) -> tuple[list[dict], dict, dict, dict[str, float]]:
    d = data()
    maaned = d.kontroller_valg(v.enhet or None, v.maaned)
    satser = load_tiltak()["satser"]
    if v.niva not in ("tak", "realistisk"):
        raise ValueError("Nivå må være tak eller realistisk")
    fra = v.fra_maaned or forste_tiltaksmaaned(d.aar, maaned, date.today())
    if not maaned < fra <= 13:
        raise ValueError(f"Tiltak kan tidligst virke fra måned {maaned + 1}")
    alle = d.grunnlag(None, maaned)
    enheter = [e for e in alle if not v.enhet or e["kode"] == v.enhet]
    kort = kort_sikt(enheter, alle, 13 - fra, satser[v.niva]) | {"fra_maaned": fra}
    return enheter, kort, lang_sikt(enheter, kort["rest"], v.inndekning_aar), satser[v.niva]


@app.get("/api/tiltak")
def tiltak(enhet: str | None = None, maaned: int | None = None, fra_maaned: int | None = None, niva: str = "tak",
           inndekning_aar: int = 1) -> dict:
    enheter, kort, lang, _ = planlegg(Valg(enhet=enhet, maaned=maaned, fra_maaned=fra_maaned, niva=niva,
                                           inndekning_aar=inndekning_aar))
    sok = aapne_sok(embedding=False)
    try:
        kontroll = Kontroll(sok)
        for a in kort["tiltak"] + lang["tiltak"]:
            a["kontroll"] = kontroll.vurder(a, enheter)
    finally:
        if sok:
            sok.con.close()
    return {"kort": kort, "lang": lang, "indeks": sok is not None}


@app.get("/api/simuler")
def simulering(enhet: str | None = None, maaned: int | None = None, fra_maaned: int | None = None,
               variabel_lonn: float = 0, innkjop: float = 0, vakanse: float = 0) -> dict:
    andeler = {"variabel_lonn": variabel_lonn, "innkjop": innkjop, "vakanse": vakanse}
    if any(not 0 <= a <= 1 for a in andeler.values()):
        raise ValueError("Andeler må være mellom 0 og 1")
    enheter, kort, _, _ = planlegg(Valg(enhet=enhet, maaned=maaned, fra_maaned=fra_maaned))
    return simuler(enheter, kort["maaneder"], andeler) | {"maaneder": kort["maaneder"]}


class Bestilling(Valg):
    modell: str = "lokal"


def _lagre(jobb: dict) -> None:
    mappe = ROOT / load_llm()["resultater"]
    mappe.mkdir(parents=True, exist_ok=True)
    (mappe / f"{jobb['id']}.json").write_text(json.dumps(jobb, ensure_ascii=False, indent=1), encoding="utf-8")


async def _kjor(jobb: dict, b: Bestilling) -> None:
    sok = None
    try:
        enheter, kort, lang, satser = planlegg(b)
        sok = await asyncio.to_thread(aapne_sok, True)
        agent = Tiltaksagent(lag_modell(b.modell), Kontroll(sok), enheter, kort, lang, satser,
                             lambda steg: jobb.update(steg=steg))
        jobb["resultat"] = await agent.kjor()
        jobb["status"] = "ferdig"
    except asyncio.CancelledError:
        jobb.update(status="avbrutt", feil="Kjøringen ble avbrutt.")
    except (LLMFeil, DataFeil, ValueError) as exc:
        jobb.update(status="feil", feil=str(exc))
    except Exception:
        logger.exception("AI-kjøringen feilet")
        jobb.update(status="feil", feil="Uventet feil. Se loggen i terminalen.")
    finally:
        if sok:
            sok.con.close()
        jobb["ferdig"] = datetime.now().isoformat(timespec="seconds")
        _lagre(jobb)
        _oppgaver.pop(jobb["id"], None)


@app.post("/api/anbefalinger", status_code=202)
async def start(b: Bestilling) -> dict:
    if b.modell not in load_llm()["leverandorer"]:
        raise ValueError(f"Ukjent modell: {b.modell}")
    planlegg(b)
    if _oppgaver:
        raise HTTPException(409, "En kjøring er allerede i gang.")
    jobb = {"id": uuid.uuid4().hex, "status": "kjorer", "steg": "Starter", "valg": b.model_dump(),
            "startet": datetime.now().isoformat(timespec="seconds"), "resultat": None, "feil": None}
    _jobber[jobb["id"]] = jobb
    _oppgaver[jobb["id"]] = asyncio.create_task(_kjor(jobb, b))
    return jobb


@app.get("/api/anbefalinger/{jobb_id}")
def hent(jobb_id: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{32}", jobb_id):
        raise HTTPException(404, "Ukjent kjøring")
    if jobb_id in _jobber:
        return _jobber[jobb_id]
    fil = ROOT / load_llm()["resultater"] / f"{jobb_id}.json"
    if not fil.exists():
        raise HTTPException(404, "Ukjent kjøring")
    return json.loads(fil.read_text(encoding="utf-8"))


@app.post("/api/anbefalinger/{jobb_id}/avbryt")
async def avbryt(jobb_id: str) -> dict:
    oppgave = _oppgaver.get(jobb_id)
    if oppgave is None:
        raise HTTPException(404, "Kjøringen er ikke aktiv")
    oppgave.cancel()
    return {"status": "avbrytes"}


def _varm_opp() -> None:
    """Last tall, indeks og embeddingmodell før første oppslag."""
    try:
        slaa_opp(data(), "merforbruk")
    except DataFeil as exc:
        logger.warning("%s", exc)
    _hurtigsok.varm_opp()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    threading.Thread(target=_varm_opp, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
