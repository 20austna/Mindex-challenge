import sqlite3

import pandas as pd
import pytest

from scripts.load_warehouse import load_warehouse


def test_load_warehouse_builds_star_schema_and_preserves_transaction_prices(tmp_path) -> None:
    stores = pd.DataFrame(
        [
            {
                "store_id": "S1",
                "store_name": None,
                "store_name_candidates": '["Store One","Store 1"]',
                "city": "Rochester",
                "state": "NY",
                "zip_code": "14604",
                "zip_code_valid": True,
                "region": "Northeast",
                "region_was_missing": False,
                "store_name_conflict": True,
                "opened_date": "2006-01-22",
            }
        ]
    )
    products = pd.DataFrame(
        [
            {
                "product_id": "P005",
                "product_name": "Product P005",
                "category": "Office Supplies",
                "unit_price": pd.NA,
                "supplier_id": "SUP005",
                "category_was_missing": False,
                "has_price_conflict": True,
                "price_candidates": "[141.61,150.11]",
                "has_zero_price": False,
            }
        ]
    )
    transactions = pd.DataFrame(
        [
            {
                "transaction_id": "TX1",
                "transaction_date": "2026-01-01",
                "store_id": "S1",
                "product_id": "P005",
                "customer_id": "C1",
                "quantity": 2,
                "unit_price": 141.61,
                "total_amount": 283.22,
                "has_amount_price_mismatch": False,
                "is_return": False,
            },
            {
                "transaction_id": "TX2",
                "transaction_date": "2026-01-03",
                "store_id": "S1",
                "product_id": "P005",
                "customer_id": None,
                "quantity": -1,
                "unit_price": 141.61,
                "total_amount": -141.61,
                "has_amount_price_mismatch": False,
                "is_return": True,
            },
        ]
    )
    database_path = tmp_path / "warehouse.db"

    counts = load_warehouse(stores, products, transactions, database_path)

    assert counts == {
        "dim_date": 3,
        "dim_store": 1,
        "dim_product": 1,
        "fact_sales": 2,
    }
    assert load_warehouse(stores, products, transactions, database_path) == counts
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute(
            "SELECT full_date FROM dim_date ORDER BY date_key"
        ).fetchall() == [
            ("2026-01-01",),
            ("2026-01-02",),
            ("2026-01-03",),
        ]
        assert connection.execute(
            "SELECT catalog_unit_price_cents, has_price_conflict, price_candidates "
            "FROM dim_product"
        ).fetchone() == (None, 1, "[14161,15011]")
        assert connection.execute(
            "SELECT store_name, store_name_candidates, store_name_conflict FROM dim_store"
        ).fetchone() == (None, '["Store One","Store 1"]', 1)
        assert connection.execute(
            "SELECT unit_price_cents, total_amount_cents, is_return "
            "FROM fact_sales ORDER BY transaction_id"
        ).fetchall() == [
            (14161, 28322, 0),
            (14161, -14161, 1),
        ]

    invalid_transactions = transactions.assign(quantity=[1.5, -1])
    with pytest.raises(ValueError, match="whole-number"):
        load_warehouse(
            stores,
            products,
            invalid_transactions,
            tmp_path / "fractional-quantity.db",
        )
