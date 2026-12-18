from pathlib import Path

import duckdb
import pytest
from openpyxl import load_workbook

from src.database.generate_synthetic import generate
from src.database.ingest import ingest_directory
from src.database.init_duckdb import apply_schema
from src.database.lonnsbudsjett import per_ansvar
from src.reporting.lonnsbudsjett_excel import KR, build_workbook


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    raw = tmp_path_factory.mktemp("raw")
    generate(2026, raw)
    with duckdb.connect() as connection:
        apply_schema(connection)
        ingest_directory(connection, raw)
        yield connection


@pytest.fixture(scope="module")
def wb(con, tmp_path_factory):
    path = tmp_path_factory.mktemp("ut") / "rapport.xlsx"
    build_workbook(con, 2026, 8, 5, 5.0).save(path)
    return load_workbook(path)


def table(ws, header_row: int = 4) -> tuple[list[str], list[list]]:
    rows = list(ws.iter_rows(min_row=header_row, values_only=True))
    return list(rows[0]), [list(r) for r in rows[1:]]


def test_sheets(wb):
    assert wb.sheetnames == ["Sammendrag", "Kontroll", "Prognose", "Måned", "Forutsetninger"]


def test_summary_matches_command_and_stays_numeric(con, wb):
    ws = wb["Sammendrag"]
    headers, rows = table(ws)
    lines = per_ansvar(con, 2026, 8)
    for line, row in zip(lines, rows):
        assert row[0] == line.ansvar_id
        assert row[4] == pytest.approx(float(line.beregnet_aar))
        assert row[10] == pytest.approx(float(line.prognose - line.budsjett_aar))
    total = rows[len(lines)]
    assert total[0] == "Sum"
    assert total[4] == pytest.approx(sum(float(l.beregnet_aar) for l in lines))
    amount = ws.cell(5, 5)
    assert isinstance(amount.value, float) and amount.number_format == KR == '#,##0.00 "kr"'


def test_no_position_level_data(wb):
    """Ingen stilling-ID (S0001 ...) eller lønn per person i noe ark."""
    for ws in wb:
        for row in ws.iter_rows(values_only=True):
            assert not any(isinstance(v, str) and v.startswith("S0") for v in row)
            assert "stilling_id" not in row


def test_small_group_is_marked(wb):
    headers, rows = table(wb["Prognose"])
    notes = {(r[0], r[1]): r[-1] for r in rows if r[1]}
    assert notes[("2220", "215")].startswith("Under 5 stillinger")
    assert notes[("2220", "202")] is None


def test_month_sheet_reconciles(con, wb):
    headers, rows = table(wb["Måned"])
    data = [r for r in rows if r[0] != "Sum"]
    expected = con.execute("SELECT SUM(beregnet), SUM(budsjett), SUM(regnskap) FROM v_lonn_avvik_maaned "
                           "WHERE aaret = 2026").fetchone()
    for idx, value in zip((5, 6, 7), expected):
        assert sum(r[idx] for r in data) == pytest.approx(float(value))


def test_control_sheet_without_findings(wb):
    ws = wb["Kontroll"]
    assert any(c.value == "Ingen avvik over 5 %." for row in ws.iter_rows() for c in row)


def test_assumptions_show_rates_as_percent(wb):
    headers, rows = table(wb["Forutsetninger"])
    aga = next(r for r in rows if r[0] == "Arbeidsgiveravgift")
    assert aga[1] == pytest.approx(0.141)
    assert wb["Forutsetninger"].cell(4 + 1 + rows.index(aga), 2).number_format == '0.00 %'
