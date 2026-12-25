"""Interaktiv budsjettrapport i Excel, én fil per budsjettansvarlig, med samme regler som Power BI.

Hver fil inneholder bare dataene til én enhet. I tillegg lages en samlet fil for økonomirådgiveren. Alle tall i
rapporten er formler mot tabellen «tData». Slicerne filtrerer tabellen, og kolonnen «Vis» forteller formlene hvilke
rader som er synlige. Avvik = regnskap - budsjett, og positivt avvik er merforbruk.

openpyxl kan ikke lage slicere eller regne ut formler. Det gjør budsjettrapport_ferdigstill.ps1 med Excel på maskinen.
Uten Excel (--uten-excel) mangler slicerne, og filen må åpnes og lagres én gang før den deles.
"""

import argparse
import json
import logging
import re
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.chart.text import RichText
from openpyxl.drawing.line import LineProperties
from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.writer.theme import theme_xml

from src.okonomi.config import load_tiltak
from src.okonomi.rapport import FERIEMAANEDER, DataFeil, Okonomidata
from src.reporting.ai_ark import ai_valg, legg_til_ai_ark
from src.reporting.avviksrapport_excel import (BOLD, GRAA, INNDATA, KORT, KR, KR_TABELL, MAANEDER, PROSENT, TOPP,
                                               VENSTRE, _bredder, _farger, _hode, _status, _tittel, _utskrift)

logger = logging.getLogger(__name__)

UT_MAPPE = Path("data/budsjettrapport")
FERDIGSTILL = Path(__file__).with_name("budsjettrapport_ferdigstill.ps1")
NOTIS = "Demonstrasjonstall. Beslutningsstøtte. Positivt avvik = merforbruk."
KR_HEL = '#,##0 "kr"'
TUSEN = "#,##0;-#,##0;"  # null vises ikke, så grafene får bare relevante etiketter
GRONN, LYS, ROD, MORK = "2F7255", "8DB5A0", "B4472D", "1F4D3A"
HVIT_KORT = Font(bold=True, size=15, color=MORK)
TOPP_ANTALL = 8
DATAKOLONNER = ["Enhet", "Funksjon", "Kontogruppe", "Konto", "Måned", "Budsjett", "Regnskap", "Avvik", "Vis"]
SYNLIG, HITTIL = "tData[Vis],1", 'tData[Måned],"<="&Maaned'


def _sum(kolonne: str, *vilkaar: str) -> str:
    return f"SUMIFS(tData[{kolonne}],{','.join(vilkaar)})"


def _navn(wb: Workbook, navn: str, ref: str) -> None:
    wb.defined_names[navn] = DefinedName(navn, attr_text=ref)


def _data(ws: Worksheet, linjer: list[tuple], grupper: dict[str, str]) -> None:
    ws.append(DATAKOLONNER)
    for rad, (ansvar, enhet, funksjon, f_navn, konto, k_navn, maaned, budsjett, regnskap) in enumerate(linjer, start=2):
        ws.append([f"{ansvar} - {enhet}", f"{funksjon} - {f_navn}", grupper[konto], f"{konto} - {k_navn}", maaned,
                   budsjett, regnskap, f'=IF(G{rad}="","",G{rad}-F{rad})', f"=_xlfn.AGGREGATE(3,5,A{rad})"])
        for kol in (6, 7, 8):
            ws.cell(rad, kol).number_format = KR
    tabell = Table(displayName="tData", ref=f"A1:I{len(linjer) + 1}")
    tabell.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=True)
    ws.add_table(tabell)
    ws.freeze_panes = "A2"
    _bredder(ws, [38, 42, 30, 50, 10, 19, 19, 19, 8])


