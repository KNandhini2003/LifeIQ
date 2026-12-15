"""Pydantic request and response schemas for LifeIQ ingestion and analytics."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field


class UsageLogIn(BaseModel):
    """Daily cumulative app usage record from Android UsageStatsManager."""

    usage_date: date
    hour_bucket: Literal[-1] = -1
    snapshot_at: AwareDatetime
    time_zone: str
    open_count: int | None = Field(default=None, ge=0)
    last_used_at: AwareDatetime | None = None
    package_name: str
    app_label: str
    duration_seconds: int = Field(ge=0)


class DeviceEventIn(BaseModel):
    """Single SMS or notification event captured by the Android companion app."""

    source: Literal["SMS", "NOTIFICATION"]
    sender_or_app: str
    title: str | None = None
    body: str
    event_time: AwareDatetime
    event_id: str | None = None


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
