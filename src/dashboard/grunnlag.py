"""Henter ferdige tall til appen. Appen leser lagrede AI-utkast, men kaller aldri en språkmodell."""

import logging

import duckdb
import streamlit as st

from src.okonomi.arsak import arsaker
from src.okonomi.config import ROOT, load_llm, load_tiltak
from src.okonomi.kontroll import Kontroll
from src.okonomi.laerernorm import les_laerernorm
from src.okonomi.plan import lag_plan
from src.okonomi.prognose import prognose
from src.okonomi.rapport import DataFeil, Okonomidata
from src.okonomi.utkast import UtkastFeil, les_utkast
from src.vector_search.search import open_search

logger = logging.getLogger(__name__)


def versjon() -> float:
    """Endres når faktafilen endres, slik at mellomlagrede tall ikke blir gamle."""
    fil = ROOT / load_tiltak()["data_mappe"] / "fact/fact_tbl.csv"
    if not fil.exists():
        raise DataFeil(f"Finner ikke {fil}")
    return fil.stat().st_mtime


@st.cache_resource(max_entries=1, show_spinner="Leser regnskap og budsjett")
def data(v: float) -> Okonomidata:
    return Okonomidata()


@st.cache_data(max_entries=30, show_spinner="Analyserer avviket")
def analyse(v: float, enhet: str | None) -> dict:
    d = data(v)
    return {"rapport": d.rapport(enhet), "arsak": arsaker(d, enhet), "prognose": prognose(d, enhet)}


@st.cache_data(ttl="10m", show_spinner="Kontrollerer hjemler i regelverket")
def plan(v: float, enhet: str | None) -> dict:
    """Regelbaserte tiltak med status og hjemler. Hvert sitat slås opp ordrett i indeksen over data/pdf."""
    enheter, kort, lang, _ = lag_plan(data(v), enhet)
    sok = None
    try:
        sok = open_search(use_embedding=False)
    except (FileNotFoundError, duckdb.Error) as exc:
        logger.warning("Regelverksindeksen er ikke tilgjengelig: %s", exc)
    try:
        kontroll = Kontroll(sok, les_laerernorm(data(v)))
        for a in kort["tiltak"] + lang["tiltak"]:
            a["kontroll"] = kontroll.vurder(a, enheter)
    finally:
        if sok:
            sok.con.close()
    return {"enheter": enheter, "kort": kort, "lang": lang, "indeks": sok is not None}


def ai_utkast(d: Okonomidata, enhet: str | None) -> tuple[dict[str, dict], str]:
    """Gyldige utkast per modell, og grunnen når det ikke finnes noen."""
    gyldige, grunner = {}, []
    for modell in load_llm()["leverandorer"]:
        try:
            gyldige[modell] = les_utkast(d, enhet, d.siste_maaned, modell)
        except UtkastFeil as exc:
            grunner.append(str(exc))
    # En utdatert fil er mer nyttig å melde enn at en annen modell aldri er kjørt.
    return gyldige, next((g for g in grunner if "ikke noe" not in g), grunner[0] if grunner else "")
