import sqlite3
DB_PATH = "financial_transactions.db"

CATEGORIES = [
    "Income",
    "Housing - Rent",
    "Housing - Mortgage payments",
    "Housing - Maintenance & repairs",
    "Housing - Utilities",
    "Living Expenses - Groceries",
    "Living Expenses - Dining out",
    "Living Expenses - Household supplies",
    "Living Expenses - Clothing & personal care",
    "Living Expenses - Entertainment & hobbies",
    "Living Expenses - Travel & vacations",
    "Transportation - Ridesharing & taxis",
    "Transportation - Public transit",
    "Transportation - Fuel",
    "Transportation - Auto insurance",
    "Transportation - Maintenance & repairs",
    "Transportation - Parking & tolls",
    "Bills - Internet",
    "Bills - Cell phone",
    "Subscriptions - Streaming services",
    "Subscriptions - Software or app subscriptions",
    "Health & Insurance - Health insurance premiums",
    "Health & Insurance - Out-of-pocket medical expenses",
    "Health & Insurance - Dental & vision care",
    "Health & Insurance - Medications",
    "Family - School supplies & tuition",
    "Family - Children’s activities",
    "Giving - Charitable contributions",
    "Giving - Gifts for others",
    "Giving - Religious tithing"
]

def get_db_connection(db_path: str, timeout: float = 30.0):
    """
    Get a database connection with proper settings for concurrency.
    
    Args:
        db_path: Path to SQLite database
        timeout: How long to wait for locks (default 30 seconds)
    """
    conn = sqlite3.connect(db_path, timeout=timeout)
    
    # Enable WAL mode for better concurrency
    conn.execute("PRAGMA journal_mode=WAL")
    
    # Enable foreign keys
    conn.execute("PRAGMA foreign_keys=ON")
    
    # Row factory for dict-like access (optional but nice)
    conn.row_factory = sqlite3.Row
    
    return conn

def db_exists(db_path: str) -> bool:
    """ Check if the database file exists. """
    import os
    return os.path.isfile(db_path)

def setup_tables(db_path: str) -> None:
    """ Set up the database tables for financial transactions, merchant data, and categories. """
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS processed_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_hash TEXT NOT NULL UNIQUE,
                file_path TEXT,
                processed_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS account_names (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY,
                content_hash BLOB NOT NULL UNIQUE,
                account_name_id INTEGER NOT NULL,
                date DATE,
                amount REAL,
                description TEXT,
                merchant_name_id INTEGER,
                bank_category TEXT,
                budget_category_id INTEGER,
                split INTEGER DEFAULT 0,
                reviewed INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (account_name_id) REFERENCES account_names(id),
                FOREIGN KEY (merchant_name_id) REFERENCES merchant_names(id),
                FOREIGN KEY (budget_category_id) REFERENCES categories(id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS transaction_splits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                budget_category TEXT,
                note TEXT,
                FOREIGN KEY (transaction_id) REFERENCES transactions(id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS merchant_names (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                amount TEXT,
                days_of_week TEXT,
                days_of_month TEXT,
                months TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS merchant_aliases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                merchant_id INTEGER NOT NULL,
                alias TEXT UNIQUE NOT NULL,
                FOREIGN KEY (merchant_id) REFERENCES merchant_names(id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS csv_formats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_name_id INTEGER NOT NULL,
                csv_header TEXT NOT NULL,
                field_name TEXT NOT NULL,
                sign INTEGER DEFAULT 1,        -- 1 or -1
                date_format TEXT,              -- e.g. '%m/%d/%Y'
                FOREIGN KEY (account_name_id) REFERENCES account_names(id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS receipts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                image_path TEXT NOT NULL UNIQUE,
                processed_at DATETIME,
                business_name TEXT,
                business_address TEXT,
                transaction_date DATE,
                subtotal REAL,
                tax REAL,
                total REAL,
                transaction_id INTEGER,
                status TEXT DEFAULT 'pending',
                FOREIGN KEY (transaction_id) REFERENCES transactions(id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS receipt_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                receipt_id INTEGER NOT NULL,
                name TEXT,
                quantity REAL DEFAULT 1.0,
                unit_price REAL,
                total_price REAL,
                tax_amount REAL DEFAULT 0.0,
                budget_category_id INTEGER,
                FOREIGN KEY (receipt_id) REFERENCES receipts(id),
                FOREIGN KEY (budget_category_id) REFERENCES categories(id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS monthly_income (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                expected REAL NOT NULL,
                UNIQUE(year, month)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS budgets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                category_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                UNIQUE(year, month, category_id),
                FOREIGN KEY (category_id) REFERENCES categories(id)
            )
        ''')

        # Migrations for existing databases
        for migration in [
            'ALTER TABLE merchant_names ADD COLUMN default_category_id INTEGER REFERENCES categories(id)',
        ]:
            try:
                cursor.execute(migration)
            except sqlite3.OperationalError:
                pass  # Column already exists

        conn.commit()

    return None

def add_default_categories(db_path: str, categories: list) -> None:
    """ Add default categories to the database if the table is empty. """

    # populate categories only if table is empty
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(1) FROM categories")
        count = cursor.fetchone()[0] or 0
        if count == 0:
            if CATEGORIES:
                cursor.executemany(
                    "INSERT INTO categories (name) VALUES (?)",
                    ((c,) for c in CATEGORIES)
                )
                conn.commit()

    return None

if __name__ == "__main__":
    setup_tables(DB_PATH)
    add_default_categories(DB_PATH, CATEGORIES)