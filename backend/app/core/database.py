"""PostgreSQL storage, versioned settings and durable execution history."""

import base64
import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from cryptography.fernet import Fernet
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator


def credential(name):
    path = os.getenv(name + "_FILE")
    value = Path(path).read_text().strip() if path else os.getenv(name, "").strip()
    if len(value) < 24 or "change-me" in value.lower():
        raise RuntimeError(f"Configure a unique random {name} (24+ characters)")
    return value.encode()


master = credential("LIFEIQ_MASTER_KEY")
cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(master).digest()))


def connect():
    if os.getenv("DATABASE_URL"):
        return psycopg.connect(
            os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=True
        )
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=Path(os.environ["POSTGRES_PASSWORD_FILE"]).read_text().strip(),
        row_factory=dict_row,
        autocommit=True,
    )


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, str_min_length=1
    )


Nature = Literal[
    "INCOME",
    "EXPENSE",
    "REFUND",
    "TRANSFER",
    "INVESTMENT",
    "LIABILITY",
    "CASH",
    "UNKNOWN",
]


class Rule(Strict):
    keywords: list[str] = Field(min_length=1)
    direction: Literal["CREDIT", "DEBIT"]
    category: str
    merchant: str | None = None
    subcategory: str | None = None
    nature: Nature
    recurring: bool = False

    @model_validator(mode="after")
    def direction_check(self):
        if (self.nature in ("INCOME", "REFUND") and self.direction != "CREDIT") or (
            self.nature == "EXPENSE" and self.direction != "DEBIT"
        ):
            raise ValueError("Incompatible payment direction")
        return self


class Gmail(Strict):
    enabled: bool
    run_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    query: str
    lookback_days: int = Field(gt=0)
    retries: int = Field(ge=0, le=10)


class Device(Strict):
    sms: bool
    usage: bool


_defaults = json.loads(
    (Path(__file__).parents[2] / "defaults.json").read_text(encoding="utf8")
)


class Policy(Strict):
    banks: dict[str, str] = Field(default_factory=lambda: _defaults["banks"].copy())
    payment_apps: dict[str, str] = Field(
        default_factory=lambda: _defaults["payment_apps"].copy()
    )
    debit_hints: list[str] = Field(
        default_factory=lambda: _defaults["debit_hints"].copy()
    )
    credit_hints: list[str] = Field(
        default_factory=lambda: _defaults["credit_hints"].copy()
    )
    timezone: str
    currency: str = Field(pattern="^[A-Z]{3}$")
    match_minutes: int = Field(ge=0)
    recurrence_months: int = Field(ge=2)
    amount_tolerance_percent: int = Field(ge=0, le=100)
    categories: dict[str, str]
    rules: list[Rule]
    apps: dict[str, str]
    gmail: Gmail
    accounts: dict[str, Gmail] = Field(default_factory=dict)
    devices: dict[str, Device]

    @model_validator(mode="after")
    def validate_policy(self):
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError:
            raise ValueError("Unknown time zone")
        if any(r.category not in self.categories for r in self.rules):
            raise ValueError("Unknown category in rule")
        return self


def read(db, group, key, scope="global", lock=False):
    return db.execute(
        """SELECT config_value,version FROM lifeiq_configuration
        WHERE config_group=%s AND scope_id=%s AND config_key=%s AND is_active"""
        + (" FOR UPDATE" if lock else ""),
        (group, scope, key),
    ).fetchone()


def write(db, group, key, value, scope="global"):
    db.execute(
        """INSERT INTO lifeiq_configuration(config_group,scope_id,config_key,config_value,is_encrypted)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT(config_group,scope_id,config_key)
        DO UPDATE SET config_value=excluded.config_value,version=lifeiq_configuration.version+1,
        updated_at=now()""",
        (group, scope, key, Jsonb(value), group == "secret"),
    )


def policy(db):
    row = read(db, "settings", "policy")
    return Policy.model_validate(row["config_value"]), row["version"]


def save_secret(db, key, value):
    write(db, "secret", key, cipher.encrypt(value.encode()).decode())


def get_secret(db, key):
    row = read(db, "secret", key)
    return cipher.decrypt(row["config_value"]).decode() if row else None


def initialize():
    with connect() as db, db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext('initialize'))")
        if not read(db, "settings", "policy"):
            defaults = Path(__file__).parents[2] / "defaults.json"
            write(
                db,
                "settings",
                "policy",
                Policy.model_validate_json(defaults.read_bytes()).model_dump(),
            )


@contextmanager
def attempt(source, trigger, scope="global", event="ingest", batch=None, metadata=None):
    """Commit the audit envelope independently of the unit of work."""
    batch = batch or uuid4()
    with connect() as db:
        cfg, version = policy(db)
        aid = db.execute(
            """INSERT INTO lifeiq_audit_log
          (batch_id,event_type,source_type,scope_id,trigger_type,status,metadata,attempt_number)
          VALUES (%s,%s,%s,%s,%s,'running',%s,
          (SELECT count(*)+1 FROM lifeiq_audit_log WHERE batch_id=%s)) RETURNING audit_id""",
            (
                batch,
                event,
                source,
                scope,
                trigger,
                Jsonb({"version": version, **(metadata or {})}),
                batch,
            ),
        ).fetchone()["audit_id"]
        counts = {
            "received": 0,
            "raw_logged": 0,
            "transactions_created": 0,
            "transactions_merged": 0,
            "duplicate": 0,
            "ignored": 0,
            "review": 0,
            "failed": 0,
            "usage_logs_upserted": 0,
            "stale": 0,
        }
        error = None
        status = "failed"
        try:
            with db.transaction():
                yield db, cfg, version, batch, counts
            status = (
                "skipped"
                if counts.get("skipped")
                else ("partial" if counts["failed"] or counts["review"] else "success")
            )
        except Exception as exc:
            error = type(exc).__name__
            counts = {"received": counts["received"], "failed": 1, "rolled_back": True}
            raise
        finally:
            db.execute(
                """UPDATE lifeiq_audit_log SET status=%s,counts=%s,error_message=%s,
                completed_at=clock_timestamp() WHERE audit_id=%s""",
                (status, Jsonb(counts), error, aid),
            )
