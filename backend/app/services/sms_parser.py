"""Parser for Indian bank/UPI SMS alerts and payment/order notifications."""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from app.schemas.ingestion import DeviceEventIn, NormalizedTransaction

# Strictly filter out OTPs and promotional messages before storing or parsing.
OTP_OR_PROMO_KEYWORDS = (
    "otp",
    "one time password",
    "verification code",
    "do not share",
    "valid for",
    "congratulations",
    "pre-approved loan",
    "apply now",
)

AMOUNT_PATTERN = re.compile(r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
VERB_AMOUNT_PATTERN = re.compile(
    r"(?:debited|credited|deducted|transferred|paid|sent|received|withdrawn|spent)\s+(?:by|for|of)?\s*(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
ACCOUNT_LAST4_PATTERN = re.compile(
    r"(?:a/c|acct|account|card)\s*(?:no\.?|ending|xx|\*+)?\s*[x*]*(\d{4})",
    re.IGNORECASE,
)
UPI_REF_PATTERN = re.compile(
    r"(?:upi\s*ref(?:\s*no\.?)?|ref(?:\s*no\.?)?|refno|utr|rrn)\s*[:#-]?\s*(\d{9,18})",
    re.IGNORECASE,
)
BALANCE_PATTERN = re.compile(
    r"(?:bal(?:ance)?|avl\.?\s*bal)\s*(?:is|:)?\s*(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
TO_MERCHANT_PATTERN = re.compile(
    r"(?:trf\s+to|to\s+vpa|to|at|for|towards)\s+([A-Za-z0-9@._*& -]{2,40}?)(?:\s+(?:on|date|ref|refno|via|using|from|avl|bal)\b|[.\n]|$)",
    re.IGNORECASE,
)


def is_otp_or_promo(text: str) -> bool:
    """Return True if the message is an OTP or promotional alert that should be dropped."""
    lowered = text.lower()
    return any(keyword in lowered for keyword in OTP_OR_PROMO_KEYWORDS)


def _parse_decimal(raw_num: str) -> Decimal | None:
    try:
        return Decimal(raw_num.replace(",", ""))
    except InvalidOperation:
        return None


def _detect_bank(sender: str, body: str, cfg) -> str | None:
    combined = f"{sender} {body}".upper()
    for token, bank_name in cfg.banks.items():
        if token.upper() in combined:
            return bank_name
    return None


def _detect_txn_type(text: str, cfg) -> str | None:
    lowered = text.lower()
    if any(hint.lower() in lowered for hint in cfg.debit_hints):
        return "DEBIT"
    if any(hint.lower() in lowered for hint in cfg.credit_hints):
        return "CREDIT"
    return None


def parse_device_event(event: DeviceEventIn, cfg) -> NormalizedTransaction | None:
    """Parse an Android SMS or payment/order notification into a NormalizedTransaction."""
    full_text = f"{event.title or ''} {event.body}".strip()
    if not full_text or is_otp_or_promo(full_text):
        return None

    txn_type = _detect_txn_type(full_text, cfg)
    if not txn_type:
        return None

    amount_match = AMOUNT_PATTERN.search(full_text) or VERB_AMOUNT_PATTERN.search(
        full_text
    )
    if not amount_match:
        return None

    amount = _parse_decimal(amount_match.group(1))
    if amount is None or amount <= 0:
        return None

    merchant_match = TO_MERCHANT_PATTERN.search(full_text)
    merchant_raw = (
        merchant_match.group(1).strip() if merchant_match else event.sender_or_app
    )
    merchant_clean = merchant_raw

    last4_match = ACCOUNT_LAST4_PATTERN.search(full_text)
    upi_ref_match = UPI_REF_PATTERN.search(full_text)
    balance_match = BALANCE_PATTERN.search(full_text)

    channel = (
        "UPI"
        if (
            "upi" in full_text.lower()
            or upi_ref_match
            or event.sender_or_app in cfg.payment_apps
        )
        else "BANK"
    )
    if "card" in full_text.lower():
        channel = "CARD"

    return NormalizedTransaction(
        amount=amount,
        txn_type=txn_type,  # type: ignore[arg-type]
        merchant_raw=merchant_raw[:255],
        merchant_clean=merchant_clean,
        payment_channel=channel,
        upi_app=cfg.payment_apps.get(event.sender_or_app),
        bank_name=_detect_bank(event.sender_or_app, full_text, cfg),
        account_last4=last4_match.group(1) if last4_match else None,
        upi_ref_id=upi_ref_match.group(1) if upi_ref_match else None,
        balance_after=_parse_decimal(balance_match.group(1)) if balance_match else None,
        source=event.source,
        txn_time=event.event_time
        if isinstance(event.event_time, datetime)
        else datetime.fromisoformat(str(event.event_time)),
    )
