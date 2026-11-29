# Supply Chain Analytics — star schema, SQL and Power BI

An end-to-end analytics project on supplier delivery performance and inventory expiry
risk: a synthetic dataset in star-schema shape, an SQL layer that defines every derived
measure once, a DAX library for Power BI, and the findings the model produces.

The question behind it is the one procurement actually asks: **which suppliers are
costing us service level, and how much stock will we write off if nothing changes?**

> All data is **synthetic**, generated from a fixed seed by `scripts/generate_dataset.py`.
> No real company data is used anywhere in this repository.

---

## Findings on the demo dataset

5 794 delivered purchase orders across 40 suppliers, 24 months, EUR 389m of spend.

| Metric | Value |
|---|---|
| On-time delivery | 83.9% |
| In-full delivery | 96.5% |
| **OTIF (on time and in full)** | **81.1%** |
| Average lead time | 28.0 days |
| Suppliers below the 90% service target | 34 of 40 |
| Released stock expired or expiring within 90 days | EUR 2.5m |

![OTIF trend](docs/img/otif_trend.png)

Service level is not drifting — it is seasonal. November and December sit roughly
15 percentage points below the rest of the year in both observed years, which points at
capacity during the Q4 peak rather than at a deteriorating supplier base.

![Supplier scorecard](docs/img/supplier_scorecard.png)

The ranking that matters is not "worst OTIF" but "worst OTIF weighted by spend". One
German active-ingredient supplier combines 54.5% OTIF with EUR 13.0m of spend, EUR 5.5m
of it delivered late — the largest late spend of any supplier, about 1.5 times the
next one (EUR 3.6m), which makes it the first supplier conversation to have.

![Expiry risk](docs/img/expiry_risk.png)

Short-dated stock is not a random slice of the warehouse: cold-chain products make up
47% of the value expiring within 90 days but effectively none of the stock with more
than a year of shelf life left. Expiry risk is a cold-chain planning problem, not a
general inventory problem — which changes who owns the fix.

## Run it

```bash
git clone https://github.com/igoenko2-collab/powerbi-supply-analytics.git
cd powerbi-supply-analytics
pip install -r requirements.txt

python scripts/generate_dataset.py         # five CSVs in data/
python scripts/build_warehouse.py          # schema, data, views -> warehouse.db
python analysis/make_charts.py             # headline KPIs + the charts above

python scripts/build_warehouse.py --run-kpi   # the reporting queries
python -m unittest discover -s tests          # 26 tests
```

The reporting queries also run from the shell as `sqlite3 warehouse.db <
sql/02_kpi_queries.sql`; `--run-kpi` exists because Windows does not ship the
`sqlite3` client, and a project nobody can run is a project nobody reads.

To build the report itself, follow [`docs/powerbi_build_steps.md`](docs/powerbi_build_steps.md).
The `.pbix` is intentionally not committed: a binary is not reviewable in a pull request
and goes stale as soon as the data is regenerated.

## How it is put together

```
scripts/generate_dataset.py   synthetic star schema, reproducible from one seed
scripts/build_warehouse.py    CSV -> SQLite: schema, load, views, reporting queries
sql/00_schema.sql             the star schema: types, keys, constraints, indexes
sql/01_views.sql              the analytical layer: lead time, OTIF, expiry buckets
sql/02_kpi_queries.sql        the reporting queries behind the findings above
dax/measures.dax              calculated columns + ~30 measures for Power BI
analysis/make_charts.py       regenerates the figures in this README
tests/test_schema.py          the constraints must refuse rows that break the model
tests/test_views.py           the analytical definitions, on hand-checkable rows
docs/data_model.md            grain, relationships, modelling decisions, limitations
docs/powerbi_build_steps.md   how to rebuild the report
```

Every derived concept — lead time, delay, on time, in full, expiry bucket — is defined
in `sql/01_views.sql` and mirrored in `dax/measures.dax`. Defining "on time" twice in
two places that can drift apart is the fastest way to lose an audience's trust in a
dashboard, so the two files are written to be read side by side.

