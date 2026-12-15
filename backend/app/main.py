"""Single-owner API. Device and scheduler keys have separate, narrow permissions."""

import hmac
import os
import secrets
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfoNotFoundError

import httpx
from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    Form,
    Header,
    HTTPException,
    UploadFile,
)
from fastapi.responses import PlainTextResponse
from psycopg.types.json import Jsonb

from app.core.database import (
    Nature,
    Policy,
    Strict,
    attempt,
    cipher,
    connect,
    credential,
    get_secret,
    initialize,
    master,
    policy,
    read,
    save_secret,
    write,
)
from app.schemas.ingestion import DeviceSyncRequest
from app.services import gmail_sync, mail_jobs
from app.services.ingest import ingest, process, reclassify, store_file, unpack, usage
from app.services.sms_parser import is_otp_or_promo

owner, device, scheduler = [
    credential("LIFEIQ_" + role + "_KEY") for role in ("API", "DEVICE", "SCHEDULER")
]
if len({master, owner, device, scheduler}) != 4:
    raise RuntimeError("Use separate credentials for each role")


def require(*keys):
    def check(x_api_key: str = Header("")):
        if not any(hmac.compare_digest(x_api_key.encode(), k) for k in keys):
            raise HTTPException(401, "Invalid access key")

    return Depends(check)


@asynccontextmanager
async def lifespan(app):
    initialize()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
private = APIRouter(dependencies=[require(owner)])
prefix = "/api/v1"


@app.middleware("http")
async def no_cache(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get(prefix + "/health")
def health():
    with connect() as db:
        policy(db)
    return {"ready": True}


@app.post(prefix + "/ingest/device", dependencies=[require(device, owner)])
def events(payload: DeviceSyncRequest):
    scope = payload.device_id
    totals = {}

    def add(counts):
        for key, value in counts.items():
            totals[key] = totals.get(key, 0) + value

    with connect() as db:
        cfg, _ = policy(db)
        permission = cfg.devices.get(scope)
    if permission and (
        (payload.events and not permission.sms)
        or (payload.usage_logs and not permission.usage)
    ):
        raise HTTPException(403, "Device source disabled")
    for event in payload.events:
        with attempt(event.source, "device", scope) as job:
            if is_otp_or_promo((event.title or "") + " " + event.body):
                job[-1].update(received=1, ignored=1)
            else:
                ingest(
                    job,
                    event.source,
                    scope,
                    event.event_id,
                    event.model_dump(mode="json"),
                    event.event_time,
                )
            add(job[-1])
    if payload.usage_logs:
        with attempt("USAGE", "device", scope) as job:
            for log in payload.usage_logs:
                try:
                    usage(job, scope, log)
                except (ValueError, ZoneInfoNotFoundError):
                    raise HTTPException(422, "Invalid snapshot time zone")
            add(job[-1])
    return totals


@private.post("/import")
def upload(
    file: UploadFile,
    source: str = Form(),
    scope: str = Form(min_length=1),
    password: str = Form(""),
):
    if source not in ("BANK_PDF", "GPAY_PDF", "BANK_CSV"):
        raise HTTPException(422, "Unsupported source")
    with attempt(source, "manual", scope) as job:
        limit = int(os.environ["UPLOAD_BYTES"])
        data = file.file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, "File too large")
        store_file(job, data, source, scope, password)
        return job[-1]


@private.get("/settings")
def settings():
    with connect() as db:
        cfg, version = policy(db)
        return {
            "policy": cfg,
            "version": version,
            "accounts": mail_jobs.accounts(db),
            "credentials": [
                r["config_key"]
                for r in db.execute(
                    "SELECT config_key FROM lifeiq_configuration WHERE config_group='secret'"
                )
            ],
        }


@private.put("/settings")
def update(cfg: Policy, version: int):
    with attempt(
        "SETTINGS", "manual", event="change", metadata={"new_version": version + 1}
    ) as job:
        db = job[0]
        previous = read(db, "settings", "policy", lock=True)
        if version != previous["version"]:
            raise HTTPException(409, "Settings changed. Reload before editing.")
        if set(previous["config_value"]["categories"]) - set(cfg.categories):
            raise HTTPException(
                422, "Keep existing category IDs. Edit their labels instead."
            )
        if not db.execute(
            "SELECT 1 FROM pg_timezone_names WHERE name=%s", (cfg.timezone,)
        ).fetchone():
            raise HTTPException(422, "Unsupported database timezone")
        write(db, "settings", "policy", cfg.model_dump())
    return {"version": version + 1}


@private.put("/credentials/{key}")
def secret(key: str, value: str = Form(min_length=1)):
    if key not in ("gmail_client_id", "gmail_client_secret", "bank_pdf_password"):
        raise HTTPException(422, "Unknown credential")
    with attempt(
        "SETTINGS", "manual", event="credential", metadata={"key": key}
    ) as job:
        save_secret(job[0], key, value)
    return {"saved": True}


