package com.ascrovo.acgtracer

import android.app.ActivityManager
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import android.webkit.ValueCallback
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.lifecycleScope
import com.ascrovo.acgtracer.data.AppThemeMode
import com.ascrovo.acgtracer.ui.MainTracerScreen
import com.ascrovo.acgtracer.ui.theme.TracerTheme
import com.ascrovo.acgtracer.util.PreparedSearchImage
import com.ascrovo.acgtracer.util.ShareImageIngestor
import com.ascrovo.acgtracer.util.SourceAppContract
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {

    private var sharedImages by mutableStateOf<List<PreparedSearchImage>>(emptyList())
    private var selectedImageIndex by mutableIntStateOf(0)
    private var serverRelayEnabled by mutableStateOf(false)
    private var sessionTrafficBytes by mutableLongStateOf(0L)

    /**
     * Which app started the current trace, or `null` for every other entry point.
     *
     * Held as activity state rather than derived from [intent] on every recomposition: the flag
     * has to be *cleared* as soon as the user leaves the shared image behind (back to home, or
     * picking another photo by hand), otherwise a "back to the organiser" button would linger and
     * send them to a stale app.
     */
    private var sourceAppPackage by mutableStateOf<String?>(null)

    private var pendingWebFileCallback: ValueCallback<Array<Uri>>? = null
    private var lastStoppedAtMs: Long = 0L
    private var ingestJob: Job? = null

    private val pickImageLauncher =
        registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
            if (uris.isNotEmpty()) {
                // A hand-picked image is not the organiser's photo any more.
                sourceAppPackage = null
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
            val app = application as AcgTracerApp
            val themeMode by app.settingsRepository.themeModeFlow.collectAsState(initial = AppThemeMode.SYSTEM)
            val isDarkTheme = AppThemeMode.resolveIsDark(themeMode, isSystemInDarkTheme())

            DisposableEffect(isDarkTheme) {
                val lightBarStyle = SystemBarStyle.light(
                    android.graphics.Color.TRANSPARENT,
                    android.graphics.Color.argb(0x80, 0x1b, 0x1b, 0x1b),
                )
                val darkBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
                enableEdgeToEdge(
                    statusBarStyle = if (isDarkTheme) darkBarStyle else lightBarStyle,
                    navigationBarStyle = if (isDarkTheme) darkBarStyle else lightBarStyle,
                )
                onDispose {}
            }

            TracerTheme(darkTheme = isDarkTheme) {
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
                        // The organiser's photo is gone from the screen, so the shortcut must go too.
                        sourceAppPackage = null
                    },
                    sourceAppPackage = sourceAppPackage,
                    onReturnToSourceApp = { returnToSourceApp() },
                    onImageUrlImported = { imported ->
                        sourceAppPackage = null
                        sharedImages = listOf(imported)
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
                    themeMode = themeMode,
                    isDarkTheme = isDarkTheme,
                    onSelectThemeMode = { mode ->
                        lifecycleScope.launch {
                            app.settingsRepository.saveThemeMode(mode)
                        }
                    },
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
        if (uris.isEmpty()) {
            // Launching from the home screen or the recents list carries no marker at all; the
            // photo the user was tracing before is not the organiser's any more either. A cold
            // start has already reset it, this covers a plain relaunch into the existing task.
            sourceAppPackage = null
            return
        }
        ingestUris(uris, originalFilenameHint = ShareImageIngestor.extractOriginalFilenameHint(intent, uris.size))
        // Set only once a share actually arrived: a bare LAUNCHER/TASK intent must not resurrect it.
        sourceAppPackage = runCatching {
            SourceAppContract.resolveSourceApp(intent?.getStringExtra(SourceAppContract.EXTRA_SOURCE_APP))
        }.getOrNull()
    }

    private fun ingestUris(uris: List<Uri>, originalFilenameHint: String? = null) {
        ingestJob?.cancel()
        ingestJob = lifecycleScope.launch {
            val prepared = ShareImageIngestor.ingestUris(
                context = this@MainActivity,
                uris = uris,
                originalFilenameHint = originalFilenameHint,
            )
            if (prepared.isNotEmpty()) {
                sharedImages = prepared
                selectedImageIndex = 0
            }
        }
    }

    /**
     * Takes the user back to the photo they were organising.
     *
     * The tracer is `singleTask` and PhotoSweep starts it with `FLAG_ACTIVITY_NEW_TASK`, so the
     * tracer runs in a task of its own. When the organiser's task is still behind it - the normal
     * case, and the only one this button is offered for - `finish()` is all that is needed: the
     * system tears the tracer's task down and reveals the task underneath, so the swiper comes
     * back with its pending decisions, its queue position and everything else untouched. Any
     * `startActivity` of PhotoSweep would instead deliver a launcher intent to it, which is
     * strictly worse than simply getting out of its way.
     *
     * [isOrganiserTaskAlive] covers the one case where finishing would drop the user on the
     * launcher instead: PhotoSweep's task was reclaimed while they were tracing. There the
     * organiser is brought forward first and the tracer closes behind it, so the screen never goes
     * blank. PhotoSweep is optional and may have been uninstalled meanwhile, hence `runCatching`.
     */
    private fun returnToSourceApp() {
        sourceAppPackage = null
        if (!isOrganiserTaskAlive()) {
            runCatching {
                val launch = packageManager
                    .getLaunchIntentForPackage(SourceAppContract.PHOTOSWEEP_PACKAGE)
                    ?: return@runCatching
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_BROUGHT_TO_FRONT)
                startActivity(launch)
            }
        }
        finish()
    }

    /** True when PhotoSweep still owns a task this app is sitting on top of. */
    private fun isOrganiserTaskAlive(): Boolean = runCatching {
        val activityManager = getSystemService(ActivityManager::class.java) ?: return false
        activityManager.appTasks.any { task ->
            task.taskInfo?.baseIntent?.component?.packageName == SourceAppContract.PHOTOSWEEP_PACKAGE
        }
    }.getOrDefault(false)
}
