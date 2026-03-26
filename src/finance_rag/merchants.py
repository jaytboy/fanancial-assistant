
from finance_rag import setup_db
import re
from datetime import datetime

# Description to Merchant Mapping

# Step 1 - Get all transactions without a merchant assigned
# Step 2 - Autodetect merchant using various methods
# Step 3 - If no match, ask user for input
# Step 4 - Store new merchant and alias in DB for future matching

def add_merchant(merchant_name: str) -> int | None:
    """ Add a new merchant to the database if it doesn't already exist. """
    with setup_db.get_db_connection(setup_db.DB_PATH) as conn:
        cursor = conn.cursor()
        # Check if merchant already exists
        cursor.execute("SELECT id FROM merchant_names WHERE name = ?", (merchant_name,)) # Do we want to look for veriant names here too? 
        result = cursor.fetchone()
        if result:
            return result["id"]  # Merchant already exists, return its ID

        # Insert new merchant
        cursor.execute("INSERT INTO merchant_names (name) VALUES (?)", (merchant_name,))
        conn.commit()
        return cursor.lastrowid  # Return the ID of the newly added merchant

def merchant_db_match():
    """ Match cleaned descriptions to merchant names in the database directly. """
    with setup_db.get_db_connection(setup_db.DB_PATH) as conn:
        cursor = conn.cursor()
        # Fetch transactions that need merchant matching
        cursor.execute("SELECT id, description FROM transactions WHERE merchant IS NULL AND description IS NOT NULL")
        transactions = cursor.fetchall()

        for transaction in transactions:
            transaction_id = transaction["id"]
            cleaned_description = transaction["description"]

            # Attempt to find a matching merchant in the database
            cursor.execute("""
                SELECT mn.name, mn.amount_max, mn.amount_min, mn.amount_mean, mn.amount_std
                FROM merchant_names mn
                JOIN merchant_aliases ma ON mn.id = ma.merchant_id
                WHERE ma.alias = ?
            """, (cleaned_description,))
    
            match = cursor.fetchone()

            if match:
                merchant_name = match["name"]
                # Update the transaction with the matched merchant
                cursor.execute(
                    "UPDATE transactions SET merchant = ? WHERE id = ?",
                    (merchant_name, transaction_id)
                )

        conn.commit()

def add_merchant_match(merchant_name: str, alias: str) -> None:
    """ Add new merchant matches to the database for future reference. """
    with setup_db.get_db_connection(setup_db.DB_PATH) as conn:
        cursor = conn.cursor()
        # Check if alias already exists
        cursor.execute("SELECT id FROM merchant_aliases WHERE alias = ?", (alias,))
        result = cursor.fetchone()
        if result:
            return  # Alias already exists, do nothing
        cursor.execute("INSERT INTO merchant_aliases (merchant_id, alias) VALUES (?, ?)",
                       (add_merchant(merchant_name), alias))
        conn.commit()

def is_table_full(table_name: str, required_count: int) -> bool:
    """ Check if a given table has at least the required number of entries. """
    with setup_db.get_db_connection(setup_db.DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(f"SELECT COUNT(1) FROM {table_name}")
        count = cursor.fetchone()[0] or 0
        return count >= required_count

def add_common_amount(merchant_id: int, amount: float):
    """ Analyze and store common transaction amounts for merchants. """
    max_entries = 200

    with setup_db.get_db_connection(setup_db.DB_PATH) as conn:
        cursor = conn.cursor()

        cursor.execute(
            "INSERT INTO merchant_typical_amounts (merchant_id, amount, timestamp) VALUES (?, ?, ?)",
            (merchant_id, amount, datetime.now())
        )
        if is_table_full("merchant_typical_amounts", max_entries):
            # Delete oldest entries to maintain only the most recent 'max_entries' records
            cursor.execute(f'''
                DELETE FROM merchant_typical_amounts
                WHERE id IN (
                    SELECT id FROM merchant_typical_amounts
                    ORDER BY timestamp ASC
                    LIMIT (SELECT COUNT(1) - ? FROM merchant_typical_amounts)
                )
            ''', (max_entries,))
        conn.commit()

def add_common_day(merchant_id: int, date: str):
    """ Analyze and store common days of the week for transactions with each merchant. """
    max_entries = 365
    
    with setup_db.get_db_connection(setup_db.DB_PATH) as conn:
        cursor = conn.cursor()

        cursor.execute(
            "INSERT INTO merchant_common_days (merchant_id, day, timestamp) VALUES (?, ?, ?)",
            (merchant_id, date, datetime.now())
        )
        if is_table_full("merchant_common_days", max_entries):
            # Delete oldest entries to maintain only the most recent 'max_entries' records
            cursor.execute(f'''
                DELETE FROM merchant_common_days
                WHERE id IN (
                    SELECT id FROM merchant_common_days
                    ORDER BY timestamp ASC
                    LIMIT (SELECT COUNT(1) - ? FROM merchant_common_days)
                )
            ''', (max_entries,))
        conn.commit()
    pass

def calculate_merchant_amount_stats():
    """ Calculate and store statistical data (max, min, mean, std) for transaction amounts per merchant. """
    pass

def calculate_merchant_day_stats():
    """ Calculate and store statistical data for transaction days per merchant. """
    pass

def fuzzy_match_description_to_merchant():
    """ Fuzzy match cleaned descriptions to merchant names using multiple strategies. """
    # Steps:
    # [ ] - Use rapidfuzz to attempt to match. Take the top results and apply a score booster for amount and date. 90% confidence threshold.
    pass

def advanced_match_description_to_merchant():
    """ Advanced matching of cleaned descriptions to merchant names using multiple strategies. """
    # Steps:
    # [ ] - Use https://huggingface.co/sentence-transformers/all-MiniLM-L12-v2 or https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2
    pass

def get_match_from_user():
    """ Get merchant match from user input when automated methods fail. """
    pass
