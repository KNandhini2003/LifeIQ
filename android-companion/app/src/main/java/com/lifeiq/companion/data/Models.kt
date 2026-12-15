package com.lifeiq.companion.data

import org.json.JSONArray
import org.json.JSONObject

data class UsageLogPayload(
    val usageDate: String,
    val hourBucket: Int,
    val packageName: String,
    val appLabel: String,
    val durationSeconds: Int,
    val snapshotAt: String = java.time.Instant.now().toString(),
    val timeZone: String = java.time.ZoneId.systemDefault().id,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("usage_date", usageDate)
        put("snapshot_at", snapshotAt)
        put("time_zone", timeZone)
        put("hour_bucket", hourBucket)
        put("package_name", packageName)
        put("app_label", appLabel)
        put("duration_seconds", durationSeconds)
    }
}

data class DeviceEventPayload(
    val source: String, // "SMS" | "NOTIFICATION"
    val senderOrApp: String,
    val title: String?,
    val body: String,
    val eventTimeIso: String,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("source", source)
        put("sender_or_app", senderOrApp)
        if (title != null) put("title", title) else put("title", JSONObject.NULL)
        put("body", body)
        put("event_time", eventTimeIso)
    }

    companion object {
        fun fromJson(obj: JSONObject): DeviceEventPayload = DeviceEventPayload(
            source = obj.getString("source"),
            senderOrApp = obj.getString("sender_or_app"),
            title = if (obj.isNull("title")) null else obj.optString("title"),
            body = obj.getString("body"),
            eventTimeIso = obj.getString("event_time"),
        )
    }
}

data class DeviceSyncRequest(
    val deviceId: String,
    val usageLogs: List<UsageLogPayload>,
    val events: List<DeviceEventPayload>,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("device_id", deviceId)
        put("usage_logs", JSONArray().apply { usageLogs.forEach { put(it.toJson()) } })
        put("events", JSONArray().apply { events.forEach { put(it.toJson()) } })
    }
}

data class SyncResult(
    val rawLogged: Int,
    val transactionsCreated: Int,
    val transactionsMerged: Int,
    val usageLogsUpserted: Int,
)

data class DashboardSummary(
    val totalDebit: String,
    val totalCredit: String,
    val transactionCount: Int,
    val totalScreenTimeSeconds: Int,
)
