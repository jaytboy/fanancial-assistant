
import sqlite3
from pathlib import Path
from typing import List
from finance_rag import bank_accounts
from finance_rag import import_transactions
from finance_rag.csv_format_mapper import load_csv_headers_with_examples, CSVFormatBuilder, CSVFormatWizard




# ---- helper I/O functions ----

def prompt(text: str) -> str:
    return input(f"{text.strip()} ").strip()

def yes_no(text: str) -> bool:
    while True:
        val = prompt(f"{text} [y/n]").lower()
        if val in ("y", "yes"):
            return True
        if val in ("n", "no"):
            return False
        print("Please enter y or n.")

# ---- Menus ----

def menu_main() -> None:
    """ Display the main menu and handle user input. """
    print("\n=== Main Menu ===")
    print("0. Transactions")
    print("1. Budget")
    print("2. Process Receipts")
    print("3. Chat (terminal)")
    print("4. Web Chat (browser)")
    print("5. Exit")

    choice = prompt("\nChoose an option (0-5): ")

    if choice == "0":
        menu_transactions()
    elif choice == "1":
        menu_budget()
    elif choice == "2":
        menu_process_receipts()
    elif choice == "3":
        menu_chat()
    elif choice == "4":
        menu_web_chat()
    elif choice == "5":
        print("Goodbye!")
        exit(0)
    elif choice.lower() == "exit":
        print("Goodbye!")
        exit(0)
    else:
        print("Invalid option. Please try again.")
        menu_main()

def menu_transactions() -> None:
    """ Display the transactions menu and handle user input. """
    print("\n=== Transactions Menu ===")
    print("0. View Transactions")
    print("1. Import Transactions")
    print("2. Match Merchants")
    print("3. Assign Categories")
    print("4. Back to Main Menu")
    print("5. Exit")

    choice = prompt("\nChoose an option (0-5): ")

    if choice == "0":
        pass  # Call view transactions function
    elif choice == "1":
        import_transactions.import_transactions()
    elif choice == "2":
        from finance_rag.learn_merchants import run_merchant_matching
        from finance_rag.setup_db import DB_PATH
        run_merchant_matching(DB_PATH)
        menu_transactions()
    elif choice == "3":
        from finance_rag.categories import run_category_matching
        from finance_rag.setup_db import DB_PATH
        run_category_matching(DB_PATH)
        menu_transactions()
    elif choice == "4":
        menu_main()
    elif choice == "5":
        print("Goodbye!")
        exit(0)
    elif choice.lower() == "exit":
        print("Goodbye!")
        exit(0)
    else:
        print("Invalid option. Please try again.")
        menu_transactions()

def menu_budget() -> None:
    """ Display the budget menu and handle user input. """
    print("\n=== Budget Menu ===")
    print("1. View Budget Status")
    print("2. Plan Budget")
    print("3. Back to Main Menu")

    choice = input("\nChoose an option (1-3): ")

    if choice == "1":
        from finance_rag.budget import view_budget_status
        view_budget_status()
        menu_budget()
    elif choice == "2":
        from finance_rag.budget import run_budget_setup
        run_budget_setup()
        menu_budget()
    elif choice == "3":
        menu_main()
    else:
        print("Invalid option. Please try again.")
        menu_budget()

def menu_process_receipts() -> None:
    """ Process receipt images from the receipts/unprocessed/ folder. """
    from finance_rag.process_receipts import _process_new_receipts
    from finance_rag.setup_db import DB_PATH
    _process_new_receipts(DB_PATH)
    menu_main()

def menu_chat() -> None:
    """ Display the terminal chat interface. """
    from finance_rag.chat import run_chat
    run_chat()
    menu_main()

def menu_web_chat() -> None:
    """ Start the web chat server and open it in the browser. """
    from finance_rag.web_server import run_server
    run_server(open_browser=True)
    menu_main()

if __name__ == "__main__":
    menu_main()