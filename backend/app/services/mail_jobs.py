"""Account-scoped Gmail synchronization. Cursor and evidence commit together."""

import base64
from datetime import UTC, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from app.core.database import attempt, connect, get_secret, policy, read, write
from app.services import gmail_sync as gmail
from app.services.ingest import ingest, store_file
from app.services.sms_parser import is_otp_or_promo


def accounts(db):
    return [
        r["config_key"].removeprefix(gmail.GMAIL_TOKEN_PREFIX)
        for r in db.execute(
            "SELECT config_key FROM lifeiq_configuration WHERE config_group='secret' AND starts_with(config_key,%s)",
            (gmail.GMAIL_TOKEN_PREFIX,),
        )
    ]


def parts(part):
    yield part
    for child in part.get("parts", []):
        yield from parts(child)


def fetch(client, headers, url):
    response = client.get(url, headers=headers)
    response.raise_for_status()
    return response.json()


def download(job, email, query):
    db = job[0]
    credentials = [
        get_secret(db, k)
        for k in (
            "gmail_client_id",
            "gmail_client_secret",
            gmail.GMAIL_TOKEN_PREFIX + email,
        )
    ]
    if not all(credentials):
        raise ValueError("Missing credentials")
    with httpx.Client(timeout=30) as client:
        token = gmail._refresh_access_token(client, *credentials)
        headers = {"Authorization": "Bearer " + token}
        for mid in gmail._list_gmail_message_ids(client, headers, query):
            url = gmail.GMAIL_MESSAGES_URL + "/" + mid
            msg = fetch(client, headers, url)
            payload = msg["payload"]
            fields = {h["name"].lower(): h["value"] for h in payload["headers"]}
            sent = datetime.fromtimestamp(int(msg["internalDate"]) / 1000, UTC)
            body = gmail._extract_email_body(payload)
            subject = fields.get("subject", "")
            if is_otp_or_promo(subject + " " + body):
                job[-1]["ignored"] += 1
                job[-1]["received"] += 1
                continue
            for part in parts(payload):
                if part.get("mimeType") != "application/pdf" and not part.get(
                    "filename", ""
                ).lower().endswith(".pdf"):
                    continue
                obj = part["body"]
                if "attachmentId" in obj:
                    obj = fetch(
                        client, headers, url + "/attachments/" + obj["attachmentId"]
                    )
                data = base64.urlsafe_b64decode(obj["data"] + "===")
                store_file(
                    job, data, "BANK_PDF", email, identity=mid + ":" + part["partId"]
                )
            ingest(
                job,
                "GMAIL",
                email,
                mid,
                {
                    "from": fields.get("from", ""),
                    "subject": subject,
                    "body_text": body,
                    "sent_at": sent.isoformat(),
                    "message": msg,
                },
                sent,
            )


def sync_one(email, trigger, batch, start=None, end=None):
    with attempt("GMAIL", trigger, email, "sync", batch) as job:
        db, cfg, _, _, counts = job
        settings = cfg.accounts.get(email, cfg.gmail)
        if not db.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext(%s)) ok", ("gmail:" + email,)
        ).fetchone()["ok"]:
            counts["skipped"] = 1
            return counts
        zone = ZoneInfo(cfg.timezone)
        now = datetime.now(zone)
        cursor = read(db, "sync", "cursor", email)
        last = (
            datetime.fromisoformat(cursor["config_value"]).astimezone(zone)
            if cursor
            else None
        )
        due = datetime.combine(now.date(), time.fromisoformat(settings.run_time), zone)
        if trigger == "scheduled" and (
            not settings.enabled or now < due or (last and last >= due)
        ):
            counts["skipped"] = 1
            return counts
        if start:
            since = datetime.combine(start, time.min, zone)
            until = datetime.combine(end + timedelta(days=1), time.min, zone)
        else:
            since = last or now - timedelta(days=settings.lookback_days)
            until = now
        query = f"({settings.query}) after:{int(since.timestamp()) - 1} before:{int(until.timestamp())}"
        download(job, email, query)
        if not start:
            write(db, "sync", "cursor", now.isoformat(), email)
        return counts


def run(trigger, email=None, start=None, end=None):
    with connect() as db:
        users = accounts(db)
        cfg, _ = policy(db)
    results = {}
    for account in users:
        if email and account != email:
            continue
        settings = cfg.accounts.get(account, cfg.gmail)
        if trigger == "scheduled":
            now = datetime.now(ZoneInfo(cfg.timezone))
            with connect() as db:
                cursor = read(db, "sync", "cursor", account)
            due = datetime.combine(
                now.date(), time.fromisoformat(settings.run_time), now.tzinfo
            )
            if (
                not settings.enabled
                or now < due
                or (cursor and datetime.fromisoformat(cursor["config_value"]) >= due)
            ):
                continue
        batch = uuid4()
        for n in range(settings.retries + 1):
            try:
                results[account] = sync_one(account, trigger, batch, start, end)
                break
            except (httpx.HTTPError, ValueError, KeyError):
                if n == settings.retries:
                    results[account] = {"failed": True}
    return results
