
from dataclasses import dataclass
from datetime import date, datetime
import math
from typing import Counter, List, Optional, cast
from finance_rag.database import get_session
from sqlalchemy import text
import re
import json
from scipy import stats
from rapidfuzz import fuzz

MERCHANT_NAMES = [
    "Amazon",
    "Applebee's",
    "ASHRAE",
    "Atilano's Mexican Food",
    "Avista",
    "Barney's Harvest Food",
    "Washington Paid Family and Medical Leave",
    "Banner Life Insurance",
    "Capital One",
    "Country Financial",
    "Xfinity",
    "Conoco",
    "Old Navy",
    "Target",
    "Walmart",
    "Discovery+",
    "Cash Deposit",
    "Google One",
    "Hulu",
    "Inland Empire Chapter of ASHRAE",
    "Jewelers Mutual",
    "Jubilee Dance",
    "Les Schwab Tires",
    "Door Dash",
    "Mitchell's",
    "Nom Nom",
    "Mr. Cooper",
    "STCU",
    "Panda Express",
    "Venmo",
    "L&S Engineering",
    "Providence Medical Group",
    "A1 Smoke Shop",
    "Amerimart",
    "That Cove",
    "Burger King",
    "Costco Gas",
    "Costco",
    "Dollar Tree",
    "Dutch Bros",
    "GoFundMe",
    "Grocery Outlet",
    "Hauser Smoke Shop",
    "HICO Village",
    "McDonald's",
    "Papa Murphy's",
    "Qdoba",
    "Rosauers",
    "Safeway",
    "Sam's Stop and Shop",
    "Spangle Foods",
    "Taco Bell",
    "The Home Depot",
    "Three Sisters Restaurant",
    "Valley Vision Center",
    "Walgreens",
    "Winco Foods",
    "Yoke's Fresh Market",
    "PureTalk",
    "Red Robin",
    "Remote Deposit",
    "Sacred Heart Parking",
    "Mous US",
    "Spokane County Environmental Services",
    "Spokane County Water District",
    "Spokane Emergency Physicians",
    "Spokane Urology",
    "IRS Treasury",
    "The Car Park",
    "Trader Joe's",
    "Vaqueros Mexican Restaurant",
    "Adventist Giving",
    "Waste Management"
]

class Transaction:
    
    def __init__(self, id: int, account_name: str, date: date, amount: float, description: str, bank_category: str, merchant_name_id = None, budget_category_id = None):
        self.id = id
        self.account_name = account_name
        self.date = date
        self.amount = amount
        self.description = self._clean_description(description)
        self.bank_category = bank_category
        self.merchant_name_id = merchant_name_id
        self.budget_category_id = budget_category_id

    def _clean_description(self, desc: str) -> str:
        """ Clean and standardize transaction descriptions for better merchant matching. """

        # Apply transformations in sequence
        cleaned = desc.lower().strip()
        cleaned = re.sub(r'^purchase\b\s+', '', cleaned) # Remove leading 'Purchase'
        cleaned = cleaned.split(',')[0]  # Split string at commas and take first part
        
        # Define all substitutions
        substitutions = [
            (r'\+', 'plus'),   # Replace '+' with 'plus'
            (r'\b(?:llc|inc|ltd|co|corp|com)\b', '', re.I), # Remove common business suffixes
            (r'\bID(?=\S*\d{4})\S+\b', '', re.I), # Remove patterns like 'ID******1099' or 'ID9916001099'
            (r'#\d*\b', ''), # Remove store numbers like '#2539'
            (r'\d{10,}', ''), # Remove likely phone numbers
            (r'\s+', ' '),  # Normalize whitespace
        ]
        
        for pattern, *args in substitutions:
            flags: int = int(args[1]) if len(args) > 1 else 0
            replacement: str = str(args[0]) if args else ''
            cleaned = re.sub(cast(str, pattern), replacement, cleaned, flags=flags)

        return cleaned.strip()

    def get_day_of_week(self) -> str:
        """ Return the day of the week as a number (0-6) for a given date object. """
        return self.date.strftime('%w')

    def get_day_of_month(self) -> int:
        """ Return the day of the month for a given date object. """
        return self.date.day

    def get_month(self) -> str:
        """ Return the month for a given date object. """
        return self.date.strftime('%m')

