from datetime import date, timedelta

import pandas as pd

from scripts.profile_data import _key_integrity, profile


def test_profile_reports_nulls_duplicates_numeric_and_mixed_dates() -> None:
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    df = pd.DataFrame(
        {
            "amount": ["$10.00", "-2.00", "$10.00", None],
            "transaction_date": ["2026-01-02", "03-01-2026", tomorrow, None],
            "note": ["same", "other", "same", "empty"],
            "zip_code": [938, 12345, 12345, 12345],
        }
    )

    result = profile(df, "sample")

    assert result["row_count"] == 4
    assert result["column_count"] == 4
    assert result["duplicate_row_count"] == 0
    assert result["columns"]["amount"]["null_count"] == 1
    assert result["columns"]["amount"]["null_percentage"] == 25.0
    assert result["columns"]["amount"]["numeric_stats"] == {
        "count": 3,
        "min": -2.0,
        "max": 10.0,
        "mean": 6.0,
        "zero_count": 0,
        "negative_count": 1,
    }
    assert result["columns"]["transaction_date"]["date_stats"]["future_date_count"] == 1
    assert result["columns"]["transaction_date"]["date_stats"]["min_date"] == "2026-01-02"
    assert "numeric_stats" not in result["columns"]["zip_code"]


def test_profile_handles_empty_dataframe_and_all_null_column() -> None:
    empty_result = profile(
        pd.DataFrame({"value": pd.Series(dtype="float64")}),
        "empty",
    )
    all_null_result = profile(pd.DataFrame({"value": [None, None]}), "all_null")

    assert empty_result["row_count"] == 0
    assert empty_result["column_count"] == 1
    assert empty_result["duplicate_row_count"] == 0
    assert empty_result["columns"]["value"]["null_percentage"] is None
    assert empty_result["columns"]["value"]["numeric_stats"] == {
        "count": 0,
        "min": None,
        "max": None,
        "mean": None,
        "zero_count": 0,
        "negative_count": 0,
    }
    assert all_null_result["columns"]["value"]["null_count"] == 2
    assert all_null_result["columns"]["value"]["null_percentage"] == 100.0


def test_profile_counts_exact_duplicate_rows_and_numeric_zeros() -> None:
    df = pd.DataFrame(
        {
            "amount": [0, 0, 4],
            "note": ["repeat", "repeat", "other"],
        }
    )

    result = profile(df, "duplicates")

    assert result["duplicate_row_count"] == 1
    assert result["columns"]["amount"]["numeric_stats"] == {
        "count": 3,
        "min": 0.0,
        "max": 4.0,
        "mean": 1.33,
        "zero_count": 2,
        "negative_count": 0,
    }


def test_key_integrity_reports_duplicate_groups_and_null_key_rows() -> None:
    df = pd.DataFrame({"store_id": ["S007", "S007", "S008", None, None]})

    result = _key_integrity(df, ("store_id",))

    assert result == {
        "key_columns": ["store_id"],
        "null_key_row_count": 2,
        "duplicate_key_group_count": 1,
        "rows_in_duplicate_key_groups": 2,
        "duplicate_keys": [{"key": {"store_id": "S007"}, "row_count": 2}],
    }
