"""In-memory CSV & PDF bank statement parser.

Uses Python standard library for CSV parsing and ``pdfplumber`` for accurate
table and text-line extraction from digital PDF bank statements. Handles common
Indian & international bank statement column headers.
"""

import calendar
import csv
import io
import re
import zlib
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any, Optional

from ai_advisor import categorize_description, normalize_description_key

MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB cap keeps RAM usage tiny
MAX_PREVIEW_ROWS = 300
MAX_PDF_DECOMPRESSED_BYTES = 5 * 1024 * 1024

DATE_ALIASES = {
    "date",
    "txn date",
    "transaction date",
    "value date",
    "trans date",
    "posting date",
    "txndate",
    "tran date",
    "entry date",
}
DESC_ALIASES = {
    "description",
    "narration",
    "particulars",
    "details",
    "remarks",
    "transaction details",
    "transaction remarks",
    "merchant",
    "payee",
    "memo",
    "note",
}
DEBIT_ALIASES = {
    "debit",
    "withdrawal",
    "withdrawal amt",
    "withdrawal amt.",
    "withdrawal amount",
    "debit amount",
    "debit amt",
    "dr",
    "dr amount",
    "outflow",
    "paid out",
    "spent",
}
CREDIT_ALIASES = {
    "credit",
    "deposit",
    "deposit amt",
    "deposit amt.",
    "deposit amount",
    "credit amount",
    "credit amt",
    "cr",
    "cr amount",
    "inflow",
    "paid in",
    "received",
}
AMOUNT_ALIASES = {
    "amount",
    "txn amount",
    "transaction amount",
    "amt",
    "value",
    "amount (inr)",
    "amount (rs)",
    "amount inr",
}
TYPE_ALIASES = {
    "type",
    "dr/cr",
    "cr/dr",
    "drcr",
    "transaction type",
    "txn type",
    "debit/credit",
}

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d/%m/%y",
    "%d-%m-%y",
    "%d %b %Y",
    "%d-%b-%Y",
    "%d %b %y",
    "%d-%b-%y",
    "%d %B %Y",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%d.%m.%Y",
)

_CLEAN_AMOUNT_RE = re.compile(r"(?:rs\.?|inr|₹|\$|€|£|,|\s)+", re.IGNORECASE)
_PDF_DATE_TOKEN = (
    r"\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}"
    r"|\d{1,2}[\s\-][A-Za-z]{3,9}[\s\-]\d{2,4}"
)
_PDF_AMOUNT_TOKEN = r"(?:(?:₹|Rs\.?|INR)\s*)?(?:\(\s*)?[\d,]+\.\d{1,2}(?:\s*\))?(?:\s*(?:DR|CR|Dr|Cr|Dr\.|Cr\.|debit|credit))?"
_PDF_LINE_TX_RE = re.compile(
    rf"^({_PDF_DATE_TOKEN})"
    rf"(?:\s+(?:{_PDF_DATE_TOKEN}))?"  # Optional second Value Date column
    rf"\s+(.+?)\s+"
    rf"(?:₹|Rs\.?|INR)?\s*([\d,]+\.\d{{1,2}}|[\d,]+)\s*(DR|CR|Dr|Cr|Dr\.|Cr\.|debit|credit)?\s*$"
)
_PDF_LINE_WITH_BALANCE_RE = re.compile(
    rf"^({_PDF_DATE_TOKEN})"
    rf"(?:\s+(?:{_PDF_DATE_TOKEN}))?"  # Optional Value Date column
    rf"\s+(.+?)\s+"
    rf"(-?{_PDF_AMOUNT_TOKEN})\s+"
    rf"(-?{_PDF_AMOUNT_TOKEN})\s*$"
)
_PDF_SKIP_LINE_RE = re.compile(
    r"^(?:opening balance|closing balance|brought forward|carried forward|total|page \d+|statement period|account (?:no|number|summary))",
    re.IGNORECASE,
)
_PDF_SKIP_DESC_RE = re.compile(
    r"^(?:opening balance|closing balance|brought forward|carried forward|balance b/f|balance c/f|b/f|c/f|subtotal|grand total)\b",
    re.IGNORECASE,
)
_MULTI_AMOUNT_END_RE = re.compile(
    rf"^(.*?)\s+(-?(?:₹|Rs\.?|INR)?\s*[\d,]+\.\d{{1,2}}\s*(?:DR|CR|Dr|Cr)?)\s+(-?(?:₹|Rs\.?|INR)?\s*[\d,]+\.\d{{1,2}}\s*(?:DR|CR|Dr|Cr)?)$"
)


