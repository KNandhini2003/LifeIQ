"""Multi-account Google Gmail OAuth 2.0 and receipt/statement sync service."""

import base64
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
import hashlib
import hmac
import html
import io
import re
from urllib.parse import urlencode

import httpx
import pdfplumber
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.tables import IntegrationSecret, RawIngestionLog
from app.schemas.ingestion import NormalizedTransaction
from app.services.categorizer import classify_merchant
from app.services.deduplicator import compute_payload_hash, record_raw_if_new, upsert_transaction
from app.services.secrets_vault import get_secret, save_secret
from app.services.sms_parser import AMOUNT_PATTERN, UPI_REF_PATTERN, is_otp_or_promo

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
GMAIL_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

GMAIL_TOKEN_PREFIX = "gmail_token:"
ORDER_REF_PATTERN = re.compile(r"(?:order\s*(?:id|no\.?|#)\s*[:#-]?\s*)([A-Z0-9-]{6,32})", re.IGNORECASE)
TAG_STRIP_PATTERN = re.compile(r"<[^>]+>")
FINANCIAL_HINT_PATTERN = re.compile(r"(?:rs\.?|inr|₹|debited|credited|order|invoice|receipt|statement|emi|autopay|bill)", re.IGNORECASE)


def sign_oauth_state(nonce: str) -> str:
    """Create a short HMAC-signed state token for Google OAuth callbacks."""
    sig = hmac.new(
        settings.lifeiq_master_key.encode("utf-8"),
        nonce.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:24]
    return f"{nonce}.{sig}"


def verify_oauth_state(state: str) -> bool:
    """Validate HMAC state returned by Google OAuth callback."""
    if "." not in state:
        return False
    nonce, sig = state.split(".", 1)
    expected = sign_oauth_state(nonce)
    return hmac.compare_digest(state, expected) and len(sig) == 24


