"""Tests for frontend formatting and date-range helpers."""

import datetime
from decimal import Decimal

import pytest

from frontend.app import resolve_date_range
from frontend.formatting import format_inr


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (0, "Rs 0.00"),
        (5, "Rs 5.00"),
        (999, "Rs 999.00"),
        (1000, "Rs 1,000.00"),
        (12345, "Rs 12,345.00"),
        (123456, "Rs 1,23,456.00"),
        ("1234567.89", "Rs 12,34,567.89"),
        (Decimal("10000000"), "Rs 1,00,00,000.00"),
        (-123456, "-Rs 1,23,456.00"),
    ],
)
def test_format_inr_indian_grouping(raw_value: object, expected: str) -> None:
    """Monetary values are formatted with Indian comma grouping and Rs prefix."""
    assert format_inr(raw_value) == expected  # type: ignore[arg-type]


def test_resolve_date_range_presets() -> None:
    """Dashboard date range presets resolve expected inclusive dates."""
    wednesday = datetime.date(2026, 12, 9)
    assert resolve_date_range("This week", today=wednesday) == (
        datetime.date(2026, 12, 7),
        wednesday,
    )
    assert resolve_date_range("This month", today=wednesday) == (
        datetime.date(2026, 12, 1),
        wednesday,
    )
    assert resolve_date_range("Last 30 days", today=wednesday) == (
        datetime.date(2026, 11, 10),
        wednesday,
    )
