package com.lifeiq.companion.data

import android.content.Context
import java.util.UUID

class AppConfigStore(context: Context) {
    private val prefs = context.getSharedPreferences("lifeiq_config", Context.MODE_PRIVATE)

    var backendUrl: String
        get() = prefs.getString("backend_url", "") ?: ""
        set(value) = prefs.edit().putString("backend_url", value.trimEnd('/')).apply()

    var frontendUrl: String
        get() = prefs.getString("frontend_url", "") ?: ""
        set(value) = prefs.edit().putString("frontend_url", value.trimEnd('/')).apply()

    var apiKey: String
        get() = prefs.getString("api_key", "") ?: ""
        set(value) = prefs.edit().putString("api_key", value.trim()).apply()

    val deviceId: String = synchronized(AppConfigStore::class.java) {
        prefs.getString("installation_id", null) ?: UUID.randomUUID().toString().also {
            prefs.edit().putString("installation_id", it).apply()
        }
    }
}