def build_google_auth_url(db: Session, redirect_uri: str, nonce: str = "lifeiq") -> str:
    """Build Google OAuth consent URL allowing multi-account selection."""
    client_id = get_secret(db, "gmail_client_id")
    if not client_id:
        raise ValueError("Save gmail_client_id in Settings first.")

    params = {
        "client_id": client_id.strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GMAIL_SCOPE,
        "access_type": "offline",
        "prompt": "consent select_account",
        "state": sign_oauth_state(nonce),
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def exchange_code_and_store_account(db: Session, code: str, redirect_uri: str) -> str:
    """Exchange OAuth authorization code for a refresh token and save under gmail_token:<email>."""
    client_id = get_secret(db, "gmail_client_id")
    client_secret = get_secret(db, "gmail_client_secret")
    if not client_id or not client_secret:
        raise ValueError("Both gmail_client_id and gmail_client_secret must be saved first.")

    with httpx.Client(timeout=20.0) as client:
        token_resp = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id.strip(),
                "client_secret": client_secret.strip(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        token_resp.raise_for_status()
        token_data = token_resp.json()

        access_token = token_data.get("access_token")
        refresh_token = token_data.get("refresh_token")
        if not access_token or not refresh_token:
            raise ValueError("Google did not return a refresh_token. Ensure prompt=consent and retry.")

        profile_resp = client.get(
            GMAIL_PROFILE_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        profile_resp.raise_for_status()
        email_address = profile_resp.json()["emailAddress"].strip().lower()

    save_secret(db, f"{GMAIL_TOKEN_PREFIX}{email_address}", refresh_token)
    return email_address


def list_connected_gmail_accounts(db: Session) -> list[dict[str, str]]:
    """Return connected Gmail accounts stored as encrypted secrets."""
    rows = db.scalars(
        select(IntegrationSecret)
        .where(IntegrationSecret.secret_key.like(f"{GMAIL_TOKEN_PREFIX}%"))
        .order_by(IntegrationSecret.secret_key)
    ).all()
    return [
        {
            "email": r.secret_key.removeprefix(GMAIL_TOKEN_PREFIX),
            "secret_key": r.secret_key,
            "hint": r.hint,
        }
        for r in rows
    ]


def _refresh_access_token(client: httpx.Client, client_id: str, client_secret: str, refresh_token: str) -> str:
    resp = client.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id.strip(),
            "client_secret": client_secret.strip(),
            "refresh_token": refresh_token.strip(),
            "grant_type": "refresh_token",
        },
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def _decode_b64_text(data: str | None) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8", errors="replace")


def _extract_email_body(payload: dict) -> str:
    """Extract readable text from a Gmail message payload."""
    parts = payload.get("parts") or []
    plain_chunks: list[str] = []
    html_chunks: list[str] = []

    def _walk(node: dict) -> None:
        mime = node.get("mimeType", "")
        body_data = node.get("body", {}).get("data")
        if mime == "text/plain" and body_data:
            plain_chunks.append(_decode_b64_text(body_data))
        elif mime == "text/html" and body_data:
            raw_html = _decode_b64_text(body_data)
            cleaned = html.unescape(TAG_STRIP_PATTERN.sub(" ", raw_html))
            html_chunks.append(" ".join(cleaned.split()))
        for child in node.get("parts") or []:
            _walk(child)

    if parts:
        _walk(payload)
    else:
        raw = _decode_b64_text(payload.get("body", {}).get("data"))
        if "html" in payload.get("mimeType", ""):
            raw = html.unescape(TAG_STRIP_PATTERN.sub(" ", raw))
        plain_chunks.append(" ".join(raw.split()))

    return "\n".join(plain_chunks or html_chunks)


def _extract_pdf_text(pdf_bytes: bytes, pdf_password: str | None) -> str:
    """Unlock and extract text from an attached bank/order PDF statement."""
    for pwd in (pdf_password, ""):
        try:
            with pdfplumber.open(io.BytesIO(pdf_bytes), password=pwd) as pdf:
                return "\n".join((page.extract_text() or "") for page in pdf.pages[:5])
        except Exception:
            continue
    return ""


def parse_email_message(
    sender: str,
    subject: str,
    body_text: str,
    sent_at: datetime,
) -> NormalizedTransaction | None:
    """Parse an order receipt or transaction alert email into a NormalizedTransaction."""
    combined = f"{subject}\n{body_text}".strip()
    if not combined or is_otp_or_promo(combined):
        return None

    amount_match = AMOUNT_PATTERN.search(combined)
    if not amount_match:
        return None

    try:
        amount = Decimal(amount_match.group(1).replace(",", ""))
    except Exception:
        return None
    if amount <= 0:
        return None

    lowered = combined.lower()
    txn_type = "CREDIT" if any(k in lowered for k in ("refund", "credited", "cashback")) else "DEBIT"
    merchant_clean, category, platform = classify_merchant(
        f"{sender} {subject} {body_text[:400]}", fallback_name=sender[:60]
    )

    order_match = ORDER_REF_PATTERN.search(combined)
    upi_ref = UPI_REF_PATTERN.search(combined)

    return NormalizedTransaction(
        amount=amount,
        txn_type=txn_type,  # type: ignore[arg-type]
        merchant_raw=f"{sender} | {subject}"[:255],
        merchant_clean=merchant_clean,
        category=category,
        payment_channel="UPI" if "upi" in lowered or upi_ref else "ONLINE",
        upi_ref_id=upi_ref.group(1) if upi_ref else None,
        platform=platform,
        order_ref=order_match.group(1) if order_match else None,
        order_status="DELIVERED" if platform and txn_type == "DEBIT" else None,
        source="GMAIL",
        txn_time=sent_at,
    )


def stage_gmail_raw_row(db: Session, raw_row: RawIngestionLog) -> tuple[bool, bool, bool]:
    """Transform a raw Gmail row into transactions. Returns (parsed, created, merged)."""
    payload = raw_row.raw_payload
    sender = str(payload.get("from", "unknown"))
    subject = str(payload.get("subject", ""))
    body_text = str(payload.get("body_text") or payload.get("snippet") or "")
    sent_raw = str(payload.get("sent_at") or "")
    try:
        sent_at = datetime.fromisoformat(sent_raw) if sent_raw else datetime.now(timezone.utc)
    except Exception:
        sent_at = datetime.now(timezone.utc)

    combined = f"{subject}\n{body_text}".strip()
    if not combined or is_otp_or_promo(combined) or not FINANCIAL_HINT_PATTERN.search(combined):
        raw_row.parse_status = "IGNORED"
        return False, False, False

    parsed = parse_email_message(sender, subject, body_text, sent_at)
    if parsed is None:
        raw_row.parse_status = "UNPARSED"
        return False, False, False

    raw_row.parse_status = "PARSED"
    _, created = upsert_transaction(db, parsed)
    return True, created, not created


def _list_gmail_message_ids(
    client: httpx.Client,
    headers: dict[str, str],
    query: str,
    limit: int,
) -> list[str]:
    """Paginate through Gmail messages.list using nextPageToken."""
    collected: list[str] = []
    page_token: str | None = None

    while len(collected) < limit:
        params: dict[str, str | int] = {
            "q": query,
            "maxResults": min(100, limit - len(collected)),
        }
        if page_token:
            params["pageToken"] = page_token

        resp = client.get(GMAIL_MESSAGES_URL, headers=headers, params=params)
        resp.raise_for_status()
        data = resp.json()
        for item in data.get("messages", []):
            collected.append(item["id"])
        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return collected


def sync_all_gmail_accounts(
    db: Session,
    max_per_account: int = 50,
    full_history: bool = False,
) -> dict:
    """Raw-load matching/all Gmail messages into raw_ingestion_logs, then stage into transactions."""
    client_id = get_secret(db, "gmail_client_id")
    client_secret = get_secret(db, "gmail_client_secret")
    pdf_password = get_secret(db, "bank_pdf_password")
    accounts = list_connected_gmail_accounts(db)

    if not client_id or not client_secret or not accounts:
        return {
            "accounts_synced": 0,
            "raw_logged": 0,
            "transactions_created": 0,
            "transactions_merged": 0,
            "errors": [],
        }

    # In full_history mode, pull all non-spam/non-trash mail as-is and let Stage classify it.
    query = (
        "-in:spam -in:trash"
        if full_history
        else "(from:(swiggy OR zomato OR amazon OR flipkart OR blinkit OR zepto OR googleplay OR hdfcbank OR icicibank OR sbi OR axisbank) "
        "OR subject:(order OR receipt OR invoice OR debited OR credited OR statement OR autopay)) newer_than:90d"
    )

    accounts_synced = 0
    raw_logged = 0
    created_count = 0
    merged_count = 0
    errors: list[str] = []

    with httpx.Client(timeout=25.0) as client:
        for acct in accounts:
            email = acct["email"]
            refresh_token = get_secret(db, acct["secret_key"])
            if not refresh_token:
                continue

            try:
                access_token = _refresh_access_token(client, client_id, client_secret, refresh_token)
                headers = {"Authorization": f"Bearer {access_token}"}
                msg_ids = _list_gmail_message_ids(client, headers, query=query, limit=max_per_account)

                for msg_id in msg_ids:
                    # Skip already-ingested message_id for this account before downloading full body.
                    id_key = compute_payload_hash("GMAIL_ID", {"account_email": email, "message_id": msg_id})
                    already_exists = db.scalar(
                        select(RawIngestionLog.id).where(RawIngestionLog.external_hash == id_key)
                    )
                    if already_exists is not None:
                        continue

                    msg_resp = client.get(f"{GMAIL_MESSAGES_URL}/{msg_id}", headers=headers)
                    msg_resp.raise_for_status()
                    msg_data = msg_resp.json()

                    payload = msg_data.get("payload", {})
                    hdrs = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
                    sender = hdrs.get("from", "unknown")
                    subject = hdrs.get("subject", "")
                    date_str = hdrs.get("date")
                    try:
                        sent_at = parsedate_to_datetime(date_str) if date_str else datetime.now(timezone.utc)
                        if sent_at.tzinfo is None:
                            sent_at = sent_at.replace(tzinfo=timezone.utc)
                    except Exception:
                        sent_at = datetime.now(timezone.utc)

                    body_text = _extract_email_body(payload)

                    for part in payload.get("parts") or []:
                        filename = (part.get("filename") or "").lower()
                        att_id = part.get("body", {}).get("attachmentId")
                        if filename.endswith(".pdf") and att_id:
                            att_resp = client.get(
                                f"{GMAIL_MESSAGES_URL}/{msg_id}/attachments/{att_id}",
                                headers=headers,
                            )
                            if att_resp.is_success:
                                att_raw = att_resp.json().get("data", "")
                                padded = att_raw + "=" * (-len(att_raw) % 4)
                                pdf_bytes = base64.urlsafe_b64decode(padded.encode("utf-8"))
                                body_text += "\n" + _extract_pdf_text(pdf_bytes, pdf_password)

                    raw_payload = {
                        "account_email": email,
                        "message_id": msg_id,
                        "from": sender,
                        "subject": subject,
                        "snippet": msg_data.get("snippet", ""),
                        "body_text": body_text[:20000].replace("\x00", ""),
                        "sent_at": sent_at.isoformat(),
                    }
                    # Use stable message_id hash so re-syncing never duplicates.
                    raw_row = RawIngestionLog(
                        source_type="GMAIL",
                        external_hash=id_key,
                        raw_payload=raw_payload,
                        parse_status="PENDING",
                    )
                    db.add(raw_row)
                    db.flush()
                    raw_logged += 1

                    _, created, merged = stage_gmail_raw_row(db, raw_row)
                    if created:
                        created_count += 1
                    elif merged:
                        merged_count += 1

                accounts_synced += 1
            except Exception as exc:
                errors.append(f"{email}: {exc}")

    db.commit()
    return {
        "accounts_synced": accounts_synced,
        "raw_logged": raw_logged,
        "transactions_created": created_count,
        "transactions_merged": merged_count,
        "errors": errors,
    }