def _norm_header(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower().rstrip(":"))


def parse_flexible_date(raw: str) -> Optional[str]:
    """Parse common bank statement date formats into ISO YYYY-MM-DD."""
    text = re.sub(r"\s+", " ", str(raw or "").strip())
    if not text:
        return None
    # Strip trailing timestamps if present (e.g. "2026-12-01 10:22:00").
    text_date_part = text.split("T")[0].split(" ")[0] if any(c in text for c in ("-", "/", ".")) and ":" in text else text
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text_date_part, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_amount_value(raw: str) -> tuple[Optional[float], Optional[str]]:
    """Parse a currency amount string into ``(positive_amount, inferred_type)``.

    Handles commas, ``₹``/``INR``/``Rs.``, parentheses for debits, leading
    ``+``/``-``, and trailing ``Dr``/``Cr`` markers.
    """
    text = str(raw or "").strip()
    if not text or text in {"-", "--", "—", "NA", "N/A", "null"}:
        return None, None

    inferred_type: Optional[str] = None
    lower = text.lower()

    if lower.endswith("dr") or re.search(r"\bdr\b", lower):
        inferred_type = "expense"
        text = re.sub(r"\bdr\.?\b", "", text, flags=re.IGNORECASE).strip()
    elif lower.endswith("cr") or re.search(r"\bcr\b", lower):
        inferred_type = "income"
        text = re.sub(r"\bcr\.?\b", "", text, flags=re.IGNORECASE).strip()

    if text.startswith("(") and text.endswith(")"):
        inferred_type = "expense"
        text = text[1:-1].strip()

    cleaned = _CLEAN_AMOUNT_RE.sub("", text)
    if cleaned.startswith("-"):
        inferred_type = "expense"
        cleaned = cleaned[1:]
    elif cleaned.startswith("+"):
        inferred_type = "income"
        cleaned = cleaned[1:]

    if not cleaned:
        return None, None

    try:
        val = round(abs(float(cleaned)), 2)
    except ValueError:
        return None, None

    if val <= 0:
        return None, None
    return val, inferred_type


def _decode_bytes(raw_bytes: bytes) -> str:
    """Decode uploaded CSV bytes safely with BOM and Latin-1 fallback."""
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _detect_columns(header_row: list[str]) -> Optional[dict[str, int]]:
    """Map semantic bank columns from a candidate header row."""
    mapping: dict[str, int] = {}
    for idx, cell in enumerate(header_row):
        norm = _norm_header(cell)
        if not norm:
            continue
        if "date" not in mapping and (norm in DATE_ALIASES or norm.endswith("date")):
            mapping["date"] = idx
        elif "description" not in mapping and (
            norm in DESC_ALIASES or any(a in norm for a in ("narration", "description", "particular", "remark"))
        ):
            mapping["description"] = idx
        elif "debit" not in mapping and (
            norm in DEBIT_ALIASES or "withdrawal" in norm or "debit" in norm
        ):
            mapping["debit"] = idx
        elif "credit" not in mapping and (
            norm in CREDIT_ALIASES or "deposit" in norm or "credit" in norm
        ):
            mapping["credit"] = idx
        elif "type" not in mapping and norm in TYPE_ALIASES:
            mapping["type"] = idx
        elif "amount" not in mapping and (
            norm in AMOUNT_ALIASES or "amount" in norm or norm == "amt"
        ):
            mapping["amount"] = idx

    has_money = "amount" in mapping or "debit" in mapping or "credit" in mapping
    if "date" in mapping and has_money:
        return mapping
    return None


def _build_dedup_key(tx_date: str, amount: float, description: str) -> tuple[str, float, str]:
    return (tx_date, round(float(amount), 2), normalize_description_key(description))


