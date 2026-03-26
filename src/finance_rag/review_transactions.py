
# Consider merging with import_transactions.py and just make the file name "transactions.py".
# review transactions 10 at a time enumerated.
# select a transactions and edit its merchant, category, etc.
# mark it as reviewed.
from finance_rag import setup_db
from typing import List

def review_transactions():
    """ Review and categorize transactions in the database. """
    with setup_db.get_db_connection(setup_db.DB_PATH) as conn:
        cursor = conn.cursor()
        # Fetch unreviewed transactions
        cursor.execute("SELECT id, date, amount, description, merchant, bank_category, budget_category FROM transactions WHERE reviewed = 0 LIMIT 10")
        transactions = cursor.fetchall()

        table: List[List[str]]
        table = [["Select", "Date", "Amount", "Description", "Merchant", "Bank Category", "Budget Category"]]
        for idx, transaction in enumerate(transactions, start=1):
            table.append([str(idx), transaction["date"], str(transaction["amount"]), transaction["description"], transaction["merchant"], transaction["bank_category"], transaction["budget_category"]])
        
        print("\n=== Review Transactions ===")
        for row in table:
            print("{0:6} | {1:10} | {2:10} | {3:30} | {4:20} | {5:15} | {6:15}".format(*row))

        

        
        # print("{10}Date{10} | Amount | Description | Merchant | Bank Category | Budget Category")

        # for transaction in transactions:
        #     transaction_id = transaction["id"]
        #     date = transaction["date"]
        #     amount = transaction["amount"]
        #     description = transaction["description"]
        #     merchant = transaction["merchant"]
        #     bank_category = transaction["bank_category"]
        #     budget_category = transaction["budget_category"]

        #     print(f"\nTransaction ID: {transaction_id}")
        #     print(f"Date: {date}")
        #     print(f"Amount: {amount}")
        #     print(f"Description: {description}")
        #     print(f"Current Merchant: {merchant}")
        #     print(f"Current Bank Category: {bank_category}")
        #     print(f"Current Budget Category: {budget_category}")

        #     # Prompt user for new values
        #     new_merchant = input("Enter new merchant (or press Enter to keep current): ").strip()
        #     new_budget_category = input("Enter new budget category (or press Enter to keep current): ").strip()

        #     # Update values if provided
        #     if new_merchant:
        #         merchant = new_merchant
        #     if new_budget_category:
        #         budget_category = new_budget_category

        #     # Mark as reviewed
        #     cursor.execute(
        #         "UPDATE transactions SET merchant = ?, bank_category = ?, budget_category = ?, reviewed = 1 WHERE id = ?",
        #         (merchant, bank_category, budget_category, transaction_id)
        #     )

        conn.commit()