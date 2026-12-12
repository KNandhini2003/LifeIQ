package com.lifeiq.companion.collectors

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.provider.Settings
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import com.lifeiq.companion.data.DeviceEventPayload
import com.lifeiq.companion.data.LocalQueueStore
import com.lifeiq.companion.sync.SyncManager
import java.time.Instant

class PaymentNotificationListener : NotificationListenerService() {
    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        sbn ?: return
        val pkg = sbn.packageName ?: return
        if (!PrivacyFilters.isAllowedNotificationPackage(pkg)) return

        val extras = sbn.notification.extras ?: return
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()?.trim()
        val bigText = extras.getCharSequence(Notification.EXTRA_BIG_TEXT)?.toString()?.trim()
        val bodyText = bigText ?: extras.getCharSequence(Notification.EXTRA_TEXT)?.toString()?.trim().orEmpty()
        val combined = "${title.orEmpty()} $bodyText".trim()

        if (combined.isEmpty() || !PrivacyFilters.shouldForwardMessage(combined)) return

        val queueStore = LocalQueueStore(applicationContext)
        queueStore.enqueueEvent(
            DeviceEventPayload(
                source = "NOTIFICATION",
                senderOrApp = pkg,
                title = title,
                body = bodyText,
                eventTimeIso = Instant.ofEpochMilli(sbn.postTime).toString(),
            )
        )
        SyncManager.triggerDebouncedEventSync(applicationContext)
    }

    companion object {
        fun isEnabled(context: Context): Boolean {
            val flat = Settings.Secure.getString(context.contentResolver, "enabled_notification_listeners")
                ?: return false
            val target = ComponentName(context, PaymentNotificationListener::class.java).flattenToString()
            return flat.split(":").any { it.equals(target, ignoreCase = true) }
        }
    }
}
