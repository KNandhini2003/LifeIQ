package com.lifeiq.companion.collectors

import android.app.AppOpsManager
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.pm.ApplicationInfo
import android.os.Process
import com.lifeiq.companion.data.UsageLogPayload
import java.time.LocalDate
import java.time.ZoneId

object UsageTracker {
    fun hasUsagePermission(context: Context): Boolean {
        val appOps = context.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
        val mode = appOps.unsafeCheckOpNoThrow(
            AppOpsManager.OPSTR_GET_USAGE_STATS,
            Process.myUid(),
            context.packageName,
        )
        return mode == AppOpsManager.MODE_ALLOWED
    }

    fun collectTodayUsage(context: Context, day: LocalDate = LocalDate.now()): List<UsageLogPayload> {
        if (!hasUsagePermission(context)) return emptyList()

        val usageStatsManager = context.getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
        val pm = context.packageManager
        val zone = ZoneId.systemDefault()
        val today = day
        val startMs = today.atStartOfDay(zone).toInstant().toEpochMilli()
        val endMs = minOf(System.currentTimeMillis(), today.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli())

        val stats = usageStatsManager.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, startMs, endMs)
            ?: return emptyList()

        val aggregatedMs = HashMap<String, Long>()
        for (item in stats) {
            if (item.firstTimeStamp < startMs || item.firstTimeStamp >= endMs) continue
            if (item.totalTimeInForeground <= 1000L) continue
            aggregatedMs[item.packageName] = (aggregatedMs[item.packageName] ?: 0L) + item.totalTimeInForeground
        }

        val todayStr = today.toString()
        val results = ArrayList<UsageLogPayload>()

        for ((pkg, totalMs) in aggregatedMs) {
            if (pkg == context.packageName) continue
            val appInfo = runCatching { pm.getApplicationInfo(pkg, 0) }.getOrNull() ?: continue
            val isSystemCore = (appInfo.flags and ApplicationInfo.FLAG_SYSTEM) != 0 &&
                (appInfo.flags and ApplicationInfo.FLAG_UPDATED_SYSTEM_APP) == 0 &&
                pkg !in setOf("com.google.android.youtube", "com.android.chrome")
            if (isSystemCore) continue

            val label = pm.getApplicationLabel(appInfo).toString()
            val seconds = (totalMs / 1000L).toInt()
            if (seconds > 0) {
                results.add(
                    UsageLogPayload(
                        usageDate = todayStr,
                        hourBucket = -1,
                        packageName = pkg,
                        appLabel = label,
                        durationSeconds = seconds,
                        snapshotAt = java.time.Instant.now().toString(),
                        timeZone = zone.id,
                    )
                )
            }
        }
        return results.sortedByDescending { it.durationSeconds }
    }
}
