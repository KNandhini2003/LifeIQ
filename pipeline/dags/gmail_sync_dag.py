"""Airflow DAG for scheduled multi-account Gmail receipt & PDF statement sync."""

import os
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

from airflow import DAG
from airflow.operators.python import PythonOperator


def fetch_gmail_receipts(**context) -> None:
    """Trigger Gmail sync across all connected accounts stored in lifeiq_configuration."""
    backend_url = os.environ["LIFEIQ_BACKEND_URL"]
    api_key = Path(os.environ["LIFEIQ_SCHEDULER_KEY_FILE"]).read_text().strip()
    req = Request(
        f"{backend_url}/api/v1/gmail/due",
        data=b"",
        headers={"X-API-Key": api_key},
        method="POST",
    )
    with urlopen(req, timeout=900) as resp:
        resp.read()


with DAG(
    dag_id="lifeiq_gmail_sync",
    description="Sync order receipts and auto-emailed bank statements across connected Gmail accounts",
    start_date=datetime(2026, 12, 1),
    schedule=os.environ["LIFEIQ_POLL_CRON"],
    catchup=False,
    max_active_runs=1,
    is_paused_upon_creation=False,
    tags=["lifeiq", "ingestion", "gmail"],
) as dag:
    sync_task = PythonOperator(
        task_id="fetch_and_ingest_gmail_receipts",
        python_callable=fetch_gmail_receipts,
    )
