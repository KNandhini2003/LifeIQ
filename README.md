# LifeIQ

A single-owner, local dashboard for financial transactions and daily Android usage. The [project plan](lifeiq_project_plan.md) describes the data model. The live schema is in [db/init.sql](db/init.sql).

## Run locally on Windows

Start Docker Desktop and run these commands in PowerShell from this directory.

```powershell
.\setup.ps1
docker compose up -d --build --wait
```

Open [LifeIQ](http://localhost:5173). Enter the contents of `secrets/next_owner.txt`. Keep this key private. The dashboard holds it in memory until you lock or reload the page. The generator creates missing keys only. Keep a secure backup of the master key alongside separate backups of the PostgreSQL and archive volumes.

Compose uses project `lifeiq-next` and a fresh database. It does not import old tables. PostgreSQL and Airflow have no host ports. The API and Vite dashboard bind to loopback. This development setup is intended for a trusted computer. Do not expose the development server or send keys over a public network.

## First import

1. Check **Settings** for your reporting time zone and currency before importing. The app treats imported amounts as being in the configured currency. It does not convert currencies.
2. In **Data management**, choose Google Pay PDF, bank PDF or bank CSV. Use the same account alias each time. Original files and source payloads are encrypted. Normalized data, audit scopes and ordinary settings are readable in PostgreSQL. Keep tokens and passwords in the credential form.
3. CSV files need a date, narration or description, and either debit/credit columns or amount plus type. PDF extraction expects selectable text with date-led transaction blocks. Check a sample against your statement before importing a long history. Scans and unfamiliar bank layouts may require CSV instead.
4. **Transactions** opens the evidence and corrections for each merchant. In **Data management**, unresolved source rows can be retried, linked using an existing transaction UUID, or admitted separately when genuinely distinct. File retries use the saved bank password.
5. **Overview** reports classified income and expense by month and currency. Check excluded and unclassified records before relying on totals.

## Rules and integrations

- [defaults.json](backend/defaults.json) seeds the initial policy once. Edit the active policy in Settings. Rules match keywords in order and require a compatible payment direction. Keep category IDs stable when renaming labels. Save first, then explicitly select **Reclassify history** to apply the saved rules to previous payments. Replay preserves transaction IDs and skips manual corrections. It does not redo reconciliation.
- Register `http://localhost:5173/api/v1/oauth/google/callback` with your Google OAuth client. Match `PUBLIC_URL` to the frontend origin if you change ports. Save the client ID and client secret in Settings, connect Google, return to the dashboard and unlock again. For a historical range, select both dates under Data management. For incremental sync, leave both blank.
- Scheduled Gmail collection starts disabled. Enable daily sync and set the local time and query. For account-specific schedules, copy the complete `gmail` object under `accounts` using the address as the key. Airflow polls for due accounts using `POLL_CRON`. Its single scheduler keeps separate SQLite metadata. Each account advances its cursor only on a successful database commit. Check **Audit logs** for counts and errors.
- Build the [Android companion](android-companion/README.md) with `android-companion\gradlew.bat -p android-companion :app:assembleDebug`. Use `secrets/next_device.txt` on the device. With USB debugging and a trusted computer, use `adb reverse tcp:8000 tcp:8000` and set the backend to `http://127.0.0.1:8000`. Grant only the permissions you need. The device key allows event submission and aggregate summary access. To disable a source for a device, set its device ID under `devices` to an object such as `{"sms":true,"usage":false}`.
- AI chat, recommendations, subscriptions as a standalone module, and inventory are outside this version.

## Verification

```powershell
docker compose -f compose.test.yml up --build --exit-code-from test
docker compose -f compose.test.yml down
docker compose exec -T frontend npm run build
docker compose exec -T airflow airflow dags list-runs -d lifeiq_gmail_sync
```

The test stack uses an isolated network, synthetic data, temporary PostgreSQL storage and mocked Gmail responses. Never point the tests at a personal database.
