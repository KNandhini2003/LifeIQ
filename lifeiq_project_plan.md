# LifeIQ – AI-Powered Personal Life Management & Data Intelligence Platform

> [!NOTE]
> **Project Scope:** Personal & Learning Build (Self-hosted + Sideloaded Android Companion)  
> **Target Year:** 2026–2027 Stack & AI Capabilities

LifeIQ is a unified personal analytics and life-management platform built to consolidate fragmented financial transactions, food and e-commerce orders, recurring EMIs/subscriptions, digital screen time, household inventory, warranties, and personal goals into one intelligent dashboard.

---

## 1. System Architecture Overview

Instead of relying on closed consumer APIs (Swiggy, Zomato, PhonePe, GPay), LifeIQ ingests personal data from **authorized channels you already own** (Gmail/Outlook receipts, Bank PDF/CSV statements, Google Calendar, and a personal Android Companion app), processes and deduplicates them in a centralized Python pipeline, and exposes clean insights through a FastAPI backend, React dashboard, and AI assistant.

![LifeIQ System Architecture](C:/Users/hp/.gemini/antigravity/brain/a8673db6-7730-40a2-accd-19d1cd0114ea/lifeiq_architecture_1796973886367.jpg)

### Tech Stack & Role of Each Component

| Layer | Technology | Role in LifeIQ |
| :--- | :--- | :--- |
| **Ingestion & Sync** | Gmail API, Microsoft Graph API, Google Calendar API, Kotlin (Android) | Collects email receipts, bank statements, calendar context, app screen time, and UPI notifications/SMS |
| **Orchestration** | Apache Airflow + Docker | Schedules daily/hourly ingestion, extraction, validation, and retry workflows |
| **Processing & Parsing** | Python, Pandas, PyMuPDF/pdfplumber, LLM Structured Extraction | Cleans CSVs, parses messy bank PDFs/HTML invoices into JSON, and deduplicates overlapping records |
| **Storage** | PostgreSQL (+ `pgvector`) & Snowflake | PostgreSQL powers the live app and vector search; Snowflake (optional trial) handles analytical warehouse queries |
| **Backend & Auth** | FastAPI, REST APIs, OAuth 2.0 | Serves consolidated analytics, handles user OAuth tokens, and runs the AI assistant endpoints |
| **Frontend** | React + TypeScript | Unified interactive web dashboard for finances, orders, screen time, warranties, and AI chat |
| **AI & ML** | Text-to-SQL Agent, Structured Extraction, Time-Series Forecasting | Answers natural language queries over SQL, predicts monthly burn rate, and surfaces behavioral insights |

---

## 2. Unified Web Dashboard & AI Assistant

The web dashboard acts as your single command center—combining daily financial health, quick-commerce & e-commerce spending, active EMIs/subscriptions, digital wellbeing metrics, and a natural-language AI analyst.

![LifeIQ Web Dashboard UI Concept](C:/Users/hp/.gemini/antigravity/brain/a8673db6-7730-40a2-accd-19d1cd0114ea/lifeiq_dashboard_ui_1796973929170.jpg)

### Key Dashboard Modules
1. **Overview & KPIs:** Monthly spend vs. budget, daily average screen time, active EMIs, and savings goal progress.
2. **Finances & UPI Tracker:** Consolidated bank account balances, UPI merchant breakdown (GPay, PhonePe, Paytm), and category spending trends.
3. **Orders & Warranty Vault:** Unified history across Zomato, Swiggy, Blinkit, Zepto, Amazon, and Flipkart—plus auto-extracted warranty expiry alerts from invoice PDFs.
4. **Subscriptions & EMIs:** Detects recurring UPI AutoPay mandates and credit card/loan EMIs so silent renewals are flagged before debit.
5. **LifeIQ AI Assistant (Text-to-SQL):** Converts questions like *"Why did my food spend spike?"* into safe read-only SQL queries against PostgreSQL, returning verified numbers and visual comparisons rather than hallucinated estimates.

---

## 3. Android Companion App & Cross-Domain Intelligence

Because this is a personal build, you can sideload the Kotlin companion app directly onto your Android device via ADB without Google Play Store `READ_SMS` or background-usage restrictions.

![LifeIQ Android Companion and AI Insights](C:/Users/hp/.gemini/antigravity/brain/a8673db6-7730-40a2-accd-19d1cd0114ea/lifeiq_mobile_companion_1796973847686.jpg)

