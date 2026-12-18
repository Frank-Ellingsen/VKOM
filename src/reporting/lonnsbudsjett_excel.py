"""Excel-rapport for lønnsbudsjettet: sammendrag, kontroll, prognose, måneder og forutsetninger.

Tallene lagres som tall. Formatkoden '#,##0.00 "kr"' vises som «1 000,00 kr» når Windows
har norske regionsinnstillinger; Excel henter tusenskille og desimaltegn derfra.
Rapporten har ingen stillingsdata, bare summer per ansvar, funksjon og konto.
"""

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

import duckdb
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from src.database.lonnsbudsjett import kontroll, load_config, per_ansvar

logger = logging.getLogger(__name__)

KR = '#,##0.00 "kr"'
PROSENT = '0.0 %'
ANTALL = '#,##0'
AARSVERK = '#,##0.0'
HEADER_FILL = PatternFill("solid", fgColor="DDE4EE")
BOLD = Font(bold=True)
TOP = Border(top=Side(style="thin"))


def _table(ws: Worksheet, start_row: int, headers: list[str], rows: list[list],
           formats: dict[int, str], widths: list[int], total_label: str | None = None) -> int:
    """Skriver overskrift, rader og eventuelt sumlinje. Returnerer neste ledige rad."""
    for col, header in enumerate(headers, start=1):
        cell = ws.cell(start_row, col, header)
        cell.font, cell.fill = BOLD, HEADER_FILL
        cell.alignment = Alignment(horizontal="right" if col - 1 in formats else "left", wrap_text=True)
    for r, values in enumerate(rows, start=start_row + 1):
        for col, value in enumerate(values, start=1):
            cell = ws.cell(r, col, value)
            if col - 1 in formats:
                cell.number_format = formats[col - 1]
    end = start_row + len(rows)
    if rows:
        ws.auto_filter.ref = f"A{start_row}:{get_column_letter(len(headers))}{end}"
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = ws.cell(start_row + 1, 1)
    if total_label is None:
        return end + 1
    total_row = end + 1
    ws.cell(total_row, 1, total_label).font = BOLD
    for idx, fmt in formats.items():
        if fmt == KR:
            cell = ws.cell(total_row, idx + 1, round(sum(row[idx] or 0 for row in rows), 2))
            cell.number_format, cell.font = fmt, BOLD
    for col in range(1, len(headers) + 1):
        ws.cell(total_row, col).border = TOP
    return total_row + 1


def _title(ws: Worksheet, title: str, subtitle: str) -> None:
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = subtitle
    ws["A2"].font = Font(italic=True, color="555555")


def _landscape(ws: Worksheet) -> None:
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _f(value) -> float | None:
    return None if value is None else round(float(value), 2)


