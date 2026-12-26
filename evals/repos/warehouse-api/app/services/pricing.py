"""Prices for sales orders: a discount for big lines, rounded to cents."""

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
TIERS = [(100, Decimal("0.10")), (50, Decimal("0.05")), (10, Decimal("0.02"))]  # quantity at least, discount


def discount_for(quantity: int) -> Decimal:
    for at_least, rate in TIERS:
        if quantity >= at_least:
            return rate
    return Decimal("0")


def line_price(unit_price: Decimal, quantity: int) -> tuple[Decimal, Decimal]:
    """Returns the price of one unit after discount, and the line total."""
    unit = (unit_price * (1 - discount_for(quantity))).quantize(CENT, ROUND_HALF_UP)
    return unit, (unit * quantity).quantize(CENT, ROUND_HALF_UP)


def margin_percent(unit_cost: Decimal, unit_price: Decimal) -> Decimal:
    if unit_price == 0:
        return Decimal("0.0")
    return ((unit_price - unit_cost) / unit_price * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)