def _clean_cell_text(value: Any) -> str:
    """Normalize whitespace and line breaks inside CSV/PDF table cells."""
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()


def _parse_row_with_col_map(
    row: list[str], col_map: dict[str, int]
) -> Optional[dict[str, Any]]:
    """Convert a single table row into a normalized transaction dict using ``col_map``."""
    def _cell(name: str) -> str:
        idx = col_map.get(name)
        if idx is None or idx >= len(row):
            return ""
        return _clean_cell_text(row[idx])

    raw_date = _cell("date")
    if not raw_date:
        return None
    tx_date = parse_flexible_date(raw_date)
    if not tx_date:
        return None

    description = _cell("description") or "Bank Transaction"
    tx_type: Optional[str] = None
    amount: Optional[float] = None

    debit_val, debit_inferred = (
        parse_amount_value(_cell("debit")) if "debit" in col_map else (None, None)
    )
    credit_val, credit_inferred = (
        parse_amount_value(_cell("credit")) if "credit" in col_map else (None, None)
    )

    if debit_val and not credit_val:
        amount, tx_type = debit_val, debit_inferred or "expense"
    elif credit_val and not debit_val:
        amount, tx_type = credit_val, credit_inferred or "income"
    elif "amount" in col_map:
        amount, inferred = parse_amount_value(_cell("amount"))
        raw_type = _cell("type").lower().rstrip(".")
        if raw_type in {"cr", "credit", "income", "deposit", "c"}:
            tx_type = "income"
        elif raw_type in {"dr", "debit", "expense", "withdrawal", "d"}:
            tx_type = "expense"
        else:
            tx_type = inferred or "expense"
    elif debit_val and credit_val:
        # Rare case where both columns hold numbers; pick debit as outflow.
        amount, tx_type = debit_val, "expense"

    if not amount or amount <= 0:
        return None

    return {
        "date": tx_date,
        "description": description,
        "amount": amount,
        "type": tx_type or "expense",
    }


def _find_header_in_rows(
    rows: list[list[str]], max_scan: int = 25
) -> tuple[Optional[int], Optional[dict[str, int]]]:
    """Find the first header row matching known bank statement column aliases."""
    for idx, row in enumerate(rows[:max_scan]):
        detected = _detect_columns(row)
        if detected:
            return idx, detected
    return None, None


def _finalize_parsed_rows(
    raw_rows: list[dict[str, Any]],
    existing_keys: set[tuple[str, float, str]],
    custom_rules: Optional[Iterable[Mapping[str, Any]]] = None,
) -> tuple[list[dict[str, Any]], int]:
    """Auto-categorize parsed rows and mark DB/intra-file duplicates."""
    seen_in_file: set[tuple[str, float, str]] = set()
    preview: list[dict[str, Any]] = []
    duplicate_count = 0

    for item in raw_rows[:MAX_PREVIEW_ROWS]:
        tx_date = item["date"]
        amount = round(float(item["amount"]), 2)
        description = str(item["description"]).strip()[:200]
        tx_type = item["type"]

        category, rule_match = categorize_description(
            description, tx_type=tx_type, custom_rules=custom_rules
        )
        dedup_key = _build_dedup_key(tx_date, amount, description)
        dup_reason = ""
        if dedup_key in existing_keys:
            dup_reason = "Already exists"
        elif dedup_key in seen_in_file:
            dup_reason = "Duplicate in file"
        seen_in_file.add(dedup_key)

        is_duplicate = bool(dup_reason)
        if is_duplicate:
            duplicate_count += 1

        preview.append(
            {
                "date": tx_date,
                "description": description,
                "amount": amount,
                "type": tx_type,
                "category": category,
                "rule_match": rule_match or "Default (Other)",
                "is_duplicate": is_duplicate,
                "dup_reason": dup_reason,
            }
        )

    return preview, duplicate_count


