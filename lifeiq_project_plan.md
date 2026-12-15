# LifeIQ — Personal transactions and daily app usage

LifeIQ is a self-hosted dashboard for answering two questions. Where did my money go, and how did I spend my screen time? The first release brings historical records and new events into the same pipeline. Every reported transaction should be traceable to its sources.

**Status** — The local implementation uses a fresh PostgreSQL database. Follow the [setup and import guide](README.md) to reload records. No migration from the earlier schema is required. Verify your own bank statement layout, Gmail account and Android permissions before relying on the totals.

The implementation uses psycopg and [the SQL schema](db/init.sql) directly. Original files and raw payloads are encrypted. Historical reclassification uses a temporary table and keeps existing payment IDs and manual choices. It preserves previous reconciliation decisions. The Android client sends current and previous day snapshots. The financial database is independent of Airflow's local scheduler metadata.

## Project-wide rule — no hardcoded business rules or deployment settings

An owner must be able to change business behavior through Settings without editing code, rebuilding containers or redeploying. Values and merchants in this document are examples only.

- Store editable category hierarchies, merchant aliases, match priorities, salary and recurrence criteria, reconciliation tolerances, review thresholds and manual overrides in `lifeiq_configuration`. Parsers and dashboards must use the same definitions. Use stable IDs so renaming a category preserves its history.
- Configure schedules, time zones, currencies, filters, retry limits, retention and reporting periods through Settings. If AI classification is enabled later, configure the provider, model, allowed categories and review policy there too.
- Supply deployment addresses, ports and database names through deployment configuration. Load bootstrap secrets from protected secret storage. Never fall back to placeholder credentials. Keep authorization and validation safeguards enforced in code.
- Validate and version settings before activation. Audit changes without logging secrets. Record the rule version used for each classification. Apply changes prospectively unless the owner explicitly requests historical reprocessing. Preserve manual corrections.
- If classification rules are missing or ambiguous, retain the record for review. If required credentials are missing, keep the affected integration disabled and report the configuration error.

**Acceptance check** — Change a salary rule, rename a category and reschedule Gmail through Settings. Verify the next run uses the changes without a restart, earlier classifications stay intact and the audit log identifies the active configuration version.

## 1. Architecture

```text
Google Pay exports ─┐
Bank statements ────┤
SMS history/events ─┼─► lifeiq_transaction_raw ─► lifeiq_transaction_stage ─► lifeiq_transaction_view
Gmail receipts ─────┘                                                              │
                                                                                   ▼
                                                                          FastAPI → React
                                                                                   ▲
Android daily totals ───────────────────────────► lifeiq_daily_usage_stage ─► lifeiq_daily_usage_view

lifeiq_configuration supplies settings and per-account sync state.
lifeiq_audit_log records imports, scheduled jobs, device events and retries.
```

The initial scope uses **five PostgreSQL tables and two ordinary views**. FastAPI handles ingestion and serves the dashboard. Airflow schedules Gmail checks. The Android companion sends authorized SMS events and usage totals. Docker Compose runs the local services.

| Object | Type | One row represents |
|---|---|---|
| `lifeiq_transaction_raw` | Table | One source record, before business rules |
| `lifeiq_transaction_stage` | Table | One reconciled financial transaction |
| `lifeiq_transaction_view` | View | One transaction with reporting fields |
| `lifeiq_daily_usage_stage` | Table | One app on one device for one local day |
| `lifeiq_daily_usage_view` | View | One daily app total with comparison metrics |
| `lifeiq_configuration` | Table | One setting for a global, account or device scope |
| `lifeiq_audit_log` | Table | One execution attempt or device event |

## 2. Historical imports and ongoing collection

| Source | Historical load | Ongoing collection |
|---|---|---|
| Google Pay | Import an export and validate its format | Import subsequent exports on demand |
| Bank statements | Upload PDFs for previous months | Upload new PDFs or process Gmail attachments |
| SMS | Import authorized message history | Android submits each new eligible message to FastAPI |
| Gmail | Backfill a selected date range per account | Check daily at the time configured in Settings |
| App usage | Import available Android daily totals | Sync daily and accept corrections for previous days |

