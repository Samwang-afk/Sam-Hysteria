package win.niin.sam.hysteria

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.VpnService
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.system.OsConstants
import android.util.Base64
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.nekohasekai.libbox.CommandServer
import io.nekohasekai.libbox.CommandServerHandler
import io.nekohasekai.libbox.ConnectionOwner
import io.nekohasekai.libbox.InterfaceUpdateListener
import io.nekohasekai.libbox.Libbox
import io.nekohasekai.libbox.LocalDNSTransport
import io.nekohasekai.libbox.NetworkInterfaceIterator
import io.nekohasekai.libbox.Notification
import io.nekohasekai.libbox.OverrideOptions
import io.nekohasekai.libbox.PlatformInterface
import io.nekohasekai.libbox.SetupOptions
import io.nekohasekai.libbox.StringIterator
import io.nekohasekai.libbox.SystemProxyStatus
import io.nekohasekai.libbox.TunOptions
import io.nekohasekai.libbox.WIFIState
import kotlinx.coroutines.runBlocking
import java.net.Inet6Address
import java.security.KeyStore
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import io.nekohasekai.libbox.NetworkInterface as BoxNetworkInterface
import java.net.NetworkInterface as JavaNetworkInterface

class SamApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        val working = filesDir.resolve("sing-box").apply { mkdirs() }
        Libbox.setLocale(Locale.getDefault().toLanguageTag().replace('-', '_'))
        Libbox.setup(
            SetupOptions().apply {
                basePath = filesDir.path
                workingPath = working.path
                tempPath = cacheDir.path
                logMaxLines = 200
                debug = false
            },
        )
    }
}

internal enum class TunnelStatus { STOPPED, STARTING, CONNECTED }

internal object TunnelRuntime {
    var status by mutableStateOf(TunnelStatus.STOPPED)
        private set
    var error by mutableStateOf<String?>(null)
        private set

    private val main = Handler(Looper.getMainLooper())

    fun update(status: TunnelStatus, error: String? = null) {
        main.post {
            this.status = status
            this.error = error
        }
    }
}

