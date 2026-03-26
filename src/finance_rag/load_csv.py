from pathlib import Path
from typing import Iterator, Any
from finance_rag import setup_db
from finance_rag.database import get_session
import csv
import hashlib
from sqlalchemy import text

def iter_transaction_csvs( root: Path | str = ".", db_path: str = "financial_transactions.db" ) -> Iterator[tuple[ Path, list[str], list[dict[str | Any, str | Any]]]]:
    ''' Iterate over all CSV files in the given root directory (and subdirectories) that have "transaction" in their filename.
        For each file, yield a tuple of (file path, list of headers, list of rows as dicts). '''

    root_path = Path(root)
    for path in sorted(root_path.rglob("*.csv")):
        file_hash = hash_file(path)
        if is_file_processed(file_hash):
            continue
        with path.open(mode="r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)

            headers: list[str] = list(reader.fieldnames or [])
            rows: list[dict[str | Any, str | Any]] = list(reader)

        mark_file_processed(file_hash, path)

        yield path, headers, rows

def hash_file(path: Path, chunk_size: int = 8192) -> str:
    hasher = hashlib.sha256()

    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            hasher.update(chunk)

    return hasher.hexdigest()

def is_file_processed(file_hash: str) -> bool:
    with get_session() as session:
        row = session.execute(
            text("SELECT 1 FROM processed_files WHERE file_hash = :h"),
            {"h": file_hash}
        ).fetchone()
        return row is not None

def mark_file_processed(file_hash: str, path: Path):
    with get_session() as session:
        session.execute(
            text("INSERT OR IGNORE INTO processed_files (file_hash, file_path) VALUES (:h, :p)"),
            {"h": file_hash, "p": str(path)}
        )

def last_folder_path(db_path: str) -> Path | str:
    """ Retrieve the last used folder path from the database. """
    with get_session() as session:
        row = session.execute(
            text("SELECT file_path FROM processed_files ORDER BY processed_at DESC LIMIT 1")
        ).fetchone()
    if row:
        return Path(row[0]).parent
    return ""


if __name__ == "__main__":
    db_path = "financial_transactions.db"
    root_directory: Path | str
    if not last_folder_path(db_path) == "":
        root_directory = last_folder_path(db_path)
    else:
        root_directory = input("Enter the root directory to search for transaction CSV files: ")
    for file_path, headers, rows in iter_transaction_csvs(root_directory):
        print(f"File: {file_path}")
        print(f"Headers: {headers}")
        print(f"Number of rows: {len(rows)}")