Details worth calling out, all explained in [`docs/data_model.md`](docs/data_model.md):

- **Open orders are excluded from service-level denominators.** An order that has not
  reached its promised date is not a failure, and counting it as one makes the current
  month look far worse than it is.
- **The opposite bias is handled too.** The current month only contains orders already
  delivered, which are disproportionately the fast ones, so the last point drifts
  upward; months with fewer than 60 delivered orders are dropped from the trend.
- **Three date columns, one date dimension.** `order_date` holds the active
  relationship; the delivery-date view is available through `USERELATIONSHIP` rather
  than by duplicating the calendar.
- **Empty is not NULL.** Undelivered orders are an empty cell in the extract and a NULL
  after a pandas load, so every open-order condition is written `COALESCE(...) = ''`.
  Getting this wrong silently classified all 206 open orders as delivered during
  development, and the only visible symptom was a service level that looked too good.
  The schema now closes that door from the other side: `delivery_date` is a foreign key
  into the calendar, and an empty string is not a date it can point at.

## The model is declared, not just drawn

The ER diagram in `docs/data_model.md` shows primary and foreign keys. Loading five CSVs
with pandas' `to_sql` produces five untyped tables with no keys at all — a picture of a
star schema rather than one. `sql/00_schema.sql` declares it: types, primary keys,
foreign keys from both fact tables into all three dimensions, and `CHECK` constraints for
the business rules the analysis relies on (a promise cannot precede its order, a delivery
cannot precede its order, an open order cannot have a delivered quantity).

The load is strict — no `OR IGNORE`, no filtering. If the generator produces a row the
model forbids, the build fails. Turning the constraints on found two defects that had
been sitting in the published figures:

- **313 batches, EUR 9.9m of stock, had expiry dates past the end of the date
  dimension.** The calendar was sized as *reporting date + 18 months*, which looks
  reasonable and is not: a batch produced today with a 1 080-day shelf life expires well
  beyond that. In SQL those rows still aggregated fine, which is what made it invisible —
  in Power BI they would have landed in the blank member of the date relationship and
  dropped out of every date-sliced expiry figure. The calendar is now derived from the
  facts themselves, so adding a column or changing shelf life cannot strand rows again.
- **Three orders were delivered the day before they were placed.** A short promised lead
  time plus an early delivery produced a lead time of −1 day. Only 0.05% of orders, and
  the average lead time moves by 0.02 days — but it is an impossible record, and it is
  the first thing an interviewer finds by sorting the lead time ascending.

Neither was found by reading the code. Both were found by declaring what the data is
supposed to look like and letting the database check it.

## Tests

```bash
python -m unittest discover -s tests
```

26 tests, no framework beyond the standard library. They cover two things a dashboard
cannot afford to get wrong:

- **The constraints actually refuse bad rows** — a fact date outside the calendar, an
  unknown supplier, a delivery before its order, a deleted dimension row still referenced
  by a fact. Plus the control case that a valid row inserts, without which the rest prove
  nothing. The committed dataset is loaded through the real schema as a regression test
  for the two defects above.
- **The analytical definitions mean what they say** — on a handful of rows whose correct
  answer can be worked out by hand, not on 6 000 generated ones where you can only assert
  that a number did not change. The cases are the boundaries: delivery exactly on the
  promised date, a delivery exactly at the 2% tolerance, an order still open, a batch
  expiring in exactly 90 days.

The open-order case is the one worth singling out. `is_on_time` is `NULL` for an open
order, never `0` — a `0` would enter `AVG(is_on_time)` as a failure and make the current
month look far worse than it is. That is a one-character difference in the view and a
test that fails loudly if anyone makes it.

## Requirements

Python 3.10+, `pandas`, `numpy`, `matplotlib`. Power BI Desktop only for the report.

## License

MIT
