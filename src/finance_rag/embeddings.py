"""
Transaction embedding pipeline.

Builds a natural-language sentence for each fully-assigned transaction
(merchant AND category both set) and upserts it into ChromaDB.

Sentence format
---------------
"Spent $47.34 at Costco on Friday March 15 2024,
 categorized as Living Expenses - Groceries.
 Description: kirkland chicken paper towels."
"""

from __future__ import annotations

from datetime import date as _date
from typing import Optional

from sqlalchemy import text

from finance_rag.database import get_session
from finance_rag.vector_store import upsert_transaction

_DAY_NAMES   = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
_MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]

_sentence_model = None


def _get_model():
    global _sentence_model
    if _sentence_model is None:
        from sentence_transformers import SentenceTransformer
        _sentence_model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    return _sentence_model


def build_transaction_sentence(
    amount: float,
    merchant: str,
    category: str,
    transaction_date: _date,
    description: str,
) -> str:
    """Build the NL sentence used for both storage and retrieval."""
    day   = _DAY_NAMES[transaction_date.weekday()]
    month = _MONTH_NAMES[transaction_date.month - 1]
    dom   = transaction_date.day
    year  = transaction_date.year

    return (
        f"Spent ${abs(amount):.2f} at {merchant} on {day} {month} {dom} {year}, "
        f"categorized as {category}. "
        f"Description: {description}."
    )


def embed_transaction(transaction_id: int) -> bool:
    """
    Embed a single transaction and upsert it into ChromaDB.
    Returns True if the transaction was eligible and embedded, False otherwise.
    """
    with get_session() as session:
        row = session.execute(text('''
            SELECT t.amount, t.date, t.description,
                   mn.name AS merchant, c.name AS category,
                   a.name  AS account
            FROM transactions t
            JOIN merchant_names mn ON mn.id = t.merchant_name_id
            JOIN categories     c  ON c.id  = t.budget_category_id
            JOIN account_names  a  ON a.id  = t.account_name_id
            WHERE t.id = :tid
              AND t.merchant_name_id IS NOT NULL
              AND t.budget_category_id IS NOT NULL
        '''), {"tid": transaction_id}).fetchone()

    if row is None:
        return False

    amount, raw_date, description, merchant, category, account = row

    if isinstance(raw_date, str):
        transaction_date = _date.fromisoformat(raw_date)
    else:
        transaction_date = raw_date

    sentence = build_transaction_sentence(amount, merchant, category, transaction_date, description or "")

    model     = _get_model()
    embedding = model.encode(sentence, convert_to_numpy=True).tolist()

    metadata = {
        "transaction_id": transaction_id,
        "date":           transaction_date.isoformat(),
        "amount":         float(amount),
        "merchant":       merchant,
        "category":       category,
        "account":        account,
    }

    upsert_transaction(transaction_id, sentence, embedding, metadata)
    return True


def embed_all_complete_transactions() -> int:
    """
    Embed every transaction that has both merchant and category assigned.
    Skips split-parent transactions (their children carry the category).
    Returns the count of transactions embedded.
    """
    with get_session() as session:
        rows = session.execute(text('''
            SELECT t.id
            FROM transactions t
            WHERE t.merchant_name_id IS NOT NULL
              AND t.budget_category_id IS NOT NULL
              AND t.split = 0
        ''')).fetchall()

    count = 0
    for (transaction_id,) in rows:
        if embed_transaction(transaction_id):
            count += 1

    return count
