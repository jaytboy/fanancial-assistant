"""
Receipt processing pipeline.

On startup, scans receipts/unprocessed/ for image files, OCRs each one with
EasyOCR, extracts structured data (business, address, date, line items, totals),
attempts to match each receipt to an existing transaction, and stores everything
in the database.  Processing runs in a background daemon thread so the CLI
remains responsive.
"""

import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from finance_rag.database import get_session
from sqlalchemy import text

# ---------------------------------------------------------------------------
# Folder layout
# ---------------------------------------------------------------------------

RECEIPTS_DIR   = Path("receipts")
UNPROCESSED    = RECEIPTS_DIR / "unprocessed"
PROCESSED      = RECEIPTS_DIR / "processed"
FAILED         = RECEIPTS_DIR / "failed"

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".webp"}

# ---------------------------------------------------------------------------
# Parsing constants
# ---------------------------------------------------------------------------

_PRICE_RE = re.compile(r'\$?\s*(\d{1,4}[,\.]\d{2})\b')

_DATE_RES = [
    re.compile(r'\b(\d{1,2})[/\-](\d{1,2})[/\-](\d{2,4})\b'),          # MM/DD/YYYY or DD/MM/YYYY
    re.compile(r'\b(\d{4})[/\-](\d{2})[/\-](\d{2})\b'),                 # YYYY-MM-DD
    re.compile(
        r'\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*'
        r'\.?\s+(\d{1,2}),?\s+(\d{4})\b', re.I),                        # Month DD YYYY
]

_MONTH_MAP = {m: i for i, m in enumerate(
    ['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'], 1
)}

_TOTAL_KW    = {'total', 'amount due', 'balance due', 'grand total', 'total due', 'amt due'}
_SUBTOTAL_KW = {'subtotal', 'sub total', 'sub-total', 'merchandise', 'net amount'}
_TAX_KW      = {'tax', 'sales tax', 'hst', 'gst', 'pst', 'vat', 'est tax', 'state tax'}
_SKIP_KW     = {
    'thank', 'visit', 'welcome', 'cashier', 'server', 'table', 'register',
    'terminal', 'approved', 'signature', 'change due', 'cash', 'credit card',
    'debit card', 'member', 'coupon', 'you saved', 'savings', 'points',
    'rewards', 'survey', 'receipt #', 'trans #', 'auth',
}

_ADDRESS_RE  = re.compile(
    r'\b\d+\s+[A-Za-z]+\s+(St|Ave|Blvd|Rd|Dr|Way|Ln|Ct|Pl|Road|Street|Avenue|Drive)\b', re.I
)
_ZIP_RE      = re.compile(r'\b\d{5}(?:-\d{4})?\b')

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class ReceiptItem:
    name: str
    quantity: float = 1.0
    unit_price: Optional[float] = None
    total_price: Optional[float] = None
    tax_amount: float = 0.0
    budget_category_id: Optional[int] = None


@dataclass
class ParsedReceipt:
    image_path: str
    business_name: Optional[str] = None
    business_address: Optional[str] = None
    transaction_date: Optional[date] = None
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    total: Optional[float] = None
    items: list = field(default_factory=list)  # list[ReceiptItem]
    transaction_id: Optional[int] = None
    status: str = "pending"

# ---------------------------------------------------------------------------
# OCR — lazy-loaded EasyOCR reader
# ---------------------------------------------------------------------------

_ocr_reader = None
_ocr_lock   = threading.Lock()


def _get_ocr_reader():
    global _ocr_reader
    if _ocr_reader is None:
        with _ocr_lock:
            if _ocr_reader is None:
                import easyocr
                _ocr_reader = easyocr.Reader(["en"], verbose=False)
    return _ocr_reader


def _ocr_image(image_path: str) -> list:
    """Run EasyOCR and return (y_centre, text, confidence) sorted top-to-bottom."""
    reader = _get_ocr_reader()
    raw = reader.readtext(str(image_path), detail=1)
    lines = []
    for bbox, text, conf in raw:
        y = (bbox[0][1] + bbox[2][1]) / 2.0
        lines.append((y, text.strip(), conf))
    return sorted(lines, key=lambda x: x[0])

