"""Unit and integration tests for LifeIQ SMS parsing, deduplication, and APIs."""

from datetime import datetime, timezone
from decimal import Decimal
import os

# Use an isolated SQLite test database before importing app modules.
os.environ["DATABASE_URL"] = "sqlite:///./test_lifeiq.db"
os.environ["LIFEIQ_API_KEY"] = "test-secret-key"
os.environ["LIFEIQ_MASTER_KEY"] = "test-master-encryption-key"

from fastapi.testclient import TestClient  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models.tables import IntegrationSecret, RawIngestionLog  # noqa: E402
from app.schemas.ingestion import DeviceEventIn  # noqa: E402
from app.services.deduplicator import upsert_transaction  # noqa: E402
from app.services.gmail_sync import build_google_auth_url, parse_email_message, stage_gmail_raw_row, verify_oauth_state  # noqa: E402
from app.services.pdf_importer import parse_pdf_raw_block, split_raw_pdf_blocks  # noqa: E402
from app.services.secrets_vault import get_secret, save_secret  # noqa: E402
from app.services.sms_parser import parse_device_event  # noqa: E402


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


def test_otp_sms_is_filtered_out() -> None:
    otp_event = DeviceEventIn(
        source="SMS",
        sender_or_app="HDFCBK",
        body="482910 is your OTP for transaction of Rs.450.00. Do not share with anyone.",
        event_time=datetime(2026, 12, 11, 21, 10, tzinfo=timezone.utc),
    )
    assert parse_device_event(otp_event) is None


def test_hdfc_upi_sms_parsing() -> None:
    sms_event = DeviceEventIn(
        source="SMS",
        sender_or_app="HDFCBK",
        body="Sent Rs.450.00 From HDFC Bank A/c *1234 To SWIGGY On 11/12/26 Ref 634512890123. Avl Bal Rs.18450.00",
        event_time=datetime(2026, 12, 11, 21, 14, tzinfo=timezone.utc),
    )
    parsed = parse_device_event(sms_event)
    assert parsed is not None
    assert parsed.amount == Decimal("450.00")
    assert parsed.txn_type == "DEBIT"
    assert parsed.merchant_clean == "Swiggy"
    assert parsed.category == "Food Delivery"
    assert parsed.platform == "Swiggy"
    assert parsed.bank_name == "HDFC Bank"
    assert parsed.account_last4 == "1234"
    assert parsed.upi_ref_id == "634512890123"
    assert parsed.balance_after == Decimal("18450.00")


