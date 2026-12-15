"""Immutable encrypted evidence and replayable stage processing."""

import csv
import hashlib
import io
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from app.core.database import cipher, get_secret
from app.schemas.ingestion import DeviceEventIn
from app.services.csv_importer import parse_bank_csv
from app.services.deduplicator import classify, reconcile
from app.services.gmail_sync import parse_email_message
from app.services.pdf_importer import (
    extract_pdf_pages_text,
    parse_pdf_raw_block,
    split_raw_pdf_blocks,
)
from app.services.sms_parser import parse_device_event


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unpack(row):
    return json.loads(cipher.decrypt(row["raw_payload"]["encrypted"]))


def parse(row, cfg):
    p = unpack(row)
    source = row["source_type"]
    zone = ZoneInfo(cfg.timezone)
    text = p.get("raw_text", "")
    if source == "BANK_CSV":
        parsed = parse_bank_csv(text.encode(), zone, p.get("bank"))
        item = parsed[0] if parsed else None
        if item:
            text = item.merchant_raw
    elif source in ("BANK_PDF", "GPAY_PDF"):
        item = parse_pdf_raw_block(text, source, zone)
    elif source == "GMAIL":
        text = p["subject"] + " " + p["body_text"]
        item = parse_email_message(
            p["from"],
            p["subject"],
            p["body_text"],
            datetime.fromisoformat(p["sent_at"]),
        )
    else:
        text = (p.get("title") or "") + " " + p["body"]
        item = parse_device_event(DeviceEventIn.model_validate(p), cfg)
    return item, text


def process(job, row, force_new=False):
    db, cfg, version, _, counts = job
    tid = None
    status = "FAILED"
    try:
        item, text = parse(row, cfg)
        if (
            item
            and item.amount.is_finite()
            and 0 < item.amount < 10**16
            and item.amount == round(item.amount, 2)
        ):
            tid = reconcile(
                db, cfg, version, item, text, row["raw_id"], counts, force_new
            )
            status = "SUCCESS" if tid else "REVIEW"
    except (ValueError, ArithmeticError, OverflowError):
        status = "FAILED"
    if not tid:
        counts["review" if status == "REVIEW" else "failed"] += 1
    db.execute(
        """UPDATE lifeiq_transaction_raw SET transaction_id=%s,processing_status=%s,
        processed_at=now(),parser_version=%s,error_message=%s WHERE raw_id=%s""",
        (
            tid,
            status,
            str(version),
            "Check source format" if status == "FAILED" else None,
            row["raw_id"],
        ),
    )
    return tid


