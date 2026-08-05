-- ---------------------------------------------------------------------------
-- The star schema, declared.
--
-- docs/data_model.md draws this model as an ER diagram with primary and foreign
-- keys. This file is what makes the drawing true: loading the CSVs with
-- pandas' to_sql alone produces five untyped tables with no keys, which is a
-- picture of a star schema rather than one.
--
-- The foreign keys from the fact date columns to dim_date matter most. A date
-- dimension that does not cover every fact date is the classic star-schema
-- defect: in Power BI the unmatched rows land in a blank member and quietly
-- drop out of every date-sliced figure, and nothing reports an error. Declaring
-- the relationship turns that into a failed load instead of a wrong dashboard.
--
--   python scripts/build_warehouse.py    (creates warehouse.db and runs this file)
-- ---------------------------------------------------------------------------

PRAGMA foreign_keys = ON;

DROP TABLE IF EXISTS fact_inventory_batches;
DROP TABLE IF EXISTS fact_purchase_orders;
DROP TABLE IF EXISTS dim_product;
DROP TABLE IF EXISTS dim_supplier;
DROP TABLE IF EXISTS dim_date;

-- ---------------------------------------------------------------------------
-- dimensions
-- ---------------------------------------------------------------------------
CREATE TABLE dim_date (
    date_id        INTEGER PRIMARY KEY,
    -- UNIQUE because the fact tables reference the ISO date, not the surrogate
    -- key: a foreign key needs a primary key or a unique index to point at.
    date           TEXT    NOT NULL UNIQUE CHECK (date(date) IS NOT NULL),
    year           INTEGER NOT NULL,
    quarter        TEXT    NOT NULL CHECK (quarter IN ('Q1', 'Q2', 'Q3', 'Q4')),
    month          INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    month_name     TEXT    NOT NULL,
    year_month     TEXT    NOT NULL CHECK (length(year_month) = 7),
    iso_week       INTEGER NOT NULL CHECK (iso_week BETWEEN 1 AND 53),
    day_name       TEXT    NOT NULL,
    is_working_day INTEGER NOT NULL CHECK (is_working_day IN (0, 1)),
    is_month_end   INTEGER NOT NULL CHECK (is_month_end IN (0, 1))
);

CREATE TABLE dim_supplier (
    supplier_id       TEXT PRIMARY KEY,
    supplier_name     TEXT NOT NULL,
    country           TEXT NOT NULL CHECK (length(country) = 2),
    supplier_category TEXT NOT NULL,
    partner_since     TEXT NOT NULL CHECK (date(partner_since) IS NOT NULL),
    quality_rating    REAL NOT NULL CHECK (quality_rating BETWEEN 1 AND 5)
);

CREATE TABLE dim_product (
    product_id        TEXT PRIMARY KEY,
    product_name      TEXT NOT NULL,
    product_category  TEXT NOT NULL,
    temperature_class TEXT NOT NULL CHECK (temperature_class IN ('ambient', 'cold chain')),
    unit_cost_eur     REAL NOT NULL CHECK (unit_cost_eur > 0),
    shelf_life_days   INTEGER NOT NULL CHECK (shelf_life_days > 0),
    is_critical       INTEGER NOT NULL CHECK (is_critical IN (0, 1))
);

-- ---------------------------------------------------------------------------
-- facts
-- ---------------------------------------------------------------------------
CREATE TABLE fact_purchase_orders (
    po_id           TEXT PRIMARY KEY,
    product_id      TEXT    NOT NULL REFERENCES dim_product(product_id),
    supplier_id     TEXT    NOT NULL REFERENCES dim_supplier(supplier_id),
    order_date      TEXT    NOT NULL REFERENCES dim_date(date),
    promised_date   TEXT    NOT NULL REFERENCES dim_date(date),
    -- NULL, not '', while the order is open: an empty string is not a date and
    -- would have no counterpart in the calendar to point at.
    delivery_date   TEXT             REFERENCES dim_date(date),
    ordered_qty     INTEGER NOT NULL CHECK (ordered_qty > 0),
    delivered_qty   INTEGER NOT NULL CHECK (delivered_qty >= 0),
    unit_price_eur  REAL    NOT NULL CHECK (unit_price_eur > 0),
    order_value_eur REAL    NOT NULL CHECK (order_value_eur > 0),

    -- The business rules the analysis relies on. Lead time and delay are
    -- meaningless if a delivery can precede its own order.
    CONSTRAINT promise_after_order  CHECK (promised_date >= order_date),
    CONSTRAINT delivery_after_order CHECK (delivery_date IS NULL OR delivery_date >= order_date),
    CONSTRAINT no_over_delivery     CHECK (delivered_qty <= ordered_qty),
    CONSTRAINT open_order_has_no_qty
        CHECK (delivery_date IS NOT NULL OR delivered_qty = 0)
);

CREATE TABLE fact_inventory_batches (
    batch_id         TEXT PRIMARY KEY,
    product_id       TEXT    NOT NULL REFERENCES dim_product(product_id),
    supplier_id      TEXT    NOT NULL REFERENCES dim_supplier(supplier_id),
    production_date  TEXT    NOT NULL REFERENCES dim_date(date),
    expiry_date      TEXT    NOT NULL REFERENCES dim_date(date),
    quantity_on_hand INTEGER NOT NULL CHECK (quantity_on_hand >= 0),
    unit_cost_eur    REAL    NOT NULL CHECK (unit_cost_eur > 0),
    stock_value_eur  REAL    NOT NULL CHECK (stock_value_eur >= 0),
    qc_status        TEXT    NOT NULL
                     CHECK (qc_status IN ('released', 'quarantine', 'rejected')),

    CONSTRAINT expiry_after_production CHECK (expiry_date > production_date)
);

-- ---------------------------------------------------------------------------
-- Indexes on the foreign keys. SQLite indexes the parent side of a relationship
-- automatically and the child side never, so every join in sql/01_views.sql
-- would otherwise scan the fact table.
-- ---------------------------------------------------------------------------
CREATE INDEX idx_po_supplier      ON fact_purchase_orders(supplier_id);
CREATE INDEX idx_po_product       ON fact_purchase_orders(product_id);
CREATE INDEX idx_po_order_date    ON fact_purchase_orders(order_date);
CREATE INDEX idx_po_delivery_date ON fact_purchase_orders(delivery_date);
CREATE INDEX idx_batch_product    ON fact_inventory_batches(product_id);
CREATE INDEX idx_batch_supplier   ON fact_inventory_batches(supplier_id);
CREATE INDEX idx_batch_expiry     ON fact_inventory_batches(expiry_date);
