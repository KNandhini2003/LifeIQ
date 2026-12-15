"""Multi-account Google Gmail OAuth 2.0 and receipt/statement sync service."""

import base64
import hashlib
import hmac
import html
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

import httpx
from psycopg import Connection as Session

from app.core.database import get_secret, master, save_secret
from app.schemas.ingestion import NormalizedTransaction
from app.services.sms_parser import AMOUNT_PATTERN, UPI_REF_PATTERN, is_otp_or_promo

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
GMAIL_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

GMAIL_TOKEN_PREFIX = "gmail_token:"
ORDER_REF_PATTERN = re.compile(
    r"(?:order\s*(?:id|no\.?|#)\s*[:#-]?\s*)([A-Z0-9-]{6,32})", re.IGNORECASE
)
TAG_STRIP_PATTERN = re.compile(r"<[^>]+>")
FINANCIAL_HINT_PATTERN = re.compile(
    r"(?:rs\.?|inr|₹|debited|credited|order|invoice|receipt|statement|emi|autopay|bill)",
    re.IGNORECASE,
)


def sign_oauth_state(nonce: str) -> str:
    """Create a short HMAC-signed state token for Google OAuth callbacks."""
    sig = hmac.new(
        master,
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


def build_google_auth_url(db: Session, redirect_uri: str, nonce: str) -> str:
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
        raise ValueError(
            "Both gmail_client_id and gmail_client_secret must be saved first."
        )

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
            raise ValueError(
                "Google did not return a refresh_token. Ensure prompt=consent and retry."
            )

        profile_resp = client.get(
            GMAIL_PROFILE_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        profile_resp.raise_for_status()
        email_address = profile_resp.json()["emailAddress"].strip().lower()

    save_secret(db, f"{GMAIL_TOKEN_PREFIX}{email_address}", refresh_token)
    return email_address


def _refresh_access_token(
    client: httpx.Client, client_id: str, client_secret: str, refresh_token: str
) -> str:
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
    return base64.urlsafe_b64decode(padded.encode("utf-8")).decode(
        "utf-8", errors="replace"
    )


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
    except InvalidOperation:
        return None
    if amount <= 0:
        return None

    lowered = combined.lower()
    txn_type = (
        "CREDIT"
        if any(k in lowered for k in ("refund", "credited", "cashback"))
        else "DEBIT"
    )
    merchant_clean = sender

    order_match = ORDER_REF_PATTERN.search(combined)
    upi_ref = UPI_REF_PATTERN.search(combined)

    return NormalizedTransaction(
        amount=amount,
        txn_type=txn_type,  # type: ignore[arg-type]
        merchant_raw=f"{sender} | {subject}"[:255],
        merchant_clean=merchant_clean,
        payment_channel="UPI" if "upi" in lowered or upi_ref else "ONLINE",
        upi_ref_id=upi_ref.group(1) if upi_ref else None,
        order_ref=order_match.group(1) if order_match else None,
        source="GMAIL",
        txn_time=sent_at,
    )


def _list_gmail_message_ids(
    client: httpx.Client,
    headers: dict[str, str],
    query: str,
) -> list[str]:
    """Paginate through Gmail messages.list using nextPageToken."""
    collected: list[str] = []
    page_token: str | None = None

    while True:
        params: dict[str, str | int] = {
            "q": query,
            "maxResults": 500,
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
