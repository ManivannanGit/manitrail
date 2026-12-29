"""
Money that only moved between the user's own accounts, including paying a card's bill

It's neither spending nor income, so rows marked here are left out of every total (COUNTED).
Each row's `transfer` column says why:
  'auto'    found by the rules below; worked out again after every import
  'manual'  the user said it's a transfer
  'no'      the user said it isn't; the rules leave it alone
  'maybe'   looks like one, but could be chance: it still counts until the user says otherwise
  NULL      not a transfer

`transfer_peer` is the other half's row id, when that half is in a statement too.

A row is only marked 'auto' on real evidence: both halves carry the same bank reference, or a
card bill payment meets its card's statement, or Google Pay itself calls it a self transfer. The same amount leaving one account and reaching
another around the same day is only a 'maybe': rent and a refund can match by chance.
"""

import re
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional, Set

CARD_CATEGORY = 'Credit Cards'

# SQL for the rows totals are made of
COUNTED = "is_excluded = 0 AND COALESCE(transfer, '') NOT IN ('auto', 'manual')"

SELF_TRANSFER = 'Self transfer to'  # how Google Pay words a transfer to the user's own account

TRANSFER_DAYS = 3        # a bank transfer reaches the other account within this
CARD_DAYS = 5            # card payments can take longer to show up
MIN_MAYBE_PAISE = 100_00  # below this, equal amounts are too common to be worth asking about

_REFERENCE = re.compile(r'(?<!\d)\d{12}(?!\d)')
_CARD_PAYMENT = re.compile(
    r'PAYMENT\s*(?:RECEIVED|RECD)|(?:AUTOPAY|AUTO\s*DEBIT|BBPS|NETBANKING|NEFT|IMPS|UPI)\s*(?:CC\s*)?PAYMENT', re.IGNORECASE
)


def is_self_transfer(row) -> bool:
    return row['source'] == 'gpay' and row['narration'].startswith(SELF_TRANSFER)


def keep_self_transfer(cursor, row_id: int):
    """The bank's row for a Google Pay self transfer doesn't say it is one, so record it; the user's 'no' wins"""
    cursor.execute("UPDATE transactions SET transfer = 'manual' WHERE id = ? AND COALESCE(transfer, '') <> 'no'", (row_id,))


def account_key(account: Optional[str]) -> Optional[tuple]:
    """'HDFC Bank 6722' -> ('hdfc', '6722'): the bank's first word and the last 4 digits"""
    digits = re.sub(r'\D', '', account or '')
    words = (account or '').split()
    return (words[0].lower(), digits[-4:]) if words and len(digits) >= 4 else None


def _references(row: Dict) -> Set[str]:
    """The 12-digit references (UPI, IMPS) that both banks print for one transfer"""
    ref = (row['ref_no'] or '').strip().lstrip('0')
    found = set(_REFERENCE.findall(row['narration'] or ''))
    found.update(r for r in (ref, row['upi_id']) if r and re.fullmatch(r'\d{12}', r))
    return found


def _days_apart(a: Dict, b: Dict) -> int:
    return abs((date.fromisoformat(a['date']) - date.fromisoformat(b['date'])).days)


def _pays_card(row: Dict, cards: Set[tuple]) -> bool:
    """A bank row whose narration names an imported card: 'CC 000541919XXXXXX9034 AUTOPAY'"""
    endings = set(re.findall(r'[Xx*]{2,}(\d{4})(?!\d)', row['narration'] or ''))
    return row['category'] == CARD_CATEGORY and any(ending in endings for _, ending in cards)


