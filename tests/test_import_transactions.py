import csv
from pathlib import Path
from collections import deque
import pytest
from finance_rag.import_transactions import (
    find_transaction_csv_paths,
    queue_transaction_csvs,
    open_next_csv_file,
    read_csv_file,
)


def test_find_transaction_csv_paths(tmp_path):
    # Create some csv files
    (tmp_path / "transactions.csv").write_text("col1,col2\n1,2\n")
    (tmp_path / "not_transaction.csv").write_text("col1,col2\n7,8\n")

    paths = find_transaction_csv_paths(tmp_path)
    expected = [
        tmp_path / "transactions.csv",
    ]
    assert sorted(paths) == sorted(expected)


def test_queue_transaction_csvs_with_paths(tmp_path):
    paths = [tmp_path / "a.csv", tmp_path / "b.csv"]
    q = queue_transaction_csvs(paths)
    assert q == deque(sorted(paths))


def test_queue_transaction_csvs_without_paths(tmp_path):
    (tmp_path / "transactions.csv").write_text("col1,col2\n1,2\n")
    q = queue_transaction_csvs(root=tmp_path)
    assert q == deque([tmp_path / "transactions.csv"])


def test_open_next_csv_file(tmp_path):
    csv_file = tmp_path / "test.csv"
    csv_file.write_text("name,amount\ndeposit,100\nwithdrawal,50\n")
    
    q = deque([csv_file])
    result = open_next_csv_file(q)
    
    assert result is not None
    p, f, reader = result
    assert p == csv_file
    assert f.closed is False  # file should be open
    rows = list(reader)
    assert rows == [{"name": "deposit", "amount": "100"}, {"name": "withdrawal", "amount": "50"}]
    f.close()  # clean up


def test_open_next_csv_file_empty_queue():
    q = deque()
    result = open_next_csv_file(q)
    assert result is None


def test_read_csv_file(tmp_path):
    csv_file = tmp_path / "test.csv"
    csv_file.write_text("name,amount\ndeposit,100\nwithdrawal,50\n")
    
    headings, rows = read_csv_file(csv_file)
    assert headings == ["name", "amount"]
    assert rows == [{"name": "deposit", "amount": "100"}, {"name": "withdrawal", "amount": "50"}]