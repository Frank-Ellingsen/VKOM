"""Eget ark med lagrede AI-utkast. Leser bare filen fra src/okonomi/utkast.py og kaller aldri en modell.

Arket har bare faste verdier. Ingen formler i arbeidsboken viser hit, så rapporttallene er like med og uten arket.
"""

import logging
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from src.okonomi.config import load_llm
from src.okonomi.rapport import Okonomidata
from src.okonomi.utkast import UtkastFeil, les_utkast
from src.reporting.avviksrapport_excel import INNDATA, KR_TABELL, _bredder, _hode, _tittel, _utskrift

logger = logging.getLogger(__name__)

ARK = "AI-anbefalinger"
LILLA = "6A4C93"
HODERAD = 9
# Kolonnene er delt etter hvem som står bak innholdet.
GRUPPER = [("Forslag fra språkmodellen", LILLA, ["Horisont", "Tiltak", "Beskrivelse", "Risiko", "Gjelder"]),
           ("Beregnet og kontrollert av regler", "1F4D3A", ["Beløp", "Status", "Avgjøres av", "Hjemler", "Merknader"]),
           ("Funnet i regelverket (RAG)", "2F5D8A", ["Relevante bestemmelser"]),
           ("Vurdering", "7F6000", ["Beslutning", "Vurdert av", "Kommentar"])]
BREDDER = [11, 30, 52, 34, 28, 18, 20, 26, 34, 52, 70, 15, 18, 34]
UTDRAG_TEGN = 240


def ai_valg() -> list[str]:
    return list(load_llm()["leverandorer"])


def _tekst(celle, verdi: str) -> None:
    """Tekst fra modellen skal aldri tolkes som en formel, heller ikke når den begynner med =."""
    celle.value = verdi
    if verdi:
        celle.data_type = "s"
    celle.alignment = Alignment(vertical="top", wrap_text=True)


def _kilde(t: dict) -> str:
    """Kildehenvisning og begynnelsen av utdraget som regelsøket fant."""
    utdrag = " ".join(t["utdrag"].split())
    utdrag = utdrag if len(utdrag) <= UTDRAG_TEGN else utdrag[:UTDRAG_TEGN].rsplit(" ", 1)[0] + " …"
    return f"{t['dokument']}, {f"side {t['side']}" if t['side'] else t['seksjon']}: «{utdrag}»" + (f" OBS: {t['advarsel']}" if t["advarsel"] else "")


def _rad(a: dict) -> list:
    k = a["kontroll"]
    hjemler = [f"{h['dokument']} {h['sted']}" + (f", side {h['side']}" if h["side"] else "" if h["bekreftet"] else " (ikke bekreftet)") for h in k["hjemler"]]
    return ["Kort sikt" if a["horisont"] == "kort" else "Lang sikt", a["tittel"], a["tekst"], a["risiko"],
            "\n".join(a["gjelder_navn"]), a["belop"], k["etikett"], k["organ"], "\n".join(hjemler),
            "\n".join([*a["merknader"], *k["begrunnelse"]]), "\n".join(_kilde(t) for t in k["relaterte"])]


def legg_til_ai_ark(wb: Workbook, data: Okonomidata, enhet: str | None, maaned: int, modell: str) -> None:
    ws = wb.create_sheet(ARK)
    ws.sheet_properties.tabColor = LILLA
    _bredder(ws, BREDDER)
    _utskrift(ws)
    _tittel(ws, "AI-anbefalinger", "AI-utkast. Beslutningsstøtte som må vurderes av et menneske før bruk.")
    try:
        u = les_utkast(data, enhet, maaned, modell)
    except UtkastFeil as exc:
        logger.warning("%s: %s", enhet or "samlet", exc)
        ws["A4"] = str(exc)
        ws["A5"] = f"Kjør python -m src.agents.lag_utkast --modell {modell}, og lag rapporten på nytt."
        return
    r = u["resultat"]
    aktive = [a for a in r["tiltak"] if a["kontroll"]["status"] != "stanset"]
    stanset = len(r["tiltak"]) - len(aktive)
    ws["A3"] = (f"Modell: {r['modell']}. Laget {datetime.fromisoformat(u['laget']):%d.%m.%Y kl. %H.%M}. "
                f"Tall til og med måned {maaned} {u['aar']}. Følger ikke månedsvalg eller filtre i de andre arkene.")
    ws["A4"] = ("Modellen velger tiltakstype, enheter og andel, og skriver teksten. Faste regler setter tak, beløp, "
                "status og hjemler. AI-gjennomgangen kan bare gjøre statusen strengere.")
    ws["A5"] = "Ingen andre ark bruker verdier herfra."
    merknader = [*r["merknader"], *([f"{stanset} forslag ble stanset av regelkontrollen og vises ikke."] if stanset else [])]
    _tekst(ws["A6"], " ".join(merknader))
    ws["A6"].alignment = Alignment(wrap_text=False)
    if not aktive:
        return
    kol = 1
    for navn, farge, felt in GRUPPER:
        for i in range(len(felt)):
            ws.cell(HODERAD - 1, kol + i).fill = PatternFill("solid", fgColor=farge)
        ws.cell(HODERAD - 1, kol, navn).font = Font(bold=True, color="FFFFFF")
        kol += len(felt)
    hoder = [f for _, _, felt in GRUPPER for f in felt]
    _hode(ws, HODERAD, hoder, tekstkolonner=len(hoder))
    for rad, a in enumerate(aktive, start=HODERAD + 1):
        for nr, verdi in enumerate(_rad(a), start=1):
            celle = ws.cell(rad, nr)
            if isinstance(verdi, (int, float)):
                celle.value, celle.number_format = verdi, KR_TABELL
                celle.alignment = Alignment(vertical="top")
            else:
                _tekst(celle, verdi or ("Ikke tallfestet" if nr == 6 else ""))
        for nr in range(len(hoder) - 2, len(hoder) + 1):
            ws.cell(rad, nr).fill, ws.cell(rad, nr).alignment = INNDATA, Alignment(vertical="top", wrap_text=True)
        # Excel tilpasser ikke radhøyden selv når openpyxl skriver filen.
        linjer = max(sum(-(-max(len(d), 1) // int(b * 0.95)) for d in str(v or "").split("\n"))
                     for v, b in zip(_rad(a), BREDDER))
        ws.row_dimensions[rad].height = min(409, 15 * linjer + 4)
    siste = HODERAD + len(aktive)
    valg = DataValidation(type="list", formula1='"Godkjent,Avvist,Må avklares"', allow_blank=True)
    ws.add_data_validation(valg)
    kolonne = get_column_letter(hoder.index("Beslutning") + 1)
    valg.add(f"{kolonne}{HODERAD + 1}:{kolonne}{siste}")
    ws.freeze_panes = ws.cell(HODERAD + 1, 3)