def parse_csv_statement(
    raw_bytes: bytes,
    existing_keys: set[tuple[str, float, str]],
    custom_rules: Optional[Iterable[Mapping[str, Any]]] = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], Optional[str]]:
    """Parse an in-memory CSV bank statement.

    Returns ``(preview_rows, stats, error_message)``.
    """
    if not raw_bytes:
        return [], {}, "Uploaded CSV file is empty."
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        return [], {}, "File is too large. Please keep uploads under 2 MB."

    text = _decode_bytes(raw_bytes)
    sample = text[:4096]
    delimiter = ","
    try:
        sniffed = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = sniffed.delimiter
    except csv.Error:
        pass

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = [[cell.strip() for cell in row] for row in reader if any(c.strip() for c in row)]
    if not all_rows:
        return [], {}, "No rows found in CSV file."

    # Find header row within first 25 lines (skips bank metadata banners).
    header_idx, col_map = _find_header_in_rows(all_rows, max_scan=25)

    if header_idx is None or col_map is None:
        return (
            [],
            {},
            "Could not detect required columns. Include Date/Txn Date, Description/Narration, and Debit/Credit or Amount.",
        )

    parsed: list[dict[str, Any]] = []
    skipped_invalid = 0

    for row in all_rows[header_idx + 1 :]:
        item = _parse_row_with_col_map(row, col_map)
        if item is None:
            skipped_invalid += 1
            continue
        parsed.append(item)

    if not parsed:
        return [], {}, "No valid transaction rows could be parsed from the CSV."

    preview, dup_count = _finalize_parsed_rows(parsed, existing_keys, custom_rules)
    stats = {
        "source": "CSV",
        "total_parsed": len(preview),
        "new_count": len(preview) - dup_count,
        "duplicate_count": dup_count,
        "skipped_invalid": skipped_invalid,
        "truncated": len(parsed) > MAX_PREVIEW_ROWS,
        "detected_columns": list(col_map.keys()),
    }
    return preview, stats, None


def _extract_pdf_with_pdfplumber(
    raw_bytes: bytes,
) -> tuple[list[dict[str, Any]], list[str], str, int, Optional[str]]:
    """Extract tables first, then transaction text lines, using ``pdfplumber``.

    Returns ``(parsed_rows, detected_columns, source_label, skipped_invalid, error)``.
    Raises ``ImportError`` when ``pdfplumber`` is not installed so the caller can
    gracefully fall back to lightweight extraction.
    """
    import pdfplumber  # type: ignore[import-not-found]

    table_parsed: list[dict[str, Any]] = []
    table_skipped = 0
    detected_columns: list[str] = []
    active_col_map: Optional[dict[str, int]] = None
    page_texts: list[str] = []

    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            pages = pdf.pages[:30]
            for page in pages:
                # 1. Extract structured tables on each page.
                tables = page.extract_tables() or []
                for table in tables:
                    cleaned_rows = [
                        [_clean_cell_text(cell) for cell in row]
                        for row in table
                        if row and any(_clean_cell_text(cell) for cell in row)
                    ]
                    if not cleaned_rows:
                        continue

                    header_idx, col_map = _find_header_in_rows(cleaned_rows, max_scan=10)
                    if header_idx is not None and col_map is not None:
                        active_col_map = col_map
                        if not detected_columns:
                            detected_columns = list(col_map.keys())
                        data_rows = cleaned_rows[header_idx + 1 :]
                    elif active_col_map is not None:
                        # Multi-page continuation table without repeated header.
                        data_rows = cleaned_rows
                    else:
                        continue

                    for row in data_rows:
                        item = _parse_row_with_col_map(row, active_col_map)
                        if item is None:
                            table_skipped += 1
                            continue
                        table_parsed.append(item)

                # Keep page text ready if table extraction produces no rows.
                if not table_parsed:
                    page_text = page.extract_text() or ""
                    if page_text.strip():
                        page_texts.append(page_text)

            if table_parsed:
                return table_parsed, detected_columns, "PDF (table extraction)", table_skipped, None

            # 2. Fallback to text-based table extraction for borderless bank statements.
            text_table_parsed: list[dict[str, Any]] = []
            text_table_skipped = 0
            text_cols: list[str] = []
            active_text_map: Optional[dict[str, int]] = None
            text_table_settings = {
                "vertical_strategy": "text",
                "horizontal_strategy": "text",
                "intersection_tolerance": 5,
            }
            for page in pages:
                tables = page.extract_tables(table_settings=text_table_settings) or []
                for table in tables:
                    cleaned_rows = [
                        [_clean_cell_text(cell) for cell in row]
                        for row in table
                        if row and any(_clean_cell_text(cell) for cell in row)
                    ]
                    if not cleaned_rows:
                        continue
                    header_idx, col_map = _find_header_in_rows(cleaned_rows, max_scan=15)
                    if header_idx is not None and col_map is not None:
                        active_text_map = col_map
                        if not text_cols:
                            text_cols = list(col_map.keys())
                        data_rows = cleaned_rows[header_idx + 1 :]
                    elif active_text_map is not None:
                        data_rows = cleaned_rows
                    else:
                        continue

                    for row in data_rows:
                        item = _parse_row_with_col_map(row, active_text_map)
                        if item is None:
                            text_table_skipped += 1
                            continue
                        text_table_parsed.append(item)

            if text_table_parsed:
                return (
                    text_table_parsed,
                    text_cols,
                    "PDF (text table extraction)",
                    text_table_skipped,
                    None,
                )
    except Exception as exc:
        err_text = str(exc).lower()
        if "password" in err_text or "encrypt" in err_text:
            return (
                [],
                [],
                "",
                0,
                "This PDF appears to be password-protected. Please unlock it or export it as CSV.",
            )
        return (
            [],
            [],
            "",
            0,
            "Could not read this PDF file. Please verify it is a valid, uncorrupted bank statement PDF.",
        )

    # 3. Fallback to regex line-by-line parsing from extracted page text.
    combined_text = "\n".join(page_texts)
    if not combined_text.strip():
        return (
            [],
            [],
            "",
            0,
            "No selectable text could be extracted from this PDF (it may be scanned or image-only). Please export your statement as CSV or upload a digital text PDF.",
        )

    line_parsed, line_cols = _parse_pdf_text_lines(combined_text)
    if not line_parsed:
        return (
            [],
            [],
            "",
            0,
            "Text was found in the PDF, but no transaction rows matched standard Date + Description + Amount/Debit/Credit patterns. Please check the statement format or upload a CSV file.",
        )
    return line_parsed, line_cols, "PDF (text lines)", 0, None


