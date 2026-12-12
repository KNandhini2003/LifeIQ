# LifeIQ – AI-Powered Personal Life Management & Data Intelligence Platform

LifeIQ is a self-hosted personal management and analytics platform designed to consolidate bank/UPI transactions, food and e-commerce orders, recurring EMIs/subscriptions, Android screen time, and personal inventory/warranties into a unified dashboard.

## Phase 1 Stack (Scaffolded)
- **Database:** PostgreSQL 16 + `pgvector` (`db/init.sql`)
- **Backend:** Python + FastAPI + SQLAlchemy + Pandas (`backend/`)
- **Orchestration:** Apache Airflow DAGs (`pipeline/dags/`)
- **Frontend:** React + TypeScript + Vite (`frontend/`)
- **Containerization:** Docker Compose (`docker-compose.yml`)

## Quick Start (Docker)
1. Copy `.env.example` to `.env` and set your `LIFEIQ_API_KEY`.
2. Update your bootstrap secrets in `secrets/postgres_password.txt` and `secrets/lifeiq_master_key.txt` (both are gitignored; integration credentials like Gmail OAuth tokens and Bank PDF passwords are stored Fernet-encrypted in PostgreSQL via `/api/v1/settings/secrets`).
3. Start all services:
   ```bash
   docker compose up --build
   ```
3. Access:
   - **Web Dashboard:** http://localhost:5173
   - **FastAPI Docs:** http://localhost:8000/docs
   - **Airflow UI:** http://localhost:8080
   - **Database Viewer (Adminer):** http://localhost:8081 (`System`: `PostgreSQL`, `Server`: `postgres`, `Username`: `lifeiq`, `Password`: `lifeiq_dev_password`, `Database`: `lifeiq`)

## Running Backend Tests Locally (Python 3.11+)
```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pytest
```
