import csv
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import duckdb
import pytest

from src.database.generate_synthetic import generate
from src.database.ingest import ingest_directory
from src.database.init_duckdb import apply_schema
from src.database.lonnsbudsjett import delbar, export_csv, kontroll, per_ansvar
from src.database.quality import run_checks

STILLINGER = "lonn_stillinger_2026.csv"
PARAMETRE = "lonn_parametre_2026.csv"
# Lønnsvekst, fra måned, feriepenger, aga, KLP, SPK
SATSER = (Decimal("4"), 5, Decimal("12"), Decimal("14.1"), Decimal("16"), Decimal("12"))


@pytest.fixture
def con():
    with duckdb.connect() as connection:
        apply_schema(connection)
        yield connection


@pytest.fixture
def raw(tmp_path: Path) -> Path:
    generate(2026, tmp_path)
    return tmp_path


@pytest.fixture
def loaded(con, raw):
    ingest_directory(con, raw)
    return con


def errors(con) -> list[str]:
    return [f"{f.check}: {f.detail}" for f in run_checks(con) if f.is_error]


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def hand_calculated(aarslonn, lonnsprosent, ordning, maaned, dagandel=Decimal(1)):
    """Uavhengig utregning med Decimal, slik en saksbehandler ville gjort den."""
    vekst, fra, ferie, aga, klp, spk = SATSER
    grunn = aarslonn / 12 * lonnsprosent / 100 * dagandel
    if maaned >= fra:
        grunn *= 1 + vekst / 100
    pensjon = (spk if ordning == "SPK" else klp) / 100
    cent = Decimal("0.01")
    return (
        (grunn * (1 + ferie / 100)).quantize(cent, ROUND_HALF_UP),
        (grunn * pensjon).quantize(cent, ROUND_HALF_UP),
        (grunn * (1 + ferie / 100 + pensjon) * aga / 100).quantize(cent, ROUND_HALF_UP),
    )


@pytest.fixture
def example(con):
    vekst, fra, ferie, aga, klp, spk = SATSER
    con.execute("INSERT INTO LonnParameter VALUES (2026, ?, ?, ?, ?, ?, ?, '101000', '109000', '109900')",
                [vekst, fra, ferie, aga, klp, spk])
    con.execute("""
        INSERT INTO LonnStilling VALUES
        ('L1', 2026, '2220', '202', 'lærer', 100, 100, 600000, DATE '2026-03-01', 624000, 'SPK',
         DATE '2020-08-01', NULL, FALSE),
        ('A1', 2026, '2220', '202', 'assistent', 100, 89, 480000, NULL, NULL, 'KLP',
         DATE '2026-08-15', NULL, FALSE),
        ('S1', 2026, '2220', '202', 'lærer', 100, 100, 700000, NULL, NULL, 'SPK',
         DATE '2019-01-01', DATE '2026-06-30', FALSE)""")
    return con


def month(con, stilling: str, maaned: int):
    return con.execute("SELECT lonn, pensjon, aga FROM v_lonn_stilling_maaned "
                       "WHERE stilling_id = ? AND maaned = ?", [stilling, maaned]).fetchone()


@pytest.mark.parametrize("maaned, aarslonn", [(2, 600000), (3, 624000), (5, 624000), (12, 624000)])
def test_teacher_with_step_and_pay_rise(example, maaned, aarslonn):
    """Opprykk fra mars, lønnsoppgjør fra mai."""
    expected = hand_calculated(Decimal(aarslonn), Decimal(100), "SPK", maaned)
    assert month(example, "L1", maaned) == expected


def test_school_year_assistant_starting_mid_month(example):
    """89 % lønn (11 % trekk) og start 15. august: 17 av 31 dager."""
    assert month(example, "A1", 7) is None
    expected = hand_calculated(Decimal(480000), Decimal(89), "KLP", 8, Decimal(17) / Decimal(31))
    actual = month(example, "A1", 8)
    # DuckDB regner dagandelen i flyttall: maks én øre avvik per post.
    assert all(abs(a - e) <= Decimal("0.01") for a, e in zip(actual, expected))
    assert month(example, "A1", 9) == hand_calculated(Decimal(480000), Decimal(89), "KLP", 9)


def test_position_ending_in_june_stops(example):
    months = [m for (m,) in example.execute(
        "SELECT maaned FROM v_lonn_stilling_maaned WHERE stilling_id = 'S1' ORDER BY 1").fetchall()]
    assert months == [1, 2, 3, 4, 5, 6]


def test_account_view_equals_positions(example):
    detail = example.execute("SELECT SUM(lonn + pensjon + aga) FROM v_lonn_stilling_maaned").fetchone()[0]
    per_konto = example.execute(
        "SELECT konto_id, SUM(beregnet) FROM v_lonnsbudsjett_maaned GROUP BY 1 ORDER BY 1").fetchall()
    assert [k for k, _ in per_konto] == ["101000", "109000", "109900"]
    assert sum(v for _, v in per_konto) == detail