def _infer_tx_type_from_description(description: str) -> str:
    """Infer income vs expense from common narration cues when DR/CR is absent."""
    lower = description.lower()
    income_cues = (
        "salary",
        "payroll",
        "neft cr",
        "credit",
        "deposit",
        "refund",
        "cashback",
        "interest",
        "dividend",
        "received",
        "bonus",
        "stipend",
        "allowance",
        "scholarship",
        "freelance",
        "cr/",
    )
    if any(cue in lower for cue in income_cues):
        return "income"
    return "expense"


def _parse_pdf_text_lines(extracted: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse transaction rows from raw PDF text lines.

    Handles single-amount lines (``Date Desc Amount [Dr/Cr]``),
    two-column lines with running balance (``Date Desc Amount [Dr/Cr] Balance``),
    and simple debit/credit keyword inference.
    """
    parsed: list[dict[str, Any]] = []
    saw_balance_pattern = False

    for raw_line in extracted.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if len(line) < 10 or _PDF_SKIP_LINE_RE.match(line):
            continue

        # Prefer matching "<date> <desc> <txn_amount> <running_balance>" first
        # so the running balance is not mistaken for the transaction amount.
        mb = _PDF_LINE_WITH_BALANCE_RE.match(line)
        if mb:
            tx_date = parse_flexible_date(mb.group(1))
            if tx_date:
                desc = mb.group(2).strip(" -|")
                if _PDF_SKIP_DESC_RE.match(desc):
                    continue
                amt_raw = mb.group(3).strip()
                bal_raw = mb.group(4).strip()
                # Handle lines with separate Debit, Credit, and Balance columns.
                amount: Optional[float] = None
                inferred: Optional[str] = None
                m_extra = _MULTI_AMOUNT_END_RE.match(desc + " " + amt_raw)
                if m_extra and "." in amt_raw and "." in bal_raw:
                    debit_val, debit_inf = parse_amount_value(m_extra.group(2).strip())
                    credit_val, credit_inf = parse_amount_value(m_extra.group(3).strip())
                    if debit_val and not credit_val:
                        desc = m_extra.group(1).strip(" -|")
                        amount = debit_val
                        inferred = debit_inf or "expense"
                    elif credit_val and not debit_val:
                        desc = m_extra.group(1).strip(" -|")
                        amount = credit_val
                        inferred = credit_inf or "income"
                    else:
                        desc = m_extra.group(1).strip(" -|")
                        amount = debit_val or credit_val
                        inferred = debit_inf or credit_inf
                else:
                    amount, inferred = parse_amount_value(amt_raw)
                if amount:
                    saw_balance_pattern = True
                    tx_type = inferred or _infer_tx_type_from_description(desc)
                    parsed.append(
                        {
                            "date": tx_date,
                            "description": desc or "PDF Statement Entry",
                            "amount": amount,
                            "type": tx_type,
                        }
                    )
                    continue

        m = _PDF_LINE_TX_RE.search(line)
        if not m:
            continue
        tx_date = parse_flexible_date(m.group(1))
        if not tx_date:
            continue
        desc = m.group(2).strip(" -|")
        if _PDF_SKIP_DESC_RE.match(desc):
            continue
        amount, inferred = parse_amount_value(m.group(3))
        if not amount:
            continue
        flag = (m.group(4) or "").lower().rstrip(".")
        if flag in {"cr", "credit"}:
            tx_type = "income"
        elif flag in {"dr", "debit"}:
            tx_type = "expense"
        else:
            tx_type = inferred or _infer_tx_type_from_description(desc)
        parsed.append(
            {
                "date": tx_date,
                "description": desc or "PDF Statement Entry",
                "amount": amount,
                "type": tx_type,
            }
        )

    detected = ["date", "description", "debit/credit", "balance"] if saw_balance_pattern else ["date", "description", "amount"]
    return parsed, detected


def _extract_pdf_text_lightweight(raw_bytes: bytes) -> str:
    """Attempt lightweight text extraction without heavy dependencies.

    Uses ``pypdf`` if optionally installed; otherwise performs a bounded
    pure-Python FlateDecode + Tj/TJ stream extraction suitable for simple
    digital bank statement PDFs.
    """
    try:
        import pypdf  # type: ignore[import-not-found]

        reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
        chunks = []
        for page in reader.pages[:20]:
            chunks.append(page.extract_text() or "")
        return "\n".join(chunks)
    except ImportError:
        pass
    except Exception:
        return ""

    # Pure-stdlib bounded fallback for uncompressed & FlateDecode text streams.
    text_parts: list[str] = []
    total_inflated = 0
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, re.DOTALL):
        stream_data = match.group(1)
        decoded = stream_data
        if b"BT" not in stream_data and len(stream_data) > 8:
            try:
                decomp = zlib.decompressobj()
                decoded = decomp.decompress(stream_data, MAX_PDF_DECOMPRESSED_BYTES - total_inflated)
                total_inflated += len(decoded)
            except zlib.error:
                decoded = stream_data
        if total_inflated >= MAX_PDF_DECOMPRESSED_BYTES:
            break

        try:
            content = decoded.decode("latin-1", errors="ignore")
        except Exception:
            continue

        if "Tj" not in content and "TJ" not in content:
            continue

        # Extract literal strings inside parentheses in text operators.
        line_buf: list[str] = []
        for token in re.findall(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj|\[(.*?)\]\s*TJ|T\*|Td|TD", content, re.DOTALL):
            if isinstance(token, tuple):
                single, array_part = token
                if single:
                    line_buf.append(single.replace(r"\(", "(").replace(r"\)", ")"))
                elif array_part:
                    inner = re.findall(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)", array_part)
                    line_buf.append(" ".join(s.replace(r"\(", "(").replace(r"\)", ")") for s in inner))
                else:
                    if line_buf:
                        text_parts.append(" ".join(line_buf))
                        line_buf = []
        if line_buf:
            text_parts.append(" ".join(line_buf))

    return "\n".join(text_parts)


def parse_pdf_statement(
    raw_bytes: bytes,
    existing_keys: set[tuple[str, float, str]],
    custom_rules: Optional[Iterable[Mapping[str, Any]]] = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], Optional[str]]:
    """Parse an in-memory PDF bank statement using ``pdfplumber``.

    Extracts structured tables first (Date, Description/Narration, Debit, Credit,
    or Amount) across all pages, then falls back to text-table and transaction
    line parsing. If ``pdfplumber`` is unavailable, uses a lightweight fallback.
    """
    if not raw_bytes:
        return [], {}, "Uploaded PDF file is empty."
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        return [], {}, "PDF file is too large. Please keep uploads under 2 MB."
    if b"%PDF" not in raw_bytes[:1024]:
        return [], {}, "Invalid PDF file header."

    try:
        parsed, detected_cols, source_label, skipped_invalid, err = _extract_pdf_with_pdfplumber(
            raw_bytes
        )
        if err:
            return [], {}, err
    except ImportError:
        extracted = _extract_pdf_text_lightweight(raw_bytes)
        if not extracted.strip():
            return (
                [],
                {},
                "PDF parsing requires pdfplumber (not currently installed). Please install requirements.txt or upload a CSV bank statement.",
            )
        parsed, detected_cols = _parse_pdf_text_lines(extracted)
        if not parsed:
            return (
                [],
                {},
                "Text was found in the PDF, but no transaction rows matched standard date + amount patterns. Install pdfplumber for full PDF table extraction or upload a CSV statement.",
            )
        source_label = "PDF (lightweight text fallback)"
        skipped_invalid = 0

    preview, dup_count = _finalize_parsed_rows(parsed, existing_keys, custom_rules)
    stats = {
        "source": source_label,
        "total_parsed": len(preview),
        "new_count": len(preview) - dup_count,
        "duplicate_count": dup_count,
        "skipped_invalid": skipped_invalid,
        "truncated": len(parsed) > MAX_PREVIEW_ROWS,
        "detected_columns": detected_cols,
    }
    return preview, stats, None


def generate_sample_csv(reference_date: Optional[date] = None) -> str:
    """Generate a realistic 1-month Indian bank statement CSV denominated in ₹."""
    ref = reference_date or date.today()
    days_in_month = calendar.monthrange(ref.year, ref.month)[1]

    def _d(day: int) -> str:
        safe_day = min(day, ref.day, days_in_month) if ref.month == date.today().month and ref.year == date.today().year else min(day, days_in_month)
        return date(ref.year, ref.month, max(1, safe_day)).strftime("%Y-%m-%d")

    rows = [
        ("Txn Date", "Narration", "Withdrawal Amt", "Deposit Amt"),
        (_d(1), "NEFT SAL - Infosys Payroll", "", "65000.00"),
        (_d(2), "UPI/HOUSE RENT/Flat 302 Lease", "16000.00", ""),
        (_d(3), "UPI/SWIGGY/Lunch Combo", "420.00", ""),
        (_d(4), "BESCOM Electricity Bill", "1740.00", ""),
        (_d(5), "Airtel Xstream Fiber Broadband", "999.00", ""),
        (_d(6), "Netflix India Monthly", "649.00", ""),
        (_d(7), "Spotify India Premium", "119.00", ""),
        (_d(8), "Blinkit Groceries", "2180.00", ""),
        (_d(9), "Uber Auto Office Commute", "310.00", ""),
        (_d(10), "UPI/ZOMATO/Dinner Order", "680.00", ""),
        (_d(11), "HPCL Petrol Refill", "1200.00", ""),
        (_d(12), "Amazon India Home Essentials", "1650.00", ""),
        (_d(13), "UPI/SWIGGY/Evening Snacks", "355.00", ""),
        (_d(14), "Apollo Pharmacy Medicines", "540.00", ""),
        (_d(15), "Coursera Data Analytics Course", "1999.00", ""),
        (_d(16), "UPI/FREELANCE/Dashboard Audit", "", "8500.00"),
        (_d(17), "Myntra Apparel Order", "2790.00", ""),
        (_d(18), "BookMyShow Weekend Movie", "720.00", ""),
        (_d(19), "Starbucks Coffee", "390.00", ""),
        (_d(20), "Metro Card Recharge", "500.00", ""),
    ]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerows(rows)
    return buf.getvalue()
