from typing import Optional

import numpy as np

from finance_rag.database import get_session
from sqlalchemy import text
from finance_rag.learn_merchants import (
    Transaction,
    _get_sentence_model,
    format_transaction_for_embedding,
)

# Keyword-enriched descriptions for each budget category.
# These extend the bare category name with synonyms and example merchants so the
# sentence transformer can match a wider variety of transaction descriptions.
CATEGORY_DESCRIPTIONS = {
    "Income":
        "salary paycheck wages income deposit payroll direct deposit employer",
    "Housing - Rent":
        "rent apartment lease monthly rent payment landlord housing",
    "Housing - Mortgage payments":
        "mortgage home loan payment bank principal interest",
    "Housing - Maintenance & repairs":
        "home repair maintenance plumber electrician contractor fix renovation",
    "Housing - Utilities":
        "electricity gas water utility bill power sewer electric company natural gas provider home utilities",
    "Living Expenses - Groceries":
        "grocery store food supermarket produce meat vegetables",
    "Living Expenses - Dining out":
        "restaurant cafe diner fast food takeout delivery dining",
    "Living Expenses - Household supplies":
        "cleaning supplies household items paper towels soap detergent",
    "Living Expenses - Clothing & personal care":
        "clothing clothes shoes haircut beauty salon personal care",
    "Living Expenses - Entertainment & hobbies":
        "entertainment movies games hobbies recreation fun tickets",
    "Living Expenses - Travel & vacations":
        "travel hotel airline flight vacation trip lodging",
    "Transportation - Ridesharing & taxis":
        "uber lyft taxi ride share rideshare cab",
    "Transportation - Public transit":
        "bus train subway transit pass commute",
    "Transportation - Fuel":
        "gas station fuel gasoline petrol fill up",
    "Transportation - Auto insurance":
        "auto insurance car insurance vehicle coverage",
    "Transportation - Maintenance & repairs":
        "car repair oil change mechanic tire auto maintenance",
    "Transportation - Parking & tolls":
        "parking lot garage meter toll road",
    "Bills - Internet":
        "internet broadband wifi cable service provider monthly",
    "Bills - Cell phone":
        "cell phone mobile phone wireless plan carrier",
    "Subscriptions - Streaming services":
        "streaming netflix hulu disney spotify music video subscription",
    "Subscriptions - Software or app subscriptions":
        "software app subscription cloud service adobe microsoft google",
    "Health & Insurance - Health insurance premiums":
        "health insurance premium medical coverage plan",
    "Health & Insurance - Out-of-pocket medical expenses":
        "doctor hospital medical clinic copay deductible emergency physician",
    "Health & Insurance - Dental & vision care":
        "dentist dental eye glasses optometrist vision",
    "Health & Insurance - Medications":
        "pharmacy prescription medication drugs pills",
    "Family - School supplies & tuition":
        "school supplies tuition books education college university",
    "Family - Children\u2019s activities":
        "kids children activities sports lessons dance class",
    "Giving - Charitable contributions":
        "charity donation nonprofit organization giving",
    "Giving - Gifts for others":
        "gift present birthday holiday shopping",
    "Giving - Religious tithing":
        "church tithe offering religious donation",
}

# Module-level cache: (category_id_list, embeddings_array)
_category_embeddings_cache: Optional[tuple[list, np.ndarray]] = None


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_categories(db_path: str) -> list[tuple[int, str]]:
    """Return all budget categories as (id, name) tuples ordered by id."""
    with get_session() as session:
        rows = session.execute(text("SELECT id, name FROM categories ORDER BY id")).fetchall()
    return [(row[0], row[1]) for row in rows]