def test_notification_sms_and_csv_deduplicate_to_single_transaction() -> None:
    client = TestClient(app)

    # 1. Notification + Bank SMS + OTP + Screen time arrive from Android app
    device_payload = {
        "device_id": "pixel-personal",
        "usage_logs": [
            {
                "usage_date": "2026-12-11",
                "hour_bucket": 22,
                "package_name": "com.google.android.youtube",
                "app_label": "YouTube",
                "duration_seconds": 3600,
            }
        ],
        "events": [
            {
                "source": "NOTIFICATION",
                "sender_or_app": "in.swiggy.android",
                "title": "Order Confirmed",
                "body": "Your Swiggy order of ₹450 has been placed.",
                "event_time": "2026-12-11T21:14:02Z",
            },
            {
                "source": "SMS",
                "sender_or_app": "HDFCBK",
                "body": "Sent Rs.450.00 From HDFC Bank A/c *1234 To SWIGGY On 11/12/26 Ref 634512890123",
                "event_time": "2026-12-11T21:14:08Z",
            },
            {
                "source": "SMS",
                "sender_or_app": "HDFCBK",
                "body": "123456 is your OTP. Valid for 5 mins.",
                "event_time": "2026-12-11T21:13:50Z",
            },
        ],
    }

    res = client.post(
        "/api/v1/ingest/device",
        json=device_payload,
        headers={"X-API-Key": "test-secret-key"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["raw_logged"] == 2
    assert body["skipped_filtered"] == 1
    assert body["transactions_created"] == 1
    assert body["transactions_merged"] == 1
    assert body["usage_logs_upserted"] == 1

    # 2. Same transaction arrives later in monthly Bank CSV upload
    csv_data = (
        "Date,Narration,Debit,Credit,Balance\n"
        "11/12/2026,UPI-SWIGGY-Ref 634512890123,450.00,,18450.00\n"
    ).encode("utf-8")

    csv_res = client.post(
        "/api/v1/ingest/csv?bank_name=HDFC%20Bank",
        files={"file": ("statement.csv", csv_data, "text/csv")},
    )
    assert csv_res.status_code == 200
    csv_body = csv_res.json()
    assert csv_body["transactions_created"] == 0
    assert csv_body["transactions_merged"] == 1

    # 3. Verify only ONE consolidated transaction exists in DB & analytics
    txns = client.get("/api/v1/transactions").json()
    assert len(txns) == 1
    assert txns[0]["merchant_clean"] == "Swiggy"
    assert txns[0]["is_reconciled"] is True
    assert set(txns[0]["sources"]) == {"NOTIFICATION", "SMS", "BANK_CSV"}

    summary = client.get("/api/v1/analytics/summary").json()
    assert Decimal(summary["total_debit"]) == Decimal("450.00")
    assert summary["transaction_count"] == 1
    assert summary["total_screen_time_seconds"] == 3600
    assert summary["top_apps"][0]["app_label"] == "YouTube"


def test_encrypted_secrets_vault_never_exposes_plaintext() -> None:
    client = TestClient(app)
    raw_secret = "HDFC-PDF-PASS-9876"

    put_res = client.put(
        "/api/v1/settings/secrets/bank_pdf_password",
        json={"value": raw_secret},
        headers={"X-API-Key": "test-secret-key"},
    )
    assert put_res.status_code == 200
    assert put_res.json()["secret_key"] == "bank_pdf_password"
    assert put_res.json()["hint"] == "****9876"
    assert raw_secret not in str(put_res.json())

    # Verify DB stores ciphertext, not plaintext, while internal vault decrypts it
    with SessionLocal() as db:
        row = db.scalar(select(IntegrationSecret).where(IntegrationSecret.secret_key == "bank_pdf_password"))
        assert row is not None
        assert raw_secret not in row.encrypted_value
        assert get_secret(db, "bank_pdf_password") == raw_secret

    list_res = client.get("/api/v1/settings/secrets", headers={"X-API-Key": "test-secret-key"})
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1
    assert raw_secret not in str(list_res.json())


def test_demo_seed_subscriptions_inventory_and_ai_assistant() -> None:
    client = TestClient(app)
    seed_res = client.post("/api/v1/demo/seed")
    assert seed_res.status_code == 200
    assert seed_res.json()["status"] == "seeded"

    summary = client.get("/api/v1/analytics/summary").json()
    assert summary["transaction_count"] == 5
    assert summary["active_emi_count"] == 3

    ai_food = client.post("/api/v1/ai/ask", json={"question": "Why did my food spend spike?"}).json()
    assert "Food Delivery" in ai_food["answer"]
    assert len(ai_food["highlights"]) >= 1

    ai_emi = client.post("/api/v1/ai/ask", json={"question": "Show active EMIs"}).json()
    assert "3 active subscriptions" in ai_emi["answer"]

    history = client.get("/api/v1/ai/history").json()
    assert len(history) == 4
    assert history[0]["role"] == "user"
    assert history[1]["role"] == "ai"

    clear_res = client.delete("/api/v1/ai/history")
    assert clear_res.status_code == 200
    assert client.get("/api/v1/ai/history").json() == []

    status = client.get("/api/v1/integrations/status").json()
    assert "sms_events_count" in status


def test_sbi_upi_sms_without_rs_prefix_parses() -> None:
    sms_event = DeviceEventIn(
        source="SMS",
        sender_or_app="JD-SBIUPI",
        body="Dear UPI user A/C X1234 debited by 250.0 on date 12Dec26 trf to ZOMATO Refno 434512890123.",
        event_time=datetime(2026, 12, 12, 20, 15, tzinfo=timezone.utc),
    )
    parsed = parse_device_event(sms_event)
    assert parsed is not None
    assert parsed.amount == Decimal("250.0")
    assert parsed.txn_type == "DEBIT"
    assert parsed.bank_name == "SBI"
    assert parsed.account_last4 == "1234"
    assert parsed.merchant_clean == "Zomato"
    assert parsed.upi_ref_id == "434512890123"


def test_raw_first_stores_unparsed_and_reparse_processes_it() -> None:
    client = TestClient(app)
    payload = {
        "device_id": "vivo-test",
        "usage_logs": [],
        "events": [
            {
                "source": "SMS",
                "sender_or_app": "AIRTEL",
                "body": "Your Airtel Fiber bill statement is generated for Rs.1179.00",
                "event_time": "2026-12-13T10:00:00Z",
            }
        ],
    }

    res = client.post("/api/v1/ingest/device", json=payload, headers={"X-API-Key": "test-secret-key"})
    assert res.status_code == 200
    assert res.json()["raw_logged"] == 1
    assert res.json()["transactions_created"] == 0

    with SessionLocal() as db:
        row = db.scalar(select(RawIngestionLog))
        assert row is not None
        assert row.parse_status == "UNPARSED"

    status = client.get("/api/v1/integrations/status").json()
    assert status["sms_events_count"] == 1
    assert status["unparsed_events_count"] == 1

    reparse_res = client.post("/api/v1/ingest/reparse")
    assert reparse_res.status_code == 200
    assert reparse_res.json()["checked"] == 1
    assert reparse_res.json()["still_unparsed"] == 1


def test_gmail_oauth_url_and_email_receipt_dedup() -> None:
    with SessionLocal() as db:
        save_secret(db, "gmail_client_id", "123456.apps.googleusercontent.com")
        db.commit()
        url = build_google_auth_url(db, redirect_uri="http://localhost:8000/api/v1/oauth/google/callback", nonce="abc")
        assert "prompt=consent+select_account" in url
        assert "123456.apps.googleusercontent.com" in url
        state_param = url.split("state=")[1].split("&")[0]
        assert verify_oauth_state(state_param) is True

        # Parse an email receipt matching an existing SMS transaction
        sms_event = DeviceEventIn(
            source="SMS",
            sender_or_app="HDFCBK",
            body="Sent Rs.620.00 From HDFC Bank A/c *1234 To SWIGGY On 12/12/26 Ref 998877665544",
            event_time=datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc),
        )
        sms_parsed = parse_device_event(sms_event)
        assert sms_parsed is not None
        upsert_transaction(db, sms_parsed)

        email_parsed = parse_email_message(
            sender="Swiggy <noreply@swiggy.in>",
            subject="Your Swiggy order #SWG-884122 is delivered",
            body_text="Total paid Rs. 620.00 for Biryani. Order ID: SWG-884122",
            sent_at=datetime(2026, 12, 12, 20, 1, tzinfo=timezone.utc),
        )
        assert email_parsed is not None
        assert email_parsed.order_ref == "SWG-884122"
        merged_txn, created = upsert_transaction(db, email_parsed)
        assert created is False
        assert set(merged_txn.sources) == {"SMS", "GMAIL"}
        assert merged_txn.is_reconciled is True

        # Non-financial email stored in raw is marked IGNORED in Stage
        newsletter = RawIngestionLog(
            source_type="GMAIL",
            external_hash="hash-newsletter-1",
            raw_payload={
                "from": "news@example.com",
                "subject": "Weekly digest",
                "body_text": "Read this week's top tech stories.",
                "sent_at": "2026-12-13T10:00:00+00:00",
            },
            parse_status="PENDING",
        )
        db.add(newsletter)
        db.flush()
        ok, created_n, merged_n = stage_gmail_raw_row(db, newsletter)
        assert ok is False and created_n is False and merged_n is False
        assert newsletter.parse_status == "IGNORED"


def test_gpay_pdf_block_extraction_and_dedup() -> None:
    sample_page = (
        "Transaction statement\n"
        "11 Dec 2026, 09:14 PM\n"
        "Paid to Swiggy\n"
        "UPI Transaction ID: 634512890123\n"
        "Paid by HDFC Bank ****1234\n"
        "₹450.00\n"
        "12 Dec 2026, 10:00 AM\n"
        "Received from Rahul Sharma\n"
        "UPI Transaction ID: 634599887766\n"
        "₹1,200.00\n"
    )
    blocks = split_raw_pdf_blocks([sample_page])
    assert len(blocks) == 2

    first = parse_pdf_raw_block(str(blocks[0]["raw_text"]), source_type="GPAY_PDF")
    assert first is not None
    assert first.amount == Decimal("450.00")
    assert first.txn_type == "DEBIT"
    assert first.merchant_clean == "Swiggy"
    assert first.upi_ref_id == "634512890123"
    assert first.account_last4 == "1234"
    assert first.upi_app == "GPay"

    second = parse_pdf_raw_block(str(blocks[1]["raw_text"]), source_type="GPAY_PDF")
    assert second is not None
    assert second.amount == Decimal("1200.00")
    assert second.txn_type == "CREDIT"
    assert second.upi_ref_id == "634599887766"

    # Verify GPay overlapping-space layout ("02Jun, 2026 Paid toJIO ₹19" + "Paid byIndian Overseas Bank 8186")
    compact_page = (
        "01June 2026 -30November 2026 ₹1,03,831 ₹12,965.01\n"
        "02Jun, 2026 Paid toJIO ₹19\n"
        "07:33 PM UPI Transaction ID: 124101208342\n"
        "Paid byIndian Overseas Bank 8186\n"
    )
    compact_blocks = split_raw_pdf_blocks([compact_page])
    assert len(compact_blocks) == 1
    jio = parse_pdf_raw_block(str(compact_blocks[0]["raw_text"]), source_type="GPAY_PDF")
    assert jio is not None
    assert jio.amount == Decimal("19")
    assert jio.merchant_clean == "Utility / Telecom"
    assert jio.upi_ref_id == "124101208342"
    assert jio.account_last4 == "8186"
    assert jio.bank_name == "Indian Overseas Bank"
