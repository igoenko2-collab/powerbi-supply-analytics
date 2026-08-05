-- ---------------------------------------------------------------------------
-- Analytical layer.
--
-- The facts stay at their natural grain (one row per purchase order, one row
-- per batch). Everything derived -- lead time, delay, OTIF flags, expiry
-- buckets -- is defined once here, so the SQL reports and the Power BI model
-- cannot drift apart on the definition of "on time".
--
--   python scripts/build_warehouse.py    (creates warehouse.db and runs this file)
-- ---------------------------------------------------------------------------

-- The date every "how long until this expires" answer is measured against. Fixed
-- rather than date('now') so the published figures stay reproducible, and kept in
-- one place rather than repeated in every bucket boundary below -- five copies of
-- a date is five chances to change four of them. The DAX side uses TODAY()
-- instead, so the report stays live; see docs/data_model.md.
DROP VIEW IF EXISTS v_reporting_date;
CREATE VIEW v_reporting_date AS SELECT '2026-07-24' AS reporting_date;


DROP VIEW IF EXISTS v_purchase_orders;
CREATE VIEW v_purchase_orders AS
SELECT
    po.po_id,
    po.supplier_id,
    s.supplier_name,
    s.country,
    s.supplier_category,
    s.quality_rating,
    po.product_id,
    p.product_name,
    p.product_category,
    p.temperature_class,
    p.is_critical,
    po.order_date,
    po.promised_date,
    NULLIF(COALESCE(po.delivery_date, ''), '')          AS delivery_date,
    substr(po.order_date, 1, 7)                         AS order_year_month,
    po.ordered_qty,
    po.delivered_qty,
    po.order_value_eur,

    CASE WHEN COALESCE(po.delivery_date, '') = ''
         THEN 'open' ELSE 'delivered' END                    AS po_status,

    -- Lead time is measured against the order date, delay against the promise.
    -- COALESCE guards the empty-string/NULL ambiguity: an undelivered order is
    -- written as an empty cell in the extract but arrives as NULL after a
    -- pandas load, and a plain "= ''" comparison silently treats every open
    -- order as delivered.
    CASE WHEN COALESCE(po.delivery_date, '') <> ''
         THEN CAST(julianday(po.delivery_date) - julianday(po.order_date) AS INTEGER)
    END                                                 AS lead_time_days,
    CASE WHEN COALESCE(po.delivery_date, '') <> ''
         THEN CAST(julianday(po.delivery_date) - julianday(po.promised_date) AS INTEGER)
    END                                                 AS delay_days,

    CASE WHEN COALESCE(po.delivery_date, '') <> '' AND po.delivery_date <= po.promised_date
         THEN 1 WHEN COALESCE(po.delivery_date, '') <> '' THEN 0 END  AS is_on_time,
    -- "In full" tolerates a 2% short delivery, which is the usual contractual band.
    CASE WHEN COALESCE(po.delivery_date, '') <> ''
         THEN CASE WHEN po.delivered_qty >= po.ordered_qty * 0.98 THEN 1 ELSE 0 END
    END                                                 AS is_in_full,
    CASE WHEN COALESCE(po.delivery_date, '') <> ''
         THEN CASE WHEN po.delivery_date <= po.promised_date
                    AND po.delivered_qty >= po.ordered_qty * 0.98
                   THEN 1 ELSE 0 END
    END                                                 AS is_otif
FROM fact_purchase_orders po
JOIN dim_supplier s ON s.supplier_id = po.supplier_id
JOIN dim_product  p ON p.product_id  = po.product_id;


DROP VIEW IF EXISTS v_supplier_scorecard;
CREATE VIEW v_supplier_scorecard AS
SELECT
    supplier_id,
    supplier_name,
    country,
    supplier_category,
    quality_rating,
    COUNT(*)                                            AS orders,
    ROUND(SUM(order_value_eur), 2)                      AS spend_eur,
    ROUND(100.0 * AVG(is_on_time), 1)                   AS on_time_pct,
    ROUND(100.0 * AVG(is_in_full), 1)                   AS in_full_pct,
    ROUND(100.0 * AVG(is_otif), 1)                      AS otif_pct,
    ROUND(AVG(lead_time_days), 1)                       AS avg_lead_time_days,
    MAX(delay_days)                                     AS worst_delay_days,
    ROUND(SUM(CASE WHEN is_on_time = 0 THEN order_value_eur ELSE 0 END), 2)
                                                        AS late_spend_eur
FROM v_purchase_orders
WHERE po_status = 'delivered'
GROUP BY supplier_id, supplier_name, country, supplier_category, quality_rating;


DROP VIEW IF EXISTS v_otif_monthly;
CREATE VIEW v_otif_monthly AS
SELECT
    order_year_month,
    COUNT(*)                                            AS orders,
    ROUND(100.0 * AVG(is_otif), 1)                      AS otif_pct,
    ROUND(100.0 * AVG(is_on_time), 1)                   AS on_time_pct,
    ROUND(AVG(lead_time_days), 1)                       AS avg_lead_time_days,
    ROUND(SUM(order_value_eur), 2)                      AS spend_eur
FROM v_purchase_orders
WHERE po_status = 'delivered'
GROUP BY order_year_month;


DROP VIEW IF EXISTS v_expiry_risk;
CREATE VIEW v_expiry_risk AS
WITH horizon AS (SELECT reporting_date FROM v_reporting_date)
SELECT
    b.batch_id,
    b.product_id,
    p.product_name,
    p.product_category,
    p.temperature_class,
    p.is_critical,
    b.supplier_id,
    s.supplier_name,
    b.production_date,
    b.expiry_date,
    b.quantity_on_hand,
    b.stock_value_eur,
    b.qc_status,
    CAST(julianday(b.expiry_date) - julianday(h.reporting_date) AS INTEGER) AS days_to_expiry,
    CASE
        WHEN b.expiry_date < h.reporting_date                              THEN '0 expired'
        WHEN julianday(b.expiry_date) - julianday(h.reporting_date) <=  90 THEN '1 within 90 days'
        WHEN julianday(b.expiry_date) - julianday(h.reporting_date) <= 180 THEN '2 within 180 days'
        WHEN julianday(b.expiry_date) - julianday(h.reporting_date) <= 365 THEN '3 within 12 months'
        ELSE '4 beyond 12 months'
    END                                                              AS expiry_bucket
FROM fact_inventory_batches b
JOIN dim_product  p ON p.product_id  = b.product_id
JOIN dim_supplier s ON s.supplier_id = b.supplier_id
CROSS JOIN horizon h;
