"""
Money is stored and added up in whole paise, never as floats

Amounts are rupees in the statement readers and in the API (2350.50), and integer paise in
the database (235050). These are the only two places it changes from one to the other.
"""

from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Optional


def to_paise(rupees) -> Optional[int]:
    """2350.5, '2350.50' or Decimal('2350.50') -> 235050; None stays None"""
    if rupees is None:
        return None
    # str() first: Decimal(0.1) would carry the float's error along, Decimal('0.1') doesn't
    return int((Decimal(str(rupees)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def to_rupees(paise: Optional[int]) -> Optional[float]:
    """For showing only: a plain number for the screens (JSON has no decimal type)"""
    return None if paise is None else paise / 100


def in_rupees(row) -> Dict:
    """A stored transaction as the API gives it: 'amount' and 'balance' in rupees"""
    out = dict(row)
    out['amount'] = to_rupees(out.pop('amount_paise'))
    out['balance'] = to_rupees(out.pop('balance_paise'))
    return out