def _beregning(ws: Worksheet, kontoer: list[str], enheter: list[str]) -> dict[str, int]:
    """Mellomregninger for kort og grafer. Grafene bruker tusen kr, resten hele beløp."""
    _tittel(ws, "Beregning", "Mellomregninger for arket Rapport. Følger måned og slicere. Skal ikke endres.")
    _hode(ws, 4, ["Nøkkeltall", "Verdi"], 1)
    ferie = "+".join(_sum("Regnskap", SYNLIG, HITTIL, f"tData[Måned],{m}") for m in FERIEMAANEDER)
    normale = "Maaned" + "".join(f"-(Maaned>={m})" for m in FERIEMAANEDER)
    nokkeltall = [
        ("Budsjett", _sum("Budsjett", SYNLIG, HITTIL)), ("Regnskap", _sum("Regnskap", SYNLIG, HITTIL)),
        ("Avvik", "ROUND(kRegnskap-kBudsjett,2)"), ("Aarsbudsjett", _sum("Budsjett", SYNLIG)),
        ("Prognose", "ROUND(kRegnskap/Maaned*12,2)"), ("Aarsavvik", "ROUND(kPrognose-kAarsbudsjett,2)"),
        ("Innsparing", "IF(Maaned=12,0,MAX(0,kAarsavvik)/(12-Maaned))"),
        ("AvvikProsent", "IF(kBudsjett=0,0,kAvvik/ABS(kBudsjett))"),
        ("Status", _status("kAvvik", "kBudsjett")),
        ("AarsavvikRest", "kAvvik"),
        ("AarsavvikNormal", f"ROUND(kRegnskap+(kRegnskap-({ferie}))/({normale})*(12-Maaned)-kAarsbudsjett,2)"),
        # Filtrerer noen på måned i arket Data, blir tallene ufullstendige. Alle strenger har tolv måneder.
        ("FilterFeil", 'OR(SUM(tData[Vis])=0,SUM(tData[Vis])<>12*COUNTIFS(tData[Vis],1,tData[Måned],1))'),
    ]
    for rad, (navn, formel) in enumerate(nokkeltall, start=5):
        ws[f"A{rad}"], ws[f"B{rad}"] = navn, f"={formel}"
        ws[f"B{rad}"].number_format = PROSENT if navn == "AvvikProsent" else KR
        _navn(ws.parent, f"k{navn}", f"Beregning!$B${rad}")

    _hode(ws, 4, ["Nøkkeltall", "Verdi", "", "Måned", "Budsjett", "Regnskap", "Budsjett hittil", "Regnskap hittil",
                  "Prognose"], 1)
    for m, maaned in enumerate(MAANEDER, start=1):
        rad, en = 4 + m, f"tData[Måned],{m}"
        ws[f"D{rad}"] = maaned[:3]
        ws[f"E{rad}"] = f"={_sum('Budsjett', SYNLIG, en)}/1000"
        ws[f"F{rad}"] = f"=IF({m}>Maaned,NA(),{_sum('Regnskap', SYNLIG, en)}/1000)"
        ws[f"G{rad}"] = f"=SUM(E$5:E{rad})"
        ws[f"H{rad}"] = f"=IF({m}>Maaned,NA(),SUM(F$5:F{rad}))"
        ws[f"I{rad}"] = f"=IF({m}<Maaned,NA(),kRegnskap/Maaned*{m}/1000)"

    steder = {}
    for navn, poster, start, felt in (("Konto", kontoer, 20, "Konto"), ("Enhet", enheter, 24 + len(kontoer), "Enhet")):
        antall = min(TOPP_ANTALL, len(poster)) if navn == "Konto" else len(poster)
        # Kontoer rangeres etter størrelsen på avviket uansett fortegn, enheter etter høyest merforbruk.
        rang = "ABS(B{0})" if navn == "Konto" else "B{0}"
        _hode(ws, start, [navn, "Avvik", "Rangering", "Rekkefølge", "Navn", "Merforbruk", "Mindreforbruk"], 1)
        forste, siste = start + 1, start + len(poster)
        for nr, post in enumerate(poster, start=1):
            rad = start + nr
            ws[f"A{rad}"] = post
            ws[f"B{rad}"] = f"=ROUND({_sum('Regnskap', SYNLIG, HITTIL, f'tData[{felt}],$A{rad}')}-" \
                            f"{_sum('Budsjett', SYNLIG, HITTIL, f'tData[{felt}],$A{rad}')},2)"
            ws[f"C{rad}"] = f"={rang.format(rad)}-ROW()/1000000"  # like avvik får hver sin plass
            if nr <= antall:
                treff = f"MATCH(LARGE($C${forste}:$C${siste},{nr}),$C${forste}:$C${siste},0)"
                verdi = f"INDEX($B${forste}:$B${siste},D{rad})/1000"
                ws[f"D{rad}"] = f"={treff}"
                ws[f"E{rad}"] = f'=IF({verdi}=0,"",MID(INDEX($A${forste}:$A${siste},D{rad}),FIND(" - ",INDEX($A${forste}:$A${siste},D{rad}))+3,32))'
                ws[f"F{rad}"], ws[f"G{rad}"] = f"=MAX(0,{verdi})", f"=MIN(0,{verdi})"
        for rad in range(forste, siste + 1):
            ws[f"B{rad}"].number_format = KR_TABELL
        steder |= {navn: start, f"{navn}Antall": antall, f"{navn}Siste": siste}
    metode = steder["EnhetSiste"] + 4
    _hode(ws, metode, ["Prognosemetode", "Årsavvik", "", "", "Navn", "Merforbruk", "Mindreforbruk"], 1)
    for rad, (navn, kort, ref) in enumerate((("Resten av året på budsjett", "Resten på budsjett", "kAarsavvikRest"),
                                             ("Lineær framskriving", "Fortsetter som før", "kAarsavvik"),
                                             ("Normalmåneder uten juni og juli", "Uten juni og juli", "kAarsavvikNormal")),
                                            start=metode + 1):
        ws[f"A{rad}"], ws[f"B{rad}"], ws[f"E{rad}"] = navn, f"={ref}", kort
        ws[f"F{rad}"], ws[f"G{rad}"] = f"=MAX(0,B{rad})/1000", f"=MIN(0,B{rad})/1000"
        ws[f"B{rad}"].number_format = KR_TABELL
    steder["Metode"] = metode
    for rad in range(5, metode + 4):
        for kol in "EFGHI":
            # Null skjules i grafblokkene, og etikettene i grafene følger formatet i cellene.
            ws[f"{kol}{rad}"].number_format = TUSEN if rad > 20 else "#,##0"
    _bredder(ws, [48, 20, 14, 12, 30, 16, 16, 16, 16])
    return steder


