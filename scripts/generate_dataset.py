"""Generate a synthetic supply-chain dataset in star-schema shape.

Two dimensions of realism matter for the analysis to be worth anything:

* delivery performance differs *systematically* by supplier, not randomly, so a
  supplier ranking has something to find;
* shelf life differs by product category, so expiry risk concentrates instead of
  being spread evenly.

Both are built in below and documented in docs/data_model.md.

All data is synthetic and reproducible from the seed. No real company data is used.

    python scripts/generate_dataset.py
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20260724
TODAY = date(2026, 7, 24)
HISTORY_MONTHS = 24

SUPPLIER_COUNTRIES = ["AT", "DE", "CH", "IT", "PL", "CZ", "NL", "IN", "CN"]
SUPPLIER_CATEGORIES = ["Active ingredient", "Excipient", "Primary packaging",
                       "Secondary packaging", "Logistics service"]
PRODUCT_CATEGORIES = ["Tablet", "Capsule", "Sterile liquid", "Cream", "Diagnostic kit"]
TEMPERATURE_CLASSES = {"Tablet": "ambient", "Capsule": "ambient",
                       "Sterile liquid": "cold chain", "Cream": "ambient",
                       "Diagnostic kit": "cold chain"}
SHELF_LIFE_DAYS = {"Tablet": (720, 1080), "Capsule": (540, 900),
                   "Sterile liquid": (180, 365), "Cream": (365, 730),
                   "Diagnostic kit": (120, 270)}


def make_dim_date(start: date, end: date) -> pd.DataFrame:
    days = pd.date_range(start, end, freq="D")
    frame = pd.DataFrame({"date": days})
    frame["date_id"] = frame["date"].dt.strftime("%Y%m%d").astype(int)
    frame["year"] = frame["date"].dt.year
    frame["quarter"] = "Q" + frame["date"].dt.quarter.astype(str)
    frame["month"] = frame["date"].dt.month
    frame["month_name"] = frame["date"].dt.strftime("%b")
    frame["year_month"] = frame["date"].dt.strftime("%Y-%m")
    frame["iso_week"] = frame["date"].dt.isocalendar().week.astype(int)
    frame["day_name"] = frame["date"].dt.strftime("%a")
    frame["is_working_day"] = (~frame["date"].dt.day_of_week.isin([5, 6])).astype(int)
    frame["is_month_end"] = frame["date"].dt.is_month_end.astype(int)
    frame["date"] = frame["date"].dt.strftime("%Y-%m-%d")
    return frame[["date_id", "date", "year", "quarter", "month", "month_name",
                  "year_month", "iso_week", "day_name", "is_working_day", "is_month_end"]]


DATE_COLUMNS = {
    "fact_purchase_orders": ["order_date", "promised_date", "delivery_date"],
    "fact_inventory_batches": ["production_date", "expiry_date"],
}


def calendar_span(start: date, orders: pd.DataFrame, batches: pd.DataFrame) -> tuple[date, date]:
    """The first and last day the calendar has to cover for the facts to join.

    Every date column of every fact table is considered, so adding a column or
    changing shelf life cannot leave rows stranded outside the dimension.
    """
    values: list[str] = []
    for frame, columns in ((orders, DATE_COLUMNS["fact_purchase_orders"]),
                           (batches, DATE_COLUMNS["fact_inventory_batches"])):
        for column in columns:
            values += [v for v in frame[column].astype(str) if v]

    first = min(date.fromisoformat(min(values)), start)
    last = date.fromisoformat(max(values))
    # A month of head room on each side: a calendar that stops exactly on the last
    # fact date leaves no room for a period comparison at the edge.
    return first - timedelta(days=31), last + timedelta(days=31)


def make_dim_supplier(rng: np.random.Generator, count: int) -> pd.DataFrame:
    rows = []
    for index in range(count):
        country = rng.choice(SUPPLIER_COUNTRIES, p=[.18, .22, .08, .1, .09, .08, .07, .1, .08])
        category = rng.choice(SUPPLIER_CATEGORIES)
        # Reliability is a hidden supplier attribute; the analysis has to recover it.
        reliability = float(np.clip(rng.beta(9, 1.3), 0.55, 0.998))
        if country in ("IN", "CN"):
            reliability -= 0.10          # longer, less predictable transport
        rows.append(
            {
                "supplier_id": f"SUP-{1000 + index}",
                "supplier_name": f"Supplier {index + 1:02d} {category.split()[0]}",
                "country": country,
                "supplier_category": category,
                "partner_since": (TODAY - timedelta(days=int(rng.integers(400, 4000)))).isoformat(),
                "quality_rating": round(float(np.clip(reliability * 5 + rng.normal(0, .25), 1, 5)), 1),
                "_reliability": round(float(np.clip(reliability, .3, .995)), 4),
                "_base_lead_time": int(rng.integers(6, 45)) + (18 if country in ("IN", "CN") else 0),
            }
        )
    return pd.DataFrame(rows)


def make_dim_product(rng: np.random.Generator, count: int) -> pd.DataFrame:
    rows = []
    for index in range(count):
        category = rng.choice(PRODUCT_CATEGORIES, p=[.32, .22, .18, .16, .12])
        low, high = SHELF_LIFE_DAYS[category]
        rows.append(
            {
                "product_id": f"PRD-{200 + index}",
                "product_name": f"{category} line {index + 1:02d}",
                "product_category": category,
                "temperature_class": TEMPERATURE_CLASSES[category],
                "unit_cost_eur": round(float(rng.uniform(0.4, 46)), 2),
                "shelf_life_days": int(rng.integers(low, high)),
                "is_critical": int(rng.random() < 0.22),
            }
        )
    return pd.DataFrame(rows)


def make_purchase_orders(rng, suppliers, products, start, end, count):
    supplier_ids = suppliers["supplier_id"].to_numpy()
    reliability = dict(zip(suppliers["supplier_id"], suppliers["_reliability"]))
    base_lead = dict(zip(suppliers["supplier_id"], suppliers["_base_lead_time"]))
    product_ids = products["product_id"].to_numpy()
    unit_cost = dict(zip(products["product_id"], products["unit_cost_eur"]))

    span_days = (end - start).days
    rows = []
    for index in range(count):
        supplier = str(rng.choice(supplier_ids))
        product = str(rng.choice(product_ids))
        order_date = start + timedelta(days=int(rng.integers(0, span_days)))

        promised_lead = base_lead[supplier] + int(rng.integers(-3, 6))
        promised_date = order_date + timedelta(days=max(3, promised_lead))

        # A reliable supplier is mostly on time; an unreliable one has a fat right tail.
        if rng.random() < reliability[supplier]:
            delay = int(rng.integers(-4, 1))
        else:
            delay = int(rng.gamma(shape=2.0, scale=6.0)) + 1
        # Q4 congestion: about half of the November and December orders slip.
        if order_date.month in (11, 12) and rng.random() < 0.5:
            delay += int(rng.integers(0, 4))

        delivery_date = promised_date + timedelta(days=delay)
        # An early delivery still cannot land before its own order: a short promise
        # plus a negative delay produced a handful of orders with a lead time of
        # -1 day, which the CHECK constraint in sql/00_schema.sql now rejects.
        delivery_date = max(delivery_date, order_date)
        if delivery_date > TODAY:                       # still open at reporting date
            delivery_date = None

        ordered_qty = int(rng.integers(50, 5000))
        if rng.random() < 0.035:                         # partial delivery
            delivered_qty = int(ordered_qty * rng.uniform(0.55, 0.97))
        else:
            delivered_qty = ordered_qty
        price = round(unit_cost[product] * float(rng.uniform(0.92, 1.12)), 2)

        rows.append(
            {
                "po_id": f"PO-{100000 + index}",
                "product_id": product,
                "supplier_id": supplier,
                "order_date": order_date.isoformat(),
                "promised_date": promised_date.isoformat(),
                "delivery_date": delivery_date.isoformat() if delivery_date else "",
                "ordered_qty": ordered_qty,
                "delivered_qty": delivered_qty if delivery_date else 0,
                "unit_price_eur": price,
                "order_value_eur": round(ordered_qty * price, 2),
            }
        )
    return pd.DataFrame(rows)


def make_batches(rng, products, suppliers, count):
    product_ids = products["product_id"].to_numpy()
    shelf_life = dict(zip(products["product_id"], products["shelf_life_days"]))
    unit_cost = dict(zip(products["product_id"], products["unit_cost_eur"]))
    supplier_ids = suppliers["supplier_id"].to_numpy()

    rows = []
    for index in range(count):
        product = str(rng.choice(product_ids))
        produced = TODAY - timedelta(days=int(rng.integers(1, 900)))
        expiry = produced + timedelta(days=shelf_life[product])
        quantity = int(rng.integers(20, 2600))
        # Older batches have usually been consumed; keep the on-hand figure plausible.
        age_ratio = (TODAY - produced).days / max(shelf_life[product], 1)
        quantity = int(quantity * max(0.05, 1 - age_ratio * 0.75))
        qc_status = str(rng.choice(["released", "quarantine", "rejected"], p=[.9, .07, .03]))
        rows.append(
            {
                "batch_id": f"BATCH-{50000 + index}",
                "product_id": product,
                "supplier_id": str(rng.choice(supplier_ids)),
                "production_date": produced.isoformat(),
                "expiry_date": expiry.isoformat(),
                "quantity_on_hand": max(quantity, 0),
                "unit_cost_eur": unit_cost[product],
                "stock_value_eur": round(max(quantity, 0) * unit_cost[product], 2),
                "qc_status": qc_status,
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suppliers", type=int, default=40)
    parser.add_argument("--products", type=int, default=60)
    parser.add_argument("--orders", type=int, default=6000)
    parser.add_argument("--batches", type=int, default=1400)
    parser.add_argument("--outdir", default="data")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()

    rng = np.random.default_rng(args.seed)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    start = date(TODAY.year - 2, TODAY.month, 1)
    dim_supplier = make_dim_supplier(rng, args.suppliers)
    dim_product = make_dim_product(rng, args.products)
    fact_orders = make_purchase_orders(rng, dim_supplier, dim_product, start, TODAY, args.orders)
    fact_batches = make_batches(rng, dim_product, dim_supplier, args.batches)

    # The calendar is built last, from the facts, so it covers every date any fact
    # actually references. Sizing it as "today plus N months" instead looks right
    # and is not: batch production reaches back before the first order, and a long
    # shelf life pushes expiry dates years past the reporting date, so rows fall
    # outside the dimension and any date-sliced expiry analysis quietly loses them.
    dim_date = make_dim_date(*calendar_span(start, fact_orders, fact_batches))

    # The hidden generator attributes must not leak into the published dimension.
    dim_supplier_public = dim_supplier.drop(columns=["_reliability", "_base_lead_time"])

    tables = {
        "dim_date": dim_date,
        "dim_supplier": dim_supplier_public,
        "dim_product": dim_product,
        "fact_purchase_orders": fact_orders,
        "fact_inventory_batches": fact_batches,
    }
    for name, frame in tables.items():
        path = outdir / f"{name}.csv"
        # Explicit LF: to_csv defaults to os.linesep, so the same seed would
        # otherwise produce CRLF files on Windows and LF files on Linux. A
        # dataset that is only reproducible on one operating system is not.
        frame.to_csv(path, index=False, lineterminator="\n")
        print(f"{name:<24} {len(frame):>6} rows -> {path}")


if __name__ == "__main__":
    main()
