"""Airflow DAG for daily LifeIQ backend health & analytics summary snapshot."""

from datetime import datetime, timedelta
import json
import os
from urllib.request import Request, urlopen

from airflow import DAG
from airflow.operators.python import PythonOperator


def fetch_daily_summary(**context) -> None:
    """Call FastAPI analytics summary endpoint and log daily KPI snapshot."""
    backend_url = os.getenv("LIFEIQ_BACKEND_URL", "http://backend:8000")
    req = Request(f"{backend_url}/api/v1/analytics/summary", method="GET")
    with urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    print(f"[LifeIQ] Daily summary ({context['ds']}): {json.dumps(payload)}")


with DAG(
    dag_id="lifeiq_daily_summary",
    description="Verify daily ingestion totals and log analytics KPIs",
    start_date=datetime(2026, 12, 1),
    schedule="30 23 * * *",  # Daily at 11:30 PM
    catchup=False,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=5)},
    tags=["lifeiq", "analytics"],
) as dag:
    summary_task = PythonOperator(
        task_id="log_daily_analytics_summary",
        python_callable=fetch_daily_summary,
    )