def load_transaction_without_merchants(db_path: str) -> list[Transaction]:
    """ Load a transaction from a database. """
    with get_session() as session:
        rows = session.execute(text('''
            SELECT
                t.id,
                a.name AS account_name,
                t.date,
                t.amount,
                t.description,
                t.bank_category
            FROM transactions t
            INNER JOIN account_names a ON t.account_name_id = a.id
            WHERE t.merchant_name_id IS NULL AND t.description IS NOT NULL
        ''')).fetchall()

    transactions = []
    for row in rows:
        transaction = Transaction(
            id=row[0],
            account_name=row[1],
            date=date.fromisoformat(row[2]) if isinstance(row[2], str) else row[2],
            amount=row[3],
            description=row[4],
            bank_category=row[5],
        )
        transactions.append(transaction)
    return transactions
    
def match_merchant_aliases(db_path: str, transaction: Transaction) -> tuple[int, int] | None:
    """ Match cleaned descriptions to merchant names in the database directly. """
    with get_session() as session:
        match = session.execute(
            text("SELECT merchant_id FROM merchant_aliases WHERE alias = :alias"),
            {"alias": transaction.description}
        ).fetchone()
    if match:
        return (match[0], transaction.id)
    return None

def merchant_name_list(db_path: str) -> list[str]:
    """ Get a list of merchant names from the database. """
    with get_session() as session:
        rows = session.execute(text("SELECT DISTINCT name FROM merchant_aliases")).fetchall()
    return [row[0] for row in rows]

class Merchant:
    def __init__(
            self,
            id: int,
            name: str,
            amounts = None,
            days_of_week = None,
            days_of_month = None,
            months = None,
            transaction_count: int = 0,
            day_of_week_counts: Optional[str] = None,
            day_of_month_counts: Optional[str] = None,
            month_of_year_counts: Optional[str] = None,
            ):

        self.id = id
        self.name = name
        self.amounts = amounts
        self.days_of_week = days_of_week
        self.days_of_month = days_of_month
        self.months = months
        self.transaction_count = transaction_count
        self.day_of_week_counts = day_of_week_counts
        self.day_of_month_counts = day_of_month_counts
        self.month_of_year_counts = month_of_year_counts

    def get_amount_stats(self):
        """ Return amount statistics as a dictionary. """
        if self.amounts:
            amounts = [float(x) for x in self.amounts.split(',')]
        else:
            return None
        return {
            "amount_max": max(amounts),
            "amount_min": min(amounts),
            "amount_mean": sum(amounts) / len(amounts),
            "amount_std": (sum((x - (sum(amounts) / len(amounts))) ** 2 for x in amounts) / len(amounts)) ** 0.5
        }
    
    def get_days_of_week(self):
        """ Get days of week as a dictionary with counts. 
        Example: {'0': 5, '1': 10, ...} """
        if self.days_of_week:
            return dict(Counter([int(x) for x in self.days_of_week.split(',')]))
        else:
            return None
    
    def get_days_of_month(self):
        """ Get days of month as a dictionary with counts. 
        Example: {'0': 5, '1': 10, ...} """
        if self.days_of_month:
            return dict(Counter([int(x) for x in self.days_of_month.split(',')]))
        else:
            return None
    
    def get_months(self):
        """ Get months as a dictionary with counts. 
        Example: {'0': 5, '1': 10, ...} """
        if self.months:
            return dict(Counter([int(x) for x in self.months.split(',')]))
        else:
            return None

