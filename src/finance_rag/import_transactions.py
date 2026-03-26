import csv
from collections import deque
from typing import IO, List, Iterator, Any, Tuple, Dict, Deque, Optional
from finance_rag import setup_db, load_csv, csv_format_mapper, cli
from finance_rag.database import get_session
from pathlib import Path
from datetime import datetime
import hashlib

def find_transaction_csv_paths(root: Path) -> List[Path]:
    """Return all CSV files whose name contains 'transaction' (case-insensitive)."""
    return [p for p in sorted(root.rglob("*.csv")) if "transaction" in p.name.lower()]


def queue_transaction_csvs(
    paths: Optional[List[Path]] = None,
    root: Optional[Path] = None,
) -> Deque[Path]:
    """Build a deque of CSV paths, either from an explicit list or by scanning root."""
    if paths is not None:
        return deque(sorted(paths))
    if root is not None:
        return deque(find_transaction_csv_paths(root))
    return deque()


def open_next_csv_file(
    queue: Deque[Path],
) -> Optional[Tuple[Path, IO[str], csv.DictReader]]:
    """Pop the next path from the queue and open it; returns None if queue is empty."""
    if not queue:
        return None
    path = queue.popleft()
    f = path.open(mode="r", encoding="utf-8-sig", newline="")
    reader = csv.DictReader(f)
    return path, f, reader  # type: ignore[return-value]


