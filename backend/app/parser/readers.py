"""
Statement readers, and picking the right one for an uploaded file

Each reader says which file types it takes, how to recognise its statements and how
to extract them. An upload asks each reader in turn and uses the first that
recognises the file, so a file nobody recognises is refused before anything is saved.

To add a statement type, write its extract function and add a Reader to READERS.

A bank statement is complete for its account and dates, so its reader also says what
it covers (Coverage). A GPay statement isn't: it only has the payments made in GPay.
database.import_statement uses both to keep one row per payment.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Callable, Dict, List, Optional

import pandas as pd
import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect

from ..balance import Summary, check_balance
from .extract import extract_hdfc_transactions
from .extract_excel import extract_hdfc_transactions_excel
from .extract_gpay import extract_gpay_transactions
from .extract_sbi import extract_sbi_transactions

# How many Excel rows to look through for a table header (HDFC's is on row 21)
EXCEL_SAMPLE_ROWS = 40


SEVERAL_ACCOUNTS = (
    "This statement has transactions for more than one account, which ManiTrail can't separate yet. "
    "Download a statement for one account at a time."
)
# How far into a PDF to look for a table, past cover pages
PAGES_TO_LOOK = 10

NO_TRANSACTIONS = (
    "No transactions found in this statement. Check it covers the months you picked, "
    "and that it's the statement as downloaded from your bank."
)


class UnrecognisedStatement(ValueError):
    """The file isn't a statement ManiTrail can read; the message is shown to the user"""


class PasswordNeeded(UnrecognisedStatement):
    """The file is locked. The password is only ever passed along in memory: never stored or logged"""


NEEDS_PASSWORD = "This PDF is password-protected. Enter its password to read it."
WRONG_PASSWORD = "That password doesn't open this PDF. Check it and try again."
LOCKED_EXCEL = (
    "This Excel file is password-protected, which ManiTrail can't open. Save a copy without the "
    "password in Excel (File, Info, Protect Workbook), or use the PDF version."
)
SCANNED = (
    "This PDF is a scan or a photo: it has pictures of pages but no text to read. ManiTrail doesn't "
    "guess at scans. Download the statement from your bank's website or app instead."
)


@dataclass(frozen=True)
class Coverage:
    """A complete bank or card statement: every transaction on this account between these dates"""
    account: str    # bank and last 4 digits, the way GPay names accounts: 'HDFC Bank 6722'
    start: str      # YYYY-MM-DD
    end: str
    kind: str = 'bank'   # or 'card'


@dataclass(frozen=True)
class Reader:
    source: str                            # short id, stored on each row: 'hdfc', 'gpay'
    label: str                             # shown to the user, e.g. 'HDFC Bank statement'
    file_types: tuple                      # extensions it takes, without the dot
    detect: Callable[[str], bool]          # sample text (squashed, see _squash) -> is it ours?
    extract: Callable[..., List[Dict]]     # (path, progress_callback=None) -> transactions; PDFs also take password=
    # Bank statements only: what the statement covers, from the sample text as read
    coverage: Optional[Callable[[str], Optional[Coverage]]] = None
    # A row's UPI ID, when the reader doesn't set 'upi_id' itself
    upi_id: Optional[Callable[[Dict], Optional[str]]] = None
    # The opening and closing balance the statement prints, from the whole file's text lines
    summary: Optional[Callable[[List[str]], Optional[Summary]]] = None


@dataclass
class Statement:
    reader: Reader
    transactions: List[Dict]
    coverage: Optional[Coverage]
    balance: Dict      # balance.check_balance's result


def _looks_like_hdfc(sample: str) -> bool:
    # The table header: "Withdrawal Amt." in Excel, "WithdrawalAmt." in the PDF
    return all(word in sample for word in ('narration', 'withdrawalamt', 'depositamt'))


