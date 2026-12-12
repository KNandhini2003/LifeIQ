package com.lifeiq.companion

import android.Manifest
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import com.lifeiq.companion.sync.SyncManager
import com.lifeiq.companion.ui.LifeIqApp

class MainActivity : ComponentActivity() {
    private val smsPermissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
            // UI recomposes automatically when returning or pressing Sync Now.
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        SyncManager.schedulePeriodicSync(applicationContext)

        setContent {
            LifeIqApp(
                onRequestSmsPermission = {
                    smsPermissionLauncher.launch(
                        arrayOf(
                            Manifest.permission.READ_SMS,
                            Manifest.permission.RECEIVE_SMS,
                        )
                    )
                }
            )
        }
    }
}
