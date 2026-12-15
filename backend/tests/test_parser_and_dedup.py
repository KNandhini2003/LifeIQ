from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.core.database import Policy, _defaults
from app.schemas.ingestion import DeviceEventIn
from app.services.pdf_importer import parse_pdf_raw_block, split_raw_pdf_blocks
from app.services.sms_parser import parse_device_event

cfg = Policy.model_validate(_defaults)


def test_otp_sms_is_filtered_out() -> None:
    otp_event = DeviceEventIn(
        source="SMS",
        sender_or_app="HDFCBK",
        body="482910 is your OTP for transaction of Rs.450.00. Do not share with anyone.",
        event_time=datetime(2026, 12, 11, 21, 10, tzinfo=UTC),
    )
    assert parse_device_event(otp_event, cfg) is None


def test_hdfc_upi_sms_parsing() -> None:
    sms_event = DeviceEventIn(
        source="SMS",
        sender_or_app="HDFCBK",
        body="Sent Rs.450.00 From HDFC Bank A/c *1234 To SWIGGY On 11/12/26 Ref 634512890123. Avl Bal Rs.18450.00",
        event_time=datetime(2026, 12, 11, 21, 14, tzinfo=UTC),
    )
    parsed = parse_device_event(sms_event, cfg)
    assert parsed is not None
    assert parsed.amount == Decimal("450.00")
    assert parsed.txn_type == "DEBIT"
    assert parsed.bank_name == "HDFC Bank"
    assert parsed.account_last4 == "1234"
    assert parsed.upi_ref_id == "634512890123"
    assert parsed.balance_after == Decimal("18450.00")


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

    first = parse_pdf_raw_block(
        str(blocks[0]["raw_text"]),
        source_type="GPAY_PDF",
        zone=ZoneInfo("Asia/Kolkata"),
    )
    assert first is not None
    assert first.amount == Decimal("450.00")
    assert first.txn_type == "DEBIT"
    assert first.upi_ref_id == "634512890123"
    assert first.account_last4 == "1234"
    assert first.upi_app == "GPay"

    second = parse_pdf_raw_block(
        str(blocks[1]["raw_text"]),
        source_type="GPAY_PDF",
        zone=ZoneInfo("Asia/Kolkata"),
    )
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
    jio = parse_pdf_raw_block(
        str(compact_blocks[0]["raw_text"]),
        source_type="GPAY_PDF",
        zone=ZoneInfo("Asia/Kolkata"),
    )
    assert jio is not None
    assert jio.amount == Decimal(19)
    assert jio.upi_ref_id == "124101208342"
    assert jio.account_last4 == "8186"
    assert jio.bank_name == "Indian Overseas Bank"
