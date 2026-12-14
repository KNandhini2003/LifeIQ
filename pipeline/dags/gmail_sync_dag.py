"""Airflow DAG for scheduled multi-account Gmail receipt & PDF statement sync."""

from datetime import datetime, timedelta
import json
import os
from urllib.request import Request, urlopen

from airflow import DAG
from airflow.operators.python import PythonOperator


def fetch_gmail_receipts(**context) -> None:
    """Trigger Gmail sync across all connected accounts stored in integration_secrets."""
    backend_url = os.getenv("LIFEIQ_BACKEND_URL", "http://backend:8000")
    api_key = os.getenv("LIFEIQ_API_KEY", "change-me-to-a-random-secret")
    req = Request(
        f"{backend_url}/api/v1/gmail/sync",
        data=b"",
        headers={"X-API-Key": api_key},
        method="POST",
    )
    with urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    print(f"[LifeIQ] Gmail sync ({context['ds']}): {json.dumps(payload)}")


with DAG(
    dag_id="lifeiq_gmail_sync",
    description="Sync order receipts and auto-emailed bank statements across connected Gmail accounts",
    start_date=datetime(2026, 12, 1),
    schedule="0 */6 * * *",  # Every 6 hours
    catchup=False,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=5)},
    tags=["lifeiq", "ingestion", "gmail"],
) as dag:
    sync_task = PythonOperator(
        task_id="fetch_and_ingest_gmail_receipts",
        python_callable=fetch_gmail_receipts,
    )
