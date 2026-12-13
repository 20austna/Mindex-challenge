"""Helpers for exact currency conversion."""

from decimal import Decimal, InvalidOperation
from typing import Any


def to_cents(value: Any, *, field: str) -> int:
    """Convert a dollar value to exact integer cents without rounding."""
    try:
        amount = Decimal(str(value).strip().replace("$", "").replace(",", ""))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} contains an invalid amount: {value!r}") from None

    if not amount.is_finite():
        raise ValueError(f"{field} contains a non-finite amount: {value!r}")

    cents = amount * 100
    if cents != cents.to_integral_value():
        raise ValueError(
            f"{field} cannot be represented as whole cents: {value!r}"
        )
    return int(cents)
