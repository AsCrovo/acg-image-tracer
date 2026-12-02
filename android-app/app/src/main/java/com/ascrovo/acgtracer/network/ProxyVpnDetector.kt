package com.ascrovo.acgtracer.network

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class ProxyVpnStatus(
    val isVpnActive: Boolean = false,
    val isSystemProxyActive: Boolean = false,
    val detail: String = "",
) {
    val isAnyProxyOrVpnActive: Boolean
        get() = isVpnActive || isSystemProxyActive
}

/**
 * Monitors active Android VPN transports (Clash/Mihomo/v2rayNG/NekoBox)
 * and HTTP system proxies in real time.
 */
class ProxyVpnDetector(context: Context) {

    private val connectivityManager =
        context.applicationContext.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager

    private val _status = MutableStateFlow(evaluateCurrent())
    val status: StateFlow<ProxyVpnStatus> = _status.asStateFlow()

    private val callback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            refresh()
        }

        override fun onLost(network: Network) {
            refresh()
        }

        override fun onCapabilitiesChanged(network: Network, networkCapabilities: NetworkCapabilities) {
            refresh()
        }

        override fun onLinkPropertiesChanged(network: Network, linkProperties: android.net.LinkProperties) {
            refresh()
        }
    }

    init {
        runCatching {
            val req = NetworkRequest.Builder()
                .addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_RESTRICTED)
                .removeCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
                .build()
            connectivityManager.registerNetworkCallback(req, callback)
        }
    }

    fun refresh(): ProxyVpnStatus {
        val current = evaluateCurrent()
        _status.value = current
        return current
    }

    @Suppress("DEPRECATION")
    private fun evaluateCurrent(): ProxyVpnStatus {
        var vpnActive = false
        var proxyActive = false
        val details = mutableListOf<String>()

        runCatching {
            val activeNet = connectivityManager.activeNetwork
            val activeCaps = activeNet?.let { connectivityManager.getNetworkCapabilities(it) }
            if (activeCaps?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true) {
                vpnActive = true
                details += "VPN通道"
            }

            // Also inspect all networks because some split-tunnel VPNs register as secondary networks.
            for (net in connectivityManager.allNetworks) {
                val caps = connectivityManager.getNetworkCapabilities(net)
                if (caps?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true) {
                    vpnActive = true
                    if ("VPN通道" !in details) details += "VPN通道"
                    break
                }
            }

            val defaultProxy = connectivityManager.defaultProxy
            if (defaultProxy != null && !defaultProxy.host.isNullOrBlank() && defaultProxy.port > 0) {
                proxyActive = true
                details += "系统代理 ${defaultProxy.host}:${defaultProxy.port}"
            }
        }

        val jvmProxyHost = System.getProperty("http.proxyHost")
        if (!jvmProxyHost.isNullOrBlank()) {
            proxyActive = true
            details += "HTTP代理 $jvmProxyHost"
        }

        return ProxyVpnStatus(
            isVpnActive = vpnActive,
            isSystemProxyActive = proxyActive,
            detail = details.distinct().joinToString(" + "),
        )
    }
}