def test_vacancy_is_budgeted(loaded):
    assert loaded.execute("SELECT COUNT(DISTINCT maaned) FROM v_lonn_stilling_maaned "
                          "WHERE er_vakant").fetchone()[0] == 12


def test_synthetic_data_passes_quality_and_control(loaded):
    assert run_checks(loaded) == []
    assert kontroll(loaded, 2026, 8, 5.0) == []


def test_missing_positions_fail_control(loaded):
    deleted = loaded.execute("""
        DELETE FROM LonnStilling WHERE stilling_id IN (
            SELECT stilling_id FROM LonnStilling WHERE stillingskode = 'lærer' AND ansvar_id = '2220'
            ORDER BY stilling_id DESC LIMIT 10)""").fetchone()[0]
    assert deleted == 10
    flagged = {(f.ansvar_id, f.konto_id) for f in kontroll(loaded, 2026, 8, 5.0)}
    assert ("2220", "101000") in flagged


def test_prognosis_methods(loaded):
    """Beregnede konti: regnskap hittil + beregnet resten. Øvrige: lineær framskriving."""
    def regnskap_hia(konto: str) -> Decimal:
        return loaded.execute("SELECT SUM(beloep) FROM FactERPRegnskap WHERE ansvar_id = '2220' "
                              "AND konto_id = ? AND periode <= 202608", [konto]).fetchone()[0]

    prognose = dict(loaded.execute(
        "SELECT konto_id, SUM(prognose) FROM lonnsprognose(2026, 8) WHERE ansvar_id = '2220' "
        "GROUP BY 1").fetchall())
    rest = loaded.execute("SELECT SUM(beregnet) FROM v_lonnsbudsjett_maaned WHERE ansvar_id = '2220' "
                          "AND konto_id = '101000' AND maaned > 8").fetchone()[0]
    assert abs(prognose["101000"] - (regnskap_hia("101000") + rest)) <= Decimal("0.02")
    assert abs(prognose["102000"] - regnskap_hia("102000") * 12 / 8) <= Decimal("0.01")
    assert prognose["171000"] < 0  # sykelønnsrefusjon er med, som inntekt


def test_scope_is_units_with_positions(loaded):
    units = {a for (a,) in loaded.execute("SELECT DISTINCT ansvar_id FROM v_lonn_avvik_maaned").fetchall()}
    assert units == {"2100", "2220"}
    assert [line.ansvar_id for line in per_ansvar(loaded, 2026, 8)] == ["2100", "2220"]


def test_shareable_summary_hides_small_groups(loaded):
    columns = [c[0] for c in loaded.execute("FROM lonnsbudsjett_delbar(2026, 5)").description]
    assert "stilling_id" not in columns
    rows = delbar(loaded, 2026, 5)
    assert all(row[2] >= 5 for row in rows)
    # SFO (215) har tre stillinger: verken egen rad eller sammenslått rad.
    assert [(a, f) for a, f, *_ in rows] == [("2100", "201"), ("2220", "202")]
    total = loaded.execute("SELECT SUM(lonn + pensjon + aga) FROM v_lonn_stilling_maaned "
                           "WHERE funksjon_id <> '215'").fetchone()[0]
    assert sum(r[3] + r[4] + r[5] for r in rows) == total


def test_export_uses_decimal_comma_and_matches_view(loaded, tmp_path):
    path = tmp_path / "utkast.csv"
    n = export_csv(loaded, 2026, path)
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter=";"))
    assert len(rows) == n
    assert all("," in r["beloep_budsjett"] and "." not in r["beloep_budsjett"] for r in rows)
    total = sum(Decimal(r["beloep_budsjett"].replace(",", ".")) for r in rows)
    assert total == loaded.execute("SELECT SUM(beregnet) FROM v_lonnsbudsjett_maaned").fetchone()[0]


@pytest.mark.parametrize("old, new, message", [
    (";100,00;89,00;", ";60,00;89,00;", "lønnsprosent utenfor"),
    (";SPK;", ";Storebrand;", "ukjent pensjonsordning"),
])
def test_invalid_positions_are_reported(con, raw, old, new, message):
    edit(raw / STILLINGER, old, new)
    ingest_directory(con, raw)
    assert any(message in e for e in errors(con))


def test_positions_without_parameters_are_reported(con, raw):
    (raw / PARAMETRE).unlink()
    ingest_directory(con, raw)
    assert any("uten lønnsparametre" in e for e in errors(con))


def test_unknown_function_on_position_is_reported(con, raw):
    edit(raw / STILLINGER, ";2220;215;", ";2220;999;")
    ingest_directory(con, raw)
    assert any("LonnStilling.funksjon_id = 999" in e for e in errors(con))


def test_build_without_salary_files(con, raw):
    """Lønnsfilene er valgfrie: eksisterende bygg uten dem skal virke som før."""
    (raw / STILLINGER).unlink()
    (raw / PARAMETRE).unlink()
    ingest_directory(con, raw)
    assert errors(con) == []
    assert con.execute("SELECT COUNT(*) FROM v_lonn_avvik_maaned").fetchone()[0] == 0
