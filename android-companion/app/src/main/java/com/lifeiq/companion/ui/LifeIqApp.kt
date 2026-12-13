package com.lifeiq.companion.ui

import android.annotation.SuppressLint
import android.content.Intent
import android.provider.Settings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Dashboard
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import com.lifeiq.companion.collectors.PaymentNotificationListener
import com.lifeiq.companion.collectors.SmsCollector
import com.lifeiq.companion.collectors.UsageTracker
import com.lifeiq.companion.data.AppConfigStore
import com.lifeiq.companion.data.DashboardSummary
import com.lifeiq.companion.data.LifeIqApiClient
import com.lifeiq.companion.data.LocalQueueStore
import com.lifeiq.companion.sync.SyncManager
import kotlinx.coroutines.launch

private val LifeIqColors = darkColorScheme(
    primary = Color(0xFF10B981),
    secondary = Color(0xFF06B6D4),
    background = Color(0xFF0B1120),
    surface = Color(0xFF111827),
)

@Composable
fun LifeIqApp(onRequestSmsPermission: () -> Unit) {
    MaterialTheme(colorScheme = LifeIqColors) {
        val context = LocalContext.current
        val config = remember { AppConfigStore(context) }
        val queue = remember { LocalQueueStore(context) }
        val api = remember { LifeIqApiClient(config) }
        val scope = rememberCoroutineScope()

        var selectedTab by remember { mutableIntStateOf(0) }
        var summary by remember { mutableStateOf<DashboardSummary?>(null) }
        var statusMessage by remember { mutableStateOf(queue.lastSyncLabel) }
        var isSyncing by remember { mutableStateOf(false) }

        val refreshSummary: () -> Unit = {
            scope.launch {
                api.fetchSummary().onSuccess { summary = it }
            }
        }

        LaunchedEffect(Unit) { refreshSummary() }

        Scaffold(
            bottomBar = {
                NavigationBar {
                    NavigationBarItem(
                        selected = selectedTab == 0,
                        onClick = { selectedTab = 0 },
                        icon = { androidx.compose.material3.Icon(Icons.Default.Home, contentDescription = "Home") },
                        label = { Text("Home") },
                    )
                    NavigationBarItem(
                        selected = selectedTab == 1,
                        onClick = { selectedTab = 1 },
                        icon = { androidx.compose.material3.Icon(Icons.Default.Dashboard, contentDescription = "Dashboard") },
                        label = { Text("Dashboard") },
                    )
                    NavigationBarItem(
                        selected = selectedTab == 2,
                        onClick = { selectedTab = 2 },
                        icon = { androidx.compose.material3.Icon(Icons.Default.Settings, contentDescription = "Settings") },
                        label = { Text("Settings") },
                    )
                }
            }
        ) { innerPadding ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding)
            ) {
                when (selectedTab) {
                    0 -> HomeScreen(
                        summary = summary,
                        statusMessage = statusMessage,
                        pendingCount = queue.getPendingEvents().size,
                        isSyncing = isSyncing,
                        hasSms = SmsCollector.hasSmsPermission(context),
                        hasUsage = UsageTracker.hasUsagePermission(context),
                        hasNotif = PaymentNotificationListener.isEnabled(context),
                        onRequestSms = onRequestSmsPermission,
                        onOpenUsageSettings = {
                            context.startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS))
                        },
                        onOpenNotifSettings = {
                            context.startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                        },
                        onSyncNow = {
                            if (isSyncing) return@HomeScreen
                            isSyncing = true
                            scope.launch {
                                val res = SyncManager.syncNow(context)
                                statusMessage = res.fold(
                                    onSuccess = {
                                        refreshSummary()
                                        queue.lastSyncLabel
                                    },
                                    onFailure = { "Sync failed: ${it.message}" },
                                )
                                isSyncing = false
                            }
                        },
                        onFullSmsScan = {
                            if (isSyncing) return@HomeScreen
                            isSyncing = true
                            statusMessage = "Scanning full SMS inbox & syncing in batches..."
                            scope.launch {
                                val res = SyncManager.syncNow(context, includeUsage = true, fullSmsBackfill = true)
                                statusMessage = res.fold(
                                    onSuccess = {
                                        refreshSummary()
                                        queue.lastSyncLabel
                                    },
                                    onFailure = { "Full SMS sync failed: ${it.message}" },
                                )
                                isSyncing = false
                            }
                        },
                    )

                    1 -> WebDashboardScreen(frontendUrl = config.frontendUrl)

                    2 -> SettingsScreen(
                        config = config,
                        onSaved = { statusMessage = "Settings saved" },
                    )
                }
            }
        }
    }
}