# ---------------------------------------------------------------------------
# Date parsing helpers
# ---------------------------------------------------------------------------

def _try_parse_date(text: str) -> Optional[date]:
    """Try every date pattern against text; return a date or None."""
    for pattern in _DATE_RES:
        m = pattern.search(text)
        if not m:
            continue
        try:
            groups = m.groups()
            # YYYY-MM-DD
            if len(groups[0]) == 4 and groups[0].isdigit():
                return date(int(groups[0]), int(groups[1]), int(groups[2]))
            # Month DD YYYY  (named month)
            if not groups[0].isdigit():
                month = _MONTH_MAP.get(groups[0][:3].lower())
                if month:
                    year  = int(groups[2])
                    year  = 2000 + year if year < 100 else year
                    return date(year, month, int(groups[1]))
            # MM/DD/YYYY  (ambiguous — assume US format)
            m1, m2, y = int(groups[0]), int(groups[1]), int(groups[2])
            y = 2000 + y if y < 100 else y
            if 1 <= m1 <= 12 and 1 <= m2 <= 31:
                return date(y, m1, m2)
        except (ValueError, IndexError):
            continue
    return None

# ---------------------------------------------------------------------------
# Receipt text parser
# ---------------------------------------------------------------------------

def _parse_receipt(sorted_lines: list) -> ParsedReceipt:
    """
    Extract structured data from (y, text, confidence) OCR lines.

    Strategy:
      • Work top-to-bottom.
      • Header  (no prices): business name, address, date.
      • Body    (has prices, not summary keywords): line items.
      • Footer  (summary keywords): subtotal, tax, total.
    """
    receipt = ParsedReceipt(image_path="")
    texts   = [t.strip() for _, t, _ in sorted_lines if t.strip()]

    # ---- Pass 1: totals, tax, subtotal, date (scan all lines) ----
    for text in texts:
        lower = text.lower()
        if any(kw in lower for kw in _SKIP_KW):
            continue

        price_m = _PRICE_RE.search(text)
        price   = float(price_m.group(1).replace(",", "")) if price_m else None

        # Date
        if receipt.transaction_date is None:
            d = _try_parse_date(text)
            if d and 2000 <= d.year <= datetime.now().year + 1:
                receipt.transaction_date = d
                continue

        if price is None:
            continue

        if any(kw in lower for kw in _TOTAL_KW) and "sub" not in lower:
            # Keep the largest "total" seen (grand total > running subtotal)
            if receipt.total is None or price > receipt.total:
                receipt.total = price
        elif any(kw in lower for kw in _SUBTOTAL_KW):
            receipt.subtotal = price
        elif any(kw in lower for kw in _TAX_KW) and "total" not in lower:
            receipt.tax = (receipt.tax or 0.0) + price

    # ---- Pass 2: header — business name & address (first ~8 non-empty lines) ----
    header = []
    for text in texts[:10]:
        if _PRICE_RE.search(text):
            break
        if _try_parse_date(text):
            break
        if any(kw in text.lower() for kw in _SKIP_KW):
            continue
        if len(text) >= 2:
            header.append(text)

    if header:
        receipt.business_name = header[0]
        addr_parts = []
        for line in header[1:]:
            if _ADDRESS_RE.search(line) or _ZIP_RE.search(line):
                addr_parts.append(line)
            elif addr_parts or (len(line) > 4 and not line.replace(" ", "").isdigit()):
                addr_parts.append(line)
        if addr_parts:
            receipt.business_address = ", ".join(addr_parts)

    # ---- Pass 3: line items ----
    # Items are priced lines that are NOT summary lines and appear after the header
    past_header   = False
    past_subtotal = False

    for text in texts:
        lower = text.lower()

        if any(kw in lower for kw in _SKIP_KW):
            continue

        # Once we see a summary keyword, stop collecting items
        if any(kw in lower for kw in _SUBTOTAL_KW | _TOTAL_KW | _TAX_KW):
            past_subtotal = True
            continue
        if past_subtotal:
            continue

        price_m = _PRICE_RE.search(text)
        if not price_m:
            continue
        price = float(price_m.group(1).replace(",", ""))

        # Skip prices in header (business name / phone numbers)
        if not past_header:
            if receipt.transaction_date and price < 9999:
                past_header = True
            elif len(receipt.items) == 0 and price > 0:
                past_header = True
            else:
                continue

        if price <= 0:
            continue

        # Extract item name: everything before the price
        name = _PRICE_RE.sub("", text).strip().rstrip(".-*: ")
        name = re.sub(r"\s{2,}", " ", name)

        # Quantity prefix like "2 x" or "x2" or "2@"
        qty = 1.0
        qty_m = re.match(r"^(\d+)\s*[xX@]\s*", name)
        if qty_m:
            qty  = float(qty_m.group(1))
            name = name[qty_m.end():].strip()

        if len(name) < 1:
            name = "Item"

        receipt.items.append(ReceiptItem(
            name=name,
            quantity=qty,
            unit_price=round(price / qty, 2) if qty > 1 else None,
            total_price=price,
        ))

    # Infer subtotal from items when missing
    if receipt.subtotal is None and receipt.items:
        receipt.subtotal = round(sum(i.total_price for i in receipt.items if i.total_price), 2)

    return receipt

