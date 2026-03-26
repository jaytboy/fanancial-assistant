
from finance_rag import setup_db, cli
from finance_rag.database import init_db
from finance_rag.import_transactions import import_transactions
from finance_rag.process_receipts import start_background_processing

def main() -> None:
    # Entry point for the Finance RAG application
    print("Welcome to finance RAG!\n")

    is_new = not setup_db.db_exists(setup_db.DB_PATH)

    # Always run setup_tables (idempotent — handles CREATE IF NOT EXISTS + migrations)
    setup_db.setup_tables(setup_db.DB_PATH)
    setup_db.add_default_categories(setup_db.DB_PATH, setup_db.CATEGORIES)

    # Initialise SQLAlchemy engine (must happen after tables exist)
    init_db(setup_db.DB_PATH)

    if is_new:
        print("It looks like you are new here. No worries. I will guide you through the setup process.")
        print("This program currently only supports importing transaction from CSV files.")
        print("Start by downloading your transaction CSVs from your bank or financial institution.")
        print("Once you have your CSV files ready, copy there location folder path.\n")
        import_transactions()
    else:
        import_transactions()


    # Start receipt OCR in the background before entering the menu
    start_background_processing(setup_db.DB_PATH)

    cli.menu_main()

if __name__ == "__main__":
    main()
