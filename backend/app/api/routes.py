"""FastAPI routes for ingestion, consolidated transactions, and analytics."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.tables import AppUsageLog, InventoryWarranty, RawIngestionLog, SubscriptionEmi, Transaction
from app.schemas.ingestion import (
    AiAskIn,
    AiAskOut,
    AnalyticsSummary,
    AppUsageSummary,
    CategorySpend,
    DeviceEventIn,
    DeviceSyncRequest,
    IntegrationsStatusOut,
    InventoryIn,
    InventoryOut,
    ReparseResponse,
    SecretStatusOut,
    SecretUpsertIn,
    SubscriptionIn,
    SubscriptionOut,
    SyncResponse,
    TransactionOut,
)
from app.services.ai_analyst import answer_lifeiq_question
from app.services.categorizer import classify_app_package
from app.services.csv_importer import parse_bank_csv
from app.services.deduplicator import record_raw_if_new, upsert_transaction
from app.services.secrets_vault import delete_secret, list_secret_statuses, save_secret
from app.services.sms_parser import is_otp_or_promo, parse_device_event

router = APIRouter()


def verify_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Protect personal device sync endpoints with a shared API key."""
    if x_api_key != settings.lifeiq_api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header")


@router.get("/health")
def health_check() -> dict[str, str]:
    """Liveness probe for Docker and Airflow."""
    return {"status": "ok", "service": "lifeiq-backend"}


@router.post("/ingest/device", response_model=SyncResponse, dependencies=[Depends(verify_api_key)])
def ingest_device_payload(payload: DeviceSyncRequest, db: Session = Depends(get_db)) -> SyncResponse:
    """Ingest batched screen-time logs, bank SMS, and notifications from the Android app."""
    raw_logged = 0
    skipped_duplicates = 0
    skipped_filtered = 0
    created_count = 0
    merged_count = 0
    usage_upserted = 0

    for usage in payload.usage_logs:
        clean_pkg = usage.package_name.replace("\x00", "")[:255]
        clean_label = usage.app_label.replace("\x00", "")[:128]
        existing_usage = db.scalar(
            select(AppUsageLog).where(
                AppUsageLog.usage_date == usage.usage_date,
                AppUsageLog.hour_bucket == usage.hour_bucket,
                AppUsageLog.package_name == clean_pkg,
            )
        )
        if existing_usage is not None:
            existing_usage.duration_seconds = usage.duration_seconds
            existing_usage.app_label = clean_label
        else:
            db.add(
                AppUsageLog(
                    usage_date=usage.usage_date,
                    hour_bucket=usage.hour_bucket,
                    package_name=clean_pkg,
                    app_label=clean_label,
                    app_category=classify_app_package(clean_pkg),
                    duration_seconds=usage.duration_seconds,
                )
            )
        usage_upserted += 1

    for event in payload.events:
        event.sender_or_app = event.sender_or_app.replace("\x00", "")[:255]
        event.body = event.body.replace("\x00", "")
        if event.title is not None:
            event.title = event.title.replace("\x00", "")

        full_text = f"{event.title or ''} {event.body}".strip()
        if not full_text or is_otp_or_promo(full_text):
            skipped_filtered += 1
            continue

        # Raw-first ELT: persist every non-OTP event before attempting structured parsing.
        event_dict = event.model_dump(mode="json")
        raw_row = record_raw_if_new(db, event.source, event_dict, parse_status="PENDING")
        if raw_row is None:
            skipped_duplicates += 1
            continue
        raw_logged += 1

        parsed = parse_device_event(event)
        if parsed is None:
            raw_row.parse_status = "UNPARSED"
            skipped_filtered += 1
            continue

        raw_row.parse_status = "PARSED"
        _, created = upsert_transaction(db, parsed)
        if created:
            created_count += 1
        else:
            merged_count += 1

    db.commit()
    print(
        f"[LifeIQ Sync] events={len(payload.events)} created={created_count} "
        f"merged={merged_count} dup={skipped_duplicates} filtered={skipped_filtered}"
    )
    return SyncResponse(
        raw_logged=raw_logged,
        skipped_duplicates=skipped_duplicates,
        skipped_filtered=skipped_filtered,
        transactions_created=created_count,
        transactions_merged=merged_count,
        usage_logs_upserted=usage_upserted,
    )