def _hdfc_coverage(sample: str) -> Optional[Coverage]:
    """
    From the header: "Account No :<number>" and "Statement From : dd/mm/yyyy To : dd/mm/yyyy"
    (the PDF prints "AccountNo :" and "From : ... To : ...")
    """
    account = re.search(r'Account\s*No\s*:\s*(\d{6,})', sample)
    period = re.search(r'From\s*:\s*(\d{2}/\d{2}/\d{4})\s*To\s*:\s*(\d{2}/\d{2}/\d{4})', sample)
    if not (account and period):
        return None
    iso = [datetime.strptime(d, '%d/%m/%Y').strftime('%Y-%m-%d') for d in period.groups()]
    return Coverage(f'HDFC Bank {account.group(1)[-4:]}', iso[0], iso[1])


def _hdfc_summary(lines: List[str]) -> Optional[Summary]:
    """
    The "Statement summary" at the end: a line of headings (Opening Balance, Dr Count, Cr Count,
    Debits, Credits, Closing Bal) with a line of six numbers under it
    """
    for heading, values in zip(lines, lines[1:]):
        squashed = _squash(heading)
        if 'openingbalance' in squashed and 'closingbal' in squashed:
            numbers = [n.replace(',', '') for n in re.findall(r'-?[\d,]+(?:\.\d+)?', values)]
            if len(numbers) == 6:
                return Summary(opening=Decimal(numbers[0]), closing=Decimal(numbers[5]))
    return None


def _hdfc_upi_id(txn: Dict) -> Optional[str]:
    # For a UPI payment, HDFC's Chq./Ref.No. is the 12-digit UPI ID padded to 16 digits
    ref = (txn.get('ref_no') or '').strip()
    if txn['narration'].startswith('UPI-') and re.fullmatch(r'\d{12,16}', ref):
        return ref[-12:]
    return None


def _looks_like_gpay(sample: str) -> bool:
    # Its table header. Not the label before each UPI ID: Google changes that one.
    return 'date&timetransactiondetailsamount' in sample


def _looks_like_sbi(sample: str) -> bool:
    # The table header; it comes after the cover pages (_recognise looks there too)
    return 'datetransactionreferenceref.no./chq.no.creditdebitbalance' in sample


READERS = [
    Reader('hdfc', 'HDFC Bank statement', ('pdf',), _looks_like_hdfc, extract_hdfc_transactions,
           coverage=_hdfc_coverage, upi_id=_hdfc_upi_id, summary=_hdfc_summary),
    Reader('hdfc', 'HDFC Bank statement', ('xls', 'xlsx'), _looks_like_hdfc, extract_hdfc_transactions_excel,
           coverage=_hdfc_coverage, upi_id=_hdfc_upi_id, summary=_hdfc_summary),
    Reader('gpay', 'Google Pay statement', ('pdf',), _looks_like_gpay, extract_gpay_transactions),
    Reader('sbi', 'SBI statement', ('pdf',), _looks_like_sbi, extract_sbi_transactions),
]

SUPPORTED = 'an HDFC Bank statement (PDF or Excel), an SBI e-statement (PDF) or a Google Pay statement (PDF)'


def _squash(text: str) -> str:
    """Lowercase with all whitespace removed, so PDF and Excel spacing compare equal"""
    return re.sub(r'\s+', '', text).lower()


def _open_pdf(path: str, password: Optional[str]):
    try:
        return pdfplumber.open(path, password=password or '')
    except PDFPasswordIncorrect:
        raise PasswordNeeded(WRONG_PASSWORD if password else NEEDS_PASSWORD) from None


def _refuse_scan(pdf):
    if not any(page.chars for page in pdf.pages) and any(page.images for page in pdf.pages):
        raise UnrecognisedStatement(SCANNED)


def _sample(path: str, file_type: str, password: Optional[str] = None) -> str:
    """
    The start of the file as text: the first PDF page, or the first Excel rows

    A PDF page comes twice: laid out by pdfplumber, and as its characters in the order
    the file draws them. Some PDFs (GPay's) only read correctly the second way.
    """
    try:
        if file_type == 'pdf':
            with _open_pdf(path, password) as pdf:
                if not pdf.pages:
                    return ''
                _refuse_scan(pdf)
                page = pdf.pages[0]
                return (page.extract_text() or '') + '\n' + ''.join(c['text'] for c in page.chars)
        _refuse_locked_excel(path, file_type)
        df = pd.read_excel(path, sheet_name=0, header=None, nrows=EXCEL_SAMPLE_ROWS)
        return ' '.join(str(v) for v in df.to_numpy().ravel() if pd.notna(v))
    except UnrecognisedStatement:
        raise
    except Exception as e:
        if 'encrypted' in str(e).lower():
            raise UnrecognisedStatement(LOCKED_EXCEL) from None
        raise UnrecognisedStatement(f"Couldn't open this file ({e}). Is it a statement downloaded from your bank?")


