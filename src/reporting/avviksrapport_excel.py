"""Månedlig avviksrapport per enhet i Excel, med levende formler.

Bruker samme datagrunnlag og regler som økonomimodulen og Power BI: avvik = regnskap - budsjett, og positivt
avvik er merforbruk. Måned og enhet velges i arket, og alle tall regnes ut fra arket «Data». Arket «Kontroll»
avstemmer formlene mot tallene i økonomimodulen.

openpyxl lagrer formler uten beregnede verdier. Åpne og lagre filen én gang i Excel før den sendes videre,
ellers viser forhåndsvisning og beskyttet visning tomme felter.
"""

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.pagebreak import Break
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

from src.okonomi.config import load_tiltak
from src.okonomi.rapport import FERIEMAANEDER, DataFeil, Okonomidata

logger = logging.getLogger(__name__)

KR = '#,##0.00 "kr"'
KR_TABELL = f'{KR};-{KR};"-"'  # null vises som strek
PROSENT = "0.0 %"
ALLE = "Alle enheter"
MAANEDER = ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
            "november", "desember"]
NOTIS = "Demonstrasjonstall. Beslutningsstøtte. Positivt avvik = merforbruk."

BOLD = Font(bold=True)
GRAA = Font(color="555555")
HEADER = PatternFill("solid", fgColor="1F4D3A")
KORT = PatternFill("solid", fgColor="E8F0EB")
INNDATA = PatternFill("solid", fgColor="FFF2CC")
TOPP = Border(top=Side(style="thin"))
VENSTRE = Alignment(horizontal="left", vertical="top", wrap_text=True)

TALLKOLONNER = ["Budsjett hittil", "Regnskap hittil", "Avvik", "Avvik %", "Status", "Årsbudsjett", "Årsprognose",
                "Forventet årsavvik"]
TALLFORMAT = [KR_TABELL, KR_TABELL, KR_TABELL, PROSENT, None, KR_TABELL, KR_TABELL, KR_TABELL]


def _tittel(ws: Worksheet, tittel: str, undertittel: str) -> None:
    ws["A1"], ws["A2"] = tittel, undertittel
    ws["A1"].font, ws["A2"].font = Font(bold=True, size=16, color="1F4D3A"), Font(italic=True, color="555555")
    ws.sheet_view.showGridLines = False


def _hode(ws: Worksheet, rad: int, navn: list[str], tekstkolonner: int = 2) -> None:
    for kol, verdi in enumerate(navn, start=1):
        celle = ws.cell(rad, kol, verdi)
        celle.font, celle.fill = Font(bold=True, color="FFFFFF"), HEADER
        celle.alignment = Alignment(horizontal="left" if kol <= tekstkolonner else "right", vertical="center",
                                    wrap_text=True)


def _bredder(ws: Worksheet, bredder: list[float]) -> None:
    for kol, bredde in enumerate(bredder, start=1):
        ws.column_dimensions[get_column_letter(kol)].width = bredde


def _utskrift(ws: Worksheet) -> None:
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.page_margins.top = ws.page_margins.bottom = 0.5


def _status(avvik: str, budsjett: str) -> str:
    return (f'IF({avvik}<=0,"Grønn",IF(OR({avvik}<=ToleranseKr,{avvik}<=ToleranseProsent*ABS({budsjett})),'
            '"Gul","Rød"))')


def _avledet(ws: Worksheet, rad: int) -> None:
    """Avvik, prosent, status og prognose ut fra budsjett (C), regnskap (D) og årsbudsjett (H)."""
    ws[f"E{rad}"] = f"=ROUND(D{rad}-C{rad},2)"
    ws[f"F{rad}"] = f'=IF(C{rad}=0,"",E{rad}/ABS(C{rad}))'
    ws[f"G{rad}"] = f'=IF(AND(C{rad}=0,D{rad}=0),"",{_status(f"E{rad}", f"C{rad}")})'
    ws[f"I{rad}"] = f"=ROUND(D{rad}/Maaned*12,2)"
    ws[f"J{rad}"] = f"=ROUND(I{rad}-H{rad},2)"
    for kol, fmt in enumerate(TALLFORMAT, start=3):
        if fmt:
            ws.cell(rad, kol).number_format = fmt
    ws[f"G{rad}"].alignment = Alignment(horizontal="center")


