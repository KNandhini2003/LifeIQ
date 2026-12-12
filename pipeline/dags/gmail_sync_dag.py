"""Airflow DAG for scheduled Gmail receipt & auto-emailed bank statement sync."""

from datetime import datetime, timedelta
import os

from airflow import DAG
from airflow.operators.python import PythonOperator


def fetch_gmail_receipts(**context) -> None:
    """Placeholder task for Phase 1 Gmail OAuth sync.

    Once GOOGLE_CLIENT_ID / token.json are configured, this task pulls unread
    receipts (Swiggy, Zomato, Amazon, Blinkit) and emailed bank statements,
    unlocks PDFs using BANK_STATEMENT_PDF_PASSWORD, and posts normalized records
    to the LifeIQ FastAPI backend.
    """
    backend_url = os.getenv("LIFEIQ_BACKEND_URL", "http://backend:8000")
    print(f"[LifeIQ] Gmail sync triggered for {context['ds']} -> target backend {backend_url}")


with DAG(
    dag_id="lifeiq_gmail_sync",
    description="Sync order receipts and auto-emailed bank statements from Gmail",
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