def _refuse_locked_excel(path: str, file_type: str):
    # A locked .xlsx is an encrypted package inside the old Office container, not a zip
    if file_type == 'xlsx':
        with open(path, 'rb') as f:
            if f.read(8) == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' and b'E\0n\0c\0r\0y\0p\0t' in f.read():
                raise UnrecognisedStatement(LOCKED_EXCEL)


def _lines(path: str, file_type: str, password: Optional[str]) -> List[str]:
    """The whole file as lines of text, for the summary at its end"""
    if file_type == 'pdf':
        with _open_pdf(path, password) as pdf:
            return [line for page in pdf.pages for line in (page.extract_text() or '').splitlines()]
    df = pd.read_excel(path, sheet_name=0, header=None)
    return [' '.join(str(v) for v in row if pd.notna(v)) for row in df.to_numpy()]


def _pick(sample: str, file_type: str) -> Reader:
    squashed = _squash(sample)
    for reader in READERS:
        if file_type in reader.file_types and reader.detect(squashed):
            return reader
    raise UnrecognisedStatement(
        f"This doesn't look like a statement ManiTrail can read. It reads {SUPPORTED}."
    )


def _recognise(path: str, file_type: str, password: Optional[str]) -> tuple:
    """(reader, the text it recognised). Some PDFs open with cover pages, so later pages are tried too"""
    sample = _sample(path, file_type, password)
    try:
        return _pick(sample, file_type), sample
    except UnrecognisedStatement:
        if file_type != 'pdf':
            raise
        with _open_pdf(path, password) as pdf:
            for page in pdf.pages[1:PAGES_TO_LOOK]:
                text = page.extract_text() or ''
                try:
                    return _pick(text, file_type), text
                except UnrecognisedStatement:
                    continue
        raise


def pick_reader(path: str, file_type: str, password: Optional[str] = None) -> Reader:
    """The reader for this file, or UnrecognisedStatement if none recognises it"""
    return _recognise(path, file_type, password)[0]


def read_statement(path: str, file_type: str, progress_callback=None, password: Optional[str] = None) -> Statement:
    """
    Recognise the file and read it: its transactions, each with 'source' (and 'account'
    and 'upi_id' where known), what it covers if it's a bank statement,
    and whether it adds up

    Raises UnrecognisedStatement if no reader recognises it or it has no transactions,
    and PasswordNeeded for a locked PDF without the right password.
    """
    reader, sample = _recognise(path, file_type, password)
    unlock = {'password': password} if file_type == 'pdf' and password else {}
    transactions = reader.extract(path, progress_callback, **unlock)
    if not transactions:
        raise UnrecognisedStatement(NO_TRANSACTIONS)

    # Readers that go through the whole file note the account, period and balances on the way (rows.py)
    accounts, period = getattr(transactions, 'accounts', []), getattr(transactions, 'period', None)
    if len(accounts) > 1:
        raise UnrecognisedStatement(SEVERAL_ACCOUNTS)
    coverage = reader.coverage(sample) if reader.coverage else None
    if accounts and period:
        coverage = Coverage(accounts[0], *period)
    for txn in transactions:
        txn.setdefault('source', reader.source)
        if coverage:
            txn.setdefault('account', coverage.account)
        elif accounts:
            txn.setdefault('account', accounts[0])
        if reader.upi_id:
            txn.setdefault('upi_id', reader.upi_id(txn))
    summary = reader.summary(_lines(path, file_type, password)) if reader.summary else getattr(transactions, 'summary', None)
    # A reader can add its own check for statements without balances (GPay's printed totals)
    check = {**check_balance(transactions, summary), **getattr(transactions, 'check', {})}
    return Statement(reader, transactions, coverage, check)
