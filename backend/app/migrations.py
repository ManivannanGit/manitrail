"""
One-time data migrations, run on startup

Each migration runs once and is recorded in the app_meta table.
The database is backed up before any pending migration runs.
"""

import shutil
import logging
from collections import Counter
from datetime import datetime

from .database import get_connection, active_db_path, row_hash, upi_hash, INVESTMENT_CATEGORY
from .money import to_paise
from .transfers import is_self_transfer, relink
from .categorizer.rules import categorize_transaction, is_google_play, rules_fingerprint
from .categorizer.learning import get_learned_category, load_learned_merchants
from .parser.merchant import detect_transaction_type, is_p2p_transfer

logger = logging.getLogger(__name__)


def _recategorize_investments(cursor) -> str:
    """
    Move investment debits (Groww, mutual funds, LIC...) into Investments and flag them
    as savings, and re-sort rows the old 'meru' keyword wrongly put in Transportation
    (it matched the HDFC0MERUPI IFSC in most merchant UPI narrations).

    Rows the user categorized by hand, and merchants the app has learned, are left alone.
    """
    overridden = {row[0] for row in cursor.execute("SELECT transaction_id FROM category_overrides")}
    rows = cursor.execute("""
        SELECT id, merchant, narration, amount_paise, category
        FROM transactions
        WHERE txn_type = 'debit'
    """).fetchall()

    moved_to_investments = 0
    transport_fixed = 0

    for row in rows:
        if row['id'] in overridden or get_learned_category(row['merchant']):
            continue

        narration = row['narration']
        new_category = categorize_transaction(
            merchant=row['merchant'],
            narration=narration,
            txn_type='debit',
            transaction_type=detect_transaction_type(narration),
            is_p2p=is_p2p_transfer(narration, row['merchant']),
            amount=abs(row['amount_paise']) / 100,
        )

        is_investment = new_category == INVESTMENT_CATEGORY and row['category'] != INVESTMENT_CATEGORY
        is_meru_fix = (
            row['category'] == 'Transportation'
            and 'merupi' in narration.lower()
            and new_category != 'Transportation'
        )
        if not (is_investment or is_meru_fix):
            continue

        cursor.execute(
            """
            UPDATE transactions
            SET category = ?, is_savings_transfer = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (new_category, 1 if new_category == INVESTMENT_CATEGORY else 0, row['id']),
        )
        if is_investment:
            moved_to_investments += 1
        else:
            transport_fixed += 1

    return f"{moved_to_investments} moved to Investments, {transport_fixed} Transportation rows re-sorted"


def _move_to_software_ai(cursor) -> str:
    """
    Move AI tools, hosting and design software into 'Software & AI', including rows
    and learned merchants previously set to Services/Other/Bills (the user asked for
    these to be tracked separately).
    """
    target = "Software & AI"
    rows = cursor.execute("""
        SELECT id, merchant, narration, amount_paise, category
        FROM transactions
        WHERE txn_type = 'debit' AND category != ?
    """, (target,)).fetchall()

    moved_ids = []
    merchants = set()
    for row in rows:
        rules_category = categorize_transaction(
            merchant=row['merchant'],
            narration=row['narration'],
            txn_type='debit',
            amount=abs(row['amount_paise']) / 100,
            use_learned=False,
        )
        if rules_category == target:
            moved_ids.append(row['id'])
            merchants.add(row['merchant'])

    for txn_id in moved_ids:
        cursor.execute(
            "UPDATE transactions SET category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (target, txn_id),
        )

    relearned = 0
    for merchant in merchants:
        cursor.execute(
            "UPDATE merchant_aliases SET category = ? WHERE merchant = ? AND category IS NOT NULL",
            (target, merchant),
        )
        relearned += cursor.rowcount

    return f"{len(moved_ids)} moved to {target}, {relearned} learned merchants updated"


def _backfill_category_source(cursor) -> str:
    """
    Mark rows the user categorised: single edits (category_overrides), and any row whose
    category differs from what the rules alone give, which covers bulk edits and merchants
    the user taught (neither left a record). Everything else stays 'rule'. Rows changed by
    an applied AI payee review are 'ai'.
    """
    overridden = {row[0] for row in cursor.execute("SELECT transaction_id FROM category_overrides")}
    ai_merchants = {}
    applied = cursor.execute("""
        SELECT name, category FROM ai_category_suggestions WHERE status = 'applied'
    """).fetchall()
    if applied:
        from .ai.privacy import shareable_merchant
        by_name = {row['name']: row['category'] for row in applied}
        for row in cursor.execute("SELECT DISTINCT merchant, narration, category FROM transactions WHERE txn_type = 'debit'"):
            name = shareable_merchant(row['merchant'], row['narration'], row['category'])
            if name in by_name and by_name[name] == row['category']:
                ai_merchants[row['merchant']] = row['category']
        # Learned from the AI review, so later imports of these merchants count as AI too
        for merchant, category in ai_merchants.items():
            cursor.execute(
                "UPDATE merchant_aliases SET source = 'ai' WHERE merchant = ? AND category = ?",
                (merchant, category),
            )

    rows = cursor.execute("SELECT id, merchant, narration, amount_paise, txn_type, category FROM transactions").fetchall()
    manual, ai = [], []
    for row in rows:
        if row['id'] in overridden:
            manual.append(row['id'])
            continue
        rules_category = categorize_transaction(
            merchant=row['merchant'],
            narration=row['narration'],
            txn_type=row['txn_type'],
            transaction_type=detect_transaction_type(row['narration']),
            is_p2p=is_p2p_transfer(row['narration'], row['merchant']),
            amount=abs(row['amount_paise']) / 100,
            use_learned=False,
        )
        if rules_category == row['category']:
            continue
        if ai_merchants.get(row['merchant']) == row['category']:
            ai.append(row['id'])
        else:
            manual.append(row['id'])

    cursor.executemany("UPDATE transactions SET category_source = 'manual' WHERE id = ?", [(i,) for i in manual])
    cursor.executemany("UPDATE transactions SET category_source = 'ai' WHERE id = ?", [(i,) for i in ai])
    return f"{len(manual)} rows set by the user, {len(ai)} by AI, {len(rows) - len(manual) - len(ai)} by rules"


def _backfill_upi_ids(cursor) -> str:
    """
    Rows imported before GPay support all came from HDFC statements. Mark them so, and
    give UPI payments their UPI ID, which HDFC puts in Chq./Ref.No. padded to 16 digits,
    so a GPay statement imported later finds them. Their account isn't known: the
    statement header wasn't kept.

    UPI rows are now told apart by UPI ID rather than date, amount and merchant (which
    merged two equal payments to one payee on one day), so their hash changes to match.
    Re-importing an old statement then skips what's stored and adds what was merged.
    """
    cursor.execute("UPDATE transactions SET source = 'hdfc' WHERE source IS NULL")
    cursor.execute("""
        UPDATE transactions SET upi_id = substr(trim(ref_no), -12)
        WHERE upi_id IS NULL AND narration LIKE 'UPI-%'
          AND length(trim(ref_no)) BETWEEN 12 AND 16 AND trim(ref_no) NOT GLOB '*[^0-9]*'
    """)
    rekeyed = 0
    for row in cursor.execute("SELECT id, upi_id, txn_type FROM transactions WHERE upi_id IS NOT NULL").fetchall():
        cursor.execute(
            "UPDATE OR IGNORE transactions SET hash = ? WHERE id = ?", (upi_hash(row['upi_id'], row['txn_type']), row['id'])
        )
        rekeyed += cursor.rowcount
    upi = cursor.execute("SELECT COUNT(*) FROM transactions WHERE narration LIKE 'UPI-%'").fetchone()[0]
    return f"UPI ID on {rekeyed} of {upi} UPI rows"


def _money_in_paise(cursor) -> str:
    """
    Amounts were stored as REAL rupees; store them as whole paise. Runs before the other
    migrations, which read the new columns. A new database already has them.
    """
    def columns(table):
        return {row['name'] for row in cursor.execute(f"PRAGMA table_info({table})")}

    converted = 0
    for table, old, required in (
        ('transactions', 'amount', True), ('transactions', 'balance', False), ('budgets', 'monthly_limit', True)
    ):
        if old not in columns(table):
            continue
        new = f"{old}_paise"
        if new not in columns(table):  # left over from an upgrade that was cut off
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN {new} INTEGER{' NOT NULL DEFAULT 0' if required else ''}")
        rows = cursor.execute(f"SELECT rowid AS id, {old} AS value FROM {table}").fetchall()
        cursor.executemany(f"UPDATE {table} SET {new} = ? WHERE rowid = ?", [(to_paise(r['value']), r['id']) for r in rows])
        cursor.execute(f"ALTER TABLE {table} DROP COLUMN {old}")
        converted += len(rows)
    return f"{converted} amounts converted"


def _rekey_rows(cursor) -> str:
    """
    Rows without a UPI ID were told apart by date, amount and payee, which merged equal payments
    on one day, and the two halves of a transfer between accounts. Give them the new identity
    (database.row_hash). Rows from before accounts were stored take the account of a later import
    of the same source when there is only one, so importing their statement again skips them.
    """
    accounts = {}
    for row in cursor.execute("SELECT DISTINCT source, account FROM statement_coverage").fetchall():
        accounts.setdefault(row['source'], set()).add(row['account'])
    seen, rekeyed = Counter(), 0
    rows = cursor.execute("""
        SELECT id, source, account, date, txn_type, amount_paise, balance_paise, merchant
        FROM transactions WHERE upi_id IS NULL ORDER BY id
    """).fetchall()
    for row in rows:
        known = accounts.get(row['source'], set())
        account = row['account'] or (next(iter(known)) if len(known) == 1 else row['source'])
        parts = (account, row['date'], row['txn_type'], row['amount_paise'], row['balance_paise'], row['merchant'])
        first = row_hash(*parts)
        seen[first] += 1
        cursor.execute("UPDATE OR IGNORE transactions SET hash = ? WHERE id = ?", (row_hash(*parts, nth=seen[first]), row['id']))
        rekeyed += cursor.rowcount
    found = relink(cursor)
    return f"{rekeyed} rows given a new identity, {found['transfers']} transfers found"


def _google_play_to_software(cursor) -> str:
    """Google Play payments the rules filed elsewhere; categories set by the user or AI stay"""
    load_learned_merchants()  # startup only loads them after the migrations
    rows = cursor.execute("""
        SELECT id, merchant, narration FROM transactions
        WHERE txn_type = 'debit' AND category_source = 'rule' AND category <> 'Software & AI'
    """).fetchall()
    ids = [
        (r["id"],) for r in rows
        if is_google_play(f"{r['merchant']} {r['narration']}") and not get_learned_category(r["merchant"])
    ]
    cursor.executemany("UPDATE transactions SET category = 'Software & AI' WHERE id = ?", ids)
    return f"{len(ids)} Google Play payments moved to Software & AI"


def _sort_again(cursor) -> str:
    """
    Sort again what the rules sorted. Runs whenever the rules change, including rules_local.py:
    its key in MIGRATIONS has the rules' fingerprint. Categories set by the user, the AI or a learned
    merchant stay.
    """
    load_learned_merchants()  # startup only loads them after the migrations
    rows = cursor.execute("""
        SELECT id, source, merchant, narration, amount_paise, category FROM transactions
        WHERE txn_type = 'debit' AND category_source = 'rule'
    """).fetchall()
    moved = 0
    for r in rows:
        if get_learned_category(r["merchant"]) or is_self_transfer(r):
            continue
        category = categorize_transaction(
            merchant=r["merchant"],
            narration=r["narration"],
            txn_type="debit",
            transaction_type=detect_transaction_type(r["narration"]),
            is_p2p=is_p2p_transfer(r["narration"], r["merchant"]),
            amount=r["amount_paise"] / 100,
        )
        if category == r["category"]:
            continue
        cursor.execute("UPDATE transactions SET category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (category, r["id"]))
        if INVESTMENT_CATEGORY in (category, r["category"]):  # investments count as savings
            cursor.execute("UPDATE transactions SET is_savings_transfer = ? WHERE id = ?", (int(category == INVESTMENT_CATEGORY), r["id"]))
        moved += 1
    return f"{moved} payments sorted again"


MIGRATIONS = [
    ("money_in_paise_v1", _money_in_paise),
    ("recategorize_investments_v1", _recategorize_investments),
    ("software_ai_v1", _move_to_software_ai),
    ("category_source_v1", _backfill_category_source),
    ("upi_ids_v1", _backfill_upi_ids),
    ("row_identity_v1", _rekey_rows),
    ("google_play_v1", _google_play_to_software),
    (f"rules_{rules_fingerprint()}", _sort_again),
]


def mark_migrations_done():
    """A new, empty database (the sample one) has nothing to migrate"""
    conn = get_connection()
    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO app_meta (key, value) VALUES (?, 'not needed: new database')",
            [(key,) for key, _ in MIGRATIONS],
        )
    conn.close()


def run_migrations():
    conn = get_connection()
    cursor = conn.cursor()
    done = {row[0] for row in cursor.execute("SELECT key FROM app_meta")}
    pending = [(key, fn) for key, fn in MIGRATIONS if key not in done]

    if not pending:
        conn.close()
        return

    # Safety net: keep a copy of the database as it was before migrating
    db_path = active_db_path()
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(exist_ok=True)
    backup_path = backup_dir / f"expenses-{datetime.now():%Y%m%d-%H%M%S}.db"
    conn.close()
    shutil.copy2(db_path, backup_path)
    logger.info(f"Backed up database to {backup_path}")

    conn = get_connection()
    cursor = conn.cursor()
    try:
        for key, fn in pending:
            summary = fn(cursor)
            cursor.execute("INSERT INTO app_meta (key, value) VALUES (?, ?)", (key, summary))
            conn.commit()
            logger.info(f"Migration {key}: {summary}")
    except Exception:
        conn.rollback()
        logger.exception("Migration failed; database left unchanged")
        raise
    finally:
        conn.close()

    # Migrations may have changed learned merchants
    load_learned_merchants()
