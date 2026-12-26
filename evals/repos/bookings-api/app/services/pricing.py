"""Price rules: Friday and Saturday nights cost 15% more; stays of 7+ nights get 10% off."""
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

WEEKEND = {4, 5}  # Friday, Saturday
CENT = Decimal("0.01")


def stay_total(nightly_rate: Decimal, check_in: date, check_out: date) -> Decimal:
    nights = (check_out - check_in).days
    total = Decimal(0)
    for offset in range(nights):
        night = check_in + timedelta(days=offset)
        total += nightly_rate * Decimal("1.15") if night.weekday() in WEEKEND else nightly_rate
    if nights >= 7:
        total *= Decimal("0.9")
    return total.quantize(CENT, rounding=ROUND_HALF_UP)
