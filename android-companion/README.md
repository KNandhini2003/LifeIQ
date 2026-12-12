# LifeIQ Android Companion App

Kotlin + Jetpack Compose companion app that captures personal screen time, bank/UPI SMS, and payment/order notifications on your Android device and syncs them securely to your FastAPI backend.

## Technologies Used
- **Language:** Kotlin 2.0
- **UI:** Jetpack Compose (Material 3) + embedded `WebView` for the full React dashboard
- **Screen Time API:** `UsageStatsManager`
- **Real-Time Alerts:** `NotificationListenerService` (strictly whitelisted to UPI, bank, food, and e-commerce apps) + `READ_SMS` / `SmsBroadcastReceiver` (with local OTP/promo filtering)
- **Background Sync:** `WorkManager` (periodic 30-minute sync + manual "Sync Now")
- **Networking:** `OkHttp` + `Coroutines` (`POST /api/v1/ingest/device`, `GET /api/v1/analytics/summary`)

## How to Run & Sideload
1. Open `d:\Job 2027\github\LifeIQ\android-companion` in **Android Studio**.
2. Let Gradle sync (minSdk 26 / Android 8.0+, targetSdk 35).
3. Run on an emulator or plug in your Android phone with **USB Debugging** enabled and click **Run** (no Play Store upload needed).
4. In the app's **Home** tab, enable the 3 permissions (**READ_SMS**, **UsageStats**, **Notification Access**).
5. In the **Settings** tab, enter your PC's LAN IP or Tailscale IP (e.g., `http://192.168.1.10:8000`) and your `LIFEIQ_API_KEY`.
