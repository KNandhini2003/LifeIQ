-- Run once on an empty PostgreSQL database.
BEGIN;
CREATE TABLE lifeiq_configuration (
 config_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 config_group text NOT NULL, scope_id text NOT NULL, config_key text NOT NULL,
 config_value jsonb NOT NULL, version integer NOT NULL DEFAULT 1,
 is_encrypted boolean NOT NULL DEFAULT false, is_active boolean NOT NULL DEFAULT true,
 description text, created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now(),
 UNIQUE(config_group,scope_id,config_key)
);

CREATE TABLE lifeiq_audit_log (
 audit_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), batch_id uuid NOT NULL,
 event_type text NOT NULL, source_type text NOT NULL, scope_id text NOT NULL,
 trigger_type text NOT NULL, attempt_number int NOT NULL, status text NOT NULL,
 started_at timestamptz DEFAULT clock_timestamp(), completed_at timestamptz,
 counts jsonb NOT NULL DEFAULT '{}', error_message text, metadata jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON lifeiq_audit_log(started_at DESC);
CREATE INDEX ON lifeiq_audit_log(batch_id);

CREATE TABLE lifeiq_transaction_stage (
 transaction_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 transaction_date timestamptz NOT NULL, amount numeric(18,2) NOT NULL CHECK(amount>0),
 currency text NOT NULL, transaction_type text NOT NULL CHECK(transaction_type IN ('CREDIT','DEBIT')),
 transaction_status text NOT NULL, transaction_nature text NOT NULL,
 merchant_name text NOT NULL, description text, category text, sub_category text,
 payment_method text, bank_name text, account_identifier text, reference_number text,
 is_self_transfer boolean DEFAULT false, is_recurring boolean DEFAULT false,
 is_verified boolean DEFAULT false, classification_version int NOT NULL,
 metadata jsonb NOT NULL DEFAULT '{}', created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now()
);
CREATE INDEX ON lifeiq_transaction_stage(reference_number);
CREATE INDEX ON lifeiq_transaction_stage(transaction_date DESC);
CREATE INDEX ON lifeiq_transaction_stage(amount, currency, transaction_date);

CREATE TABLE lifeiq_transaction_raw (
 raw_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), batch_id uuid NOT NULL,
 source_type text NOT NULL, source_scope text NOT NULL, source_identifier text NOT NULL,
 raw_payload jsonb NOT NULL, file_ref text, file_checksum text, record_locator text,
 record_hash text NOT NULL, received_at timestamptz, created_at timestamptz DEFAULT now(),
 processing_status text NOT NULL DEFAULT 'PENDING', error_message text, processed_at timestamptz,
 parser_version text, decision jsonb, transaction_id uuid REFERENCES lifeiq_transaction_stage,
 UNIQUE(source_type,source_scope,source_identifier)
);
CREATE INDEX ON lifeiq_transaction_raw(transaction_id);
CREATE INDEX ON lifeiq_transaction_raw(processing_status);

CREATE TABLE lifeiq_daily_usage_stage (
 usage_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), device_id text NOT NULL,
 usage_date date NOT NULL, time_zone text NOT NULL, package_name text NOT NULL,
 app_name text NOT NULL, app_category text, usage_seconds bigint NOT NULL CHECK(usage_seconds>=0),
 open_count int CHECK(open_count>=0), last_used_at timestamptz, snapshot_at timestamptz NOT NULL,
 created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now(),
 UNIQUE(device_id,usage_date,package_name)
);

CREATE VIEW lifeiq_transaction_view AS
WITH evidence AS (
 SELECT transaction_id,count(*) source_count FROM lifeiq_transaction_raw
 WHERE transaction_id IS NOT NULL GROUP BY transaction_id
), localised AS (
 SELECT t.*,coalesce(e.source_count,0) source_count,
 (transaction_date AT TIME ZONE (c.config_value->>'timezone'))::date local_date,
 c.config_value->'categories'->t.category category_label,
 transaction_status='SETTLED' AND NOT is_self_transfer eligible
 FROM lifeiq_transaction_stage t LEFT JOIN evidence e USING(transaction_id)
 JOIN lifeiq_configuration c ON c.config_group='settings' AND c.scope_id='global' AND c.config_key='policy'
)
SELECT l.*, date_trunc('week',local_date)::date week_start,
 date_trunc('month',local_date)::date month_start, to_char(local_date,'Dy') weekday,
 extract(isodow FROM local_date)>5 is_weekend,
 extract(year FROM local_date - interval '3 months') financial_year_start,
 CASE WHEN transaction_type='CREDIT' THEN amount ELSE -amount END signed_amount,
 CASE WHEN eligible AND transaction_nature='INCOME' THEN amount ELSE 0 END income_amount,
 CASE WHEN eligible AND transaction_nature='EXPENSE' THEN amount
      WHEN eligible AND transaction_nature='REFUND' THEN -amount ELSE 0 END expense_amount
FROM localised l;

CREATE VIEW lifeiq_daily_usage_view AS
WITH daily AS (
 SELECT u.*,sum(usage_seconds) OVER (PARTITION BY device_id,usage_date) device_seconds
 FROM lifeiq_daily_usage_stage u
)
SELECT d.*,round(d.usage_seconds/60.0,2) minutes,
 round(100.0*d.usage_seconds/nullif(device_seconds,0),2) share_percent,
 d.usage_seconds-p.usage_seconds change_seconds
FROM daily d LEFT JOIN lifeiq_daily_usage_stage p
 ON p.device_id=d.device_id AND p.package_name=d.package_name AND p.usage_date=d.usage_date-1;
COMMIT;