def _skrift(storrelse: int, fet: bool = False) -> RichText:
    egenskaper = CharacterProperties(sz=storrelse * 100, b=fet, solidFill="404040")
    return RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=egenskaper), endParaRPr=egenskaper)])


def _graf(graf: BarChart | LineChart, tittel: str, kategorier: Reference, forklaring: bool) -> None:
    graf.title, graf.roundedCorners, graf.width, graf.height = tittel, False, 15.1, 7.6
    graf.title.overlay = False
    graf.title.tx.rich.p[0].pPr = ParagraphProperties(defRPr=CharacterProperties(sz=1100, b=True, solidFill=MORK))
    graf.set_categories(kategorier)
    graf.x_axis.delete = graf.y_axis.delete = False
    graf.x_axis.tickLblPos, graf.x_axis.majorTickMark, graf.y_axis.majorTickMark = "low", "none", "none"
    graf.x_axis.txPr = graf.y_axis.txPr = _skrift(9)
    graf.y_axis.number_format, graf.y_axis.numFmt.sourceLinked = "#,##0", False
    graf.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill="E3E8E5"))
    graf.y_axis.spPr = GraphicalProperties(ln=LineProperties(noFill=True))
    graf.graphical_properties = GraphicalProperties(ln=LineProperties(solidFill="D9DEDB"))
    if forklaring:
        graf.legend.position, graf.legend.overlay, graf.legend.txPr = "b", False, _skrift(9)
    else:
        graf.legend = None


def _linje(graf: LineChart, farge: str, stiplet: bool = False) -> None:
    serie = graf.series[-1]
    serie.graphicalProperties.line = LineProperties(solidFill=farge, w=28575, prstDash="sysDash" if stiplet else None)
    serie.smooth, serie.marker.symbol = False, "none"


def _avviksgraf(ws: Worksheet, tittel: str, start: int, antall: int, liggende: bool = True) -> BarChart:
    graf = BarChart()
    graf.type, graf.grouping, graf.overlap, graf.gapWidth = "bar" if liggende else "col", "clustered", 100, 45
    for kol, farge in ((6, ROD), (7, LYS)):
        graf.add_data(Reference(ws, min_col=kol, min_row=start, max_row=start + antall), titles_from_data=True)
        serie = graf.series[-1]
        serie.graphicalProperties.solidFill, serie.invertIfNegative = farge, False
        serie.dLbls = DataLabelList(showVal=True, showSerName=False, showCatName=False, showLegendKey=False,
                                    showPercent=False, txPr=_skrift(9, True), dLblPos="outEnd")
    _graf(graf, tittel, Reference(ws, min_col=5, min_row=start + 1, max_row=start + antall), False)
    if liggende:
        graf.x_axis.scaling.orientation, graf.y_axis.delete = "maxMin", True
        graf.y_axis.majorGridlines = None
    return graf


