package com.ascrovo.acgtracer

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import android.webkit.ValueCallback
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.lifecycleScope
import com.ascrovo.acgtracer.ui.MainTracerScreen
import com.ascrovo.acgtracer.ui.theme.TracerTheme
import com.ascrovo.acgtracer.util.PreparedSearchImage
import com.ascrovo.acgtracer.util.ShareImageIngestor
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {

    private var sharedImages by mutableStateOf<List<PreparedSearchImage>>(emptyList())
    private var selectedImageIndex by mutableIntStateOf(0)
    private var serverRelayEnabled by mutableStateOf(false)
    private var sessionTrafficBytes by mutableLongStateOf(0L)

    private var pendingWebFileCallback: ValueCallback<Array<Uri>>? = null
    private var lastStoppedAtMs: Long = 0L

    private val pickImageLauncher =
        registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
            if (uris.isNotEmpty()) {
                ingestUris(uris)
            }
        }

    private val webFileChooserLauncher =
        registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
            val cb = pendingWebFileCallback
            pendingWebFileCallback = null
            cb?.onReceiveValue(if (uri != null) arrayOf(uri) else null)
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()

        // Cold start always resets server relay switch OFF to prevent unintended traffic drain.
        serverRelayEnabled = false
        handleShareIntent(intent)

        setContent {
            TracerTheme {
                MainTracerScreen(
                    sharedImages = sharedImages,
                    selectedImageIndex = selectedImageIndex,
                    onSelectImageIndex = { idx -> selectedImageIndex = idx },
                    onUpdateCurrentImage = { updated ->
                        sharedImages = sharedImages.mapIndexed { idx, item ->
                            if (idx == selectedImageIndex) updated else item
                        }
                    },
                    onPickImageFromGallery = { pickImageLauncher.launch(arrayOf("image/*")) },
                    onExitSearchToHome = {
                        sharedImages = emptyList()
                        selectedImageIndex = 0
                    },
                    onRequestManualWebFileChooser = { callback ->
                        pendingWebFileCallback?.onReceiveValue(null)
                        pendingWebFileCallback = callback
                        webFileChooserLauncher.launch("image/*")
                    },
                    serverRelayEnabled = serverRelayEnabled,
                    onSetServerRelayEnabled = { enabled -> serverRelayEnabled = enabled },
                    sessionTrafficBytes = sessionTrafficBytes,
                    onAddSessionTraffic = { delta -> sessionTrafficBytes += delta },
                    onResetSessionTraffic = { sessionTrafficBytes = 0L },
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleShareIntent(intent)
    }

    override fun onStop() {
        super.onStop()
        lastStoppedAtMs = SystemClock.elapsedRealtime()
    }

    override fun onStart() {
        super.onStart()
        val app = application as AcgTracerApp
        app.proxyVpnDetector.refresh()

        if (lastStoppedAtMs > 0L && serverRelayEnabled) {
            val elapsed = SystemClock.elapsedRealtime() - lastStoppedAtMs
            if (elapsed >= 5 * 60_000L) {
                lifecycleScope.launch {
                    val relayPrefs = app.settingsRepository.relayPreferencesFlow.first()
                    if (relayPrefs.autoDisableOnBackground) {
                        serverRelayEnabled = false
                    }
                }
            }
        }
    }

    private fun handleShareIntent(intent: Intent?) {
        val uris = ShareImageIngestor.extractUrisFromIntent(intent)
        if (uris.isNotEmpty()) {
            ingestUris(uris)
        }
    }

    private fun ingestUris(uris: List<Uri>) {
        lifecycleScope.launch {
            val prepared = ShareImageIngestor.ingestUris(this@MainActivity, uris)
            if (prepared.isNotEmpty()) {
                sharedImages = prepared
                selectedImageIndex = 0
            }
        }
    }
}