@private.delete("/credentials/{key}")
def disconnect(key: str):
    with attempt("SETTINGS", "manual", event="disconnect") as job:
        job[0].execute(
            "DELETE FROM lifeiq_configuration WHERE config_group='secret' AND config_key=%s",
            (key,),
        )
    return {"removed": True}


@private.get("/oauth/google/url")
def oauth():
    with connect() as db:
        if not all(
            get_secret(db, k) for k in ("gmail_client_id", "gmail_client_secret")
        ):
            raise HTTPException(422, "Configure Gmail client credentials first")
        nonce = secrets.token_urlsafe()
        write(db, "oauth", "nonce", nonce)
        return {
            "url": gmail_sync.build_google_auth_url(
                db, os.environ["OAUTH_REDIRECT"], nonce
            )
        }


@app.get(prefix + "/oauth/google/callback", response_class=PlainTextResponse)
def callback(code: str, state: str):
    if not gmail_sync.verify_oauth_state(state):
        raise HTTPException(400, "Invalid state")
    with attempt("GMAIL", "manual", event="connect") as job:
        db = job[0]
        if not db.execute(
            """DELETE FROM lifeiq_configuration WHERE config_group='oauth'
            AND config_key='nonce' AND config_value=%s AND updated_at>now()-interval '10 minutes'""",
            (Jsonb(state.split(".")[0]),),
        ).rowcount:
            raise HTTPException(400, "Expired state")
        try:
            gmail_sync.exchange_code_and_store_account(
                db, code, os.environ["OAUTH_REDIRECT"]
            )
        except (ValueError, httpx.HTTPError):
            raise HTTPException(400, "Google authorization failed")
    return "Account connected. Return to LifeIQ and refresh."


@private.post("/gmail/sync")
def sync(email: str, start: date | None = None, end: date | None = None):
    if bool(start) != bool(end) or (start and end < start):
        raise HTTPException(422, "Provide both dates in order or neither")
    result = mail_jobs.run("backfill" if start else "manual", email, start, end)
    if not result:
        raise HTTPException(404, "Connect this account first")
    return result


@app.post(prefix + "/gmail/due", dependencies=[require(scheduler)])
def due():
    result = mail_jobs.run("scheduled")
    if any(r.get("failed") is True for r in result.values()):
        raise HTTPException(502, "Check sync audit")
    return {"accounts": len(result)}


@app.get(prefix + "/analytics/summary", dependencies=[require(owner, device)])
def summary():
    with connect() as db:
        cfg, _ = policy(db)
        return db.execute(
            """SELECT count(*) transaction_count,coalesce(sum(expense_amount),0) total_debit,
            coalesce(sum(income_amount),0) total_credit,
            (SELECT coalesce(sum(usage_seconds),0) FROM lifeiq_daily_usage_view
             WHERE usage_date=(now() AT TIME ZONE %s)::date) total_screen_time_seconds
            FROM lifeiq_transaction_view WHERE currency=%s""",
            (cfg.timezone, cfg.currency),
        ).fetchone()


@private.get("/overview")
def overview():
    with connect() as db:
        return db.execute("""WITH breakdown AS (
            SELECT month_start,currency,category_label,sum(income_amount) income,
            sum(expense_amount) expenses,count(*) payments,
            count(*) FILTER(WHERE category IS NULL OR transaction_status='REVIEW') review
            FROM lifeiq_transaction_view GROUP BY month_start,currency,category_label
        )
        SELECT month_start,currency,sum(income) income,sum(expenses) expenses,
            sum(payments) payments,sum(review) review,
            coalesce(jsonb_agg(jsonb_build_object('label',category_label,'amount',expenses)
                ORDER BY expenses DESC) FILTER (WHERE expenses<>0),'[]') breakdown
            FROM breakdown GROUP BY month_start,currency ORDER BY month_start DESC""").fetchall()


@private.get("/transactions")
def transactions(offset: int = 0, category: str | None = None):
    with connect() as db:
        return db.execute(
            """SELECT * FROM lifeiq_transaction_view WHERE (%s::text IS NULL OR category=%s)
          ORDER BY transaction_date DESC,transaction_id LIMIT 100 OFFSET %s""",
            (category, category, offset),
        ).fetchall()


@private.get("/usage")
def daily(offset: int = 0):
    with connect() as db:
        return db.execute(
            """SELECT * FROM lifeiq_daily_usage_view
          ORDER BY usage_date DESC,device_id,usage_seconds DESC,package_name LIMIT 100 OFFSET %s""",
            (offset,),
        ).fetchall()


@private.get("/audit")
def audit(offset: int = 0):
    with connect() as db:
        return db.execute(
            """SELECT *,extract(epoch FROM completed_at-started_at) duration
            FROM lifeiq_audit_log ORDER BY started_at DESC LIMIT 100 OFFSET %s""",
            (offset,),
        ).fetchall()


