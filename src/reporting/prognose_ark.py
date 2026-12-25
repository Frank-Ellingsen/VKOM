"""Arket Prognoseanalyse: totalen, lønn og andre utgifter per budsjettansvar. Faste formler, ingen språkmodell.

Arket har bare faste verdier, og ingen andre ark viser hit. Metodene ligger i src/okonomi/prognose.py. Den lineære
prognosen er den offisielle, som ellers i arbeidsbøkene og i Power BI.
"""

import re
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment
from openpyxl.worksheet.worksheet import Worksheet

from src.okonomi.prognose import HOVEDMETODE, INTERVALLMETODE, Serie, maanedsserier, prognose_serie
from src.okonomi.rapport import Okonomidata
from src.reporting.avviksrapport_excel import BOLD, GRAA, KR_TABELL, MAANEDER, TOPP, _bredder, _hode, _tittel, _utskrift

PROGNOSEARK = "Prognoseanalyse"
Del = tuple[str, str, Serie, Serie]  # ansvar, område, regnskap, budsjett
KOLONNER = ["Ansvar", "Område", "Årsbudsjett", "Regnskap hittil", "Avvik hittil", "Årsavvik, lineær",
            "Årsavvik, normalmåneder", "80 % nedre", "80 % øvre", "Minst feil i ettertest", "Årsavvik, den metoden",
            "Feil per måned, den metoden"]
LONN_MAANED = {"Måned", "Ansvar", "Konto", "Budsjett", "Regnskap"}


def _tall(ws: Worksheet, rad: int, kol: int, verdi: float | None) -> None:
    celle = ws.cell(rad, kol, verdi)
    celle.number_format, celle.alignment = KR_TABELL, Alignment(horizontal="right", vertical="top")


def _overskrift(ws: Worksheet, rad: int, tekst: str) -> None:
    ws.cell(rad, 1, tekst).font = BOLD


def _skriv(ws: Worksheet, deler: list[Del], hoved: list[Del], notater: list[str], offisiell: bool = True) -> None:
    """Én rad per ansvar og område, og deretter måneder, metoder og graf for hovedradene."""
    _bredder(ws, [34, 24, *[18] * 7, 30, 18, 18])
    _utskrift(ws)
    for rad, tekst in enumerate(notater, start=3):
        ws.cell(rad, 1, tekst).font = GRAA
    rad = len(notater) + 4
    _hode(ws, rad, KOLONNER)
    if offisiell:
        ws.cell(rad, 6).value += " (offisiell)"
    ws.cell(rad, 10).alignment = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
    ws.row_dimensions[rad].height = 32
    ws.freeze_panes = ws.cell(rad + 1, 3)
    for ansvar, omrade, regnskap, budsjett in deler:
        rad += 1
        p = prognose_serie(regnskap, budsjett)
        metode = {m["navn"]: m for m in p["metoder"]}
        beste = min((m for m in p["metoder"] if m["feil"] is not None), key=lambda m: m["feil"], default=None)
        slutt = p["kurve"][-1]
        ws.cell(rad, 1, ansvar), ws.cell(rad, 2, omrade)
        ws.cell(rad, 10, beste["navn"] if beste else "For få måneder til ettertest").alignment = Alignment(indent=1)
        for kol, verdi in {3: sum(budsjett.values()), 4: sum(regnskap.values()), 5: sum(p["avvik"].values()),
                           6: metode[HOVEDMETODE]["arsavvik"], 7: metode[INTERVALLMETODE]["arsavvik"],
                           8: slutt["nedre"], 9: slutt["ovre"], 11: beste and beste["arsavvik"],
                           12: beste and beste["feil"]}.items():
            _tall(ws, rad, kol, None if verdi is None else round(verdi, 2))
        if (ansvar, omrade) == deler[0][:2] or omrade == "Totalt":
            for kol in range(1, len(KOLONNER) + 1):
                ws.cell(rad, kol).font, ws.cell(rad, kol).border = BOLD, TOPP
    for ansvar, omrade, regnskap, budsjett in hoved:
        rad = _detaljer(ws, rad + 2, f"{ansvar}: {omrade.lower()}", prognose_serie(regnskap, budsjett), budsjett, regnskap,
                        offisiell)


