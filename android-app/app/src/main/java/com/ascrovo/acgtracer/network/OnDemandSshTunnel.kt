package com.ascrovo.acgtracer.network

import com.ascrovo.acgtracer.data.ServerConnectionSettings
import com.ascrovo.acgtracer.data.SshAuthType
import com.jcraft.jsch.Channel
import com.jcraft.jsch.ChannelDirectTCPIP
import com.jcraft.jsch.HostKey
import com.jcraft.jsch.HostKeyRepository
import com.jcraft.jsch.JSch
import com.jcraft.jsch.JSchException
import com.jcraft.jsch.Session
import com.jcraft.jsch.UIKeyboardInteractive
import com.jcraft.jsch.UserInfo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.Base64
import java.util.Properties
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

enum class TunnelState {
    IDLE,
    CONNECTING,
    CONNECTED,
    ERROR,
}

data class TunnelStatus(
    val state: TunnelState = TunnelState.IDLE,
    val localEndpoint: String = "",
    val hostKeyType: String = "",
    val hostKeyBase64: String = "",
    val lastError: String = "",
)

/**
 * On-demand JSch SSH local port forwarder for secure loopback access.
 * Opens a loopback forward only when needed and auto-closes after idle timeout.
 */
class OnDemandSshTunnel {

    private val mutex = Mutex()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private val _status = MutableStateFlow(TunnelStatus())
    val status: StateFlow<TunnelStatus> = _status.asStateFlow()

    private var activeSession: Session? = null
    private var activeForwarder: LoopbackForwarder? = null
    private var activeConfigFingerprint: String = ""
    private var idleCloseJob: Job? = null

    /**
     * Ensures an SSH direct-tcpip tunnel is active for [settings], returning
     * `http://127.0.0.1:<localPort>`.
     *
     * Calls [onNewHostKeyDiscovered] on Trust-On-First-Use when [settings.trustedHostKeyBase64]
     * is blank so future connections reject unexpected host key changes.
     */
    suspend fun ensureTunnelUrl(
        settings: ServerConnectionSettings,
        onNewHostKeyDiscovered: (suspend (String) -> Unit)? = null,
    ): String = withContext(Dispatchers.IO) {
        mutex.withLock {
            val fingerprint = listOf(
                settings.sshHost,
                settings.sshPort,
                settings.sshUsername,
                settings.sshAuthType.name,
                settings.sshPassword.hashCode(),
                settings.sshPrivateKey.hashCode(),
                settings.remoteTargetHost,
                settings.remoteTargetPort,
                settings.trustedHostKeyBase64,
            ).joinToString("|")

            val existingSession = activeSession
            val existingForwarder = activeForwarder
            if (
                existingSession != null &&
                existingSession.isConnected &&
                existingForwarder != null &&
                !existingForwarder.isClosed &&
                activeConfigFingerprint == fingerprint
            ) {
                scheduleIdleDisconnect()
                return@withContext "http://127.0.0.1:${existingForwarder.localPort}"
            }

            closeInternal()
            _status.value = TunnelStatus(state = TunnelState.CONNECTING)

            try {
                val jsch = JSch()
                if (settings.sshAuthType == SshAuthType.PRIVATE_KEY) {
                    val key = settings.sshPrivateKey.trim()
                    if (key.isEmpty()) throw IOException("请填写 SSH 私钥")
                    try {
                        jsch.addIdentity(
                            "acg-tracer",
                            "$key\n".toByteArray(),
                            null,
                            settings.sshPassphrase.takeIf { it.isNotEmpty() }?.toByteArray(),
                        )
                    } catch (e: JSchException) {
                        throw IOException("SSH 私钥或口令无效: ${e.message}", e)
                    }
                } else if (settings.sshPassword.isEmpty()) {
                    throw IOException("请先在设置中填写 SSH 密码或切换为私钥认证")
                }

                val hostKeyRepo = TofuHostKeyRepository(settings.trustedHostKeyBase64.trim())
                jsch.hostKeyRepository = hostKeyRepo

                val session = jsch.getSession(
                    settings.sshUsername.trim(),
                    settings.sshHost.trim(),
                    settings.sshPort,
                )
                session.setConfig(Properties().apply {
                    put("StrictHostKeyChecking", "yes")
                    put("PreferredAuthentications", "publickey,password,keyboard-interactive")
                    put("Compression", "no")
                })
                if (settings.sshAuthType == SshAuthType.PASSWORD) {
                    session.userInfo = PasswordAuthUserInfo(settings.sshPassword)
                }
                session.setServerAliveInterval(15_000)
                session.setServerAliveCountMax(3)

                try {
                    session.connect(15_000)
                } catch (e: Exception) {
                    val rej = hostKeyRepo.rejection
                    if (rej != null) throw rej
                    throw IOException("SSH 连接失败: ${e.message}", e)
                }

                val presentedKey = hostKeyRepo.presentedKeyBase64
                if (settings.trustedHostKeyBase64.isBlank() && presentedKey.isNotBlank()) {
                    onNewHostKeyDiscovered?.invoke(presentedKey)
                }

                val forwarder = LoopbackForwarder(
                    session = session,
                    remoteHost = settings.remoteTargetHost.trim().ifEmpty { "127.0.0.1" },
                    remotePort = settings.remoteTargetPort,
                )

                activeSession = session
                activeForwarder = forwarder
                activeConfigFingerprint = fingerprint
                _status.value = TunnelStatus(
                    state = TunnelState.CONNECTED,
                    localEndpoint = "127.0.0.1:${forwarder.localPort}",
                    hostKeyType = hostKeyRepo.presentedKeyType,
                    hostKeyBase64 = presentedKey,
                )
                scheduleIdleDisconnect()
                return@withContext "http://127.0.0.1:${forwarder.localPort}"
            } catch (e: Exception) {
                closeInternal()
                _status.value = TunnelStatus(
                    state = TunnelState.ERROR,
                    lastError = e.message ?: "SSH 隧道连接失败",
                )
                throw e
            }
        }
    }