def _sumrad(ws: Worksheet, rad: int, forste: int) -> None:
    ws[f"A{rad}"] = "Sum"
    for kol in "CDH":
        ws[f"{kol}{rad}"] = f"=SUM({kol}{forste}:{kol}{rad - 1})"
    _avledet(ws, rad)
    for kol in range(1, 11):
        ws.cell(rad, kol).font, ws.cell(rad, kol).border = BOLD, TOPP


def _farger(ws: Worksheet, status: str, *avvik: str) -> None:
    for tekst, fyll, skrift in (("Rød", "C62828", "FFFFFF"), ("Gul", "FBC02D", "242424"), ("Grønn", "2E7D32", "FFFFFF")):
        ws.conditional_formatting.add(status, CellIsRule(operator="equal", formula=[f'"{tekst}"'], font=Font(color=skrift),
                                                         fill=PatternFill("solid", bgColor=fyll)))
    for omraade in avvik:
        start = omraade.split(":")[0]
        for test, farge in ((">", "C00000"), ("<", "2E7D32")):
            ws.conditional_formatting.add(
                omraade, FormulaRule(formula=[f"AND(ISNUMBER({start}),{start}{test}0)"], font=Font(color=farge)))


def _kort(ws: Worksheet, rad: int, kort: list[tuple[str, str, str]]) -> None:
    """Nøkkeltall i kolonne C, D, E, H og J, over tallkolonnene de hører til."""
    for kol, (navn, formel, fmt) in zip("CDEHJ", kort):
        topp, verdi = ws[f"{kol}{rad}"], ws[f"{kol}{rad + 1}"]
        topp.value, verdi.value, verdi.number_format = navn, formel, fmt
        topp.font, verdi.font = GRAA, Font(bold=True, size=13)
        topp.fill = verdi.fill = KORT
        topp.alignment = Alignment(horizontal="right", wrap_text=True)
        verdi.alignment = Alignment(horizontal="right")
    ws.row_dimensions[rad].height, ws.row_dimensions[rad + 1].height = 32, 24


def _stolper(ws: Worksheet, anker: str, tittel: str, kategorier: Reference, serier: list[tuple[Reference, str]],
             liggende: bool, bredde: float, hoyde: float) -> None:
    graf = BarChart()
    graf.type, graf.title, graf.roundedCorners = "bar" if liggende else "col", tittel, False
    graf.title.overlay = False
    for data, farge in serier:
        graf.add_data(data, titles_from_data=True)
        serie = graf.series[-1]
        serie.graphicalProperties.solidFill, serie.invertIfNegative = farge, False
    graf.set_categories(kategorier)
    graf.x_axis.delete = graf.y_axis.delete = False
    graf.y_axis.number_format, graf.y_axis.numFmt.sourceLinked = "#,##0", False
    graf.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill="D9DEDB"))
    graf.x_axis.tickLblPos = "low"
    graf.gapWidth = 60
    if liggende:
        graf.x_axis.scaling.orientation, graf.y_axis.crosses = "maxMin", "max"
    if len(serier) > 1:
        graf.legend.position, graf.legend.overlay = "b", False
    else:
        graf.legend = None
    graf.width, graf.height = bredde, hoyde
    ws.add_chart(graf, anker)