def load_merchants(db_path: str) -> list[Merchant]:
    """ Load merchant from a database. """
    with get_session() as session:
        rows = session.execute(text('''
            SELECT id, name, amount, days_of_week, days_of_month, months
            FROM merchant_names
        ''')).fetchall()

    merchants = []
    for row in rows:
        merchant = Merchant(
            id=row[0],
            name=row[1],
            amounts=row[2],
            days_of_week=row[3],
            days_of_month=row[4],
            months=row[5],
        )
        merchants.append(merchant)
    return merchants

def add_to_data_string(new_data: str, existing_data: str | None) -> str:
    if existing_data:
        return new_data + ',' + existing_data
    else:
        return new_data

def find_similar_merchants(merchant_name: str, db_path: str, threshold: int = 94, top_k: int = 10) -> list[tuple]:
    """Find merchants similar to the given name using fuzzy matching.

    Args:
        merchant_name: The merchant name to search for
        db_path: Path to the database
        threshold: Minimum similarity score (0-100) to consider a match
        top_k: Maximum number of similar merchants to return

    Returns:
        List of tuples (merchant_id, merchant_name, similarity_score) sorted by score
    """
    with get_session() as session:
        existing_merchants = session.execute(text('SELECT id, name FROM merchant_names')).fetchall()

    similar = []
    for row in existing_merchants:
        merchant_id = row[0]
        existing_name = row[1]

        score = fuzz.token_set_ratio(merchant_name.lower(), existing_name.lower())

        if score >= threshold:
            similar.append((merchant_id, existing_name, score))

    return sorted(similar, key=lambda x: x[2], reverse=True)


def ask_user_merchant_choice(merchant_name: str, similar_merchants: list[tuple]) -> int | str:
    """Prompt user to choose between existing or new merchant.
    
    Args:
        merchant_name: The new merchant name being added
        similar_merchants: List of similar merchants from fuzzy matching
    
    Returns:
        Either the merchant_id (int) of the selected existing merchant, or the new merchant_name (str)
    """
    print(f"\nMerchant '{merchant_name}' not found exactly.")
    print(f"Found {len(similar_merchants)} similar merchant(s):\n")
    
    for idx, (merchant_id, existing_name, score) in enumerate(similar_merchants, 1):
        print(f"  {idx}. {existing_name} (similarity: {score}%)")
    
    print(f"  {len(similar_merchants) + 1}. Create new merchant: '{merchant_name}'")
    
    while True:
        try:
            choice = input(f"\nSelect option (1-{len(similar_merchants) + 1}): ").strip()
            choice_num = int(choice)
            
            if 1 <= choice_num <= len(similar_merchants):
                return similar_merchants[choice_num - 1][0]  # Return merchant_id
            elif choice_num == len(similar_merchants) + 1:
                return merchant_name  # Return new merchant name
            else:
                print(f"Invalid choice. Please enter a number between 1 and {len(similar_merchants) + 1}")
        except ValueError:
            print("Invalid input. Please enter a number.")

def _get_merchant_stats(session, merchant_id: int) -> tuple:
    """Return (amount, days_of_week, days_of_month, months) for a merchant."""
    row = session.execute(
        text("SELECT amount, days_of_week, days_of_month, months FROM merchant_names WHERE id = :id"),
        {"id": merchant_id}
    ).fetchone()
    return (row[0], row[1], row[2], row[3]) if row else (None, None, None, None)


def _apply_merchant_stat_update(session, merchant_id: int, amount: str, day_of_week: str, day_of_month: str, month: str) -> None:
    cur_amount, cur_dow, cur_dom, cur_months = _get_merchant_stats(session, merchant_id)
    session.execute(text('''
        UPDATE merchant_names
        SET amount = :amount, days_of_week = :dow, days_of_month = :dom, months = :months
        WHERE id = :id
    '''), {
        "amount": add_to_data_string(amount, cur_amount),
        "dow":    add_to_data_string(day_of_week, cur_dow),
        "dom":    add_to_data_string(day_of_month, cur_dom),
        "months": add_to_data_string(month, cur_months),
        "id":     merchant_id,
    })


