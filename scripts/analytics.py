"""Answer the challenge analytics questions from the SQLite warehouse."""

import json
import sqlite3
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WAREHOUSE_PATH = PROJECT_ROOT / "output" / "warehouse.db"
ANALYTICS_PATH = PROJECT_ROOT / "output" / "analytics.json"


def _dollars(cents: int | None) -> float | None:
    if cents is None:
        return None
    return float(Decimal(cents) / Decimal(100))


def _average_dollars(total_cents: int, count: int) -> float | None:
    if count == 0:
        return None
    average = (Decimal(total_cents) / Decimal(count * 100)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    return float(average)


def run_analytics(database_path: Path | str = WAREHOUSE_PATH) -> dict[str, Any]:
    """Return all challenge analytics, with monetary results expressed in dollars."""
    database_uri = Path(database_path).resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(database_uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        date_range = connection.execute(
            """
            SELECT MIN(d.full_date) AS data_start, MAX(d.full_date) AS data_end
            FROM fact_sales AS f
            JOIN dim_date AS d ON d.date_key = f.date_key
            """
        ).fetchone()
        data_start = date_range["data_start"]
        data_end = date_range["data_end"]
        if data_start is None or data_end is None:
            raise ValueError("Warehouse contains no sales transactions to analyze")

        window_start = (
            date.fromisoformat(data_end) - timedelta(days=29)
        ).isoformat()
        top_store_rows = connection.execute(
            """
            SELECT
                s.store_id,
                s.store_name,
                SUM(f.total_amount_cents) AS net_revenue_cents
            FROM fact_sales AS f
            JOIN dim_date AS d ON d.date_key = f.date_key
            JOIN dim_store AS s ON s.store_key = f.store_key
            WHERE d.full_date BETWEEN ? AND ?
            GROUP BY s.store_key, s.store_id, s.store_name
            ORDER BY net_revenue_cents DESC, s.store_id
            LIMIT 5
            """,
            (window_start, data_end),
        ).fetchall()

        monthly_rows = connection.execute(
            """
            WITH months AS (
                SELECT DISTINCT substr(full_date, 1, 7) AS month
                FROM dim_date
            ),
            categories AS (
                SELECT DISTINCT category
                FROM dim_product
            ),
            monthly_revenue AS (
                SELECT
                    p.category,
                    substr(d.full_date, 1, 7) AS month,
                    SUM(f.total_amount_cents) AS revenue_cents
                FROM fact_sales AS f
                JOIN dim_date AS d ON d.date_key = f.date_key
                JOIN dim_product AS p ON p.product_key = f.product_key
                GROUP BY p.category, substr(d.full_date, 1, 7)
            ),
            category_months AS (
                SELECT
                    c.category,
                    m.month,
                    COALESCE(r.revenue_cents, 0) AS revenue_cents
                FROM categories AS c
                CROSS JOIN months AS m
                LEFT JOIN monthly_revenue AS r
                    ON r.category = c.category AND r.month = m.month
            )
            SELECT
                category,
                month,
                revenue_cents,
                LAG(revenue_cents) OVER (
                    PARTITION BY category ORDER BY month
                ) AS previous_month_revenue_cents
            FROM category_months
            ORDER BY category, month
            """
        ).fetchall()

        return_rate_rows = connection.execute(
            """
            SELECT
                s.store_id,
                s.store_name,
                COUNT(f.transaction_id) AS transaction_count,
                COALESCE(SUM(CASE WHEN f.is_return = 1 THEN 1 ELSE 0 END), 0)
                    AS return_count
            FROM dim_store AS s
            LEFT JOIN fact_sales AS f ON f.store_key = s.store_key
            GROUP BY s.store_key, s.store_id, s.store_name
            ORDER BY s.store_id
            """
        ).fetchall()

        region_rows = connection.execute(
            """
            SELECT
                s.region,
                COUNT(f.transaction_id) AS transaction_count,
                SUM(f.total_amount_cents) AS total_amount_cents
            FROM dim_store AS s
            LEFT JOIN fact_sales AS f
                ON f.store_key = s.store_key AND f.is_return = 0
            GROUP BY s.region
            ORDER BY s.region
            """
        ).fetchall()

        customer_rows = connection.execute(
            """
            SELECT
                customer_id,
                SUM(total_amount_cents) AS lifetime_spend_cents,
                COUNT(*) AS transaction_count,
                SUM(CASE WHEN is_return = 0 THEN 1 ELSE 0 END) AS order_count,
                SUM(CASE WHEN is_return = 0 THEN total_amount_cents ELSE 0 END)
                    AS sales_amount_cents
            FROM fact_sales
            WHERE customer_id IS NOT NULL
                AND trim(customer_id) <> ''
                AND upper(trim(customer_id)) NOT IN ('GUEST', 'ANONYMOUS')
            GROUP BY customer_id
            ORDER BY lifetime_spend_cents DESC, customer_id
            LIMIT 10
            """
        ).fetchall()

        monthly_results = []
        first_date = date.fromisoformat(data_start)
        last_date = date.fromisoformat(data_end)
        for row in monthly_rows:
            year, month = (int(value) for value in row["month"].split("-"))
            month_start = date(year, month, 1)
            month_end = date(year, month, monthrange(year, month)[1])
            previous_cents = row["previous_month_revenue_cents"]
            current_cents = int(row["revenue_cents"])
            change_pct = (
                round((current_cents - previous_cents) * 100 / previous_cents, 2)
                if previous_cents is not None and previous_cents > 0
                else None
            )
            monthly_results.append(
                {
                    "category": row["category"],
                    "month": row["month"],
                    "revenue": _dollars(current_cents),
                    "previous_month_revenue": _dollars(previous_cents),
                    "revenue_change_pct": change_pct,
                    "is_partial_month": (
                        first_date > month_start or last_date < month_end
                    ),
                }
            )

        store_results = [
            {
                "store_id": row["store_id"],
                "store_name": row["store_name"] or row["store_id"],
                "net_revenue": _dollars(int(row["net_revenue_cents"])),
            }
            for row in top_store_rows
        ]

        return_rate_results = []
        for row in return_rate_rows:
            transaction_count = int(row["transaction_count"])
            return_count = int(row["return_count"])
            return_rate_results.append(
                {
                    "store_id": row["store_id"],
                    "store_name": row["store_name"] or row["store_id"],
                    "return_count": return_count,
                    "transaction_count": transaction_count,
                    "return_rate_pct": (
                        round(return_count * 100 / transaction_count, 2)
                        if transaction_count
                        else None
                    ),
                    "exceeds_10_percent": (
                        transaction_count > 0
                        and return_count * 100 > transaction_count * 10
                    ),
                }
            )

        region_results = [
            {
                "region": row["region"],
                "transaction_count": int(row["transaction_count"]),
                "average_transaction_value": _average_dollars(
                    int(row["total_amount_cents"] or 0),
                    int(row["transaction_count"]),
                ),
            }
            for row in region_rows
        ]

        customer_results = [
            {
                "customer_id": row["customer_id"],
                "lifetime_spend": _dollars(int(row["lifetime_spend_cents"])),
                "transaction_count": int(row["transaction_count"]),
                "order_count": int(row["order_count"]),
                "average_order_value": _average_dollars(
                    int(row["sales_amount_cents"]),
                    int(row["order_count"]),
                ),
            }
            for row in customer_rows
        ]

        return {
            "top_5_stores_by_net_revenue_last_30_days": {
                "window_start": window_start,
                "window_end": data_end,
                "stores": store_results,
            },
            "month_over_month_revenue_change_by_category": {
                "data_start": data_start,
                "data_end": data_end,
                "results": monthly_results,
            },
            "return_rate_by_store": return_rate_results,
            "average_transaction_value_by_region": region_results,
            "top_10_customers_by_lifetime_spend": customer_results,
        }
    finally:
        connection.close()


def main() -> None:
    report = run_analytics()
    ANALYTICS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with ANALYTICS_PATH.open("w", encoding="utf-8") as report_file:
        json.dump(report, report_file, indent=2, allow_nan=False)
        report_file.write("\n")
    print(f"Analytics report written to {ANALYTICS_PATH}")


if __name__ == "__main__":
    main()
