package com.lifeiq.companion.data

import android.content.Context
import android.os.Build

class AppConfigStore(context: Context) {
    private val prefs = context.getSharedPreferences("lifeiq_config", Context.MODE_PRIVATE)

    var backendUrl: String
        get() = prefs.getString("backend_url", "http://10.0.2.2:8000") ?: "http://10.0.2.2:8000"
        set(value) = prefs.edit().putString("backend_url", value.trimEnd('/')).apply()

    var frontendUrl: String
        get() = prefs.getString("frontend_url", "http://10.0.2.2:5173") ?: "http://10.0.2.2:5173"
        set(value) = prefs.edit().putString("frontend_url", value.trimEnd('/')).apply()

    var apiKey: String
        get() = prefs.getString("api_key", "change-me-to-a-random-secret") ?: "change-me-to-a-random-secret"
        set(value) = prefs.edit().putString("api_key", value.trim()).apply()

    val deviceId: String
        get() = "${Build.MANUFACTURER}-${Build.MODEL}".replace(" ", "_").lowercase()
}
