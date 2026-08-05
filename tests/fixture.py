"""A minimal warehouse to test against.

The generated dataset is the wrong instrument for testing a definition: with 6 000
orders you can only assert that a number did not change, not that it is right.
These fixtures hold a handful of rows chosen so the correct answer can be worked
out by hand, including the boundary cases the definitions turn on.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_warehouse import SCHEMA, VIEWS, execute_script  # noqa: E402

# Must match v_reporting_date in sql/01_views.sql.
REPORTING_DATE = date(2026, 7, 24)


def empty_warehouse() -> sqlite3.Connection:
    """An in-memory database with the real schema and views, and no rows."""
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    execute_script(connection, SCHEMA)
    execute_script(connection, VIEWS)
    return connection


def fill_calendar(connection: sqlite3.Connection, first: date, last: date) -> None:
    """dim_date rows for every day in the range -- the facts reference them by date."""
    rows = []
    day = first
    while day <= last:
        rows.append((
            int(day.strftime("%Y%m%d")), day.isoformat(), day.year,
            f"Q{(day.month - 1) // 3 + 1}", day.month, day.strftime("%b"),
            day.strftime("%Y-%m"), day.isocalendar().week, day.strftime("%a"),
            int(day.weekday() < 5), int((day + timedelta(days=1)).day == 1),
        ))
        day += timedelta(days=1)
    connection.executemany(
        "INSERT INTO dim_date VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows
    )


def fill_dimensions(connection: sqlite3.Connection) -> None:
    connection.execute(
        "INSERT INTO dim_supplier VALUES "
        "('SUP-1', 'Test Supplier', 'AT', 'Active ingredient', '2020-01-01', 4.0)"
    )
    connection.executemany(
        "INSERT INTO dim_product VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ("PRD-1", "Ambient product", "Tablet", "ambient", 10.0, 720, 0),
            ("PRD-2", "Cold product", "Diagnostic kit", "cold chain", 20.0, 180, 1),
        ],
    )


def order(po_id: str, order_date: str, promised: str, delivered: str | None,
          ordered_qty: int = 100, delivered_qty: int | None = None) -> tuple:
    """One purchase order; delivered_qty defaults to a complete delivery."""
    if delivered is None:
        delivered_qty = 0
    elif delivered_qty is None:
        delivered_qty = ordered_qty
    return (po_id, "PRD-1", "SUP-1", order_date, promised, delivered,
            ordered_qty, delivered_qty, 10.0, ordered_qty * 10.0)


def batch(batch_id: str, expiry: str, production: str = "2025-01-01",
          quantity: int = 10, qc_status: str = "released",
          product_id: str = "PRD-1") -> tuple:
    return (batch_id, product_id, "SUP-1", production, expiry,
            quantity, 10.0, quantity * 10.0, qc_status)


def warehouse_with(orders: list[tuple] = (), batches: list[tuple] = ()) -> sqlite3.Connection:
    """A loaded fixture: calendar, dimensions, and the rows a test cares about."""
    connection = empty_warehouse()
    fill_calendar(connection, date(2024, 12, 1), date(2028, 12, 31))
    fill_dimensions(connection)
    if orders:
        connection.executemany(
            "INSERT INTO fact_purchase_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            list(orders),
        )
    if batches:
        connection.executemany(
            "INSERT INTO fact_inventory_batches VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            list(batches),
        )
    return connection
