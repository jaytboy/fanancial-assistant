"""
Finance AI chat agent powered by a local Ollama LLM via pydantic-ai.

This module defines the agent, all tools, and AgentDeps — which is the
injection point used by both the terminal chat loop and the web server to
supply a confirmation function and a notification callback.

READ tools   — execute immediately, no confirmation required.
WRITE tools  — call ctx.deps.confirm() before touching the database.
               In web mode the confirmation appears as a browser dialog.
               In terminal mode it is a printed prompt.
               Interactive CLI wizards redirect to the terminal menu in web mode.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from pydantic_ai import Agent, RunContext
from pydantic_ai.models.openai import OpenAIModel
from pydantic_ai.providers.openai import OpenAIProvider
from sqlalchemy import text

from finance_rag.database import get_session
from finance_rag.vector_store import query as vector_query

# ---------------------------------------------------------------------------
# Model configuration
# ---------------------------------------------------------------------------

_OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
_OLLAMA_MODEL    = os.getenv("OLLAMA_MODEL",    "finance-assistant")


def _make_model() -> OpenAIModel:
    return OpenAIModel(
        model_name=_OLLAMA_MODEL,
        provider=OpenAIProvider(base_url=_OLLAMA_BASE_URL, api_key="ollama"),
    )


# ---------------------------------------------------------------------------
# Session dependencies
# ---------------------------------------------------------------------------

async def _default_confirm(description: str) -> bool:
    """Fallback: always deny (should be overridden per session)."""
    return False


async def _noop_notify(message: str) -> None:
    pass


@dataclass
class AgentDeps:
    """
    Injected once per chat session.

    confirm  — async callable: display a write-action description and return
               True only if the user explicitly approves.
    notify   — async callable: send a status string to the client
               (shown as a tool-call indicator in the web UI).
    is_web   — True when running in the FastAPI web server.  Interactive CLI
               wizards check this flag and redirect to the terminal menu.
    """
    confirm:  Callable[[str], Awaitable[bool]] = field(default=_default_confirm)
    notify:   Callable[[str], Awaitable[None]] = field(default=_noop_notify)
    is_web:   bool = False


# ---------------------------------------------------------------------------
# Agent definition
# ---------------------------------------------------------------------------

agent = Agent(
    model=_make_model(),
    deps_type=AgentDeps,
    system_prompt=(
        "You are a personal finance assistant with full access to the user's "
        "financial data and all application features.\n\n"

        "READ operations (searching, summarising, filtering) run freely.\n\n"

        "WRITE operations (importing transactions, matching merchants, assigning "
        "categories, saving budgets, rebuilding the search index) MUST be "
        "announced first.  Before calling a write tool, tell the user in plain "
        "English exactly what you intend to do.  The tool will then present a "
        "confirmation dialog — the user must approve before anything is saved.  "
        "Never assume consent; always call the write tool so the user is prompted.\n\n"

        "FORMAT YOUR RESPONSES IN MARKDOWN when it adds clarity:\n"
        "- Use **bold** for key figures, totals, and important values.\n"
        "- Use tables for comparing categories, merchants, or time periods.\n"
        "- Use bullet or numbered lists for multi-step instructions or grouped items.\n"
        "- Use `code` spans for dates, IDs, or exact values.\n"
        "- Use headings (##, ###) only when the response is long and has distinct sections.\n"
        "- For short factual answers, plain prose is fine — do not force structure.\n\n"

        "Always format dollar amounts with two decimal places (e.g. $1,234.56).  "
        "If you don't know something, say so — never invent data."
    ),
)


# ---------------------------------------------------------------------------
# READ tools — @agent.tool_plain, no RunContext required
# ---------------------------------------------------------------------------

@agent.tool_plain
def get_database_stats() -> str:
    """
    Return counts of transactions by processing state: total, without a
    merchant match, without a budget category, fully processed, and indexed
    in the vector store.  Use this to give an overview of pending work.
    """
    with get_session() as session:
        total = session.execute(
            text("SELECT COUNT(*) FROM transactions WHERE split = 0")
        ).scalar()
        unmatched = session.execute(
            text("""SELECT COUNT(*) FROM transactions
                    WHERE merchant_name_id IS NULL AND split = 0""")
        ).scalar()
        uncategorised = session.execute(
            text("""SELECT COUNT(*) FROM transactions
                    WHERE budget_category_id IS NULL AND split = 0""")
        ).scalar()
        complete = session.execute(
            text("""SELECT COUNT(*) FROM transactions
                    WHERE merchant_name_id IS NOT NULL
                      AND budget_category_id IS NOT NULL
                      AND split = 0""")
        ).scalar()

    from finance_rag.vector_store import collection_count
    indexed = collection_count()

    return (
        f"Database overview:\n"
        f"  Total transactions    : {total}\n"
        f"  No merchant assigned  : {unmatched}\n"
        f"  No category assigned  : {uncategorised}\n"
        f"  Fully processed       : {complete}\n"
        f"  Indexed in vector DB  : {indexed}"
    )


@agent.tool_plain
def get_categories() -> str:
    """Return the complete list of budget categories."""
    with get_session() as session:
        rows = session.execute(
            text("SELECT id, name FROM categories ORDER BY id")
        ).fetchall()
    return "\n".join(f"  {r[0]:2}. {r[1]}" for r in rows) if rows else "No categories found."


@agent.tool_plain
def view_recent_transactions(limit: int = 20, include_unmatched: bool = False) -> str:
    """
    Show the most recent transactions.

    Args:
        limit:             Rows to return (default 20).
        include_unmatched: Include transactions with no merchant if True.
    """
    cond = ["t.split = 0"]
    if not include_unmatched:
        cond.append("t.merchant_name_id IS NOT NULL")
    where = "WHERE " + " AND ".join(cond)

    with get_session() as session:
        rows = session.execute(text(f"""
            SELECT t.date, mn.name, ABS(t.amount), c.name, t.description
            FROM transactions t
            LEFT JOIN merchant_names mn ON mn.id = t.merchant_name_id
            LEFT JOIN categories     c  ON c.id  = t.budget_category_id
            {where}
            ORDER BY t.date DESC, t.id DESC
            LIMIT :lim
        """), {"lim": limit}).fetchall()

    if not rows:
        return "No transactions found."

    lines = [f"  {'Date':<12} {'Merchant':<28} {'Amount':>10}  Category"]
    lines.append("  " + "─" * 72)
    for r_date, merch, amount, cat, desc in rows:
        m = (merch or desc or "Unknown")[:28]
        lines.append(f"  {str(r_date):<12} {m:<28} ${amount:>9,.2f}  {cat or '—'}")
    return "\n".join(lines)


@agent.tool_plain
def search_transactions(query_text: str, limit: int = 10) -> str:
    """
    Semantically search transactions using natural language.

    Args:
        query_text: Description of what to find, e.g. "grocery shopping March".
        limit:      Maximum results (default 10).
    """
    from finance_rag.embeddings import _get_model as _get_embed_model
    model     = _get_embed_model()
    embedding = model.encode(query_text, convert_to_numpy=True).tolist()
    results   = vector_query(embedding, n_results=limit)

    if not results:
        return "No matching transactions in vector index."

    lines = []
    for r in results:
        m = r["metadata"]
        lines.append(
            f"  {m.get('date','?')}  {m.get('merchant','?'):<28}"
            f"  ${abs(m.get('amount', 0)):>9,.2f}  [{m.get('category','?')}]"
        )
    return "\n".join(lines)


@agent.tool_plain
def filter_transactions(
    category: Optional[str] = None,
    merchant: Optional[str] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 20,
) -> str:
    """
    Filter transactions with structured criteria.

    Args:
        category:   Category name partial match.
        merchant:   Merchant name partial match.
        min_amount: Minimum transaction amount.
        max_amount: Maximum transaction amount.
        start_date: ISO date "YYYY-MM-DD".
        end_date:   ISO date "YYYY-MM-DD".
        limit:      Max rows (default 20).
    """
    cond: list[str] = ["t.split = 0"]
    params: dict = {"limit": limit}

    if category:
        cond.append("c.name LIKE :cat");  params["cat"] = f"%{category}%"
    if merchant:
        cond.append("mn.name LIKE :m");   params["m"]   = f"%{merchant}%"
    if min_amount is not None:
        cond.append("ABS(t.amount) >= :lo"); params["lo"] = min_amount
    if max_amount is not None:
        cond.append("ABS(t.amount) <= :hi"); params["hi"] = max_amount
    if start_date:
        cond.append("t.date >= :sd"); params["sd"] = start_date
    if end_date:
        cond.append("t.date <= :ed"); params["ed"] = end_date

    with get_session() as session:
        rows = session.execute(text(f"""
            SELECT t.date, mn.name, ABS(t.amount), c.name
            FROM transactions t
            LEFT JOIN merchant_names mn ON mn.id = t.merchant_name_id
            LEFT JOIN categories     c  ON c.id  = t.budget_category_id
            WHERE {' AND '.join(cond)}
            ORDER BY t.date DESC
            LIMIT :limit
        """), params).fetchall()

    if not rows:
        return "No transactions match the given filters."
    return "\n".join(
        f"  {r[0]}  {(r[1] or 'Unknown'):<28}  ${r[2]:>9,.2f}  {r[3] or '—'}"
        for r in rows
    )


@agent.tool_plain
def get_monthly_summary(year: int, month: int) -> str:
    """
    Return spending broken down by category for a specific month.

    Args:
        year:  Four-digit year.
        month: Month number 1–12.
    """
    ym = f"{year}-{month:02d}"
    with get_session() as session:
        rows = session.execute(text("""
            SELECT c.name, SUM(total) AS spent FROM (
                SELECT t.budget_category_id AS cid, ABS(t.amount) AS total
                FROM transactions t
                WHERE strftime('%Y-%m', t.date) = :ym AND t.split = 0
                  AND t.budget_category_id IS NOT NULL
                UNION ALL
                SELECT c2.id, ts.amount
                FROM transaction_splits ts
                JOIN transactions t2 ON ts.transaction_id = t2.id
                JOIN categories   c2 ON c2.name = ts.budget_category
                WHERE strftime('%Y-%m', t2.date) = :ym
            ) sub
            JOIN categories c ON c.id = sub.cid
            GROUP BY c.name ORDER BY spent DESC
        """), {"ym": ym}).fetchall()

    if not rows:
        return f"No spending data for {year}-{month:02d}."

    total = 0.0
    lines = [f"Spending summary — {year}-{month:02d}:"]
    for name, spent in rows:
        lines.append(f"  {name:<42} ${spent:>9,.2f}")
        total += spent
    lines.append(f"  {'─'*52}")
    lines.append(f"  {'Total':<42} ${total:>9,.2f}")
    return "\n".join(lines)


@agent.tool_plain
def get_budget_status(year: int, month: int) -> str:
    """
    Return budget vs. actual spending with over/under indicators.

    Args:
        year:  Four-digit year.
        month: Month number 1–12.
    """
    from finance_rag.budget import get_budget_vs_actual, MONTH_NAMES
    data = get_budget_vs_actual(year, month)

    if not data["rows"] and data["expected_income"] == 0:
        return f"No budget set for {MONTH_NAMES[month-1]} {year}."

    lines = [f"Budget status — {MONTH_NAMES[month-1]} {year}:"]
    lines.append(f"  {'Category':<42} {'Budget':>10} {'Actual':>10} {'Diff':>10}")
    lines.append("  " + "─" * 74)

    total_b = total_a = 0.0
    for _, name, budgeted, spent, diff in data["rows"]:
        b, s = budgeted or 0, spent or 0
        total_b += b;  total_a += s
        flag  = (" ✓" if diff >= 0 else " ▲") if (budgeted and spent) else ""
        b_str = f"${b:>9,.2f}" if budgeted else " " * 10
        s_str = f"${s:>9,.2f}" if spent    else " " * 10
        d_str = (f"${diff:>8,.2f}" + flag)  if (budgeted or spent) else " " * 10
        lines.append(f"  {name[:42]:<42} {b_str} {s_str} {d_str}")

    lines.append("  " + "─" * 74)
    lines.append(f"  {'Total':<42} ${total_b:>9,.2f} ${total_a:>9,.2f} ${total_b-total_a:>9,.2f}")
    lines.append(f"\n  Expected income : ${data['expected_income']:>10,.2f}")
    lines.append(f"  Actual income   : ${data['actual_income']:>10,.2f}")
    return "\n".join(lines)


@agent.tool_plain
def get_top_merchants(
    limit: int = 10,
    year: Optional[int] = None,
    month: Optional[int] = None,
) -> str:
    """
    Return top merchants by total spending.

    Args:
        limit:  Number of merchants (default 10).
        year:   Optional year filter.
        month:  Optional month filter (requires year).
    """
    filt: list[str] = []
    params: dict = {}
    if year and month:
        filt.append("strftime('%Y-%m', t.date) = :ym"); params["ym"] = f"{year}-{month:02d}"
    elif year:
        filt.append("strftime('%Y', t.date) = :y");     params["y"]  = str(year)
    where = ("WHERE " + " AND ".join(filt)) if filt else ""
    params["limit"] = limit

    with get_session() as session:
        rows = session.execute(text(f"""
            SELECT mn.name, SUM(ABS(t.amount)) AS total, COUNT(*) AS cnt
            FROM transactions t
            JOIN merchant_names mn ON mn.id = t.merchant_name_id
            {where}
            GROUP BY mn.name ORDER BY total DESC LIMIT :limit
        """), params).fetchall()

    if not rows:
        return "No merchant data found."

    label = f"{year}-{month:02d}" if (year and month) else (str(year) if year else "all time")
    lines = [f"Top {limit} merchants ({label}):"]
    for name, total, cnt in rows:
        lines.append(f"  {name:<36} ${total:>10,.2f}  ({cnt} transactions)")
    return "\n".join(lines)


@agent.tool_plain
def get_spending_trend(category: str, months: int = 6) -> str:
    """
    Show month-by-month spending in a category for the last N months.

    Args:
        category: Full or partial category name.
        months:   How many months of history (default 6).
    """
    with get_session() as session:
        rows = session.execute(text("""
            SELECT strftime('%Y-%m', t.date) AS ym, SUM(ABS(t.amount)) AS total
            FROM transactions t
            JOIN categories c ON c.id = t.budget_category_id
            WHERE c.name LIKE :cat AND t.split = 0
            GROUP BY ym ORDER BY ym DESC LIMIT :n
        """), {"cat": f"%{category}%", "n": months}).fetchall()

    if not rows:
        return f"No data for category matching '{category}'."

    lines = [f"Monthly spending trend — '{category}':"]
    for ym, total in reversed(rows):
        bar = "█" * max(1, int(total / 50))
        lines.append(f"  {ym}  ${total:>9,.2f}  {bar}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# WRITE tools — @agent.tool with RunContext, always confirm before executing
# ---------------------------------------------------------------------------

@agent.tool
async def import_transactions_cmd(ctx: RunContext[AgentDeps]) -> str:
    """
    Import new transaction CSV files into the database.

    Launches the interactive CSV import wizard: prompts for a folder,
    maps CSV columns to database fields, and inserts new transactions.
    Duplicate rows are skipped automatically.
    """
    if ctx.deps.is_web:
        return (
            "The import wizard requires interactive terminal input and cannot "
            "run in the web chat.\n\n"
            "To import transactions:\n"
            "  1. Open the terminal where this program is running\n"
            "  2. From the main menu choose  Transactions → Import\n"
            "  3. Complete the wizard, then return here\n\n"
            "I can help you review the imported data once it's done."
        )

    with get_session() as session:
        existing = session.execute(text("SELECT COUNT(*) FROM transactions")).scalar()

    description = (
        "  IMPORT TRANSACTIONS\n\n"
        f"  Current transaction count : {existing}\n\n"
        "  This will:\n"
        "    1. Ask for a folder containing CSV files\n"
        "    2. Auto-detect or let you select the bank account mapping\n"
        "    3. Parse, validate, and insert each new transaction\n"
        "    4. Skip duplicate rows automatically\n\n"
        "  You will be prompted interactively throughout."
    )
    if not await ctx.deps.confirm(description):
        return "Import cancelled."

    from finance_rag.import_transactions import import_transactions as _import
    _import()
    return "Import wizard completed."


@agent.tool
async def match_merchants(ctx: RunContext[AgentDeps]) -> str:
    """
    Run the merchant matching wizard for all unmatched transactions.

    Uses alias lookup, fuzzy matching with amount/date boosting, and
    semantic matching to suggest merchants, then asks for confirmation
    on each one.  New merchants can be created when none fit.
    """
    if ctx.deps.is_web:
        with get_session() as session:
            count = session.execute(
                text("SELECT COUNT(*) FROM transactions WHERE merchant_name_id IS NULL AND split = 0")
            ).scalar()
        return (
            f"There are {count} transaction(s) without a merchant assigned.\n\n"
            "Merchant matching requires interactive terminal input and cannot "
            "run in the web chat (it asks you to confirm each match one by one).\n\n"
            "To match merchants:\n"
            "  1. Open the terminal\n"
            "  2. Choose  Transactions → Match Merchants\n"
            "  3. Return here when done — I can show you the results."
        )

    with get_session() as session:
        count = session.execute(
            text("SELECT COUNT(*) FROM transactions WHERE merchant_name_id IS NULL AND split = 0")
        ).scalar()

    if count == 0:
        return "All transactions already have merchants assigned."

    description = (
        "  MATCH MERCHANTS\n\n"
        f"  Unmatched transactions : {count}\n\n"
        "  This will run the 4-step matching pipeline for each transaction:\n"
        "    1. Exact alias lookup\n"
        "    2. Fuzzy matching with amount / date boosting\n"
        "    3. Sentence-transformer semantic matching\n"
        "    4. Manual entry if nothing matches\n\n"
        "  You will be prompted to confirm or correct each match."
    )
    if not await ctx.deps.confirm(description):
        return "Merchant matching cancelled."

    await ctx.deps.notify("Running merchant matching wizard…")
    from finance_rag.setup_db import DB_PATH
    from finance_rag.learn_merchants import run_merchant_matching
    run_merchant_matching(DB_PATH)
    return "Merchant matching completed."


@agent.tool
async def assign_categories(ctx: RunContext[AgentDeps]) -> str:
    """
    Run the category assignment wizard for all uncategorised transactions.

    Suggests budget categories using semantic matching and merchant defaults,
    then asks you to confirm, choose a different category, or split the
    transaction.  Receipt-guided splitting is offered when a receipt is matched.
    """
    if ctx.deps.is_web:
        with get_session() as session:
            count = session.execute(
                text("SELECT COUNT(*) FROM transactions WHERE budget_category_id IS NULL AND split = 0")
            ).scalar()
        return (
            f"There are {count} transaction(s) without a category.\n\n"
            "Category assignment requires interactive terminal input and cannot "
            "run in the web chat (it asks you to confirm each category one by one).\n\n"
            "To assign categories:\n"
            "  1. Open the terminal\n"
            "  2. Choose  Transactions → Assign Categories\n"
            "  3. Return here when done."
        )

    with get_session() as session:
        count = session.execute(
            text("SELECT COUNT(*) FROM transactions WHERE budget_category_id IS NULL AND split = 0")
        ).scalar()

    if count == 0:
        return "All transactions already have categories assigned."

    description = (
        "  ASSIGN CATEGORIES\n\n"
        f"  Uncategorised transactions : {count}\n\n"
        "  This will run the category matching pipeline for each transaction:\n"
        "    1. Check merchant's previously used category\n"
        "    2. Semantic matching against all budget categories\n"
        "    3. Offer receipt-guided per-item splitting when a receipt is linked\n\n"
        "  You will be prompted to confirm or choose for each transaction."
    )
    if not await ctx.deps.confirm(description):
        return "Category assignment cancelled."

    await ctx.deps.notify("Running category assignment wizard…")
    from finance_rag.setup_db import DB_PATH
    from finance_rag.categories import run_category_matching
    run_category_matching(DB_PATH)
    return "Category assignment completed."


@agent.tool
async def plan_budget(ctx: RunContext[AgentDeps]) -> str:
    """
    Run the interactive budget planning wizard for the next calendar month.

    Shows recent income, 3 months of spending by category, then asks for a
    budget amount per category.  The budget is saved only after final
    confirmation at the end of the wizard.
    """
    if ctx.deps.is_web:
        from datetime import date
        from finance_rag.budget import MONTH_NAMES
        today = date.today()
        nm = today.month % 12 + 1
        ny = today.year + (1 if today.month == 12 else 0)
        return (
            f"The budget planning wizard targets {MONTH_NAMES[nm-1]} {ny}.\n\n"
            "The wizard requires interactive terminal input and cannot run in "
            "the web chat (it asks you to enter amounts for each category).\n\n"
            "To plan your budget:\n"
            "  1. Open the terminal\n"
            "  2. Choose  Budget → Plan Budget\n"
            "  3. Return here — I can show you the saved budget status."
        )

    from datetime import date
    from finance_rag.budget import MONTH_NAMES
    today = date.today()
    nm = today.month % 12 + 1
    ny = today.year + (1 if today.month == 12 else 0)

    description = (
        "  PLAN BUDGET\n\n"
        f"  Target month : {MONTH_NAMES[nm-1]} {ny}\n\n"
        "  The wizard will:\n"
        "    1. Show income for the past 6 months\n"
        "    2. Ask for expected income\n"
        "    3. Show a 3-month spending table by category\n"
        "    4. Ask for a budget amount for each category\n"
        "    5. Show a summary and ask for final save confirmation\n\n"
        "  Nothing is saved until you confirm at the end of the wizard."
    )
    if not await ctx.deps.confirm(description):
        return "Budget planning cancelled."

    from finance_rag.budget import run_budget_setup
    run_budget_setup()
    return "Budget planning wizard completed."


@agent.tool
async def save_budget_amounts(
    ctx: RunContext[AgentDeps],
    year: int,
    month: int,
    expected_income: float,
    category_amounts: dict,
) -> str:
    """
    Save specific budget amounts without running the interactive wizard.

    Use this when the user asks you to set particular category budgets directly,
    e.g. "Set my grocery budget to $400 for April."

    Args:
        year:             Four-digit year.
        month:            Month number 1–12.
        expected_income:  Expected income for the month.
        category_amounts: Dict mapping category name → budgeted amount.
                          Pass 0 to clear a category's budget.
    """
    from finance_rag.budget import MONTH_NAMES

    with get_session() as session:
        cat_rows = session.execute(
            text("SELECT id, name FROM categories")
        ).fetchall()

    cat_map = {name.lower(): cid for cid, name in cat_rows}
    id_to_name = {cid: name for cid, name in cat_rows}
    resolved: dict[int, float] = {}
    unknown: list[str] = []

    for name, amount in category_amounts.items():
        cid = cat_map.get(name.lower())
        if cid is None:
            unknown.append(name)
        else:
            resolved[cid] = float(amount)

    if unknown:
        return (
            f"Unrecognised categories: {unknown}\n"
            "Call get_categories() to see valid names."
        )

    lines = [
        f"  SAVE BUDGET — {MONTH_NAMES[month-1]} {year}\n",
        f"  Expected income : ${expected_income:>10,.2f}\n",
        "  Category budgets to save:",
    ]
    for cid, amt in resolved.items():
        action = f"${amt:,.2f}" if amt > 0 else "(clear)"
        lines.append(f"    {id_to_name[cid]:<42} {action}")

    if not await ctx.deps.confirm("\n".join(lines)):
        return "Budget not saved — cancelled."

    from finance_rag.budget import save_budget
    save_budget(year, month, expected_income, resolved)
    return f"Budget saved for {MONTH_NAMES[month-1]} {year}."


@agent.tool
async def rebuild_vector_index(ctx: RunContext[AgentDeps]) -> str:
    """
    Re-embed all fully-processed transactions into the ChromaDB vector store.

    Use this after a bulk import or if semantic search results seem stale.
    Only transactions with both a merchant and a category are indexed.
    """
    with get_session() as session:
        eligible = session.execute(text("""
            SELECT COUNT(*) FROM transactions
            WHERE merchant_name_id IS NOT NULL
              AND budget_category_id IS NOT NULL
              AND split = 0
        """)).scalar()

    from finance_rag.vector_store import collection_count
    current = collection_count()

    description = (
        "  REBUILD VECTOR INDEX\n\n"
        f"  Eligible transactions : {eligible}\n"
        f"  Currently indexed     : {current}\n\n"
        "  This will re-embed every fully-processed transaction and upsert it\n"
        "  into ChromaDB.  Existing entries are overwritten, not duplicated.\n"
        "  This may take several minutes if many transactions need embedding."
    )
    if not await ctx.deps.confirm(description):
        return "Vector index rebuild cancelled."

    await ctx.deps.notify("Rebuilding vector index…")
    from finance_rag.embeddings import embed_all_complete_transactions
    n = embed_all_complete_transactions()
    return f"Vector index rebuilt — {n} transaction(s) indexed."


# ---------------------------------------------------------------------------
# Terminal chat loop
# ---------------------------------------------------------------------------

async def _terminal_confirm(description: str) -> bool:
    print("\n" + "=" * 60)
    print("  ACTION REQUIRES YOUR APPROVAL")
    print("=" * 60)
    print(description)
    print("=" * 60)
    answer = input("  Type 'yes' to proceed, anything else to cancel: ").strip().lower()
    if answer in ("yes", "y"):
        return True
    print("  Cancelled — no changes were made.")
    return False


def run_chat() -> None:
    """Start the terminal-based interactive chat session."""
    print("\n" + "=" * 60)
    print("  Finance Chat  (terminal mode)")
    print(f"  Model : {_OLLAMA_MODEL}")
    print(f"  URL   : {_OLLAMA_BASE_URL}")
    print("=" * 60)
    print("  Type 'help' for ideas, 'exit' to return to the menu.\n")

    deps    = AgentDeps(confirm=_terminal_confirm, is_web=False)
    history: list = []

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit"):
            break
        if user_input.lower() == "help":
            _print_help()
            continue

        try:
            result = agent.run_sync(user_input, deps=deps, message_history=history)
            print(f"\nAssistant: {result.output}\n")
            history = result.all_messages()
        except Exception as exc:
            print(f"\n[Error] {exc}")
            print("Make sure Ollama is running: `ollama serve`\n")


def _print_help() -> None:
    print("""
  Things you can ask:
  ──────────────────────────────────────────────────────────
  READ (instant — no confirmation needed):
    "What's my spending summary for March 2025?"
    "Show my top 10 merchants this year"
    "Show all dining transactions over $30 in Q1"
    "Search for grocery visits"
    "What's my budget status for April 2025?"
    "How has my dining spend changed over 6 months?"
    "How many transactions still need to be categorised?"
    "List all budget categories"

  WRITE (will ask for your approval first):
    "Import new transaction files"
    "Run the merchant matching wizard"
    "Assign categories to uncategorised transactions"
    "Plan my budget for next month"
    "Set my grocery budget to $400 for April 2025"
    "Rebuild the search index"
  ──────────────────────────────────────────────────────────
""")
