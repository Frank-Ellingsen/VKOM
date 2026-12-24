"""Nettdemo av økonomimodulen i én fil, uten server: python -m src.app.nettdemo   (lager app/index.html)

Siden og stilen er de samme som i appen. Kallene til serveren er byttet ut med static/nettdemo_api.js, som regner i
nettleseren. Enhetsnavn og ansvarskoder er erstattet, slik som i skjermbildene i README. Budsjettforslaget og AI-forslagene er
ikke med: det første navngir virkelige enheter, og det andre krever en språkmodell.
"""

import json
import logging
import sys

from src.okonomi.config import ROOT, load_tiltak
from src.okonomi.kontroll import ORGAN, STATUS, Kontroll
from src.okonomi.rapport import DataFeil, Okonomidata
from src.vector_search.search import open_search

logger = logging.getLogger(__name__)
STATISK = ROOT / "src" / "app" / "static"
UT = ROOT / "app" / "index.html"
NAVN = {"school": "Skole", "kindergarten": "Barnehage", "oppvekst": "Oppvekstsenter", "adult": "Voksenopplæring",
        "family": "Familieenhet", "section": "Seksjon"}
RAPPORTDATO = "2026-09-01"  # SnapshotDato i faktafilen. Med dagens dato ville året være over, og ingen tiltak ha virkning


def nye_koder(d: Okonomidata) -> dict[str, dict]:
    """Nøytral kode og nøytralt navn for hver enhet. Bokstaven følger rekkefølgen i ansvarskodene."""
    per_type: dict[str, list[str]] = {}
    for e in d.enheter():
        per_type.setdefault(e["type"], []).append(e["kode"])
    flagg = {g["kode"]: g for g in d.grunnlag()}
    ut = {}
    for i, e in enumerate(d.enheter(), 1):
        like = per_type[e["type"]]
        bokstav = f" {'ABCDEFGHIJ'[like.index(e['kode'])]}" if len(like) > 1 else ""
        ut[e["kode"]] = {"ny": f"E{i:02}", "navn": NAVN[e["type"]] + bokstav,
                         "barnehage": flagg[e["kode"]]["barnehage"], "skole": flagg[e["kode"]]["skole"]}
    return ut


def demodata(d: Okonomidata) -> dict:
    koder, cfg = nye_koder(d), load_tiltak()
    rader = d._sporr("""
        SELECT Ansvar, Funksjon, Konto, any_value(art), any_value(kategori), list(r ORDER BY maaned), list(b ORDER BY maaned),
               list(a ORDER BY maaned), count(*), min(maaned), max(maaned)
        FROM (SELECT Ansvar, Funksjon, Konto, maaned, any_value(art) art, any_value(kategori) kategori,
                     coalesce(sum(regnskap), 0) r, sum(budsjett) b, sum(arsbudsjett) a FROM f GROUP BY 1, 2, 3, 4)
        GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""", [])
    if any(r[8:] != (12, 1, 12) for r in rader):
        raise DataFeil("Minst én kontostreng mangler måneder")
    typer = {k: {f: v[f] for f in ("tittel", "tekst", "organ", "hjemler", "bemanning") if f in v}
             for k, v in cfg["typer"].items()}
    sok = open_search(use_embedding=False)
    try:
        kontroll = Kontroll(sok)
        brukte = {h for t in typer.values() for h in t["hjemler"]} | {"bhl_26", "oppl_14_2"}
        hjemler = {h: kontroll.hjemmel(h) for h in sorted(brukte)}
    finally:
        sok.con.close()
    navn = {n: dict(d._sporr(f"SELECT DISTINCT {k}, {v} FROM f ORDER BY 1", []))
            for n, k, v in (("funksjoner", "Funksjon", "KOSTRA_Funksjon_Navn"), ("kontoer", "Konto", "Kontonavn"))}
    return {"aar": d.aar, "siste": d.siste_maaned, "i_dag": RAPPORTDATO, **navn,
            "enheter": {k["ny"]: {f: k[f] for f in ("navn", "barnehage", "skole")} for k in koder.values()},
            "rader": [{"enhet": koder[r[0]]["ny"], "funksjon": r[1], "konto": r[2], "art": r[3],
                       "kjop": r[4] == "Kjøp av varer og tjenester", "r": r[5], "b": r[6], "a": r[7]} for r in rader],
            "cfg": {"toleranse": cfg["toleranse"], "satser": cfg["satser"], "grupper": cfg["grupper"], "typer": typer,
                    "hjemler": hjemler, "status": STATUS, "organ": ORGAN}}


def lag(d: Okonomidata) -> str:
    html = (STATISK / "okonomi.html").read_text(encoding="utf-8")
    js = (STATISK / "okonomi.js").read_text(encoding="utf-8")
    data = json.dumps(demodata(d), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")

    def bytt(tekst: str, gammel: str, ny: str) -> str:
        if tekst.count(gammel) != 1:
            raise DataFeil(f"Siden er endret. Fant ikke entydig: {gammel[:60]}")
        return tekst.replace(gammel, ny)

    start, slutt = js.index("async function api(sti, valg) {"), js.index("function visFeil(e)")
    js = js[:start] + "const api = (sti) => demoApi(sti);\n" + js[slutt:]
    js = js.replace("(fra i dag)", "(første mulige)")
    nav = html[html.index('  <nav class="appnav"'):html.index("</nav>") + len("</nav>\n")]
    html = bytt(html, nav, "")
    html = bytt(html, '  <link rel="stylesheet" href="/static/skall.css">\n', "")
    html = bytt(html, '<link rel="stylesheet" href="/static/okonomi.css">',
                "<style>\n" + (STATISK / "okonomi.css").read_text(encoding="utf-8") + "</style>")
    html = bytt(html, '<div class="kort ai">', '<div class="kort ai" hidden>')
    html = bytt(html, "<footer>Selvstendig demoprosjekt med demonstrasjonstall,",
                "<footer>Nettdemo. Tallene er oppdiktede og enhetsnavnene er erstattet. AI-forslag og kommunedirektørens "
                "budsjettforslag er ikke med. Selvstendig demoprosjekt med demonstrasjonstall,")
    return bytt(html, '<script src="/static/okonomi.js"></script>',
                f'<script type="application/json" id="demodata">{data}</script>\n<script>\n'
                + js.replace('"use strict";', '"use strict";\n' + (STATISK / "nettdemo_api.js").read_text(encoding="utf-8"), 1)
                + "</script>")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        side = lag(Okonomidata())
    except (DataFeil, FileNotFoundError) as exc:
        logger.error("%s", exc)
        return 1
    UT.parent.mkdir(exist_ok=True)
    UT.write_text(side, encoding="utf-8", newline="\n")
    logger.info("Laget %s (%d kB)", UT, UT.stat().st_size // 1024)
    return 0


if __name__ == "__main__":
    sys.exit(main())
