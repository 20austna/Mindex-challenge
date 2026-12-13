# Retail Data Engineering Challenge

**Author:** Nathaniel Austen

This repository contains my work on the Mindex Data Engineer / Data Architect challenge. The original challenge prompt is preserved in [CHALLENGE.md](./CHALLENGE.md).

## Architecture overview

```text
data/raw/*.csv
  ├──> profile_data.py ──> output/profiling_report.json
  └──> clean_data.py ────> output/cleaned/*.csv
                              ├──> output/cleaning_report.json
                              └──> output/cleaned/rejected_transactions.csv
                                      │
                                      v
                               load_warehouse.py
                                      │
                                      v
                               output/warehouse.db
                                      │
                                      v
                                analytics.py
                                      │
                                      v
                               output/analytics.json
```

## Part 1 — Data Profiling

The reusable `profile(df, name)` function is implemented in `scripts/profile_data.py`. It profiles the three CSV files in `data/raw/` and writes the combined report to `output/profiling_report.json`.

The report includes dataset dimensions, exact duplicate-row counts, per-column null counts and percentages, numeric summaries, date ranges and future-date counts, and key-integrity diagnostics for datasets with a defensible record key.

### Run

Install the project dependencies and run each pipeline stage from the project root, in order:

```bash
python -m pip install -r requirements.txt
python scripts/profile_data.py
python scripts/clean_data.py
python scripts/load_warehouse.py
python scripts/analytics.py
```

Run the test suite with:

```bash
python -m pytest tests/
```

### Profiling decisions

- **Duplicates:** The duplicate-row metric counts identical full rows. It does not treat repeated IDs as exact duplicates. The two `S007` store rows have different names, so they are a key-level near-duplicate to investigate during cleaning.
- **Key integrity:** The report separately checks `store_id` in stores and `transaction_id` in transactions, listing repeated key values and their row counts. It does not treat `product_id` as unique because the source includes multiple price records for some products.
- **Numeric values:** Profiling does not modify source data. Currency symbols are stripped only from temporary values used to calculate numeric summaries. IDs and ZIP codes are not treated as measurements.
- **Dates:** The profiler accepts the mixed date formats present in the source files and counts future dates relative to the date it runs.

## Part 2 — Data Cleaning

The cleaning pipeline is implemented in `scripts/clean_data.py`. It leaves `data/raw/` unchanged, writes validated datasets to `output/cleaned/`, quarantines excluded transaction rows in `rejected_transactions.csv`, and records issue counts in `output/cleaning_report.json`. Each quarantined row has a primary `rejection_reason` and a JSON `rejection_reasons` list containing every applicable rejection reason.

The cleaned data contains 15 stores, 30 products, and 477 transactions. Another 28 unique transaction rows are quarantined: 15 exact duplicate copies, 5 zero-quantity rows, 5 rows with unknown stores, and 3 rows with unknown products. The cleaning report records unique quarantined rows separately from per-reason issue counts; a row with multiple issues contributes to each applicable reason count, so those counts can overlap.

### Data quality findings and decisions

