"""Oppretter skjema og visninger. Trygg å kjøre på en eksisterende database."""

import argparse
import logging
import sys
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)
SQL_DIR = Path(__file__).parent


def apply_schema(con: duckdb.DuckDBPyConnection) -> None:
    for name in ("schema.sql", "views.sql", "lonn.sql"):
        con.execute((SQL_DIR / name).read_text(encoding="utf-8"))


def init_database(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db_path)) as con:
        apply_schema(con)
    logger.info("Skjema klart: %s", db_path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-path", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        init_database(args.db_path)
    except (duckdb.Error, OSError) as exc:
        logger.error("Kunne ikke opprette databasen: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
