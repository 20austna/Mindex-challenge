import pandas as pd

from scripts.analytics import run_analytics
from scripts.load_warehouse import load_warehouse


def test_analytics_returns_expected_metrics_from_controlled_warehouse(tmp_path) -> None:
    stores = pd.DataFrame(
        [
            {
                "store_id": "S1",
                "store_name": "East Shop",
                "store_name_candidates": '["East Shop"]',
                "city": "Albany",
                "state": "NY",
                "zip_code": "12207",
                "zip_code_valid": True,
                "region": "East",
                "region_was_missing": False,
                "store_name_conflict": False,
                "opened_date": "2020-01-01",
            },
            {
                "store_id": "S2",
                "store_name": "West Shop",
                "store_name_candidates": '["West Shop"]',
                "city": "Buffalo",
                "state": "NY",
                "zip_code": "14201",
                "zip_code_valid": True,
                "region": "West",
                "region_was_missing": False,
                "store_name_conflict": False,
                "opened_date": "2020-01-01",
            },
        ]
    )
    products = pd.DataFrame(
        [
            {
                "product_id": "P1",
                "product_name": "Book",
                "category": "Books",
                "unit_price": 10.0,
                "supplier_id": "SUP1",
                "category_was_missing": False,
                "has_price_conflict": False,
                "price_candidates": "[10.0]",
                "has_zero_price": False,
            },
            {
                "product_id": "P2",
                "product_name": "Food",
                "category": "Food",
                "unit_price": 5.0,
                "supplier_id": "SUP2",
                "category_was_missing": False,
                "has_price_conflict": False,
                "price_candidates": "[5.0]",
                "has_zero_price": False,
            },
        ]
    )
    transactions = pd.DataFrame(
        [
            {
                "transaction_id": "T_OLD",
                "transaction_date": "2026-04-30",
                "store_id": "S1",
                "product_id": "P1",
                "customer_id": "C1",
                "quantity": 1,
                "unit_price": 10.0,
                "total_amount": 10.0,
                "has_amount_price_mismatch": False,
                "is_return": False,
            },
            {
                "transaction_id": "T_SALE",
                "transaction_date": "2026-05-01",
                "store_id": "S1",
                "product_id": "P1",
                "customer_id": "C1",
                "quantity": 2,
                "unit_price": 10.0,
                "total_amount": 20.0,
                "has_amount_price_mismatch": False,
                "is_return": False,
            },
            {
                "transaction_id": "T_RETURN",
                "transaction_date": "2026-05-15",
                "store_id": "S1",
                "product_id": "P1",
                "customer_id": "C1",
                "quantity": -1,
                "unit_price": 10.0,
                "total_amount": -10.0,
                "has_amount_price_mismatch": False,
                "is_return": True,
            },
            {
                "transaction_id": "T_FOOD",
                "transaction_date": "2026-05-30",
                "store_id": "S2",
                "product_id": "P2",
                "customer_id": "C2",
                "quantity": 1,
                "unit_price": 5.0,
                "total_amount": 5.0,
                "has_amount_price_mismatch": False,
                "is_return": False,
            },
            {
                "transaction_id": "T_GUEST",
                "transaction_date": "2026-05-30",
                "store_id": "S2",
                "product_id": "P2",
                "customer_id": None,
                "quantity": 20,
                "unit_price": 5.0,
                "total_amount": 100.0,
                "has_amount_price_mismatch": False,
                "is_return": False,
            },
        ]
    )
    database_path = tmp_path / "analytics.db"
    load_warehouse(stores, products, transactions, database_path)

    report = run_analytics(database_path)

    top_stores = report["top_5_stores_by_net_revenue_last_30_days"]
    assert (top_stores["window_start"], top_stores["window_end"]) == (
        "2026-05-01",
        "2026-05-30",
    )
    assert [
        (row["store_id"], row["net_revenue"])
        for row in top_stores["stores"]
    ] == [("S2", 105.0), ("S1", 10.0)]

    monthly_results = report["month_over_month_revenue_change_by_category"]["results"]
    books_may = next(
        row for row in monthly_results
        if row["category"] == "Books" and row["month"] == "2026-05"
    )
    food_may = next(
        row for row in monthly_results
        if row["category"] == "Food" and row["month"] == "2026-05"
    )
    assert books_may["revenue"] == 10.0
    assert books_may["revenue_change_pct"] == 0.0
    assert food_may["revenue"] == 105.0
    assert food_may["revenue_change_pct"] is None

    east_return_rate = next(
        row for row in report["return_rate_by_store"] if row["store_id"] == "S1"
    )
    assert east_return_rate["return_count"] == 1
    assert east_return_rate["transaction_count"] == 3
    assert east_return_rate["return_rate_pct"] == 33.33
    assert east_return_rate["exceeds_10_percent"]

    average_by_region = {
        row["region"]: row["average_transaction_value"]
        for row in report["average_transaction_value_by_region"]
    }
    assert average_by_region == {"East": 15.0, "West": 52.5}

    customers = report["top_10_customers_by_lifetime_spend"]
    assert [row["customer_id"] for row in customers] == ["C1", "C2"]
    assert customers[0] == {
        "customer_id": "C1",
        "lifetime_spend": 20.0,
        "transaction_count": 3,
        "order_count": 2,
        "average_order_value": 15.0,
    }
