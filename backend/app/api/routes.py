"""FastAPI routes for ingestion, consolidated transactions, and analytics."""

from decimal import Decimal

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.tables import AppUsageLog, Transaction
from app.schemas.ingestion import (
    AnalyticsSummary,
    AppUsageSummary,
    CategorySpend,
    DeviceSyncRequest,
    SecretStatusOut,
    SecretUpsertIn,
    SyncResponse,
    TransactionOut,
)
from app.services.categorizer import classify_app_package
from app.services.csv_importer import parse_bank_csv
from app.services.deduplicator import record_raw_if_new, upsert_transaction
from app.services.secrets_vault import delete_secret, list_secret_statuses, save_secret
from app.services.sms_parser import parse_device_event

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
        existing_usage = db.scalar(
            select(AppUsageLog).where(
                AppUsageLog.usage_date == usage.usage_date,
                AppUsageLog.hour_bucket == usage.hour_bucket,
                AppUsageLog.package_name == usage.package_name,
            )
        )
        if existing_usage is not None:
            existing_usage.duration_seconds = usage.duration_seconds
            existing_usage.app_label = usage.app_label
        else:
            db.add(
                AppUsageLog(
                    usage_date=usage.usage_date,
                    hour_bucket=usage.hour_bucket,
                    package_name=usage.package_name,
                    app_label=usage.app_label,
                    app_category=classify_app_package(usage.package_name),
                    duration_seconds=usage.duration_seconds,
                )
            )
        usage_upserted += 1

    for event in payload.events:
        parsed = parse_device_event(event)
        if parsed is None:
            skipped_filtered += 1
            continue

        event_dict = event.model_dump(mode="json")
        if not record_raw_if_new(db, event.source, event_dict):
            skipped_duplicates += 1
            continue
        raw_logged += 1

        _, created = upsert_transaction(db, parsed)
        if created:
            created_count += 1
        else:
            merged_count += 1

    db.commit()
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
        if not record_raw_if_new(db, "BANK_CSV", row_payload):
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
        category_breakdown=[CategorySpend(category=r[0], total=Decimal(r[1])) for r in category_rows],
        top_apps=[AppUsageSummary(app_label=r[0], app_category=r[1], total_seconds=int(r[2])) for r in app_rows],
    )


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
