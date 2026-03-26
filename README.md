# Finance RAG

A local personal finance assistant that imports bank transactions from CSV files, organises them by merchant and budget category, and lets you query your financial data through a terminal or browser-based AI chat powered by a local LLM.

All data stays on your machine — no cloud services, no third-party APIs.

---

## Features

- **Transaction import** — point it at a folder of bank CSV exports; it auto-detects column layouts, deduplicates rows, and stores everything in a local SQLite database.
- **Merchant matching** — maps raw bank descriptions to clean merchant names using alias lookup, fuzzy scoring, and a sentence-transformer semantic model (`all-MiniLM-L6-v2`).
- **Category assignment** — assigns each transaction to a budget category using the merchant's history and semantic matching; supports receipt-guided per-item splitting.
- **Budget planning** — set monthly income and per-category spending targets; view budget vs. actual with over/under indicators.
- **Vector search** — fully-processed transactions are embedded into a ChromaDB vector store for natural language semantic search.
- **AI chat (terminal)** — conversational interface powered by a local Ollama LLM; reads and summarises your data instantly, asks for confirmation before any write operation.
- **AI chat (web UI)** — same agent served over FastAPI + WebSockets with a streaming browser interface, confirmation modals, and Markdown rendering.

---

## Requirements

- Python 3.13+
- [Ollama](https://ollama.com/download) — for the AI chat features

---

## Installation

```bash
pip install -e .
```

For development (includes pytest):
```bash
pip install -e ".[dev]"
```

---

## LLM Setup (required for chat)

1. Install [Ollama](https://ollama.com/download) and let it finish installing.
2. Pull the recommended model:
   ```
   ollama pull qwen2.5:7b-instruct-q4_K_M
   ```
3. Create the optimised finance-assistant model from the included `Modelfile`:
   ```
   ollama create finance-assistant -f Modelfile
   ```
4. Set the environment variable so the app uses it:
   ```
   set OLLAMA_MODEL=finance-assistant        # Windows
   export OLLAMA_MODEL=finance-assistant     # macOS / Linux
   ```

Ollama runs entirely on your CPU. The `Modelfile` is pre-tuned for CPU inference (Q4_K_M quantisation, 2048-token context, 256 batch size).

---

## Running

```bash
python -m finance_rag.main
```

This opens a text menu:

```
=== Main Menu ===
0. Transactions
1. Budget
2. Chat (terminal)
3. Web Chat (browser)
4. Exit
```

### First run

On first launch the app creates the database and walks you through importing your first CSV files.

### Typical workflow

1. **Transactions → Import** — select a folder containing your bank CSVs.
2. **Transactions → Match Merchants** — review and confirm merchant assignments.
3. **Transactions → Assign Categories** — confirm or correct category suggestions.
4. **Budget → Plan Budget** — set income and per-category spending targets.
5. **Web Chat or Chat** — ask questions, request summaries, or update your budget through the AI assistant.

---

## Chat

The AI assistant can read all of your financial data and perform any action available in the CLI menus. Every operation that modifies the database requires your explicit approval before it runs.

**Example questions:**
- "What did I spend on groceries in February?"
- "Show my top 10 merchants this year"
- "How has my dining spending changed over the last 6 months?"
- "What's my budget status for March?"
- "Set my grocery budget to $400 for April"
- "How many transactions still need to be categorised?"

The **terminal chat** (`Chat`) runs directly in your console.
The **web chat** (`Web Chat`) opens `http://localhost:8765` in your browser with a streaming interface.

---

## Project structure

```
src/finance_rag/
  main.py              entry point — initialises the database and shows the menu
  cli.py               menu system
  setup_db.py          schema creation and migrations
  database.py          SQLAlchemy engine and session factory
  models.py            ORM models
  import_transactions.py  CSV import pipeline
  load_csv.py          CSV parsing and column mapping
  csv_format_mapper.py interactive wizard for mapping new CSV formats
  bank_accounts.py     account management
  learn_merchants.py   merchant matching pipeline
  categories.py        category assignment pipeline
  process_receipts.py  receipt OCR and item-level splitting
  budget.py            budget planning and status reporting
  embeddings.py        transaction sentence builder and vector embedding
  vector_store.py      ChromaDB interface
  chat.py              pydantic-ai agent — tools, AgentDeps, terminal chat loop
  web_server.py        FastAPI + WebSocket server and embedded browser UI
  merchants.py         merchant CRUD and alias management
  learn_matching.py    rapidfuzz-based merchant matching utilities
  sqlite_cli.py        direct SQLite query CLI for debugging
```

---

## Testing

```bash
pytest
pytest --cov=finance_rag --cov-report=term-missing
```

---

## Configuration

| Environment variable | Default                      | Description                        |
|----------------------|------------------------------|------------------------------------|
| `OLLAMA_BASE_URL`    | `http://localhost:11434/v1`  | Ollama OpenAI-compatible endpoint  |
| `OLLAMA_MODEL`       | `qwen2.5:7b`                 | Model name to use                  |
