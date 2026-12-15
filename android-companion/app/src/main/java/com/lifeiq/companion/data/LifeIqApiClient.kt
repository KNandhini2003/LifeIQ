package com.lifeiq.companion.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class LifeIqApiClient(private val config: AppConfigStore) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .build()

    private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

    suspend fun syncDevice(payload: DeviceSyncRequest): Result<SyncResult> = withContext(Dispatchers.IO) {
        runCatching {
            val request = Request.Builder()
                .url("${config.backendUrl}/api/v1/ingest/device")
                .addHeader("X-API-Key", config.apiKey)
                .post(payload.toJson().toString().toRequestBody(jsonMediaType))
                .build()

            client.newCall(request).execute().use { response ->
                val rawBody = response.body?.string().orEmpty()
                if (!response.isSuccessful) {
                    error("HTTP ${response.code}: $rawBody")
                }
                val json = JSONObject(rawBody)
                SyncResult(
                    rawLogged = json.optInt("raw_logged"),
                    transactionsCreated = json.optInt("transactions_created"),
                    transactionsMerged = json.optInt("transactions_merged"),
                    usageLogsUpserted = json.optInt("usage_logs_upserted"),
                )
            }
        }
    }

    suspend fun fetchSummary(): Result<DashboardSummary> = withContext(Dispatchers.IO) {
        runCatching {
            val request = Request.Builder()
                .url("${config.backendUrl}/api/v1/analytics/summary")
                .addHeader("X-API-Key", config.apiKey)
                .get()
                .build()

            client.newCall(request).execute().use { response ->
                val rawBody = response.body?.string().orEmpty()
                if (!response.isSuccessful) {
                    error("HTTP ${response.code}: $rawBody")
                }
                val json = JSONObject(rawBody)
                DashboardSummary(
                    totalDebit = json.optString("total_debit", "0"),
                    totalCredit = json.optString("total_credit", "0"),
                    transactionCount = json.optInt("transaction_count", 0),
                    totalScreenTimeSeconds = json.optInt("total_screen_time_seconds", 0),
                )
            }
        }
    }
}