def _rapport(ws: Worksheet, wb_: Worksheet, tittel: str, undertittel: str, steder: dict[str, int], data: Okonomidata,
             maaned: int, samlet: bool, kommentarer: tuple[int, int]) -> None:
    ws.sheet_view.showGridLines, ws.sheet_view.zoomScale = False, 90
    _bredder(ws, [2, 34, 2] + [13] * 12 + [2])
    for rad in (1, 2):
        for kol in range(1, 17):
            ws.cell(rad, kol).fill = PatternFill("solid", fgColor=MORK)
    ws["B1"], ws["B2"] = tittel, undertittel
    ws["B1"].font, ws["B2"].font = Font(bold=True, size=20, color="FFFFFF"), Font(size=10, color="E8F0EB")
    ws["B1"].alignment = ws["B2"].alignment = Alignment(vertical="center")
    for rad, hoyde in ((1, 34), (2, 20), (3, 8), (4, 20), (5, 28), (6, 20), (7, 8), (8, 66), (9, 8)):
        ws.row_dimensions[rad].height = hoyde

    ws["B4"], ws["B5"] = "Til og med måned (velg i listen)", MAANEDER[maaned - 1]
    ws["B4"].font, ws["B5"].font, ws["B5"].fill = GRAA, Font(bold=True, size=14, color="0000FF"), INNDATA
    ws["B5"].alignment = Alignment(horizontal="center", vertical="center")
    valg = DataValidation(type="list", formula1=f"Forutsetninger!$A$20:$A${19 + data.siste_maaned}", allow_blank=False,
                          showErrorMessage=True, errorTitle="Ugyldig måned", error="Velg en måned fra listen.")
    ws.add_data_validation(valg)
    valg.add("B5")
    ws["B6"] = "Klikk i boksene under for å filtrere"
    ws["B6"].font = GRAA

    kort = [("Budsjett hittil", "=kBudsjett", '="Årsbudsjett "&FIXED(kAarsbudsjett/1000,0)&" tusen"'),
            ("Regnskap hittil", "=kRegnskap", '=IF(kBudsjett=0,"",FIXED(kRegnskap/kBudsjett*100,1)&" % av budsjett")'),
            ("Avvik hittil", "=kAvvik", '=IF(kAvvik>0,"Merforbruk",IF(kAvvik<0,"Mindreforbruk","I balanse"))'),
            ("Status", "=kStatus", '=FIXED(kAvvikProsent*100,1)&" % avvik"'),
            ("Forventet årsavvik", "=kAarsavvik", '="Årsprognose "&FIXED(kPrognose/1000,0)&" tusen"'),
            ("Må spares per måned", "=kInnsparing", '="for å nå balanse, "&(12-Maaned)&" måneder igjen"')]
    for nr, (navn, verdi, under) in enumerate(kort):
        kol, neste = get_column_letter(4 + nr * 2), get_column_letter(5 + nr * 2)
        for rad, tekst, skrift in ((4, navn, GRAA), (5, verdi, HVIT_KORT), (6, under, Font(size=9, color="555555"))):
            ws.merge_cells(f"{kol}{rad}:{neste}{rad}")
            celle = ws[f"{kol}{rad}"]
            celle.value, celle.font, celle.number_format = tekst, skrift, KR_HEL
            celle.alignment = Alignment(horizontal="center", vertical="center", shrink_to_fit=True)
            for k in (kol, neste):
                ws[f"{k}{rad}"].fill = KORT
    _farger(ws, "J5:K5", "H5", "L5")

    forste, siste = steder["Konto"] + 1, steder["KontoSiste"]
    avvik = f"Beregning!$B${forste}:$B${siste}"
    tusen = "FIXED(ABS({0})/1000,0)".format
    apne, alle = f"COUNTIFS(Kommentarer!$E${kommentarer[0]}:$E${kommentarer[1]},\"Rød\"", \
                 f"Kommentarer!$G${kommentarer[0]}:$G${kommentarer[1]}"
    ws.merge_cells("D8:O8")
    ws["D8"] = (
        '=IF(kFilterFeil,"Tallene er ufullstendige: Fjern filteret på måned i arket Data, eller velg minst én verdi i hver boks.",'
        f'"Til og med "&$B$5&" er det et "&IF(kAvvik>0,"merforbruk","mindreforbruk")&" på "&{tusen("kAvvik")}&" tusen kr. '
        f'"&IF(MAX({avvik})>0,"Størst merforbruk har "&INDEX(Beregning!$A${forste}:$A${siste},MATCH(MAX({avvik}),{avvik},0))'
        f'&" ("&{tusen(f"MAX({avvik})")}&" tusen kr). ","")&"Fortsetter forbruket som før, blir årsavviket et "'
        f'&IF(kAarsavvik>0,"merforbruk","mindreforbruk")&" på "&{tusen("kAarsavvik")}&" tusen kr. Prognosen er lineær og tar ikke hensyn til sesong."'
        f'&CHAR(10)&"Røde avvik uten forklaring i arket Kommentarer: "&{apne},{alle},"")&".")')
    ws["D8"].alignment = Alignment(vertical="center", wrap_text=True, indent=1)
    ws["D8"].font = Font(size=11, color="242424")
    ws.conditional_formatting.add("D8:O8", FormulaRule(formula=["kFilterFeil"], font=Font(bold=True, color="C00000")))

    maaneder = Reference(wb_, min_col=4, min_row=5, max_row=16)
    hittil = LineChart()
    for kol, farge, stiplet in ((7, "A5ADA8", False), (9, ROD, True), (8, GRONN, False)):
        hittil.add_data(Reference(wb_, min_col=kol, min_row=4, max_row=16), titles_from_data=True)
        _linje(hittil, farge, stiplet)
    _graf(hittil, "Hittil i år og lineær prognose (tusen kr)", maaneder, True)
    ws.add_chart(hittil, "D10")
    ws.add_chart(_avviksgraf(wb_, "Største avvik per konto (tusen kr)", steder["Konto"], steder["KontoAntall"]), "J10")

    per_maaned = BarChart()
    per_maaned.type, per_maaned.gapWidth = "col", 60
    for kol, farge in ((5, "C9D1CC"), (6, GRONN)):
        per_maaned.add_data(Reference(wb_, min_col=kol, min_row=4, max_row=16), titles_from_data=True)
        per_maaned.series[-1].graphicalProperties.solidFill = farge
    _graf(per_maaned, "Budsjett og regnskap per måned (tusen kr)", maaneder, True)
    ws.add_chart(per_maaned, "D26")
    if samlet:
        siste_graf = _avviksgraf(wb_, "Avvik per enhet (tusen kr)", steder["Enhet"], steder["EnhetAntall"])
    else:
        siste_graf = _avviksgraf(wb_, "Årsavvik med tre prognosemetoder (tusen kr)", steder["Metode"], 3, False)
    ws.add_chart(siste_graf, "J26")
    _utskrift(ws)
    ws.page_setup.fitToHeight, ws.print_area = 1, "A1:P41"


