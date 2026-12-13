import pandas as pd
import pytest

from scripts.clean_data import clean_products, clean_stores, clean_transactions


def test_clean_transactions_normalizes_values_and_flags_discounts_and_returns() -> None:
    transactions = pd.DataFrame(
        [
            {
                "transaction_id": "TX1",
                "transaction_date": "01/02/2026",
                "store_id": "S1",
                "product_id": "P1",
                "customer_id": None,
                "quantity": 2,
                "unit_price": 5.0,
                "total_amount": "$9.00",
            },
            {
                "transaction_id": "TX2",
                "transaction_date": "03-01-2026",
                "store_id": "S1",
                "product_id": "P1",
                "customer_id": "C1",
                "quantity": -1,
                "unit_price": 5.0,
                "total_amount": "-5.00",
            },
        ]
    )
    stores = pd.DataFrame({"store_id": ["S1"]})
    products = pd.DataFrame({"product_id": ["P1"]})

    cleaned, rejected, _ = clean_transactions(transactions, stores, products)

    assert rejected.empty
    assert cleaned["transaction_date"].tolist() == ["2026-01-02", "2026-01-03"]
    assert cleaned["total_amount"].tolist() == [9.0, -5.0]
    assert cleaned["has_amount_price_mismatch"].tolist() == [True, False]
    assert cleaned["is_return"].tolist() == [False, True]
    assert pd.isna(cleaned.loc[0, "customer_id"])


def test_clean_transactions_quarantines_duplicates_zero_qty_and_orphans() -> None:
    valid = {
        "transaction_id": "TX1",
        "transaction_date": "2026-01-01",
        "store_id": "S1",
        "product_id": "P1",
        "customer_id": "C1",
        "quantity": 1,
        "unit_price": 5.0,
        "total_amount": "5.00",
    }
    transactions = pd.DataFrame(
        [
            valid,
            valid.copy(),
            {**valid, "transaction_id": "TX2", "quantity": 0, "total_amount": "0.00"},
            {**valid, "transaction_id": "TX3", "store_id": "MISSING"},
            {**valid, "transaction_id": "TX4", "product_id": "MISSING"},
        ]
    )

    cleaned, rejected, issues = clean_transactions(
        transactions,
        pd.DataFrame({"store_id": ["S1"]}),
        pd.DataFrame({"product_id": ["P1"]}),
    )

    assert cleaned["transaction_id"].tolist() == ["TX1"]
    assert rejected["rejection_reason"].value_counts().to_dict() == {
        "exact_duplicate": 1,
        "zero_quantity": 1,
        "orphan_store": 1,
        "orphan_product": 1,
    }
    assert issues["rejected_transaction_rows"] == 4


def test_clean_transactions_quarantines_invalid_date_and_continues() -> None:
    valid = {
        "transaction_id": "TX1",
        "transaction_date": "2026-01-01",
        "store_id": "S1",
        "product_id": "P1",
        "customer_id": "C1",
        "quantity": 1,
        "unit_price": 5.0,
        "total_amount": "5.00",
    }
    invalid = {**valid, "transaction_id": "TX2", "transaction_date": " not-a-date "}

    cleaned, rejected, issues = clean_transactions(
        pd.DataFrame([valid, invalid]),
        pd.DataFrame({"store_id": ["S1"]}),
        pd.DataFrame({"product_id": ["P1"]}),
    )

    assert cleaned["transaction_id"].tolist() == ["TX1"]
    assert rejected["rejection_reason"].tolist() == ["invalid_transaction_date"]
    assert rejected["transaction_date"].isna().all()
    assert rejected["transaction_date_raw"].tolist() == [" not-a-date "]
    assert issues["invalid_transaction_date_rows_quarantined"] == 1


def test_clean_transactions_records_all_rejection_reasons_for_a_row() -> None:
    transaction = {
        "transaction_id": "TX1",
        "transaction_date": "not-a-date",
        "store_id": "MISSING_STORE",
        "product_id": "MISSING_PRODUCT",
        "customer_id": "C1",
        "quantity": 0,
        "unit_price": 5.0,
        "total_amount": "0.00",
    }

    cleaned, rejected, issues = clean_transactions(
        pd.DataFrame([transaction]),
        pd.DataFrame({"store_id": ["S1"]}),
        pd.DataFrame({"product_id": ["P1"]}),
    )

    assert cleaned.empty
    assert rejected.loc[0, "rejection_reason"] == "invalid_transaction_date"
    assert rejected.loc[0, "rejection_reasons"] == (
        '["invalid_transaction_date","zero_quantity",'
        '"orphan_store","orphan_product"]'
    )
    assert issues["rejected_transaction_rows"] == 1
    assert issues["rejection_issue_counts"] == {
        "exact_duplicate": 0,
        "invalid_transaction_date": 1,
        "zero_quantity": 1,
        "orphan_store": 1,
        "orphan_product": 1,
    }
    assert sum(issues["rejection_issue_counts"].values()) == 4