| Issue | File | Count | Decision | Rationale |
|---|---|---:|---|---|
| Mixed transaction date formats | `transactions.csv` | 20 rows | Normalize to `YYYY-MM-DD`. | Standardizes dates without changing their meaning; all values parsed successfully. |
| [Unparseable transaction dates](#unparseable-date-fallback) | `transactions.csv` | 0 rows in current source | Quarantine rows that cannot be parsed; preserve the source text. | Prevents invalid dates from entering the warehouse without stopping valid rows from processing. |
| Currency-formatted transaction amounts | `transactions.csv` | 25 rows | Remove `$` and parse `total_amount` as numeric. | Makes amounts usable for analysis while preserving their value. |
| Exact duplicate transaction rows | `transactions.csv` | 15 extra rows | Keep the first copy and quarantine later copies. | Prevents duplicate sales from inflating metrics; quarantined rows retain a rejection reason. |
| Transaction totals differ from quantity × unit price | `transactions.csv` | 20 rows | Keep `total_amount` and flag `has_amount_price_mismatch`. | The recorded total may include a discount; it is the observed transaction amount and should drive revenue. |
| Unknown store references | `transactions.csv` | 5 rows | Quarantine. | These transactions cannot reference a valid store dimension row. |
| Unknown product references | `transactions.csv` | 3 rows | Quarantine. | These transactions cannot reference a valid product dimension row. |
| Zero-quantity transactions | `transactions.csv` | 5 rows | Quarantine. | They represent neither a sale nor a return and would add no meaningful quantity. |
| Guest transactions with null customer IDs | `transactions.csv` | 40 rows | Preserve the null customer ID. | These are valid anonymous transactions, not missing sales; customer analytics can exclude them. |
| Return transactions with negative quantity and amount | `transactions.csv` | 30 rows | Preserve and flag `is_return`. | Returns are valid business events and their negative amounts must reduce net revenue. |
| Repeated store key with conflicting names (`S007`) | `stores.csv` | 2 rows (1 key group) | Keep one store dimension row, leave `store_name` null, preserve both names in `store_name_candidates`, and flag `store_name_conflict`. | The source provides no authoritative name, so neither value is selected as canonical. The raw CSV remains unchanged. |
| Missing store regions | `stores.csv` | 2 rows | Set region to `Unknown` and flag `region_was_missing`. | Avoids inferring geography from state while retaining the stores for analysis. |
| Malformed ZIP code (`S003`) | `stores.csv` | 1 row | Preserve the string and flag `zip_code_valid = false`. | A four-digit value cannot safely be corrected from the available data. |
| Exact duplicate product row (`P012`) | `products.csv` | 1 extra row | Keep one copy. | Removes a repeated extract row without discarding distinct product information. |
| Multiple catalog prices (`P005`) | `products.csv` | 2 price records (1 product) | Keep one product row, set `unit_price` to null, flag `has_price_conflict`, and retain candidates in `price_candidates`. | No effective dates identify which price is current, so choosing one would be speculative. |
| Missing product categories | `products.csv` | 5 rows | Set category to `Uncategorized` and flag `category_was_missing`. | Keeps products available for category analytics without inventing categories. |
| Zero catalog price (`P027`) | `products.csv` | 1 row | Preserve and flag `has_zero_price`. | It may be intentional; there is not enough evidence to replace or exclude it. |

### Unparseable date fallback

The cleaner first tries the known source formats and then a mixed-format parser. If a transaction date still cannot be parsed (including a missing date), that row is quarantined with the reason `invalid_transaction_date`; its original value is preserved in `transaction_date_raw`. Valid rows continue through cleaning. The date is not imputed because it is needed to assign a date dimension, and there is no reliable basis for guessing it. The count is included in `output/cleaning_report.json`.

Future dates are counted relative to the date the profiler or cleaner runs. As of the current run, there are no future-dated transactions, so none were excluded for that reason.

Cleaned and quarantined CSVs can be regenerated with:

```bash
python scripts/clean_data.py
```

## Part 3 — Data Modeling

The warehouse loader is implemented in `scripts/load_warehouse.py`. It reads the cleaned CSVs and creates or reloads `output/warehouse.db`. It enables SQLite foreign-key enforcement while loading and checks for foreign-key violations before committing.

The schema uses integer surrogate keys for stores and products, and a `YYYYMMDD` integer key for dates. `dim_date` contains every calendar date from the earliest to latest cleaned transaction date, including dates with no sales. Date attributes use calendar quarters and Monday=1 through Sunday=7 for `day_of_week`.

| Table | Grain and key design | Main contents |
|---|---|---|
| `dim_date` | One row per calendar date; `date_key` is the primary key. | Full date, year, quarter, month, day, weekday, and weekend indicator. |
| `dim_store` | One row per store; `store_key` primary key and `store_id` unique. | Store name when unambiguous, candidate names, location, region, ZIP validity, opened date, and source-quality flags. |
| `dim_product` | One row per product; `product_key` primary key and `product_id` unique. | Product name, category, supplier, catalog price in cents, price candidates, and quality flags. |
| `fact_sales` | One row per accepted transaction; `transaction_id` primary key. | Foreign keys to date/store/product, customer ID, whole-number quantity, transaction unit price and amount in cents, return flag, and mismatch flag. |

### Modeling decisions

- **Transaction grain:** The supplied data is modeled as one fact row per `transaction_id`, with one product per row. This assumes the source does not use a transaction ID for multiple product line items; repeated non-identical transaction IDs are rejected during cleaning.
- **Revenue basis:** `fact_sales.total_amount_cents` is the observed source `total_amount`, including negative return amounts. The source does not establish whether totals include taxes or other adjustments, so warehouse revenue reflects the source total without trying to infer those components.
- **Whole-number quantities:** The supplied transaction quantities are whole numbers. Both cleaning and loading reject fractional quantities rather than truncating them.
- **Currency precision:** Monetary values are stored as integer cents (`catalog_unit_price_cents`, `unit_price_cents`, and `total_amount_cents`). The loader uses decimal arithmetic and rejects values that cannot be represented in whole cents instead of rounding. The supplied prices and amounts have at most two decimal places. Product `price_candidates` are retained as a JSON array of integer-cent values.
- **Conflicting store names:** S007 has no selected canonical name: `dim_store.store_name` is null, both source names are retained in `store_name_candidates`, and `store_name_conflict` is set. Analytics should use `store_id` as the display label when the name is unresolved.
- **Multiple prices:** `dim_product.catalog_unit_price_cents` is null for P005 because the catalog has two price candidates and no effective dates. Both candidates are preserved in `price_candidates`. The observed transaction unit price is stored in `fact_sales`; all P005 transactions use 141.61 dollars (14,161 cents). This preserves the sales evidence without asserting which catalog price is current.
- **Returns:** Returns remain in `fact_sales` with negative quantity and amount and `is_return = 1`, so net-revenue queries can include their effect.
- **Deduplicated and excluded rows:** Of the 28 rows quarantined during cleaning, 15 are extra copies of exact duplicate transaction rows. The first occurrence of each transaction is kept and loaded; only subsequent identical copies are excluded, so no distinct transaction is discarded. The other 13 quarantined rows are 5 zero-quantity rows, 5 rows with unknown store IDs, and 3 rows with unknown product IDs. All quarantined rows remain available with rejection reasons in `output/cleaned/rejected_transactions.csv`. The duplicate S007 store row and exact duplicate P012 product row are collapsed during dimension cleaning; the raw CSVs remain unchanged.
- **Store opened date:** `opened_date` is retained as source text in `dim_store`; it is not parsed or used as a foreign key to `dim_date`.

To rebuild the warehouse after cleaning:

```bash
python scripts/load_warehouse.py
```

## Part 4 — Analytics

The analytics are implemented in `scripts/analytics.py` and written to `output/analytics.json`. The calculations use SQL through SQLite because the warehouse already models the required joins and SQL can aggregate the cent-based facts directly; Python handles result formatting and JSON output.

### Metric definitions

- **Top stores:** Net `total_amount_cents` over the 30 calendar days ending on the latest transaction date, inclusive (latest date minus 29 days through latest date). Returns reduce revenue. Unresolved store names display as the store ID.
- **Monthly category revenue:** Net revenue by category and calendar month across the loaded date range, including returns. Months with no transactions for a category show zero revenue. Boundary months are marked `is_partial_month`; the first month has no prior-month comparison. A percentage is null when there is no prior month or prior-month net revenue is zero or negative.
- **Return rate:** Return transaction count divided by all transaction rows for each store. All stores are included; stores with no transactions have a null rate. The flag is true only when the unrounded rate is strictly greater than 10%.
- **Average transaction value by region:** Average source `total_amount` for non-return transactions, rounded to the nearest cent. Guest transactions are included because this metric excludes returns only.
- **Customer lifetime spend:** Net spend across all accepted transaction history currently in the warehouse; returns reduce spend. Null, blank, `GUEST`, and `ANONYMOUS` customer IDs are excluded. Transaction count includes purchases and returns. Average order value is calculated from non-return sales only; `order_count` is included to show its denominator. As the source contains only a limited transaction window, “lifetime” means the full history available in this dataset, not a customer's complete lifetime.

The analytics fixture test loads controlled rows into a temporary SQLite warehouse and checks the window boundary, return handling, regional average, category change, and customer metrics.

## Part 5 — Tests

The pytest suite covers profiling summaries, exact duplicates, and empty/all-null inputs; cleaning transformations and rejected rows; warehouse schema, cent-based values, and validation; and analytics against a controlled SQLite fixture.

Run all tests from the project root with:

```bash
python -m pytest tests/
```

## Part 6 — Documentation

### Productionization

The current pipeline is a local, full-refresh workflow. In production, I would orchestrate the stages with explicit dependencies (profile and clean before loading; analytics after a successful load), configured retries, and environment-specific settings. Incremental loading would use durable source watermarks and idempotent writes, with a backfill path for late-arriving data. Type 2 history for store and product attributes would require reliable source change timestamps or effective dates, which these extracts do not provide.

Observability would include a run ID, source and loaded row counts, the unique rejected-row count, per-reason issue counts, data freshness, and integrity-check results. Because one row can have multiple rejection reasons, per-reason issue counts can overlap and may sum to more than the unique rejected-row count. Structured logs and alerts would surface failed runs, unexpected quality changes, and stale data.

### What I would do differently with more time

- **Confirm business definitions with the source owner.** Currently, we assume each `transaction_id` represents one transaction with a single product, treat the source `total_amount` as revenue without knowing whether it includes discounts, tax, or shipping, and retain return rows without linking them to original sales. These are working assumptions rather than confirmed source definitions. With more time, I would verify the transaction grain, what `total_amount` includes, and whether returns can be linked to their original sales, since the answers could change the fact grain and the meaning of revenue, average order value, and return metrics.
- **Formalize source expectations as data contracts.** Define expected columns and types, key uniqueness, whole-number quantity and currency-precision rules, and valid store/product references. Report clearly whether unexpected rows are loaded, quarantined, or cause the run to fail instead of silently accepting source changes.
- **Make reruns and recovery safe.** Replace the current full refresh with incremental loading based on a reliable source watermark, idempotent writes, and run metadata. Add retry and backfill support for failed runs, late-arriving records, and source corrections.
- **Preserve dimension history when the source supports it.** Use Type 2 history for store and product changes, with effective dates, only after reliable change timestamps or effective dates are available. The current extracts do not provide enough information to claim when an attribute changed.
- **Improve operational visibility.** Record run IDs, source and loaded row counts, rejected rows by reason, data freshness, and integrity-check results. Add structured logs and alerts for failed runs, stale data, and unexpected quality changes.
