# Building the report in Power BI Desktop

The repository ships the data, the model definition and the measure library.
The `.pbix` is not committed — a binary file is not reviewable in a pull request
and it goes stale the moment the data is regenerated. These steps rebuild it in
about twenty minutes.

## 1. Load the data

`Get data > Text/CSV`, then load all five files from `data/`:
`dim_date`, `dim_supplier`, `dim_product`, `fact_purchase_orders`,
`fact_inventory_batches`.

In Power Query, set the type of every `*_date` column to **Date** (not Date/Time)
and every `*_eur` column to **Decimal Number**. Confirm that `delivery_date`
shows blanks rather than errors — open orders are written as an empty cell, and
Power Query flags them as errors if the column is typed before the empty rows
are recognised.

## 2. Model

Mark `dim_date` as the date table (`Table tools > Mark as date table`, field `date`).

Create the relationships:

| From | To | Cardinality | Active |
|---|---|---|---|
| `dim_date[date]` | `fact_purchase_orders[order_date]` | 1 → * | yes |
| `dim_date[date]` | `fact_purchase_orders[delivery_date]` | 1 → * | no |
| `dim_date[date]` | `fact_inventory_batches[expiry_date]` | 1 → * | no |
| `dim_supplier[supplier_id]` | both facts | 1 → * | yes |
| `dim_product[product_id]` | both facts | 1 → * | yes |

Hide the raw key columns on the fact tables so report authors filter through the
dimensions rather than through the facts.

## 3. Measures

Add the calculated columns from `dax/measures.dax` to their tables, then create an
empty table called `_Measures` (`Enter data`, one dummy column, hidden) and paste
the measures into it. Format `OTIF %`, `On Time %`, `In Full %` and
`Stock At Risk 90d %` as percentages with one decimal, and the EUR measures as
whole numbers with a thousands separator.

## 4. Pages

**Page 1 — Delivery performance.** KPI cards for `OTIF %`, `On Time %`,
`Avg Lead Time`, `Open Orders`. A line chart of `OTIF %` by `dim_date[year_month]`
with a constant line at 90%. A scatter chart with `OTIF %` on the x axis,
`Total Spend` on the y axis and `Avg Lead Time` as bubble size, at supplier grain.
Filter the line chart to months with at least 60 delivered orders.

**Page 2 — Supplier scorecard.** A table at supplier grain with `Orders`,
`Total Spend`, `OTIF %`, `Avg Delay Days`, `P90 Lead Time`, `Late Spend`,
conditionally formatted on `OTIF %`. Add `Spend At Underperforming Suppliers` as a
card — it is the number that turns a service discussion into a procurement decision.

**Page 3 — Expiry risk.** A stacked column chart of `Stock Value` by
`Expiry Bucket` and `product_category`, a card for `Write-off Exposure`, and a
table of batches with `Days To Expiry` between 0 and 90 sorted by value descending.

Slicers on `dim_date[year_month]`, `dim_supplier[country]` and
`dim_product[product_category]`, synced across pages.

## 5. Publish

Export the pages as PNG into `docs/img/` and reference them in the README, so the
repository shows its output without requiring Power BI to be installed.
