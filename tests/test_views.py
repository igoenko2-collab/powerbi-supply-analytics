"""The analytical definitions in sql/01_views.sql.

Every figure in the README is an aggregate over these views, so a wrong flag here
does not raise an error -- it produces a plausible number that happens to be
false. The cases below are the boundaries the definitions turn on: an order
delivered exactly on its promised date, a delivery exactly at the 2% tolerance,
an order still open, a batch expiring exactly 90 days out.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixture import batch, order, warehouse_with  # noqa: E402

ORDERED = "2026-01-01"
PROMISED = "2026-01-10"


class TestServiceLevel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = warehouse_with(orders=[
            order("PO-EARLY", ORDERED, PROMISED, "2026-01-09"),
            order("PO-ON-PROMISE", ORDERED, PROMISED, PROMISED),
            order("PO-LATE", ORDERED, PROMISED, "2026-01-11"),
            order("PO-AT-TOLERANCE", ORDERED, PROMISED, "2026-01-09", delivered_qty=98),
            order("PO-BELOW-TOLERANCE", ORDERED, PROMISED, "2026-01-09", delivered_qty=97),
            order("PO-OPEN", ORDERED, PROMISED, None),
        ])

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def flags(self, po_id: str) -> dict:
        row = self.db.execute(
            "SELECT po_status, is_on_time, is_in_full, is_otif, lead_time_days, delay_days "
            "FROM v_purchase_orders WHERE po_id = ?", (po_id,)
        ).fetchone()
        return dict(zip(
            ["status", "on_time", "in_full", "otif", "lead_time", "delay"], row
        ))

    def test_delivery_on_the_promised_date_counts_as_on_time(self):
        # The boundary decides ~1% of orders; '<' instead of '<=' silently
        # understates the service level.
        self.assertEqual(self.flags("PO-ON-PROMISE")["on_time"], 1)
        self.assertEqual(self.flags("PO-ON-PROMISE")["delay"], 0)

    def test_a_late_delivery_is_not_on_time(self):
        self.assertEqual(self.flags("PO-LATE")["on_time"], 0)
        self.assertEqual(self.flags("PO-LATE")["delay"], 1)

    def test_lead_time_runs_from_the_order_date_and_delay_from_the_promise(self):
        early = self.flags("PO-EARLY")
        self.assertEqual(early["lead_time"], 8)   # 01-01 -> 01-09
        self.assertEqual(early["delay"], -1)      # one day ahead of 01-10

    def test_the_in_full_tolerance_is_two_percent_inclusive(self):
        self.assertEqual(self.flags("PO-AT-TOLERANCE")["in_full"], 1)
        self.assertEqual(self.flags("PO-BELOW-TOLERANCE")["in_full"], 0)

    def test_otif_requires_both_conditions(self):
        self.assertEqual(self.flags("PO-AT-TOLERANCE")["otif"], 1)
        self.assertEqual(self.flags("PO-BELOW-TOLERANCE")["otif"], 0)  # on time, short
        self.assertEqual(self.flags("PO-LATE")["otif"], 0)             # in full, late

    def test_an_open_order_has_no_verdict_at_all(self):
        # NULL, not 0. A 0 would drag the open order into AVG(is_on_time) as a
        # failure and make the current month look far worse than it is.
        open_order = self.flags("PO-OPEN")
        self.assertEqual(open_order["status"], "open")
        self.assertIsNone(open_order["on_time"])
        self.assertIsNone(open_order["in_full"])
        self.assertIsNone(open_order["otif"])
        self.assertIsNone(open_order["lead_time"])

    def test_open_orders_stay_out_of_the_service_level_denominator(self):
        orders, otif = self.db.execute(
            "SELECT orders, otif_pct FROM v_otif_monthly WHERE order_year_month = '2026-01'"
        ).fetchone()
        self.assertEqual(orders, 5)                    # six loaded, one still open
        self.assertAlmostEqual(otif, 60.0)             # early, on-promise, at-tolerance

    def test_the_scorecard_counts_late_spend_not_late_orders(self):
        row = self.db.execute(
            "SELECT orders, on_time_pct, late_spend_eur FROM v_supplier_scorecard"
        ).fetchone()
        self.assertEqual(row[0], 5)
        self.assertAlmostEqual(row[1], 80.0)           # only PO-LATE missed the date
        self.assertAlmostEqual(row[2], 1000.0)         # its value, not the count


class TestExpiryBuckets(unittest.TestCase):
    """Boundaries measured against the fixed reporting date, 2026-07-24."""

    @classmethod
    def setUpClass(cls):
        cls.db = warehouse_with(batches=[
            batch("B-EXPIRED", "2026-07-23"),
            batch("B-TODAY", "2026-07-24"),
            batch("B-DAY-90", "2026-10-22"),
            batch("B-DAY-91", "2026-10-23"),
            batch("B-DAY-180", "2027-01-20"),
            batch("B-DAY-365", "2027-07-24"),
            batch("B-DAY-366", "2027-07-25"),
            batch("B-QUARANTINE", "2026-08-01", qc_status="quarantine"),
        ])

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def bucket(self, batch_id: str) -> tuple:
        return self.db.execute(
            "SELECT expiry_bucket, days_to_expiry FROM v_expiry_risk WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()

    def test_each_boundary_lands_in_the_expected_bucket(self):
        for batch_id, expected_bucket, expected_days in [
            ("B-EXPIRED",  "0 expired",           -1),
            ("B-TODAY",    "1 within 90 days",     0),
            ("B-DAY-90",   "1 within 90 days",    90),
            ("B-DAY-91",   "2 within 180 days",   91),
            ("B-DAY-180",  "2 within 180 days",  180),
            ("B-DAY-365",  "3 within 12 months", 365),
            ("B-DAY-366",  "4 beyond 12 months", 366),
        ]:
            with self.subTest(batch=batch_id):
                self.assertEqual(self.bucket(batch_id), (expected_bucket, expected_days))

    def test_the_reporting_date_is_the_one_the_views_declare(self):
        # If this ever changes, every published expiry figure moves with it.
        self.assertEqual(
            self.db.execute("SELECT reporting_date FROM v_reporting_date").fetchone()[0],
            "2026-07-24",
        )

    def test_stock_awaiting_qc_is_visible_but_separable(self):
        # v_expiry_risk keeps every batch; the write-off queries filter on
        # qc_status themselves, because quarantined stock is not yet an asset
        # anyone can sell but is still worth seeing.
        total = self.db.execute("SELECT COUNT(*) FROM v_expiry_risk").fetchone()[0]
        released = self.db.execute(
            "SELECT COUNT(*) FROM v_expiry_risk WHERE qc_status = 'released'"
        ).fetchone()[0]
        self.assertEqual((total, released), (8, 7))


if __name__ == "__main__":
    unittest.main()
