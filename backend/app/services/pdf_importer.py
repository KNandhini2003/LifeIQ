"""Google Pay & Bank statement PDF storage, raw block extraction, and staging parser."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
from pathlib import Path
import re

import pdfplumber

from app.schemas.ingestion import NormalizedTransaction
from app.services.categorizer import classify_merchant
from app.services.sms_parser import ACCOUNT_LAST4_PATTERN, AMOUNT_PATTERN, UPI_REF_PATTERN

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads" / "pdfs"
IST = timezone(timedelta(hours=5, minutes=30))

# Matches GPay dates like "02Jun, 2026" or "11 Dec 2026, 09:14 PM" and standard bank dates.
DATE_START_PATTERN = re.compile(
    r"^(\d{1,2}\s*[A-Za-z]{3,9},?\s+\d{4}(?:,\s*\d{1,2}:\d{2}(?:\s*[AP]M)?)?|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
TIME_PATTERN = re.compile(r"\b(\d{1,2}:\d{2}\s*[AP]M)\b", re.IGNORECASE)
GPAY_REF_PATTERN = re.compile(
    r"(?:upi\s*transaction\s*id|transaction\s*id|upi\s*ref(?:\s*no\.?)?|utr|ref)\s*[:#-]?\s*([A-Za-z0-9]{8,24})",
    re.IGNORECASE,
)
GPAY_MERCHANT_PATTERN = re.compile(
    r"(?:paid\s+to|sent\s+to|received\s+from|refund\s+from|money\s+received\s+from)\s*([^\n₹]+)",
    re.IGNORECASE,
)
PAID_BY_BANK_PATTERN = re.compile(
    r"(?:paid\s+by|received\s+in|credited\s+to)\s*([A-Za-z ]+?)\s+(\d{4})\b",
    re.IGNORECASE,
)
BANK_NAME_PATTERN = re.compile(
    r"(HDFC|SBI|ICICI|AXIS|KOTAK|CANARA|IOB|Indian Overseas Bank|Indian Bank|PNB|Union Bank|IDFC|Federal|BOB)",
    re.IGNORECASE,
)
PLAIN_AMOUNT_END_PATTERN = re.compile(r"([+-]?\s*(?:₹|rs\.?|inr)?\s*[\d,]+\.\d{2})\s*$", re.IGNORECASE)
IGNORE_LINE_PREFIXES = (
    "note: this statement",
    "received. any payments",
    "transaction statement",
    "date &time",
    "date & time",
)


def save_uploaded_pdf(pdf_bytes: bytes, original_filename: str) -> tuple[Path, str]:
    """Persist an uploaded PDF safely on disk and return (path, sha256)."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    file_hash = hashlib.sha256(pdf_bytes).hexdigest()
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(original_filename).name)[:80] or "statement.pdf"
    dest_path = UPLOAD_DIR / f"{file_hash[:12]}_{safe_name}"
    if not dest_path.exists():
        dest_path.write_bytes(pdf_bytes)
    return dest_path, file_hash


def _extract_stream_ordered_page_text(page: pdfplumber.page.Page) -> str:
    """Reconstruct lines using PDF stream char order grouped by Y-coordinate.

    Google Pay PDFs often emit words with overlapping X coordinates, which causes
    standard x-sorted extract_text() to interleave characters across words.
    """
    lines_by_y: dict[float, list[dict]] = {}
    for ch in page.chars:
        lines_by_y.setdefault(round(float(ch["top"]), 1), []).append(ch)

    out_lines: list[str] = []
    for y in sorted(lines_by_y):
        chars = lines_by_y[y]
        buf: list[str] = []
        for idx, ch in enumerate(chars):
            if idx > 0:
                prev = chars[idx - 1]
                # Insert space when PDF jumps to a new word column or backtracks X.
                if float(ch["x0"]) < float(prev["x0"]) or (float(ch["x0"]) - float(prev["x0"])) > 13.5:
                    buf.append(" ")
            buf.append(ch["text"])
        text = " ".join("".join(buf).split())
        if text:
            out_lines.append(text)
    return "\n".join(out_lines)


def _has_overlapping_stream_chars(page: pdfplumber.page.Page) -> bool:
    """Detect whether a page emits backtracking/overlapping X coordinates on a line."""
    last_x_by_y: dict[float, float] = {}
    for ch in page.chars[:120]:
        y = round(float(ch["top"]), 1)
        x0 = float(ch["x0"])
        if y in last_x_by_y and x0 < last_x_by_y[y] - 1.0:
            return True
        last_x_by_y[y] = x0
    return False


def extract_pdf_pages_text(pdf_bytes: bytes, passwords: list[str | None]) -> tuple[list[str], int]:
    """Open a PDF (trying optional passwords) and return list of page texts and page count."""
    tried = []
    for pwd in [*passwords, "", None]:
        if pwd in tried:
            continue
        tried.append(pwd)
        try:
            with pdfplumber.open(io.BytesIO(pdf_bytes), password=pwd) as pdf:
                pages: list[str] = []
                for page in pdf.pages:
                    if _has_overlapping_stream_chars(page):
                        pages.append(_extract_stream_ordered_page_text(page))
                    else:
                        pages.append(page.extract_text() or "")
                return pages, len(pdf.pages)
        except Exception:
            continue
    raise ValueError("Unable to open PDF. If it is password-protected, provide the PDF password.")


