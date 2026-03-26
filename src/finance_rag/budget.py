"""
Budgeting feature.

Flow:
  1. Show actual income for recent months.
  2. User enters expected income for the target month.
  3. Show a 3-month spending history table for every expense category.
  4. User enters a budget amount for each category (Enter = carry last budget, 0 = skip).
  5. Summary shows total budgeted and unallocated income.

View mode shows current-month budget vs actual with over/under indicators.
"""

from datetime import date
from typing import Optional

from sqlalchemy import func, select, text

from finance_rag.database import get_session
from finance_rag.models import Budget, Category, MonthlyIncome, Transaction, TransactionSplit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def _ym(year: int, month: int) -> str:
    """Return a zero-padded YYYY-MM string."""
    return f"{year}-{month:02d}"


def _prev_months(year: int, month: int, n: int) -> list[tuple[int, int]]:
    """Return the n months before (year, month), oldest first."""
    result = []
    y, m = year, month
    for _ in range(n):
        m -= 1
        if m == 0:
            m, y = 12, y - 1
        result.append((y, m))
    return list(reversed(result))


def _fmt(amount: Optional[float], width: int = 9) -> str:
    if amount is None:
        return " " * width
    return f"{amount:>{width},.2f}"


# ---------------------------------------------------------------------------
# Data queries
# ---------------------------------------------------------------------------

def get_income_history(num_months: int = 6) -> list[tuple[int, int, float]]:
    """
    Return (year, month, total_income) for the most recent num_months that have
    transactions categorised as 'Income', oldest first.
    """
    with get_session() as session:
        rows = session.execute(text('''
            SELECT strftime('%Y', t.date) AS y,
                   strftime('%m', t.date) AS m,
                   SUM(ABS(t.amount))      AS total
            FROM transactions t
            JOIN categories c ON c.id = t.budget_category_id
            WHERE c.name = 'Income'
              AND t.split = 0
            GROUP BY y, m
            ORDER BY y DESC, m DESC
            LIMIT :n
        '''), {"n": num_months}).fetchall()
    return [(int(r[0]), int(r[1]), r[2]) for r in reversed(rows)]


def get_spending_by_category(year: int, month: int) -> dict[int, float]:
    """
    Return {category_id: total_spent} for a given month, combining both
    direct-category transactions and split rows.
    """
    ym = _ym(year, month)
    with get_session() as session:
        rows = session.execute(text('''
            SELECT category_id, SUM(total) AS total FROM (
                SELECT budget_category_id AS category_id, ABS(amount) AS total
                FROM transactions
                WHERE strftime('%Y-%m', date) = :ym
                  AND split = 0
                  AND budget_category_id IS NOT NULL
                UNION ALL
                SELECT c.id AS category_id, ts.amount AS total
                FROM transaction_splits ts
                JOIN transactions t  ON ts.transaction_id = t.id
                JOIN categories    c ON c.name = ts.budget_category
                WHERE strftime('%Y-%m', t.date) = :ym
            )
            GROUP BY category_id
        '''), {"ym": ym}).fetchall()
    return {row[0]: row[1] for row in rows}


def get_existing_budget(year: int, month: int) -> dict[int, float]:
    """Return {category_id: budgeted_amount} for a previously saved budget."""
    with get_session() as session:
        rows = session.execute(
            select(Budget.category_id, Budget.amount).where(
                Budget.year == year, Budget.month == month
            )
        ).fetchall()
    return {row[0]: row[1] for row in rows}


def get_expected_income(year: int, month: int) -> Optional[float]:
    with get_session() as session:
        row = session.execute(
            select(MonthlyIncome.expected).where(
                MonthlyIncome.year == year, MonthlyIncome.month == month
            )
        ).fetchone()
    return row[0] if row else None


def save_budget(
    year: int,
    month: int,
    expected_income: float,
    category_amounts: dict[int, float],
) -> None:
    with get_session() as session:
        # Upsert expected income
        existing = session.execute(
            select(MonthlyIncome).where(
                MonthlyIncome.year == year, MonthlyIncome.month == month
            )
        ).scalar_one_or_none()
        if existing:
            existing.expected = expected_income
        else:
            session.add(MonthlyIncome(year=year, month=month, expected=expected_income))

        # Upsert / delete budget rows
        for cat_id, amount in category_amounts.items():
            row = session.execute(
                select(Budget).where(
                    Budget.year == year, Budget.month == month, Budget.category_id == cat_id
                )
            ).scalar_one_or_none()
            if amount > 0:
                if row:
                    row.amount = amount
                else:
                    session.add(Budget(year=year, month=month, category_id=cat_id, amount=amount))
            elif row:
                session.delete(row)


