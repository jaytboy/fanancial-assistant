# I am not sure if this ever gets used.
import sqlite3

def list_bank_account(conn) -> None:
    """ List all bank accounts in the database. """
    cursor = conn.cursor()

    cursor.execute("SELECT id, name FROM account_names ORDER BY name")
    accounts = cursor.fetchall()

    if accounts:
        print("\nAvailable accounts:")
        for idx, (acc_id, name) in enumerate(accounts, 1):
            print(f"{idx}. {name}")
        print(f"{len(accounts) + 1}. Add new account")
        
        choice = input("Select an account (number): ").strip()
        
        if choice.isdigit() and 1 <= int(choice) <= len(accounts):
            selected_id = accounts[int(choice) - 1][0]
            print(f"Selected: {accounts[int(choice) - 1][1]}")
            return selected_id
        elif choice == str(len(accounts) + 1):
            add_bank_account(conn)
        else:
            print("Invalid selection")
            return None
    else:
        print("No accounts found. Please add a new account.")
        add_bank_account(conn)

    conn.close()

def add_bank_account(conn) -> int | None:
    """ Add a new bank account to the database. """
    cursor = conn.cursor()

    while True:
        account_name = input("Enter new account name: ").strip()
        
        if not account_name:
            print("Account name cannot be empty.")
            continue
        
        cursor.execute("SELECT id FROM account_names WHERE name = ?", (account_name,))
        existing = cursor.fetchone()
        
        if existing:
            print(f"Account '{account_name}' already exists.")
            choice = input("Select this account? (y/n): ").strip().lower()
            if choice == 'y':
                conn.close()
                return existing[0]
            else:
                continue
        
        cursor.execute("INSERT INTO account_names (name) VALUES (?)", (account_name,))
        conn.commit()
        new_id = cursor.lastrowid
        print(f"Account '{account_name}' added successfully.")
        conn.close()
        return new_id