def _tabell(ws: Worksheet, rad: int, vilkaar: list[str]) -> None:
    """Budsjett (C), regnskap (D), avvik (E), prosent (F), status (G), årsbudsjett (H), prognose (I) og årsavvik (J)."""
    for kol, formel in {"C": _sum("Budsjett", *vilkaar, HITTIL), "D": _sum("Regnskap", *vilkaar, HITTIL),
                        "H": _sum("Budsjett", *vilkaar)}.items():
        ws[f"{kol}{rad}"] = f"={formel}"
    _utledet(ws, rad)


def _utledet(ws: Worksheet, rad: int) -> None:
    ws[f"E{rad}"] = f"=ROUND(D{rad}-C{rad},2)"
    ws[f"F{rad}"] = f'=IF(C{rad}=0,"",E{rad}/ABS(C{rad}))'
    ws[f"G{rad}"] = f'=IF(AND(C{rad}=0,D{rad}=0),"",{_status(f"E{rad}", f"C{rad}")})'
    ws[f"I{rad}"] = f"=ROUND(D{rad}/Maaned*12,2)"
    ws[f"J{rad}"] = f"=ROUND(I{rad}-H{rad},2)"
    for kol in "CDEHIJ":
        ws[f"{kol}{rad}"].number_format = KR_TABELL
    ws[f"F{rad}"].number_format, ws[f"G{rad}"].alignment = PROSENT, Alignment(horizontal="center")


def _detaljer(ws: Worksheet, undertittel: str, strenger: list[tuple[str, str]]) -> None:
    _tittel(ws, "Detaljer per funksjon og konto", f"{undertittel} Følger måned og bokser i arket Rapport.")
    _hode(ws, 4, ["Funksjon", "Konto", "Budsjett hittil", "Regnskap hittil", "Avvik", "Avvik %", "Status", "Årsbudsjett",
                  "Årsprognose", "Forventet årsavvik"])
    rad, delsummer = 5, []
    for funksjon in sorted({f for f, _ in strenger}):
        ws[f"A{rad}"] = funksjon
        _tabell(ws, rad, [SYNLIG, f"tData[Funksjon],$A{rad}"])
        for kol in range(1, 11):
            ws.cell(rad, kol).font, ws.cell(rad, kol).fill = BOLD, KORT
        topp = rad
        delsummer.append(rad)
        for konto in sorted(k for f, k in strenger if f == funksjon):
            rad += 1
            ws[f"B{rad}"] = konto
            ws.row_dimensions[rad].outlineLevel = 1  # kan foldes sammen, som i en Power BI-matrise
            _tabell(ws, rad, [SYNLIG, f"tData[Funksjon],$A${topp}", f"tData[Konto],$B{rad}"])
        rad += 1
    ws.sheet_properties.outlinePr.summaryBelow = False
    ws[f"A{rad}"] = "Sum"
    for kol in "CDH":
        ws[f"{kol}{rad}"] = "=" + "+".join(f"{kol}{r}" for r in delsummer)
    _utledet(ws, rad)
    for kol in range(1, 11):
        ws.cell(rad, kol).font, ws.cell(rad, kol).border = BOLD, TOPP
    _farger(ws, f"G5:G{rad}", f"E5:E{rad}", f"J5:J{rad}")
    _bredder(ws, [44, 50, 20, 20, 20, 10, 10, 20, 20, 20])
    ws.freeze_panes = "C5"
    ws.print_title_rows = "4:4"
    _utskrift(ws)


