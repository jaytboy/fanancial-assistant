from dataclasses import dataclass
from typing import Dict, List, Tuple, Optional, TypedDict
from datetime import datetime
from difflib import SequenceMatcher


class _FieldPattern(TypedDict):
    exact: List[str]
    partial: List[str]
    weight: float


# Enhanced keyword patterns for fuzzy matching
FIELD_PATTERNS: Dict[str, _FieldPattern] = {
    "date": {
        "exact": ["date", "posted", "transaction date", "trans date", "posting date"],
        "partial": ["date", "posted", "posting", "transaction", "trans"],
        "weight": 1.0
    },
    "amount": {
        "exact": ["amount", "debit", "credit", "value", "total"],
        "partial": ["amount", "amt", "debit", "credit", "value", "total", "sum"],
        "weight": 1.0
    },
    "description": {
        "exact": ["description", "memo", "details", "narrative", "payee"],
        "partial": ["description", "desc", "memo", "detail", "narrative", "note", "payee"],
        "weight": 0.9
    },
    "bank_category": {
        "exact": ["category", "type", "class", "classification"],
        "partial": ["category", "cat", "type", "class"],
        "weight": 0.7
    }
}

COMMON_DATE_FORMATS = [
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%Y-%m-%d",
    "%m-%d-%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%m/%d/%y",
    "%d/%m/%y",
]

@dataclass
class CSVFieldMapping:
    field_name: str
    csv_header: str
    sign: int = 1
    date_format: Optional[str] = None

class CSVFormatBuilder:

    def __init__(self):
        self.account_name: Optional[str] = None
        self.account_name_id: Optional[int] = None
        self.mappings: List[CSVFieldMapping] = []
        self._finalized = False

    # ---------- Step 1–4: Assign CSV headers ----------

    def add_field(self, field_name: str, csv_header: str, sign: int = 1):
        self._ensure_not_finalized()
        self.mappings.append(
            CSVFieldMapping(
                field_name=field_name,
                csv_header=csv_header,
                sign=sign
            )
        )

    def add_amount_field(self, csv_header: str, sign: int = 1):
        self.add_field("amount", csv_header, sign)

    def add_unused_fields(self, remaining_headers: List[Tuple[str, str]]):
        """
        Add all remaining CSV headers as unused fields.
        """
        self._ensure_not_finalized()

        for header, _ in remaining_headers:
            self.mappings.append(
                CSVFieldMapping(
                    field_name="__unused__",
                    csv_header=header
                )
            )

    # ---------- Step 5: Assign date format ----------

    def assign_date_format_from_sample(self, sample_value: str):
        self._ensure_not_finalized()

        for fmt in COMMON_DATE_FORMATS:
            try:
                datetime.strptime(sample_value, fmt)
                self._set_date_format(fmt)
                return fmt
            except ValueError:
                continue

        raise ValueError(f"Could not infer date format from '{sample_value}'")

    def _set_date_format(self, date_format: str):
        for mapping in self.mappings:
            if mapping.field_name == "date":
                mapping.date_format = date_format
                return
        raise RuntimeError("Date field must be added before assigning date format")

   # ---------- Step 7: Set account name (final step) ----------

    def set_account_name(self, account_name: str):
        self._ensure_not_finalized()
        self.account_name = account_name

    # ---------- Finalization & validation ----------

    def finalize(self):
        """
        Must be called after all steps are complete.
        """
        if not self.account_name:
            raise ValueError("account_name must be set before finalizing")

        fields = [m.field_name for m in self.mappings]

        if "date" not in fields:
            raise ValueError("Missing date field mapping")

        if "amount" not in fields:
            raise ValueError("Missing amount field mapping")

        if not any(m.date_format for m in self.mappings if m.field_name == "date"):
            raise ValueError("Date format not assigned")

        self._finalized = True

    def _ensure_not_finalized(self):
        if self._finalized:
            raise RuntimeError("Builder is finalized and cannot be modified")

    # ---------- Persistence helpers ----------

    def account_name_row(self):
        if not self._finalized:
            raise RuntimeError("Must finalize before generating rows")
        return (self.account_name,)

    def csv_format_rows(self, account_name_id: int):
        if not self._finalized:
            raise RuntimeError("Must finalize before generating rows")

        return [
            (
                account_name_id,
                m.csv_header,
                m.field_name,
                m.sign,
                m.date_format,
            )
            for m in self.mappings
        ]
    
    def save(self, db_connection):
        """
        Save the finalized configuration to the database.
        
        Args:
            db_connection: Active sqlite3 database connection
            
        Returns:
            int: The account_name_id of the saved configuration
            
        Raises:
            RuntimeError: If builder is not finalized
            sqlite3.Error: If database operation fails
        """
        if not self._finalized:
            raise RuntimeError("Must finalize before saving to database")
        
        cursor = db_connection.cursor()
        
        try:
            # Insert account name
            cursor.execute(
                "INSERT INTO account_names (name) VALUES (?)",
                self.account_name_row()
            )
            account_id = cursor.lastrowid
            
            # Insert CSV format mappings
            cursor.executemany(
                """INSERT INTO csv_formats 
                (account_name_id, csv_header, field_name, sign, date_format) 
                VALUES (?, ?, ?, ?, ?)""",
                self.csv_format_rows(account_id)
            )
            return account_id
            
        except Exception as e:
            db_connection.rollback()
            raise RuntimeError(f"Failed to save configuration: {e}") from e

