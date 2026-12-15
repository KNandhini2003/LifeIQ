"""Use an isolated test database initialized from db/init.sql."""

import os
from uuid import uuid4

import pytest
from app.core.database import connect, read, save_secret
from app.main import app
from app.services import mail_jobs
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    # Refuse to truncate unless using the dedicated Docker test service.
    assert os.environ["DATABASE_URL"] == "postgresql://postgres@lifeiq-test-pg/postgres"
    with connect() as db:
        db.execute("""TRUNCATE lifeiq_configuration,lifeiq_transaction_raw,lifeiq_transaction_stage,
            lifeiq_daily_usage_stage,lifeiq_audit_log""")
    with TestClient(
        app,
        base_url="http://testserver/api/v1/",
        headers={"X-API-Key": os.environ["LIFEIQ_API_KEY"]},
    ) as c:
        yield c


def sms(ref="634512890123"):
    return {
        "source": "SMS",
        "sender_or_app": "BANK",
        "event_time": "2026-12-11T21:14:08Z",
        "body": f"Sent Rs.450.00 From HDFC Bank A/c *1234 To SWIGGY On 11/12/26 Ref {ref}",
    }


def test_roles_and_secrets(client):
    c = client
    assert c.get("transactions", headers={"X-API-Key": ""}).status_code == 401
    assert (
        c.get(
            "settings", headers={"X-API-Key": os.environ["LIFEIQ_DEVICE_KEY"]}
        ).status_code
        == 401
    )
    assert c.post("gmail/due").status_code == 401
    value = str(uuid4())
    assert c.put("credentials/bank_pdf_password", data={"value": value}).is_success
    assert value not in c.get("settings").text + c.get("audit").text
    with connect() as db:
        assert value not in str(read(db, "secret", "bank_pdf_password"))


def test_evidence(client):
    c = client
    payload = {
        "device_id": "phone",
        "events": [sms(), sms(), dict(sms(), body="OTP 123456")],
    }
    r = c.post("ingest/device", json=payload).json()
    assert r["duplicate"] == 1 and r["ignored"] == 1
    data = b"Date,Narration,Debit,Credit\n11/12/2026,UPI-SWIGGY-Ref 634512890123,450,\n"
    for i in range(2):
        result = c.post(
            "import",
            data={"source": "BANK_CSV", "scope": "bank"},
            files={"file": ("x.csv", data)},
        )
        assert result.json()["duplicate"] == i
    tx = c.get("transactions").json()
    assert (
        len(tx) == 1 and tx[0]["source_count"] == 2 and tx[0]["expense_amount"] == 450
    )
    assert c.get("overview").json()[0]["expenses"] == 450
    assert len(c.get("audit").json()) == 5
    c.post(
        "ingest/device", json={"device_id": "phone", "events": [sms("634512890124")]}
    )
    assert len(c.get("transactions").json()) == 2
    with connect() as db:
        assert "SWIGGY" not in str(
            db.execute("SELECT raw_payload FROM lifeiq_transaction_raw").fetchall()
        )


def test_daily(client):
    c = client
    for hour, total in [(15, 60), (15, 60), (12, 15), (17, 48)]:
        log = {
            "usage_date": "2026-11-15",
            "package_name": "example",
            "app_label": "Example",
            "duration_seconds": total,
            "time_zone": "Asia/Kolkata",
            "snapshot_at": f"2026-11-15T{hour}:00:00Z",
        }
        assert c.post(
            "ingest/device", json={"device_id": "p", "usage_logs": [log]}
        ).is_success
    rows = c.get("usage").json()
    assert (
        len(rows) == 1
        and rows[0]["usage_seconds"] == 48
        and rows[0]["change_seconds"] is None
    )


def test_live_settings(client):
    c = client
    cfg = c.get("settings").json()["policy"]
    cfg["categories"]["employment"] = "Pay"
    cfg["rules"][0]["keywords"] = ["Acme"]
    assert c.put("settings?version=1", json=cfg).is_success
    assert c.put("settings?version=1", json=cfg).status_code == 409
    event = dict(sms(), body="Rs. 123 credited by Acme")
    c.post("ingest/device", json={"device_id": "phone", "events": [event]})
    row = c.get("transactions").json()[0]
    assert (
        row["category_label"] == "Pay"
        and row["income_amount"] == 123
        and row["classification_version"] == 2
    )