def _detaljer(ws: Worksheet, rad: int, navn: str, p: dict, budsjett: Serie, regnskap: Serie, offisiell: bool) -> int:
    _overskrift(ws, rad, f"{navn}, måned for måned")
    hode = rad + 1
    _hode(ws, hode, ["Måned", "Type", "Budsjett", "Regnskap eller anslag", "Akkumulert avvik", "80 % nedre", "80 % øvre"])
    ws.row_dimensions[hode].height = 32
    forrige = 0.0
    for i, k in enumerate(p["kurve"], start=1):
        m = k["maaned"]
        ws.cell(hode + i, 1, MAANEDER[m - 1][:3]), ws.cell(hode + i, 2, "Regnskap" if k["kjent"] else "Anslag")
        belop = regnskap[m] if k["kjent"] else budsjett[m] + k["avvik"] - forrige
        forrige = k["avvik"]
        siste = m >= p["maaned"]  # intervallet starter i siste kjente måned, slik at linjene henger sammen
        for kol, verdi in enumerate((budsjett[m], belop, k["avvik"], k["nedre"] if siste else None,
                                     k["ovre"] if siste else None), start=3):
            _tall(ws, hode + i, kol, None if verdi is None else round(verdi, 2))
    slutt = hode + len(p["kurve"])
    graf = LineChart()
    graf.title, graf.height, graf.width = "Akkumulert avvik med 80 % intervall", 9, 21
    graf.add_data(Reference(ws, min_col=5, max_col=7, min_row=hode, max_row=slutt), titles_from_data=True)
    graf.set_categories(Reference(ws, min_col=1, min_row=hode + 1, max_row=slutt))
    for serie, farge, strek in zip(graf.series, ("1B5FAA", "5B6770", "5B6770"), ("solid", "sysDash", "sysDash")):
        serie.graphicalProperties.line.solidFill, serie.graphicalProperties.line.prstDash = farge, strek
        serie.graphicalProperties.line.width, serie.smooth = 22000, False
    graf.title.overlay = graf.legend.overlay = False
    graf.legend.position, graf.x_axis.delete, graf.y_axis.delete = "b", False, False
    graf.y_axis.number_format, graf.y_axis.numFmt.sourceLinked = "#,##0", False
    graf.x_axis.tickLblPos = "low"
    ws.add_chart(graf, f"I{rad}")

    rad = slutt + 2
    _overskrift(ws, rad, f"{navn}, fem metoder")
    _hode(ws, rad + 1, ["Metode", "Rolle", "Årsavvik", "Feil per måned"])
    roller = {HOVEDMETODE: "Offisiell" if offisiell else "", INTERVALLMETODE: "Grunnlag for intervallet"}
    for i, m in enumerate(p["metoder"], start=2):
        ws.cell(rad + i, 1, m["navn"]), ws.cell(rad + i, 2, roller.get(m["navn"], ""))
        _tall(ws, rad + i, 3, m["arsavvik"]), _tall(ws, rad + i, 4, m["feil"])
    return rad + 1 + len(p["metoder"])


def _notater(maaned: int, aar: int | str, offisiell: str) -> list[str]:
    return [f"Regnskap til og med {MAANEDER[maaned - 1]} {aar}. Beregnet med faste formler, ikke av en språkmodell. "
            "Følger ikke månedsvalg eller filtre i de andre arkene.",
            f"{offisiell} 80 % intervallet gjelder normalmånedene (uten juni og juli) og "
            "bygger på få måneder i ett år.",
            "Feil per måned: gjennomsnittlig bom da metoden ble prøvd på måneder som allerede er kjent. Lavere er bedre.",
            "Intervallene kan ikke summeres over enheter eller områder."]


def _omrader(d: Okonomidata, enhet: str | None, maaned: int, navn: str) -> list[Del]:
    """Totalen, lønn og andre utgifter. De to siste summerer til totalen."""
    lonn = d.lonnskontoer()
    andre = {rad[4] for rad in d.maanedslinjer(enhet)} - lonn
    ut = [(navn, "Totalt", *maanedsserier(d, enhet, maaned))]
    for omrade, kontoer in (("Lønn og sosiale utgifter", lonn), ("Andre utgifter", andre)):
        regnskap, budsjett = maanedsserier(d, enhet, maaned, kontoer)
        if any(budsjett.values()) or any(regnskap.values()):
            ut.append((navn, omrade, regnskap, budsjett))
    return ut