def _kommentarer(ws: Worksheet, undertittel: str, felt: str, poster: list[str]) -> tuple[int, int]:
    _tittel(ws, "Kommentarer fra budsjettansvarlig",
            f"{undertittel} Fyll ut de gule feltene. Tallene følger valgt måned, men ikke boksene i Rapport.")
    _hode(ws, 4, [felt, "Budsjett hittil", "Regnskap hittil", "Avvik", "Status", "Må forklares", "Forklaring", "Tiltak",
                  "Ansvarlig", "Frist"], 1)
    for kol in "FGHIJ":
        ws[f"{kol}4"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    for rad, post in enumerate(poster, start=5):
        en = f"tData[{felt}],$A{rad}"
        ws[f"A{rad}"] = post
        ws[f"B{rad}"], ws[f"C{rad}"] = f"={_sum('Budsjett', en, HITTIL)}", f"={_sum('Regnskap', en, HITTIL)}"
        ws[f"D{rad}"] = f"=ROUND(C{rad}-B{rad},2)"
        ws[f"E{rad}"] = f"={_status(f'D{rad}', f'B{rad}')}"
        ws[f"F{rad}"] = f'=IF(E{rad}<>"Rød","Nei",IF(G{rad}="","Ja, mangler","Forklart"))'
        for kol in "BCD":
            ws[f"{kol}{rad}"].number_format = KR_TABELL
        for kol in "GHIJ":
            ws[f"{kol}{rad}"].fill, ws[f"{kol}{rad}"].alignment = INNDATA, VENSTRE
        ws[f"J{rad}"].number_format = "dd.mm.yyyy"
        for kol in "ABCDEF":
            ws[f"{kol}{rad}"].alignment = Alignment(horizontal="center" if kol == "E" else None, vertical="center",
                                                    indent=1 if kol == "F" else 0)
        ws.row_dimensions[rad].height = 32
    siste = 4 + len(poster)
    _farger(ws, f"E5:E{siste}", f"D5:D{siste}")
    ws.conditional_formatting.add(f"F5:F{siste}", FormulaRule(formula=['$F5="Ja, mangler"'], font=Font(bold=True, color="C00000")))
    _bredder(ws, [50, 20, 20, 20, 10, 15, 48, 48, 22, 14])
    ws.freeze_panes = "B5"
    _utskrift(ws)
    return 5, siste


def _forutsetninger(ws: Worksheet, undertittel: str, toleranse: dict) -> None:
    _tittel(ws, "Forutsetninger og forklaring", undertittel)
    ws["A4"], ws["B4"], ws["A4"].font, ws["B4"].font = "Toleranse for status", "Verdi", BOLD, BOLD
    for rad, navn, verdi, fmt in ((5, "Andel av budsjett", toleranse["prosent"], PROSENT), (6, "Beløp", toleranse["kroner"], KR)):
        ws[f"A{rad}"], ws[f"B{rad}"], ws[f"B{rad}"].number_format, ws[f"B{rad}"].fill = navn, verdi, fmt, INNDATA
        ws[f"B{rad}"].font = Font(color="0000FF")
    for rad, tekst in enumerate((
            "Avvik = regnskap - budsjett. Positivt avvik er merforbruk, negativt er mindreforbruk.",
            "Grønn: ikke merforbruk. Gul: merforbruk innenfor en av toleransene. Rød: over begge.",
            "Forventet årsavvik er lineært: regnskap hittil delt på antall måneder, ganget med 12.",
            "Uten juni og juli: feriepenger og ferie er holdt utenfor snittet for resten av året.",
            "Alle tall er formler mot tabellen tData i arket Data. Beløpene der gjelder én måned om gangen.",
            "Boksene i Rapport filtrerer tabellen. Hold Ctrl nede for å velge flere. Trakten med kryss fjerner filteret.",
            "Tusenskille og desimaltegn følger regionsinnstillingene i Windows."), start=9):
        ws[f"A{rad}"] = tekst
    ws["A19"], ws["A19"].font = "Måneder", BOLD
    for rad, navn in enumerate(MAANEDER, start=20):
        ws[f"A{rad}"] = navn
    _bredder(ws, [46, 20])


def _kontroll(ws: Worksheet, undertittel: str, rapport: dict, detaljrad: int, steder: dict[str, int]) -> None:
    """Avstemmer formlene mot økonomimodulen, som leser kildefilene direkte. Kildetallene er eneste faste beløp her."""
    _tittel(ws, "Kontroll", undertittel)
    m = rapport["maaned"]
    ws["A4"], ws["B4"], ws["A4"].font = "Samlet resultat", None, BOLD
    _hode(ws, 6, ["Kontroll", "Kilde", "Rapport", "Differanse", "Resultat"], 1)
    linjer = []
    for e in sorted(rapport["per_enhet"], key=lambda x: x["kode"]):
        enhet = f"{e['kode']} - {e['navn']}"
        en = f'tData[Enhet],"{enhet}"'
        for navn, kilde, formel in (("budsjett", e["budsjett"], _sum("Budsjett", en, f'tData[Måned],"<={m}"')),
                                    ("regnskap", e["regnskap"], _sum("Regnskap", en, f'tData[Måned],"<={m}"')),
                                    ("årsbudsjett", e["arsbudsjett"], _sum("Budsjett", en))):
            linjer.append((f"{enhet}: {navn} per {MAANEDER[m - 1]}", kilde, f"={formel}"))
    konto = f"Beregning!B{steder['Konto'] + 1}:B{steder['KontoSiste']}"
    linjer += [("Detaljer: avvik er likt kortet i Rapport", "=kAvvik", f"=Detaljer!E{detaljrad}"),
               ("Kontolisten dekker hele avviket", "=kAvvik", f"=SUM({konto})")]
    for rad, (navn, kilde, formel) in enumerate(linjer, start=7):
        ws[f"A{rad}"], ws[f"B{rad}"], ws[f"C{rad}"] = navn, kilde, formel
        ws[f"D{rad}"] = f"=ROUND(C{rad}-B{rad},2)"
        ws[f"E{rad}"] = f'=IF(ABS(D{rad})<=1,"OK","Avvik")'
        for kol in "BCD":
            ws[f"{kol}{rad}"].number_format = KR
    ws["B4"] = f'=IF(COUNTIF(E7:E{6 + len(linjer)},"OK")={len(linjer)},"OK","Avvik")'
    ws["B4"].font = BOLD
    _navn(ws.parent, "KontrollStatus", "Kontroll!$B$4")
    _bredder(ws, [66, 20, 20, 18, 12])


def build_workbook(data: Okonomidata, enhet: str | None = None, maaned: int | None = None) -> Workbook:
    """Rapport for én enhet, eller samlet for alle når enhet er None."""
    maaned = data.kontroller_valg(enhet, maaned)
    rapport, linjer = data.rapport(enhet, maaned), data.maanedslinjer(enhet)
    enheter = sorted({f"{r[0]} - {r[1]}" for r in linjer})
    kontoer = sorted({f"{r[4]} - {r[5]}" for r in linjer})
    strenger = sorted({(f"{r[2]} - {r[3]}", f"{r[4]} - {r[5]}") for r in linjer})
    undertittel = f"{NOTIS} Generert {datetime.now():%d.%m.%Y}."

    wb = Workbook()
    wb.loaded_theme = theme_xml.replace("4F81BD", GRONN)  # slicerne bruker temaets første aksentfarge
    wb.properties.creator, wb.properties.title = "Budsjettrapport", f"Budsjettrapport {rapport['aar']}"
    ws = wb.active
    ws.title = "Rapport"
    ark = {n: wb.create_sheet(n) for n in ("Detaljer", "Kommentarer", "Data", "Beregning", "Kontroll", "Forutsetninger")}
    _navn(wb, "Maaned", "Beregning!$B$2")
    _navn(wb, "ToleranseProsent", "Forutsetninger!$B$5")
    _navn(wb, "ToleranseKr", "Forutsetninger!$B$6")
    _data(ark["Data"], linjer, data.kontogrupper())
    steder = _beregning(ark["Beregning"], kontoer, enheter)
    ark["Beregning"]["A2"], ark["Beregning"]["B2"] = "Valgt måned som tall", "=MATCH(Rapport!$B$5,Forutsetninger!$A$20:$A$31,0)"
    kommentarer = _kommentarer(ark["Kommentarer"], undertittel, *(("Konto", kontoer) if enhet else ("Enhet", enheter)))
    _rapport(ws, ark["Beregning"], f"Budsjettrapport {rapport['aar']}: {enheter[0] if enhet else 'alle enheter'}",
             undertittel, steder, data, maaned, enhet is None, kommentarer)
    _detaljer(ark["Detaljer"], undertittel, strenger)
    _forutsetninger(ark["Forutsetninger"], undertittel, load_tiltak()["toleranse"])
    _kontroll(ark["Kontroll"], undertittel, rapport, ark["Detaljer"].max_row, steder)
    for navn, farge in (("Rapport", MORK), ("Detaljer", GRONN), ("Kommentarer", "FFC000")):
        wb[navn].sheet_properties.tabColor = farge
    wb.calculation.fullCalcOnLoad = True
    return wb


def filnavn(data: Okonomidata, enhet: str | None, maaned: int) -> str:
    navn = "samlet"
    if enhet:
        navn = next(f"{e['kode']}_{e['navn']}" for e in data.enheter() if e["kode"] == enhet)
        navn = re.sub(r"[^\w-]+", "_", navn)
    return f"budsjettrapport_{data.aar}_{maaned:02d}_{navn}.xlsx"


def ferdigstill(jobber: list[dict], mappe: Path) -> None:
    """Åpner filene i en egen, skjult Excel: legger inn slicere, regner ut, kontrollerer og lagrer."""
    jobbfil = mappe / "jobber.json"
    jobbfil.write_text(json.dumps(jobber, ensure_ascii=False), encoding="utf-8-sig")
    svar = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(FERDIGSTILL), str(jobbfil)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90 + 45 * len(jobber))
    if svar.returncode:
        raise RuntimeError(f"Excel kunne ikke ferdigstille rapportene: {(svar.stderr or svar.stdout).strip()[:600]}")


