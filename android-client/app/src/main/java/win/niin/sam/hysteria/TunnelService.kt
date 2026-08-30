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
import androidx.compose.runtime.mutableIntStateOf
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
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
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

internal fun shouldRecoverCore(stopping: Boolean, connected: Boolean) = !stopping && connected

internal enum class ActiveCore { TARGET, OLD, NONE }

internal data class SwitchTransactionResult(
    val activeCore: ActiveCore,
    val error: Throwable? = null,
    val rollbackError: Throwable? = null,
    val rollbackAttempted: Boolean = false,
)

internal fun <T> runSwitchTransaction(
    fetchTarget: () -> T,
    checkTarget: (T) -> Unit,
    stopOld: () -> Unit,
    startTarget: (T) -> Unit,
    commitTarget: (T) -> Unit,
    closeTarget: () -> Unit,
    restartOld: () -> Unit,
): SwitchTransactionResult {
    val target = try {
        fetchTarget().also(checkTarget)
    } catch (error: Throwable) {
        return SwitchTransactionResult(ActiveCore.OLD, error)
    }
    try {
        stopOld()
        startTarget(target)
        commitTarget(target)
        return SwitchTransactionResult(ActiveCore.TARGET)
    } catch (error: Throwable) {
        runCatching(closeTarget)
        return try {
            restartOld()
            SwitchTransactionResult(ActiveCore.OLD, error, rollbackAttempted = true)
        } catch (rollbackError: Throwable) {
            SwitchTransactionResult(
                ActiveCore.NONE,
                error,
                rollbackError,
                rollbackAttempted = true,
            )
        }
    }
}

internal object TunnelRuntime {
    var status by mutableStateOf(TunnelStatus.STOPPED)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    var activeNodeId by mutableStateOf<String?>(null)
        private set
    var sessionRevision by mutableIntStateOf(0)
        private set

    private val main = Handler(Looper.getMainLooper())

    fun update(
        status: TunnelStatus,
        error: String? = null,
        activeNodeId: String? = null,
    ) {
        main.post {
            this.status = status
            this.error = error
            this.activeNodeId = if (status == TunnelStatus.CONNECTED) activeNodeId else null
        }
    }

    fun notifySessionChanged() {
        main.post { sessionRevision += 1 }
    }
}

