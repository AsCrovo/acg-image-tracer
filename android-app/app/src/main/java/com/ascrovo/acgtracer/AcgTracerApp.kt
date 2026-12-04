package com.ascrovo.acgtracer

import android.app.Application
import com.ascrovo.acgtracer.data.SettingsRepository
import com.ascrovo.acgtracer.data.TraceHistoryRepository
import com.ascrovo.acgtracer.network.OnDemandSshTunnel
import com.ascrovo.acgtracer.network.PixivAccountClient
import com.ascrovo.acgtracer.network.ProxyVpnDetector
import com.ascrovo.acgtracer.network.TracerServerClient
import org.bouncycastle.jce.provider.BouncyCastleProvider
import java.security.Security

class AcgTracerApp : Application() {

    lateinit var settingsRepository: SettingsRepository
        private set
    lateinit var historyRepository: TraceHistoryRepository
        private set
    lateinit var proxyVpnDetector: ProxyVpnDetector
        private set
    lateinit var sshTunnel: OnDemandSshTunnel
        private set
    lateinit var serverClient: TracerServerClient
        private set
    lateinit var pixivAccountClient: PixivAccountClient
        private set

    override fun onCreate() {
        super.onCreate()
        // Replace Android's stripped BC provider so JSch supports Ed25519 / Curve25519.
        if (Security.getProvider(BouncyCastleProvider.PROVIDER_NAME) !is BouncyCastleProvider) {
            Security.removeProvider(BouncyCastleProvider.PROVIDER_NAME)
            Security.insertProviderAt(BouncyCastleProvider(), 1)
        }

        settingsRepository = SettingsRepository(this)
        historyRepository = TraceHistoryRepository(this)
        proxyVpnDetector = ProxyVpnDetector(this)
        sshTunnel = OnDemandSshTunnel()
        serverClient = TracerServerClient(sshTunnel)
        pixivAccountClient = PixivAccountClient()
    }
}
