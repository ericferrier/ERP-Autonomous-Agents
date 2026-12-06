from decimal import Decimal
from typing import Annotated

from pydantic import Field

# JSON numbers or strings are accepted; responses serialize as exact strings, e.g. "12.50".
MoneyInput = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]

_CENT = Decimal("0.01")


def to_cents(amount: Decimal) -> int:
    return int(amount * 100)


def from_cents(cents: int) -> Decimal:
    return (Decimal(cents) / 100).quantize(_CENT)