    suspend fun close() = withContext(Dispatchers.IO) {
        mutex.withLock {
            closeInternal()
        }
    }

    private fun scheduleIdleDisconnect() {
        idleCloseJob?.cancel()
        idleCloseJob = scope.launch {
            delay(IDLE_TIMEOUT_MS)
            mutex.withLock {
                closeInternal()
            }
        }
    }

    private fun closeInternal() {
        idleCloseJob?.cancel()
        idleCloseJob = null
        runCatching { activeForwarder?.close() }
        runCatching { activeSession?.disconnect() }
        activeForwarder = null
        activeSession = null
        activeConfigFingerprint = ""
        if (_status.value.state != TunnelState.ERROR) {
            _status.value = TunnelStatus(state = TunnelState.IDLE)
        }
    }

    private class LoopbackForwarder(
        private val session: Session,
        private val remoteHost: String,
        private val remotePort: Int,
    ) {
        private val closed = AtomicBoolean(false)
        private val serverSocket = ServerSocket()
        private val clients = ConcurrentHashMap.newKeySet<Socket>()
        private val channels = ConcurrentHashMap.newKeySet<Channel>()
        private val workers: ExecutorService = Executors.newCachedThreadPool { r ->
            Thread(r, "acg-ssh-forward").apply { isDaemon = true }
        }
        val localPort: Int

        val isClosed: Boolean
            get() = closed.get() || serverSocket.isClosed

        init {
            serverSocket.reuseAddress = true
            serverSocket.bind(InetAddress.getByName("127.0.0.1").let { java.net.InetSocketAddress(it, 0) }, 16)
            localPort = serverSocket.localPort
            Thread({ acceptLoop() }, "acg-ssh-accept-$localPort").apply {
                isDaemon = true
                start()
            }
        }

        private fun acceptLoop() {
            while (!closed.get() && session.isConnected) {
                val client = try {
                    serverSocket.accept()
                } catch (_: IOException) {
                    if (!closed.get()) close()
                    return
                }
                clients += client
                workers.execute { serve(client) }
            }
        }

        private fun serve(client: Socket) {
            val channel: ChannelDirectTCPIP = try {
                val ch = session.openChannel("direct-tcpip") as ChannelDirectTCPIP
                ch.setHost(remoteHost)
                ch.setPort(remotePort)
                // Wire streams BEFORE connect so JSch transfers directly without replacing streams.
                ch.setInputStream(client.getInputStream())
                ch.setOutputStream(client.getOutputStream())
                ch.connect(12_000)
                ch
            } catch (_: Throwable) {
                clients -= client
                runCatching { client.close() }
                return
            }
            channels += channel
            try {
                while (!closed.get() && !client.isClosed && session.isConnected) {
                    Thread.sleep(50)
                }
            } catch (_: InterruptedException) {
            } finally {
                channels -= channel
                runCatching { channel.disconnect() }
                clients -= client
                runCatching { client.close() }
            }
        }

        fun close() {
            if (!closed.compareAndSet(false, true)) return
            runCatching { serverSocket.close() }
            clients.forEach { runCatching { it.close() } }
            clients.clear()
            channels.forEach { runCatching { it.disconnect() } }
            channels.clear()
            workers.shutdownNow()
        }
    }

