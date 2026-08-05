-- ---------------------------------------------------------------------------
-- Reporting queries against the views in 01_views.sql.
--
--   sqlite3 warehouse.db < sql/02_kpi_queries.sql
-- ---------------------------------------------------------------------------

.mode column
.headers on

-- ---------------------------------------------------------------------------
-- 1. Headline service level.
--    Open orders are excluded from the denominator: an order that has not yet
--    reached its promised date is not a failure, and counting it as one makes
--    the current month look worse than it is.
-- ---------------------------------------------------------------------------
SELECT
    COUNT(*)                                   AS delivered_orders,
    ROUND(100.0 * AVG(is_on_time), 1)          AS on_time_pct,
    ROUND(100.0 * AVG(is_in_full), 1)          AS in_full_pct,
    ROUND(100.0 * AVG(is_otif), 1)             AS otif_pct,
    ROUND(AVG(lead_time_days), 1)              AS avg_lead_time_days,
    ROUND(SUM(order_value_eur) / 1000000.0, 1) AS spend_meur
FROM v_purchase_orders
WHERE po_status = 'delivered';


-- ---------------------------------------------------------------------------
-- 2. Where the risk is concentrated: suppliers below the 90% service target,
--    ranked by the spend that flows through them. A supplier at 60% OTIF with
--    two orders a year is a footnote; the same rate on a top-ten spend line is
--    a production stoppage waiting to happen.
-- ---------------------------------------------------------------------------
SELECT
    supplier_name,
    country,
    orders,
    otif_pct,
    avg_lead_time_days,
    worst_delay_days,
    ROUND(spend_eur / 1000.0, 1) AS spend_keur,
    ROUND(late_spend_eur / 1000.0, 1) AS late_spend_keur
FROM v_supplier_scorecard
WHERE otif_pct < 90
ORDER BY spend_eur DESC
LIMIT 10;


-- ---------------------------------------------------------------------------
-- 3. Lead time distribution per supplier category.
--    The median answers "how long does it usually take"; the spread between
--    median and P90 answers "how much buffer does planning actually need".
--    SQLite has no percentile function, so both are derived positionally.
-- ---------------------------------------------------------------------------
WITH ranked AS (
    SELECT
        supplier_category,
        lead_time_days,
        ROW_NUMBER() OVER (PARTITION BY supplier_category ORDER BY lead_time_days) AS rn,
        COUNT(*)     OVER (PARTITION BY supplier_category)                         AS n
    FROM v_purchase_orders
    WHERE po_status = 'delivered' AND lead_time_days IS NOT NULL
)
SELECT
    supplier_category,
    n                                                        AS orders,
    MAX(CASE WHEN rn = CAST(n * 0.5 AS INTEGER) THEN lead_time_days END) AS median_days,
    MAX(CASE WHEN rn = CAST(n * 0.9 AS INTEGER) THEN lead_time_days END) AS p90_days,
    MAX(CASE WHEN rn = CAST(n * 0.9 AS INTEGER) THEN lead_time_days END)
      - MAX(CASE WHEN rn = CAST(n * 0.5 AS INTEGER) THEN lead_time_days END) AS buffer_days
FROM ranked
GROUP BY supplier_category
ORDER BY buffer_days DESC;


-- ---------------------------------------------------------------------------
-- 4. Seasonality: is the service level drifting, or is it a Q4 effect?
--    Compared against the same month one year earlier.
-- ---------------------------------------------------------------------------
SELECT
    current_period.order_year_month,
    current_period.orders,
    current_period.otif_pct,
    prior_year.otif_pct                                         AS otif_pct_py,
    ROUND(current_period.otif_pct - prior_year.otif_pct, 1)      AS delta_pp
FROM v_otif_monthly current_period
LEFT JOIN v_otif_monthly prior_year
       ON prior_year.order_year_month =
          CAST(CAST(substr(current_period.order_year_month, 1, 4) AS INTEGER) - 1 AS TEXT)
          || substr(current_period.order_year_month, 5)
WHERE current_period.orders >= 60
ORDER BY current_period.order_year_month;


-- ---------------------------------------------------------------------------
-- 5. Write-off exposure: released stock that is expired or close to it,
--    split by product category and flagged for critical products.
-- ---------------------------------------------------------------------------
SELECT
    expiry_bucket,
    COUNT(*)                                        AS batches,
    ROUND(SUM(stock_value_eur) / 1000.0, 1)         AS stock_value_keur,
    ROUND(SUM(CASE WHEN is_critical = 1 THEN stock_value_eur ELSE 0 END) / 1000.0, 1)
                                                    AS critical_value_keur,
    ROUND(100.0 * SUM(CASE WHEN temperature_class = 'cold chain'
                           THEN stock_value_eur ELSE 0 END)
          / SUM(stock_value_eur), 1)                AS cold_chain_share_pct
FROM v_expiry_risk
WHERE qc_status = 'released'
GROUP BY expiry_bucket
ORDER BY expiry_bucket;


-- ---------------------------------------------------------------------------
-- 6. The batches to act on first: highest value, shortest remaining shelf life.
-- ---------------------------------------------------------------------------
SELECT
    batch_id,
    product_name,
    supplier_name,
    expiry_date,
    days_to_expiry,
    quantity_on_hand,
    ROUND(stock_value_eur, 2) AS stock_value_eur
FROM v_expiry_risk
WHERE qc_status = 'released'
  AND days_to_expiry BETWEEN 0 AND 90
ORDER BY stock_value_eur DESC
LIMIT 15;
