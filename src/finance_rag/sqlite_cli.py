import sqlite3
import argparse
import sys

def execute_query(db_file, query):
    """Connects to a SQLite database and executes an SQL query."""
    conn = None
    try:
        # Connect to the database
        conn = sqlite3.connect(db_file)
        cursor = conn.cursor()

        # Execute the SQL query
        cursor.execute(query)

        # Check if the query was a SELECT (or other returning query)
        if query.strip().upper().startswith("SELECT"):
            results = cursor.fetchall()
            # Print results in a readable format (e.g., tab-separated)
            if results:
                # Print headers (column names)
                headers = [description[0] for description in cursor.description]
                print("\t".join(headers))
                # Print rows
                for row in results:
                    print("\t".join(map(str, row)))
            else:
                print("Query executed, no results to display.")
        else:
            # Commit changes for INSERT, UPDATE, DELETE, etc.
            conn.commit()
            print(f"Query executed successfully. Rows affected: {cursor.rowcount}")

    except sqlite3.Error as e:
        print(f"An SQLite error occurred: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"An unexpected error occurred: {e}")
        sys.exit(1)
    finally:
        if conn:
            conn.close()

def main():
    """Parses command line arguments and calls the execute_query function."""
    parser = argparse.ArgumentParser(description="Interact with a SQLite database from the CLI.")
    parser.add_argument("database", help="The path to the SQLite database file (e.g., my_database.db)")
    parser.add_argument("query", help="The SQL query to execute (wrap in quotes if it contains spaces)")
    
    args = parser.parse_args()
    
    execute_query(args.database, args.query)

if __name__ == "__main__":
    main()

