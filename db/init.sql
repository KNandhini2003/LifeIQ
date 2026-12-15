-- Create separate Airflow metadata database inside the same Postgres instance
SELECT 'CREATE DATABASE airflow'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow')\gexec

-- Enable pgvector extension on the lifeiq database
\c lifeiq;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Raw incoming payloads for auditability & idempotency
CREATE TABLE IF NOT EXISTS raw_ingestion_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_type VARCHAR(32) NOT NULL, -- SMS, NOTIFICATION, GMAIL, BANK_CSV, BANK_PDF
    external_hash VARCHAR(64) NOT NULL UNIQUE,
    raw_payload JSONB NOT NULL,
    parse_status VARCHAR(24) NOT NULL DEFAULT 'PENDING', -- PENDING, PARSED, UNPARSED, IGNORED
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Combined Transactions + Orders table
CREATE TABLE IF NOT EXISTS transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    amount NUMERIC(12, 2) NOT NULL,
    txn_type VARCHAR(16) NOT NULL CHECK (txn_type IN ('DEBIT', 'CREDIT')),
    merchant_raw VARCHAR(255),
    merchant_clean VARCHAR(255) NOT NULL,
    category VARCHAR(64) NOT NULL DEFAULT 'Uncategorized',
    payment_channel VARCHAR(32) NOT NULL DEFAULT 'UPI', -- UPI, CARD, NETBANKING, ATM, COD, OTHER
    upi_app VARCHAR(32),
    bank_name VARCHAR(64),
    account_last4 VARCHAR(8),
    upi_ref_id VARCHAR(64),
    balance_after NUMERIC(12, 2),
    -- Nullable order fields (only populated for Swiggy, Zomato, Amazon, Blinkit, Flipkart, etc.)
    platform VARCHAR(64),
    order_ref VARCHAR(128),
    order_status VARCHAR(32), -- PLACED, DELIVERED, CANCELLED, RETURNED
    items_json JSONB,
    -- Reconciliation metadata
    sources JSONB NOT NULL DEFAULT '[]'::jsonb,
    txn_time TIMESTAMPTZ NOT NULL,
    is_reconciled BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_transactions_txn_time ON transactions (txn_time DESC);
CREATE INDEX IF NOT EXISTS idx_transactions_upi_ref ON transactions (upi_ref_id) WHERE upi_ref_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_transactions_order_ref ON transactions (order_ref) WHERE order_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_transactions_category ON transactions (category);

-- 3. Android Screen Time / App Usage logs
CREATE TABLE IF NOT EXISTS app_usage_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    usage_date DATE NOT NULL,
    hour_bucket SMALLINT NOT NULL DEFAULT -1, -- -1 for daily aggregate, 0-23 for hourly
    package_name VARCHAR(255) NOT NULL,
    app_label VARCHAR(128) NOT NULL,
    app_category VARCHAR(64) NOT NULL DEFAULT 'Other',
    duration_seconds INTEGER NOT NULL CHECK (duration_seconds >= 0),
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (usage_date, hour_bucket, package_name)
);

-- 4. Recurring Subscriptions & EMIs
CREATE TABLE IF NOT EXISTS subscriptions_emis (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(255) NOT NULL,
    amount NUMERIC(12, 2) NOT NULL,
    billing_cycle VARCHAR(32) NOT NULL DEFAULT 'MONTHLY', -- MONTHLY, QUARTERLY, YEARLY
    next_due_date DATE,
    payment_source VARCHAR(64),
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE', -- ACTIVE, PAUSED, COMPLETED
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 5. Household Inventory & Warranties (linked to transactions when an order has trackable items)
CREATE TABLE IF NOT EXISTS inventory_warranties (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    transaction_id UUID REFERENCES transactions(id) ON DELETE SET NULL,
    item_name VARCHAR(255) NOT NULL,
    purchase_date DATE NOT NULL,
    warranty_expiry DATE,
    invoice_path VARCHAR(512),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Encrypted Integration Secrets (Gmail/Outlook OAuth tokens, PDF passwords, API keys)
CREATE TABLE IF NOT EXISTS integration_secrets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    secret_key VARCHAR(64) NOT NULL UNIQUE,
    encrypted_value TEXT NOT NULL,
    hint VARCHAR(32) NOT NULL DEFAULT 'configured',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7. Stored Uploaded PDF Statements (Google Pay, Bank Statements)
CREATE TABLE IF NOT EXISTS uploaded_documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_type VARCHAR(32) NOT NULL, -- GPAY_PDF, BANK_PDF
    original_filename VARCHAR(255) NOT NULL,
    stored_path VARCHAR(512) NOT NULL,
    file_sha256 VARCHAR(64) NOT NULL UNIQUE,
    page_count INTEGER NOT NULL DEFAULT 0,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 8. Persistent AI Assistant Chat History
CREATE TABLE IF NOT EXISTS ai_chat_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    role VARCHAR(16) NOT NULL CHECK (role IN ('user', 'ai')),
    message_text TEXT NOT NULL,
    highlights_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
