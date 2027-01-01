"""Delbar rapport: én HTML-fil per enhet, uten skript og uten eksterne ressurser. Kan skrives ut til PDF.

Filen for en enhet inneholder bare enhetens egne tall og kommunens samlede avviksprosent, aldri andre enheters tall.
"""

from datetime import datetime
from html import escape as e

from src.dashboard.tekst import MAANED, MND, RAG, etikett, funn, kr, prosent, tall
from src.okonomi.arsak import MONSTER, kontrollsporsmal
from src.okonomi.config import load_tiltak
from src.okonomi.prognose import HOVEDMETODE

STIL = """
body{font:15px/1.5 "Segoe UI",system-ui,sans-serif;color:#191919;max-width:900px;margin:32px auto;padding:0 20px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:32px 0 8px}p{margin:6px 0}.svak{color:#666}
table{border-collapse:collapse;width:100%;margin:8px 0}th,td{text-align:left;padding:6px 10px 6px 0;vertical-align:top;
border-bottom:1px solid #e7e7e7}th{font-weight:600}td.t,th.t{text-align:right;white-space:nowrap;
font-variant-numeric:tabular-nums}dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}
dt{color:#666}dd{margin:0;font-size:22px;font-weight:600}.ai{border:1px solid #c2c2c2;border-radius:6px;padding:4px 18px 14px}
svg{width:100%;height:auto}svg text{font:12px "Segoe UI",system-ui,sans-serif;fill:#191919}
@media print{body{margin:0;max-width:none}h2{break-after:avoid}tr,svg{break-inside:avoid}}
"""


def _tabell(hoder: list[str], rader: list[list[str]], tallkolonner: set[int]) -> str:
    def rad(celler: list[str], tagg: str) -> str:
        return "<tr>" + "".join(f"<{tagg}{' class=t' if i in tallkolonner else ''}>{e(c)}</{tagg}>"
                                for i, c in enumerate(celler)) + "</tr>"
    return f"<table>{rad(hoder, 'th')}{''.join(rad(r, 'td') for r in rader)}</table>"


def _stolper(rader: list[tuple[str, float]], alt: str) -> str:
    """Divergerende, liggende stolper som SVG. Rødt er merforbruk, blått er mindreforbruk."""
    storst = max((abs(v) for _, v in rader), default=0) or 1
    ut = []
    for i, (navn, v) in enumerate(rader):
        y, b = 6 + i * 26, abs(v) / storst * 210
        x = 560 if v > 0 else 560 - b
        ut.append(f'<text x="0" y="{y + 13}">{e(navn)}</text>'
                  f'<rect x="{x:.1f}" y="{y}" width="{b:.1f}" height="18" rx="2" fill="{"#ec4647" if v > 0 else "#257de0"}"/>'
                  f'<text x="{560 + b + 6 if v > 0 else 560 - b - 6:.1f}" y="{y + 13}" '
                  f'text-anchor="{"start" if v > 0 else "end"}">{tall(v / 1000, True)}</text>')
    h = 8 + len(rader) * 26
    return (f'<svg viewBox="0 0 860 {h}" role="img" aria-label="{e(alt)}">'
            f'<line x1="560" x2="560" y1="0" y2="{h}" stroke="#c2c2c2"/>{"".join(ut)}</svg>')


def _hjemler(k: dict) -> str:
    # Flere sitater kan stå på samme sted. Stedet nevnes én gang.
    return "; ".join(dict.fromkeys(
        f"{h['dokument']} {h['sted']}"
        + (
            f", side {h['side']}"
            if h["bekreftet"] and h["side"]
            else " (ikke bekreftet)"
        )
        for h in k["hjemler"]
    ))