def update_merchants(update: tuple, db_path: str) -> int | None:
    """Update or insert merchant in merchant_names table.

    Args:
        update: Tuple of (merchant_name, amount as float, transaction date as date)
        db_path: Path to the database

    Returns:
        The merchant_id (int) of the updated or newly created merchant
    """
    merchant_name = update[0]
    amount = str(update[1])
    day_of_week = str(update[2].strftime('%w'))
    day_of_month = str(update[2].day)
    month = str(update[2].month)

    with get_session() as session:
        exact_match = session.execute(
            text("SELECT id FROM merchant_names WHERE name = :name"),
            {"name": merchant_name}
        ).fetchone()

        if exact_match:
            merchant_id = exact_match[0]
            _apply_merchant_stat_update(session, merchant_id, amount, day_of_week, day_of_month, month)
            print(f"Updated existing merchant: {merchant_name} (ID: {merchant_id})")
            return merchant_id

        # No exact match — look for similar merchants
        similar_merchants = find_similar_merchants(merchant_name, db_path, threshold=80)

        if similar_merchants:
            choice = ask_user_merchant_choice(merchant_name, similar_merchants)

            if isinstance(choice, int):
                merchant_id = choice
                _apply_merchant_stat_update(session, merchant_id, amount, day_of_week, day_of_month, month)
                name_row = session.execute(
                    text("SELECT name FROM merchant_names WHERE id = :id"),
                    {"id": merchant_id}
                ).fetchone()
                print(f"Updated similar merchant: {name_row[0] if name_row else merchant_id} (ID: {merchant_id})")
                return merchant_id
            else:
                merchant_name = choice

        # Create new merchant entry
        result = session.execute(text('''
            INSERT INTO merchant_names (name, amount, days_of_week, days_of_month, months)
            VALUES (:name, :amount, :dow, :dom, :months)
        '''), {
            "name": merchant_name, "amount": amount,
            "dow": day_of_week, "dom": day_of_month, "months": month,
        })
        merchant_id = result.lastrowid
        print(f"Created new merchant: {merchant_name} (ID: {merchant_id})")
        return merchant_id

@ dataclass
class MerchantAlias:
    id: int
    merchant_id: int
    alias: str

def amount_boost(amount: float, merchant: Merchant) -> float:
    amount_stats = merchant.get_amount_stats()
    if not amount_stats:
        return 1.0
    
    mean = amount_stats["amount_mean"]
    std = amount_stats["amount_std"]
    
    # If very low variance (e.g., subscription), use tighter matching
    if std is None or std < 0.01 * mean:  # <1% variance
        # Exact amount match for subscriptions/fixed prices
        if abs(amount - mean) < 0.01:
            return 1.5
        else:
            return 0.3  # Wrong amount for a fixed-price merchant
    
    # Standard z-score matching for variable amounts
    z = abs(amount - mean) / std
    boost = 0.5 + math.exp(-z / 2.0)
    
    return max(0.1, min(boost, 1.5))

