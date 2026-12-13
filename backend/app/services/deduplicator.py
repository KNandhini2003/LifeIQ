"""Deterministic and fuzzy deduplication for transactions across SMS, Notifications, Gmail, and CSV."""

from datetime import datetime, timedelta, timezone
import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tables import RawIngestionLog, Transaction
from app.schemas.ingestion import NormalizedTransaction


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_payload_hash(source_type: str, payload: dict) -> str:
    """Compute a deterministic SHA-256 hash to prevent re-ingesting identical raw events."""
    canonical = json.dumps({"source_type": source_type, "payload": payload}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_raw_if_new(
    db: Session,
    source_type: str,
    payload: dict,
    parse_status: str = "PENDING",
) -> RawIngestionLog | None:
    """Insert a raw event if unseen; return None if already ingested."""
    ext_hash = compute_payload_hash(source_type, payload)
    existing = db.scalar(select(RawIngestionLog.id).where(RawIngestionLog.external_hash == ext_hash))
    if existing is not None:
        return None

    row = RawIngestionLog(
        source_type=source_type,
        external_hash=ext_hash,
        raw_payload=payload,
        parse_status=parse_status,
    )
    db.add(row)
    db.flush()
    return row


def _merchants_compatible(existing: Transaction, incoming: NormalizedTransaction) -> bool:
    if existing.platform and incoming.platform:
        return existing.platform.lower() == incoming.platform.lower()

    a = existing.merchant_clean.lower().strip()
    b = incoming.merchant_clean.lower().strip()
    if a == b or a in b or b in a:
        return True

    generic_names = {"unknown merchant", "upi", "bank transfer"}
    return a in generic_names or b in generic_names


def _find_matching_transaction(db: Session, item: NormalizedTransaction) -> Transaction | None:
    if item.upi_ref_id:
        match = db.scalar(select(Transaction).where(Transaction.upi_ref_id == item.upi_ref_id))
        if match is not None:
            return match

    if item.order_ref:
        match = db.scalar(select(Transaction).where(Transaction.order_ref == item.order_ref))
        if match is not None:
            return match

    target_time = _to_utc(item.txn_time)
    window_start = target_time - timedelta(hours=24)
    window_end = target_time + timedelta(hours=24)

    candidates = db.scalars(
        select(Transaction).where(
            Transaction.amount == item.amount,
            Transaction.txn_type == item.txn_type,
            Transaction.txn_time >= window_start,
            Transaction.txn_time <= window_end,
        )
    ).all()

    for candidate in candidates:
        if _merchants_compatible(candidate, item):
            return candidate
    return None


def _merge_transaction(existing: Transaction, incoming: NormalizedTransaction) -> None:
    # Enrich missing attributes without overwriting richer existing values.
    enrichable_fields = (
        "upi_app",
        "bank_name",
        "account_last4",
        "upi_ref_id",
        "balance_after",
        "platform",
        "order_ref",
        "order_status",
        "items_json",
    )
    for field in enrichable_fields:
        incoming_val = getattr(incoming, field)
        if getattr(existing, field) is None and incoming_val is not None:
            setattr(existing, field, incoming_val)

    if existing.category == "Uncategorized" and incoming.category != "Uncategorized":
        existing.category = incoming.category
        existing.merchant_clean = incoming.merchant_clean

    current_sources = list(existing.sources or [])
    if incoming.source not in current_sources:
        current_sources.append(incoming.source)
        existing.sources = current_sources

    if len(current_sources) >= 2 or incoming.source in {"BANK_CSV", "BANK_PDF"}:
        existing.is_reconciled = True


def upsert_transaction(db: Session, item: NormalizedTransaction) -> tuple[Transaction, bool]:
    """Insert a new transaction or merge into a matching record. Returns (txn, created)."""
    existing = _find_matching_transaction(db, item)
    if existing is not None:
        _merge_transaction(existing, item)
        db.flush()
        return existing, False

    txn = Transaction(
        amount=item.amount,
        txn_type=item.txn_type,
        merchant_raw=item.merchant_raw,
        merchant_clean=item.merchant_clean,
        category=item.category,
        payment_channel=item.payment_channel,
        upi_app=item.upi_app,
        bank_name=item.bank_name,
        account_last4=item.account_last4,
        upi_ref_id=item.upi_ref_id,
        balance_after=item.balance_after,
        platform=item.platform,
        order_ref=item.order_ref,
        order_status=item.order_status,
        items_json=item.items_json,
        sources=[item.source],
        txn_time=_to_utc(item.txn_time),
        is_reconciled=item.source in {"BANK_CSV", "BANK_PDF"},
    )
    db.add(txn)
    db.flush()
    return txn, True