### How the Companion App Works
* **`UsageStatsManager`:** Captures daily/hourly foreground usage across YouTube, Instagram, WhatsApp, Facebook, and work/study apps, syncing summaries to FastAPI.
* **`NotificationListenerService` & `READ_SMS`:** Captures real-time UPI debit alerts, order confirmations, and OTP-free transaction messages immediately as they happen (with strict on-device OTP filtering and app-package whitelisting).
* **Mobile Dashboard View:** Combines a native Jetpack Compose quick-summary home screen (*Today's Spend*, *Screen Time*, *Sync Status*) with an embedded responsive React `WebView` tab for deep analytics—avoiding duplicate frontend chart code.
* **Cross-Domain Correlation:** Links behavioral patterns with financial habits (for example, detecting when late-night social media spikes trigger late-night food delivery orders).

---

## 4. How Duplicate Prevention & Reconciliation Works

A major engineering challenge in LifeIQ is that **one real-world purchase creates up to three separate records**:
1. A **Swiggy/Amazon email receipt** (has exact items, merchant name, order ID).
2. A **Bank/UPI SMS or notification** (has real-time timestamp and UPI reference ID).
3. A **Bank CSV/PDF statement row** (official settled ledger entry).

LifeIQ prevents triple-counting using a deterministic + fuzzy matching pipeline before inserting into the main `transactions` table:

```mermaid
flowchart TD
    A["Incoming Event (Email / SMS / Bank PDF)"] --> B["Normalize Fields (Amount, Timestamp, Merchant, Ref ID)"]
    B --> C{"Exact UPI Ref / Order ID Match?"}
    C -- Yes --> D["Merge & Enrich Existing Transaction"]
    C -- No --> E{"Same Amount + Date within 24h + Fuzzy Merchant Match?"}
    E -- Yes --> D
    E -- No --> F["Insert New Transaction Record"]
    D --> G["Mark Source Record as Reconciled"]
```

---

## 5. Practical PostgreSQL Schema Design (Combined `transactions` Table)

Combining `transactions` and `orders` into a single `transactions` table keeps deduplication, dashboard feeds, and AI Text-to-SQL queries clean and join-free. Order-specific columns (`platform`, `order_ref`, `order_status`, `items_json`) simply remain `NULL` for regular P2P UPI transfers or ATM withdrawals, while `inventory_warranties` stays separate since one order can contain multiple trackable items.

```mermaid
erDiagram
    RAW_INGESTION_LOGS ||--o{ TRANSACTIONS : "parsed_and_merged_into"
    TRANSACTIONS ||--o{ INVENTORY_WARRANTIES : "extracts_items"
    SUBSCRIPTIONS_EMIS ||--o{ TRANSACTIONS : "matches_recurring"

    RAW_INGESTION_LOGS {
        uuid id PK
        string source_type
        string external_hash
        jsonb raw_payload
        timestamp ingested_at
    }
    TRANSACTIONS {
        uuid id PK
        decimal amount
        string txn_type
        string merchant_raw
        string merchant_clean
        string category
        string payment_channel
        string upi_app
        string bank_name
        string account_last4
        string upi_ref_id
        decimal balance_after
        string platform
        string order_ref
        string order_status
        jsonb items_json
        jsonb sources
        timestamp txn_time
        boolean is_reconciled
    }
    APP_USAGE_LOGS {
        uuid id PK
        date usage_date
        int hour_bucket
        string package_name
        string app_label
        string app_category
        int duration_seconds
    }
    SUBSCRIPTIONS_EMIS {
        uuid id PK
        string title
        decimal amount
        string billing_cycle
        date next_due_date
        string payment_source
        string status
    }
    INVENTORY_WARRANTIES {
        uuid id PK
        uuid transaction_id FK
        string item_name
        date purchase_date
        date warranty_expiry
        string invoice_path
    }
```

---

## 6. Step-by-Step Implementation Plan (4 Vertical Slices)

Build LifeIQ in **4 complete vertical slices** so you have a working product at the end of every phase instead of getting stuck building isolated infrastructure.

### Phase 1: Core Financial Pipeline & Web MVP (Weeks 1–3)
* **Goal:** Ingest Gmail receipts + auto-emailed bank statements (with optional manual CSV/PDF upload for historical backfill), deduplicate into the combined `transactions` table, and visualize spending on React.
* **Tasks:**
  1. Set up `docker-compose.yml` with **PostgreSQL**, **FastAPI**, and **Apache Airflow**.
  2. Configure Google Cloud OAuth 2.0 in **Testing mode** (`gmail.readonly` + `calendar.readonly`).
  3. Write Python ingestion scripts for Gmail API (receipts + auto-emailed PDF statements unlocked via `.env` password) + optional CSV/PDF upload endpoint.
  4. Build Airflow DAGs for scheduled daily extraction, cleaning (Pandas), and deduplication into `transactions`.
  5. Build FastAPI endpoints (`/transactions`, `/analytics/summary`) and the responsive React + TypeScript dashboard.

### Phase 2: AI Assistant & Smart Extraction (Weeks 4–5)
* **Goal:** Query your personal data in natural language and automate warranty/subscription detection.
* **Tasks:**
  1. Implement a **Text-to-SQL** endpoint in FastAPI using strict read-only SQL execution and schema prompts.
  2. Add **PII masking** before sending raw snippets to external LLMs (strip account numbers, card digits, phone numbers).
  3. Add `pgvector` embeddings for semantic search across itemized receipts and invoices.
  4. Build an automated EMI/subscription detector that flags recurring monthly debits.

### Phase 3: Kotlin Android Companion App (Weeks 6–8)
* **Goal:** Capture real-time UPI alerts and phone screen time directly from your Android phone.
* **Tasks:**
  1. Build a Kotlin Android app using `UsageStatsManager` for daily app screen time tracking.
  2. Implement `NotificationListenerService` (and optional `READ_SMS` filter) to catch GPay/PhonePe/Paytm/Swiggy/Zomato notifications.
  3. Sync batched JSON payloads securely to FastAPI over HTTPS/local network using a personal API key / JWT.
  4. Add the **Digital Wellbeing** view and cross-domain AI insights (screen time vs. late-night spending) to the React dashboard.

### Phase 4: Household Inventory, Predictions & Analytics Warehouse (Week 9+)
* **Goal:** Complete the lifestyle modules and practice enterprise warehouse analytics.
* **Tasks:**
  1. Auto-populate the **Inventory & Warranty Vault** from Amazon/Flipkart invoice PDFs.
  2. Add personal savings goals and Google Calendar bill/EMI reminders.
  3. Connect Airflow to **Snowflake** (using a 30-day trial or student credits; swap to local **DuckDB** later if desired) to run monthly/yearly analytical aggregates and Scikit-learn/Prophet expense forecasts.

---

## 7. Suggested Repository Structure

```text
lifeiq/
├── docker-compose.yml          # PostgreSQL, Airflow, FastAPI, Frontend
├── backend/                    # FastAPI app, OAuth, REST APIs, AI Text-to-SQL
│   ├── app/
│   │   ├── api/                # Route handlers (finances, orders, usage, ai)
│   │   ├── models/             # SQLAlchemy / Pydantic schemas
│   │   ├── services/           # Deduplication, PII masker, AI SQL agent
│   │   └── main.py
│   └── Dockerfile
├── pipeline/                   # Apache Airflow DAGs & ETL scripts
│   ├── dags/
│   │   ├── gmail_sync_dag.py
│   │   ├── bank_statement_dag.py
│   │   └── daily_reconcile_dag.py
│   └── parsers/                # Pandas + PyMuPDF + LLM structured extractors
├── frontend/                   # React + TypeScript + Tailwind + Recharts
│   ├── src/
│   │   ├── pages/              # Overview, Finances, Orders, ScreenTime, AI
│   │   └── components/
│   └── package.json
└── android-companion/          # Kotlin Android project
    └── app/src/main/java/com/lifeiq/
        ├── UsageTrackerService.kt
        ├── PaymentNotificationListener.kt
        └── ApiSyncWorker.kt
```

---

## 8. Key Personal-Mode Tips Before You Start
* **Google OAuth Testing Mode:** Keep your Google Cloud project in *Testing* mode and add your personal Gmail as a Test User. This gives full `gmail.readonly` access for free without CASA security verification (just re-authenticate weekly if refresh tokens expire).
* **Privacy First:** Never send unmasked bank account numbers or full SMS bodies with OTPs to external LLM APIs—filter out OTP messages locally first and mask sensitive digits before extraction.
* **Start Small With Parsers:** Begin with **your own 1–2 primary bank formats** and **3–4 top merchants** (e.g., Swiggy, Zomato, Amazon, Blinkit) rather than trying to support every bank in India on day one.
