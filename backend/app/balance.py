"""
Checking a statement adds up: opening balance + credits - debits = closing balance

Uses the opening and closing balances the statement prints, when its reader finds them, and the
balance printed after each row. The running balances also show where a row is missing or misread.
Everything is in paise, so "equal" means exactly equal.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional

from .money import to_paise, to_rupees


@dataclass(frozen=True)
class Summary:
    """The balances a statement prints for its whole period, in rupees (None if it doesn't)"""
    opening: Optional[object] = None
    closing: Optional[object] = None


def _signed(txn: Dict) -> int:
    paise = to_paise(txn['amount'])
    return paise if txn['txn_type'] == 'credit' else -paise


def _breaks(rows: List[Dict]) -> List[Dict]:
    """Rows whose balance doesn't follow from the row before"""
    found = []
    for before, row in zip(rows, rows[1:]):
        gap = to_paise(row['balance']) - (to_paise(before['balance']) + _signed(row))
        if gap:
            found.append({'date': row['date'], 'difference': to_rupees(gap)})
    return found


def check_balance(transactions: List[Dict], summary: Optional[Summary] = None) -> Dict:
    """
    {'status': 'ok' | 'mismatch' | 'not_checked', ...} for one statement's rows

    'printed' is True when both balances came from the statement's own summary. Without them only the
    running balances were compared, which can't show a missing first or last row.
    'not_checked' means the statement prints no balances to check against. On a mismatch,
    'difference' is closing minus expected, and 'breaks' the dates where the running balance jumps.
    """
    summary = summary or Summary()
    opening, closing = to_paise(summary.opening), to_paise(summary.closing)
    printed = opening is not None and closing is not None
    rows, breaks = list(transactions), []

    if rows and all(t.get('balance') is not None for t in rows):
        # Statements run oldest first or newest first; the right way round has fewer breaks
        breaks, backwards = _breaks(rows), _breaks(rows[::-1])
        if len(backwards) < len(breaks):
            rows, breaks = rows[::-1], backwards
        first_opening = to_paise(rows[0]['balance']) - _signed(rows[0])
        # What the statement prints wins: it shows up a missing first or last row
        opening = first_opening if opening is None else opening
        closing = to_paise(rows[-1]['balance']) if closing is None else closing

    if not rows or opening is None or closing is None:
        return {'status': 'not_checked'}

    credits = sum(_signed(t) for t in rows if t['txn_type'] == 'credit')
    debits = -sum(_signed(t) for t in rows if t['txn_type'] == 'debit')
    difference = closing - (opening + credits - debits)
    return {
        'status': 'mismatch' if difference or breaks else 'ok',
        'printed': printed,
        'opening': to_rupees(opening),
        'credits': to_rupees(credits),
        'debits': to_rupees(debits),
        'closing': to_rupees(closing),
        'difference': to_rupees(difference),
        'breaks': breaks[:10],
    }
