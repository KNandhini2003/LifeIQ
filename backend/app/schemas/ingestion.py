"""Pydantic request and response schemas for LifeIQ ingestion and analytics."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class UsageLogIn(BaseModel):
    """Daily or hourly app usage record from Android UsageStatsManager."""

    usage_date: date
    hour_bucket: int = Field(default=-1, ge=-1, le=23)
    package_name: str
    app_label: str
    duration_seconds: int = Field(ge=0)


class DeviceEventIn(BaseModel):
    """Single SMS or notification event captured by the Android companion app."""

    source: Literal["SMS", "NOTIFICATION"]
    sender_or_app: str
    title: str | None = None
    body: str
    event_time: datetime


class DeviceSyncRequest(BaseModel):
    """Batched payload sent by the Android companion app."""

    device_id: str
    usage_logs: list[UsageLogIn] = Field(default_factory=list)
    events: list[DeviceEventIn] = Field(default_factory=list)


class NormalizedTransaction(BaseModel):
    """Canonical transaction/order record produced by any ingestion parser."""

    amount: Decimal
    txn_type: Literal["DEBIT", "CREDIT"]
    merchant_raw: str | None = None
    merchant_clean: str
    category: str = "Uncategorized"
    payment_channel: str = "UPI"
    upi_app: str | None = None
    bank_name: str | None = None
    account_last4: str | None = None
    upi_ref_id: str | None = None
    balance_after: Decimal | None = None
    platform: str | None = None
    order_ref: str | None = None
    order_status: str | None = None
    items_json: list[dict] | None = None
    source: str
    txn_time: datetime


class TransactionOut(BaseModel):
    """Serialized transaction/order item returned to dashboard clients."""

    id: str
    amount: Decimal
    txn_type: str
    merchant_clean: str
    category: str
    payment_channel: str
    upi_app: str | None
    bank_name: str | None
    account_last4: str | None
    upi_ref_id: str | None
    platform: str | None
    order_ref: str | None
    order_status: str | None
    items_json: list[dict] | None
    sources: list[str]
    txn_time: datetime
    is_reconciled: bool

    model_config = {"from_attributes": True}


class SyncResponse(BaseModel):
    """Summary returned after processing an Android or CSV ingestion batch."""

    raw_logged: int
    skipped_duplicates: int
    skipped_filtered: int
    transactions_created: int
    transactions_merged: int
    usage_logs_upserted: int


class CategorySpend(BaseModel):
    """Category breakdown item for analytics summary."""

    category: str
    total: Decimal


class AppUsageSummary(BaseModel):
    """Top app screen time summary item."""

    app_label: str
    app_category: str
    total_seconds: int


class AnalyticsSummary(BaseModel):
    """High-level KPI summary powering the React overview dashboard."""

    total_debit: Decimal
    total_credit: Decimal
    transaction_count: int
    total_screen_time_seconds: int
    active_emi_count: int = 0
    active_emi_monthly_total: Decimal = Decimal("0")
    category_breakdown: list[CategorySpend]
    top_apps: list[AppUsageSummary]


class SubscriptionIn(BaseModel):
    """Payload to create a subscription or EMI tracker entry."""

    title: str = Field(min_length=1, max_length=255)
    amount: Decimal = Field(gt=0)
    billing_cycle: Literal["MONTHLY", "QUARTERLY", "YEARLY"] = "MONTHLY"
    next_due_date: date | None = None
    payment_source: str | None = None


class SubscriptionOut(BaseModel):
    """Serialized subscription/EMI item."""

    id: str
    title: str
    amount: Decimal
    billing_cycle: str
    next_due_date: date | None
    payment_source: str | None
    status: str

    model_config = {"from_attributes": True}


class InventoryIn(BaseModel):
    """Payload to create a household inventory / warranty item."""

    item_name: str = Field(min_length=1, max_length=255)
    purchase_date: date
    warranty_expiry: date | None = None
    transaction_id: str | None = None


class InventoryOut(BaseModel):
    """Serialized inventory/warranty record."""

    id: str
    transaction_id: str | None
    item_name: str
    purchase_date: date
    warranty_expiry: date | None
    invoice_path: str | None

    model_config = {"from_attributes": True}


class IntegrationsStatusOut(BaseModel):
    """Live ingestion health & configured integration overview."""

    sms_events_count: int
    notification_events_count: int
    csv_rows_count: int
    usage_logs_count: int
    unparsed_events_count: int = 0
    last_device_sync_at: datetime | None
    configured_secret_keys: list[str]
    connected_gmail_emails: list[str] = Field(default_factory=list)


class ReparseResponse(BaseModel):
    """Summary returned after re-parsing stored raw ingestion logs."""

    checked: int
    parsed: int
    transactions_created: int
    transactions_merged: int
    still_unparsed: int


class GmailAccountOut(BaseModel):
    """Connected Gmail account metadata."""

    email: str
    secret_key: str
    hint: str


class GmailSyncResponse(BaseModel):
    """Summary returned after syncing all connected Gmail accounts."""

    accounts_synced: int
    raw_logged: int
    transactions_created: int
    transactions_merged: int
    errors: list[str] = Field(default_factory=list)


class UploadedDocumentOut(BaseModel):
    """Metadata for a stored GPay or bank statement PDF file."""

    id: str
    source_type: str
    original_filename: str
    stored_path: str
    page_count: int
    uploaded_at: datetime

    model_config = {"from_attributes": True}


class PdfUploadResponse(BaseModel):
    """Summary returned after storing, raw-loading, and staging an uploaded PDF."""

    document_id: str
    stored_path: str
    page_count: int
    raw_logged: int
    skipped_duplicates: int
    transactions_created: int
    transactions_merged: int
    unparsed_blocks: int


class AiAskIn(BaseModel):
    """User question for the LifeIQ AI Assistant."""

    question: str = Field(min_length=1, max_length=500)


class AiAskOut(BaseModel):
    """Grounded analytics response from PostgreSQL."""

    answer: str
    highlights: list[str] = Field(default_factory=list)


class AiChatMessageOut(BaseModel):
    """Serialized persistent AI chat message."""

    id: str
    role: str
    message_text: str
    highlights_json: list[str] = Field(default_factory=list)
    created_at: datetime

    model_config = {"from_attributes": True}


class SecretUpsertIn(BaseModel):
    """Payload to store or update an encrypted integration secret."""

    value: str = Field(min_length=1)


class SecretStatusOut(BaseModel):
    """Masked metadata for a stored secret (never exposes plaintext)."""

    secret_key: str
    hint: str
    is_configured: bool = True
    updated_at: datetime

    model_config = {"from_attributes": True}