def test_clean_transactions_rejects_fractional_quantity() -> None:
    transaction = {
        "transaction_id": "TX1",
        "transaction_date": "2026-01-01",
        "store_id": "S1",
        "product_id": "P1",
        "customer_id": "C1",
        "quantity": 1.5,
        "unit_price": 5.0,
        "total_amount": "7.50",
    }

    with pytest.raises(ValueError, match="whole-number"):
        clean_transactions(
            pd.DataFrame([transaction]),
            pd.DataFrame({"store_id": ["S1"]}),
            pd.DataFrame({"product_id": ["P1"]}),
        )


def test_clean_transactions_compares_money_in_exact_cents() -> None:
    transaction = {
        "transaction_id": "TX1",
        "transaction_date": "2026-01-01",
        "store_id": "S1",
        "product_id": "P1",
        "customer_id": "C1",
        "quantity": 3,
        "unit_price": "0.10",
        "total_amount": "0.30",
    }

    cleaned, rejected, _ = clean_transactions(
        pd.DataFrame([transaction]),
        pd.DataFrame({"store_id": ["S1"]}),
        pd.DataFrame({"product_id": ["P1"]}),
    )

    assert rejected.empty
    assert cleaned.loc[0, "total_amount"] == 0.30
    assert not cleaned.loc[0, "has_amount_price_mismatch"]


def test_clean_transactions_rejects_sub_cent_amounts() -> None:
    transaction = {
        "transaction_id": "TX1",
        "transaction_date": "2026-01-01",
        "store_id": "S1",
        "product_id": "P1",
        "customer_id": "C1",
        "quantity": 1,
        "unit_price": "1.00",
        "total_amount": "1.001",
    }

    with pytest.raises(ValueError, match="whole cents"):
        clean_transactions(
            pd.DataFrame([transaction]),
            pd.DataFrame({"store_id": ["S1"]}),
            pd.DataFrame({"product_id": ["P1"]}),
        )


def test_clean_stores_and_products_resolve_known_reference_issues() -> None:
    stores = pd.DataFrame(
        [
            {
                "store_id": "S007",
                "store_name": "Downtown Rochester",
                "city": "Rochester",
                "state": "NY",
                "zip_code": "14604",
                "region": "Northeast",
                "opened_date": "2006-01-22",
            },
            {
                "store_id": "S007",
                "store_name": "Rochester Downtown",
                "city": "Rochester",
                "state": "NY",
                "zip_code": "14604",
                "region": "Northeast",
                "opened_date": "2006-01-22",
            },
            {
                "store_id": "S003",
                "store_name": "Greece Ridge Center",
                "city": "Greece",
                "state": "NY",
                "zip_code": "0938",
                "region": None,
                "opened_date": "2012-06-20",
            },
        ]
    )
    products = pd.DataFrame(
        [
            {
                "product_id": "P005",
                "product_name": "Product P005",
                "category": "Apparel",
                "unit_price": 10.0,
                "supplier_id": "SUP001",
            },
            {
                "product_id": "P005",
                "product_name": "Product P005",
                "category": "Apparel",
                "unit_price": 12.0,
                "supplier_id": "SUP001",
            },
            {
                "product_id": "P027",
                "product_name": "Product P027",
                "category": None,
                "unit_price": 0.0,
                "supplier_id": "SUP002",
            },
        ]
    )

    clean_store_rows, store_issues = clean_stores(stores)
    clean_product_rows, product_issues = clean_products(products)

    s007 = clean_store_rows.loc[clean_store_rows["store_id"] == "S007"].iloc[0]
    assert len(clean_store_rows) == 2
    assert pd.isna(s007["store_name"])
    assert s007["store_name_candidates"] == (
        '["Downtown Rochester","Rochester Downtown"]'
    )
    assert s007["store_name_conflict"]
    s003 = clean_store_rows.loc[clean_store_rows["store_id"] == "S003"].iloc[0]
    assert s003["region"] == "Unknown"
    assert not s003["zip_code_valid"]
    assert store_issues["duplicate_store_key_groups"] == 1

    p005 = clean_product_rows.loc[clean_product_rows["product_id"] == "P005"].iloc[0]
    p027 = clean_product_rows.loc[clean_product_rows["product_id"] == "P027"].iloc[0]
    assert len(clean_product_rows) == 2
    assert p005["has_price_conflict"]
    assert pd.isna(p005["unit_price"])
    assert p005["price_candidates"] == "[10.0,12.0]"
    assert p027["category"] == "Uncategorized"
    assert p027["has_zero_price"]
    assert product_issues["multiple_price_product_groups"] == 1
