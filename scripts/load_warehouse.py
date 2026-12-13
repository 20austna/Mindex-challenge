"""Load cleaned challenge datasets into a SQLite star-schema warehouse."""

import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

if __package__:
    from scripts.money import to_cents
else:
    from money import to_cents

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLEAN_DATA_DIR = PROJECT_ROOT / "output" / "cleaned"
WAREHOUSE_PATH = PROJECT_ROOT / "output" / "warehouse.db"
MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
WEEKDAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def _require_columns(df: pd.DataFrame, columns: tuple[str, ...], dataset: str) -> None:
    missing = [column for column in columns if column not in df.columns]
    if missing:
        raise ValueError(f"{dataset} is missing required columns: {missing}")


def _validate_unique_ids(df: pd.DataFrame, column: str, dataset: str) -> None:
    values = df[column].astype("string")
    if values.isna().any() or values.str.strip().eq("").any():
        raise ValueError(f"{dataset}.{column} contains a missing or blank value")
    if values.duplicated().any():
        raise ValueError(f"{dataset}.{column} contains duplicate values")


def _nullable_text(value: Any) -> str | None:
    if pd.isna(value):
        return None
    return str(value)


def _boolean_integer(value: Any, field: str) -> int:
    if pd.isna(value):
        raise ValueError(f"{field} contains a null flag")
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1"}:
            return 1
        if normalized in {"false", "0"}:
            return 0
        raise ValueError(f"{field} contains an invalid boolean value: {value!r}")
    return int(bool(value))


def _price_candidates_to_cents(value: Any) -> str:
    try:
        candidates = json.loads(str(value))
    except json.JSONDecodeError as error:
        raise ValueError("products.price_candidates must contain a JSON array") from error
    if not isinstance(candidates, list):
        raise ValueError("products.price_candidates must contain a JSON array")

    cents = [
        to_cents(candidate, field="products.price_candidates")
        for candidate in candidates
    ]
    return json.dumps(cents, separators=(",", ":"))


def _date_dimension_rows(start: date, end: date) -> list[tuple[Any, ...]]:
    rows = []
    current = start
    while current <= end:
        weekday = current.weekday()
        rows.append(
            (
                int(current.strftime("%Y%m%d")),
                current.isoformat(),
                current.year,
                (current.month - 1) // 3 + 1,
                current.month,
                MONTH_NAMES[current.month - 1],
                current.day,
                weekday + 1,
                WEEKDAY_NAMES[weekday],
                int(weekday >= 5),
            )
        )
        current += timedelta(days=1)
    return rows