def _oppsummering(rad: int, konto_forste: int | None = None, konto_siste: int | None = None) -> str:
    """Tekst som følger valgene. FIXED bruker skilletegnene i brukerens Excel, i motsetning til TEXT."""
    def tusen(celle: str) -> str:
        return f"FIXED(ABS({celle})/1000,0)"

    tekst = (f'="Til og med "&INDEX(Forutsetninger!$A$20:$A$31,Maaned)&" er regnskapet "&{tusen(f"D{rad}")}'
             f'&" tusen kr mot et budsjett på "&{tusen(f"C{rad}")}&" tusen kr. Det er et "'
             f'&IF(E{rad}>0,"merforbruk","mindreforbruk")&" på "&{tusen(f"E{rad}")}&" tusen kr. Fortsetter forbruket '
             f'som nå, blir årsavviket et "&IF(J{rad}>0,"merforbruk","mindreforbruk")&" på "&{tusen(f"J{rad}")}&" tusen kr."')
    if konto_forste:
        avvik = f"E{konto_forste}:E{konto_siste}"
        tekst += (f'&IF(MAX({avvik})>0," Størst merforbruk: "&INDEX(B{konto_forste}:B{konto_siste},'
                  f'MATCH(MAX({avvik}),{avvik},0))&" ("&FIXED(MAX({avvik})/1000,0)&" tusen kr).","")')
    return tekst