    private class TofuHostKeyRepository(
        private val trustedBase64: String,
    ) : HostKeyRepository {
        @Volatile
        var presentedKeyBase64: String = ""

        @Volatile
        var presentedKeyType: String = ""

        @Volatile
        var rejection: IOException? = null

        override fun check(host: String, key: ByteArray): Int {
            val encoded = Base64.getEncoder().encodeToString(key)
            val type = runCatching { HostKey(host, key).type }.getOrDefault("unknown")
            presentedKeyBase64 = encoded
            presentedKeyType = type

            return when {
                trustedBase64.isBlank() -> {
                    // Trust On First Use; recorded into DataStore right after handshake succeeds.
                    HostKeyRepository.OK
                }
                trustedBase64 == encoded -> {
                    HostKeyRepository.OK
                }
                else -> {
                    rejection = IOException("服务器 SSH 主机公钥与已保存指纹不匹配，已阻止连接！")
                    HostKeyRepository.CHANGED
                }
            }
        }

        override fun add(hostkey: HostKey, ui: UserInfo?) = Unit
        override fun remove(host: String, type: String) = Unit
        override fun remove(host: String, type: String, key: ByteArray) = Unit
        override fun getKnownHostsRepositoryID(): String = "acg-image-tracer"
        override fun getHostKey(): Array<HostKey> = trustedKeys("", null)
        override fun getHostKey(host: String?, type: String?): Array<HostKey> = trustedKeys(host.orEmpty(), type)

        private fun trustedKeys(host: String, type: String?): Array<HostKey> {
            if (trustedBase64.isBlank()) return emptyArray()
            val hk = runCatching { HostKey(host, Base64.getDecoder().decode(trustedBase64)) }.getOrNull()
                ?: return emptyArray()
            return if (type == null || hk.type == type) arrayOf(hk) else emptyArray()
        }
    }

    private class PasswordAuthUserInfo(private val pw: String) : UserInfo, UIKeyboardInteractive {
        override fun getPassphrase(): String? = null
        override fun getPassword(): String = pw
        override fun promptPassword(message: String?): Boolean = true
        override fun promptPassphrase(message: String?): Boolean = false
        override fun promptYesNo(message: String?): Boolean = true
        override fun showMessage(message: String?) = Unit
        override fun promptKeyboardInteractive(
            destination: String?,
            name: String?,
            instruction: String?,
            prompt: Array<out String>?,
            echo: BooleanArray?,
        ): Array<String> = Array(prompt?.size ?: 0) { pw }
    }

    companion object {
        private const val IDLE_TIMEOUT_MS = 180_000L
    }
}
