"""Keywords match words, not letters inside other words. Made-up payments."""

import pytest

from app import database, migrations
from app.categorizer.rules import categorize_transaction
from app.parser.merchant import extract_merchant_name, gpay_narration, is_p2p_transfer


def category(name, amount=450):
    narration = gpay_narration('Paid to', name, '500000000001')
    merchant = extract_merchant_name(narration)
    return categorize_transaction(merchant, narration, 'debit', 'upi', is_p2p_transfer(narration, merchant), amount)


@pytest.mark.parametrize('name, expected', [
    ('Nandana Palace', 'Food & Dining'), ('Murugan Idli', 'Food & Dining'), ('Murugan Idli Shop', 'Food & Dining'),
    ('Ocean Seafood', 'Food & Dining'), ('Sri Udupi Hotel Dosa', 'Food & Dining'),
    ('Royal Chemist', 'Healthcare'), ('Team Sports', 'Other'), ('Space Interiors', 'Other'), ('Vaccine Centre', 'Other'),
    ('Agasthya Traders', 'Other'), ('Michelle Boutique', 'Other'), ('Murugan Selvam', 'Personal Transfer'),
    # Still found
    ('Cool AC Repair', 'Home Expense'), ('City Rugs', 'Home Expense'), ('Uberindia Systems', 'Transportation'),
    ('Jiofiber', 'Bills'), ('Ola', 'Transportation'), ('Shell Petrol', 'Fuel'), ('Tea Stall', 'Food & Dining'),
])
def test_whole_words(name, expected):
    assert category(name) == expected


@pytest.mark.parametrize('name, amount, expected', [
    ('Hotel Annapoorna', 120, 'Food & Dining'), ('Hotel Annapoorna', 3999.99, 'Food & Dining'),
    ('Hotel Annapoorna', 4000, 'Travel & Stays'), ('Hotel Annapoorna', 4500, 'Travel & Stays'),
    ('Hotel Park Lodge', 800, 'Travel & Stays'), ('OYO Hotel Stay', 800, 'Travel & Stays'), ('Hotels.com', 800, 'Travel & Stays'),
])
def test_small_hotel_payments_are_meals(name, amount, expected):
    assert category(name, amount) == expected


def test_stored_rows_are_sorted_again(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', tmp_path / 'test.db')
    monkeypatch.setattr(database, '_sample_on', False)
    database.init_db()
    migrations.run_migrations()
    names = ['Nandana Palace', 'Murugan Idli', 'Self transfer to B Bank 2222', 'Nandana Palace']
    database.import_statement([
        dict(date='2026-09-02', merchant=n, amount=450.0, txn_type='debit', balance=None, ref_no='', category='Home Expense',
             narration=f"{'' if n.startswith('Self') else 'Paid to '}{n} · UPI ref 50000000000{i}", upi_id=f'50000000000{i}',
             source='gpay', account='A Bank 1111') for i, n in enumerate(names)])
    conn = database.get_connection()
    with conn:
        conn.execute("DELETE FROM app_meta WHERE key LIKE 'rules_%'")
        conn.execute("UPDATE transactions SET category = 'Travel & Stays', category_source = 'user' WHERE id = 4")
    conn.close()
    migrations.run_migrations()
    rows = sorted(database.get_transactions(include_excluded=True), key=lambda t: t['id'])
    assert [t['category'] for t in rows] == ['Food & Dining', 'Food & Dining', 'Home Expense', 'Travel & Stays']