class TunnelService : VpnService(), PlatformInterface, CommandServerHandler {
    private val connectivity by lazy { getSystemService(ConnectivityManager::class.java) }
    private val mainHandler = Handler(Looper.getMainLooper())
    private var commandServer: CommandServer? = null
    private var fileDescriptor: ParcelFileDescriptor? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private val profileRefreshRunning = AtomicBoolean(false)
    @Volatile private var connected = false
    @Volatile private var stopping = false

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        startForeground(NOTIFICATION_ID, notification("正在建立加密连接"))
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            Thread({ stopTunnel() }, "vpn-stop").start()
        } else if (commandServer == null) {
            TunnelRuntime.update(TunnelStatus.STARTING)
            Thread({ startTunnel() }, "vpn-start").start()
        }
        return Service.START_NOT_STICKY
    }

    override fun onBind(intent: Intent): IBinder? = super.onBind(intent)

    override fun onRevoke() {
        Thread({ stopTunnel() }, "vpn-revoke").start()
    }

    override fun onDestroy() {
        if (!stopping) closeCore()
        super.onDestroy()
    }

    private fun startTunnel() {
        var failure = "VPN 启动失败，请重试"
        try {
            val store = SessionStore(this)
            var session = store.load() ?: error("需要重新激活")
            session = refreshSession(store, session)
            val denied = sessionAccessError(session)
            if (denied != null) {
                failure = denied
                error(denied)
            }
            try {
                startCore(session)
            } catch (firstError: Exception) {
                closeCore()
                val retry = refreshSession(store, session)
                if (!hasNewConnection(session, retry)) throw firstError
                session = retry
                sessionAccessError(session)?.let {
                    failure = it
                    error(it)
                }
                startCore(session)
            }
            connected = true
            getSystemService(NotificationManager::class.java)
                .notify(
                    NOTIFICATION_ID,
                    notification("${session.connection.nodeId.ifEmpty { "当前节点" }} · 已连接"),
                )
            TunnelRuntime.update(TunnelStatus.CONNECTED)
        } catch (_: Exception) {
            closeCore()
            TunnelRuntime.update(TunnelStatus.STOPPED, failure)
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
        }
    }

    private fun startCore(session: ClientSession) {
        val server = CommandServer(this, this)
        server.start()
        commandServer = server
        server.startOrReloadService(SingBoxConfig.build(session.connection), OverrideOptions())
    }

    private fun refreshSession(store: SessionStore, current: ClientSession): ClientSession {
        val refreshed = runCatching {
            runBlocking {
                store.update { latest -> ControlApi.refresh(latest, store.deviceId()) }
            }
        }
        return selectRefreshedSession(current, refreshed, store.load())
    }

    private fun refreshAfterNetworkChange() {
        if (!connected || !profileRefreshRunning.compareAndSet(false, true)) return
        Thread({
            try {
                val store = SessionStore(this)
                val current = store.load() ?: return@Thread
                val refreshed = refreshSession(store, current)
                sessionAccessError(refreshed)?.let {
                    stopTunnel(it)
                    return@Thread
                }
                if (hasNewConnection(current, refreshed)) {
                    commandServer?.startOrReloadService(
                        SingBoxConfig.build(refreshed.connection),
                        OverrideOptions(),
                    )
                }
            } catch (_: Exception) {
                // Keep the running core and last committed session.
            } finally {
                profileRefreshRunning.set(false)
            }
        }, "vpn-profile-refresh").start()
    }

    private fun stopTunnel(error: String? = null) {
        if (stopping) return
        stopping = true
        closeCore()
        TunnelRuntime.update(TunnelStatus.STOPPED, error)
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun closeCore() {
        connected = false
        runCatching { commandServer?.closeService() }
        fileDescriptor?.close()
        fileDescriptor = null
        runCatching { commandServer?.close() }
        commandServer = null
        networkCallback?.let { runCatching { connectivity.unregisterNetworkCallback(it) } }
        networkCallback = null
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "VPN 连接", NotificationManager.IMPORTANCE_LOW),
            )
        }
    }

    private fun notification(text: String): android.app.Notification {
        val pendingIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            android.app.Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            android.app.Notification.Builder(this)
        }
        return builder
            .setSmallIcon(R.drawable.ic_vpn)
            .setContentTitle("Sam's Hysteria2")
            .setContentText(text)
            .setContentIntent(pendingIntent)
            .setOngoing(true)
            .setCategory(android.app.Notification.CATEGORY_SERVICE)
            .build()
    }

    override fun openTun(options: TunOptions): Int {
        if (prepare(this) != null) error("缺少 VPN 权限")
        val builder = Builder().setSession("Sam's Hysteria2").setMtu(options.mtu)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) builder.setMetered(false)

        val inet4 = options.inet4Address
        while (inet4.hasNext()) {
            val address = inet4.next()
            builder.addAddress(address.address(), address.prefix())
        }
        val inet6 = options.inet6Address
        var hasIpv6 = false
        while (inet6.hasNext()) {
            val address = inet6.next()
            builder.addAddress(address.address(), address.prefix())
            hasIpv6 = true
        }
        if (options.autoRoute) {
            builder.addRoute("0.0.0.0", 0)
            if (hasIpv6) builder.addRoute("::", 0)
            builder.addDnsServer(options.dnsServerAddress.value)
        }
        val descriptor = builder.establish() ?: error("无法建立系统 VPN")
        fileDescriptor = descriptor
        return descriptor.fd
    }

    override fun usePlatformAutoDetectInterfaceControl(): Boolean = true

    override fun autoDetectInterfaceControl(fd: Int) {
        if (!protect(fd)) error("无法保护 VPN 出站套接字")
    }

    override fun useProcFS(): Boolean = Build.VERSION.SDK_INT < Build.VERSION_CODES.Q

    override fun startDefaultInterfaceMonitor(listener: InterfaceUpdateListener) {
        if (networkCallback != null) return
        val callback = object : ConnectivityManager.NetworkCallback() {
            private var defaultNetwork: Network? = null

            override fun onAvailable(network: Network) {
                defaultNetwork = network
                updateDefaultNetwork(listener, network)
            }

            override fun onCapabilitiesChanged(network: Network, capabilities: NetworkCapabilities) =
                if (network == defaultNetwork) updateDefaultNetwork(listener, network) else Unit

            override fun onLost(network: Network) {
                if (network == defaultNetwork) {
                    defaultNetwork = null
                    listener.updateDefaultInterface("", -1, false, false)
                }
            }
        }
        networkCallback = callback
        val request = NetworkRequest.Builder()
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_RESTRICTED)
            .build()
        when {
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ->
                connectivity.registerBestMatchingNetworkCallback(request, callback, mainHandler)
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.P ->
                connectivity.requestNetwork(request, callback, mainHandler)
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.O ->
                connectivity.registerDefaultNetworkCallback(callback, mainHandler)
            else -> connectivity.registerDefaultNetworkCallback(callback)
        }
        connectivity.activeNetwork?.let { updateDefaultNetwork(listener, it) }
    }

    override fun closeDefaultInterfaceMonitor(listener: InterfaceUpdateListener) {
        networkCallback?.let { connectivity.unregisterNetworkCallback(it) }
        networkCallback = null
    }

    private fun updateDefaultNetwork(listener: InterfaceUpdateListener, network: Network) {
        val properties = connectivity.getLinkProperties(network) ?: return
        val capabilities = connectivity.getNetworkCapabilities(network) ?: return
        val name = properties.interfaceName ?: return
        val index = runCatching { JavaNetworkInterface.getByName(name)?.index ?: -1 }.getOrDefault(-1)
        listener.updateDefaultInterface(
            name,
            index,
            !capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED),
            false,
        )
        refreshAfterNetworkChange()
    }

    override fun getInterfaces(): NetworkInterfaceIterator {
        val networkData = connectivity.allNetworks.mapNotNull { network ->
            val properties = connectivity.getLinkProperties(network) ?: return@mapNotNull null
            val capabilities = connectivity.getNetworkCapabilities(network) ?: return@mapNotNull null
            val name = properties.interfaceName ?: return@mapNotNull null
            Triple(name, properties, capabilities)
        }.associateBy { it.first }
        val values = JavaNetworkInterface.getNetworkInterfaces().toList().map { source ->
            val data = networkData[source.name]
            BoxNetworkInterface().apply {
                name = source.name
                index = source.index
                mtu = runCatching { source.mtu }.getOrDefault(1500)
                addresses = StringArray(source.interfaceAddresses.map { address ->
                    val host = if (address.address is Inet6Address) {
                        Inet6Address.getByAddress(address.address.address).hostAddress
                    } else {
                        address.address.hostAddress
                    }
                    "$host/${address.networkPrefixLength}"
                })
                dnsServer = StringArray(data?.second?.dnsServers?.mapNotNull { it.hostAddress }.orEmpty())
                type = when {
                    data?.third?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true -> Libbox.InterfaceTypeWIFI
                    data?.third?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true -> Libbox.InterfaceTypeCellular
                    data?.third?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true -> Libbox.InterfaceTypeEthernet
                    else -> Libbox.InterfaceTypeOther
                }
                flags = (if (source.isUp) OsConstants.IFF_UP or OsConstants.IFF_RUNNING else 0) or
                    (if (source.isLoopback) OsConstants.IFF_LOOPBACK else 0) or
                    (if (source.isPointToPoint) OsConstants.IFF_POINTOPOINT else 0) or
                    (if (source.supportsMulticast()) OsConstants.IFF_MULTICAST else 0)
                metered = data?.third?.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED) == false
            }
        }
        return NetworkArray(values)
    }

    override fun systemCertificates(): StringIterator {
        val keyStore = KeyStore.getInstance("AndroidCAStore").apply { load(null) }
        val certificates = keyStore.aliases().toList().map { alias ->
            val encoded = Base64.encodeToString(keyStore.getCertificate(alias).encoded, Base64.NO_WRAP)
            "-----BEGIN CERTIFICATE-----\n$encoded\n-----END CERTIFICATE-----"
        }
        return StringArray(certificates)
    }

    override fun findConnectionOwner(
        ipProtocol: Int,
        sourceAddress: String,
        sourcePort: Int,
        destinationAddress: String,
        destinationPort: Int,
    ): ConnectionOwner = throw UnsupportedOperationException("process lookup is disabled")

    override fun localDNSTransport(): LocalDNSTransport? = null
    override fun readWIFIState(): WIFIState? = null
    override fun clearDNSCache() = Unit
    override fun underNetworkExtension(): Boolean = false
    override fun includeAllNetworks(): Boolean = false
    override fun sendNotification(notification: Notification) = Unit

    override fun serviceStop() {
        if (stopping || !connected) return
        connected = false
        Thread({ recoverAfterCoreStop() }, "vpn-core-recover").start()
    }

    private fun recoverAfterCoreStop() {
        try {
            closeCore()
            val store = SessionStore(this)
            val current = store.load() ?: error("missing session")
            val refreshed = refreshSession(store, current)
            sessionAccessError(refreshed)?.let {
                stopTunnel(it)
                return
            }
            if (stopping || !hasNewConnection(current, refreshed)) {
                error("no newer node")
            }
            startCore(refreshed)
            connected = true
            TunnelRuntime.update(TunnelStatus.CONNECTED)
        } catch (_: Exception) {
            if (!stopping) stopTunnel("VPN Core 已退出，请重连")
        }
    }

    override fun serviceReload() = Unit
    override fun getSystemProxyStatus(): SystemProxyStatus = SystemProxyStatus().apply {
        available = false
        enabled = false
    }
    override fun setSystemProxyEnabled(isEnabled: Boolean) = Unit
    override fun writeDebugMessage(message: String?) = Unit

    private class StringArray(private val values: List<String>) : StringIterator {
        private var index = 0
        override fun len(): Int = values.size
        override fun hasNext(): Boolean = index < values.size
        override fun next(): String = values[index++]
    }

    private class NetworkArray(private val values: List<BoxNetworkInterface>) : NetworkInterfaceIterator {
        private var index = 0
        override fun hasNext(): Boolean = index < values.size
        override fun next(): BoxNetworkInterface = values[index++]
    }

    companion object {
        private const val ACTION_STOP = "win.niin.sam.hysteria.STOP"
        private const val CHANNEL_ID = "vpn"
        private const val NOTIFICATION_ID = 1001

        fun start(context: Context) {
            val intent = Intent(context, TunnelService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            context.startService(Intent(context, TunnelService::class.java).setAction(ACTION_STOP))
        }
    }
}