@dataclass
class FieldMatch:
    """Represents a potential field match with confidence score."""
    field_name: str
    csv_header: str
    confidence: float
    match_type: str  # 'exact', 'fuzzy', 'partial'
    example_value: str


class AutoDetector:
    """Automatically detect CSV field mappings using fuzzy matching."""
    
    def __init__(self, headers_with_examples: List[Tuple[str, str]]):
        """
        Args:
            headers_with_examples: List of (header, example_value) tuples
        """
        self.headers_with_examples = headers_with_examples
        
    def fuzzy_similarity(self, str1: str, str2: str) -> float:
        """Calculate fuzzy string similarity (0.0-1.0)."""
        return SequenceMatcher(None, str1.lower(), str2.lower()).ratio()
    
    def contains_partial_match(self, header: str, keywords: List[str]) -> Tuple[bool, float]:
        """Check if header contains any keyword with partial matching."""
        header_lower = header.lower()
        best_match = 0.0
        
        for keyword in keywords:
            if keyword in header_lower:
                # Bonus for exact substring match
                best_match = max(best_match, 0.9)
            else:
                # Fuzzy match for typos/variations
                similarity = self.fuzzy_similarity(header_lower, keyword)
                best_match = max(best_match, similarity)
        
        return best_match > 0.6, best_match
    
    def score_header_for_field(self, header: str, field_name: str) -> Tuple[float, str]:
        """
        Score how well a header matches a field.
        Returns (confidence, match_type)
        """
        if field_name not in FIELD_PATTERNS:
            return 0.0, "none"
        
        patterns = FIELD_PATTERNS[field_name]
        header_lower = header.lower().strip()
        
        # Check exact matches first
        for exact in patterns["exact"]:
            if header_lower == exact.lower():
                return 1.0 * patterns["weight"], "exact"
        
        # Check partial/fuzzy matches
        found, score = self.contains_partial_match(header, patterns["partial"])
        
        if found:
            return score * patterns["weight"], "fuzzy" if score < 0.9 else "partial"
        
        return 0.0, "none"
    
    def find_best_match(self, field_name: str, available_headers: List[Tuple[str, str]]) -> Optional[FieldMatch]:
        """
        Find the best matching header for a field.
        Returns FieldMatch or None if no good match found.
        """
        best_match = None
        best_score = 0.5  # Minimum confidence threshold
        
        for header, example in available_headers:
            score, match_type = self.score_header_for_field(header, field_name)
            
            if score > best_score:
                best_score = score
                best_match = FieldMatch(
                    field_name=field_name,
                    csv_header=header,
                    confidence=score,
                    match_type=match_type,
                    example_value=example
                )
        
        return best_match
    
    def detect_date_format(self, example_value: str) -> Optional[str]:
        """Detect date format from example value."""
        for fmt in COMMON_DATE_FORMATS:
            try:
                datetime.strptime(example_value.strip(), fmt)
                return fmt
            except ValueError:
                continue
        
        return None
    
    def detect_amount_sign(self, header: str) -> int:
        """
        Detect if amount should be positive or negative.
        Credits/withdrawals are typically negative.
        """
        header_lower = header.lower()
        
        # Check for credit indicators
        if any(word in header_lower for word in ["credit", "withdrawal", "payment", "outgoing"]):
            return -1
        
        # Default to positive (debit)
        return 1
    
    def find_dual_amount_columns(self, available_headers: List[Tuple[str, str]]) -> Optional[Tuple[FieldMatch, FieldMatch]]:
        """
        Detect if there are separate debit/credit columns.
        Returns (debit_match, credit_match) or None
        """
        potential_debits = []
        potential_credits = []
        
        for header, example in available_headers:
            header_lower = header.lower()
            
            # Look for debit indicators
            if any(word in header_lower for word in ["debit", "withdrawal", "payment", "outgoing", "spent"]):
                score, match_type = self.score_header_for_field(header, "amount")
                if score > 0.3:
                    potential_debits.append(FieldMatch(
                        field_name="amount",
                        csv_header=header,
                        confidence=score,
                        match_type=match_type,
                        example_value=example
                    ))
            
            # Look for credit indicators
            if any(word in header_lower for word in ["credit", "deposit", "incoming", "received"]):
                score, match_type = self.score_header_for_field(header, "amount")
                if score > 0.3:
                    potential_credits.append(FieldMatch(
                        field_name="amount",
                        csv_header=header,
                        confidence=score,
                        match_type=match_type,
                        example_value=example
                    ))
        
        # If we found both types, return the best of each
        if potential_debits and potential_credits:
            best_debit = max(potential_debits, key=lambda m: m.confidence)
            best_credit = max(potential_credits, key=lambda m: m.confidence)
            return best_debit, best_credit
        
        return None

