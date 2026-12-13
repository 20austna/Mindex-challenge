"""Clean the raw challenge datasets and write validated CSV outputs."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

if __package__:
    from scripts.money import to_cents
    from scripts.profile_data import parse_dates
else:
    from money import to_cents
    from profile_data import parse_dates

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"
CLEAN_DATA_DIR = PROJECT_ROOT / "output" / "cleaned"
CLEANING_REPORT_PATH = PROJECT_ROOT / "output" / "cleaning_report.json"


def _require_columns(df: pd.DataFrame, columns: tuple[str, ...], dataset: str) -> None:
    missing = [column for column in columns if column not in df.columns]
    if missing:
        raise ValueError(f"{dataset} is missing required columns: {missing}")


def _serialize_store_name_candidates(values: pd.Series) -> str:
    candidates: list[str | None] = []
    for value in values:
        candidate = None if pd.isna(value) else str(value)
        if candidate not in candidates:
            candidates.append(candidate)
    return json.dumps(candidates, separators=(",", ":"))


def clean_stores(stores: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    _require_columns(
        stores,
        ("store_id", "store_name", "zip_code", "region"),
        "stores",
    )
    cleaned = stores.copy()
    cleaned["store_id"] = cleaned["store_id"].astype("string")
    if cleaned["store_id"].isna().any():
        raise ValueError("stores contains a null store_id")

    store_groups = cleaned.groupby("store_id", sort=False, dropna=False)
    group_sizes = store_groups.size()
    duplicate_groups = group_sizes[group_sizes > 1]
    store_name_conflict = store_groups["store_name"].transform(
        lambda values: values.nunique(dropna=False)
    ).gt(1)

    cleaned["store_name_conflict"] = store_name_conflict
    for column in cleaned.columns:
        if column in {"store_id", "store_name", "store_name_conflict"}:
            continue
        conflicting_attributes = (
            cleaned.groupby("store_id", sort=False, dropna=False)[column]
            .transform(lambda values: values.nunique(dropna=False))
            .gt(1)
        )
        if conflicting_attributes.any():
            raise ValueError(
                f"stores has unresolved conflicts in {column!r} for a repeated store_id"
            )

    cleaned["store_name_candidates"] = store_groups["store_name"].transform(
        _serialize_store_name_candidates
    )
    cleaned.loc[store_name_conflict, "store_name"] = pd.NA
    cleaned["zip_code"] = cleaned["zip_code"].astype("string")
    cleaned["zip_code_valid"] = cleaned["zip_code"].str.fullmatch(
        r"\d{5}",
        na=False,
    )
    cleaned["region_was_missing"] = cleaned["region"].isna()
    cleaned["region"] = cleaned["region"].fillna("Unknown")

    issue_counts = {
        "duplicate_store_key_groups": int(len(duplicate_groups)),
        "store_rows_collapsed": int((duplicate_groups - 1).sum()),
        "store_name_conflict_groups": int(
            cleaned.loc[store_name_conflict, "store_id"].nunique()
        ),
        "missing_region_rows": int(cleaned["region_was_missing"].sum()),
        "invalid_zip_rows": int((~cleaned["zip_code_valid"]).sum()),
    }

    cleaned = cleaned.drop_duplicates(subset=["store_id"], keep="first").reset_index(drop=True)
    if cleaned["store_id"].duplicated().any():
        raise ValueError("stores still contains duplicate store_id values after cleaning")
    return cleaned, issue_counts


def clean_products(products: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    _require_columns(
        products,
        ("product_id", "product_name", "category", "unit_price", "supplier_id"),
        "products",
    )
    source = products.copy()
    source["product_id"] = source["product_id"].astype("string")
    if source["product_id"].isna().any():
        raise ValueError("products contains a null product_id")

    exact_duplicate_rows = int(source.duplicated().sum())
    source = source.drop_duplicates(keep="first").copy()
    missing_category = source["category"].isna()
    source["category_was_missing"] = missing_category
    source["category"] = source["category"].fillna("Uncategorized")
    if source["unit_price"].isna().any():
        raise ValueError("products contains a null unit_price")
    source["unit_price_cents"] = source["unit_price"].map(
        lambda value: to_cents(value, field="products.unit_price")
    )

    non_price_columns = [
        column
        for column in source.columns
        if column not in {"product_id", "unit_price", "unit_price_cents"}
    ]
    grouped = source.groupby("product_id", sort=False, dropna=False)
    for column in non_price_columns:
        conflicts = grouped[column].nunique(dropna=False)
        if conflicts.gt(1).any():
            raise ValueError(
                f"products has unresolved conflicts in {column!r} for a repeated product_id"
            )

    rows: list[dict[str, Any]] = []
    multiple_price_groups = 0
    multiple_price_source_rows = 0
    zero_price_products = 0
    for product_id, group in grouped:
        row = group.iloc[0].to_dict()
        prices = sorted(int(value) for value in group["unit_price_cents"].unique())
        has_price_conflict = len(prices) > 1
        has_zero_price = 0 in prices
        if has_price_conflict:
            multiple_price_groups += 1
            multiple_price_source_rows += len(group)
        if has_zero_price:
            zero_price_products += 1

        row["product_id"] = product_id
        row.pop("unit_price_cents")
        row["unit_price"] = pd.NA if has_price_conflict else prices[0] / 100
        row["has_price_conflict"] = has_price_conflict
        row["price_candidates"] = json.dumps(
            [price / 100 for price in prices],
            separators=(",", ":"),
        )
        row["has_zero_price"] = has_zero_price
        rows.append(row)

    cleaned = pd.DataFrame(rows)
    cleaned["unit_price"] = pd.array(cleaned["unit_price"], dtype="Float64")
    cleaned = cleaned.reset_index(drop=True)
    if cleaned["product_id"].duplicated().any():
        raise ValueError("products still contains duplicate product_id values after cleaning")

    issue_counts = {
        "exact_duplicate_rows_removed": exact_duplicate_rows,
        "missing_category_rows": int(missing_category.sum()),
        "multiple_price_product_groups": multiple_price_groups,
        "multiple_price_source_rows": multiple_price_source_rows,
        "zero_price_products": zero_price_products,
        "clean_product_rows": len(cleaned),
    }
    return cleaned, issue_counts


def clean_transactions(
    transactions: pd.DataFrame,
    stores: pd.DataFrame,
    products: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    required = (
        "transaction_id",
        "transaction_date",
        "store_id",
        "product_id",
        "customer_id",
        "quantity",
        "unit_price",
        "total_amount",
    )
    _require_columns(transactions, required, "transactions")
    source = transactions.copy().reset_index(drop=True)
    exact_duplicate = source.duplicated(keep="first")
    required_non_nullable = [
        column for column in required
        if column not in {"customer_id", "transaction_date"}
    ]
    if source[required_non_nullable].isna().any().any():
        raise ValueError("transactions contains nulls in required transaction fields")

    raw_dates = source["transaction_date"].astype("string")
    original_dates = raw_dates.str.strip()
    iso_date_mask = original_dates.str.fullmatch(r"\d{4}-\d{2}-\d{2}", na=False)
    parsed_dates = parse_dates(source["transaction_date"])
    invalid_date = parsed_dates.isna()
    source["transaction_date_raw"] = raw_dates
    source["transaction_date"] = parsed_dates.dt.strftime("%Y-%m-%d")

    original_amounts = source["total_amount"].astype("string").str.strip()
    currency_formatted = original_amounts.str.startswith("$", na=False)
    amount_cents = original_amounts.map(
        lambda value: to_cents(value, field="transactions.total_amount")
    )
    unit_price_cents = source["unit_price"].map(
        lambda value: to_cents(value, field="transactions.unit_price")
    )
    quantity = pd.to_numeric(source["quantity"], errors="raise")
    if quantity.isna().any() or not quantity.mod(1).eq(0).all():
        raise ValueError("transactions quantity must contain whole-number values")
    source["quantity"] = quantity.astype("int64")
    source["total_amount"] = amount_cents.map(lambda value: value / 100)
    source["unit_price"] = unit_price_cents.map(lambda value: value / 100)

    zero_quantity = source["quantity"].eq(0)
    orphan_store = ~source["store_id"].isin(stores["store_id"])
    orphan_product = ~source["product_id"].isin(products["product_id"])

    expected_amount_cents = source["quantity"] * unit_price_cents
    source["has_amount_price_mismatch"] = amount_cents.ne(expected_amount_cents)
    negative_quantity = source["quantity"].lt(0)
    negative_amount = amount_cents.lt(0)
    if negative_quantity.ne(negative_amount).any():
        raise ValueError("transactions contains inconsistent return quantity and amount signs")
    source["is_return"] = negative_quantity

    rejection_rules = (
        ("exact_duplicate", exact_duplicate),
        ("invalid_transaction_date", invalid_date),
        ("zero_quantity", zero_quantity),
        ("orphan_store", orphan_store),
        ("orphan_product", orphan_product),
    )
    row_reasons = pd.Series(
        [
            [
                reason
                for reason, mask in rejection_rules
                if bool(mask.iloc[position])
            ]
            for position in range(len(source))
        ],
        index=source.index,
        dtype="object",
    )
    primary_reason = row_reasons.map(
        lambda reasons: reasons[0] if reasons else pd.NA
    ).astype("string")

    rejected_mask = primary_reason.notna()
    rejected = source.loc[rejected_mask].copy()
    rejected["rejection_reason"] = primary_reason.loc[rejected_mask]
    rejected["rejection_reasons"] = row_reasons.loc[rejected_mask].map(
        lambda reasons: json.dumps(reasons, separators=(",", ":"))
    )
    cleaned = (
        source.loc[~rejected_mask]
        .drop(columns=["transaction_date_raw"])
        .copy()
        .reset_index(drop=True)
    )
    rejected = rejected.reset_index(drop=True)

    if cleaned["transaction_date"].isna().any():
        raise ValueError("cleaned transactions contains an unnormalized transaction_date")
    if cleaned["transaction_id"].duplicated().any():
        raise ValueError(
            "transactions contains repeated transaction_id values that are not exact duplicate rows"
        )
    if not cleaned["store_id"].isin(stores["store_id"]).all():
        raise ValueError("cleaned transactions contains an unknown store_id")
    if not cleaned["product_id"].isin(products["product_id"]).all():
        raise ValueError("cleaned transactions contains an unknown product_id")

    rejection_issue_counts = {
        reason: int(sum(reason in reasons for reasons in row_reasons))
        for reason, _ in rejection_rules
    }
    issue_counts: dict[str, Any] = {
        "mixed_date_format_rows": int((~iso_date_mask & ~invalid_date).sum()),
        "invalid_transaction_date_rows_quarantined": rejection_issue_counts[
            "invalid_transaction_date"
        ],
        "currency_formatted_amount_rows": int(currency_formatted.sum()),
        "exact_duplicate_rows_removed": rejection_issue_counts["exact_duplicate"],
        "amount_price_mismatch_rows_flagged": int(source["has_amount_price_mismatch"].sum()),
        "guest_transactions_preserved": int(cleaned["customer_id"].isna().sum()),
        "return_transactions_preserved": int(cleaned["is_return"].sum()),
        "future_transaction_rows": int(
            (
                parsed_dates.loc[parsed_dates.notna()].dt.date > date.today()
            ).sum()
        ),
        "rejection_issue_counts": rejection_issue_counts,
        "rejected_transaction_rows": len(rejected),
        "clean_transaction_rows": len(cleaned),
    }
    return cleaned, rejected, issue_counts


def main() -> None:
    transactions = pd.read_csv(
        RAW_DATA_DIR / "transactions.csv",
        dtype={
            "transaction_id": "string",
            "transaction_date": "string",
            "store_id": "string",
            "product_id": "string",
            "customer_id": "string",
            "total_amount": "string",
        },
    )
    stores = pd.read_csv(
        RAW_DATA_DIR / "stores.csv",
        dtype={"store_id": "string", "zip_code": "string"},
    )
    products = pd.read_csv(
        RAW_DATA_DIR / "products.csv",
        dtype={"product_id": "string", "unit_price": "string"},
    )

    cleaned_stores, store_issues = clean_stores(stores)
    cleaned_products, product_issues = clean_products(products)
    cleaned_transactions, rejected_transactions, transaction_issues = clean_transactions(
        transactions,
        cleaned_stores,
        cleaned_products,
    )

    CLEAN_DATA_DIR.mkdir(parents=True, exist_ok=True)
    cleaned_stores.to_csv(CLEAN_DATA_DIR / "stores.csv", index=False)
    cleaned_products.to_csv(CLEAN_DATA_DIR / "products.csv", index=False)
    cleaned_transactions.to_csv(CLEAN_DATA_DIR / "transactions.csv", index=False)
    rejected_transactions.to_csv(
        CLEAN_DATA_DIR / "rejected_transactions.csv",
        index=False,
    )

    report = {
        "stores": store_issues,
        "products": product_issues,
        "transactions": transaction_issues,
    }
    with CLEANING_REPORT_PATH.open("w", encoding="utf-8") as report_file:
        json.dump(report, report_file, indent=2, allow_nan=False)
        report_file.write("\n")
    print(f"Cleaned datasets written to {CLEAN_DATA_DIR}")
    print(f"Cleaning report written to {CLEANING_REPORT_PATH}")


if __name__ == "__main__":
    main()
