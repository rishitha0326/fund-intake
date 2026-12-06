"""Money is stored as integer cents. Convert at the edges with these helpers."""
from decimal import Decimal, InvalidOperation

_CENT = Decimal("0.01")


def to_cents(value: str | Decimal | int) -> int:
    """Convert "1234.56" or Decimal("1234.56") to 123456.

    Floats are refused because they already carry binary rounding error.
    Values with more than 2 decimal places (e.g. "1.005") raise ValueError.
    """
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"to_cents needs str, Decimal or int, got {type(value).__name__}")
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, int):
        d = Decimal(value)
    elif isinstance(value, str):
        try:
            d = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"not a valid amount: {value!r}") from None
    else:
        raise TypeError(f"to_cents needs str, Decimal or int, got {type(value).__name__}")

    if not d.is_finite():
        raise ValueError(f"not a finite amount: {value!r}")
    if d != d.quantize(_CENT):
        raise ValueError(f"more than 2 decimal places: {value!r}")
    return int(d.quantize(_CENT) * 100)


def from_cents(cents: int) -> Decimal:
    """Convert 123456 to Decimal("1234.56")."""
    if isinstance(cents, bool) or not isinstance(cents, int):
        raise TypeError(f"from_cents needs int, got {type(cents).__name__}")
    return Decimal(cents).scaleb(-2).quantize(_CENT)
