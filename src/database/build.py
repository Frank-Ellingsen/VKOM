"""Bygger databasen i ett steg: skjema, innlesing og kontroll."""

import argparse
import logging
import sys
from pathlib import Path

import duckdb

from src.database.ingest import IngestError, ingest_directory
from src.database.init_duckdb import init_database
from src.database.quality import report, run_checks

logger = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-path", type=Path, default=Path("data/duckdb/vennesla_okonomi.duckdb"))
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        init_database(args.db_path)
        with duckdb.connect(str(args.db_path)) as con:
            ingest_directory(con, args.raw)
            return report(run_checks(con))
    except (IngestError, duckdb.Error, OSError, UnicodeDecodeError) as exc:
        logger.error("Byggingen stoppet: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