Give each import a `batch_id` and each attempt an audit entry. Backfills and live events use the same parsing and matching rules. Rerunning an import must leave financial totals unchanged.

### Gmail scheduling and recovery

1. In Settings, connect an account and choose whether sync is enabled, the local run time, time zone and receipt filters. Default to one daily run in `Asia/Kolkata`. Allow a manual sync.
2. [The Gmail DAG](pipeline/dags/gmail_sync_dag.py) periodically checks for accounts due to run. The backend applies the schedule, shares ingestion logic with manual runs and locks each account during sync.
3. Fetch all pages since the last successful cursor. Identify messages and attachments by account, message ID and part ID. Record each attempt, including runs with zero results.
4. Advance the account cursor only after every fetched record is durably stored or confirmed as already present. Keep historical backfills independent of the live cursor.
5. On a fetch or storage failure, retain the previous cursor and retry safely. Once stored, failed parses can be retried locally without downloading the messages again.

## 3. Transactions

### Raw records

Preserve the original input before cleaning. Keep source content immutable and update only processing metadata and links. Retain original PDFs and exports in protected storage with a checksum. JSONB is useful for structured data but cannot guarantee byte-for-byte preservation.

| Fields | Purpose |
|---|---|
| `raw_id` UUID primary key, `batch_id` UUID | Identify the record and its first import |
| `source_type`, `source_scope`, `source_identifier` | Identify the provider, account or device, and source record |
| `raw_payload` JSONB, `raw_text` TEXT | Preserve structured input and original message or extracted text |
| `file_ref`, `file_checksum`, `record_locator` | Locate the original file and its page, row or attachment |
| `record_hash`, `received_at`, `created_at` | Detect repeat deliveries and distinguish source time from ingestion time |
| `processing_status`, `error_message`, `processed_at`, `parser_version` | Track pending, successful, failed, ignored or reviewable records |
| `transaction_id` UUID, nullable | Link multiple source records to one stage transaction |

Enforce uniqueness on source type, scope and stable source identifier. When an export lacks a record ID, derive one from the file checksum and row position. Preserve distinct identical-looking rows. Keep the original file even if extraction fails and record a retryable failure. For a statement with many payments, create one raw record per extracted entry with a shared file reference.

### Stage and reconciliation

Use a stable UUID `transaction_id` as the primary key. Store the following normalized fields.

| Group | Fields |
|---|---|
| Financial facts | `transaction_date` TIMESTAMPTZ, positive `amount` NUMERIC(18,2), `currency`, `transaction_type` (credit or debit), `transaction_status` |
| Payment details | `reference_number`, `payment_method`, `bank_name`, masked `account_identifier` |
| Classification | `merchant_name`, `description`, `category`, `sub_category`, `is_self_transfer`, `is_recurring` |
| Review and lineage | `is_verified`, `metadata` JSONB, `created_at`, `updated_at` |

**Example** — A ₹250 Swiggy payment appears in Google Pay, a bank PDF, an SMS and a Gmail receipt. Preserve all four raw records. When the evidence agrees, link them to one stage transaction. The dashboard counts ₹250 once and shows four supporting records.

- Match a UTR or bank reference against compatible account, currency, amount and direction. Flag conflicting evidence for review.
- Without a reliable reference, compare merchant, account, amount and time. Hold ambiguous matches for review. Equal amounts alone never establish a match.
- Prefer bank statements for settled amounts and use receipts for merchant and order details. An order confirmation alone does not establish payment.
- Preserve manual corrections and match decisions in raw processing metadata or scoped configuration rules so replay can reproduce them. Rebuild into a temporary stage, compare totals and preserve existing transaction IDs before switching over.
- Index stage dates and account/reference lookups, plus raw transaction links and pending records. Add a mapping table only if individual source records need to link to multiple payments.

### Reporting view

Expose transaction details, local date, week, month, weekday, weekend flag, Indian financial year (April–March), signed amount, income, expense and source count. Aggregate raw links by transaction ID before joining so multiple sources cannot multiply amounts.

