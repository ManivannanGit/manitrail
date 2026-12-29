"""Passwords, scans, balance checks, equal rows and transfers between accounts, with made-up data."""

import sqlite3

import pytest

from app import database, migrations
from app.balance import Summary, check_balance
from app.money import to_paise
from app.parser.readers import Coverage, PasswordNeeded, UnrecognisedStatement, read_statement
from fakes import hdfc_pdf, locked, scan

ROWS = [
    ('01/09/26', 'NEFT CR-ACME-SALARY', '0000000000000001', '', '50,000.00', '60,000.00'),
    ('02/09/26', 'NWD-541919XXXXXX4821-T', '0000000000000002', '500.10', '', '59,499.90'),
    ('02/09/26', 'NWD-541919XXXXXX4821-T', '0000000000000003', '500.10', '', '58,999.80'),
]
SUMMARY = ('10,000.00', '2', '1', '1,000.20', '50,000.00', '58,999.80')


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', tmp_path / 'test.db')
    monkeypatch.setattr(database, '_sample_on', False)
    database.init_db()
    return database


def _file(tmp_path, content):
    path = tmp_path / 'statement.pdf'
    path.write_bytes(content)
    return str(path)


def _import(db, statement):
    return db.import_statement(statement.transactions, statement.coverage, statement.reader.source, statement.balance['status'])


# ---------- reading ----------

def test_locked_pdf(tmp_path):
    path = _file(tmp_path, locked(hdfc_pdf(ROWS, summary=SUMMARY), 'made-up'))
    with pytest.raises(PasswordNeeded, match='Enter its password'):
        read_statement(path, 'pdf')
    with pytest.raises(PasswordNeeded, match="doesn't open") as wrong:
        read_statement(path, 'pdf', password='a-wrong-one')
    assert 'a-wrong-one' not in str(wrong.value)
    statement = read_statement(path, 'pdf', password='made-up')
    assert [t['txn_type'] for t in statement.transactions] == ['credit', 'debit', 'debit']
    assert statement.balance['status'] == 'ok'


def test_scan_is_refused(tmp_path):
    with pytest.raises(UnrecognisedStatement, match='scan or a photo'):
        read_statement(_file(tmp_path, scan()), 'pdf')


# ---------- balances ----------

def test_statement_adds_up(tmp_path):
    check = read_statement(_file(tmp_path, hdfc_pdf(ROWS, summary=SUMMARY)), 'pdf').balance
    assert check['printed']
    assert (check['status'], check['opening'], check['closing'], check['difference']) == ('ok', 10000.0, 58999.8, 0)


def test_missing_middle_row_is_noticed(tmp_path):
    check = read_statement(_file(tmp_path, hdfc_pdf([ROWS[0], ROWS[2]])), 'pdf').balance
    assert check['status'] == 'mismatch'
    assert check['breaks'] == [{'date': '2026-09-02', 'difference': -500.1}]


def test_missing_last_row_needs_the_printed_summary(tmp_path):
    check = read_statement(_file(tmp_path, hdfc_pdf(ROWS[:2], summary=SUMMARY)), 'pdf').balance
    assert (check['status'], check['difference']) == ('mismatch', -500.1)


def test_summary_box_stays_out_of_the_last_narration(tmp_path):
    rows = read_statement(_file(tmp_path, hdfc_pdf(ROWS, summary=SUMMARY)), 'pdf').transactions
    assert rows[-1]['narration'] == ROWS[-1][1]


def test_newest_first_and_no_balances():
    rows = [{'date': '2026-09-02', 'amount': 5, 'txn_type': 'debit', 'balance': 95},
            {'date': '2026-09-01', 'amount': 10, 'txn_type': 'debit', 'balance': 100}]
    assert check_balance(rows)['status'] == 'ok'
    plain = [{**r, 'balance': None} for r in rows]
    assert check_balance(plain)['status'] == 'not_checked'
    assert check_balance(plain, Summary(opening=110, closing=95))['status'] == 'ok'
    assert check_balance(plain, Summary(opening=110, closing=96))['status'] == 'mismatch'


# ---------- one row per payment ----------

def test_equal_withdrawals_on_one_day_stay_two(db, tmp_path):
    path = _file(tmp_path, hdfc_pdf(ROWS))
    assert _import(db, read_statement(path, 'pdf'))['saved'] == 3
    assert _import(db, read_statement(path, 'pdf'))['duplicates'] == 3


def test_overlapping_statement_adds_only_new_rows(db, tmp_path):
    _import(db, read_statement(_file(tmp_path, hdfc_pdf(ROWS[:2])), 'pdf'))
    counts = _import(db, read_statement(_file(tmp_path, hdfc_pdf(ROWS[1:])), 'pdf'))
    assert (counts['saved'], counts['duplicates']) == (1, 1)


def test_equal_rows_without_balances(db):
    rows = [row('A Bank 1111', '2026-09-02', 40, 'debit')] * 2
    span = Coverage('A Bank 1111', '2026-09-01', '2026-09-30')
    assert db.import_statement(rows, span, 'x')['saved'] == 2
    assert db.import_statement(rows, span, 'x')['duplicates'] == 2


# ---------- transfers ----------

def row(account, date, amount, txn_type, narration='Self', category='Personal Transfer', ref=''):
    return dict(account=account, date=date, amount=amount, txn_type=txn_type, narration=narration, merchant=narration[:20],
                category=category, ref_no=ref, balance=None, source='x')


