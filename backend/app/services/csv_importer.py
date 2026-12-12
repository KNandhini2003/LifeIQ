"""Pandas-based importer for optional bank CSV statements."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import io

import pandas as pd

from app.schemas.ingestion import NormalizedTransaction
from app.services.categorizer import classify_merchant
from app.services.sms_parser import UPI_REF_PATTERN

DATE_COLUMNS = ("date", "txn_date", "transaction date", "value date", "txn time")
DESC_COLUMNS = ("description", "narration", "particulars", "remarks", "merchant")
DEBIT_COLUMNS = ("debit", "withdrawal", "withdrawal amt", "dr")
CREDIT_COLUMNS = ("credit", "deposit", "deposit amt", "cr")
AMOUNT_COLUMNS = ("amount", "txn_amount")
TYPE_COLUMNS = ("type", "txn_type", "dr/cr")
BALANCE_COLUMNS = ("balance", "closing balance", "available balance")


def _find_col(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    lower_map = {c.strip().lower(): c for c in columns}
    for cand in candidates:
        if cand in lower_map:
            return lower_map[cand]
    return None


def _to_decimal(val: object) -> Decimal | None:
    if val is None or pd.isna(val):
        return None
    cleaned = str(val).replace(",", "").replace("₹", "").replace("Rs.", "").strip()
    if not cleaned or cleaned in {"-", "--", "nan"}:
        return None
    try:
        dec = Decimal(cleaned)
        return abs(dec) if dec != 0 else None
    except InvalidOperation:
        return None


def parse_bank_csv(csv_bytes: bytes, bank_name: str | None = None) -> list[NormalizedTransaction]:
    """Parse common Indian bank CSV layouts into NormalizedTransaction records."""
    df = pd.read_csv(io.BytesIO(csv_bytes))
    cols = list(df.columns)

    date_col = _find_col(cols, DATE_COLUMNS)
    desc_col = _find_col(cols, DESC_COLUMNS)
    debit_col = _find_col(cols, DEBIT_COLUMNS)
    credit_col = _find_col(cols, CREDIT_COLUMNS)
    amount_col = _find_col(cols, AMOUNT_COLUMNS)
    type_col = _find_col(cols, TYPE_COLUMNS)
    balance_col = _find_col(cols, BALANCE_COLUMNS)

    if not date_col or not desc_col:
        raise ValueError("CSV must contain Date and Description/Narration columns.")

    results: list[NormalizedTransaction] = []
    for _, row in df.iterrows():
        raw_desc = str(row[desc_col]).strip()
        if not raw_desc or raw_desc.lower() == "nan":
            continue

        debit_amt = _to_decimal(row[debit_col]) if debit_col else None
        credit_amt = _to_decimal(row[credit_col]) if credit_col else None

        if debit_amt is not None:
            amount, txn_type = debit_amt, "DEBIT"
        elif credit_amt is not None:
            amount, txn_type = credit_amt, "CREDIT"
        elif amount_col:
            amount = _to_decimal(row[amount_col])
            if amount is None:
                continue
            raw_type = str(row[type_col]).upper() if type_col and not pd.isna(row[type_col]) else "DEBIT"
            txn_type = "CREDIT" if "CR" in raw_type else "DEBIT"
        else:
            continue

        parsed_dt = pd.to_datetime(row[date_col], dayfirst=True, errors="coerce")
        if pd.isna(parsed_dt):
            continue
        txn_time = parsed_dt.to_pydatetime()
        if txn_time.tzinfo is None:
            txn_time = txn_time.replace(tzinfo=timezone.utc)

        merchant_clean, category, platform = classify_merchant(raw_desc, fallback_name=raw_desc[:60])
        upi_ref = UPI_REF_PATTERN.search(raw_desc)
        channel = "UPI" if "upi" in raw_desc.lower() or upi_ref else "BANK"

        results.append(
            NormalizedTransaction(
                amount=amount,
                txn_type=txn_type,  # type: ignore[arg-type]
                merchant_raw=raw_desc,
                merchant_clean=merchant_clean,
                category=category,
                payment_channel=channel,
                bank_name=bank_name,
                upi_ref_id=upi_ref.group(1) if upi_ref else None,
                balance_after=_to_decimal(row[balance_col]) if balance_col else None,
                platform=platform,
                order_status="DELIVERED" if platform and txn_type == "DEBIT" else None,
                source="BANK_CSV",
                txn_time=txn_time,
            )
        )

    return results
