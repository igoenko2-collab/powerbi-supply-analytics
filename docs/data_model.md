# Data model

A star schema with two fact tables sharing three conformed dimensions.

```mermaid
erDiagram
    dim_date ||--o{ fact_purchase_orders : "order_date (active)"
    dim_date ||--o{ fact_purchase_orders : "delivery_date (inactive)"
    dim_date ||--o{ fact_inventory_batches : "expiry_date (inactive)"
    dim_supplier ||--o{ fact_purchase_orders : supplies
    dim_supplier ||--o{ fact_inventory_batches : supplies
    dim_product ||--o{ fact_purchase_orders : ordered
    dim_product ||--o{ fact_inventory_batches : stored

    dim_date {
        int date_id PK
        date date
        int year
        string quarter
        string year_month
        int is_working_day
    }
    dim_supplier {
        string supplier_id PK
        string supplier_name
        string country
        string supplier_category
        float quality_rating
    }
    dim_product {
        string product_id PK
        string product_name
        string product_category
        string temperature_class
        float unit_cost_eur
        int shelf_life_days
        int is_critical
    }
    fact_purchase_orders {
        string po_id PK
        string product_id FK
        string supplier_id FK
        date order_date
        date promised_date
        date delivery_date
        int ordered_qty
        int delivered_qty
        float order_value_eur
    }
    fact_inventory_batches {
        string batch_id PK
        string product_id FK
        string supplier_id FK
        date production_date
        date expiry_date
        int quantity_on_hand
        float stock_value_eur
        string qc_status
    }
```

## Grain

| Table | One row per | Rows |
|---|---|---|
| `fact_purchase_orders` | purchase order line | 6 000 |
| `fact_inventory_batches` | production batch held in stock | 1 400 |
| `dim_date` | calendar day, spanning every date any fact references | 2 014 |
| `dim_supplier` | supplier | 40 |
| `dim_product` | product | 60 |

`dim_date` deliberately runs into the future: expiry analysis needs date rows that
no transaction has reached yet, and a date table built only from *order* dates would
cut the expiry buckets off at today.

It is sized from the facts rather than from a fixed horizon. The earlier version used
"reporting date + 18 months", which left 313 batches — EUR 9.9m of stock — expiring
past the end of the calendar. In Power BI those rows land in the blank member of the
date relationship and disappear from every date-sliced figure without an error
anywhere. `sql/00_schema.sql` now declares the fact date columns as foreign keys into
`dim_date`, so the same mistake fails the load instead of the dashboard.

## Decisions worth knowing about

**Three date columns, one date dimension.** A purchase order carries an order date,
a promised date and a delivery date. Only one relationship can be active, so
`order_date` is active — procurement asks "what did we order in March" far more often
than "what arrived in March". The delivery view is available through
`USERELATIONSHIP` in the `OTIF % by Delivery Date` measure rather than by duplicating
the date table.

**Open orders are excluded from service-level denominators.** An order that has not
reached its promised date is not a failure. Counting it as one makes the most recent
weeks look far worse than they are, which is the most common way a delivery dashboard
loses its audience.

**The reverse bias also exists and is not hidden.** The current month contains only
orders that have already been delivered, which are disproportionately the fast ones,
so the last data point drifts upward. `analysis/make_charts.py` drops months with
fewer than 60 delivered orders for that reason; in the report the same is done with
a filter on the visual.

**"In full" tolerates a 2% shortfall**, which is the usual contractual band for bulk
material. The tolerance is defined once in `sql/01_views.sql` and once in
`dax/measures.dax`, and the two must be changed together — a service level that
differs between the database and the dashboard is worse than no service level.

**Expiry buckets are calculated against a fixed reporting date** (2026-07-24) in SQL
so results are reproducible, and against `TODAY()` in DAX. On the SQL side that date
lives in exactly one place, the `v_reporting_date` view: five copies of a date across
the bucket boundaries is five chances to change four of them.

`TODAY()` does not make the report live, and the difference matters. `Days To Expiry`
is a *calculated column*, so it is evaluated when the model refreshes, not when the
report is queried, and the buckets then hold that value until the next refresh. A
dataset on a daily scheduled refresh is accurate to the day; a `.pbix` opened a month
later without refreshing shows buckets measured against a date a month in the past,
and nothing on the page says so. The `Data as of` measure is there to make the
underlying data date visible on every page. Making the buckets genuinely dynamic
means dynamic segmentation — a disconnected bucket table and a measure instead of a
column — which is a larger change than this model needs today.

Because the two sides use different reference dates, the expiry figures in SQL and in
DAX are expected to differ; the delivery-performance figures, which depend on no
reference date, are not.

**The star schema is enforced, not just documented.** The keys drawn above are
declared in `sql/00_schema.sql` and checked during the load, along with the business
rules the analysis depends on — a promise cannot precede its order, a delivery cannot
precede its order, an open order cannot carry a delivered quantity, a batch cannot
expire before it was produced. `tests/test_schema.py` verifies that each of them
actually rejects the row it is meant to reject.

## Known limitations

- Sourced from a synthetic generator, so seasonality is limited to a Q4 congestion
  effect and there is no supplier switching over time.
- Batch consumption is modelled as a function of batch age rather than actual issues,
  so stock turnover cannot be analysed.
- Prices carry no currency dimension; everything is EUR.
