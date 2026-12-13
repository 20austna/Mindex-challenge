"""Profile the raw challenge datasets and write a JSON quality report."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
from pandas.api.types import is_numeric_dtype

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"
REPORT_PATH = PROJECT_ROOT / "output" / "profiling_report.json"
DATE_FORMATS = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)
DATE_PATTERN = re.compile(r"^\d{1,4}[-/]\d{1,2}[-/]\d{1,4}")
NUMERIC_COLUMN_HINTS = ("amount", "price", "quantity", "revenue", "cost", "sales", "total")
KEY_COLUMNS = {
    "transactions": ("transaction_id",),
    "stores": ("store_id",),
}


def _is_date_column(name: str, values: pd.Series) -> bool:
    if "date" in name.lower() or "time" in name.lower():
        return True

    non_null = values.dropna().astype("string").str.strip()
    return not non_null.empty and non_null.map(
        lambda value: bool(DATE_PATTERN.match(value))
    ).all()


def parse_dates(values: pd.Series) -> pd.Series:
    text_values = values.astype("string").str.strip()
    parsed = pd.Series(pd.NaT, index=values.index, dtype="datetime64[ns]")

    for date_format in DATE_FORMATS:
        remaining = parsed.isna() & text_values.notna()
        if not remaining.any():
            break
        parsed.loc[remaining] = pd.to_datetime(
            text_values.loc[remaining], format=date_format, errors="coerce"
        )

    remaining = parsed.isna() & text_values.notna()
    if remaining.any():
        parsed.loc[remaining] = pd.to_datetime(
            text_values.loc[remaining], format="mixed", errors="coerce"
        )
    return parsed


def _numeric_values(name: str, values: pd.Series) -> pd.Series | None:
    lowered_name = name.lower()
    if lowered_name.endswith("_id") or "zip" in lowered_name or "postal" in lowered_name:
        return None

    if is_numeric_dtype(values.dtype):
        return pd.to_numeric(values, errors="coerce").dropna()

    if not any(hint in lowered_name for hint in NUMERIC_COLUMN_HINTS):
        return None

    cleaned = (
        values.astype("string")
        .str.strip()
        .str.replace(r"[$,]", "", regex=True)
    )
    numeric = pd.to_numeric(cleaned, errors="coerce")
    if numeric.notna().any():
        return numeric.dropna()
    return None


def _key_integrity(df: pd.DataFrame, key_columns: tuple[str, ...]) -> dict[str, Any]:
    missing_columns = [column for column in key_columns if column not in df.columns]
    if missing_columns:
        raise ValueError(f"Key columns not found in DataFrame: {missing_columns}")

    key_values = df.loc[:, key_columns]
    null_key_rows = key_values.isna().any(axis=1)
    key_counts = (
        key_values.loc[~null_key_rows]
        .groupby(list(key_columns), sort=True, dropna=False)
        .size()
    )
    duplicate_groups = [
        {
            "key": dict(zip(key_columns, key if isinstance(key, tuple) else (key,))),
            "row_count": int(row_count),
        }
        for key, row_count in key_counts[key_counts > 1].items()
    ]

    return {
        "key_columns": list(key_columns),
        "null_key_row_count": int(null_key_rows.sum()),
        "duplicate_key_group_count": len(duplicate_groups),
        "rows_in_duplicate_key_groups": sum(
            group["row_count"] for group in duplicate_groups
        ),
        "duplicate_keys": duplicate_groups,
    }


def profile(df: pd.DataFrame, name: str) -> dict[str, Any]:
    """Return row, column, duplicate, null, numeric, and date quality metrics."""
    row_count = len(df)
    column_profiles: dict[str, dict[str, Any]] = {}

    for column in df.columns:
        values = df[column]
        null_count = int(values.isna().sum())
        column_profile: dict[str, Any] = {
            "null_count": null_count,
            "null_percentage": round(null_count / row_count * 100, 2) if row_count else None,
        }

        if _is_date_column(str(column), values):
            dates = parse_dates(values)
            valid_dates = dates.dropna()
            today = pd.Timestamp(date.today())
            column_profile["date_stats"] = {
                "min_date": valid_dates.min().date().isoformat() if not valid_dates.empty else None,
                "max_date": valid_dates.max().date().isoformat() if not valid_dates.empty else None,
                "future_date_count": int((valid_dates.dt.normalize() > today).sum()),
            }
        else:
            numeric = _numeric_values(str(column), values)
            if numeric is not None:
                column_profile["numeric_stats"] = {
                    "count": int(numeric.count()),
                    "min": float(numeric.min()) if not numeric.empty else None,
                    "max": float(numeric.max()) if not numeric.empty else None,
                    "mean": round(float(numeric.mean()), 2) if not numeric.empty else None,
                    "zero_count": int((numeric == 0).sum()),
                    "negative_count": int((numeric < 0).sum()),
                }

        column_profiles[str(column)] = column_profile

    return {
        "name": name,
        "row_count": row_count,
        "column_count": len(df.columns),
        "duplicate_row_count": int(df.duplicated().sum()),
        "columns": column_profiles,
    }


def main() -> None:
    datasets = ("transactions", "stores", "products")
    report: dict[str, dict[str, Any]] = {}
    for dataset in datasets:
        df = pd.read_csv(
            RAW_DATA_DIR / f"{dataset}.csv",
            dtype={"zip_code": "string"} if dataset == "stores" else None,
        )
        dataset_profile = profile(df, dataset)
        if dataset in KEY_COLUMNS:
            dataset_profile["key_integrity"] = _key_integrity(
                df,
                KEY_COLUMNS[dataset],
            )
        report[dataset] = dataset_profile

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with REPORT_PATH.open("w", encoding="utf-8") as report_file:
        json.dump(report, report_file, indent=2, allow_nan=False)
        report_file.write("\n")
    print(f"Profiling report written to {REPORT_PATH}")


if __name__ == "__main__":
    main()