def read_csv_file(path: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    """Read a CSV file and return (headers, rows)."""
    with path.open(mode="r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers: List[str] = list(reader.fieldnames or [])
        rows: List[Dict[str, str]] = [dict(row) for row in reader]
    return headers, rows


def create_mapping(headings_with_examples: List[Tuple[str, str]]) -> int:
    """
    Create a new CSV format mapping interactively.
    Returns the account_id of the created mapping.
    """
    import sqlite3
    builder = csv_format_mapper.CSVFormatBuilder()
    wizard = csv_format_mapper.CSVFormatWizard(builder, headings_with_examples)
    wizard.run()

    # csv_format_mapper.save() requires a raw sqlite3 connection
    with sqlite3.connect(setup_db.DB_PATH) as conn:
        try:
            account_id = builder.save(conn)
            conn.commit()
            print(f"Saved configuration for account ID: {account_id}")
            return account_id
        except Exception as e:
            conn.rollback()
            print(f"Failed to save configuration: {e}")
            raise


def is_int(text: str) -> bool:
    """Check if a string can be converted to an integer."""
    try:
        int(text)
        return True
    except ValueError:
        return False


def account_name_from_user(accounts: list[tuple]) -> Optional[tuple[int, str]]:
    """
    Prompts the user to select an account from a list.
    Always returns (account_id, account_name) or exits to main menu.
    """
    if not accounts:
        raise ValueError("No accounts available to select from.")

    while True:
        print("\nAvailable accounts:")
        for index, (account_id, account_name) in enumerate(accounts, start=1):
            print(f"{index}. {account_name}")
        print(f"{len(accounts) + 1}. Cancel")

        selection = input(
            f"\nSelect an account (1-{len(accounts) + 1}): "
        ).strip()

        # Handle exit
        if selection.lower() in ("exit", "cancel"):
            print("Operation cancelled. Returning to main menu.\n")
            return None

        # Handle numeric selection
        if is_int(selection):
            choice = int(selection)

            if 1 <= choice <= len(accounts):
                account_id, name = accounts[choice - 1]
                print(f"\nSelected: {name} (ID: {account_id})")
                return account_id, name

            if choice == len(accounts) + 1:
                print("Operation cancelled. Returning to main menu.\n")
                return None

        print("Invalid selection! Please try again.\n")

def compute_content_hash(account_id: int, record: dict[str, Any]) -> bytes:
    """
    Generates a deterministic hash for deduplication.
    Uses account_id, date, amount, description, and merchant.
    """
    date_str = record.get("date", "").isoformat() if record.get("date") else ""
    amount_str = f"{record.get('amount', 0):.2f}"
    
    hash_input = "|".join([
        str(account_id),
        date_str,
        amount_str,
        record.get("description", "") or "",
        record.get("merchant", "") or "",
    ])

    return hashlib.sha256(hash_input.encode("utf-8")).digest()


def detect_mapping(
    db_path: str,
    headers: List[str],
    file_name: str,
    headings_with_examples: List[tuple[str, str]],
    min_match_ratio: float = 0.6
) -> Optional[Tuple[int, str]]:
    """
    Attempts to detect an account based on CSV headers.
    Falls back to creating or selecting an account if detection fails.
    Returns (account_id, account_name) or None if user cancels.
    """
    header_set = set(headers)

    with setup_db.get_db_connection(db_path) as conn:
        cursor = conn.cursor()

        # Fetch all existing mappings
        cursor.execute("""
            SELECT f.id, f.name, m.csv_header
            FROM account_names f
            JOIN csv_formats m ON m.account_name_id = f.id
        """)
        rows = cursor.fetchall()

    # No mappings exist → create first one
    if not rows:
        print("No account mappings found. Creating first mapping...")
        account_id = create_mapping(headings_with_examples)
        
        # Fetch the account name
        with setup_db.get_db_connection(db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM account_names WHERE id = ?", (account_id,))
            result = cursor.fetchone()
            return account_id, result[0] if result else "Unknown"
        
    # Group mappings by account
    maps: Dict[Tuple[int, str], set] = {}
    for row in rows:
        fmt_id = row[0] if isinstance(row, tuple) else row['id']
        name = row[1] if isinstance(row, tuple) else row['name']
        header = row[2] if isinstance(row, tuple) else row['csv_header']
        maps.setdefault((fmt_id, name), set()).add(header)

    # Find best matching account
    best_id = None
    best_name = None
    best_ratio = 0.0

    for (fmt_id, name), mapped_headers in maps.items():
        if not mapped_headers:
            continue

        matches = len(mapped_headers & header_set)
        ratio = matches / len(mapped_headers)

        if ratio > best_ratio:
            best_ratio = ratio
            best_id = fmt_id
            best_name = name

    # Found a good match
    if best_id is not None and best_name is not None and best_ratio >= min_match_ratio:
        print(f"Auto-detected account: {best_name} ({best_ratio:.0%} match)")
        return best_id, best_name

    # Detection failed → ask user what to do
    print(f"\nCould not auto-detect account (best match: {best_ratio:.0%})")
    
    if cli.yes_no("Is this a new account?"):
        account_id = create_mapping(headings_with_examples)
        
        with setup_db.get_db_connection(db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM account_names WHERE id = ?", (account_id,))
            result = cursor.fetchone()
            return account_id, result[0] if result else "Unknown"
        
    # Select from existing accounts
    with setup_db.get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name FROM account_names")
        accounts = cursor.fetchall()
    
    if not accounts:
        print("No accounts found. Creating new mapping...")
        account_id = create_mapping(headings_with_examples)
        
        with setup_db.get_db_connection(db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM account_names WHERE id = ?", (account_id,))
            result = cursor.fetchone()
            return account_id, result[0] if result else "Unknown"
        
    print("\nSelect an existing account:")
    return account_name_from_user(accounts)


def load_mappings(db_path: str, format_id) -> dict:
    """Load CSV format mappings for a given account format ID."""
    with setup_db.get_db_connection(db_path) as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT csv_header, field_name, sign, date_format
            FROM csv_formats
            WHERE account_name_id = ?
        """, (format_id,))
        rows = cur.fetchall()

    return {
        (row[0] if isinstance(row, tuple) else row['csv_header']): {
            "field": row[1] if isinstance(row, tuple) else row['field_name'],
            "sign": (row[2] if isinstance(row, tuple) else row['sign']) or 1,
            "date_format": row[3] if isinstance(row, tuple) else row['date_format']
        }
        for row in rows
    }

def parse_row(
    row: Dict[str, str],
    mappings: Dict[str, Dict[str, Any]],
    errors: List[Dict[str, Any]],
    row_num: int
) -> Dict[str, Any]:
    """
    Parse a single CSV row using the provided mappings.
    Accumulates errors in the errors list.
    """
    parsed: Dict[str, Any] = {}

    for csv_col, value in row.items():
        # Skip unmapped columns or empty values
        if csv_col not in mappings or not value.strip():
            continue

        rule = mappings[csv_col]
        field = rule["field"]
        
        # Skip __unused__ fields
        if field == "__unused__":
            continue

        try:
            if field == "date":
                parsed[field] = datetime.strptime(
                    value, rule["date_format"]
                ).date()

            elif field == "amount":
                amt = float(value.replace(',', '')) * rule["sign"]
                parsed[field] = parsed.get(field, 0) + amt

            else:
                parsed[field] = value

        except Exception as e:
            errors.append({
                "row": row_num,
                "column": csv_col,
                "value": value,
                "error": str(e)
            })

    return parsed

def validate_record(
    record: Dict[str, Any],
    row_num: int,
    errors: List[Dict[str, Any]]
) -> bool:
    """
    Validate that a record has required fields.
    Returns True if valid, False otherwise.
    """
    is_valid = True

    if "account_name_id" not in record:
        errors.append({
            "row": row_num,
            "error": "Missing account_name_id"
        })
        is_valid = False

    if "date" not in record:
        errors.append({
            "row": row_num,
            "error": "Missing required field: date"
        })
        is_valid = False

    if "amount" not in record:
        errors.append({
            "row": row_num,
            "error": "Missing required field: amount"
        })
        is_valid = False
    elif record["amount"] == 0:
        errors.append({
            "row": row_num,
            "error": "Amount is zero"
        })
        is_valid = False

    return is_valid


def write_error_log(
    errors: List[Dict[str, Any]],
    log_path: Path = Path("transaction_import_errors.log")
) -> None:
    """Write errors to a log file."""
    if not errors:
        return

    with log_path.open("w") as log_file:
        log_file.write(f"Transaction Import Errors ({datetime.now()})\n")
        log_file.write("=" * 60 + "\n\n")
        
        for error in errors:
            log_file.write(f"Row {error.get('row', 'N/A')}: ")
            if 'column' in error:
                log_file.write(
                    f"Column '{error['column']}' with value '{error['value']}' "
                    f"caused error: {error['error']}\n"
                )
            else:
                log_file.write(f"{error['error']}\n")
    
    print(f"⚠️  Errors encountered. See {log_path} for details.")


def build_record(
    row: Dict[str, str],
    mapping: Dict[str, Dict[str, Any]],
    account_id: int,
    errors: List[Dict[str, Any]],
    row_num: int
) -> Optional[Dict[str, Any]]:
    """
    Parse, enrich, and validate a CSV row.
    Returns a valid record or None if errors were found.
    """
    record = parse_row(row, mapping, errors, row_num)

    # Attach account context
    record["account_name_id"] = account_id

    # Validate record
    if not validate_record(record, row_num, errors):
        return None

    return record


def process_transactions() -> Iterator[Optional[List[Dict[str, Any]]]]:
    """
    Generator that processes transaction CSVs one file at a time.
    Yields lists of records, or None if errors occurred.
    """
    # Determine root directory
    last_folder = load_csv.last_folder_path(setup_db.DB_PATH)
    
    if last_folder:
        root_directory = last_folder
        print(f"Using last folder: {root_directory}")
    else:
        root_directory = input("Enter the root directory to search for transaction CSV files: ")

    # Process each CSV file
    for file_path, headers, rows in load_csv.iter_transaction_csvs(root_directory):
        print(f"\nProcessing: {file_path.name}")
        
        # Get first row for examples
        if not rows:
            print("⚠️  File is empty, skipping.")
            yield None
            continue
            
        headings_with_examples = list(rows[0].items())
        
        # Detect or select account mapping
        result = detect_mapping(
            setup_db.DB_PATH,
            headers,
            file_name=file_path.name,
            headings_with_examples=headings_with_examples
        )
        
        if result is None:
            print("⚠️  Account selection cancelled, skipping file.")
            yield None
            continue
            
        account_id, account_name = result
        
        # Load mappings for this account
        mapping = load_mappings(setup_db.DB_PATH, account_id)

        # Process all rows
        records: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        
        for idx, row in enumerate(rows, start=1):
            record = build_record(
                row=row,
                mapping=mapping,
                account_id=account_id,
                errors=errors,
                row_num=idx
            )
            
            if record:
                records.append(record)

        # Write error log if any errors occurred
        if errors:
            write_error_log(errors, Path(f"errors_{file_path.stem}.log"))
            yield None
        else:
            yield records


def import_transactions() -> None:
    """
    Main import routine:
    - Iterates through CSVs
    - Validates rows
    - Inserts transactions atomically per file
    """
    db_path = setup_db.DB_PATH
    total_inserted = 0
    total_duplicates = 0
    files_processed = 0

    print("Starting transaction import...\n")

    for records in process_transactions():
        # Skip if errors were found
        if records is None:
            print("⚠️  Skipping file due to errors.\n")
            continue

        if not records:
            print("ℹ️  No records found in file.\n")
            continue

        # Insert all records for this file
        from sqlalchemy import text
        try:
            with get_session() as session:
                inserted = 0

                for record in records:
                    account_id = int(record.get("account_name_id") or 0)
                    content_hash = compute_content_hash(account_id, record)

                    result = session.execute(text("""
                        INSERT OR IGNORE INTO transactions (
                            content_hash,
                            account_name_id,
                            date,
                            amount,
                            description,
                            bank_category,
                            reviewed
                        )
                        VALUES (
                            :content_hash,
                            :account_name_id,
                            :date,
                            :amount,
                            :description,
                            :bank_category,
                            0
                        )
                    """), {
                        "content_hash": content_hash,
                        "account_name_id": account_id,
                        "date": record.get("date"),
                        "amount": record.get("amount"),
                        "description": record.get("description"),
                        "bank_category": record.get("bank_category"),
                    })

                    if result.rowcount == 1:
                        inserted += 1

            duplicates = len(records) - inserted
            total_inserted += inserted
            total_duplicates += duplicates
            files_processed += 1

            print(f"✓ Imported {inserted} transactions ({duplicates} duplicates skipped)\n")

        except Exception as e:
            print(f"❌ Import failed: {e}")
            print("Transaction rolled back. No records were written.\n")
            raise

    print("=" * 60)
    print(f"Import complete!")
    print(f"Files processed: {files_processed}")
    print(f"New transactions: {total_inserted}")
    print(f"Duplicates skipped: {total_duplicates}")
    print("=" * 60)

if __name__ == "__main__":
    import_transactions()