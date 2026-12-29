"""SBI's PDF e-statement, rebuilt from a masked layout with made-up contents."""

import pytest

from app import database
from app.parser.readers import UnrecognisedStatement, read_statement
from fakes import text_pdf

HEADING = [(25, 'Date'), (126, 'Transaction Reference'), (297, 'Ref.No./Chq.No.'), (397, 'Credit'), (468, 'Debit'), (532, 'Balance')]
COVER = [[(424, 'Welcome'), (458, 'Ms. Someone X')], [(230, 'Available Balance')], [(335, 'Website: https://sbi.co.in')]]


def right(edge, text):
    """Roughly where 7-point Helvetica must start to end at this edge"""
    return edge - sum(1.95 if c in '.,-' else 3.9 for c in text), text


def row(date, text, credit, debit, balance):
    return [(19, date), *([(62, text)] if text else []), right(370, '-'), right(440, credit), right(510, debit), right(577, balance)]


def statement(tmp_path, first, second=(), opening='1000.00', closing='56124.50', account='XXXXXXX1234'):
    # The fake draws one line every 16 points, so a description's lines sit 16 above and below its row
    page_2 = [[(15, account)], HEADING, [(12, 'Your Opening Balance on 01-09-26:'), (184, opening), *[(x, 'line') for x in (358, 428, 498, 560)]], *first]
    page_3 = [[(424, 'CIF No'), (467, 'XXXXXXX9999')], [(230, 'Available Balance')], *second,
              [(12, 'Your Closing Balance on 30-09-26:'), (180, closing)], [(10, '*See the notes on the last page')]]
    path = tmp_path / 'sbi.pdf'
    path.write_bytes(text_pdf(COVER, page_2, page_3, size=7))
    return str(path)


FIRST = [
    row('02-09-26', 'UPI/DR/600000000001/MURUGAN/HDFC/m.idli/UPI', '0', '450.00', '550.00'),
    row('03-09-26', 'UPI/CR/600000000002/A VERMA/SBIN/averma@x/UPI', '50000.00', '0', '50550.00'),
    row('04-09-26', 'IMPS/600000000003/HDF-xx123-R NAIR/Rent', '6000.00', '0', '56550.00'),
]
SECOND = [
    [(62, 'ABC 1234567 INTERIM')],
    row('05-09-26', '', '24.50', '0', '56574.50'),
    [(62, 'DIVIDEND 0000000000001')],
    row('06-09-26', 'CHARGE DR', '0', '450.00', '56124.50'),
]


def test_reads_the_table_after_the_cover(tmp_path):
    found = read_statement(statement(tmp_path, FIRST, SECOND), 'pdf')
    assert found.reader.source == 'sbi'
    assert [(t['date'], t['txn_type'], t['amount'], t['balance']) for t in found.transactions] == [
        ('2026-09-02', 'debit', 450.0, 550.0), ('2026-09-03', 'credit', 50000.0, 50550.0), ('2026-09-04', 'credit', 6000.0, 56550.0),
        ('2026-09-05', 'credit', 24.5, 56574.5), ('2026-09-06', 'debit', 450.0, 56124.5)]
    assert [t['merchant'] for t in found.transactions][:3] == ['Murugan', 'A Verma', 'R Nair']
    assert found.transactions[3]['narration'] == 'ABC 1234567 INTERIM DIVIDEND 0000000000001'
    assert found.transactions[0]['upi_id'] == '600000000001' and found.transactions[2]['ref_no'] == '600000000003'
    assert (found.coverage.account, found.coverage.start, found.coverage.end) == ('State Bank of India 1234', '2026-09-01', '2026-09-30')
    assert (found.balance['status'], found.balance['printed']) == ('ok', True)


def test_the_check_prints_only_counts(tmp_path):
    from test_privacy import _mask
    out = _mask(statement(tmp_path, FIRST, SECOND), '--check')
    assert 'SBI statement' in out and '5 (3 in, 2 out)' in out and 'Adds up: yes' in out and 'printed opening and closing balances: yes' in out
    for secret in ('murugan', 'verma', '1234', '450', '56124', '2026'):
        assert secret not in out.lower(), secret


def test_a_missing_row_is_noticed(tmp_path):
    found = read_statement(statement(tmp_path, FIRST[:2], SECOND), 'pdf')
    assert found.balance['status'] == 'mismatch' and found.balance['difference'] == 6000.0


def test_two_accounts_are_refused(tmp_path):
    more = [[(15, 'XXXXXXX5678')], HEADING, *SECOND]
    with pytest.raises(UnrecognisedStatement, match='more than one account'):
        read_statement(statement(tmp_path, FIRST, more), 'pdf')


def test_imports_once_and_pairs_with_other_statements(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', tmp_path / 'test.db')
    monkeypatch.setattr(database, '_sample_on', False)
    database.init_db()

    def load():
        s = read_statement(statement(tmp_path, FIRST, SECOND), 'pdf')
        return database.import_statement(s.transactions, s.coverage, s.reader.source, s.balance['status'])

    # The same payment from Google Pay, and the sending half of the IMPS from another bank
    database.import_statement([dict(date='2026-09-02', narration='Paid to Murugan Idli · UPI ref 600000000001', merchant='Murugan Idli',
                                    amount=450.0, txn_type='debit', balance=None, ref_no='600000000001', upi_id='600000000001',
                                    category='Food & Dining', source='gpay', account='State Bank of India 1234')])
    database.import_statement([dict(date='2026-09-04', narration='IMPS-600000000003-SELF', merchant='Self', amount=6000.0, txn_type='debit',
                                    balance=1.0, ref_no='', category='Personal Transfer', source='hdfc', account='HDFC Bank 9999')])
    counts = load()
    assert (counts['replaced'], counts['saved'], counts['transfers']) == (1, 4, 2)
    assert load()['duplicates'] == 5
    assert 6000.0 not in [t['amount'] for t in database.get_transactions()]