@private.get("/raw")
def evidence(transaction_id: UUID | None = None, offset: int = 0):
    with connect() as db:
        return db.execute(
            """SELECT raw_id,source_type,source_scope,record_locator,processing_status,
            error_message,created_at FROM lifeiq_transaction_raw WHERE transaction_id=%s OR
            (%s::uuid IS NULL AND processing_status IN ('FAILED','REVIEW','PENDING'))
            ORDER BY created_at DESC,raw_id LIMIT 100 OFFSET %s""",
            (transaction_id, transaction_id, offset),
        ).fetchall()


@private.get("/raw/{rid}")
def inspect(rid: UUID):
    with attempt(
        "RAW", "manual", event="inspect", metadata={"raw_id": str(rid)}
    ) as job:
        row = (
            job[0]
            .execute("SELECT * FROM lifeiq_transaction_raw WHERE raw_id=%s", (rid,))
            .fetchone()
        )
        if not row:
            raise HTTPException(404)
        data = unpack(row) if row["raw_payload"] else {}
        data.pop("message", None)
        return data


@private.post("/raw/{rid}/retry")
def retry(rid: UUID, distinct: bool = False, link: UUID | None = None):
    with connect() as db:
        original = db.execute(
            "SELECT batch_id FROM lifeiq_transaction_raw WHERE raw_id=%s", (rid,)
        ).fetchone()
    if not original:
        raise HTTPException(404)
    with attempt("RAW", "manual", event="retry", batch=original["batch_id"]) as job:
        db = job[0]
        row = db.execute(
            """SELECT * FROM lifeiq_transaction_raw WHERE raw_id=%s AND transaction_id IS NULL
            AND processing_status IN ('FAILED','REVIEW','PENDING') FOR UPDATE""",
            (rid,),
        ).fetchone()
        if not row:
            raise HTTPException(409, "Already processed")
        if row["record_locator"] == "file":
            data = cipher.decrypt(
                (Path(os.environ["ARCHIVE_DIR"]) / row["file_ref"]).read_bytes()
            )
            store_file(
                job,
                data,
                row["source_type"],
                row["source_scope"],
                identity=row["source_identifier"][:-5],
            )
        elif link:
            if not db.execute(
                "SELECT 1 FROM lifeiq_transaction_stage WHERE transaction_id=%s",
                (link,),
            ).fetchone():
                raise HTTPException(404)
            db.execute(
                """UPDATE lifeiq_transaction_raw SET transaction_id=%s,processing_status='SUCCESS',
                processed_at=now(),decision=%s,error_message=NULL WHERE raw_id=%s""",
                (link, Jsonb({"link": str(link)}), rid),
            )
            job[-1].update(received=1, transactions_merged=1)
        else:
            job[-1]["received"] = 1
            process(job, row, distinct)
        return job[-1]


class Correction(Strict):
    category: str
    subcategory: str | None = None
    nature: Nature
    self_transfer: bool = False
    recurring: bool = False
    settled: bool = True
    refund_of: UUID | None = None


@private.put("/transactions/{tid}")
def correct(tid: UUID, decision: Correction):
    with attempt(
        "TRANSACTION", "manual", event="correct", metadata={"id": str(tid)}
    ) as job:
        db, cfg, version, _, counts = job
        row = db.execute(
            "SELECT * FROM lifeiq_transaction_stage WHERE transaction_id=%s FOR UPDATE",
            (tid,),
        ).fetchone()
        if not row:
            raise HTTPException(404)
        if (
            decision.category not in cfg.categories
            or (
                decision.nature in ("INCOME", "REFUND")
                and row["transaction_type"] != "CREDIT"
            )
            or (decision.nature == "EXPENSE" and row["transaction_type"] != "DEBIT")
        ):
            raise HTTPException(422, "Check category and payment direction")
        if (
            decision.nature == "REFUND"
            and not db.execute(
                """SELECT 1 FROM lifeiq_transaction_stage
            WHERE transaction_id=%s AND currency=%s AND transaction_nature='EXPENSE' AND amount>=%s""",
                (decision.refund_of, row["currency"], row["amount"]),
            ).fetchone()
        ):
            raise HTTPException(422, "Link the original expense first")
        audit = Jsonb({"manual": decision.model_dump(mode="json")})
        db.execute(
            """UPDATE lifeiq_transaction_stage SET category=%s,sub_category=%s,transaction_nature=%s,
            is_self_transfer=%s,is_recurring=%s,transaction_status=%s,classification_version=%s,
            metadata=metadata||%s,updated_at=now() WHERE transaction_id=%s""",
            (
                decision.category,
                decision.subcategory,
                decision.nature,
                decision.self_transfer,
                decision.recurring,
                "SETTLED" if decision.settled else "EXCLUDED",
                version,
                audit,
                tid,
            ),
        )
        db.execute(
            """UPDATE lifeiq_transaction_raw SET decision=coalesce(decision,'{}')||%s
            WHERE transaction_id=%s""",
            (audit, tid),
        )
        counts["received"] = 1
        counts["updated"] = 1
    return {"updated": True}


@private.post("/reclassify")
def replay():
    with attempt("TRANSACTION", "manual", event="reclassify") as job:
        reclassify(job)
        return job[-1]


app.include_router(private, prefix=prefix)