def build_workbook(con: duckdb.DuckDBPyConnection, aar: int, maaned: int, minste_gruppe: int,
                   terskel: float) -> Workbook:
    stamp = datetime.now().strftime("%d.%m.%Y %H:%M")
    subtitle = (f"Regnskap til og med måned {maaned}. Generert {stamp}. "
                "Utkast og beslutningsstøtte, ikke vedtatt budsjett.")
    wb = Workbook()

    # Sammendrag per ansvar
    ws = wb.active
    ws.title = "Sammendrag"
    _title(ws, f"Lønnsbudsjett {aar}: skoler og barnehager", subtitle)
    names = dict(con.execute("SELECT ansvar_id, ansvarnavn FROM DimAnsvar").fetchall())
    staff = {a: (n, v) for a, n, v in con.execute("""
        SELECT ansvar_id, COUNT(DISTINCT stilling_id), SUM(aarsverk) / 12
        FROM v_lonn_stilling_maaned WHERE aaret = ? GROUP BY 1""", [aar]).fetchall()}
    rows = []
    for line in per_ansvar(con, aar, maaned):
        n, aarsverk = staff.get(line.ansvar_id, (0, 0))
        rows.append([line.ansvar_id, names.get(line.ansvar_id, "Ukjent"), n, _f(aarsverk),
                     _f(line.beregnet_aar), _f(line.budsjett_beregnede), _f(line.budsjettavvik),
                     _f(line.budsjett_aar), _f(line.regnskap_hia), _f(line.prognose),
                     _f(line.prognose - line.budsjett_aar)])
    headers = ["Ansvar", "Navn", "Stillinger", "Årsverk",
               "Beregnet (fastlønn, pensjon, AGA)", "Budsjett samme konti", "Differanse",
               "Budsjett alle lønnskonti", "Regnskap hittil", "Prognose", "Prognoseavvik"]
    formats = {2: ANTALL, 3: AARSVERK} | {i: KR for i in range(4, 11)}
    next_row = _table(ws, 4, headers, rows, formats, [9, 30, 11, 10] + [19] * 7, "Sum")
    notes = [
        "Positiv differanse og positivt prognoseavvik betyr merforbruk.",
        "Lønnskonti: KOSTRA-art 010-099 og 710 (refusjon sykelønn).",
        "Prognose: regnskap hittil + beregnet resten av året for fastlønn, pensjon og AGA; "
        "lineær framskriving for vikar, overtid og refusjoner.",
        "Fordeling av rammen mellom skolene skjer etter kommunedirektørens fullmakt i budsjettvedtaket.",
    ]
    for offset, note in enumerate(notes, start=1):
        ws.cell(next_row + offset, 1, note).font = Font(color="555555")
    _landscape(ws)

    # Kontroll
    ws = wb.create_sheet("Kontroll")
    _title(ws, "Kontroll: regnskap mot beregnet hittil i år",
           f"Avvik over {terskel:g} % per ansvar og konto. Store avvik tyder på manglende "
           "stillinger, feil lønn i stillingsfilen eller kontering på annet ansvar.")
    funn = kontroll(con, aar, maaned, terskel)
    rows = [[f.ansvar_id, f.konto_id, _f(f.regnskap_hia), _f(f.beregnet_hia),
             None if f.avvik_prosent is None else f.avvik_prosent / 100] for f in funn]
    next_row = _table(ws, 4, ["Ansvar", "Konto", "Regnskap hittil", "Beregnet hittil", "Avvik"],
                      rows, {2: KR, 3: KR, 4: PROSENT}, [9, 10, 19, 19, 10])
    if not funn:
        ws.cell(next_row, 1, f"Ingen avvik over {terskel:g} %.").font = BOLD

    # Prognose per kontostreng
    ws = wb.create_sheet("Prognose")
    _title(ws, f"Prognose {aar} per ansvar, funksjon og konto", subtitle)
    rows = []
    for r in con.execute("""
        WITH antall AS (
            SELECT ansvar_id, funksjon_id, COUNT(DISTINCT stilling_id) AS n
            FROM v_lonn_stilling_maaned WHERE aaret = $1 GROUP BY ALL
        )
        SELECT p.ansvar_id, p.funksjon_id, f.funksjonsnavn, p.konto_id, k.kontonavn, p.metode,
               a.n, p.budsjett_aar, p.beregnet_aar, p.regnskap_hia, p.beregnet_rest, p.prognose,
               p.prognose - p.budsjett_aar
        FROM lonnsprognose($1, $2) AS p
        LEFT JOIN antall AS a USING (ansvar_id, funksjon_id)
        LEFT JOIN DimFunksjon AS f USING (funksjon_id)
        LEFT JOIN DimKonto AS k USING (konto_id)
        ORDER BY p.ansvar_id, p.funksjon_id, p.konto_id""", [aar, maaned]).fetchall():
        n = r[6]
        # Små grupper merkes, men slås ikke sammen (rådgivers valg): rapporten skal stemme
        # mot Framsikt og regnskap. Deling videre skal gå via lonnsbudsjett_delbar.
        note = f"Under {minste_gruppe} stillinger: ikke del videre" if n and n < minste_gruppe else None
        rows.append([*r[:6], n, *(_f(v) for v in r[7:]), note])
    headers = ["Ansvar", "Funksjon", "Funksjonsnavn", "Konto", "Kontonavn", "Metode", "Stillinger",
               "Budsjett år", "Beregnet år", "Regnskap hittil", "Beregnet resten", "Prognose",
               "Prognoseavvik", "Merknad"]
    formats = {6: ANTALL} | {i: KR for i in range(7, 13)}
    _table(ws, 4, headers, rows, formats, [9, 9, 22, 9, 26, 10, 10] + [18] * 6 + [34], "Sum")
    _landscape(ws)

    # Måneder
    ws = wb.create_sheet("Måned")
    _title(ws, f"Beregnet, budsjett og regnskap per måned {aar}", "Lønnskonti for ansvar med stillinger.")
    rows = [[*r[:5], *(_f(v) for v in r[5:])] for r in con.execute("""
        SELECT maaned, ansvar_id, funksjon_id, konto_id, k.kontonavn, beregnet, budsjett, regnskap
        FROM v_lonn_avvik_maaned LEFT JOIN DimKonto AS k USING (konto_id)
        WHERE aaret = ? ORDER BY ALL""", [aar]).fetchall()]
    _table(ws, 4, ["Måned", "Ansvar", "Funksjon", "Konto", "Kontonavn", "Beregnet", "Budsjett", "Regnskap"],
           rows, {5: KR, 6: KR, 7: KR}, [8, 9, 9, 9, 26, 18, 18, 18], "Sum")

    # Forutsetninger
    ws = wb.create_sheet("Forutsetninger")
    _title(ws, "Forutsetninger", subtitle)
    p = con.execute("""
        SELECT lonnsvekst_prosent, lonnsvekst_fra_maaned, feriepenger_prosent, aga_prosent,
               pensjon_klp_prosent, pensjon_spk_prosent, konto_lonn, konto_pensjon, konto_aga
        FROM LonnParameter WHERE aaret = ?""", [aar]).fetchone()
    rows = [
        ["Lønnsvekst", float(p[0]) / 100, f"fra måned {p[1]}"],
        ["Feriepenger", float(p[2]) / 100, "avsatt månedlig på lønnskonto"],
        ["Arbeidsgiveravgift", float(p[3]) / 100, "av lønn, feriepenger og pensjon"],
        ["Pensjon KLP", float(p[4]) / 100, "av grunnlønn"],
        ["Pensjon SPK", float(p[5]) / 100, "av grunnlønn"],
        ["Konto lønn / pensjon / AGA", None, f"{p[6]} / {p[7]} / {p[8]}"],
        ["Kontrollterskel", terskel / 100, "regnskap mot beregnet hittil i år"],
    ]
    next_row = _table(ws, 4, ["Parameter", "Verdi", "Merknad"], rows, {1: '0.00 %'}, [28, 10, 45])
    ws.auto_filter.ref = None
    assumptions = [
        "Årslønn gjelder 100 % stilling per 1. januar, før årets lønnsoppgjør.",
        "Lønnsveksten legges også på opprykk. Opprykk gjelder fra måneden opprykksdatoen ligger i.",
        "Lønnsprosent tar hensyn til trekk for skoleårsfølgende ansatte (SFS 2201 pkt. 3.5).",
        "Vakante stillinger er med i beregningen.",
        "Kilde: stillinger fra lønnssystemet, budsjett fra Framsikt (gjeldende versjon), regnskap fra Xledger.",
    ]
    ws.cell(next_row + 1, 1, "Antakelser").font = BOLD
    for offset, text in enumerate(assumptions, start=2):
        ws.cell(next_row + offset, 1, text)
    return wb


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--aar", type=int, required=True)
    parser.add_argument("--maaned", type=int, choices=range(1, 13), required=True,
                        help="siste måned med regnskap")
    parser.add_argument("--db-path", type=Path, default=Path("data/duckdb/vennesla_okonomi.duckdb"))
    parser.add_argument("--ut", type=Path, help="standard: data/lonnsbudsjett/lonnsbudsjett_<år>_<måned>.xlsx")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    out = args.ut or Path(f"data/lonnsbudsjett/lonnsbudsjett_{args.aar}_{args.maaned:02d}.xlsx")
    try:
        cfg = load_config()
        with duckdb.connect(str(args.db_path), read_only=True) as con:
            if not con.execute("SELECT COUNT(*) FROM LonnParameter WHERE aaret = ?", [args.aar]).fetchone()[0]:
                logger.error("Ingen lønnsparametre for %d. Bygg databasen med lonn_*.csv først.", args.aar)
                return 1
            wb = build_workbook(con, args.aar, args.maaned, int(cfg["minste_gruppe"]),
                                float(cfg["kontroll_terskel_prosent"]))
        out.parent.mkdir(parents=True, exist_ok=True)
        wb.save(out)
    except PermissionError:
        logger.error("Kan ikke skrive %s. Er filen åpen i Excel?", out)
        return 1
    except (duckdb.Error, OSError, KeyError) as exc:
        logger.error("Rapporten kunne ikke lages: %s", exc)
        return 1
    logger.info("Skrev %s", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