def split_raw_pdf_blocks(pages_text: list[str]) -> list[dict[str, object]]:
    """Split PDF text pages into raw date-anchored transaction blocks for Raw-First loading."""
    blocks: list[dict[str, object]] = []
    for page_idx, page_text in enumerate(pages_text, start=1):
        current_lines: list[str] = []
        for raw_line in page_text.splitlines():
            line = " ".join(raw_line.split())
            if not line:
                continue
            lowered = line.lower()
            if lowered.startswith(IGNORE_LINE_PREFIXES) or re.fullmatch(r"page\s+\d+(?:\s+of\s+\d+)?", lowered):
                continue

            date_match = DATE_START_PATTERN.match(line)
            if date_match:
                remainder = line[date_match.end():].lstrip()
                # Skip GPay period summary line like "01June 2026 -30November 2026 ₹1,03,831 ₹12,965.01"
                if remainder.startswith("-"):
                    continue
                if current_lines:
                    blocks.append({"page": page_idx, "raw_text": "\n".join(current_lines)})
                current_lines = [line]
            elif current_lines:
                current_lines.append(line)

        if current_lines:
            blocks.append({"page": page_idx, "raw_text": "\n".join(current_lines)})

    return blocks


def _parse_flexible_date(date_str: str, time_str: str | None = None) -> datetime | None:
    # Normalize "02Jun, 2026" -> "02 Jun 2026"
    normalized = re.sub(r"^(\d{1,2})([A-Za-z])", r"\1 \2", date_str.strip())
    cleaned = " ".join(normalized.replace(",", " ").split())
    if time_str and not TIME_PATTERN.search(cleaned):
        cleaned = f"{cleaned} {time_str.strip()}"

    formats = (
        "%d %b %Y %I:%M %p",
        "%d %B %Y %I:%M %p",
        "%d %b %Y %I:%M%p",
        "%d %b %Y %H:%M",
        "%d %b %Y",
        "%d %B %Y",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%Y-%m-%d",
    )
    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=IST).astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def parse_pdf_raw_block(raw_text: str, source_type: str = "GPAY_PDF") -> NormalizedTransaction | None:
    """Parse a raw PDF transaction block (Google Pay or generic bank statement) into NormalizedTransaction."""
    date_match = DATE_START_PATTERN.match(raw_text.strip())
    if not date_match:
        return None

    time_match = TIME_PATTERN.search(raw_text)
    txn_time = _parse_flexible_date(date_match.group(1), time_match.group(1) if time_match else None)
    if txn_time is None:
        return None

    amount_match = AMOUNT_PATTERN.search(raw_text) or PLAIN_AMOUNT_END_PATTERN.search(raw_text)
    if not amount_match:
        return None

    raw_amt = re.sub(r"[^\d.]", "", amount_match.group(1))
    try:
        amount = Decimal(raw_amt)
    except InvalidOperation:
        return None
    if amount <= 0:
        return None

    lowered = raw_text.lower()
    is_credit = any(k in lowered for k in ("received from", "refund", "credited", "cashback", "deposit", "+₹", "+rs"))
    txn_type = "CREDIT" if is_credit else "DEBIT"

    merchant_match = GPAY_MERCHANT_PATTERN.search(raw_text)
    if merchant_match:
        merchant_raw = merchant_match.group(1).strip()
    else:
        remainder = raw_text[date_match.end():].strip()
        merchant_raw = " ".join(remainder.splitlines())[:120]

    merchant_clean, category, platform = classify_merchant(
        f"{merchant_raw} {raw_text}", fallback_name=merchant_raw[:60] or "Google Pay Transfer"
    )

    ref_match = GPAY_REF_PATTERN.search(raw_text) or UPI_REF_PATTERN.search(raw_text)
    paid_by_match = PAID_BY_BANK_PATTERN.search(raw_text)
    last4_match = paid_by_match or ACCOUNT_LAST4_PATTERN.search(raw_text) or re.search(r"\*{2,4}(\d{4})", raw_text)
    bank_match = BANK_NAME_PATTERN.search(raw_text)
    bank_name = bank_match.group(1).title() if bank_match else (paid_by_match.group(1).strip().title() if paid_by_match else None)

    return NormalizedTransaction(
        amount=amount,
        txn_type=txn_type,  # type: ignore[arg-type]
        merchant_raw=merchant_raw[:255] if merchant_raw else None,
        merchant_clean=merchant_clean,
        category=category,
        payment_channel="UPI" if (source_type == "GPAY_PDF" or "upi" in lowered or ref_match) else "BANK",
        upi_app="GPay" if source_type == "GPAY_PDF" else None,
        bank_name=bank_name,
        account_last4=last4_match.group(2 if paid_by_match else 1) if last4_match else None,
        upi_ref_id=ref_match.group(1) if ref_match else None,
        platform=platform,
        order_status="DELIVERED" if platform and txn_type == "DEBIT" else None,
        source=source_type,
        txn_time=txn_time,
    )