Exclude failed payments and self-transfers from income and expense totals. Offset linked refunds against spending and avoid counting both a reversal and a reversed payment. Keep currencies separate. Start with an ordinary view for immediate updates. Consider materializing expensive summaries only after measuring query latency and defining a refresh schedule.

## 4. Daily app usage

The Android companion sends cumulative daily totals. Store `usage_id`, `device_id`, `usage_date`, `time_zone`, `package_name`, `app_name`, `app_category`, `usage_seconds`, optional `open_count`, `last_used_at`, `snapshot_at`, `created_at` and `updated_at`.

Use a unique constraint on `(device_id, usage_date, package_name)`. Replace totals only when a newer snapshot arrives. Never add two cumulative snapshots together. Reject negative durations and distinguish missing days from measured zero usage.

The view supplies minutes, daily device totals, share by app and change from the previous calendar day. The dashboard can group by week, month or category. Add raw usage events only if hourly analysis, session history or replay becomes necessary.

## 5. Settings and audit history

### Configuration

Use `config_id` as the primary key and enforce uniqueness on `(config_group, scope_id, config_key)`. Use a non-null global scope for shared settings. Store `config_value` JSONB, `is_encrypted`, `is_active`, `description`, `created_at` and `updated_at`.

| Group | Settings |
|---|---|
| General | Reporting time zone and default currency |
| Gmail account | Enabled flag, daily run time, time zone, filters, encrypted OAuth credentials, sync cursor and last success |
| Bank and Google Pay | Import preferences and encrypted statement passwords |
| Android device | SMS ingestion permission, usage sync preference and last sync |

Encrypt credentials before writing them. Keep the master key outside PostgreSQL in Docker secrets. Return masked status to the UI. Require authorization for financial data, imports, device events, settings and audit history.

### Audit log

Record `audit_id`, `batch_id`, `event_type`, `source_type`, `scope_id`, `trigger_type`, `attempt_number`, `status`, `started_at`, `completed_at`, sanitized `error_message` and limited `metadata`. Derive duration from timestamps.

Track received, inserted, updated, duplicate, ignored, pending review and failed counts. Distinguish raw insert counts from stage changes. A new Gmail receipt can update an existing payment without creating another expense.

| Event | Trigger | Audit behavior |
|---|---|---|
| SMS received | Device event | Record each delivery, including duplicates and failures |
| Gmail sync | Scheduled or manual | Record each account attempt, including empty runs |
| Statement or export import | Manual or Gmail attachment | Record file reference, row counts and partial failures |
| Usage sync | Device event | Record updated and stale snapshots |
| Reprocessing | Manual or retry | Link attempts to the original batch |

Use running, success, partial, failed and skipped statuses. Commit failure records even when a data write rolls back. Exclude message bodies, OAuth tokens, passwords and full account details from logs.

## 6. Delivery plan and acceptance checks

1. **Initialize a fresh database.** Define the five tables and two views in [db/init.sql](db/init.sql) and align the backend models with them. Configure settings, reconnect Gmail and authorize the Android companion. Reupload Google Pay exports and bank PDFs, then backfill Gmail and available SMS history. Verify totals against the original statements. Previous manual corrections, settings and audit history will not carry over.
2. **Build the transaction pipeline.** Import historical samples from all four sources. Verify that importing twice gives identical totals, four matching records count once, and two legitimate equal-value payments remain distinct.
3. **Connect automation and audit history.** Test an interrupted Gmail run, a retry, a disabled account and a repeated SMS event. Verify cursor recovery and audit entries for every attempt.
4. **Add daily usage.** Send the same snapshot twice, followed by an older snapshot and a newer correction. Verify that only the newest total appears.
5. **Switch the dashboard to the views.** Provide Overview, Transactions, App Usage, Data Management, Audit Logs and Settings. Verify monthly totals against a known statement and test authorized access to source details.

## 7. Future scope

Defer AI chat and recommendations until transaction reconciliation is reliable. Future recommendations can reference stable transaction IDs and user preferences. Revisit subscriptions, inventory, warranties and cross-domain analysis separately when there is a concrete use case.