A, B = Coverage('A Bank 1111', '2026-09-01', '2026-09-30'), Coverage('B Bank 2222', '2026-09-01', '2026-09-30')
CARD = Coverage('A Card 9034', '2026-08-20', '2026-09-19', 'card')


def states(db):
    return [(t['account'], t['transfer']) for t in sorted(db.get_transactions(include_excluded=True), key=lambda t: t['id'])]


def counted(db):
    return [(t['account'], t['txn_type'], t['amount']) for t in db.get_transactions()]


@pytest.mark.parametrize('order', [1, -1])
def test_shared_reference_is_a_transfer(db, order):
    halves = [([row('A Bank 1111', '2026-09-03', 900, 'debit', 'IMPS-600000000001-SELF')], A, 'x'),
              ([row('B Bank 2222', '2026-09-04', 900, 'credit', 'MMT/IMPS/600000000001/SELF', 'Income')], B, 'y')][::order]
    for half in halves:
        db.import_statement(*half)
    assert {s for _, s in states(db)} == {'auto'}
    assert counted(db) == []
    # Importing again keeps both halves, once
    db.import_statement(*halves[0])
    assert len(states(db)) == 2


def test_equal_amounts_alone_still_count_until_confirmed(db):
    db.import_statement([row('A Bank 1111', '2026-09-03', 900, 'debit', 'Rent')], A, 'x')
    counts = db.import_statement([row('B Bank 2222', '2026-09-03', 900, 'credit', 'Refund', 'Income')], B, 'y')
    assert counts['maybe_transfers'] == 2 and len(counted(db)) == 2

    conn = db.get_connection()
    with conn:
        from app.transfers import set_transfer
        set_transfer(conn.cursor(), 1, False)
    conn.close()
    db.import_statement([row('A Bank 1111', '2026-09-09', 5, 'debit', 'Tea')], A, 'x')
    assert [s for _, s in states(db)][:2] == ['no', 'no']  # an import doesn't ask again


def test_card_bill_is_not_spending_but_purchases_are(db):
    pay = row('A Bank 1111', '2026-09-10', 3000, 'debit', 'CC 000541919XXXXXX9034 AUTOPAY SI-TAD', 'Credit Cards')
    db.import_statement([pay], A, 'x')
    assert counted(db) == [('A Bank 1111', 'debit', 3000.0)]  # nothing known about the card yet

    db.import_statement([row('A Card 9034', '2026-08-25', 3000, 'debit', 'Shoe shop', 'Shopping'),
                         row('A Card 9034', '2026-09-11', 3000, 'credit', 'PAYMENT RECEIVED', 'Income')], CARD, 'y')
    assert counted(db) == [('A Card 9034', 'debit', 3000.0)]


def test_bill_of_a_card_not_imported_still_counts(db):
    db.import_statement([row('A Card 9034', '2026-08-25', 3000, 'debit', 'Shoe shop', 'Shopping')], CARD, 'y')
    db.import_statement([row('A Bank 1111', '2026-09-10', 700, 'debit', 'CC 000400000XXXXXX5555 AUTOPAY', 'Credit Cards')], A, 'x')
    assert ('A Bank 1111', 'debit', 700.0) in counted(db)


# ---------- money and upgrades ----------

def test_paise_are_exact():
    assert [to_paise(v) for v in (0.1, 1.005, 2350.5, '534.44', 1234567.89, None)] == [10, 101, 235050, 53444, 123456789, None]


def test_old_database_is_upgraded(tmp_path, monkeypatch):
    """A database from RupeeTrail 1.2: REAL rupees, and rows told apart by date, amount and payee"""
    path = tmp_path / 'expenses.db'
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT UNIQUE NOT NULL, ref_no TEXT,
            date TEXT NOT NULL, merchant TEXT NOT NULL, narration TEXT NOT NULL, amount REAL NOT NULL, txn_type TEXT NOT NULL,
            balance REAL, category TEXT NOT NULL, is_excluded INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_savings_transfer INTEGER DEFAULT 0, category_source TEXT NOT NULL DEFAULT 'rule', source TEXT, upi_id TEXT, account TEXT);
        CREATE TABLE budgets (category TEXT PRIMARY KEY, monthly_limit REAL NOT NULL, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        INSERT INTO budgets (category, monthly_limit) VALUES ('Groceries', 8000.5);
        INSERT INTO transactions (hash, date, merchant, narration, amount, txn_type, balance, category, source, account)
            VALUES ('old', '2026-09-02', 'ATM Withdrawal', 'NWD-541919XXXXXX4821-T', 500.1, 'debit', 59499.9, 'ATM Withdrawal',
                    'hdfc', 'HDFC Bank 1234');
    """)
    conn.close()
    monkeypatch.setattr(database, 'DB_PATH', path)
    monkeypatch.setattr(database, '_sample_on', False)
    database.init_db()
    migrations.run_migrations()
    migrations.run_migrations()  # nothing left to do

    assert database.get_budgets()['limits'] == {'Groceries': 8000.5}
    (old,) = database.get_transactions()
    assert (old['amount'], old['balance']) == (500.1, 59499.9)
    assert list((tmp_path / 'backups').glob('*.db'))
    counts = _import(database, read_statement(_file(tmp_path, hdfc_pdf(ROWS)), 'pdf'))
    assert (counts['saved'], counts['duplicates']) == (2, 1)