def relink(cursor) -> Dict[str, int]:
    """Work out transfers again over all rows, leaving what the user decided alone"""
    # A 'manual' row matched to a half found by the rules is matched afresh too
    cursor.execute("""
        UPDATE transactions SET transfer_peer = NULL WHERE transfer = 'manual'
        AND transfer_peer IN (SELECT id FROM transactions WHERE transfer IN ('auto', 'maybe'))
    """)
    cursor.execute("UPDATE transactions SET transfer = NULL, transfer_peer = NULL WHERE transfer IN ('auto', 'maybe')")
    cards = {
        account_key(r['account'])
        for r in cursor.execute("SELECT DISTINCT account FROM statement_coverage WHERE kind = 'card'")
    }
    rows = [dict(r) for r in cursor.execute("""
        SELECT id, date, source, narration, ref_no, upi_id, account, amount_paise, txn_type, category, transfer
        FROM transactions
        WHERE is_excluded = 0 AND (transfer IS NULL OR (transfer = 'manual' AND transfer_peer IS NULL))
        ORDER BY date, id
    """)]
    debits = defaultdict(list)
    for row in rows:
        row['key'] = account_key(row['account'])
        row['refs'] = _references(row)
        row['is_card'] = row['key'] in cards
        if row['txn_type'] == 'debit' and row['key']:
            debits[row['amount_paise']].append(row)

    marks = {}  # row id -> (transfer, peer id)
    credits = [r for r in rows if r['txn_type'] == 'credit' and r['key']]

    def candidates(credit) -> List[Dict]:
        within = CARD_DAYS if credit['is_card'] else TRANSFER_DAYS
        found = [
            d for d in debits[credit['amount_paise']]
            if d['id'] not in marks and d['key'] != credit['key'] and not d['is_card'] and _days_apart(d, credit) <= within
        ]
        return sorted(found, key=lambda d: _days_apart(d, credit))

    def pair(state, debit, credit):
        if 'manual' in (debit['transfer'], credit['transfer']):
            state = 'auto'  # the user already said one half is a transfer
        marks[debit['id']] = (state, credit['id'])
        marks[credit['id']] = (state, debit['id'])

    # 1. The same reference on both sides
    for credit in credits:
        match = next((d for d in candidates(credit) if d['refs'] & credit['refs']), None)
        if match:
            pair('auto', match, credit)

    # 2. A card bill payment and the card statement's record of receiving it
    for credit in credits:
        if credit['id'] in marks or not credit['is_card']:
            continue
        match = next((d for d in candidates(credit) if d['category'] == CARD_CATEGORY), None)
        if match:
            pair('auto', match, credit)
        elif _CARD_PAYMENT.search(credit['narration'] or ''):
            marks[credit['id']] = ('auto', None)  # paid from an account that isn't imported
    for row in rows:
        if row['id'] not in marks and row['txn_type'] == 'debit' and _pays_card(row, cards):
            marks[row['id']] = ('auto', None)  # its card statement isn't out yet

    for row in rows:
        if row['id'] not in marks and is_self_transfer(row):
            marks[row['id']] = ('auto', None)  # the other account isn't imported

    # 3. Only the amount and date agree, and nothing else could be the other half
    open_credits = [c for c in credits if c['id'] not in marks and not c['is_card'] and c['amount_paise'] >= MIN_MAYBE_PAISE]
    options = {c['id']: candidates(c) for c in open_credits}
    times_wanted = defaultdict(int)
    for found in options.values():
        for d in found:
            times_wanted[d['id']] += 1
    for credit in open_credits:
        found = options[credit['id']]
        if len(found) == 1 and times_wanted[found[0]['id']] == 1:
            pair('maybe', found[0], credit)

    cursor.executemany(
        "UPDATE transactions SET transfer = CASE WHEN transfer = 'manual' THEN transfer ELSE ? END, transfer_peer = ? WHERE id = ?",
        [(state, peer, row_id) for row_id, (state, peer) in marks.items()],
    )
    states = [state for state, _ in marks.values()]
    return {'transfers': states.count('auto'), 'maybe_transfers': states.count('maybe')}


def set_transfer(cursor, row_id: int, is_transfer: bool) -> bool:
    """The user's answer for a row, and for its other half if there is one; False if no such row"""
    row = cursor.execute("SELECT transfer_peer FROM transactions WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        return False
    state = 'manual' if is_transfer else 'no'
    for target in filter(None, (row_id, row['transfer_peer'])):
        cursor.execute("UPDATE transactions SET transfer = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (state, target))
    return True