# ---------------------------------------------------------------------------
# Transaction matching
# ---------------------------------------------------------------------------

def _match_transaction(receipt: ParsedReceipt, db_path: str) -> Optional[int]:
    """
    Find the best matching transaction for a receipt.

    Matches on amount (±$0.02) and date (±2 days).  When multiple candidates
    exist, uses merchant name fuzzy matching to pick the best one.
    """
    if receipt.total is None:
        return None

    with get_session() as session:
        if receipt.transaction_date:
            candidates = session.execute(text('''
                SELECT t.id, t.amount, t.date, mn.name AS merchant_name
                FROM transactions t
                LEFT JOIN merchant_names mn ON t.merchant_name_id = mn.id
                WHERE ABS(ABS(t.amount) - :total) < 0.03
                  AND DATE(t.date) BETWEEN DATE(:d, "-2 days") AND DATE(:d, "+2 days")
                ORDER BY ABS(ABS(t.amount) - :total) ASC
            '''), {"total": receipt.total, "d": receipt.transaction_date.isoformat()}).fetchall()
        else:
            candidates = session.execute(text('''
                SELECT t.id, t.amount, t.date, mn.name AS merchant_name
                FROM transactions t
                LEFT JOIN merchant_names mn ON t.merchant_name_id = mn.id
                WHERE ABS(ABS(t.amount) - :total) < 0.03
                ORDER BY ABS(ABS(t.amount) - :total) ASC
                LIMIT 10
            '''), {"total": receipt.total}).fetchall()

    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0][0]

    # Tiebreak with merchant fuzzy match
    if receipt.business_name:
        from rapidfuzz import fuzz
        best_id    = candidates[0][0]
        best_score = 0
        for row in candidates:
            if row[3]:  # merchant_name
                score = fuzz.token_set_ratio(
                    receipt.business_name.lower(),
                    row[3].lower(),
                )
                if score > best_score:
                    best_score = score
                    best_id    = row[0]
        return best_id

    return candidates[0][0]

# ---------------------------------------------------------------------------
# Database persistence
# ---------------------------------------------------------------------------

