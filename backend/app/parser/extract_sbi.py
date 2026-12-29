"""
SBI statement reader: the PDF e-statement ("Transaction Reference" table)

Cover pages come first; the transactions are in a later page's table:

    XXXXXXX1234
    Date      Transaction Reference            Ref.No./Chq.No.   Credit    Debit   Balance
    ... Opening Balance on 01-09-26: 9999.99
    02-09-26  UPI/DR/600000000001/SHOP/BANK/...       -              0    450.00   9549.99
              a long description is centred on
    03-09-26                                          -          75.00         0   9624.99
              its row: lines above and below
    ... Closing Balance on 30-09-26: 9624.99

Amounts are right-aligned under their headings, so a number's right edge says which column it's in.
Built from a masked layout (tools/mask_layout.py), never from a real statement.
"""

import logging
import re
from datetime import datetime
from typing import Dict, List, Optional

import pdfplumber

from ..balance import Summary
from ..categorizer.rules import categorize_transaction
from .merchant import detect_transaction_type, extract_merchant_name, is_p2p_transfer
from .rows import Rows

logger = logging.getLogger(__name__)

BANK = 'State Bank of India'   # as Google Pay names it, so its payments match up

HEADING = ('date', 'transaction', 'reference', 'ref.no./chq.no.', 'credit', 'debit', 'balance')
DATE = re.compile(r'^\d{2}-\d{2}-\d{2}$')
AMOUNT = re.compile(r'^-?[\d,]+(?:\.\d{1,2})?$')
ACCOUNT = re.compile(r'^[Xx*]{4,}(\d{4})$')
PRINTED_BALANCE = re.compile(r'(\d{2}-\d{2}-\d{2})\s*:\s*(-?[\d,]+\.\d{2})')
UPI = re.compile(r'\bUPI/(?:DR|CR)/(\d{12})\b')
REFERENCE = re.compile(r'\b(?:UPI/(?:DR|CR)|IMPS)/(\d{12})\b')

SAME_LINE = 3        # points
DESCRIPTION_REACH = 30   # how far a description's lines can be from their row


def extract_sbi_transactions(pdf_path: str, progress_callback=None, password: str = '') -> Rows:
    transactions = Rows()
    columns = None
    account = None
    balances = []   # printed "... on dd-mm-yy: amount" lines, in order

    with pdfplumber.open(pdf_path, password=password) as pdf:
        total = len(pdf.pages)
        for number, page in enumerate(pdf.pages, 1):
            if progress_callback:
                progress_callback(number, total, len(transactions), f"Scanning page {number}/{total}...")

            rows, texts = [], []   # rows of the table, and description lines around them
            for top, words in _lines(page):
                alone = ACCOUNT.match(words[0]['text']) if len(words) == 1 else None
                if alone:
                    account = alone.group(1)
                    continue
                heading = _columns(words)
                if heading:
                    columns = heading
                    if account and account not in transactions.accounts:
                        transactions.accounts.append(account)
                    continue
                if not columns:
                    continue

                row = _row(words, columns)
                if row:
                    rows.append({**row, 'top': top})
                    continue
                printed = PRINTED_BALANCE.search(' '.join(w['text'] for w in words))
                if printed:
                    balances.append(printed.groups())
                elif words[0]['x0'] >= columns['date'] and words[-1]['x1'] <= columns['ref']:
                    texts.append((top, ' '.join(w['text'] for w in words)))

            for top, text in texts:
                nearest = min(rows, key=lambda r: abs(r['top'] - top), default=None)
                if nearest and abs(nearest['top'] - top) <= DESCRIPTION_REACH:
                    nearest['lines'].append((top, text))
            transactions.extend(_transaction(row) for row in rows)

    transactions.accounts = [f'{BANK} {a}' for a in transactions.accounts]
    if len(balances) >= 2:
        (start, opening), (end, closing) = balances[0], balances[-1]
        transactions.period = (_iso(start), _iso(end))
        transactions.summary = Summary(opening=opening.replace(',', ''), closing=closing.replace(',', ''))
    logger.info(f"Total SBI transactions extracted: {len(transactions)}")
    return transactions


def _lines(page) -> List[tuple]:
    """[(top, words left to right)]"""
    lines = []
    for word in sorted(page.extract_words(), key=lambda w: (w['top'], w['x0'])):
        if not lines or abs(lines[-1][0] - word['top']) > SAME_LINE:
            lines.append((word['top'], []))
        lines[-1][1].append(word)
    return [(top, sorted(words, key=lambda w: w['x0'])) for top, words in lines]


def _columns(words) -> Optional[Dict]:
    """The columns' edges, if this line is the table's heading"""
    if tuple(w['text'].lower() for w in words) != HEADING:
        return None
    date, _, _, ref, credit, debit, balance = words
    return {'date': date['x1'], 'ref': ref['x0'], 'credit': credit['x0'], 'debit': debit['x0'], 'balance': balance['x0']}


def _row(words, columns) -> Optional[Dict]:
    """A transaction's line: a date, then a balance and one of credit and debit"""
    if not DATE.match(words[0]['text']) or words[0]['x0'] > columns['date']:
        return None
    found = {'credit': 0.0, 'debit': 0.0, 'balance': None}
    description = []
    for word in words[1:]:
        if word['x0'] < columns['ref']:
            description.append(word['text'])
        elif word['x1'] > columns['credit'] and AMOUNT.match(word['text']):
            column = 'credit' if word['x1'] <= columns['debit'] else 'debit' if word['x1'] <= columns['balance'] else 'balance'
            found[column] = float(word['text'].replace(',', ''))
    if found['balance'] is None or bool(found['credit']) == bool(found['debit']) or not _iso(words[0]['text']):
        return None
    return {**found, 'date': _iso(words[0]['text']), 'lines': [(words[0]['top'], ' '.join(description))] if description else []}


def _transaction(row: Dict) -> Dict:
    narration = ' '.join(text for _, text in sorted(row['lines'])) or 'No description'
    txn_type = 'credit' if row['credit'] else 'debit'
    amount = row['credit'] or row['debit']
    upi = UPI.search(narration)
    reference = REFERENCE.search(narration)
    merchant = extract_merchant_name(narration)
    return {
        'date': row['date'],
        'narration': narration,
        'amount': amount,
        'txn_type': txn_type,
        'balance': row['balance'],
        'ref_no': reference.group(1) if reference else '',
        'merchant': merchant,
        'category': categorize_transaction(
            merchant=merchant,
            narration=narration,
            txn_type=txn_type,
            transaction_type=detect_transaction_type(narration),
            is_p2p=is_p2p_transfer(narration, merchant),
            amount=amount,
        ),
        'upi_id': upi.group(1) if upi else None,
        'source': 'sbi',
    }


def _iso(text: str) -> Optional[str]:
    try:
        return datetime.strptime(text, '%d-%m-%y').strftime('%Y-%m-%d')
    except ValueError:
        return None