def build_workbook(data: Okonomidata, maaned: int | None = None, enhet: str | None = None) -> Workbook:
    maaned = data.kontroller_valg(enhet, maaned)
    rapport = data.rapport(enhet, maaned)
    linjer = data.maanedslinjer(enhet)
    toleranse = load_tiltak()["toleranse"]
    enheter, kontoer, funksjoner = rapport["per_enhet"], rapport["per_konto"], rapport["per_funksjon"]
    undertittel = f"{NOTIS} Generert {datetime.now():%d.%m.%Y}."

    wb = Workbook()
    ws, we = wb.active, wb.create_sheet("Enhet")
    wd, wk, wf = wb.create_sheet("Data"), wb.create_sheet("Kontroll"), wb.create_sheet("Forutsetninger")
    ws.title = "Sammendrag"
    for navn, ref in {"Maaned": "Sammendrag!$C$4", "ValgtEnhet": "Enhet!$C$4", "EnhetFilter": "Enhet!$C$5",
                      "ToleranseProsent": "Forutsetninger!$B$5", "ToleranseKr": "Forutsetninger!$B$6"}.items():
        wb.defined_names[navn] = DefinedName(navn, attr_text=ref)

    # Data: én rad per kontostreng og måned. Beløpene gjelder måneden alene, så de kan summeres i en pivottabell.
    hoder = ["Ansvar", "Enhet", "Funksjon", "Funksjonsnavn", "Konto", "Kontonavn", "Måned", "Budsjett", "Regnskap", "Avvik"]
    wd.append(hoder)
    for rad, linje in enumerate(linjer, start=2):
        wd.append([*linje, f'=IF(I{rad}="","",I{rad}-H{rad})'])
        for kol in (8, 9, 10):
            wd.cell(rad, kol).number_format = KR
    siste = len(linjer) + 1
    tabell = Table(displayName="Avviksdata", ref=f"A1:J{siste}")
    tabell.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=True)
    wd.add_table(tabell)
    wd.freeze_panes = "A2"
    _bredder(wd, [10, 30, 10, 38, 10, 44, 9, 19, 19, 19])

    def sumif(kol: str, *vilkaar: str) -> str:
        return f"SUMIFS(Data!${kol}$2:${kol}${siste}," + ",".join(vilkaar) + ")"

    def vilkaar(kol: str, verdi: str) -> str:
        return f"Data!${kol}$2:${kol}${siste},{verdi}"

    hittil = vilkaar("G", '"<="&Maaned')

    # Sammendrag
    _tittel(ws, f"Avviksrapport {rapport['aar']} per enhet", undertittel)
    ws["A4"], ws["C4"] = "Regnskap til og med måned (velg)", maaned
    ws["A4"].font, ws["C4"].font, ws["C4"].fill = BOLD, Font(bold=True, color="0000FF"), INNDATA
    ws["C4"].alignment = Alignment(horizontal="center")
    valg = DataValidation(type="list", formula1='"' + ",".join(map(str, range(1, data.siste_maaned + 1))) + '"',
                          allow_blank=False, showErrorMessage=True, errorTitle="Ugyldig måned",
                          error=f"Velg en måned fra 1 til {data.siste_maaned}.")
    ws.add_data_validation(valg)
    valg.add("C4")
    forste, sum_rad = 11, 11 + len(enheter)
    _kort(ws, 6, [("Budsjett hittil", f"=C{sum_rad}", KR), ("Regnskap hittil", f"=D{sum_rad}", KR),
                  ("Avvik hittil", f"=E{sum_rad}", KR), ("Årsbudsjett", f"=H{sum_rad}", KR),
                  ("Forventet årsavvik", f"=J{sum_rad}", KR)])
    ws.merge_cells("A8:J8")
    ws["A8"], ws["A8"].alignment = _oppsummering(sum_rad), VENSTRE
    ws.row_dimensions[8].height = 34
    _hode(ws, 10, ["Ansvar", "Enhet", *TALLKOLONNER, "Forklaring fra enhetsleder", "Tiltak og frist"])
    for kol in "KL":
        ws[f"{kol}10"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    for rad, e in enumerate(enheter, start=forste):
        ansvar = vilkaar("A", f"$A{rad}")
        ws[f"A{rad}"], ws[f"B{rad}"] = e["kode"], e["navn"]
        ws[f"C{rad}"], ws[f"D{rad}"] = f"={sumif('H', ansvar, hittil)}", f"={sumif('I', ansvar, hittil)}"
        ws[f"H{rad}"] = f"={sumif('H', ansvar)}"
        _avledet(ws, rad)
        for kol in "KL":
            ws[f"{kol}{rad}"].fill, ws[f"{kol}{rad}"].alignment = INNDATA, VENSTRE
    _sumrad(ws, sum_rad, forste)
    _farger(ws, f"G{forste}:G{sum_rad}", f"E{forste}:E{sum_rad}", f"J{forste}:J{sum_rad}", "E7", "J7")
    ws[f"A{sum_rad + 2}"] = "Gule felter fylles ut. Alt annet regnes ut fra arket «Data»."
    ws[f"A{sum_rad + 3}"] = '="Avstemming mot økonomimodulen: "&Kontroll!$F$4'
    for rad in (sum_rad + 2, sum_rad + 3):
        ws[f"A{rad}"].font = GRAA
    _stolper(ws, f"A{sum_rad + 5}", "Avvik hittil i år per enhet (kr)", Reference(ws, min_col=2, min_row=forste, max_row=sum_rad - 1),
             [(Reference(ws, min_col=5, min_row=10, max_row=sum_rad - 1), "B5472F")], True, 30, 10)
    _bredder(ws, [10, 34, 20, 20, 20, 10, 10, 20, 20, 20, 44, 34])
    ws.freeze_panes = "C11"
    _utskrift(ws)

    # Enhet
    _tittel(we, f"Enhetsrapport {rapport['aar']}", undertittel)
    we["A4"], we["C4"] = "Velg enhet", f"{enheter[0]['kode']} - {enheter[0]['navn']}"
    we.merge_cells("C4:E4")
    we["A4"].font, we["C4"].font, we["C4"].fill = BOLD, Font(bold=True, color="0000FF"), INNDATA
    we["A5"], we["C5"] = "Filter i formlene (* = alle)", f'=IF(ValgtEnhet="{ALLE}","*",LEFT(ValgtEnhet,5))'
    we["A5"].font = we["C5"].font = GRAA
    liste = ([] if enhet else [ALLE]) + sorted(f"{e['kode']} - {e['navn']}" for e in enheter)
    valgt = vilkaar("A", "EnhetFilter")

    konto_forste, konto_sum = 12, 12 + len(kontoer)
    funksjon_forste = konto_sum + 4
    funksjon_sum = funksjon_forste + len(funksjoner)
    _kort(we, 7, [("Budsjett hittil", f"=C{konto_sum}", KR), ("Regnskap hittil", f"=D{konto_sum}", KR),
                  ("Avvik hittil", f"=E{konto_sum}", KR), ("Årsbudsjett", f"=H{konto_sum}", KR),
                  ("Forventet årsavvik", f"=J{konto_sum}", KR)])
    we.merge_cells("A9:J9")
    we["A9"], we["A9"].alignment = _oppsummering(konto_sum, konto_forste, konto_sum - 1), VENSTRE
    we.row_dimensions[9].height = 50
    for hode, start, slutt, kol, navn, poster in ((11, konto_forste, konto_sum, "E", "Konto", kontoer),
                                                 (funksjon_forste - 1, funksjon_forste, funksjon_sum, "C", "Funksjon", funksjoner)):
        _hode(we, hode, [navn, "Navn", *TALLKOLONNER])
        for rad, post in enumerate(sorted(poster, key=lambda p: p["kode"]), start=start):
            kode = vilkaar(kol, f"$A{rad}")
            we[f"A{rad}"], we[f"B{rad}"] = post["kode"], post["navn"]
            we[f"B{rad}"].alignment = VENSTRE
            we[f"C{rad}"], we[f"D{rad}"] = f"={sumif('H', valgt, kode, hittil)}", f"={sumif('I', valgt, kode, hittil)}"
            we[f"H{rad}"] = f"={sumif('H', valgt, kode)}"
            _avledet(we, rad)
        _sumrad(we, slutt, start)
        _farger(we, f"G{start}:G{slutt}", f"E{start}:E{slutt}", f"J{start}:J{slutt}")
    _farger(we, "G8", "E8", "J8")

    # Tre prognosemetoder, som i økonomimodulen og Power BI
    metode = funksjon_sum + 3
    _hode(we, metode, ["Prognosemetode", "", "Årsprognose", "Årsavvik"])
    we.merge_cells(f"A{metode}:B{metode}")
    ferie = "+".join(f"{sumif('I', valgt, vilkaar('G', str(m)), hittil)}" for m in FERIEMAANEDER)
    normale = "Maaned" + "".join(f"-(Maaned>={m})" for m in FERIEMAANEDER)
    d, c, h = f"$D${konto_sum}", f"$C${konto_sum}", f"$H${konto_sum}"
    for rad, (navn, formel) in enumerate([
            ("Resten av året på budsjett", f"={d}+{h}-{c}"),
            ("Lineær framskriving", f"={d}/Maaned*12"),
            ("Normalmåneder uten juni og juli", f"={d}+({d}-({ferie}))/({normale})*(12-Maaned)")], start=metode + 1):
        we[f"A{rad}"], we[f"C{rad}"], we[f"D{rad}"] = navn, formel, f"=ROUND(C{rad}-{h},2)"
        we[f"C{rad}"].number_format = we[f"D{rad}"].number_format = KR
    behov = metode + 4
    we[f"A{behov}"] = "Nødvendig innsparing per måned ut året (lineært)"
    we[f"D{behov}"] = f"=IF(Maaned=12,0,MAX(0,J{konto_sum})/(12-Maaned))"
    we[f"A{behov}"].font = we[f"D{behov}"].font = BOLD
    we[f"D{behov}"].number_format = KR
    _farger(we, f"G{metode}", f"D{metode + 1}:D{metode + 3}")

    oversikt = f"Sammendrag!$A${forste}:$A${sum_rad - 1}"
    for rad, (navn, kol) in enumerate([("Forklaring fra enhetsleder", "K"), ("Tiltak og frist", "L")], start=metode):
        we[f"F{rad}"] = navn
        we[f"F{rad}"].font, we[f"F{rad}"].alignment = BOLD, VENSTRE
        we.merge_cells(f"F{rad}:G{rad}")
        we.row_dimensions[rad].height = 32
        felt = f"INDEX(Sammendrag!${kol}${forste}:${kol}${sum_rad - 1},MATCH(EnhetFilter,{oversikt},0))"
        we[f"H{rad}"] = f'=IF(EnhetFilter="*","Se Sammendrag",IF({felt}="","Ikke fylt ut i Sammendrag",{felt}))'
        we.merge_cells(f"H{rad}:J{rad}")
        we[f"H{rad}"].alignment = VENSTRE

    # Måneder: grunnlag for grafen
    mnd = behov + 3
    we.row_breaks.append(Break(id=mnd - 1))
    _hode(we, mnd, ["Måned", "", "Budsjett", "Regnskap", "Avvik"])
    for m, navn in enumerate(MAANEDER, start=1):
        rad, en = mnd + m, vilkaar("G", str(m))
        we[f"A{rad}"] = navn
        we[f"C{rad}"] = f"={sumif('H', valgt, en)}"
        we[f"D{rad}"] = f'=IF({m}>Maaned,"",{sumif("I", valgt, en)})'
        we[f"E{rad}"] = f'=IF(D{rad}="","",ROUND(D{rad}-C{rad},2))'
        for kol in "CDE":
            we[f"{kol}{rad}"].number_format = KR
    _farger(we, f"G{mnd}", f"E{mnd + 1}:E{mnd + 12}")
    _stolper(we, f"F{mnd + 1}", "Budsjett og regnskap per måned (kr)", Reference(we, min_col=1, min_row=mnd + 1, max_row=mnd + 12),
             [(Reference(we, min_col=3, min_row=mnd, max_row=mnd + 12), "A9B8B0"),
              (Reference(we, min_col=4, min_row=mnd, max_row=mnd + 12), "1F4D3A")], False, 16, 7.5)
    _stolper(we, f"A{mnd + 18}", "Avvik hittil i år per konto (kr)", Reference(we, min_col=2, min_row=konto_forste, max_row=konto_sum - 1),
             [(Reference(we, min_col=5, min_row=11, max_row=konto_sum - 1), "B5472F")], True, 30, 7.5)
    _bredder(we, [12, 42, 20, 20, 20, 10, 10, 20, 20, 20])
    _utskrift(we)

    # Kontroll: faste tall fra økonomimodulen mot formler over arket Data
    _tittel(wk, "Kontroll mot økonomimodulen", f"Kildetallene gjelder til og med måned {maaned} og endres ikke når du velger ny måned.")
    wk["A4"], wk["A4"].font = "Samlet resultat", BOLD
    _hode(wk, 6, ["Ansvar", "Enhet", "Kilde", "Fra kilden", "Fra arket Data", "Differanse"], 3)
    rad = 7
    for e in enheter:
        for navn, felt, kol, periode in (("Regnskap hittil", "regnskap", "I", True), ("Budsjett hittil", "budsjett", "H", True),
                                         ("Årsbudsjett", "arsbudsjett", "H", False)):
            krav = [vilkaar("A", f"$A{rad}")] + ([vilkaar("G", f'"<={maaned}"')] if periode else [])
            wk[f"A{rad}"], wk[f"B{rad}"], wk[f"C{rad}"], wk[f"D{rad}"] = e["kode"], e["navn"], navn, e[felt]
            wk[f"E{rad}"], wk[f"F{rad}"] = f"={sumif(kol, *krav)}", f"=ROUND(E{rad}-D{rad},2)"
            for k in "DEF":
                wk[f"{k}{rad}"].number_format = KR
            rad += 1
    wk["F4"] = f'=IF(SUMPRODUCT(ABS(F7:F{rad - 1}))=0,"OK","AVVIK - sjekk arket Kontroll")'
    wk["F4"].font, wk["F4"].alignment = BOLD, Alignment(horizontal="right")
    _bredder(wk, [10, 34, 20, 20, 20, 20])
    wk.freeze_panes = "A7"

    # Forutsetninger
    _tittel(wf, "Forutsetninger", undertittel)
    _hode(wf, 4, ["Parameter", "Verdi", "Kilde"], 1)
    for rad, (navn, verdi, fmt) in enumerate([("Toleranse for gul status, andel av budsjett", toleranse["prosent"], PROSENT),
                                              ("Toleranse for gul status, beløp", toleranse["kroner"], KR)], start=5):
        wf[f"A{rad}"], wf[f"B{rad}"], wf[f"C{rad}"] = navn, verdi, "config/tiltak.yaml. Kan endres her."
        wf[f"B{rad}"].number_format, wf[f"B{rad}"].font, wf[f"B{rad}"].fill = fmt, Font(color="0000FF"), INNDATA
    wf["C4"].alignment = Alignment(horizontal="left")
    for rad, tekst in enumerate([
            "Avvik = regnskap - budsjett. Positivt avvik er merforbruk, negativt er mindreforbruk.",
            "Grønn: ikke merforbruk. Gul: merforbruk innenfor en av toleransene. Rød: over begge.",
            "Årsprognosen er lineær: regnskap hittil delt på antall måneder, ganget med 12. Den tar ikke hensyn til sesong.",
            "Normalmåneder: juni (feriepenger) og juli (ferie) er holdt utenfor snittet for resten av året.",
            "Arket Data har beløp per måned, ikke akkumulert, og kan brukes direkte i en pivottabell.",
            "Forklaringer og tiltak skrives i Sammendrag, én rad per enhet.",
            "Tusenskille og desimaltegn følger regionsinnstillingene i Windows.",
            "Åpne og lagre filen én gang i Excel før den sendes videre. Da er tallene synlige i forhåndsvisning."], start=9):
        wf[f"A{rad}"] = tekst
    wf["A19"], wf["B19"], wf["A19"].font, wf["B19"].font = "Måneder", "Enhetsliste", BOLD, BOLD
    for rad, navn in enumerate(MAANEDER, start=20):
        wf[f"A{rad}"] = navn
    for rad, navn in enumerate(liste, start=20):
        wf[f"B{rad}"] = navn
    enhetsvalg = DataValidation(type="list", formula1=f"Forutsetninger!$B$20:$B${19 + len(liste)}", allow_blank=False,
                                showErrorMessage=True, errorTitle="Ukjent enhet", error="Velg en enhet fra listen.")
    we.add_data_validation(enhetsvalg)
    enhetsvalg.add("C4")
    _bredder(wf, [46, 36, 40])
    wb.calculation.fullCalcOnLoad = True
    return wb


def main() -> int:
    from src.reporting.ai_ark import ai_valg, legg_til_ai_ark  # ai_ark henter stilene herfra

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--maaned", type=int, choices=range(1, 13), help="standard: siste avsluttede måned")
    parser.add_argument("--enhet", help="ansvar, f.eks. 20610: lag en fil som bare inneholder denne enheten")
    parser.add_argument("--ut", type=Path, help="standard: data/avviksrapport/avviksrapport_<år>_<måned>[_<enhet>].xlsx")
    parser.add_argument("--ai-utkast", choices=ai_valg(), help="legg til arket AI-anbefalinger fra lagret utkast "
                        "(lages først med python -m src.agents.lag_utkast)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        data = Okonomidata()
        maaned = data.kontroller_valg(args.enhet, args.maaned)
        del_enhet = f"_{args.enhet}" if args.enhet else ""
        ut = args.ut or Path(f"data/avviksrapport/avviksrapport_{data.aar}_{maaned:02d}{del_enhet}.xlsx")
        wb = build_workbook(data, maaned, args.enhet)
        if args.ai_utkast:
            legg_til_ai_ark(wb, data, args.enhet, maaned, args.ai_utkast)
        ut.parent.mkdir(parents=True, exist_ok=True)
        wb.save(ut)
    except PermissionError:
        logger.error("Kan ikke skrive rapporten. Er filen åpen i Excel?")
        return 1
    except (DataFeil, ValueError, OSError) as exc:
        logger.error("Rapporten kunne ikke lages: %s", exc)
        return 1
    logger.info("Skrev %s", ut)
    return 0


if __name__ == "__main__":
    sys.exit(main())
