import csv
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from src.database.generate_synthetic import generate
from src.database.ingest import SOURCES, IngestError, ingest_directory, load_file
from src.database.init_duckdb import apply_schema
from src.database.quality import check_kostra_combinations, check_kostra_sums, report, run_checks

ERP = "erp_hovedbok_transaksjoner_2026.csv"
BUDGET = "framsikt_detaljbudsjett_2026.csv"
ERP_SOURCE = next(source for source in SOURCES if source.table == "FactERPRegnskap")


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


def rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter=";"))


def amount(value: str) -> Decimal:
    return Decimal(value.replace(",", "."))


def errors(con) -> list[str]:
    return [f"{f.check}: {f.detail}" for f in run_checks(con) if f.is_error]


def ledger_totals(con) -> tuple:
    return con.execute("SELECT COUNT(*), SUM(beloep) FROM FactERPRegnskap").fetchone()


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def append(path: Path, line: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def test_plan_example(con):
    """Eksempelet fra planen. Den gamle visningen ga 160 000 / 380 000 / -220 000."""
    con.execute("""
        INSERT INTO DimKonto VALUES ('101000', 'Fastlønn', 1, '010', 'Lønn', TRUE),
                                    ('112000', 'Materiell', 1, '120', 'Varer', TRUE);
        INSERT INTO DimAnsvar VALUES ('2220', 'Skole', 'Oppvekst', NULL);
        INSERT INTO DimBudsjettversjon VALUES (2026, 'Vedtatt', FALSE), (2026, 'Revidert', TRUE);
        INSERT INTO FactFramsiktBudsjett BY NAME
            SELECT * FROM (VALUES ('1', 2026, 1, 'Vedtatt', '101000', '2220', '202', 90000),
                                  ('2', 2026, 1, 'Revidert', '101000', '2220', '202', 100000),
                                  ('3', 2026, 2, 'Revidert', '101000', '2220', '202', 100000))
            t(budsjett_id, aaret, maaned, budsjett_versjon, konto_id, ansvar_id, funksjon_id, beloep_budsjett);
        INSERT INTO FactERPRegnskap BY NAME
            SELECT * FROM (VALUES ('A', 1, DATE '2026-01-10', 202601, '101000', '2220', '202', 40000),
                                  ('B', 1, DATE '2026-01-20', 202601, '101000', '2220', '202', 40000),
                                  ('C', 1, DATE '2026-02-03', 202601, '101000', '2220', '202', 30000),
                                  ('D', 1, DATE '2026-01-15', 202601, '112000', '2220', '202', 5000))
            t(bilag_id, bilag_linje, bokfoert_dato, periode, konto_id, ansvar_id, funksjon_id, beloep);
    """)
    total = con.execute("SELECT SUM(faktisk_bokfoert), SUM(periodisert_budsjett), SUM(avvik_kr) "
                        "FROM v_avvik_hovedoversikt WHERE maaned = 1").fetchone()
    assert total == (115000, 100000, 15000)
    assert con.execute("SELECT avvik_prosent FROM avvik_hia(2026, 1) ORDER BY art_gruppe").fetchall() \
        == [(10.0,), (None,)]


def test_view_totals_match_files(loaded, raw):
    actual = sum(amount(r["beloep"]) for r in rows(raw / ERP) if r["konto_id"][0] == "1")
    budget = sum(amount(r["beloep_budsjett"]) for r in rows(raw / BUDGET)
                 if r["konto_id"][0] == "1" and r["budsjett_versjon"] == "Revidert_2026")
    assert loaded.execute("SELECT SUM(faktisk_bokfoert), SUM(periodisert_budsjett) "
                          "FROM v_avvik_hovedoversikt").fetchone() == (actual, budget)


@pytest.mark.parametrize("month", [4, 8])
def test_year_to_date_equals_sum_of_months(loaded, raw, month):
    columns = "SUM(faktisk_bokfoert), SUM(periodisert_budsjett), SUM(avvik_kr)"
    ytd = loaded.execute(f"SELECT {columns} FROM avvik_hia(2026, ?)", [month]).fetchone()
    months = loaded.execute(
        f"SELECT {columns} FROM v_avvik_hovedoversikt WHERE maaned <= ?", [month]).fetchone()
    from_file = sum(amount(r["beloep"]) for r in rows(raw / ERP)
                    if r["konto_id"][0] == "1" and int(r["periode"]) <= 202600 + month)
    assert ytd == months
    assert ytd[0] == from_file


def test_revenue_shortfall_is_positive_deviation(loaded):
    kr, percent = loaded.execute("SELECT avvik_kr, avvik_prosent FROM avvik_hia(2026, 12) "
                                 "WHERE ansvar_id = '2100' AND art_gruppe = 'Salgsinntekter'").fetchone()
    assert kr > 0 and percent > 0


def test_reload_is_idempotent(loaded, raw):
    query = ("SELECT (SELECT COUNT(*) FROM FactERPRegnskap), (SELECT SUM(beloep) FROM v_rader), "
             "(SELECT COUNT(*) FROM FactFramsiktBudsjett), (SELECT SUM(beloep_budsjett) FROM FactFramsiktBudsjett), "
             "(SELECT COUNT(*) FROM FactVismaGAT), (SELECT COUNT(*) FROM DimKonto)")
    loaded.execute("CREATE TEMP VIEW v_rader AS SELECT abs(beloep) AS beloep FROM FactERPRegnskap")
    before = loaded.execute(query).fetchone()
    ingest_directory(loaded, raw)
    assert loaded.execute(query).fetchone() == before


def test_clean_data_passes_quality(loaded):
    findings = run_checks(loaded)
    assert findings == []
    assert report(findings) == 0


def test_empty_database_fails_quality(con):
    assert any("tom tabell" in e for e in errors(con))


def test_unknown_unit_is_reported_and_kept_in_totals(con, raw):
    edit(raw / ERP, ";101000;1200;", ";101000;9999;")
    ingest_directory(con, raw)
    assert any("ansvar_id = 9999" in e for e in errors(con))
    assert con.execute("SELECT COUNT(*) FROM v_avvik_hovedoversikt WHERE sektor = 'Ukjent'").fetchone()[0] == 1


def test_invalid_kostra_art_is_reported(con, raw):
    append(raw / "dim_konto.csv", "128000;Grunnerverv;Investering")
    edit(raw / ERP, ";112000;", ";128000;")
    ingest_directory(con, raw)
    assert any("art 280 i kontoklasse 1" in e for e in errors(con))


def test_illogical_kostra_is_only_a_warning(con, raw):
    append(raw / "dim_konto.csv", "128500;Kjøp av bygg;Investering")
    edit(raw / ERP, ";112000;", ";128500;")
    ingest_directory(con, raw)
    findings = run_checks(con)
    assert [f.check for f in findings] == ["KOSTRA ulogisk"]
    assert report(findings) == 0


def post(con, konto: str, funksjon: str, beloep: int, nr: int = 1, periode: int = 202601) -> None:
    """Ett bilag rett i regnskapet. Kontoklassen er første siffer og KOSTRA-arten de tre neste."""
    con.execute("INSERT OR IGNORE INTO DimKonto VALUES (?, 'Test', ?, ?, 'Test', TRUE)",
                [konto, int(konto[0]), konto[1:4]])
    con.execute("INSERT INTO FactERPRegnskap BY NAME SELECT ? AS bilag_id, 1 AS bilag_linje, DATE '2026-01-10' AS "
                "bokfoert_dato, ? AS periode, ? AS konto_id, '1200' AS ansvar_id, ? AS funksjon_id, ? AS beloep",
                [f"T{nr}", periode, konto, funksjon, beloep])


def kostra(con) -> list[tuple[bool, str]]:
    return [(f.is_error, f.detail) for f in (*check_kostra_combinations(con), *check_kostra_sums(con))]


@pytest.mark.parametrize("konto, feil, riktig, er_feil", [
    ("180000", "202", "840", True),     # rammetilskudd
    ("187000", "202", "800", True),     # skatt
    ("153000", "120", "880", True),     # dekning av tidligere merforbruk
    ("198000", "120", "899", True),
    ("072900", "222", "841", True),     # mva.-kompensasjon i investering
    ("152000", "202", "281", False),    # sosiale utlån
    ("199000", "222", "860", True),     # motpost avskrivninger
    ("159000", "860", "222", True),     # avskrivninger på finansfunksjon
])
def test_kostra_combination(con, konto, feil, riktig, er_feil):
    post(con, konto, riktig, 1000)
    assert check_kostra_combinations(con) == []
    post(con, konto, feil, 1000, nr=2)
    [(is_error, detail)] = [(f.is_error, f.detail) for f in check_kostra_combinations(con)]
    assert is_error is er_feil
    assert f"art {konto[1:4]}" in detail and f"funksjon {feil}" in detail and "2026" in detail


def test_vat_compensation_in_operations_may_use_any_function(con):
    """Kravet om funksjon 841 gjelder bare investering."""
    post(con, "172900", "202", -1000)
    assert kostra(con) == []


def test_function_with_restricted_arts(con):
    for nr, konto in enumerate(("145000", "181000", "185000"), start=1):
        post(con, konto, "850", 1000, nr=nr)
    assert kostra(con) == []
    post(con, "112000", "850", 1000, nr=4)
    post(con, "112000", "899", 1000, nr=5)
    assert sorted(is_error for is_error, _ in kostra(con)) == [False, True]


def test_reversed_posting_is_not_a_finding(con):
    post(con, "180000", "202", 1000)
    post(con, "180000", "202", -1000, nr=2, periode=202602)
    assert kostra(con) == []


def test_reversal_in_another_year_is_still_a_finding(con):
    post(con, "180000", "202", 1000)
    post(con, "180000", "202", -1000, nr=2, periode=202701)
    assert len(kostra(con)) == 2


def test_combination_in_one_budget_version_is_reported_with_its_name(con, raw):
    edit(raw / BUDGET, ";Revidert_2026;101000;1200;120;", ";Revidert_2026;101000;1200;899;")
    ingest_directory(con, raw)
    [(is_error, detail)] = kostra(con)
    assert is_error and "Revidert_2026" in detail


def test_missing_function_is_left_to_the_segment_check(con):
    """Manglende funksjon rapporteres av check_missing_segments, ikke som ugyldig kombinasjon."""
    post(con, "180000", None, 1000)
    assert kostra(con) == []


@pytest.mark.parametrize("motpost, funn", [(-500_000, 0), (-470_000, 0), (-469_999, 1), (0, 1)])
def test_transfer_from_operations_to_investment_must_balance(con, motpost, funn):
    post(con, "157000", "880", 500_000)
    post(con, "097000", "880", motpost, nr=2)
    assert len(kostra(con)) == funn


@pytest.mark.parametrize("konto", ["112000", "023000"])
def test_function_290_must_net_to_zero(con, konto):
    post(con, konto, "290", 30_000)
    assert kostra(con) == []
    post(con, konto, "290", 1, nr=2)
    [(is_error, detail)] = kostra(con)
    assert is_error and "290" in detail


def test_two_current_versions_are_reported(con, raw):
    edit(raw / "dim_budsjettversjon.csv", "false", "true")
    ingest_directory(con, raw)
    assert any("2 gjeldende versjoner" in e for e in errors(con))


def test_changed_fact_fails_reconciliation(loaded):
    loaded.execute("UPDATE FactERPRegnskap SET beloep = beloep + 1 "
                   "WHERE bilag_id = '2026-000001' AND bilag_linje = 1")
    assert any("avstemming: FactERPRegnskap 202601" in e for e in errors(loaded))


def test_unbalanced_depreciation_is_reported(con, raw):
    edit(raw / ERP, ";199000;4100;860;", ";199000;4100;222;")
    ingest_directory(con, raw)
    assert any("avskrivninger" in e for e in errors(con))


@pytest.mark.parametrize("value", ["1.234,56", "1.234", "abc", "12,345"])
def test_ambiguous_amount_is_rejected(loaded, raw, value):
    before = ledger_totals(loaded)
    edit(raw / ERP, ";500000,00;", f";{value};")
    with pytest.raises(IngestError, match="ugyldig tall"):
        load_file(loaded, raw / ERP, ERP_SOURCE)
    assert ledger_totals(loaded) == before


def test_failed_load_rolls_back(loaded, raw):
    """Duplikat bilagslinje stopper filen etter at de gamle radene er slettet."""
    before = ledger_totals(loaded)
    edit(raw / ERP, "2026-000001;2;", "2026-000001;1;")
    with pytest.raises(IngestError):
        load_file(loaded, raw / ERP, ERP_SOURCE)
    assert ledger_totals(loaded) == before


def test_norwegian_number_and_date_formats(con, tmp_path):
    path = tmp_path / "erp.csv"
    path.write_text(
        ";".join(ERP_SOURCE.columns) + "\n"
        "X;1;31.01.2026;202601;023000;4100;222;;100;1 234 567,89;;\"Tekst; med skilletegn\"\n"
        "X;2;2026-01-31;202601;210000;;;;;−1 234 567,89;;\n", encoding="utf-8-sig")
    load_file(con, path, ERP_SOURCE)
    assert con.execute("SELECT CAST(bokfoert_dato AS VARCHAR), konto_id, beloep FROM FactERPRegnskap "
                       "ORDER BY bilag_linje").fetchall() == [
        ("2026-01-31", "023000", Decimal("1234567.89")), ("2026-01-31", "210000", Decimal("-1234567.89"))]


def test_missing_column_is_rejected(con, raw):
    edit(raw / ERP, "ansvar_id", "koststed")
    with pytest.raises(IngestError, match="mangler kolonner: ansvar_id"):
        ingest_directory(con, raw)


def test_overlapping_files_are_rejected(con, raw):
    (raw / "erp_hovedbok_transaksjoner_kopi.csv").write_bytes((raw / ERP).read_bytes())
    with pytest.raises(IngestError, match="dekker begge"):
        ingest_directory(con, raw)