@Composable
private fun HomeScreen(
    summary: DashboardSummary?,
    statusMessage: String,
    pendingCount: Int,
    isSyncing: Boolean,
    hasSms: Boolean,
    hasUsage: Boolean,
    hasNotif: Boolean,
    onRequestSms: () -> Unit,
    onOpenUsageSettings: () -> Unit,
    onOpenNotifSettings: () -> Unit,
    onSyncNow: () -> Unit,
    onFullSmsScan: () -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("LifeIQ Companion", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        Text(statusMessage, style = MaterialTheme.typography.bodySmall, color = Color(0xFF9CA3AF))

        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            KpiCard(
                title = "Total Spend",
                value = "₹${summary?.totalDebit ?: "0"}",
                modifier = Modifier.weight(1f),
            )
            KpiCard(
                title = "Screen Time",
                value = formatSeconds(summary?.totalScreenTimeSeconds ?: 0),
                modifier = Modifier.weight(1f),
            )
        }

        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            KpiCard(
                title = "Transactions",
                value = "${summary?.transactionCount ?: 0}",
                modifier = Modifier.weight(1f),
            )
            KpiCard(
                title = "Queued Events",
                value = "$pendingCount",
                modifier = Modifier.weight(1f),
            )
        }

        Button(
            onClick = onSyncNow,
            enabled = !isSyncing,
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text(if (isSyncing) "Syncing..." else "Sync Now to LifeIQ")
        }

        if (hasSms) {
            OutlinedButton(
                onClick = onFullSmsScan,
                enabled = !isSyncing,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("Scan & Sync All Historical SMS")
            }
        }

        Spacer(modifier = Modifier.height(4.dp))
        Text("Collector Permissions", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)

        PermissionRow("Bank & UPI SMS (READ_SMS)", hasSms, onRequestSms)
        PermissionRow("App Screen Time (UsageStats)", hasUsage, onOpenUsageSettings)
        PermissionRow("Payment Notifications", hasNotif, onOpenNotifSettings)
    }
}

@Composable
private fun KpiCard(title: String, value: String, modifier: Modifier = Modifier) {
    Card(
        modifier = modifier,
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Text(title, style = MaterialTheme.typography.labelMedium, color = Color(0xFF9CA3AF))
            Spacer(modifier = Modifier.height(4.dp))
            Text(value, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
        }
    }
}

@Composable
private fun PermissionRow(label: String, granted: Boolean, onGrant: () -> Unit) {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(label, style = MaterialTheme.typography.bodyMedium)
                Text(
                    if (granted) "Active" else "Needs Permission",
                    style = MaterialTheme.typography.labelSmall,
                    color = if (granted) Color(0xFF10B981) else Color(0xFFF59E0B),
                )
            }
            if (!granted) {
                OutlinedButton(onClick = onGrant) { Text("Enable") }
            }
        }
    }
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun WebDashboardScreen(frontendUrl: String) {
    AndroidView(
        modifier = Modifier.fillMaxSize(),
        factory = { context ->
            WebView(context).apply {
                settings.javaScriptEnabled = true
                settings.domStorageEnabled = true
                webViewClient = WebViewClient()
                loadUrl(frontendUrl)
            }
        },
        update = { webView ->
            if (webView.url != frontendUrl) {
                webView.loadUrl(frontendUrl)
            }
        },
    )
}

@Composable
private fun SettingsScreen(config: AppConfigStore, onSaved: () -> Unit) {
    var backendUrl by remember { mutableStateOf(config.backendUrl) }
    var frontendUrl by remember { mutableStateOf(config.frontendUrl) }
    var apiKey by remember { mutableStateOf(config.apiKey) }
    var savedBanner by remember { mutableStateOf(false) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Backend Connection", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        Text(
            "Use http://10.0.2.2:8000 for Android Emulator, or your PC LAN / Tailscale IP for a physical phone.",
            style = MaterialTheme.typography.bodySmall,
            color = Color(0xFF9CA3AF),
        )

        OutlinedTextField(
            value = backendUrl,
            onValueChange = { backendUrl = it },
            label = { Text("FastAPI Backend URL") },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
        )
        OutlinedTextField(
            value = frontendUrl,
            onValueChange = { frontendUrl = it },
            label = { Text("React Dashboard URL (WebView)") },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
        )
        OutlinedTextField(
            value = apiKey,
            onValueChange = { apiKey = it },
            label = { Text("X-API-Key") },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
        )

        Button(
            onClick = {
                config.backendUrl = backendUrl
                config.frontendUrl = frontendUrl
                config.apiKey = apiKey
                savedBanner = true
                onSaved()
            },
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("Save Settings")
        }

        if (savedBanner) {
            Text("Saved locally on device.", color = Color(0xFF10B981))
        }
    }
}

private fun formatSeconds(seconds: Int): String {
    val hrs = seconds / 3600
    val mins = (seconds % 3600) / 60
    return if (hrs > 0) "${hrs}h ${mins}m" else "${mins}m"
}