def _save_receipt_to_db(receipt: ParsedReceipt, db_path: str) -> int:
    """Upsert receipt and items; return receipt_id."""
    td = receipt.transaction_date.isoformat() if receipt.transaction_date else None

    with get_session() as session:
        existing = session.execute(
            text("SELECT id FROM receipts WHERE image_path = :p"),
            {"p": receipt.image_path}
        ).fetchone()

        if existing:
            receipt_id = existing[0]
            session.execute(text('''
                UPDATE receipts
                SET processed_at = datetime("now"), business_name = :bn, business_address = :ba,
                    transaction_date = :td, subtotal = :sub, tax = :tax, total = :total,
                    transaction_id = :tid, status = :status
                WHERE id = :rid
            '''), {
                "bn": receipt.business_name, "ba": receipt.business_address,
                "td": td, "sub": receipt.subtotal, "tax": receipt.tax, "total": receipt.total,
                "tid": receipt.transaction_id, "status": receipt.status, "rid": receipt_id,
            })
            session.execute(text("DELETE FROM receipt_items WHERE receipt_id = :rid"), {"rid": receipt_id})
        else:
            result = session.execute(text('''
                INSERT INTO receipts
                    (image_path, processed_at, business_name, business_address,
                     transaction_date, subtotal, tax, total, transaction_id, status)
                VALUES (:img, datetime("now"), :bn, :ba, :td, :sub, :tax, :total, :tid, :status)
            '''), {
                "img": receipt.image_path, "bn": receipt.business_name, "ba": receipt.business_address,
                "td": td, "sub": receipt.subtotal, "tax": receipt.tax, "total": receipt.total,
                "tid": receipt.transaction_id, "status": receipt.status,
            })
            receipt_id = result.lastrowid

        for item in receipt.items:
            session.execute(text('''
                INSERT INTO receipt_items (receipt_id, name, quantity, unit_price, total_price, tax_amount)
                VALUES (:rid, :name, :qty, :up, :tp, :tax)
            '''), {
                "rid": receipt_id, "name": item.name, "qty": item.quantity,
                "up": item.unit_price, "tp": item.total_price, "tax": item.tax_amount,
            })

    return receipt_id

# ---------------------------------------------------------------------------
# Single-image processing
# ---------------------------------------------------------------------------

def _ensure_receipt_dirs() -> None:
    for d in (UNPROCESSED, PROCESSED, FAILED):
        d.mkdir(parents=True, exist_ok=True)


def _move_image(src: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    if dest.exists():
        stem  = src.stem
        suffix = src.suffix
        dest  = dest_dir / f"{stem}_{int(datetime.now().timestamp())}{suffix}"
    shutil.move(str(src), str(dest))


def process_image(image_path: Path, db_path: str) -> ParsedReceipt:
    """
    OCR one image, parse it, match a transaction, save to DB, move the file.

    Returns the ParsedReceipt (useful for callers that want to inspect the result).
    """
    receipt = ParsedReceipt(image_path=str(image_path))

    try:
        ocr_lines = _ocr_image(str(image_path))
        receipt   = _parse_receipt(ocr_lines)
        receipt.image_path = str(image_path)

        # Match to a transaction
        receipt.transaction_id = _match_transaction(receipt, db_path)
        receipt.status = "matched" if receipt.transaction_id else "processed"

        _save_receipt_to_db(receipt, db_path)
        _move_image(image_path, PROCESSED)

        label = receipt.business_name or image_path.name
        match_note = f"→ transaction #{receipt.transaction_id}" if receipt.transaction_id else "→ no match"
        print(f"  [Receipt] {label}  {match_note}")

    except Exception as exc:
        receipt.status = "failed"
        try:
            _save_receipt_to_db(receipt, db_path)
        except Exception:
            pass
        _move_image(image_path, FAILED)
        print(f"  [Receipt] Failed to process {image_path.name}: {exc}")

    return receipt

# ---------------------------------------------------------------------------
# Batch processing & background thread
# ---------------------------------------------------------------------------

def _process_new_receipts(db_path: str) -> None:
    """Scan UNPROCESSED folder and OCR every image found."""
    _ensure_receipt_dirs()

    images = [p for p in UNPROCESSED.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS]
    if not images:
        return

    print(f"\n[Receipt processor] Processing {len(images)} new image(s)…")

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="ocr") as pool:
        futures = {pool.submit(process_image, img, db_path): img for img in images}
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as exc:
                img = futures[future]
                print(f"  [Receipt] Unexpected error for {img.name}: {exc}")

    print("[Receipt processor] Done.")


def start_background_processing(db_path: str) -> None:
    """Launch receipt OCR in a background daemon thread (non-blocking)."""
    _ensure_receipt_dirs()
    thread = threading.Thread(
        target=_process_new_receipts,
        args=(db_path,),
        daemon=True,
        name="receipt-processor",
    )
    thread.start()