@router.post("/ingest/csv", response_model=SyncResponse)
async def ingest_bank_csv(
    file: UploadFile = File(...),
    bank_name: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> SyncResponse:
    """Optional CSV statement upload for historical backfill or monthly reconciliation."""
    content = await file.read()
    try:
        items = parse_bank_csv(content, bank_name=bank_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    raw_logged = 0
    skipped_duplicates = 0
    created_count = 0
    merged_count = 0

    for item in items:
        row_payload = item.model_dump(mode="json")
        if record_raw_if_new(db, "BANK_CSV", row_payload, parse_status="PARSED") is None:
            skipped_duplicates += 1
            continue
        raw_logged += 1

        _, created = upsert_transaction(db, item)
        if created:
            created_count += 1
        else:
            merged_count += 1

    db.commit()
    return SyncResponse(
        raw_logged=raw_logged,
        skipped_duplicates=skipped_duplicates,
        skipped_filtered=0,
        transactions_created=created_count,
        transactions_merged=merged_count,
        usage_logs_upserted=0,
    )


@router.get("/transactions", response_model=list[TransactionOut])
def list_transactions(
    limit: int = Query(default=50, ge=1, le=200),
    category: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[Transaction]:
    """Return recent deduplicated transactions and consolidated orders."""
    stmt = select(Transaction).order_by(desc(Transaction.txn_time)).limit(limit)
    if category:
        stmt = stmt.where(Transaction.category == category)
    if platform:
        stmt = stmt.where(Transaction.platform == platform)
    return list(db.scalars(stmt).all())


@router.get("/analytics/summary", response_model=AnalyticsSummary)
def get_analytics_summary(db: Session = Depends(get_db)) -> AnalyticsSummary:
    """Return overview KPIs, category spending breakdown, and top screen-time apps."""
    total_debit = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.txn_type == "DEBIT",
            Transaction.order_status.is_distinct_from("CANCELLED"),
        )
    )
    total_credit = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount), 0)).where(Transaction.txn_type == "CREDIT")
    )
    txn_count = db.scalar(select(func.count(Transaction.id))) or 0

    category_rows = db.execute(
        select(Transaction.category, func.sum(Transaction.amount).label("total"))
        .where(Transaction.txn_type == "DEBIT", Transaction.order_status.is_distinct_from("CANCELLED"))
        .group_by(Transaction.category)
        .order_by(desc("total"))
    ).all()

    total_screen_time = db.scalar(select(func.coalesce(func.sum(AppUsageLog.duration_seconds), 0))) or 0
    emi_count = db.scalar(
        select(func.count(SubscriptionEmi.id)).where(SubscriptionEmi.status == "ACTIVE")
    ) or 0
    emi_total = db.scalar(
        select(func.coalesce(func.sum(SubscriptionEmi.amount), 0)).where(SubscriptionEmi.status == "ACTIVE")
    ) or 0
    app_rows = db.execute(
        select(
            AppUsageLog.app_label,
            AppUsageLog.app_category,
            func.sum(AppUsageLog.duration_seconds).label("total_seconds"),
        )
        .group_by(AppUsageLog.app_label, AppUsageLog.app_category)
        .order_by(desc("total_seconds"))
        .limit(6)
    ).all()

    return AnalyticsSummary(
        total_debit=Decimal(total_debit or 0),
        total_credit=Decimal(total_credit or 0),
        transaction_count=int(txn_count),
        total_screen_time_seconds=int(total_screen_time),
        active_emi_count=int(emi_count),
        active_emi_monthly_total=Decimal(emi_total or 0),
        category_breakdown=[CategorySpend(category=r[0], total=Decimal(r[1])) for r in category_rows],
        top_apps=[AppUsageSummary(app_label=r[0], app_category=r[1], total_seconds=int(r[2])) for r in app_rows],
    )


@router.get("/subscriptions", response_model=list[SubscriptionOut])
def list_subscriptions(db: Session = Depends(get_db)) -> list[SubscriptionEmi]:
    """List tracked recurring subscriptions and EMIs."""
    return list(db.scalars(select(SubscriptionEmi).order_by(SubscriptionEmi.next_due_date.asc())).all())