def date_boost(date: date, merchant: Merchant) -> float:
    """
    Calculate boost based on date pattern matching.
    
    Returns multiplier in range [0.3, 1.5]:
    - 1.5: transaction on highly typical day/date
    - 1.0: neutral (no pattern or insufficient data)
    - 0.3: transaction on highly atypical day/date
    """
    # Need meaningful sample size for patterns
    if merchant.transaction_count < 15:
        return 1.0
    
    total = merchant.transaction_count
    boost_factors = []
    
    # --- Day of Week Pattern ---
    dow = date.weekday()  # 0=Mon, 6=Sun
    dow_counts = json.loads(merchant.day_of_week_counts or "{}")
    dow_observed = dow_counts.get(str(dow), 0) / total
    dow_expected = 1.0 / 7  # ~14.3%
    
    # Calculate ratio: >1 means more frequent than expected
    dow_ratio = dow_observed / dow_expected if dow_expected > 0 else 1.0
    
    # Convert to boost with smooth curve
    # ratio=2.0 (2x expected) → boost≈1.3
    # ratio=1.0 (as expected)  → boost=1.0
    # ratio=0.5 (half expected)→ boost≈0.8
    # ratio=0.0 (never seen)   → boost≈0.5
    dow_boost = 0.5 + 0.5 * math.tanh(math.log(max(dow_ratio, 0.1)))
    boost_factors.append(("dow", dow_boost))
    
    # --- Day of Month Pattern (for recurring bills/subscriptions) ---
    dom = date.day
    dom_counts = json.loads(merchant.day_of_month_counts or "{}")
    dom_observed = dom_counts.get(str(dom), 0) / total
    dom_expected = 1.0 / 30  # ~3.3% (approximate)
    
    # Only apply if there's a strong pattern (e.g., monthly subscription)
    if dom_observed > dom_expected * 3:  # Appears 3x+ more than random
        dom_ratio = dom_observed / dom_expected
        dom_boost = 1.0 + 0.3 * math.log(dom_ratio)  # Modest boost for strong patterns
        boost_factors.append(("dom", min(dom_boost, 1.4)))
    elif total >= 30 and dom_observed == 0:
        # Never seen this day-of-month with enough data → penalize
        boost_factors.append(("dom", 0.7))
    
    # --- Month Pattern (for seasonal/annual transactions) ---
    moy = date.month
    moy_counts = json.loads(merchant.month_of_year_counts or "{}")
    moy_observed = moy_counts.get(str(moy), 0) / total
    moy_expected = 1.0 / 12  # ~8.3%
    
    # Only apply if strong seasonal pattern OR strong anti-pattern
    if moy_observed > moy_expected * 2:  # Strong seasonal affinity
        moy_boost = 1.2
        boost_factors.append(("moy", moy_boost))
    elif total >= 24 and moy_observed == 0:
        # Never seen this month with 2+ years of data
        boost_factors.append(("moy", 0.6))
    
    # --- Combine Factors ---
    if not boost_factors:
        return 1.0
    
    # Multiply factors together (not additive)
    combined_boost = 1.0
    for _, factor in boost_factors:
        combined_boost *= factor
    
    # Clamp to reasonable range
    return max(0.3, min(combined_boost, 1.5))

def _save_alias(db_path: str, merchant_id: int, alias: str) -> None:
    """Save a new alias for a merchant, ignoring duplicates."""
    with get_session() as session:
        session.execute(
            text("INSERT OR IGNORE INTO merchant_aliases (merchant_id, alias) VALUES (:mid, :alias)"),
            {"mid": merchant_id, "alias": alias}
        )


def _update_merchant_stats(merchant_id: int, amount: float, transaction_date, db_path: str) -> None:
    """Append amount and date data to an existing merchant record."""
    day_of_week = str(transaction_date.strftime('%w'))
    day_of_month = str(transaction_date.day)
    month = str(transaction_date.month)

    with get_session() as session:
        _apply_merchant_stat_update(session, merchant_id, str(amount), day_of_week, day_of_month, month)


def no_match_ask_user(transaction: Transaction) -> str:
    """Ask user to supply a merchant name when no automated match was found.

    Returns the merchant name string, or empty string to skip.
    """
    print(f"\nNo match found for: '{transaction.description}'")
    print(f"  Amount: ${transaction.amount:.2f}   Date: {transaction.date}")
    while True:
        name = input("Enter merchant name (or press Enter to skip): ").strip()
        if not name:
            return ''
        confirm = input(f"Create merchant '{name}'? [y/n]: ").strip().lower()
        if confirm in ('y', 'yes'):
            return name


_sentence_model = None


def _get_sentence_model():
    """Lazy-load the sentence transformer model (downloaded once, cached in memory)."""
    global _sentence_model
    if _sentence_model is None:
        from sentence_transformers import SentenceTransformer
        print("Loading sentence transformer model (first use only)...")
        _sentence_model = SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')
    return _sentence_model