def fjern_spor(inn: Path, ut: Path) -> None:
    """Excel lagrer brukernavn og mappesti i filen. De skal ikke følge med når rapporten deles."""
    with zipfile.ZipFile(inn) as kilde, zipfile.ZipFile(ut, "w", zipfile.ZIP_DEFLATED) as maal:
        for post in kilde.infolist():
            innhold = kilde.read(post)
            if post.filename == "xl/workbook.xml":
                innhold = re.sub(rb"<mc:AlternateContent(?:(?!</mc:AlternateContent>).)*absPath.*?</mc:AlternateContent>", b"",
                                 innhold, flags=re.DOTALL)
            elif post.filename == "docProps/core.xml":
                innhold = re.sub(rb"(<cp:lastModifiedBy>).*?(</cp:lastModifiedBy>)", rb"\1Budsjettrapport\2", innhold)
            maal.writestr(post, innhold)


def lag_rapporter(data: Okonomidata, enheter: list[str | None], maaned: int, ut: Path, overskriv: bool = False,
                  bruk_excel: bool = True, ai_utkast: str | None = None) -> list[Path]:
    maal = [ut / filnavn(data, e, maaned) for e in enheter]
    finnes = [m.name for m in maal if m.exists()]
    if finnes and not overskriv:
        raise FileExistsError(f"{len(finnes)} filer finnes allerede og kan inneholde kommentarer, f.eks. {finnes[0]}. "
                              "Velg en annen mappe med --ut, eller bruk --overskriv.")
    ut.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        jobber = []
        for enhet, fil in zip(enheter, maal):
            kladd = Path(tmp) / f"kladd_{fil.name}"
            wb = build_workbook(data, enhet, maaned)
            if ai_utkast:
                legg_til_ai_ark(wb, data, enhet, maaned, ai_utkast)
            wb.save(kladd)
            bokser = ([] if enhet else ["Enhet"]) + ["Funksjon", "Kontogruppe"]
            jobber.append({"inn": str(kladd), "ut": str(Path(tmp) / fil.name), "bokser": bokser})
        if bruk_excel:
            ferdigstill(jobber, Path(tmp))
        for jobb, fil in zip(jobber, maal):  # flyttes først når alle er ferdige
            fjern_spor(Path(jobb["ut"] if bruk_excel else jobb["inn"]), fil)
    return maal


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--maaned", type=int, choices=range(1, 13), help="standard: siste avsluttede måned")
    parser.add_argument("--enhet", help="ansvar, f.eks. 90110: lag bare filen til denne enheten")
    parser.add_argument("--data", type=Path, help="mappe med Power BI-filene, f.eks. data/syntetisk/PBI")
    parser.add_argument("--ut", type=Path, default=UT_MAPPE, help=f"mappe for rapportene, standard {UT_MAPPE}")
    parser.add_argument("--overskriv", action="store_true", help="erstatt filer som finnes, også kommentarene i dem")
    parser.add_argument("--uten-excel", action="store_true", help="hopp over Excel: ingen slicere eller beregnede verdier")
    parser.add_argument("--ai-utkast", choices=ai_valg(), help="legg til arket AI-anbefalinger fra lagret utkast "
                        "(lages først med python -m src.agents.lag_utkast)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        data = Okonomidata(args.data)
        maaned = data.kontroller_valg(args.enhet, args.maaned)
        enheter = [args.enhet] if args.enhet else [None, *(e["kode"] for e in data.enheter())]
        filer = lag_rapporter(data, enheter, maaned, args.ut, args.overskriv, not args.uten_excel,
                              args.ai_utkast)
    except PermissionError:
        logger.error("Kan ikke skrive rapporten. Er filen åpen i Excel?")
        return 1
    except (DataFeil, ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        logger.error("Rapporten kunne ikke lages: %s", exc)
        return 1
    for fil in filer:
        logger.info("Skrev %s", fil)
    if args.uten_excel:
        logger.warning("Filene mangler slicere og beregnede verdier. Åpne og lagre dem i Excel før de deles.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