class TunnelService : VpnService(), PlatformInterface, CommandServerHandler {
    private val connectivity by lazy { getSystemService(ConnectivityManager::class.java) }
    private val mainHandler = Handler(Looper.getMainLooper())
    private var commandServer: CommandServer? = null
    private var fileDescriptor: ParcelFileDescriptor? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private val profileRefreshRunning = AtomicBoolean(false)
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var accountRefreshJob: Job? = null
    private val lifecycleLock = Any()
    @Volatile private var connected = false
    @Volatile private var stopping = false

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        startForeground(NOTIFICATION_ID, notification("正在建立加密连接"))
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> Thread({
                synchronized(lifecycleLock) { stopTunnelLocked() }
            }, "vpn-stop").start()
            ACTION_SWITCH -> {
                val nodeId = intent.getStringExtra(EXTRA_NODE_ID)
                if (nodeId != null && NODE_ID.matches(nodeId)) {
                    Thread({
                        synchronized(lifecycleLock) { switchNodeLocked(nodeId) }
                    }, "vpn-switch").start()
                }
            }
            ACTION_REFRESH -> serviceScope.launch { refreshAccountProfile() }
            else -> Thread({
                synchronized(lifecycleLock) {
                    if (commandServer == null && !stopping) {
                        TunnelRuntime.update(TunnelStatus.STARTING)
                        startTunnelLocked()
                    }
                }
            }, "vpn-start").start()
        }
        return Service.START_STICKY
    }

    override fun onBind(intent: Intent): IBinder? = super.onBind(intent)

    override fun onRevoke() {
        Thread({
            synchronized(lifecycleLock) { stopTunnelLocked() }
        }, "vpn-revoke").start()
    }

    override fun onDestroy() {
        synchronized(lifecycleLock) {
            if (!stopping) closeCoreLocked()
        }
        serviceScope.cancel()
        super.onDestroy()
    }

    private fun startTunnelLocked() {
        var failure = "VPN 启动失败，请重试"
        try {
            if (ClientUpdateRuntime.isRequired()) throw UpdateRequiredException()
            val store = SessionStore(this)
            var session = store.load() ?: error("需要重新激活")
            session = refreshSessionLocked(store, session)
            val denied = sessionAccessError(session)
            if (denied != null) {
                failure = denied
                error(denied)
            }
            try {
                startCoreLocked(session)
            } catch (firstError: Exception) {
                closeCoreLocked()
                val retry = refreshSessionLocked(store, session)
                if (!hasNewConnection(session, retry)) throw firstError
                session = retry
                sessionAccessError(session)?.let {
                    failure = it
                    error(it)
                }
                startCoreLocked(session)
            }
            getSystemService(NotificationManager::class.java)
                .notify(
                    NOTIFICATION_ID,
                    notification("${session.connection.nodeId.ifEmpty { "当前节点" }} · 已连接"),
                )
            TunnelRuntime.update(
                TunnelStatus.CONNECTED,
                activeNodeId = session.connection.nodeId,
            )
        } catch (error: Exception) {
            failure = error.message ?: failure
            closeCoreLocked()
            TunnelRuntime.update(TunnelStatus.STOPPED, failure)
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
        }
    }

    private fun startCoreLocked(session: ClientSession) {
        val config = SingBoxConfig.build(session.connection)
        Libbox.checkConfig(config)
        val server = CommandServer(this, this)
        try {
            server.start()
            server.startOrReloadService(config, OverrideOptions())
            check(fileDescriptor != null) { "无法建立系统 VPN" }
            commandServer = server
            connected = true
            startAccountRefreshLoop()
        } catch (error: Exception) {
            runCatching { server.closeService() }
            runCatching { fileDescriptor?.close() }
            fileDescriptor = null
            runCatching { server.close() }
            throw error
        }
    }

    private fun refreshSessionLocked(store: SessionStore, current: ClientSession): ClientSession {
        val refreshed = runCatching {
            runBlocking {
                val latest = store.load() ?: throw IllegalStateException("需要重新登录")
                val candidate = ControlApi.refresh(latest, store.deviceId())
                if (candidate.connection != latest.connection) {
                    Libbox.checkConfig(SingBoxConfig.build(candidate.connection))
                }
                try {
                    store.commitRefreshedSession(latest, candidate)
                } catch (error: Exception) {
                    if (sessionAccessError(candidate) != null) candidate else throw error
                }
            }
        }
        return selectRefreshedSession(current, refreshed, store.load())
    }

    private fun refreshAfterNetworkChange() {
        if (!connected || !profileRefreshRunning.compareAndSet(false, true)) return
        Thread({
            try {
                synchronized(lifecycleLock) { refreshRunningSessionLocked() }
            } finally {
                profileRefreshRunning.set(false)
            }
        }, "vpn-profile-refresh").start()
    }

    private fun startAccountRefreshLoop() {
        accountRefreshJob?.cancel()
        accountRefreshJob = serviceScope.launch {
            runPeriodicAccountRefresh(
                initialDelayMillis = ACCOUNT_REFRESH_INTERVAL_MILLIS,
            ) {
                refreshAccountProfile()
            }
        }
    }

    private suspend fun refreshAccountProfile() {
        if (
            !connected || stopping ||
            !profileRefreshRunning.compareAndSet(false, true)
        ) return
        try {
            val refreshed = AccountProfileRefresher.refresh(
                SessionStore(this@TunnelService),
            ) ?: return
            synchronized(lifecycleLock) {
                if (!connected || stopping) return@synchronized
                val denied = sessionAccessError(refreshed.session)
                if (denied != null) {
                    stopTunnelLocked(denied)
                } else if (refreshed.changed) {
                    TunnelRuntime.update(
                        TunnelStatus.CONNECTED,
                        activeNodeId = refreshed.session.connection.nodeId,
                    )
                }
            }
        } catch (_: UpdateRequiredException) {
            // A mandatory update prevents the next connection; it never tears down this one.
        } finally {
            profileRefreshRunning.set(false)
        }
    }

    private fun switchNodeLocked(nodeId: String) {
        if (stopping || !connected || commandServer == null) {
            TunnelRuntime.update(TunnelStatus.STOPPED, "请先建立 VPN 连接")
            return
        }
        val store = SessionStore(this)
        val old = store.load() ?: run {
            stopTunnelLocked("需要重新登录")
            return
        }
        if (ClientUpdateRuntime.isRequired()) {
            TunnelRuntime.update(
                TunnelStatus.CONNECTED,
                UPDATE_REQUIRED_MESSAGE,
                activeNodeId = old.connection.nodeId,
            )
            return
        }
        var committed: ClientSession? = null
        val result = runSwitchTransaction(
            fetchTarget = { runBlocking { ControlApi.nodeConfig(old, nodeId) } },
            checkTarget = { target ->
                Libbox.checkConfig(SingBoxConfig.build(target))
                TunnelRuntime.update(TunnelStatus.STARTING)
            },
            stopOld = ::closeCoreLocked,
            startTarget = { target -> startCoreLocked(old.copy(connection = target)) },
            commitTarget = { target ->
                committed = store.commitSelectedConnection(old, target)
            },
            closeTarget = ::closeCoreLocked,
            restartOld = { startCoreLocked(old) },
        )
        if (result.error is UpdateRequiredException) {
            TunnelRuntime.update(
                TunnelStatus.CONNECTED,
                result.error.message,
                activeNodeId = old.connection.nodeId,
            )
            return
        }
        finishSwitchLocked(result, old, committed, "切换失败")
    }

    private fun refreshRunningSessionLocked() {
        if (stopping || !connected || commandServer == null) return
        if (ClientUpdateRuntime.isRequired()) return
        val store = SessionStore(this)
        val current = store.load() ?: return
        val candidate = try {
            runBlocking { ControlApi.refresh(current, store.deviceId()) }
        } catch (_: NodeUnavailableException) {
            return
        } catch (_: UpdateRequiredException) {
            return
        } catch (_: Exception) {
            return
        }
        sessionAccessError(candidate)?.let { denied ->
            runCatching { store.commitRefreshedSession(current, candidate) }
            stopTunnelLocked(denied)
            return
        }
        if (candidate == current) return
        if (!hasNewConnection(current, candidate)) {
            val committed = runCatching {
                store.commitRefreshedSession(current, candidate)
            }.getOrNull() ?: return
            TunnelRuntime.update(
                TunnelStatus.CONNECTED,
                activeNodeId = committed.connection.nodeId,
            )
            return
        }

        var committed: ClientSession? = null
        val result = runSwitchTransaction(
            fetchTarget = { candidate.connection },
            checkTarget = { target ->
                Libbox.checkConfig(SingBoxConfig.build(target))
                TunnelRuntime.update(TunnelStatus.STARTING)
            },
            stopOld = ::closeCoreLocked,
            startTarget = { target -> startCoreLocked(candidate.copy(connection = target)) },
            commitTarget = {
                committed = store.commitRefreshedSession(current, candidate)
            },
            closeTarget = ::closeCoreLocked,
            restartOld = { startCoreLocked(current) },
        )
        finishSwitchLocked(result, current, committed, "线路更新失败")
    }

    private fun finishSwitchLocked(
        result: SwitchTransactionResult,
        old: ClientSession,
        committed: ClientSession?,
        failurePrefix: String,
    ) {
        when (result.activeCore) {
            ActiveCore.TARGET -> {
                val active = checkNotNull(committed)
                getSystemService(NotificationManager::class.java).notify(
                    NOTIFICATION_ID,
                    notification("${active.connection.nodeId} · 已连接"),
                )
                TunnelRuntime.update(
                    TunnelStatus.CONNECTED,
                    activeNodeId = active.connection.nodeId,
                )
            }
            ActiveCore.OLD -> {
                val message = if (result.rollbackAttempted) {
                    "$failurePrefix，已恢复原线路"
                } else {
                    result.error?.message ?: "$failurePrefix，原线路未变"
                }
                getSystemService(NotificationManager::class.java).notify(
                    NOTIFICATION_ID,
                    notification("${old.connection.nodeId.ifEmpty { "当前节点" }} · 已连接"),
                )
                TunnelRuntime.update(
                    TunnelStatus.CONNECTED,
                    message,
                    activeNodeId = old.connection.nodeId,
                )
            }
            ActiveCore.NONE -> {
                val rollback = result.rollbackError?.message ?: "未知错误"
                stopTunnelLocked("$failurePrefix，原线路恢复失败：$rollback")
            }
        }
    }

    private fun stopTunnelLocked(error: String? = null) {
        if (stopping) return
        stopping = true
        closeCoreLocked()
        TunnelRuntime.update(TunnelStatus.STOPPED, error)
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun closeCoreLocked() {
        connected = false
        accountRefreshJob?.cancel()
        accountRefreshJob = null
        runCatching { commandServer?.closeService() }
        runCatching { fileDescriptor?.close() }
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
        if (!shouldRecoverCore(stopping, connected)) return
        connected = false
        TunnelRuntime.update(TunnelStatus.STARTING, "连接中断，正在重连")
        Thread({
            synchronized(lifecycleLock) { recoverAfterCoreStopLocked() }
        }, "vpn-core-recover").start()
    }

    private fun recoverAfterCoreStopLocked() {
        try {
            closeCoreLocked()
            if (ClientUpdateRuntime.isRequired()) throw UpdateRequiredException()
            val store = SessionStore(this)
            val current = store.load() ?: error("missing session")
            sessionAccessError(current)?.let {
                stopTunnelLocked(it)
                return
            }
            try {
                startCoreLocked(current)
            } catch (firstError: Exception) {
                closeCoreLocked()
                val refreshed = refreshSessionLocked(store, current)
                if (!hasNewConnection(current, refreshed)) throw firstError
                sessionAccessError(refreshed)?.let {
                    stopTunnelLocked(it)
                    return
                }
                startCoreLocked(refreshed)
            }
            val active = store.load() ?: current
            getSystemService(NotificationManager::class.java).notify(
                NOTIFICATION_ID,
                notification("${active.connection.nodeId.ifEmpty { "当前节点" }} · 已连接"),
            )
            TunnelRuntime.update(
                TunnelStatus.CONNECTED,
                activeNodeId = active.connection.nodeId,
            )
        } catch (error: UpdateRequiredException) {
            if (!stopping) stopTunnelLocked(error.message)
        } catch (_: Exception) {
            if (!stopping) stopTunnelLocked("VPN Core 已退出，请重连")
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
        private const val ACTION_SWITCH = "win.niin.sam.hysteria.SWITCH"
        private const val ACTION_REFRESH = "win.niin.sam.hysteria.REFRESH"
        private const val EXTRA_NODE_ID = "node_id"
        private const val CHANNEL_ID = "vpn"
        private const val NOTIFICATION_ID = 1001
        private val NODE_ID = Regex("^[a-z0-9][a-z0-9_-]{0,63}$")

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

        fun switchNode(context: Context, nodeId: String) {
            require(NODE_ID.matches(nodeId)) { "invalid node" }
            context.startService(
                Intent(context, TunnelService::class.java)
                    .setAction(ACTION_SWITCH)
                    .putExtra(EXTRA_NODE_ID, nodeId),
            )
        }

        fun refresh(context: Context) {
            context.startService(Intent(context, TunnelService::class.java).setAction(ACTION_REFRESH))
        }
    }
}