def format_transaction_for_embedding(transaction: Transaction) -> str:
    """Format transaction data as a natural language sentence for semantic embedding.

    Encodes description, amount, and date context into a single string so the
    sentence transformer can reason about it as a whole.
    """
    day_names = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
    month_names = ['January', 'February', 'March', 'April', 'May', 'June',
                   'July', 'August', 'September', 'October', 'November', 'December']
    day_name = day_names[int(transaction.get_day_of_week())]
    month_name = month_names[transaction.date.month - 1]

    parts = [f"Purchase: {transaction.description}"]
    parts.append(f"Amount: ${abs(transaction.amount):.2f}")
    parts.append(f"Date: {day_name} {month_name} {transaction.get_day_of_month()}")
    if transaction.bank_category:
        parts.append(f"Category: {transaction.bank_category}")
    return ". ".join(parts)


def sentence_transformer_match(
    transaction: Transaction,
    merchants: list,
    threshold: float = 0.30,
    top_k: int = 5,
) -> list[tuple[int, str, float]]:
    """Find merchants by semantic similarity using a sentence transformer.

    Encodes the transaction as a natural language sentence alongside each
    merchant name, then ranks by cosine similarity.

    Returns list of (merchant_id, merchant_name, similarity_score 0-100) sorted descending.
    """
    import numpy as np

    if not merchants:
        return []

    model = _get_sentence_model()

    transaction_text = format_transaction_for_embedding(transaction)
    merchant_texts = [m.name for m in merchants]

    transaction_vec = model.encode(transaction_text, convert_to_numpy=True)
    merchant_vecs = model.encode(merchant_texts, convert_to_numpy=True, show_progress_bar=False)

    # Cosine similarity: dot product of normalised vectors
    t_norm = transaction_vec / (np.linalg.norm(transaction_vec) + 1e-8)
    m_norms = merchant_vecs / (np.linalg.norm(merchant_vecs, axis=1, keepdims=True) + 1e-8)
    scores = m_norms @ t_norm

    results = [
        (merchants[i].id, merchants[i].name, float(scores[i]) * 100)
        for i in range(len(merchants))
        if scores[i] >= threshold
    ]
    return sorted(results, key=lambda x: x[2], reverse=True)[:top_k]