def test_mail_cursor(client, monkeypatch):
    with connect() as db:
        save_secret(db, "gmail_token:user@example.org", "token")

    def fail(*args):
        raise ValueError("sensitive failure")

    monkeypatch.setattr(mail_jobs, "download", fail)
    assert mail_jobs.run("scheduled") == {}
    assert mail_jobs.run("manual")["user@example.org"]["failed"]
    with connect() as db:
        assert not read(db, "sync", "cursor", "user@example.org")
    monkeypatch.setattr(mail_jobs, "download", lambda *args: None)
    mail_jobs.run("manual")
    with connect() as db:
        before = read(db, "sync", "cursor", "user@example.org")
    assert before and "sensitive failure" not in client.get("audit").text
    assert client.post(
        "gmail/sync?email=user@example.org&start=2025-01-01&end=2025-02-01"
    ).is_success
    with connect() as db:
        assert read(db, "sync", "cursor", "user@example.org") == before


def test_replay_preserves_manual_and_ids(client):
    client.post(
        "ingest/device",
        json={"device_id": "phone", "events": [sms(), sms("634512890124")]},
    )
    a, b = client.get("transactions").json()
    assert client.put(
        "transactions/" + a["transaction_id"],
        json={"category": "other", "nature": "EXPENSE"},
    ).is_success
    cfg = client.get("settings").json()["policy"]
    cfg["rules"].insert(
        0,
        {
            "keywords": ["swiggy"],
            "category": "groceries",
            "direction": "DEBIT",
            "nature": "EXPENSE",
        },
    )
    assert client.put("settings?version=1", json=cfg).is_success
    assert client.get("transactions").json()[1]["category"] == "food_delivery"
    assert client.post("reclassify").json()["updated"] == 1
    rows = client.get("transactions").json()
    assert [r["transaction_id"] for r in rows] == [
        a["transaction_id"],
        b["transaction_id"],
    ]
    assert [r["category"] for r in rows] == ["other", "groceries"]


def test_failed_file_retry_and_ambiguous_review(client):
    res = client.post(
        "import",
        data={"source": "BANK_PDF", "scope": "bank"},
        files={"file": ("bad.pdf", b"unreadable")},
    )
    assert res.json()["failed"] == 1
    row = client.get("raw").json()[0]
    assert client.post("raw/" + row["raw_id"] + "/retry").json()["failed"] == 1
    event = sms()
    event["body"] = "Rs. 450 debited at Swiggy."
    client.post(
        "ingest/device",
        json={"device_id": "phone", "events": [event, dict(event, event_id="another")]},
    )
    pending = next(
        r for r in client.get("raw").json() if r["processing_status"] == "REVIEW"
    )
    assert (
        client.post("raw/" + pending["raw_id"] + "/retry?distinct=true").json()[
            "transactions_created"
        ]
        == 1
    )
    assert len(client.get("transactions").json()) == 2


def test_gmail_paging_and_four_sources(client, monkeypatch):
    import base64

    import httpx
    from app.services import gmail_sync, ingest

    with connect() as db:
        for key in (
            "gmail_client_id",
            "gmail_client_secret",
            "gmail_token:user@example.org",
        ):
            save_secret(db, key, "token")
    client.post("ingest/device", json={"device_id": "phone", "events": [sms()]})
    monkeypatch.setattr(
        ingest,
        "extract_pdf_pages_text",
        lambda *args: (
            [
                "11 Dec 2026, 09:14 PM\nPaid to Swiggy\nUPI Transaction ID: 634512890123\nRs.450.00"
            ],
            1,
        ),
    )
    for source in ("BANK_PDF", "GPAY_PDF"):
        assert client.post(
            "import",
            data={"source": source, "scope": "bank"},
            files={"file": ("x.pdf", b"x")},
        ).is_success

    def transport(req):
        if req.url.path.endswith("/messages"):
            if "pageToken" not in req.url.params:
                return httpx.Response(200, json={"nextPageToken": "two"})
            return httpx.Response(200, json={"messages": [{"id": "receipt"}]})
        return httpx.Response(
            200,
            json={
                "internalDate": "1797000000000",
                "payload": {
                    "headers": [{"name": "Subject", "value": "Swiggy receipt"}],
                    "mimeType": "text/plain",
                    "body": {
                        "data": base64.urlsafe_b64encode(
                            b"Paid Rs.450 Ref 634512890123"
                        ).decode()
                    },
                },
            },
        )

    real = httpx.Client
    monkeypatch.setattr(gmail_sync, "_refresh_access_token", lambda *args: "test")
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(transport))
    )
    mail_jobs.run("manual")
    rows = client.get("transactions").json()
    assert (
        len(rows) == 1
        and rows[0]["source_count"] == 4
        and rows[0]["expense_amount"] == 450
    )