def get_budget_vs_actual(year: int, month: int) -> dict:
    """
    Return a comparison dict:
    {
        'year': int, 'month': int,
        'expected_income': float,
        'actual_income': float,
        'rows': [(category_id, name, budgeted, actual, diff), ...]
    }
    """
    budget = get_existing_budget(year, month)
    actual = get_spending_by_category(year, month)
    expected_income = get_expected_income(year, month) or 0.0

    ym = _ym(year, month)
    with get_session() as session:
        actual_income_row = session.execute(text('''
            SELECT COALESCE(SUM(ABS(t.amount)), 0) AS total
            FROM transactions t
            JOIN categories c ON c.id = t.budget_category_id
            WHERE c.name = 'Income' AND strftime('%Y-%m', t.date) = :ym
        '''), {"ym": ym}).fetchone()
        actual_income = actual_income_row[0]

        categories = session.execute(
            select(Category.id, Category.name).order_by(Category.id)
        ).fetchall()

    rows = []
    for cat_id, name in categories:
        if name == "Income":
            continue
        budgeted = budget.get(cat_id)
        spent    = actual.get(cat_id)
        if budgeted is None and spent is None:
            continue
        diff = (budgeted or 0) - (spent or 0)
        rows.append((cat_id, name, budgeted, spent, diff))

    return {
        "year": year, "month": month,
        "expected_income": expected_income,
        "actual_income": actual_income,
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

def _print_separator(widths: list[int], char: str = "─") -> None:
    print(char * (sum(widths) + len(widths) * 3 + 1))


def _print_row(cells: list[str], widths: list[int], alignments: list[str]) -> None:
    parts = []
    for cell, w, align in zip(cells, widths, alignments):
        if align == "r":
            parts.append(cell.rjust(w))
        else:
            parts.append(cell.ljust(w))
    print("  " + "   ".join(parts))


def view_budget_status(year: Optional[int] = None, month: Optional[int] = None) -> None:
    today = date.today()
    year  = year  or today.year
    month = month or today.month

    data = get_budget_vs_actual(year, month)
    if not data["rows"] and data["expected_income"] == 0:
        print(f"\nNo budget set for {MONTH_NAMES[month-1]} {year}.")
        return

    print(f"\n=== Budget Status: {MONTH_NAMES[month-1]} {year} ===\n")

    col_w = [36, 10, 10, 10]
    aligns = ["l", "r", "r", "r"]
    headers = ["Category", "Budget", "Actual", "Diff"]
    _print_row(headers, col_w, aligns)
    _print_separator([sum(col_w) + 9])

    total_budget = 0.0
    total_actual = 0.0

    for _, name, budgeted, spent, diff in data["rows"]:
        b = budgeted or 0
        s = spent    or 0
        d = b - s
        total_budget += b
        total_actual += s

        status = ""
        if budgeted and spent:
            status = " ✓" if d >= 0 else " ▲"
        b_str = _fmt(budgeted, 10)
        s_str = _fmt(spent,    10)
        d_str = (_fmt(d, 9) + status) if (budgeted or spent) else " " * 10

        _print_row(
            [name[:36], b_str, s_str, d_str],
            col_w, aligns
        )

    _print_separator([sum(col_w) + 9])
    _print_row(
        ["Total", _fmt(total_budget, 10), _fmt(total_actual, 10),
         _fmt(total_budget - total_actual, 10)],
        col_w, aligns
    )

    print(f"\n  Expected income : {_fmt(data['expected_income'], 10)}")
    print(f"  Actual income   : {_fmt(data['actual_income'],   10)}")


# ---------------------------------------------------------------------------
# Interactive budget setup
# ---------------------------------------------------------------------------

def run_budget_setup() -> None:
    """
    Interactive wizard to plan a monthly budget.
    Defaults to the next calendar month.
    """
    today = date.today()
    # Default: plan for next month
    if today.month == 12:
        target_year, target_month = today.year + 1, 1
    else:
        target_year, target_month = today.year, today.month + 1

    print(f"\n=== Budget Planning: {MONTH_NAMES[target_month-1]} {target_year} ===")

    # ---- Income history ----
    income_history = get_income_history(num_months=6)
    if income_history:
        print("\n  Past income:")
        for y, m, total in income_history:
            print(f"    {MONTH_NAMES[m-1]:10} {y}   {_fmt(total, 10)}")
    else:
        print("\n  (No income transactions categorised yet.)")

    # Suggest last known income or last expected
    last_income = income_history[-1][2] if income_history else None
    prev_expected = get_expected_income(target_year, target_month) or last_income

    suggestion = f"[{prev_expected:,.2f}] " if prev_expected else ""
    while True:
        raw = input(f"\n  Expected income for {MONTH_NAMES[target_month-1]} {target_year} {suggestion}: ").strip()
        if not raw and prev_expected:
            expected_income = prev_expected
            break
        try:
            expected_income = float(raw.replace(",", ""))
            if expected_income >= 0:
                break
        except ValueError:
            pass
        print("  Enter a positive number.")

    # ---- Spending history ----
    prev3 = _prev_months(target_year, target_month, 3)
    spending_history = [get_spending_by_category(y, m) for y, m in prev3]

    # Last month's budget as default
    last_budget = get_existing_budget(*prev3[-1]) if prev3 else {}
    existing    = get_existing_budget(target_year, target_month)

    with get_session() as session:
        categories = session.execute(
            select(Category.id, Category.name).order_by(Category.id)
        ).fetchall()

    income_cat_id = next((cid for cid, name in categories if name == "Income"), None)
    all_expense_cats = [(cid, name) for cid, name in categories if cid != income_cat_id]

    print(f"\n  Category spending (last 3 months):\n")

    month_headers = [f"{MONTH_NAMES[m-1][:3]} {y}" for y, m in prev3]
    col_w = [36, 9, 9, 9, 10]
    aligns = ["l", "r", "r", "r", "r"]
    _print_row(["Category"] + month_headers + ["Budget"], col_w, aligns)
    _print_separator([sum(col_w) + len(col_w) * 3])

    for cat_id, name in all_expense_cats:
        has_any = any(s.get(cat_id) for s in spending_history) or existing.get(cat_id)
        if not has_any:
            continue
        row_data = [name[:36]]
        for s in spending_history:
            amt = s.get(cat_id)
            row_data.append(_fmt(amt, 9) if amt else " " * 9)
        row_data.append("")
        _print_row(row_data, col_w, aligns)

    # ---- Budget entry ----
    print(f"\n  Enter budget for each category.")
    print(f"  Press Enter to carry last budget, type 0 to clear, or enter an amount.\n")

    new_budget: dict[int, float] = {}

    for cat_id, name in all_expense_cats:
        last = existing.get(cat_id) or last_budget.get(cat_id)
        recent_spend = spending_history[-1].get(cat_id) if spending_history else None
        suggestion_val = last or recent_spend

        hint_parts = []
        if last:
            hint_parts.append(f"last budget: {last:,.2f}")
        if recent_spend and recent_spend != last:
            hint_parts.append(f"last month: {recent_spend:,.2f}")
        hint = f" ({', '.join(hint_parts)})" if hint_parts else ""

        while True:
            raw = input(f"  {name[:40]:<40}{hint}: ").strip()
            if not raw:
                if suggestion_val:
                    new_budget[cat_id] = suggestion_val
                break
            if raw == "0":
                break
            try:
                amt = float(raw.replace(",", ""))
                if amt > 0:
                    new_budget[cat_id] = amt
                    break
                elif amt == 0:
                    break
            except ValueError:
                pass
            print("    Enter a positive number, 0 to skip, or Enter to carry last.")

    # ---- Summary ----
    total_budgeted = sum(new_budget.values())
    unallocated    = expected_income - total_budgeted

    print(f"\n{'─'*50}")
    print(f"  Expected income : {_fmt(expected_income, 12)}")
    print(f"  Total budgeted  : {_fmt(total_budgeted,  12)}")
    unalloc_str = _fmt(unallocated, 12)
    tag = "  (surplus)" if unallocated >= 0 else "  (over budget!)"
    print(f"  Unallocated     : {unalloc_str}{tag}")
    print(f"{'─'*50}")

    raw = input("\n  Save this budget? [y/n]: ").strip().lower()
    if raw in ("y", "yes", ""):
        save_budget(target_year, target_month, expected_income, new_budget)
        print(f"  Budget saved for {MONTH_NAMES[target_month-1]} {target_year}.")
    else:
        print("  Budget not saved.")