def match_with_metadata(transaction: Transaction, db_path: str, merchants: list) -> Optional[int]:
    """Full matching pipeline for a single transaction.

    1. Exact alias lookup
    2. Fuzzy matching with amount/date boosting
    3. Sentence-transformer semantic match
    4. User confirmation / manual entry fallback

    Returns the merchant_id (int) or None if the user skipped.
    """
    # Step 1: Exact alias match
    alias_match = match_merchant_aliases(db_path, transaction)
    if alias_match:
        merchant_id = alias_match[0]
        _update_merchant_stats(merchant_id, transaction.amount, transaction.date, db_path)
        return merchant_id

    # Step 2: Fuzzy match with boosting
    candidates = find_similar_merchants(transaction.description, db_path, threshold=50, top_k=5)

    if candidates:
        merchant_map = {m.id: m for m in merchants}
        boosted: list[tuple[int, str, float]] = []
        for merchant_id, merchant_name, score in candidates:
            merchant_obj = merchant_map.get(merchant_id)
            boost = 1.0
            if merchant_obj:
                boost = amount_boost(transaction.amount, merchant_obj) * date_boost(transaction.date, merchant_obj)
            boosted.append((merchant_id, merchant_name, min(score * boost, 100.0)))

        boosted.sort(key=lambda x: x[2], reverse=True)
        best_id, best_name, best_score = boosted[0]

        # Single high-confidence match — confirm with user
        if best_score >= 94:
            print(f"\nBest match for '{transaction.description}': '{best_name}' ({best_score:.0f}% confidence)")
            confirm = input("Accept? [y/n]: ").strip().lower()
            if confirm in ('y', 'yes', ''):
                _save_alias(db_path, best_id, transaction.description)
                _update_merchant_stats(best_id, transaction.amount, transaction.date, db_path)
                return best_id

        # Present choices to user
        print(f"\nTransaction: '{transaction.description}'  ${transaction.amount:.2f}  {transaction.date}")
        choice = ask_user_merchant_choice(transaction.description, boosted)

        if isinstance(choice, int):
            _save_alias(db_path, choice, transaction.description)
            _update_merchant_stats(choice, transaction.amount, transaction.date, db_path)
            return choice
        else:
            # User selected "create new" — let them confirm/edit the name
            suggested = choice
            print(f"\nSuggested name: '{suggested}'")
            name_input = input("Enter merchant name (or press Enter to use suggestion): ").strip()
            final_name = name_input if name_input else suggested
            merchant_id = update_merchants((final_name, transaction.amount, transaction.date), db_path)
            if merchant_id:
                _save_alias(db_path, merchant_id, transaction.description)
            return merchant_id

    # Step 3: Sentence-transformer semantic match (fuzzy found nothing)
    st_candidates = sentence_transformer_match(transaction, merchants)
    if st_candidates:
        best_id, best_name, best_score = st_candidates[0]

        if best_score >= 94:
            print(f"\n[Semantic] Best match for '{transaction.description}': '{best_name}' ({best_score:.0f}% confidence)")
            confirm = input("Accept? [y/n]: ").strip().lower()
            if confirm in ('y', 'yes', ''):
                _save_alias(db_path, best_id, transaction.description)
                _update_merchant_stats(best_id, transaction.amount, transaction.date, db_path)
                return best_id

        print(f"\n[Semantic] Transaction: '{transaction.description}'  ${transaction.amount:.2f}  {transaction.date}")
        choice = ask_user_merchant_choice(transaction.description, st_candidates)

        if isinstance(choice, int):
            _save_alias(db_path, choice, transaction.description)
            _update_merchant_stats(choice, transaction.amount, transaction.date, db_path)
            return choice
        else:
            suggested = choice
            print(f"\nSuggested name: '{suggested}'")
            name_input = input("Enter merchant name (or press Enter to use suggestion): ").strip()
            final_name = name_input if name_input else suggested
            merchant_id = update_merchants((final_name, transaction.amount, transaction.date), db_path)
            if merchant_id:
                _save_alias(db_path, merchant_id, transaction.description)
            return merchant_id

    # Step 4: No matches from any method — ask user
    merchant_name = no_match_ask_user(transaction)
    if not merchant_name:
        return None
    merchant_id = update_merchants((merchant_name, transaction.amount, transaction.date), db_path)
    if merchant_id:
        _save_alias(db_path, merchant_id, transaction.description)
    return merchant_id


def run_merchant_matching(db_path: str) -> None:
    """Process all transactions without a merchant assignment."""
    transactions = load_transaction_without_merchants(db_path)
    if not transactions:
        print("No unmatched transactions found.")
        return

    print(f"\nFound {len(transactions)} unmatched transaction(s).")
    merchants = load_merchants(db_path)

    matched = 0
    skipped = 0
    for i, transaction in enumerate(transactions, 1):
        print(f"\n[{i}/{len(transactions)}]")
        merchant_id = match_with_metadata(transaction, db_path, merchants)
        if merchant_id is not None:
            with get_session() as session:
                session.execute(
                    text("UPDATE transactions SET merchant_name_id = :mid WHERE id = :tid"),
                    {"mid": merchant_id, "tid": transaction.id}
                )
            merchants = load_merchants(db_path)  # Refresh so new merchants are available
            matched += 1
        else:
            skipped += 1

    print(f"\nDone. Matched: {matched}, Skipped: {skipped}")

    # Embed any transactions that now have both merchant and category assigned
    try:
        from finance_rag.embeddings import embed_all_complete_transactions
        n = embed_all_complete_transactions()
        if n:
            print(f"[Embeddings] Indexed {n} complete transaction(s) into vector store.")
    except Exception as e:
        print(f"[Embeddings] Warning: could not update vector store: {e}")