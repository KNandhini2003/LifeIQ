"""FastAPI routes for ingestion, consolidated transactions, and analytics."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import html as html_lib
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy import delete, desc, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.tables import AiChatMessage, AppUsageLog, InventoryWarranty, RawIngestionLog, SubscriptionEmi, Transaction, UploadedDocument
from app.schemas.ingestion import (
    AiAskIn,
    AiAskOut,
    AiChatMessageOut,
    AnalyticsSummary,
    AppUsageSummary,
    CategorySpend,
    DeviceEventIn,
    DeviceSyncRequest,
    GmailAccountOut,
    GmailSyncResponse,
    IntegrationsStatusOut,
    InventoryIn,
    InventoryOut,
    PdfUploadResponse,
    ReparseResponse,
    SecretStatusOut,
    SecretUpsertIn,
    SubscriptionIn,
    SubscriptionOut,
    SyncResponse,
    TransactionOut,
    UploadedDocumentOut,
)
from app.services.ai_analyst import answer_lifeiq_question
from app.services.categorizer import classify_app_package
from app.services.csv_importer import parse_bank_csv
from app.services.deduplicator import record_raw_if_new, upsert_transaction
from app.services.gmail_sync import (
    build_google_auth_url,
    exchange_code_and_store_account,
    list_connected_gmail_accounts,
    stage_gmail_raw_row,
    sync_all_gmail_accounts,
    verify_oauth_state,
)
from app.services.pdf_importer import (
    extract_pdf_pages_text,
    parse_pdf_raw_block,
    save_uploaded_pdf,
    split_raw_pdf_blocks,
)
from app.services.secrets_vault import delete_secret, get_secret, list_secret_statuses, save_secret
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


@router.post("/ingest/pdf", response_model=PdfUploadResponse)
async def ingest_statement_pdf(
    file: UploadFile = File(...),
    source_type: Literal["GPAY_PDF", "BANK_PDF"] = Form(default="GPAY_PDF"),
    password: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> PdfUploadResponse:
    """Store uploaded GPay/bank PDF file, load raw blocks into raw_ingestion_logs, and stage into transactions."""
    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")

    dest_path, file_sha256 = save_uploaded_pdf(pdf_bytes, file.filename or "statement.pdf")
    vault_password = get_secret(db, "bank_pdf_password")

    try:
        pages_text, page_count = extract_pdf_pages_text(pdf_bytes, passwords=[password, vault_password])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    doc = db.scalar(select(UploadedDocument).where(UploadedDocument.file_sha256 == file_sha256))
    if doc is None:
        doc = UploadedDocument(
            source_type=source_type,
            original_filename=(file.filename or "statement.pdf")[:255],
            stored_path=str(dest_path),
            file_sha256=file_sha256,
            page_count=page_count,
        )
        db.add(doc)
        db.flush()

    blocks = split_raw_pdf_blocks(pages_text)
    raw_logged = 0
    skipped_duplicates = 0
    created_count = 0
    merged_count = 0
    unparsed_blocks = 0

    for idx, block in enumerate(blocks):
        raw_payload = {
            "document_id": doc.id,
            "filename": doc.original_filename,
            "page": block["page"],
            "block_index": idx,
            "raw_text": block["raw_text"],
        }
        raw_row = record_raw_if_new(db, source_type, raw_payload, parse_status="PENDING")
        if raw_row is None:
            skipped_duplicates += 1
            continue
        raw_logged += 1

        parsed = parse_pdf_raw_block(str(block["raw_text"]), source_type=source_type)
        if parsed is None:
            raw_row.parse_status = "UNPARSED"
            unparsed_blocks += 1
            continue

        raw_row.parse_status = "PARSED"
        _, created = upsert_transaction(db, parsed)
        if created:
            created_count += 1
        else:
            merged_count += 1

    db.commit()
    return PdfUploadResponse(
        document_id=doc.id,
        stored_path=doc.stored_path,
        page_count=page_count,
        raw_logged=raw_logged,
        skipped_duplicates=skipped_duplicates,
        transactions_created=created_count,
        transactions_merged=merged_count,
        unparsed_blocks=unparsed_blocks,
    )


@router.get("/documents", response_model=list[UploadedDocumentOut])
def list_uploaded_documents(db: Session = Depends(get_db)) -> list[UploadedDocument]:
    """List stored GPay and bank statement PDF documents."""
    return list(db.scalars(select(UploadedDocument).order_by(desc(UploadedDocument.uploaded_at))).all())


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
    """Re-run parsing and deduplication over unparsed SMS, Notification, and Gmail raw logs."""
    pending_rows = list(
        db.scalars(
            select(RawIngestionLog).where(
                RawIngestionLog.source_type.in_(["SMS", "NOTIFICATION", "GMAIL", "GPAY_PDF", "BANK_PDF"]),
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
        if row.source_type == "GMAIL":
            ok, created, merged = stage_gmail_raw_row(db, row)
            if ok:
                parsed_count += 1
                if created:
                    created_count += 1
                elif merged:
                    merged_count += 1
            elif row.parse_status == "UNPARSED":
                still_unparsed += 1
            continue

        if row.source_type in {"GPAY_PDF", "BANK_PDF"}:
            raw_text = str(row.raw_payload.get("raw_text", ""))
            parsed_pdf = parse_pdf_raw_block(raw_text, source_type=row.source_type)
            if parsed_pdf is None:
                row.parse_status = "UNPARSED"
                still_unparsed += 1
                continue
            row.parse_status = "PARSED"
            parsed_count += 1
            _, created = upsert_transaction(db, parsed_pdf)
            if created:
                created_count += 1
            else:
                merged_count += 1
            continue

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
    gmail_emails = [a["email"] for a in list_connected_gmail_accounts(db)]

    return IntegrationsStatusOut(
        sms_events_count=int(sms_count),
        notification_events_count=int(notif_count),
        csv_rows_count=int(csv_count),
        usage_logs_count=int(usage_count),
        unparsed_events_count=int(unparsed_count),
        last_device_sync_at=last_sync,
        configured_secret_keys=secret_keys,
        connected_gmail_emails=gmail_emails,
    )


@router.get("/ai/history", response_model=list[AiChatMessageOut])
def get_ai_chat_history(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)) -> list[AiChatMessage]:
    """Return persistent AI Assistant conversation messages in chronological order."""
    return list(db.scalars(select(AiChatMessage).order_by(AiChatMessage.created_at.asc()).limit(limit)).all())


@router.delete("/ai/history")
def clear_ai_chat_history(db: Session = Depends(get_db)) -> dict[str, bool]:
    """Clear stored AI Assistant conversation history."""
    db.execute(delete(AiChatMessage))
    db.commit()
    return {"cleared": True}


@router.post("/ai/ask", response_model=AiAskOut)
def ask_ai_assistant(payload: AiAskIn, db: Session = Depends(get_db)) -> AiAskOut:
    """Answer personal finance, screen-time, EMI, and warranty questions and persist chat history."""
    question = payload.question.strip()
    answer, highlights = answer_lifeiq_question(db, question)
    db.add(AiChatMessage(role="user", message_text=question, highlights_json=[]))
    db.add(AiChatMessage(role="ai", message_text=answer, highlights_json=highlights))
    db.commit()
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


@router.get("/oauth/google/url", dependencies=[Depends(verify_api_key)])
def get_google_oauth_url(request: Request, db: Session = Depends(get_db)) -> dict[str, str]:
    """Generate a Google OAuth 2.0 URL for connecting an additional Gmail account."""
    redirect_uri = str(request.url_for("google_oauth_callback"))
    try:
        auth_url = build_google_auth_url(db, redirect_uri=redirect_uri, nonce=secrets.token_hex(8))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"auth_url": auth_url, "redirect_uri": redirect_uri}


@router.get("/oauth/google/callback", name="google_oauth_callback", response_class=HTMLResponse)
def google_oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Handle Google OAuth redirect and store encrypted gmail_token:<email>."""
    if error:
        return HTMLResponse(f"<h3>Google OAuth cancelled: {html_lib.escape(error)}</h3>", status_code=400)
    if not code or not state or not verify_oauth_state(state):
        return HTMLResponse("<h3>Invalid or expired OAuth state.</h3>", status_code=400)

    redirect_uri = str(request.url_for("google_oauth_callback"))
    try:
        email = exchange_code_and_store_account(db, code=code, redirect_uri=redirect_uri)
        db.commit()
    except Exception as exc:
        return HTMLResponse(f"<h3>Failed to connect Gmail: {html_lib.escape(str(exc))}</h3>", status_code=400)

    safe_email = html_lib.escape(email)
    return HTMLResponse(
        f"""
        <html><body style="font-family:sans-serif;background:#070c16;color:#f1f5f9;padding:40px;">
            <h2 style="color:#10b981;">Gmail Account Connected!</h2>
            <p>Connected <strong>{safe_email}</strong> safely to LifeIQ (encrypted in PostgreSQL).</p>
            <p>You can close this tab and click <strong>Refresh / Sync Gmail Now</strong> in LifeIQ Settings.</p>
        </body></html>
        """
    )


@router.get("/gmail/accounts", response_model=list[GmailAccountOut], dependencies=[Depends(verify_api_key)])
def get_connected_gmail_accounts(db: Session = Depends(get_db)) -> list[GmailAccountOut]:
    """List all connected Gmail accounts."""
    return [GmailAccountOut(**item) for item in list_connected_gmail_accounts(db)]


@router.post("/gmail/sync", response_model=GmailSyncResponse, dependencies=[Depends(verify_api_key)])
def sync_gmail_accounts(
    max_per_account: int = Query(default=50, ge=1, le=300),
    full_history: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> GmailSyncResponse:
    """Fetch order receipts, emailed statements, or full mail history across all connected Gmail accounts."""
    result = sync_all_gmail_accounts(db, max_per_account=max_per_account, full_history=full_history)
    return GmailSyncResponse(**result)
