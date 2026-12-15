"""Resolve evidence conservatively. Never collapse two rows by amount alone."""

import re
from datetime import timedelta

from psycopg.types.json import Jsonb


def classify(cfg, item, text):
    for rule in cfg.rules:
        if rule.direction == item.txn_type and any(
            re.search(
                r"(?<!\w)" + re.escape(key.casefold()) + r"(?!\w)", text.casefold()
            )
            for key in rule.keywords
        ):
            return rule
    return None


def reconcile(db, cfg, version, item, text, raw, counts, force_new=False):
    rule = classify(cfg, item, text)
    merchant = (rule and rule.merchant) or item.merchant_clean
    ref = item.upi_ref_id
    amount = item.amount
    direction = item.txn_type
    # Serialize competing admissions even when the target row does not exist yet.
    db.execute("SELECT pg_advisory_xact_lock(hashtext('stage-writer'))")
    candidates = db.execute(
        """SELECT t.*, ARRAY(SELECT DISTINCT source_type FROM lifeiq_transaction_raw
        WHERE transaction_id=t.transaction_id) sources FROM lifeiq_transaction_stage t
        WHERE reference_number=%s OR (amount=%s AND currency=%s AND transaction_type=%s
        AND transaction_date BETWEEN %s AND %s) FOR UPDATE""",
        (
            ref,
            amount,
            cfg.currency,
            direction,
            item.txn_time - timedelta(minutes=cfg.match_minutes),
            item.txn_time + timedelta(minutes=cfg.match_minutes),
        ),
    ).fetchall()
    exact = [c for c in candidates if ref and c["reference_number"] == ref]
    if exact:
        if len(exact) != 1:
            return None
        c = exact[0]
        if (
            c["currency"] != cfg.currency
            or c["amount"] != amount
            or c["transaction_type"] != direction
            or (
                item.account_last4
                and c["account_identifier"]
                and item.account_last4 != c["account_identifier"]
            )
        ):
            return None
        target = c
    else:
        possible = [
            c
            for c in candidates
            if not (ref and c["reference_number"])
            and not (
                item.account_last4
                and c["account_identifier"]
                and item.account_last4 != c["account_identifier"]
            )
            and (
                c["merchant_name"].casefold() == merchant.casefold()
                or (
                    item.account_last4 and item.account_last4 == c["account_identifier"]
                )
            )
        ]
        if possible and not force_new:
            # Multiple plausible payments or weak evidence require an owner decision.
            return None
        target = None

    if target:
        tid = target["transaction_id"]
        bank = item.source in ("BANK_CSV", "BANK_PDF")
        db.execute(
            """UPDATE lifeiq_transaction_stage SET
            bank_name=coalesce(%s,bank_name),account_identifier=coalesce(account_identifier,%s),
            transaction_date=CASE WHEN %s THEN %s ELSE transaction_date END,
            is_verified=is_verified OR %s,updated_at=now() WHERE transaction_id=%s""",
            (
                item.bank_name,
                item.account_last4,
                bank,
                item.txn_time,
                bank or item.source not in target["sources"],
                tid,
            ),
        )
        if (
            bank
            and not target["metadata"].get("manual")
            and not re.search(
                r"\b(failed|declined|pending|reversed|cancelled)\b", text, re.IGNORECASE
            )
            and target["transaction_nature"] != "REFUND"
        ):
            db.execute(
                "UPDATE lifeiq_transaction_stage SET transaction_status='SETTLED' WHERE transaction_id=%s",
                (tid,),
            )
        if rule and not target["category"] and not target["metadata"].get("manual"):
            db.execute(
                """UPDATE lifeiq_transaction_stage SET category=%s,sub_category=%s,
              transaction_nature=%s,merchant_name=%s,classification_version=%s,transaction_status=CASE WHEN %s THEN 'REVIEW' ELSE transaction_status END WHERE transaction_id=%s""",
                (
                    rule.category,
                    rule.subcategory,
                    rule.nature,
                    merchant,
                    version,
                    rule.nature == "REFUND",
                    tid,
                ),
            )
        counts["transactions_merged"] += 1
        return tid

    nature = rule.nature if rule else "UNKNOWN"
    status = "SETTLED"
    if nature == "REFUND" or re.search(
        r"\b(failed|declined|pending|reversed|cancelled)\b", text, re.IGNORECASE
    ):
        status = "REVIEW"
    if item.source in ("GMAIL", "NOTIFICATION") and not re.search(
        r"\b(paid|debited|credited|refunded)\b", text, re.IGNORECASE
    ):
        status = "REVIEW"
    recurring = bool(rule and rule.recurring)
    if not recurring and merchant:
        # Suggest recurrence without inventing a salary category for unknown credits.
        months = db.execute(
            """SELECT count(distinct date_trunc('month',transaction_date AT TIME ZONE %s)) n
          FROM lifeiq_transaction_stage WHERE merchant_name=%s AND currency=%s AND transaction_type=%s
          AND transaction_status='SETTLED' AND abs(amount-%s)<=%s
          AND date_trunc('month',transaction_date AT TIME ZONE %s) BETWEEN
          date_trunc('month',%s::timestamptz AT TIME ZONE %s)-make_interval(months=>%s)
          AND date_trunc('month',%s::timestamptz AT TIME ZONE %s)-interval '1 month'""",
            (
                cfg.timezone,
                merchant,
                cfg.currency,
                direction,
                amount,
                amount * cfg.amount_tolerance_percent / 100,
                cfg.timezone,
                item.txn_time,
                cfg.timezone,
                cfg.recurrence_months - 1,
                item.txn_time,
                cfg.timezone,
            ),
        ).fetchone()["n"]
        recurring = months >= cfg.recurrence_months - 1
    tid = db.execute(
        """INSERT INTO lifeiq_transaction_stage
        (transaction_date,amount,currency,transaction_type,transaction_status,transaction_nature,
        merchant_name,description,category,sub_category,payment_method,bank_name,account_identifier,
        reference_number,is_recurring,classification_version,metadata)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING transaction_id""",
        (
            item.txn_time,
            amount,
            cfg.currency,
            direction,
            status,
            nature,
            merchant,
            item.merchant_raw,
            rule.category if rule else None,
            rule.subcategory if rule else None,
            item.payment_channel,
            item.bank_name,
            item.account_last4,
            ref,
            recurring,
            version,
            Jsonb({"origin": str(raw)}),
        ),
    ).fetchone()["transaction_id"]
    counts["transactions_created"] += 1
    if not rule or status == "REVIEW":
        counts["review"] += 1
    return tid
