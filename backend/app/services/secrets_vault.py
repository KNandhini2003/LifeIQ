"""Encrypted credential vault stored in PostgreSQL using Fernet symmetric encryption."""

import base64
from datetime import datetime, timezone
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.tables import IntegrationSecret


def _get_fernet() -> Fernet:
    """Derive a valid 32-byte Fernet key from LIFEIQ_MASTER_KEY."""
    raw = settings.lifeiq_master_key.strip().encode("utf-8")
    digest = hashlib.sha256(raw).digest()
    fernet_key = base64.urlsafe_b64encode(digest)
    return Fernet(fernet_key)


def _mask_hint(plaintext: str) -> str:
    """Return a non-sensitive masked preview without exposing secret contents."""
    cleaned = plaintext.strip()
    if len(cleaned) >= 8:
        return f"****{cleaned[-4:]}"
    return "configured"


def save_secret(db: Session, secret_key: str, plaintext_value: str) -> IntegrationSecret:
    """Encrypt and store (or update) an integration secret in the database."""
    token = _get_fernet().encrypt(plaintext_value.encode("utf-8")).decode("utf-8")
    hint = _mask_hint(plaintext_value)

    existing = db.scalar(select(IntegrationSecret).where(IntegrationSecret.secret_key == secret_key))
    if existing is not None:
        existing.encrypted_value = token
        existing.hint = hint
        existing.updated_at = datetime.now(timezone.utc)
        db.flush()
        return existing

    record = IntegrationSecret(secret_key=secret_key, encrypted_value=token, hint=hint)
    db.add(record)
    db.flush()
    return record


def get_secret(db: Session, secret_key: str) -> str | None:
    """Decrypt and return a secret strictly for internal backend/pipeline use."""
    record = db.scalar(select(IntegrationSecret).where(IntegrationSecret.secret_key == secret_key))
    if record is None:
        return None
    try:
        return _get_fernet().decrypt(record.encrypted_value.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError(f"Failed to decrypt secret '{secret_key}'; check LIFEIQ_MASTER_KEY.") from exc


def list_secret_statuses(db: Session) -> list[IntegrationSecret]:
    """Return stored secret metadata (never plaintext or ciphertext)."""
    return list(db.scalars(select(IntegrationSecret).order_by(IntegrationSecret.secret_key)).all())


def delete_secret(db: Session, secret_key: str) -> bool:
    """Delete an integration secret if present."""
    record = db.scalar(select(IntegrationSecret).where(IntegrationSecret.secret_key == secret_key))
    if record is None:
        return False
    db.delete(record)
    db.flush()
    return True