def lag_html(enhet: dict | None, analyse: dict, plan: dict, utkast: dict | None) -> str:
    r, a, p = analyse["rapport"], analyse["arsak"], analyse["prognose"]
    t, tittel = r["total"], etikett(enhet) if enhet else "Alle enheter"
    regler = load_tiltak()["typer"]
    kort = {"Avvik hittil i år": kr(t["avvik"], True), "Andel av budsjettet": prosent(t["avvik_andel"], True),
            "Prognose for årsavvik": kr(t["arsavvik"], True), "Status": RAG[t["rag"]][1]}
    deler = [
        f"<h1>{e(tittel)}</h1><p class=svak>Status per {MAANED[r['maaned']]} {r['aar']}. Laget "
        f"{datetime.now():%d.%m.%Y}. Uavhengig porteføljeprosjekt med demonstrasjonsdata. Rapporten er beslutningsstøtte og ikke et vedtak.</p>"
        "<p class=svak>Avvik er regnskap minus budsjett. Merforbruk er positivt.</p>",
        "<dl>" + "".join(f"<div><dt>{e(n)}</dt><dd>{e(v)}</dd></div>" for n, v in kort.items()) + "</dl>",
        "<h2>Hvorfor avviket oppstår</h2>", *(f"<p><b>{e(n)}:</b> {e(tekst)}</p>" for n, tekst in funn(a, p)),
        "<h2>Avvik per konto, tusen kroner</h2>",
        _stolper([(x["navn"], x["avvik"]) for x in a["per_konto"]], "Avvik per konto"),
        _tabell(["Konto", "Avvik", "Av budsjett", "Mønster"],
                [[f"{x['kode']} {x['navn']}", kr(x["avvik"], True), prosent(x["andel"], True), MONSTER[x["monster"]]]
                 for x in a["per_konto"]], {1, 2}),
        "<h2>Avvik per måned, tusen kroner</h2>",
        _stolper([(MND[m], v) for m, v in p["avvik"].items()], "Avvik per måned"),
        "<h2>Prognose for årsavvik</h2>",
        _tabell(["Metode", "Årsavvik", "Snittfeil per måned i ettertest"],
                [[m["navn"] + (" (brukes i tiltakene)" if m["navn"] == HOVEDMETODE else ""), kr(m["arsavvik"], True),
                  "–" if m["feil"] is None else kr(m["feil"])] for m in p["metoder"]], {1, 2}),
    ]
    if t["avvik"] > 0:
        deler += ["<h2>Dette må enheten avklare</h2><ul>",
                  *(f"<li>{e(s)}</li>" for s in kontrollsporsmal(a["per_konto"][0]["kode"])), "</ul>"]
    # Tittel og tekst fra regelverket i config: den beregnede teksten kan nevne andre enheter ved navn.
    deler += ["<h2>Regelbaserte tiltak</h2>",
              _tabell(["Tiltak", "Beløp", "Status", "Hjemmel"],
                      [[f"{'Kort' if x['horisont'] == 'kort' else 'Lang'} sikt: "
                        + (x["tittel"] if x["kilde"] == "budsjettforslag" else regler[x["type"]]["tittel"]),
                        kr(x["belop"]), x["kontroll"]["etikett"], _hjemler(x["kontroll"])]
                       for x in plan["kort"]["tiltak"] + plan["lang"]["tiltak"]], {1})]
    if utkast:
        tiltak = [x for x in utkast["resultat"]["tiltak"] if x["kontroll"]["status"] != "stanset"]
        deler += [f"<div class=ai><h2>AI-forslag</h2><p class=svak>Skrevet av {e(utkast['resultat']['modell'])} "
                  f"{datetime.fromisoformat(utkast['laget']):%d.%m.%Y}. Beløp, status og hjemmel er satt av faste regler. "
                  "Forslagene må vurderes av økonomirådgiver.</p>",
                  _tabell(["Forslag", "Beløp", "Status", "Hjemmel"],
                          [[f"{x['tittel']}. {x['tekst']} Risiko: {x['risiko']}", kr(x["belop"]),
                            x["kontroll"]["etikett"], _hjemler(x["kontroll"])] for x in tiltak], {1}), "</div>"]
    return (f'<!DOCTYPE html><html lang="nb"><head><meta charset="utf-8"><title>{e(tittel)} – statusrapport</title>'
            f"<style>{STIL}</style></head><body>{''.join(deler)}</body></html>")