@router.post("/subscriptions", response_model=SubscriptionOut)
def create_subscription(payload: SubscriptionIn, db: Session = Depends(get_db)) -> SubscriptionEmi:
    """Create a recurring subscription or EMI entry."""
    item = SubscriptionEmi(**payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.get("/inventory", response_model=list[InventoryOut])
def list_inventory(db: Session = Depends(get_db)) -> list[InventoryWarranty]:
    """List household inventory items and warranty expiry dates."""
    return list(db.scalars(select(InventoryWarranty).order_by(InventoryWarranty.warranty_expiry.asc())).all())


@router.post("/inventory", response_model=InventoryOut)
def create_inventory_item(payload: InventoryIn, db: Session = Depends(get_db)) -> InventoryWarranty:
    """Add an item to the Inventory & Warranty vault."""
    item = InventoryWarranty(**payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.post("/ingest/reparse", response_model=ReparseResponse)
def reparse_raw_logs(db: Session = Depends(get_db)) -> ReparseResponse:
    """Re-run parsing and deduplication over unparsed rows stored in raw_ingestion_logs."""
    pending_rows = list(
        db.scalars(
            select(RawIngestionLog).where(
                RawIngestionLog.source_type.in_(["SMS", "NOTIFICATION"]),
                RawIngestionLog.parse_status.in_(["PENDING", "UNPARSED"]),
            )
        ).all()
    )

    checked = 0
    parsed_count = 0
    created_count = 0
    merged_count = 0
    still_unparsed = 0

    for row in pending_rows:
        checked += 1
        event = DeviceEventIn.model_validate(row.raw_payload)
        full_text = f"{event.title or ''} {event.body}".strip()
        if not full_text or is_otp_or_promo(full_text):
            row.parse_status = "IGNORED"
            continue

        parsed = parse_device_event(event)
        if parsed is None:
            row.parse_status = "UNPARSED"
            still_unparsed += 1
            continue

        row.parse_status = "PARSED"
        parsed_count += 1
        _, created = upsert_transaction(db, parsed)
        if created:
            created_count += 1
        else:
            merged_count += 1

    db.commit()
    return ReparseResponse(
        checked=checked,
        parsed=parsed_count,
        transactions_created=created_count,
        transactions_merged=merged_count,
        still_unparsed=still_unparsed,
    )


@router.get("/integrations/status", response_model=IntegrationsStatusOut)
def get_integrations_status(db: Session = Depends(get_db)) -> IntegrationsStatusOut:
    """Return ingestion counts and configured integration secret keys."""
    sms_count = db.scalar(select(func.count(RawIngestionLog.id)).where(RawIngestionLog.source_type == "SMS")) or 0
    notif_count = db.scalar(select(func.count(RawIngestionLog.id)).where(RawIngestionLog.source_type == "NOTIFICATION")) or 0
    csv_count = db.scalar(select(func.count(RawIngestionLog.id)).where(RawIngestionLog.source_type == "BANK_CSV")) or 0
    unparsed_count = db.scalar(
        select(func.count(RawIngestionLog.id)).where(RawIngestionLog.parse_status.in_(["PENDING", "UNPARSED"]))
    ) or 0
    usage_count = db.scalar(select(func.count(AppUsageLog.id))) or 0
    last_sync = db.scalar(select(func.max(RawIngestionLog.ingested_at)))
    secret_keys = [s.secret_key for s in list_secret_statuses(db)]

    return IntegrationsStatusOut(
        sms_events_count=int(sms_count),
        notification_events_count=int(notif_count),
        csv_rows_count=int(csv_count),
        usage_logs_count=int(usage_count),
        unparsed_events_count=int(unparsed_count),
        last_device_sync_at=last_sync,
        configured_secret_keys=secret_keys,
    )


@router.post("/ai/ask", response_model=AiAskOut)
def ask_ai_assistant(payload: AiAskIn, db: Session = Depends(get_db)) -> AiAskOut:
    """Answer personal finance, screen-time, EMI, and warranty questions from PostgreSQL."""
    answer, highlights = answer_lifeiq_question(db, payload.question)
    return AiAskOut(answer=answer, highlights=highlights)


@router.post("/demo/seed")
def seed_demo_data(db: Session = Depends(get_db)) -> dict[str, str]:
    """Populate realistic sample data when the database is empty for quick visual exploration."""
    existing_txns = db.scalar(select(func.count(Transaction.id))) or 0
    if existing_txns > 0:
        return {"status": "already_populated"}

    now = datetime.now(timezone.utc)
    today = date.today()

    demo_txns = [
        Transaction(
            amount=Decimal("620.00"),
            txn_type="DEBIT",
            merchant_raw="SWIGGY*BANGALORE",
            merchant_clean="Swiggy",
            category="Food Delivery",
            payment_channel="UPI",
            upi_app="GPay",
            bank_name="HDFC Bank",
            account_last4="1234",
            platform="Swiggy",
            order_status="DELIVERED",
            sources=["NOTIFICATION", "SMS"],
            txn_time=now - timedelta(hours=3),
            is_reconciled=True,
        ),
        Transaction(
            amount=Decimal("1180.00"),
            txn_type="DEBIT",
            merchant_raw="ZOMATO*ORDER",
            merchant_clean="Zomato",
            category="Food Delivery",
            payment_channel="UPI",
            upi_app="PhonePe",
            bank_name="HDFC Bank",
            account_last4="1234",
            platform="Zomato",
            order_status="DELIVERED",
            sources=["SMS", "GMAIL"],
            txn_time=now - timedelta(days=1),
            is_reconciled=True,
        ),
        Transaction(
            amount=Decimal("2450.00"),
            txn_type="DEBIT",
            merchant_raw="AMAZON PAY INDIA",
            merchant_clean="Amazon",
            category="Shopping",
            payment_channel="CARD",
            bank_name="ICICI Bank",
            account_last4="8891",
            platform="Amazon",
            order_status="DELIVERED",
            sources=["GMAIL", "BANK_CSV"],
            txn_time=now - timedelta(days=2),
            is_reconciled=True,
        ),
        Transaction(
            amount=Decimal("890.00"),
            txn_type="DEBIT",
            merchant_raw="BLINKIT GROCERY",
            merchant_clean="Blinkit",
            category="Groceries",
            payment_channel="UPI",
            upi_app="GPay",
            bank_name="SBI",
            account_last4="5512",
            platform="Blinkit",
            order_status="DELIVERED",
            sources=["NOTIFICATION", "SMS"],
            txn_time=now - timedelta(days=3),
            is_reconciled=True,
        ),
        Transaction(
            amount=Decimal("65000.00"),
            txn_type="CREDIT",
            merchant_raw="SALARY CREDIT",
            merchant_clean="Monthly Salary",
            category="Income",
            payment_channel="BANK",
            bank_name="HDFC Bank",
            account_last4="1234",
            sources=["BANK_CSV"],
            txn_time=now - timedelta(days=7),
            is_reconciled=True,
        ),
    ]
    db.add_all(demo_txns)

    demo_usage = [
        AppUsageLog(usage_date=today, hour_bucket=-1, package_name="com.google.android.youtube", app_label="YouTube", app_category="Video", duration_seconds=6300),
        AppUsageLog(usage_date=today, hour_bucket=-1, package_name="com.instagram.android", app_label="Instagram", app_category="Social", duration_seconds=4320),
        AppUsageLog(usage_date=today, hour_bucket=-1, package_name="com.whatsapp", app_label="WhatsApp", app_category="Messaging", duration_seconds=2880),
        AppUsageLog(usage_date=today, hour_bucket=-1, package_name="com.google.android.apps.nbu.paisa.user", app_label="GPay", app_category="Finance", duration_seconds=1080),
    ]
    db.add_all(demo_usage)

    demo_subs = [
        SubscriptionEmi(title="Airtel Fiber Broadband", amount=Decimal("1179.00"), billing_cycle="MONTHLY", next_due_date=today + timedelta(days=4), payment_source="HDFC AutoPay"),
        SubscriptionEmi(title="Laptop No-Cost EMI", amount=Decimal("4250.00"), billing_cycle="MONTHLY", next_due_date=today + timedelta(days=7), payment_source="ICICI Credit Card"),
        SubscriptionEmi(title="Gym Membership", amount=Decimal("2500.00"), billing_cycle="MONTHLY", next_due_date=today + timedelta(days=12), payment_source="GPay UPI"),
    ]
    db.add_all(demo_subs)

    demo_inventory = [
        InventoryWarranty(item_name="MacBook Air M2", purchase_date=today - timedelta(days=337), warranty_expiry=today + timedelta(days=28)),
        InventoryWarranty(item_name="Sony WH-1000XM5", purchase_date=today - timedelta(days=120), warranty_expiry=today + timedelta(days=245)),
    ]
    db.add_all(demo_inventory)

    db.commit()
    return {"status": "seeded"}


@router.get("/settings/secrets", response_model=list[SecretStatusOut], dependencies=[Depends(verify_api_key)])
def get_configured_secrets(db: Session = Depends(get_db)) -> list[SecretStatusOut]:
    """List configured integration secrets using masked hints only."""
    return [SecretStatusOut.model_validate(item) for item in list_secret_statuses(db)]


@router.put("/settings/secrets/{secret_key}", response_model=SecretStatusOut, dependencies=[Depends(verify_api_key)])
def upsert_integration_secret(
    secret_key: str,
    payload: SecretUpsertIn,
    db: Session = Depends(get_db),
) -> SecretStatusOut:
    """Encrypt and store an integration credential (OAuth token, PDF password, API key) in PostgreSQL."""
    record = save_secret(db, secret_key.strip().lower(), payload.value)
    db.commit()
    db.refresh(record)
    return SecretStatusOut.model_validate(record)


@router.delete("/settings/secrets/{secret_key}", dependencies=[Depends(verify_api_key)])
def remove_integration_secret(secret_key: str, db: Session = Depends(get_db)) -> dict[str, bool]:
    """Delete a stored integration secret from PostgreSQL."""
    deleted = delete_secret(db, secret_key.strip().lower())
    if not deleted:
        raise HTTPException(status_code=404, detail="Secret key not found")
    db.commit()
    return {"deleted": True}
