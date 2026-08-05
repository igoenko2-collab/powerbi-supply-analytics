"""The star schema must actually refuse rows that break the model.

docs/data_model.md draws primary and foreign keys; sql/00_schema.sql declares
them. These tests are what stops the drawing and the database from parting ways.

The foreign keys from the fact date columns to dim_date are the ones worth
testing hardest. An incomplete date dimension is the classic star-schema defect:
Power BI puts the unmatched rows in a blank member and every date-sliced figure
silently loses them, with no error anywhere. Here it is a failed insert.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts"))

from build_warehouse import build, connect  # noqa: E402
from fixture import warehouse_with  # noqa: E402

VALID_ORDER = ("PO-1", "PRD-1", "SUP-1", "2026-01-01", "2026-01-10", "2026-01-09",
               100, 100, 10.0, 1000.0)
VALID_BATCH = ("B-1", "PRD-1", "SUP-1", "2025-01-01", "2026-01-01", 10, 10.0, 100.0,
               "released")

ORDER_FIELDS = ["po_id", "product_id", "supplier_id", "order_date", "promised_date",
                "delivery_date", "ordered_qty", "delivered_qty", "unit_price_eur",
                "order_value_eur"]
BATCH_FIELDS = ["batch_id", "product_id", "supplier_id", "production_date",
                "expiry_date", "quantity_on_hand", "unit_cost_eur", "stock_value_eur",
                "qc_status"]


def variant(base: tuple, fields: list[str], **overrides) -> tuple:
    row = list(base)
    for field, value in overrides.items():
        row[fields.index(field)] = value
    return tuple(row)


class ConstraintTestCase(unittest.TestCase):
    def setUp(self):
        self.db = warehouse_with()

    def tearDown(self):
        self.db.close()

    def insert_order(self, **overrides) -> None:
        self.db.execute(
            "INSERT INTO fact_purchase_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            variant(VALID_ORDER, ORDER_FIELDS, **overrides),
        )

    def insert_batch(self, **overrides) -> None:
        self.db.execute(
            "INSERT INTO fact_inventory_batches VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            variant(VALID_BATCH, BATCH_FIELDS, **overrides),
        )


class TestValidRowsAreAccepted(ConstraintTestCase):
    """The control. Without it, the rejection tests below prove nothing."""

    def test_a_complete_order_and_batch_load(self):
        self.insert_order()
        self.insert_batch()

    def test_an_open_order_is_allowed_to_have_no_delivery_date(self):
        self.insert_order(po_id="PO-OPEN", delivery_date=None, delivered_qty=0)

    def test_a_short_delivery_is_allowed(self):
        # 'In full' is an analytical verdict, not a constraint: a supplier really
        # can deliver 90 of 100, and the warehouse has to record that.
        self.insert_order(po_id="PO-SHORT", delivered_qty=90)


class TestTheCalendarIsEnforced(ConstraintTestCase):
    def test_a_fact_date_outside_the_calendar_is_rejected(self):
        for field in ["order_date", "promised_date", "delivery_date"]:
            with self.subTest(column=field):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_order(po_id=f"PO-{field}", **{field: "2099-01-01"})

    def test_a_batch_date_outside_the_calendar_is_rejected(self):
        for field in ["production_date", "expiry_date"]:
            with self.subTest(column=field):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_batch(batch_id=f"B-{field}", **{field: "2099-01-01"})

    def test_an_empty_string_is_not_an_acceptable_delivery_date(self):
        # '' has no row in the calendar to point at; an open order must be NULL.
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_order(delivery_date="", delivered_qty=0)


class TestReferentialIntegrity(ConstraintTestCase):
    def test_unknown_dimension_keys_are_rejected(self):
        for field, value in [("supplier_id", "SUP-NOPE"), ("product_id", "PRD-NOPE")]:
            with self.subTest(column=field):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_order(**{field: value})

    def test_a_duplicate_primary_key_is_rejected(self):
        self.insert_order()
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_order()

    def test_a_dimension_row_cannot_be_deleted_from_under_a_fact(self):
        self.insert_order()
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("DELETE FROM dim_supplier WHERE supplier_id = 'SUP-1'")


class TestBusinessRules(ConstraintTestCase):
    def test_impossible_orders_are_rejected(self):
        for description, overrides in [
            ("delivery before the order", {"delivery_date": "2025-12-31"}),
            ("promise before the order", {"promised_date": "2025-12-31"}),
            ("more delivered than ordered", {"delivered_qty": 101}),
            ("quantity ordered is zero", {"ordered_qty": 0}),
            ("open order with a delivered quantity",
             {"delivery_date": None, "delivered_qty": 100}),
            ("negative price", {"unit_price_eur": -1.0}),
        ]:
            with self.subTest(rule=description):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_order(**overrides)

    def test_impossible_batches_are_rejected(self):
        for description, overrides in [
            ("expiry before production", {"expiry_date": "2024-12-31"}),
            ("negative quantity on hand", {"quantity_on_hand": -1}),
            ("unknown qc status", {"qc_status": "pending"}),
        ]:
            with self.subTest(rule=description):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_batch(**overrides)

    def test_dimension_vocabularies_are_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO dim_product VALUES "
                "('PRD-9', 'x', 'Tablet', 'frozen', 10.0, 720, 0)"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO dim_supplier VALUES "
                "('SUP-9', 'x', 'AT', 'Excipient', '2020-01-01', 7.0)"  # rating out of range
            )


class TestTheShippedDatasetSatisfiesTheModel(unittest.TestCase):
    """The generated CSVs in data/ must load into the declared schema unchanged.

    This is the regression test for the two defects the constraints uncovered:
    a date dimension that stopped 18 months after the reporting date while batch
    expiry ran years past it, and a handful of orders delivered the day before
    they were placed.
    """

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls._tmp.name) / "warehouse.db"
        cls.counts = build(cls.db_path, ROOT / "data", verbose=False)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_every_table_loaded(self):
        self.assertEqual(
            self.counts,
            {"dim_date": 2014, "dim_supplier": 40, "dim_product": 60,
             "fact_purchase_orders": 6000, "fact_inventory_batches": 1400},
        )

    def test_the_calendar_covers_every_fact_date(self):
        # Redundant while the foreign keys hold -- and the check that fails first
        # and most legibly if someone ever loads without PRAGMA foreign_keys.
        connection = connect(self.db_path)
        try:
            for table, column in [
                ("fact_purchase_orders", "order_date"),
                ("fact_purchase_orders", "promised_date"),
                ("fact_purchase_orders", "delivery_date"),
                ("fact_inventory_batches", "production_date"),
                ("fact_inventory_batches", "expiry_date"),
            ]:
                with self.subTest(column=f"{table}.{column}"):
                    orphans = connection.execute(
                        f"SELECT COUNT(*) FROM {table} f WHERE f.{column} IS NOT NULL "
                        f"AND NOT EXISTS (SELECT 1 FROM dim_date d WHERE d.date = f.{column})"
                    ).fetchone()[0]
                    self.assertEqual(orphans, 0)
        finally:
            connection.close()

    def test_the_foreign_keys_hold(self):
        connection = connect(self.db_path)
        try:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
