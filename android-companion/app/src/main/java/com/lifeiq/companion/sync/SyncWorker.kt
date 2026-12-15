package com.lifeiq.companion.sync

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.lifeiq.companion.collectors.SmsCollector
import com.lifeiq.companion.collectors.UsageTracker
import com.lifeiq.companion.data.AppConfigStore
import com.lifeiq.companion.data.DeviceSyncRequest
import com.lifeiq.companion.data.LifeIqApiClient
import com.lifeiq.companion.data.LocalQueueStore
import com.lifeiq.companion.data.SyncResult
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit

object SyncManager {
    private const val PERIODIC_WORK_NAME = "lifeiq_periodic_sync"
    private const val EVENT_WORK_NAME = "lifeiq_debounced_event_sync"
    private const val BATCH_SIZE = 150
    private val syncMutex = Mutex()

    fun schedulePeriodicSync(context: Context) {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()

        val request = PeriodicWorkRequestBuilder<SyncWorker>(30, TimeUnit.MINUTES)
            .setConstraints(constraints)
            .build()

        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            PERIODIC_WORK_NAME,
            ExistingPeriodicWorkPolicy.KEEP,
            request,
        )
    }

    /**
     * Triggers an immediate sync after a 5-second debounce window so a payment notification
     * and its matching bank SMS arriving seconds apart are batched into one API request.
     */
    fun triggerDebouncedEventSync(context: Context) {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()

        val request = OneTimeWorkRequestBuilder<EventOnlySyncWorker>()
            .setInitialDelay(5, TimeUnit.SECONDS)
            .setConstraints(constraints)
            .build()

        WorkManager.getInstance(context).enqueueUniqueWork(
            EVENT_WORK_NAME,
            ExistingWorkPolicy.REPLACE,
            request,
        )
    }

    suspend fun syncNow(
        context: Context,
        includeUsage: Boolean = true,
        fullSmsBackfill: Boolean = false,
    ): Result<SyncResult> = syncMutex.withLock {
        val config = AppConfigStore(context)
        val queue = LocalQueueStore(context)
        val api = LifeIqApiClient(config)

        val usageLogs = withContext(Dispatchers.IO) {
            if (includeUsage || fullSmsBackfill) {
                SmsCollector.collectNewInboxSms(context, queue, fullScan = fullSmsBackfill)
            }
            if (includeUsage) {
                val today = java.time.LocalDate.now()
                UsageTracker.collectTodayUsage(context, today.minusDays(1)) +
                    UsageTracker.collectTodayUsage(context, today)
            } else emptyList()
        }

        val initialPending = queue.getPendingEvents()
        if (!includeUsage && !fullSmsBackfill && initialPending.isEmpty()) {
            return Result.success(SyncResult(0, 0, 0, 0))
        }

        var totalRaw = 0
        var totalCreated = 0
        var totalMerged = 0
        var totalUsage = 0
        var sendUsage = includeUsage

        // Upload pending events in safe chunks of BATCH_SIZE so huge historical backfills never time out.
        do {
            val batch = queue.getPendingEvents().take(BATCH_SIZE)
            if (batch.isEmpty() && !sendUsage) break

            val payload = DeviceSyncRequest(
                deviceId = config.deviceId,
                usageLogs = if (sendUsage) usageLogs else emptyList(),
                events = batch,
            )

            val res = api.syncDevice(payload)
            if (res.isFailure) {
                return res
            }

            val summary = res.getOrThrow()
            totalRaw += summary.rawLogged
            totalCreated += summary.transactionsCreated
            totalMerged += summary.transactionsMerged
            totalUsage += summary.usageLogsUpserted

            queue.removeSentEvents(batch.size)
            sendUsage = false
        } while (queue.getPendingEvents().isNotEmpty())

        val timeStr = LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm"))
        queue.lastSyncLabel =
            "Synced at $timeStr ($totalCreated new, $totalMerged merged)"
        return Result.success(SyncResult(totalRaw, totalCreated, totalMerged, totalUsage))
    }
}

class SyncWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result {
        val res = SyncManager.syncNow(applicationContext, includeUsage = true)
        return if (res.isSuccess) Result.success() else Result.retry()
    }
}

class EventOnlySyncWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result {
        val res = SyncManager.syncNow(applicationContext, includeUsage = false)
        return if (res.isSuccess) Result.success() else Result.retry()
    }
}