def _create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS dim_date (
            date_key INTEGER PRIMARY KEY,
            full_date TEXT NOT NULL UNIQUE,
            year INTEGER NOT NULL,
            quarter INTEGER NOT NULL CHECK (quarter BETWEEN 1 AND 4),
            month INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
            month_name TEXT NOT NULL,
            day_of_month INTEGER NOT NULL CHECK (day_of_month BETWEEN 1 AND 31),
            day_of_week INTEGER NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),
            day_name TEXT NOT NULL,
            is_weekend INTEGER NOT NULL CHECK (is_weekend IN (0, 1))
        );

        CREATE TABLE IF NOT EXISTS dim_store (
            store_key INTEGER PRIMARY KEY,
            store_id TEXT NOT NULL UNIQUE,
            store_name TEXT,
            store_name_candidates TEXT NOT NULL,
            city TEXT NOT NULL,
            state TEXT NOT NULL,
            zip_code TEXT,
            zip_code_valid INTEGER NOT NULL CHECK (zip_code_valid IN (0, 1)),
            region TEXT NOT NULL,
            region_was_missing INTEGER NOT NULL CHECK (region_was_missing IN (0, 1)),
            store_name_conflict INTEGER NOT NULL CHECK (store_name_conflict IN (0, 1)),
            opened_date TEXT
        );

        CREATE TABLE IF NOT EXISTS dim_product (
            product_key INTEGER PRIMARY KEY,
            product_id TEXT NOT NULL UNIQUE,
            product_name TEXT NOT NULL,
            category TEXT NOT NULL,
            catalog_unit_price_cents INTEGER,
            supplier_id TEXT,
            category_was_missing INTEGER NOT NULL CHECK (category_was_missing IN (0, 1)),
            has_price_conflict INTEGER NOT NULL CHECK (has_price_conflict IN (0, 1)),
            price_candidates TEXT NOT NULL,
            has_zero_price INTEGER NOT NULL CHECK (has_zero_price IN (0, 1)),
            CHECK (catalog_unit_price_cents IS NOT NULL OR has_price_conflict = 1)
        );

        CREATE TABLE IF NOT EXISTS fact_sales (
            transaction_id TEXT PRIMARY KEY,
            date_key INTEGER NOT NULL REFERENCES dim_date(date_key),
            store_key INTEGER NOT NULL REFERENCES dim_store(store_key),
            product_key INTEGER NOT NULL REFERENCES dim_product(product_key),
            customer_id TEXT,
            quantity INTEGER NOT NULL CHECK (quantity != 0),
            unit_price_cents INTEGER NOT NULL,
            total_amount_cents INTEGER NOT NULL,
            has_amount_price_mismatch INTEGER NOT NULL
                CHECK (has_amount_price_mismatch IN (0, 1)),
            is_return INTEGER NOT NULL CHECK (is_return IN (0, 1)),
            CHECK (is_return = (quantity < 0)),
            CHECK (
                (quantity < 0 AND total_amount_cents < 0)
                OR (quantity > 0 AND total_amount_cents >= 0)
            )
        );

        CREATE INDEX IF NOT EXISTS idx_fact_sales_date ON fact_sales(date_key);
        CREATE INDEX IF NOT EXISTS idx_fact_sales_store ON fact_sales(store_key);
        CREATE INDEX IF NOT EXISTS idx_fact_sales_product ON fact_sales(product_key);
        CREATE INDEX IF NOT EXISTS idx_fact_sales_customer ON fact_sales(customer_id);
        """
    )


def _prepare_schema(connection: sqlite3.Connection) -> None:
    required_columns = {
        "dim_store": {"store_name_candidates"},
        "dim_product": {"catalog_unit_price_cents"},
        "fact_sales": {"unit_price_cents", "total_amount_cents"},
    }
    existing_tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    has_existing_schema = any(table in existing_tables for table in required_columns)
    if has_existing_schema:
        schema_is_current = True
        for table, required in required_columns.items():
            columns = {
                row[1]
                for row in connection.execute(f"PRAGMA table_info({table})")
            }
            if not required.issubset(columns):
                schema_is_current = False
                break
        if not schema_is_current:
            for table in ("fact_sales", "dim_product", "dim_store", "dim_date"):
                connection.execute(f"DROP TABLE IF EXISTS {table}")

    _create_schema(connection)


def load_warehouse(
    stores: pd.DataFrame,
    products: pd.DataFrame,
    transactions: pd.DataFrame,
    database_path: Path | str = WAREHOUSE_PATH,
) -> dict[str, int]:
    _require_columns(
        stores,
        (
            "store_id",
            "store_name",
            "city",
            "state",
            "zip_code",
            "zip_code_valid",
            "region",
            "region_was_missing",
            "store_name_conflict",
            "opened_date",
        ),
        "stores",
    )
    _require_columns(
        products,
        (
            "product_id",
            "product_name",
            "category",
            "unit_price",
            "supplier_id",
            "category_was_missing",
            "has_price_conflict",
            "price_candidates",
            "has_zero_price",
        ),
        "products",
    )
    _require_columns(
        transactions,
        (
            "transaction_id",
            "transaction_date",
            "store_id",
            "product_id",
            "customer_id",
            "quantity",
            "unit_price",
            "total_amount",
            "has_amount_price_mismatch",
            "is_return",
        ),
        "transactions",
    )
    _validate_unique_ids(stores, "store_id", "stores")
    _validate_unique_ids(products, "product_id", "products")
    _validate_unique_ids(transactions, "transaction_id", "transactions")
    quantities = pd.to_numeric(transactions["quantity"], errors="raise")
    if quantities.isna().any() or not quantities.mod(1).eq(0).all():
        raise ValueError("transactions quantity must contain whole-number values")
    if transactions.empty:
        raise ValueError("transactions is empty; refusing to build an empty warehouse")

    transaction_dates = pd.to_datetime(
        transactions["transaction_date"],
        format="%Y-%m-%d",
        errors="raise",
    ).dt.date
    start_date = min(transaction_dates)
    end_date = max(transaction_dates)
    date_rows = _date_dimension_rows(start_date, end_date)
    date_keys = {
        row[1]: row[0]
        for row in date_rows
    }

    store_ids = set(stores["store_id"].astype(str))
    product_ids = set(products["product_id"].astype(str))
    if not transactions["store_id"].astype(str).isin(store_ids).all():
        raise ValueError("transactions contains a store_id absent from stores")
    if not transactions["product_id"].astype(str).isin(product_ids).all():
        raise ValueError("transactions contains a product_id absent from products")

    database_path = Path(database_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            _prepare_schema(connection)
            connection.execute("DELETE FROM fact_sales")
            connection.execute("DELETE FROM dim_product")
            connection.execute("DELETE FROM dim_store")
            connection.execute("DELETE FROM dim_date")

            connection.executemany(
                """
                INSERT INTO dim_date (
                    date_key, full_date, year, quarter, month, month_name,
                    day_of_month, day_of_week, day_name, is_weekend
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                date_rows,
            )

            for _, row in stores.iterrows():
                connection.execute(
                    """
                    INSERT INTO dim_store (
                        store_id, store_name, store_name_candidates, city, state,
                        zip_code, zip_code_valid, region, region_was_missing,
                        store_name_conflict, opened_date
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(row["store_id"]),
                        _nullable_text(row["store_name"]),
                        str(row["store_name_candidates"]),
                        str(row["city"]),
                        str(row["state"]),
                        _nullable_text(row["zip_code"]),
                        _boolean_integer(row["zip_code_valid"], "zip_code_valid"),
                        str(row["region"]),
                        _boolean_integer(row["region_was_missing"], "region_was_missing"),
                        _boolean_integer(row["store_name_conflict"], "store_name_conflict"),
                        _nullable_text(row["opened_date"]),
                    ),
                )

            for _, row in products.iterrows():
                connection.execute(
                    """
                    INSERT INTO dim_product (
                        product_id, product_name, category, catalog_unit_price_cents,
                        supplier_id, category_was_missing, has_price_conflict,
                        price_candidates, has_zero_price
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(row["product_id"]),
                        str(row["product_name"]),
                        str(row["category"]),
                        (
                            None
                            if pd.isna(row["unit_price"])
                            else to_cents(
                                row["unit_price"],
                                field="products.unit_price",
                            )
                        ),
                        _nullable_text(row["supplier_id"]),
                        _boolean_integer(row["category_was_missing"], "category_was_missing"),
                        _boolean_integer(row["has_price_conflict"], "has_price_conflict"),
                        _price_candidates_to_cents(row["price_candidates"]),
                        _boolean_integer(row["has_zero_price"], "has_zero_price"),
                    ),
                )

            store_keys = {
                store_id: store_key
                for store_key, store_id in connection.execute(
                    "SELECT store_key, store_id FROM dim_store"
                )
            }
            product_keys = {
                product_id: product_key
                for product_key, product_id in connection.execute(
                    "SELECT product_key, product_id FROM dim_product"
                )
            }
            for _, row in transactions.iterrows():
                transaction_date = datetime.strptime(
                    str(row["transaction_date"]),
                    "%Y-%m-%d",
                ).date()
                quantity = int(row["quantity"])
                unit_price_cents = to_cents(
                    row["unit_price"],
                    field="transactions.unit_price",
                )
                total_amount_cents = to_cents(
                    row["total_amount"],
                    field="transactions.total_amount",
                )
                is_return = _boolean_integer(row["is_return"], "is_return")
                if is_return != int(quantity < 0):
                    raise ValueError(
                        f"transaction {row['transaction_id']} has an inconsistent return flag"
                    )

                connection.execute(
                    """
                    INSERT INTO fact_sales (
                        transaction_id, date_key, store_key, product_key, customer_id,
                        quantity, unit_price_cents, total_amount_cents,
                        has_amount_price_mismatch, is_return
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(row["transaction_id"]),
                        date_keys[transaction_date.isoformat()],
                        store_keys[str(row["store_id"])],
                        product_keys[str(row["product_id"])],
                        _nullable_text(row["customer_id"]),
                        quantity,
                        unit_price_cents,
                        total_amount_cents,
                        _boolean_integer(
                            row["has_amount_price_mismatch"],
                            "has_amount_price_mismatch",
                        ),
                        is_return,
                    ),
                )

            violations = connection.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise RuntimeError(f"Warehouse foreign-key violations: {violations}")

            counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in ("dim_date", "dim_store", "dim_product", "fact_sales")
            }
    finally:
        connection.close()

    return counts


def main() -> None:
    stores = pd.read_csv(
        CLEAN_DATA_DIR / "stores.csv",
        dtype={"store_id": "string", "zip_code": "string"},
    )
    products = pd.read_csv(
        CLEAN_DATA_DIR / "products.csv",
        dtype={"product_id": "string", "unit_price": "string"},
    )
    transactions = pd.read_csv(
        CLEAN_DATA_DIR / "transactions.csv",
        dtype={
            "transaction_id": "string",
            "transaction_date": "string",
            "store_id": "string",
            "product_id": "string",
            "customer_id": "string",
            "unit_price": "string",
            "total_amount": "string",
        },
    )
    counts = load_warehouse(stores, products, transactions)
    print(f"SQLite warehouse written to {WAREHOUSE_PATH}")
    print("Loaded rows: " + ", ".join(f"{table}={count}" for table, count in counts.items()))


if __name__ == "__main__":
    main()
