package com.lifeiq.companion.data

import android.content.Context
import org.json.JSONArray

class LocalQueueStore(context: Context) {
    private val prefs = context.getSharedPreferences("lifeiq_event_queue", Context.MODE_PRIVATE)

    fun enqueueEvent(event: DeviceEventPayload) = synchronized(lock) {
        val current = getPendingEvents().toMutableList()
        current.add(event)
        saveEvents(current)
    }

    fun enqueueEvents(events: List<DeviceEventPayload>) = synchronized(lock) {
        if (events.isEmpty()) return
        val current = getPendingEvents().toMutableList()
        current.addAll(events)
        saveEvents(current)
    }

    fun getPendingEvents(): List<DeviceEventPayload> = synchronized(lock) {
        val raw = prefs.getString("pending_events", "[]") ?: "[]"
        val array = JSONArray(raw)
        val result = ArrayList<DeviceEventPayload>(array.length())
        for (i in 0 until array.length()) {
            result.add(DeviceEventPayload.fromJson(array.getJSONObject(i)))
        }
        return result
    }

    fun removeSentEvents(sentCount: Int) = synchronized(lock) {
        if (sentCount <= 0) return
        val current = getPendingEvents()
        val remaining = if (sentCount >= current.size) emptyList() else current.drop(sentCount)
        saveEvents(remaining)
    }

    var lastSmsTimestampMs: Long
        get() = prefs.getLong("last_sms_ts", 0L)
        set(value) = prefs.edit().putLong("last_sms_ts", value).apply()

    var lastSyncLabel: String
        get() = prefs.getString("last_sync_label", "Never synced") ?: "Never synced"
        set(value) = prefs.edit().putString("last_sync_label", value).apply()

    private fun saveEvents(events: List<DeviceEventPayload>) {
        val arr = JSONArray()
        events.forEach { arr.put(it.toJson()) }
        prefs.edit().putString("pending_events", arr.toString()).apply()
    }

    private companion object {
        val lock = Any()
    }
}
