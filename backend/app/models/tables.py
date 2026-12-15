"""SQLAlchemy ORM models matching LifeIQ PostgreSQL schema."""

from datetime import date, datetime, timezone
from decimal import Decimal
import uuid

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, JSON, Numeric, SmallInteger, String, Text, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

# Use JSONB on PostgreSQL and standard JSON on SQLite for seamless local unit testing.
JSONVariant = JSON().with_variant(JSONB(), "postgresql")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid_str() -> str:
    return str(uuid.uuid4())


class RawIngestionLog(Base):
    """Stores raw incoming payloads (SMS, Notifications, Gmail, CSV) for auditability."""

    __tablename__ = "raw_ingestion_logs"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=_uuid_str)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    external_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    raw_payload: Mapped[dict] = mapped_column(JSONVariant, nullable=False)
    parse_status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Transaction(Base):
    """Combined financial transactions and e-commerce/food orders table."""

    __tablename__ = "transactions"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=_uuid_str)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    txn_type: Mapped[str] = mapped_column(String(16), nullable=False)  # DEBIT | CREDIT
    merchant_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    merchant_clean: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="Uncategorized")
    payment_channel: Mapped[str] = mapped_column(String(32), nullable=False, default="UPI")
    upi_app: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    account_last4: Mapped[str | None] = mapped_column(String(8), nullable=True)
    upi_ref_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    balance_after: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)

    # Nullable order-specific fields
    platform: Mapped[str | None] = mapped_column(String(64), nullable=True)
    order_ref: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    order_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    items_json: Mapped[list | dict | None] = mapped_column(JSONVariant, nullable=True)

    # Reconciliation metadata
    sources: Mapped[list] = mapped_column(JSONVariant, nullable=False, default=list)
    txn_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    is_reconciled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class AppUsageLog(Base):
    """Daily or hourly Android screen time usage aggregated per app."""

    __tablename__ = "app_usage_logs"
    __table_args__ = (UniqueConstraint("usage_date", "hour_bucket", "package_name", name="uq_usage_bucket"),)

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=_uuid_str)
    usage_date: Mapped[date] = mapped_column(Date, nullable=False)
    hour_bucket: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=-1)
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    app_label: Mapped[str] = mapped_column(String(128), nullable=False)
    app_category: Mapped[str] = mapped_column(String(64), nullable=False, default="Other")
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class SubscriptionEmi(Base):
    """Detected or manually tracked recurring subscriptions and EMIs."""

    __tablename__ = "subscriptions_emis"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=_uuid_str)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    billing_cycle: Mapped[str] = mapped_column(String(32), nullable=False, default="MONTHLY")
    next_due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    payment_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class InventoryWarranty(Base):
    """Trackable purchases and warranty expiration dates linked to orders."""

    __tablename__ = "inventory_warranties"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=_uuid_str)
    transaction_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True)
    item_name: Mapped[str] = mapped_column(String(255), nullable=False)
    purchase_date: Mapped[date] = mapped_column(Date, nullable=False)
    warranty_expiry: Mapped[date | None] = mapped_column(Date, nullable=True)
    invoice_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class IntegrationSecret(Base):
    """Fernet-encrypted credentials (OAuth tokens, PDF passwords, API keys) stored in DB."""

    __tablename__ = "integration_secrets"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=_uuid_str)
    secret_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    hint: Mapped[str] = mapped_column(String(32), nullable=False, default="configured")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class UploadedDocument(Base):
    """Metadata for stored GPay and bank statement PDF files."""

    __tablename__ = "uploaded_documents"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=_uuid_str)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(512), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class AiChatMessage(Base):
    """Persistent conversation history for the LifeIQ AI Assistant."""

    __tablename__ = "ai_chat_messages"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=_uuid_str)
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | ai
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    highlights_json: Mapped[list] = mapped_column(JSONVariant, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