def load_transactions_without_categories(db_path: str) -> list[dict]:
    """Return dicts for transactions that have no budget category and are not split."""
    with get_session() as session:
        rows = session.execute(text('''
            SELECT
                t.id,
                a.name  AS account_name,
                t.date,
                t.amount,
                t.description,
                t.bank_category,
                t.merchant_name_id,
                mn.name AS merchant_name,
                mn.default_category_id
            FROM transactions t
            INNER JOIN account_names a ON t.account_name_id = a.id
            LEFT JOIN merchant_names mn ON t.merchant_name_id = mn.id
            WHERE t.budget_category_id IS NULL
              AND t.split = 0
              AND t.description IS NOT NULL
        ''')).fetchall()
    return [
        {
            "id": r[0], "account_name": r[1], "date": r[2], "amount": r[3],
            "description": r[4], "bank_category": r[5],
            "merchant_name_id": r[6], "merchant_name": r[7],
            "default_category_id": r[8],
        }
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Merchant default category helpers
# ---------------------------------------------------------------------------

def get_merchant_default_category(merchant_id: int, db_path: str) -> Optional[int]:
    """Return the merchant's default budget category id, or None."""
    with get_session() as session:
        row = session.execute(
            text("SELECT default_category_id FROM merchant_names WHERE id = :id"),
            {"id": merchant_id}
        ).fetchone()
    return row[0] if row else None


def set_merchant_default_category(merchant_id: int, category_id: int, db_path: str) -> None:
    """Persist a default budget category for a merchant."""
    with get_session() as session:
        session.execute(
            text("UPDATE merchant_names SET default_category_id = :cid WHERE id = :mid"),
            {"cid": category_id, "mid": merchant_id}
        )


# ---------------------------------------------------------------------------
# Semantic matching
# ---------------------------------------------------------------------------

def _get_category_embeddings(categories: list[tuple[int, str]]) -> np.ndarray:
    """Return pre-computed category embeddings, reusing the cache when possible."""
    global _category_embeddings_cache
    ids = [c[0] for c in categories]
    if _category_embeddings_cache is not None and _category_embeddings_cache[0] == ids:
        return _category_embeddings_cache[1]

    model = _get_sentence_model()
    texts = [
        f"{name}: {CATEGORY_DESCRIPTIONS.get(name, name)}"
        for _, name in categories
    ]
    embeddings = model.encode(texts, convert_to_numpy=True, show_progress_bar=False)
    _category_embeddings_cache = (ids, embeddings)
    return embeddings


def _format_for_category_embedding(transaction: Transaction, merchant_name: Optional[str]) -> str:
    """Build the transaction sentence used for category embedding."""
    base = format_transaction_for_embedding(transaction)
    if merchant_name:
        return f"Merchant: {merchant_name}. {base}"
    return base


def semantic_category_match(
    transaction: Transaction,
    categories: list[tuple[int, str]],
    merchant_name: Optional[str] = None,
    threshold: float = 0.25,
    top_k: int = 5,
) -> list[tuple[int, str, float]]:
    """Rank budget categories by semantic similarity to the transaction.

    Returns list of (category_id, category_name, score 0-100) sorted descending.
    """
    if not categories:
        return []

    model = _get_sentence_model()
    transaction_text = _format_for_category_embedding(transaction, merchant_name)
    transaction_vec = model.encode(transaction_text, convert_to_numpy=True)

    category_vecs = _get_category_embeddings(categories)

    t_norm = transaction_vec / (np.linalg.norm(transaction_vec) + 1e-8)
    c_norms = category_vecs / (np.linalg.norm(category_vecs, axis=1, keepdims=True) + 1e-8)
    scores = c_norms @ t_norm

    results = [
        (categories[i][0], categories[i][1], float(scores[i]) * 100)
        for i in range(len(categories))
        if scores[i] >= threshold
    ]
    return sorted(results, key=lambda x: x[2], reverse=True)[:top_k]


# ---------------------------------------------------------------------------
# User interaction helpers
# ---------------------------------------------------------------------------

def _pick_from_full_list(categories: list[tuple[int, str]]) -> Optional[tuple[int, str]]:
    """Display all categories and return the user's choice."""
    print("\nAll categories:")
    for idx, (cat_id, name) in enumerate(categories, 1):
        print(f"  {idx:2}. {name}")
    while True:
        raw = input(f"Select (1-{len(categories)}): ").strip()
        try:
            n = int(raw)
            if 1 <= n <= len(categories):
                return categories[n - 1]
        except ValueError:
            pass
        print(f"  Enter a number between 1 and {len(categories)}.")


def _collect_splits(
    total: float,
    categories: list[tuple[int, str]],
) -> Optional[list[tuple[int, float, str]]]:
    """Collect (category_id, amount, note) split entries that sum to total."""
    splits: list[tuple[int, float, str]] = []
    remaining = round(total, 2)
    print(f"\nSplit mode — total: ${total:.2f}")

    while remaining > 0.005:
        print(f"  Remaining: ${remaining:.2f}")
        cat = _pick_from_full_list(categories)
        if cat is None:
            return None

        while True:
            raw = input(f"  Amount for '{cat[1]}' (up to ${remaining:.2f}): ").strip()
            try:
                amt = round(float(raw), 2)
                if 0 < amt <= remaining + 0.005:
                    break
            except ValueError:
                pass
            print(f"  Enter a value between 0.01 and {remaining:.2f}.")

        note = input("  Note (optional, press Enter to skip): ").strip()
        splits.append((cat[0], amt, note))
        remaining = round(remaining - amt, 2)

    return splits


# ---------------------------------------------------------------------------
# Receipt-aware helpers
# ---------------------------------------------------------------------------

def get_receipt_for_transaction(transaction_id: int, db_path: str) -> Optional[dict]:
    """Return the matched receipt row for a transaction, or None."""
    with get_session() as session:
        row = session.execute(text('''
            SELECT id, business_name, business_address, transaction_date, subtotal, tax, total
            FROM receipts WHERE transaction_id = :tid AND status IN ("matched", "processed")
            ORDER BY id DESC LIMIT 1
        '''), {"tid": transaction_id}).fetchone()
    if not row:
        return None
    keys = ("id", "business_name", "business_address", "transaction_date", "subtotal", "tax", "total")
    return dict(zip(keys, row))


def get_receipt_items(receipt_id: int, db_path: str) -> list[dict]:
    """Return all line items for a receipt."""
    with get_session() as session:
        rows = session.execute(text('''
            SELECT id, name, quantity, unit_price, total_price, tax_amount, budget_category_id
            FROM receipt_items WHERE receipt_id = :rid ORDER BY id
        '''), {"rid": receipt_id}).fetchall()
    keys = ("id", "name", "quantity", "unit_price", "total_price", "tax_amount", "budget_category_id")
    return [dict(zip(keys, r)) for r in rows]


def _relevant_categories_for_item(
    item_name: str,
    merchant_name: Optional[str],
    categories: list[tuple[int, str]],
    top_k: int = 8,
) -> list[tuple[int, str, float]]:
    """Rank categories by relevance to a specific receipt line item."""
    model = _get_sentence_model()
    query = f"Item: {item_name}"
    if merchant_name:
        query = f"Merchant: {merchant_name}. {query}"

    vec    = model.encode(query, convert_to_numpy=True)
    c_vecs = _get_category_embeddings(categories)

    t_norm = vec / (np.linalg.norm(vec) + 1e-8)
    c_norm = c_vecs / (np.linalg.norm(c_vecs, axis=1, keepdims=True) + 1e-8)
    scores = c_norm @ t_norm

    results = [(categories[i][0], categories[i][1], float(scores[i]) * 100)
               for i in range(len(categories))]
    return sorted(results, key=lambda x: x[2], reverse=True)[:top_k]


def _edit_receipt_items(items: list[dict]) -> Optional[list[dict]]:
    """
    Show receipt items and let the user correct OCR errors before categorising.
    Returns the (possibly edited) item list, or None if the user chose to skip.
    """
    edited = [dict(item) for item in items]

    def _show():
        print(f"\n  Receipt items ({len(edited)}):")
        for idx, it in enumerate(edited, 1):
            qty    = it.get("quantity") or 1
            price  = it.get("total_price") or 0.0
            q_str  = f" ×{qty:.0f}" if qty and qty != 1 else ""
            print(f"    {idx:2}. {it['name']}{q_str}  ${price:.2f}")

    _show()
    print("\n  [E]dit item  [D]elete item  [A]dd item  [C]ontinue  [S]kip receipt")

    while True:
        action = input("\n  Action [C]: ").strip().upper() or "C"

        if action == "C":
            return edited
        if action == "S":
            return None

        if action == "E":
            raw = input("    Item number to edit: ").strip()
            try:
                n = int(raw)
                if 1 <= n <= len(edited):
                    it       = edited[n - 1]
                    new_name = input(f"    Name [{it['name']}]: ").strip()
                    if new_name:
                        it["name"] = new_name
                    new_price = input(f"    Price [{it.get('total_price', 0):.2f}]: ").strip()
                    if new_price:
                        try:
                            it["total_price"] = round(float(new_price), 2)
                        except ValueError:
                            print("    Invalid price, keeping original.")
                    new_tax = input(f"    Tax amount [{it.get('tax_amount', 0):.2f}]: ").strip()
                    if new_tax:
                        try:
                            it["tax_amount"] = round(float(new_tax), 2)
                        except ValueError:
                            print("    Invalid tax, keeping original.")
            except ValueError:
                print("    Invalid number.")

        elif action == "D":
            raw = input("    Item number to delete: ").strip()
            try:
                n = int(raw)
                if 1 <= n <= len(edited):
                    print(f"    Removed: {edited.pop(n - 1)['name']}")
            except ValueError:
                print("    Invalid number.")

        elif action == "A":
            name = input("    Item name: ").strip()
            if name:
                price_raw = input("    Price: ").strip()
                try:
                    price = round(float(price_raw), 2)
                    edited.append({
                        "id": None, "name": name, "quantity": 1.0,
                        "unit_price": price, "total_price": price,
                        "tax_amount": 0.0, "budget_category_id": None,
                    })
                    print(f"    Added: {name}  ${price:.2f}")
                except ValueError:
                    print("    Invalid price.")

        _show()


def _save_receipt_item_categories(
    items: list[dict],
    splits: list[tuple[int, float, str]],
    db_path: str,
) -> None:
    """Write back the chosen category for each receipt item (by position)."""
    with get_session() as session:
        for item, (cat_id, _, _) in zip(items, splits):
            if item.get("id") is not None:
                session.execute(
                    text("UPDATE receipt_items SET budget_category_id = :cid WHERE id = :iid"),
                    {"cid": cat_id, "iid": item["id"]}
                )


def receipt_aware_split(
    transaction: 'Transaction',
    receipt: dict,
    items: list[dict],
    categories: list[tuple[int, str]],
    db_path: str,
) -> Optional[list[tuple[int, float, str]]]:
    """
    Receipt-guided split: let the user edit OCR items then assign a category
    to each one.  Returns (category_id, amount, note) splits or None to cancel.
    """
    print(f"\n{'='*60}")
    print("  Receipt found for this transaction:")
    print(f"  Business : {receipt.get('business_name') or 'Unknown'}")
    if receipt.get("business_address"):
        print(f"  Address  : {receipt['business_address']}")
    print(f"  Date     : {receipt.get('transaction_date') or 'Unknown'}")
    total_val = receipt.get("total") or abs(transaction.amount)
    print(f"  Total    : ${total_val:.2f}")
    print(f"{'='*60}")

    merchant_name = receipt.get("business_name")

    edited = _edit_receipt_items(items)
    if edited is None:
        return None  # User chose to skip receipt, fall through to manual split

    splits: list[tuple[int, float, str]] = []

    for item in edited:
        item_name  = item["name"]
        item_price = item.get("total_price") or 0.0

        rel_cats = _relevant_categories_for_item(item_name, merchant_name, categories)

        print(f"\n  Item: '{item_name}'  ${item_price:.2f}")
        if item.get("tax_amount"):
            print(f"    (tax: ${item['tax_amount']:.2f})")
        print("  Suggested categories:")
        for idx, (_, name, score) in enumerate(rel_cats, 1):
            print(f"    {idx}. {name} ({score:.0f}%)")
        browse_opt = len(rel_cats) + 1
        print(f"    {browse_opt}. Browse all categories")

        while True:
            raw = input(f"  Category (1-{browse_opt}): ").strip()
            try:
                n = int(raw)
                if 1 <= n <= len(rel_cats):
                    cat_id, _, _ = rel_cats[n - 1]
                    splits.append((cat_id, item_price, item_name))
                    break
                if n == browse_opt:
                    cat = _pick_from_full_list(categories)
                    if cat:
                        splits.append((cat[0], item_price, item_name))
                        break
            except ValueError:
                pass
            print(f"  Enter a number between 1 and {browse_opt}.")

    _save_receipt_item_categories(edited, splits, db_path)
    return splits


# ---------------------------------------------------------------------------
# User interaction — category choice
# ---------------------------------------------------------------------------

def ask_user_category_choice(
    transaction: 'Transaction',
    candidates: list[tuple[int, str, float]],
    categories: list[tuple[int, str]],
    db_path: str,
    merchant_name: Optional[str] = None,
) -> Optional[list[tuple[int, float, str]]]:
    """Prompt the user to assign a category or split a transaction.

    Returns a list of (category_id, amount, note) tuples:
      - One entry for a single-category assignment.
      - Multiple entries if the user chose to split.
      - None if the user skipped.
    """
    total = abs(transaction.amount)
    header = f"Transaction: '{transaction.description}'"
    if merchant_name:
        header += f"  [{merchant_name}]"
    header += f"  ${total:.2f}  {transaction.date}"
    print(f"\n{header}")

    if candidates:
        print("Suggested categories:")
        for idx, (_, name, score) in enumerate(candidates, 1):
            print(f"  {idx}. {name} ({score:.0f}%)")
        offset = len(candidates)
    else:
        print("  No suggestions found.")
        offset = 0

    manual_opt = offset + 1
    split_opt  = offset + 2
    skip_opt   = offset + 3

    print(f"  {manual_opt}. Browse all categories")
    print(f"  {split_opt}. Split transaction")
    print(f"  {skip_opt}. Skip")

    while True:
        raw = input(f"\nSelect (1-{skip_opt}): ").strip()
        try:
            n = int(raw)
        except ValueError:
            print("  Enter a number.")
            continue

        if 1 <= n <= offset:
            cat_id, _, _ = candidates[n - 1]
            return [(cat_id, total, "")]

        if n == manual_opt:
            cat = _pick_from_full_list(categories)
            if cat:
                return [(cat[0], total, "")]

        elif n == split_opt:
            # Check for a matched receipt before falling back to manual split
            receipt = get_receipt_for_transaction(transaction.id, db_path)
            if receipt:
                items  = get_receipt_items(receipt["id"], db_path)
                result = receipt_aware_split(transaction, receipt, items, categories, db_path)
                if result is not None:
                    return result
            # No receipt (or user skipped it) — manual split
            return _collect_splits(total, categories)

        elif n == skip_opt:
            return None

        else:
            print(f"  Enter a number between 1 and {skip_opt}.")


# ---------------------------------------------------------------------------
# Saving results
# ---------------------------------------------------------------------------

def save_single_category(
    transaction_id: int,
    category_id: int,
    db_path: str,
) -> None:
    with get_session() as session:
        session.execute(
            text("UPDATE transactions SET budget_category_id = :cid WHERE id = :tid"),
            {"cid": category_id, "tid": transaction_id}
        )


def save_split_categories(
    transaction_id: int,
    splits: list[tuple[int, float, str]],
    categories: list[tuple[int, str]],
    db_path: str,
) -> None:
    """Write split rows and mark the transaction as split."""
    cat_name_map = {cat_id: name for cat_id, name in categories}
    with get_session() as session:
        for cat_id, amount, note in splits:
            session.execute(text('''
                INSERT INTO transaction_splits (transaction_id, amount, budget_category, note)
                VALUES (:tid, :amount, :cat, :note)
            '''), {"tid": transaction_id, "amount": amount,
                   "cat": cat_name_map.get(cat_id, ""), "note": note})
        session.execute(
            text("UPDATE transactions SET split = 1 WHERE id = :tid"),
            {"tid": transaction_id}
        )


# ---------------------------------------------------------------------------
# Full matching pipeline
# ---------------------------------------------------------------------------

def match_category(
    transaction: Transaction,
    merchant_id: Optional[int],
    merchant_name: Optional[str],
    categories: list[tuple[int, str]],
    db_path: str,
) -> Optional[list[tuple[int, float, str]]]:
    """Assign a category (or split) to a single transaction.

    Pipeline:
      1. Merchant default category — if the merchant already has a known category,
         confirm with the user.
      2. Semantic match — use the sentence transformer to rank categories.
      3. User fallback — present choices (including split and manual browse).

    Returns a list of (category_id, amount, note) tuples, or None if skipped.
    """
    total = abs(transaction.amount)

    # Step 1: Merchant default category
    if merchant_id is not None:
        default_cat_id = get_merchant_default_category(merchant_id, db_path)
        if default_cat_id is not None:
            default_name = next((n for cid, n in categories if cid == default_cat_id), None)
            if default_name:
                print(f"\n[Merchant default] '{transaction.description}'  ${total:.2f}  {transaction.date}")
                print(f"  Suggested: {default_name} (from past transactions with {merchant_name})")
                confirm = input("Accept? [y/n]: ").strip().lower()
                if confirm in ('y', 'yes', ''):
                    return [(default_cat_id, total, "")]

    # Step 2: Semantic category match
    candidates = semantic_category_match(transaction, categories, merchant_name)

    # Step 3: User interaction (candidates may be empty — ask_user handles that)
    result = ask_user_category_choice(transaction, candidates, categories, db_path, merchant_name)
    return result


def run_category_matching(db_path: str) -> None:
    """Process all transactions that are missing a budget category."""
    rows = load_transactions_without_categories(db_path)
    if not rows:
        print("No uncategorised transactions found.")
        return

    categories = load_categories(db_path)
    if not categories:
        print("No categories in database. Run setup first.")
        return

    print(f"\nFound {len(rows)} uncategorised transaction(s).")
    # Pre-compute category embeddings once for the whole session
    _get_category_embeddings(categories)

    matched = 0
    skipped = 0

    for i, row in enumerate(rows, 1):
        from datetime import date as _date
        raw_date = row["date"]
        parsed_date = _date.fromisoformat(raw_date) if isinstance(raw_date, str) else raw_date
        transaction = Transaction(
            id=row["id"],
            account_name=row["account_name"],
            date=parsed_date,
            amount=row["amount"],
            description=row["description"],
            bank_category=row["bank_category"],
        )
        merchant_id: Optional[int] = row["merchant_name_id"]
        merchant_name: Optional[str] = row["merchant_name"]

        print(f"\n[{i}/{len(rows)}]")
        result = match_category(transaction, merchant_id, merchant_name, categories, db_path)

        if result is None:
            skipped += 1
            continue

        if len(result) == 1:
            cat_id, _, _ = result[0]
            save_single_category(transaction.id, cat_id, db_path)
            # Remember this category as the merchant's default for next time
            if merchant_id is not None:
                set_merchant_default_category(merchant_id, cat_id, db_path)
            matched += 1
        else:
            save_split_categories(transaction.id, result, categories, db_path)
            matched += 1

    print(f"\nDone. Categorised: {matched}, Skipped: {skipped}")

    # Embed any transactions that now have both merchant and category assigned
    try:
        from finance_rag.embeddings import embed_all_complete_transactions
        n = embed_all_complete_transactions()
        if n:
            print(f"[Embeddings] Indexed {n} complete transaction(s) into vector store.")
    except Exception as e:
        print(f"[Embeddings] Warning: could not update vector store: {e}")