# ---- helper I/O functions ----

def load_csv_headers_with_examples(csv_headings: List[str], csv_row: List[str]) -> List[Tuple[str, str]]: # Not used. Consider removing.
    """
    Loads headers with example values from a CSV file.
    """
    headers = csv_headings
    examples = csv_row
    return list(zip(headers, examples))

# ---- Wizard ----

class CSVFormatWizard:
    def __init__(self, builder, headers_with_examples):
        self.builder = builder
        self.available_headers = headers_with_examples
        self.detector = AutoDetector(headers_with_examples)
        self.history = []
        self.date_example = None

    def run(self):
        steps = [
            self._step_date,
            self._step_amount,
            self._step_description,
            self._step_bank_category,
            self._step_unused_fields,
            self._step_date_format,
            self._step_account_name,
            self._review,
        ]

        i = 0
        print()
        for header, example in self.available_headers:
            print(f"  {header:<20} (e.g. {example})")
        while i < len(steps):
            result = steps[i]()
            if result == "back":
                if not self.history:
                    print("Already at first step.")
                else:
                    self.history.pop().undo_fn()
                    i -= 1
            else:
                i += 1

        self.builder.finalize()
        print("\n✓ Configuration complete.")

    def _step_date(self):
        print("\nStep 1: Select DATE column")
        
        # Try to auto-detect
        match = self.detector.find_best_match("date", self.available_headers)
        
        if match:
            print(f"\n🔍 Auto-detected: '{match.csv_header}' (confidence: {match.confidence:.0%})")
            print(f"   Example value: {match.example_value}")
            
            if yes_no("   Use this column for date?"):
                # User accepted auto-suggestion
                self.builder.add_field("date", match.csv_header)
                self.date_example = match.example_value
                self.available_headers.remove((match.csv_header, match.example_value))
                
                self.history.append(
                    WizardStep(
                        undo_fn=lambda h=match.csv_header, e=match.example_value: (
                            self.builder.mappings.pop(),
                            self.available_headers.append((h, e))
                        )
                    )
                )
                return
        
        # Manual selection
        print("\nManual selection:")
        h, ex, status = select_header(
            self.available_headers,
            "date",
            "(type number to select, or 'b' to go back)"
        )
        
        if status == "back":
            return "back"

        self.builder.add_field("date", h)
        self.date_example = ex

        self.history.append(
            WizardStep(
                undo_fn=lambda: (
                    self.builder.mappings.pop(),
                    self.available_headers.append((h, ex))
                )
            )
        )

    def _step_amount(self):
        print("\nStep 2: Select AMOUNT column")
        
        # Check for dual amount columns first
        dual_match = self.detector.find_dual_amount_columns(self.available_headers)
        
        if dual_match:
            debit_match, credit_match = dual_match
            print(f"\n🔍 Auto-detected DUAL amount columns:")
            print(f"   Debit:  '{debit_match.csv_header}' (example: {debit_match.example_value})")
            print(f"   Credit: '{credit_match.csv_header}' (example: {credit_match.example_value})")
            
            if yes_no("   Use these columns for amount?"):
                # User accepted dual columns
                self.builder.add_amount_field(debit_match.csv_header, sign=1)
                self.builder.add_amount_field(credit_match.csv_header, sign=-1)
                
                self.available_headers.remove((debit_match.csv_header, debit_match.example_value))
                self.available_headers.remove((credit_match.csv_header, credit_match.example_value))
                
                undo_headers = [
                    (debit_match.csv_header, debit_match.example_value),
                    (credit_match.csv_header, credit_match.example_value)
                ]
                
                self.history.append(
                    WizardStep(
                        undo_fn=lambda: (
                            [self.builder.mappings.pop() for _ in range(2)],
                            self.available_headers.extend(undo_headers)
                        )
                    )
                )
                return
        
        # Try single amount column
        match = self.detector.find_best_match("amount", self.available_headers)
        
        if match:
            print(f"\n🔍 Auto-detected: '{match.csv_header}' (confidence: {match.confidence:.0%})")
            print(f"   Example value: {match.example_value}")
            
            if yes_no("   Use this column for amount?"):
                sign = self.detector.detect_amount_sign(match.csv_header)
                self.builder.add_amount_field(match.csv_header, sign=sign)
                self.available_headers.remove((match.csv_header, match.example_value))
                
                undo_headers = [(match.csv_header, match.example_value)]
                undo_count = 1
                
                # Ask about second amount column
                if yes_no("   Is there a second amount column with opposite sign?"):
                    h2, ex2, status = select_header(
                        self.available_headers,
                        "amount",
                        "Select opposite-sign AMOUNT column"
                    )
                    
                    if status == "back":
                        self.available_headers.append((match.csv_header, match.example_value))
                        self.builder.mappings.pop()
                        return "back"

                    self.builder.add_amount_field(h2, sign=-sign)
                    undo_headers.append((h2, ex2))
                    undo_count = 2
                
                self.history.append(
                    WizardStep(
                        undo_fn=lambda: (
                            [self.builder.mappings.pop() for _ in range(undo_count)],
                            self.available_headers.extend(undo_headers)
                        )
                    )
                )
                return
        
        # Manual selection
        print("\nManual selection:")
        h, ex, status = select_header(
            self.available_headers,
            "amount",
            "(type number to select, or 'b' to go back)"
        )
        
        if status == "back":
            return "back"

        self.builder.add_amount_field(h)

        undo_headers = [(h, ex)]
        undo_count = 1

        if yes_no("Is there a second amount column with opposite sign?"):
            h2, ex2, status = select_header(
                self.available_headers,
                "amount",
                "Select opposite-sign AMOUNT column"
            )
            if status == "back":
                self.available_headers.append((h, ex))
                self.builder.mappings.pop()
                return "back"

            self.builder.add_amount_field(h2, sign=-1)
            undo_headers.append((h2, ex2))
            undo_count = 2

        self.history.append(
            WizardStep(
                undo_fn=lambda: (
                    [self.builder.mappings.pop() for _ in range(undo_count)],
                    self.available_headers.extend(undo_headers)
                )
            )
        )

    def _step_description(self):
        print("\nStep 3: Select DESCRIPTION column")
        
        # Try to auto-detect
        match = self.detector.find_best_match("description", self.available_headers)
        
        if match:
            print(f"\n🔍 Auto-detected: '{match.csv_header}' (confidence: {match.confidence:.0%})")
            print(f"   Example value: {match.example_value}")
            
            if yes_no("   Use this column for description?"):
                self.builder.add_field("description", match.csv_header)
                self.available_headers.remove((match.csv_header, match.example_value))
                
                self.history.append(
                    WizardStep(
                        undo_fn=lambda h=match.csv_header, e=match.example_value: (
                            self.builder.mappings.pop(),
                            self.available_headers.append((h, e))
                        )
                    )
                )
                return
        
        # Manual selection
        print("\nManual selection:")
        h, ex, status = select_header(
            self.available_headers,
            "description",
            "(type number to select, or 'b' to go back)"
        )
        
        if status == "back":
            return "back"

        self.builder.add_field("description", h)
        self.history.append(
            WizardStep(
                undo_fn=lambda: (
                    self.builder.mappings.pop(),
                    self.available_headers.append((h, ex))
                )
            )
        )

    def _step_bank_category(self):
        print("\nStep 4: Select BANK CATEGORY column")
        
        # Try to auto-detect
        match = self.detector.find_best_match("bank_category", self.available_headers)
        
        if match:
            print(f"\n🔍 Auto-detected: '{match.csv_header}' (confidence: {match.confidence:.0%})")
            print(f"   Example value: {match.example_value}")
            
            if yes_no("   Use this column for bank category?"):
                self.builder.add_field("bank_category", match.csv_header)
                self.available_headers.remove((match.csv_header, match.example_value))
                
                self.history.append(
                    WizardStep(
                        undo_fn=lambda h=match.csv_header, e=match.example_value: (
                            self.builder.mappings.pop(),
                            self.available_headers.append((h, e))
                        )
                    )
                )
                return
        
        # Manual selection
        print("\nManual selection:")
        h, ex, status = select_header(
            self.available_headers,
            "bank_category",
            "(type number to select, or 'b' to go back)"
        )
        
        if status == "back":
            return "back"

        self.builder.add_field("bank_category", h)
        self.history.append(
            WizardStep(
                undo_fn=lambda: (
                    self.builder.mappings.pop(),
                    self.available_headers.append((h, ex))
                )
            )
        )

    def _step_unused_fields(self):
        # Add all remaining headers as unused
        if self.available_headers:
            print(f"\nStep 5: Marking {len(self.available_headers)} remaining columns as unused")
        
        self.builder.add_unused_fields(self.available_headers)

        # Clear available headers since they are now consumed
        unused = self.available_headers.copy()
        self.available_headers.clear()

        self.history.append(
            WizardStep(
                undo_fn=lambda: (
                    [self.builder.mappings.pop() for _ in unused],
                    self.available_headers.extend(unused)
                )
            )
        )

    def _step_date_format(self):
        print("\nStep 6: Date format detection")
        print(f"Example value: {self.date_example}")

        # Try auto-detection
        detected_format = self.detector.detect_date_format(self.date_example)
        
        if detected_format:
            print(f"🔍 Auto-detected format: {detected_format}")
            
            if yes_no("   Use this date format?"):
                self.builder.assign_date_format_from_sample(self.date_example)
                return

        # Manual entry
        try:
            fmt = self.builder.assign_date_format_from_sample(self.date_example)
            print(f"Detected format: {fmt}")
        except ValueError:
            sample = input("Paste another date example or 'b' to go back: ")
            if sample.lower() in ("b", "back"):
                return "back"
            self.builder.assign_date_format_from_sample(sample)

    def _step_account_name(self):
        name = input("\nStep 7: Enter account name (or 'b' to go back): ").strip()
        if name.lower() in ("b", "back"):
            return "back"

        self.builder.set_account_name(name)

    def _review(self):
        print("\nStep 8: Review\n")
        print(f"Account: {self.builder.account_name}\n")

        for m in self.builder.mappings:
            if m.field_name != "__unused__":
                sign_str = f" (sign={m.sign})" if m.sign != 1 else ""
                date_str = f" [{m.date_format}]" if m.date_format else ""
                print(f"   {m.field_name:<15} ← {m.csv_header}{sign_str}{date_str}")

        if not yes_no("\nConfirm and finish?"):
            return "back"


