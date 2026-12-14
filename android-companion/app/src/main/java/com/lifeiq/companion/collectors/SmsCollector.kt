package com.lifeiq.companion.collectors

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.provider.Telephony
import androidx.core.content.ContextCompat
import com.lifeiq.companion.data.DeviceEventPayload
import com.lifeiq.companion.data.LocalQueueStore
import com.lifeiq.companion.sync.SyncManager
import java.time.Instant

object SmsCollector {
    fun hasSmsPermission(context: Context): Boolean {
        return ContextCompat.checkSelfPermission(context, Manifest.permission.READ_SMS) ==
            PackageManager.PERMISSION_GRANTED
    }

    fun collectNewInboxSms(
        context: Context,
        queueStore: LocalQueueStore,
        fullScan: Boolean = false,
    ): Int {
        if (!hasSmsPermission(context)) return 0

        val now = System.currentTimeMillis()
        // On first run, scan the last 7 days; when fullScan=true, scan the entire SMS inbox from 0L.
        val lastTs = if (fullScan) {
            0L
        } else {
            queueStore.lastSmsTimestampMs.let {
                if (it > 0L) it else now - 7L * 24L * 60L * 60L * 1000L
            }
        }

        val projection = arrayOf(
            Telephony.Sms.ADDRESS,
            Telephony.Sms.BODY,
            Telephony.Sms.DATE,
        )
        val selection = "${Telephony.Sms.DATE} > ?"
        val selectionArgs = arrayOf(lastTs.toString())
        val sortOrder = "${Telephony.Sms.DATE} ASC"

        val collected = ArrayList<DeviceEventPayload>()
        var newestTs = lastTs

        context.contentResolver.query(
            Telephony.Sms.Inbox.CONTENT_URI,
            projection,
            selection,
            selectionArgs,
            sortOrder,
        )?.use { cursor ->
            val addrIdx = cursor.getColumnIndexOrThrow(Telephony.Sms.ADDRESS)
            val bodyIdx = cursor.getColumnIndexOrThrow(Telephony.Sms.BODY)
            val dateIdx = cursor.getColumnIndexOrThrow(Telephony.Sms.DATE)

            while (cursor.moveToNext()) {
                val sender = cursor.getString(addrIdx).orEmpty()
                val body = cursor.getString(bodyIdx).orEmpty()
                val dateMs = cursor.getLong(dateIdx)
                if (dateMs > newestTs) newestTs = dateMs

                // In fullScan mode, load all non-OTP SMS into raw_ingestion_logs as-is so Stage handles parsing.
                val accept = if (fullScan) {
                    body.isNotBlank() && !PrivacyFilters.isOtpOrPromo(body)
                } else {
                    PrivacyFilters.shouldForwardMessage(body)
                }
                if (accept) {
                    collected.add(
                        DeviceEventPayload(
                            source = "SMS",
                            senderOrApp = sender,
                            title = null,
                            body = body,
                            eventTimeIso = Instant.ofEpochMilli(dateMs).toString(),
                        )
                    )
                }
            }
        }

        if (collected.isNotEmpty()) {
            queueStore.enqueueEvents(collected)
        }
        queueStore.lastSmsTimestampMs = newestTs
        return collected.size
    }
}

class SmsBroadcastReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        val messages = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return
        val queueStore = LocalQueueStore(context.applicationContext)
        var addedAny = false

        for (msg in messages) {
            val sender = msg.originatingAddress.orEmpty()
            val body = msg.messageBody.orEmpty()
            if (!PrivacyFilters.shouldForwardMessage(body)) continue

            val ts = msg.timestampMillis.takeIf { it > 0L } ?: System.currentTimeMillis()
            queueStore.enqueueEvent(
                DeviceEventPayload(
                    source = "SMS",
                    senderOrApp = sender,
                    title = null,
                    body = body,
                    eventTimeIso = Instant.ofEpochMilli(ts).toString(),
                )
            )
            addedAny = true
            if (ts > queueStore.lastSmsTimestampMs) {
                queueStore.lastSmsTimestampMs = ts
            }
        }

        if (addedAny) {
            SyncManager.triggerDebouncedEventSync(context.applicationContext)
        }
    }
}
