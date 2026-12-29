"""Google Play goes to Software & AI at any amount, and existing rows move once. Made-up data."""

import pytest

from app import database, migrations
from app.categorizer import learning
from app.categorizer.rules import categorize_transaction
from app.parser.merchant import gpay_narration


@pytest.mark.parametrize('amount', [10, 45, 159, 1999])
@pytest.mark.parametrize('merchant, narration', [
    ('Google Play', gpay_narration('Paid to', 'Google Play', '500000000001')),
    ('Google', 'UPI-GOOGLEPLAY-PLAY@OKBANK-500000000001-UPI'),
])
def test_any_amount(merchant, narration, amount):
    assert categorize_transaction(merchant, narration, 'debit', 'upi', is_p2p=True, amount=amount) == 'Software & AI'


def test_refunds_and_google_pay_are_left_alone():
    assert categorize_transaction('Google Play', 'Received from Google Play', 'credit') == 'Income'
    assert categorize_transaction('Asha Verma', 'Paid to Asha Verma GOOGLE PAY', 'debit', 'upi', is_p2p=True, amount=900) == 'Personal Transfer'


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', tmp_path / 'test.db')
    monkeypatch.setattr(database, '_sample_on', False)
    database.init_db()
    # A database already in use: only the new migration is left to run
    migrations.run_migrations()
    conn = database.get_connection()
    with conn:
        conn.execute("DELETE FROM app_meta WHERE key IN ('google_play_v1', 'whole_word_keywords_v1')")
    conn.close()
    yield database
    learning._learned_merchants_cache.clear()
    learning._learned_sources.clear()


def _payments(db):
    db.import_statement([
        dict(date=f'2026-09-0{i}', narration=f'Paid to {name} · UPI ref 50000000000{i}', merchant=name, amount=100.0 * i, txn_type='debit',
             balance=None, ref_no='', upi_id=f'50000000000{i}', category='Personal Transfer', source='gpay', account='A Bank 1111')
        for i, name in enumerate(['Google Play', 'Google Play', 'Asha Verma'], 1)])


def _categories(db):
    return [t['category'] for t in sorted(db.get_transactions(), key=lambda t: t['id'])]


def test_existing_rows_move_but_the_users_choice_stays(db):
    _payments(db)
    conn = db.get_connection()
    with conn:
        conn.execute("UPDATE transactions SET category = 'Shopping', category_source = 'user' WHERE id = 2")
    conn.close()
    migrations.run_migrations()
    assert _categories(db) == ['Software & AI', 'Shopping', 'Personal Transfer']


def test_a_learned_choice_stays(db):
    _payments(db)
    learning.learn_merchant_category('Google Play', 'Entertainment')
    learning._learned_merchants_cache.clear()  # as at startup, before they're loaded
    migrations.run_migrations()
    assert _categories(db)[0] == 'Personal Transfer'