def ingest(job, source, scope, key, payload, received=None, file=None, locator=None):
    db, _, _, batch, counts = job
    counts["received"] += 1
    data = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    row = db.execute(
        """INSERT INTO lifeiq_transaction_raw
        (batch_id,source_type,source_scope,source_identifier,raw_payload,record_hash,
        received_at,file_ref,file_checksum,record_locator)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
        (
            batch,
            source,
            scope,
            key or digest(data),
            Jsonb({"encrypted": cipher.encrypt(data).decode()}),
            digest(data),
            received,
            file,
            file,
            locator,
        ),
    ).fetchone()
    if not row:
        counts["duplicate"] += 1
        return
    counts["raw_logged"] += 1
    return process(job, row)


def store_file(job, data, source, scope, password=None, identity=None):
    db, _, _, batch, counts = job
    checksum = digest(data)
    path = Path(os.environ["ARCHIVE_DIR"]) / checksum
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        tmp = path.with_suffix("." + str(batch))
        tmp.write_bytes(cipher.encrypt(data))
        tmp.replace(path)
    identity = identity or checksum
    try:
        if source == "BANK_CSV":
            reader = csv.reader(io.StringIO(data.decode("utf-8-sig")), strict=True)
            header = next(reader)
            blocks = []
            for values in reader:
                buf = io.StringIO()
                csv.writer(buf).writerows([header, values])
                blocks.append({"raw_text": buf.getvalue(), "bank": scope})
        else:
            pages, _ = extract_pdf_pages_text(
                data, [password, get_secret(db, "bank_pdf_password")]
            )
            blocks = split_raw_pdf_blocks(pages)
        if not blocks:
            raise ValueError("No records")
    except (ValueError, StopIteration, csv.Error):
        counts["received"] += 1
        counts["failed"] += 1
        db.execute(
            """INSERT INTO lifeiq_transaction_raw
          (batch_id,source_type,source_scope,source_identifier,raw_payload,file_ref,file_checksum,
           record_hash,processing_status,error_message,record_locator)
          VALUES (%s,%s,%s,%s,'{}',%s,%s,%s,'FAILED','Check password or format','file')
          ON CONFLICT DO NOTHING""",
            (batch, source, scope, identity + ":file", checksum, checksum, checksum),
        )
        return
    for index, block in enumerate(blocks):
        ingest(
            job,
            source,
            scope,
            f"{identity}:{index}",
            block,
            file=checksum,
            locator=str(index),
        )
    db.execute(
        """UPDATE lifeiq_transaction_raw SET processing_status='SUCCESS',error_message=NULL,
        processed_at=now() WHERE source_type=%s AND source_scope=%s AND source_identifier=%s""",
        (source, scope, identity + ":file"),
    )


def usage(job, device, log):
    db, cfg, _, _, counts = job
    counts["received"] += 1
    ZoneInfo(log.time_zone)
    result = db.execute(
        """INSERT INTO lifeiq_daily_usage_stage AS u
        (device_id,usage_date,time_zone,package_name,app_name,app_category,usage_seconds,
         open_count,last_used_at,snapshot_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(device_id,usage_date,package_name) DO UPDATE SET
        app_name=excluded.app_name,app_category=excluded.app_category,time_zone=excluded.time_zone,
        usage_seconds=excluded.usage_seconds,open_count=excluded.open_count,last_used_at=excluded.last_used_at,
        snapshot_at=excluded.snapshot_at,updated_at=now() WHERE excluded.snapshot_at>u.snapshot_at""",
        (
            device,
            log.usage_date,
            log.time_zone,
            log.package_name,
            log.app_label,
            cfg.apps.get(log.package_name),
            log.duration_seconds,
            log.open_count,
            log.last_used_at,
            log.snapshot_at,
        ),
    )
    counts["usage_logs_upserted" if result.rowcount else "stale"] += 1


def reclassify(job):
    """Replay source evidence into a temporary classification stage with unchanged IDs."""
    db, cfg, version, _, counts = job
    db.execute("SELECT pg_advisory_xact_lock(hashtext('stage-writer'))")
    db.execute("LOCK TABLE lifeiq_transaction_stage IN SHARE ROW EXCLUSIVE MODE")
    db.execute("""CREATE TEMP TABLE replay ON COMMIT DROP AS SELECT transaction_id,
        amount,currency,category,sub_category,transaction_nature,merchant_name,is_recurring,
        transaction_status FROM lifeiq_transaction_stage WHERE NOT metadata ? 'manual'""")
    db.execute("CREATE UNIQUE INDEX ON replay(transaction_id)")
    with db.cursor(name="replay_sources") as stream:
        stream.execute("""SELECT r.* FROM lifeiq_transaction_raw r JOIN replay USING(transaction_id)
            ORDER BY transaction_id, source_type IN ('BANK_CSV','BANK_PDF') DESC,created_at,raw_id""")
        done = set()
        for row in stream:
            tid = row["transaction_id"]
            if tid in done:
                continue
            item, text = parse(row, cfg)
            if not item:
                continue
            rule = classify(cfg, item, text)
            if rule:
                db.execute(
                    """UPDATE replay SET category=%s,sub_category=%s,transaction_nature=%s,
                    merchant_name=coalesce(%s,merchant_name),is_recurring=%s OR is_recurring,
                    transaction_status=CASE WHEN %s='REFUND' THEN 'REVIEW' ELSE transaction_status END
                    WHERE transaction_id=%s""",
                    (
                        rule.category,
                        rule.subcategory,
                        rule.nature,
                        rule.merchant,
                        rule.recurring,
                        rule.nature,
                        tid,
                    ),
                )
                done.add(tid)
    db.execute(
        """UPDATE replay SET category=NULL,sub_category=NULL,transaction_nature='UNKNOWN'
        WHERE NOT (transaction_id=ANY(%s::uuid[]))""",
        (list(done),),
    )
    expected = db.execute("""SELECT currency,count(*),sum(amount) FROM lifeiq_transaction_stage
        WHERE NOT metadata ? 'manual' GROUP BY currency ORDER BY currency""").fetchall()
    if (
        expected
        != db.execute(
            "SELECT currency,count(*),sum(amount) FROM replay GROUP BY currency ORDER BY currency"
        ).fetchall()
    ):
        raise ValueError("Replay totals differ")
    counts["received"] = db.execute(
        """UPDATE lifeiq_transaction_stage t SET category=r.category,
        sub_category=r.sub_category,transaction_nature=r.transaction_nature,merchant_name=r.merchant_name,
        transaction_status=r.transaction_status,is_recurring=r.is_recurring,
        classification_version=%s,updated_at=now() FROM replay r WHERE t.transaction_id=r.transaction_id""",
        (version,),
    ).rowcount
    counts["updated"] = len(done)
    counts["review"] = counts["received"] - len(done)
