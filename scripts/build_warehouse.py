"""Build warehouse.db from the generated CSVs: schema, data, then the views.

    python scripts/build_warehouse.py               # build
    python scripts/build_warehouse.py --run-kpi     # ...and run sql/02_kpi_queries.sql

The load is strict on purpose. The tables are created from sql/00_schema.sql with
their keys and constraints in place, so a fact row that references a missing
supplier, product or calendar day aborts the load instead of arriving as an
orphan nobody notices until a dashboard silently under-reports.

Power BI can connect to the resulting SQLite file through an ODBC driver, but
the recommended path for the demo is to import the CSVs directly -- see
docs/powerbi_build_steps.md. The database exists so the SQL layer can be run
and checked without any BI tool installed.
"""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Iterator, List, Tuple

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = PROJECT_ROOT / "sql"
SCHEMA = SQL_DIR / "00_schema.sql"
VIEWS = SQL_DIR / "01_views.sql"
KPI_QUERIES = SQL_DIR / "02_kpi_queries.sql"

# Dimensions before facts: the foreign keys are enforced during the load.
TABLES = [
    "dim_date",
    "dim_supplier",
    "dim_product",
    "fact_purchase_orders",
    "fact_inventory_batches",
]

ResultSet = Tuple[List[str], List[tuple]]


def connect(db_path: Path) -> sqlite3.Connection:
    """Open a connection with foreign keys on -- SQLite leaves them off by default."""
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def statements(sql_text: str) -> Iterator[str]:
    """Split a script into executable statements.

    Comments, blank lines and sqlite3-shell dot-commands (``.mode``, ``.headers``)
    between statements are dropped -- the shell understands those, a driver does
    not. Splitting on ';' with a regex to strip comments is the obvious approach
    and breaks on the first semicolon inside a string literal; complete_statement
    is what SQLite itself uses to decide where a statement ends.
    """
    buffer = ""
    for line in sql_text.splitlines():
        stripped = line.strip()
        if not buffer and (not stripped or stripped.startswith((".", "--"))):
            continue
        buffer += line + "\n"
        if sqlite3.complete_statement(buffer):
            yield buffer
            buffer = ""
    if buffer.strip():
        yield buffer


def execute_script(connection: sqlite3.Connection, path: Path) -> None:
    for statement in statements(Path(path).read_text(encoding="utf-8")):
        connection.execute(statement)


def run_sql_file(db_path: Path, sql_path: Path) -> List[ResultSet]:
    """Run a .sql file and return its result sets, so no sqlite3 shell is needed."""
    output: List[ResultSet] = []
    with closing(connect(db_path)) as connection:
        for statement in statements(Path(sql_path).read_text(encoding="utf-8")):
            cursor = connection.execute(statement)
            if cursor.description is None:
                continue
            output.append(([c[0] for c in cursor.description], cursor.fetchall()))
    return output


def load_table(connection: sqlite3.Connection, name: str, path: Path) -> int:
    frame = pd.read_csv(path)
    # An open order carries an empty delivery date. Empty is not a date: it has no
    # row in the calendar to reference, so it has to reach the database as NULL.
    frame = frame.where(frame.notna(), None)
    frame.to_sql(name, connection, if_exists="append", index=False)
    return len(frame)


def build(db_path: Path, datadir: Path, verbose: bool = True) -> dict[str, int]:
    """Create the schema, load every table, apply the views. Returns row counts."""
    db_path = Path(db_path)
    if db_path.exists():
        db_path.unlink()

    counts: dict[str, int] = {}
    # closing(), not `with sqlite3.connect(...)`: the connection's own context
    # manager commits the transaction but never closes the handle, and an open
    # handle keeps the database file locked on Windows.
    with closing(connect(db_path)) as connection:
        execute_script(connection, SCHEMA)
        for table in TABLES:
            counts[table] = load_table(connection, table, datadir / f"{table}.csv")
            if verbose:
                print(f"loaded {table:<24} {counts[table]:>6} rows")
        execute_script(connection, VIEWS)
        connection.commit()

        if verbose:
            views = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view' ORDER BY name"
            ).fetchall()
            print("created views:", ", ".join(name for (name,) in views))
    return counts


def print_result_set(columns: List[str], rows: List[tuple]) -> None:
    def cell(value) -> str:
        return "" if value is None else str(value)

    widths = [
        max([len(column)] + [len(cell(row[i])) for row in rows])
        for i, column in enumerate(columns)
    ]
    print("  ".join(c.ljust(w) for c, w in zip(columns, widths)))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print("  ".join(cell(v).ljust(w) for v, w in zip(row, widths)))
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="warehouse.db")
    parser.add_argument("--datadir", default="data")
    parser.add_argument("--run-kpi", action="store_true",
                        help=f"execute {KPI_QUERIES.name} after building (no sqlite3 shell needed)")
    args = parser.parse_args()

    build(Path(args.db), Path(args.datadir))
    print(f"warehouse ready: {args.db}")

    if args.run_kpi:
        print()
        for columns, rows in run_sql_file(Path(args.db), KPI_QUERIES):
            print_result_set(columns, rows)


if __name__ == "__main__":
    main()