# Helper functions
def prompt(text: str) -> str:
    """Get user input with prompt."""
    return input(f"{text.strip()} ").strip()


def yes_no(text: str) -> bool:
    """Ask a yes/no question."""
    while True:
        val = prompt(f"{text} [y/n]").lower()
        if val in ("y", "yes"):
            return True
        if val in ("n", "no"):
            return False
        print("Please enter y or n.")


def score_headers(headers: List[Tuple[str, str]], field_name: str) -> List[Tuple[str, str]]:
    """Score and rank headers by relevance to field_name."""
    _fp = FIELD_PATTERNS.get(field_name)
    keywords = _fp["partial"] if _fp else []

    def score(header):
        h = header[0].lower()
        return sum(1 for k in keywords if k in h)

    return sorted(headers, key=score, reverse=True)


def select_header(available_headers: List[Tuple[str, str]], field_name: str, step_name: str):
    """Interactive header selection with ranking."""
    ranked = score_headers(available_headers, field_name)

    print(f"\n{step_name}\n")

    for idx, (header, example) in enumerate(ranked, start=1):
        marker = "★" if idx <= max(3, len(ranked) // 2) else " "
        print(f"{idx}. {marker} {header:<20} e.g. {example}")

    while True:
        choice = input("> ").strip().lower()

        if choice in ("b", "back"):
            return None, None, "back"

        if choice.isdigit():
            i = int(choice) - 1
            if 0 <= i < len(ranked):
                selected = ranked[i]
                available_headers.remove(selected)
                return selected[0], selected[1], "ok"

        print("Invalid selection.")


class WizardStep:
    """Represents a step in the wizard with undo capability."""
    def __init__(self, undo_fn):
        self.undo_fn = undo_fn