def legg_til_prognose(wb: Workbook, d: Okonomidata, enhet: str | None, maaned: int) -> None:
    """Arket for én enhet, eller for alle enheter samlet med tre rader per budsjettansvar."""
    ws = wb.create_sheet(PROGNOSEARK)
    ws.sheet_properties.tabColor = "1F4D3A"
    _tittel(ws, "Prognoseanalyse: budsjett og lønn", "Demonstrasjonstall. Beslutningsstøtte. Positivt avvik = merforbruk.")
    navn = {e["kode"]: f"{e['kode']} - {e['navn']}" for e in d.enheter()}
    deler = _omrader(d, enhet, maaned, navn[enhet] if enhet else "Alle enheter")
    hoved = deler[:2]
    if enhet is None:
        for kode, n in navn.items():
            deler += _omrader(d, kode, maaned, n)
    _skriv(ws, deler, hoved, _notater(maaned, d.aar, "Den lineære prognosen er den offisielle."))


def er_lonnsbudsjett(wb: Workbook) -> bool:
    """Lønnsbudsjettet (lonnsbudsjett_excel.py) har månedstall per konto i arket Måned og ikke noe Data-ark."""
    return ("Data" not in wb.sheetnames and {"Sammendrag", "Måned"} <= set(wb.sheetnames)
            and any(LONN_MAANED <= set(r) for r in wb["Måned"].iter_rows(max_row=6, values_only=True)))


def legg_til_lonnsprognose(wb: Workbook, kilde: Workbook) -> None:
    """Prognose for lønnsbudsjettet, regnet av månedstallene i filen selv. Hever ValueError hvis de ikke går opp."""
    rader = list(kilde["Måned"].iter_rows(values_only=True))
    start = next(i for i, r in enumerate(rader) if LONN_MAANED <= set(r))
    kol = {navn: i for i, navn in enumerate(rader[start]) if navn}
    regnskap: dict = defaultdict(lambda: defaultdict(float))
    budsjett: dict = defaultdict(lambda: defaultdict(float))
    # Arket Måned kan ha posteringer etter avslutningsmåneden. Sammendraget sier hvor langt regnskapet gjelder.
    treff = re.search(r"til og med måned (\d+)", str(kilde["Sammendrag"]["A2"].value))
    if not treff:
        raise ValueError("lønnsbudsjettet oppgir ikke siste avsluttede måned")
    siste = int(treff[1])
    for r in rader[start + 1:]:
        m, ansvar = r[kol["Måned"]], r[kol["Ansvar"]]
        if not isinstance(m, int):
            continue
        budsjett[ansvar][m] += r[kol["Budsjett"]] or 0
        if m <= siste:
            regnskap[ansvar][m] += r[kol["Regnskap"]] or 0
    oppsummert = list(kilde["Sammendrag"].iter_rows(values_only=True))
    topp = next((i for i, r in enumerate(oppsummert) if "Regnskap hittil" in r and "Ansvar" in r), None)
    if topp is None or not regnskap:
        raise ValueError("lønnsbudsjettet mangler sammendrag eller månedstall")
    felt = {navn: i for i, navn in enumerate(oppsummert[topp]) if navn}
    navn = {r[felt["Ansvar"]]: r for r in oppsummert[topp + 1:] if r[felt["Ansvar"]] in budsjett}
    for ansvar, b in budsjett.items():
        r = navn.get(ansvar)
        if (r is None or abs(sum(regnskap[ansvar].values()) - r[felt["Regnskap hittil"]]) > 1
                or abs(sum(b.values()) - r[felt["Budsjett alle lønnskonti"]]) > 1):
            raise ValueError(f"månedstallene for {ansvar} stemmer ikke med sammendraget")
    if any(len(b) != 12 for b in budsjett.values()):
        raise ValueError("lønnsbudsjettet mangler budsjett for noen måneder")
    samlet = [defaultdict(float), defaultdict(float)]
    for serier, sum_ in zip((regnskap, budsjett), samlet):
        for s in serier.values():
            for m, v in s.items():
                sum_[m] += v
    deler = [("Alle ansvar i lønnsbudsjettet", "Lønn", *(dict(sorted(s.items())) for s in samlet)),
             *((f"{a} - {navn[a][felt['Navn']]}", "Lønn", dict(sorted(regnskap[a].items())),
                dict(sorted(budsjett[a].items()))) for a in sorted(budsjett))]
    ws = wb.create_sheet(PROGNOSEARK)
    ws.sheet_properties.tabColor = "1F4D3A"
    _tittel(ws, "Prognoseanalyse: lønn", "Demonstrasjonstall. Beslutningsstøtte. Positivt avvik = merforbruk.")
    aar = (re.search(r"\b20\d\d\b", str(kilde["Sammendrag"]["A1"].value)) or [""])[0]
    _skriv(ws, deler, deler, _notater(siste, aar, "Regnet av arket Måned i denne filen. Prognosen i arket Prognose "
                                      "bruker stillingene og gjelder foran denne."), offisiell=False)
