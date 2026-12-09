"""Formatting helpers for currency display."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

TWO_PLACES = Decimal("0.01")


def format_inr(amount: Decimal | int | float | str) -> str:
    """Format a monetary amount using Indian numbering (e.g., Rs 1,23,456.00)."""
    try:
        value = Decimal(str(amount)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid monetary amount: {amount!r}") from exc

    negative = value < Decimal("0")
    abs_str = f"{abs(value):.2f}"
    integer_part, decimal_part = abs_str.split(".")

    if len(integer_part) <= 3:
        grouped = integer_part
    else:
        last_three = integer_part[-3:]
        rest = integer_part[:-3]
        groups: list[str] = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        grouped = ",".join(reversed(groups)) + "," + last_three

    prefix = "-Rs " if negative else "Rs "
    return f"{prefix}{grouped}.{decimal_part}"
