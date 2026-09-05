package win.niin.sam.hysteria

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.net.TrafficStats
import android.net.VpnService
import android.os.Build
import android.os.Process
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.filled.Bolt
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.LocationOn
import androidx.compose.material.icons.outlined.RadioButtonUnchecked
import androidx.compose.material.icons.outlined.Upload
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import io.nekohasekai.libbox.Libbox
import java.util.Locale

private val CardShape = RoundedCornerShape(20.dp)
private const val PORTAL_URL = "https://download.samutcheck.pro/portal"

internal fun samColorScheme(dark: Boolean): ColorScheme = if (dark) darkColorScheme(
    primary = Color(0xFFC8B3E6), onPrimary = Color(0xFF30233F),
    primaryContainer = Color(0xFF302B3B), onPrimaryContainer = Color(0xFFE9DFF5),
    secondary = Color(0xFFC0BBC9), onSecondary = Color(0xFF2E2B35),
    background = Color(0xFF111216), onBackground = Color(0xFFE8E7ED),
    surface = Color(0xFF191A20), onSurface = Color(0xFFE8E7ED),
    surfaceContainerLow = Color(0xFF191A20), surfaceContainer = Color(0xFF202127),
    surfaceContainerHigh = Color(0xFF272830), onSurfaceVariant = Color(0xFFB4B2C0),
    outline = Color(0xFF85818F), outlineVariant = Color(0xFF38363F),
) else lightColorScheme(
    primary = Color(0xFF6B548C), onPrimary = Color.White,
    primaryContainer = Color(0xFFECE5F4), onPrimaryContainer = Color(0xFF30233F),
    secondary = Color(0xFF625D6A), onSecondary = Color.White,
    background = Color(0xFFF7F7FA), onBackground = Color(0xFF24222A),
    surface = Color(0xFFFFFFFF), onSurface = Color(0xFF24222A),
    surfaceContainerLow = Color(0xFFFFFFFF), surfaceContainer = Color(0xFFF0EEF4),
    surfaceContainerHigh = Color(0xFFE9E6EF), onSurfaceVariant = Color(0xFF66616F),
    outline = Color(0xFF807887), outlineVariant = Color(0xFFDDD8E3),
)

@Composable
internal fun SamTheme(dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = samColorScheme(dark), typography = ManropeTypography, content = content)
}

private val ManropeFamily = FontFamily(Font(R.font.manrope_variable))
private val ManropeTypography = Typography().let { base ->
    Typography(
        displayLarge = base.displayLarge.copy(fontFamily = ManropeFamily),
        displayMedium = base.displayMedium.copy(fontFamily = ManropeFamily),
        displaySmall = base.displaySmall.copy(fontFamily = ManropeFamily),
        headlineLarge = base.headlineLarge.copy(fontFamily = ManropeFamily),
        headlineMedium = base.headlineMedium.copy(fontFamily = ManropeFamily),
        headlineSmall = base.headlineSmall.copy(fontFamily = ManropeFamily),
        titleLarge = base.titleLarge.copy(fontFamily = ManropeFamily),
        titleMedium = base.titleMedium.copy(fontFamily = ManropeFamily),
        titleSmall = base.titleSmall.copy(fontFamily = ManropeFamily),
        bodyLarge = base.bodyLarge.copy(fontFamily = ManropeFamily),
        bodyMedium = base.bodyMedium.copy(fontFamily = ManropeFamily),
        bodySmall = base.bodySmall.copy(fontFamily = ManropeFamily),
        labelLarge = base.labelLarge.copy(fontFamily = ManropeFamily),
        labelMedium = base.labelMedium.copy(fontFamily = ManropeFamily),
        labelSmall = base.labelSmall.copy(fontFamily = ManropeFamily),
    )
}

internal data class ConnectionUiState(
    val status: TunnelStatus = TunnelStatus.STOPPED,
    val download: String = "—",
    val upload: String = "—",
) {
    val connected: Boolean get() = status == TunnelStatus.CONNECTED
    val statusText: String get() = when (status) {
        TunnelStatus.STOPPED -> "未连接"
        TunnelStatus.STARTING -> "连接中"
        TunnelStatus.CONNECTED -> "已连接"
    }
    val action: String get() = when (status) {
        TunnelStatus.STOPPED -> "连接"
        TunnelStatus.STARTING -> "稍候"
        TunnelStatus.CONNECTED -> "断开"
    }
}

@Composable
fun SamHysteriaApp() {
    val context = LocalContext.current
    val store = remember { SessionStore(context) }
    var session by remember { mutableStateOf<ClientSession?>(null) }
    var sessionLoaded by remember { mutableStateOf(false) }
    var storageError by remember { mutableStateOf<String?>(null) }
    var storageRetry by remember { mutableIntStateOf(0) }
    var showAccountEntry by remember { mutableStateOf(true) }
    var accountNotice by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val tunnelStatus = TunnelRuntime.status
    val sessionRevision = TunnelRuntime.sessionRevision
    val updateRequired = ClientUpdateRuntime.required
    val updateNotice = ClientUpdateRuntime.notice
    var download by remember { mutableStateOf("—") }
    var upload by remember { mutableStateOf("—") }
    var nodes by remember { mutableStateOf(emptyList<NodeInfo>()) }
    var nodesLoading by remember { mutableStateOf(false) }
    var showNodeSheet by remember { mutableStateOf(false) }
    var nodeError by remember { mutableStateOf<String?>(null) }
    var selectingNodeId by remember { mutableStateOf<String?>(null) }

    suspend fun refreshNodes(current: ClientSession) {
        if (current.accountSession == null) return
        nodesLoading = true
        try {
            nodes = ControlApi.nodes(current)
            nodeError = null
        } catch (error: Exception) {
            if (error is kotlinx.coroutines.CancellationException) throw error
            nodeError = error.message ?: "线路列表暂时无法加载"
        } finally {
            nodesLoading = false
        }
    }

    suspend fun refreshStoppedSession(): ClientSession {
        val expected = withContext(Dispatchers.IO) { store.load() } ?: throw IllegalStateException("需要重新登录")
        val candidate = ControlApi.refresh(expected)
        if (candidate.connection != expected.connection) {
            Libbox.checkConfig(SingBoxConfig.build(candidate.connection))
        }
        return withContext(Dispatchers.IO) { store.commitRefreshedSession(expected, candidate) }
    }

    LaunchedEffect(sessionRevision, storageRetry) {
        withContext(Dispatchers.IO) { runCatching { store.load() } }
            .onSuccess { session = it; storageError = null }
            .onFailure { storageError = it.message }
        sessionLoaded = true
    }

    LaunchedEffect(session?.accountSession?.token) {
        session?.let { refreshNodes(it) }
    }

    LaunchedEffect(showNodeSheet, session?.accountSession?.token) {
        if (showNodeSheet) session?.let { refreshNodes(it) }
    }

    LaunchedEffect(session, tunnelStatus, updateRequired) {
        val denied = session?.let(::sessionAccessError)
        accountNotice = accountAccessNotice(session, updateRequired)
        if (denied != null && tunnelStatus == TunnelStatus.CONNECTED) TunnelService.stop()
    }

    LaunchedEffect(tunnelStatus) {
        if (tunnelStatus != TunnelStatus.CONNECTED) {
            download = "—"
            upload = "—"
            return@LaunchedEffect
        }
        var previousRx = TrafficStats.getUidRxBytes(Process.myUid())
        var previousTx = TrafficStats.getUidTxBytes(Process.myUid())
        while (true) {
            delay(1_000)
            val rx = TrafficStats.getUidRxBytes(Process.myUid())
            val tx = TrafficStats.getUidTxBytes(Process.myUid())
            download = formatRate((rx - previousRx).coerceAtLeast(0))
            upload = formatRate((tx - previousTx).coerceAtLeast(0))
            previousRx = rx
            previousTx = tx
        }
    }

    val notificationPermission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { }
    val vpnPermission = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK) TunnelService.start(context)
    }

    fun connect() {
        if (ClientUpdateRuntime.isRequired()) {
            accountNotice = UPDATE_REQUIRED_MESSAGE
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        val permission = VpnService.prepare(context)
        if (permission == null) TunnelService.start(context) else vpnPermission.launch(permission)
    }

    val activeSession = session
    val selectedNodeId = activeSession?.let {
        TunnelRuntime.activeNodeId ?: it.selectedNodeId ?: it.connection.nodeId
    }.orEmpty()
    val premiumTheme = activeSession != null && isPremiumLine(selectedNodeId, nodes)

    SamTheme {
        Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            if (!sessionLoaded) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
            } else if (storageError != null) {
                Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(24.dp),
                    verticalArrangement = Arrangement.Center) {
                    Text("账号暂时无法读取", style = MaterialTheme.typography.headlineSmall)
                    Text(storageError.orEmpty(), modifier = Modifier.padding(vertical = 16.dp))
                    Button(onClick = { storageRetry += 1 }) { Text("重试") }
                }
            } else if (activeSession == null) {
                if (showAccountEntry) {
                    AccountEntryScreen(
                        onBack = { showAccountEntry = false },
                        onSubmit = { identity, password, onResult ->
                            scope.launch {
                                try {
                                    val device = withContext(Dispatchers.IO) { store.pendingDevice() }
                                    val loggedIn = ControlApi.login(identity, password, device)
                                    val committed = withContext(Dispatchers.IO) { store.save(loggedIn, device.id) }
                                    accountNotice = null
                                    session = committed
                                    onResult(null)
                                } catch (error: Exception) {
                                    if (error is kotlinx.coroutines.CancellationException) throw error
                                    onResult(error.message ?: "登录失败，请重试")
                                }
                            }
                        },
                    )
                } else {
                    RegistrationScreen(
                        onShowLogin = { showAccountEntry = true },
                    ) { code, accountName, tag, password, onResult ->
                        scope.launch {
                            try {
                                val device = withContext(Dispatchers.IO) { store.pendingDevice() }
                                val activated = ControlApi.register(
                                    code, accountName, tag, password, device,
                                )
                                val committed = withContext(Dispatchers.IO) { store.save(activated, device.id) }
                                session = committed
                                onResult(null)
                            } catch (error: Exception) {
                                if (error is kotlinx.coroutines.CancellationException) throw error
                                onResult(error.message ?: "激活失败，请重试")
                            }
                        }
                    }
                }
            } else {
                HomeScreen(
                    session = activeSession,
                    connection = ConnectionUiState(tunnelStatus, download, upload),
                    error = TunnelRuntime.error,
                    accountNotice = accountNotice,
                    onRetryAccount = { onResult ->
                        if (ClientUpdateRuntime.isRequired()) {
                            onResult(UPDATE_REQUIRED_MESSAGE)
                            return@HomeScreen
                        }
                        if (tunnelStatus != TunnelStatus.STOPPED) {
                            TunnelService.refresh()
                            onResult(null)
                            return@HomeScreen
                        }
                        scope.launch {
                            try {
                                val committed = refreshStoppedSession()
                                accountNotice = null
                                session = committed
                                onResult(null)
                            } catch (error: Exception) {
                                if (error is kotlinx.coroutines.CancellationException) throw error
                                onResult(error.message ?: "同步失败，请重试")
                            }
                        }
                    },
                    onLogin = { password, onResult ->
                        scope.launch {
                            try {
                                val current = withContext(Dispatchers.IO) { store.load() }
                                    ?: throw IllegalStateException("需要重新登录")
                                val committed = if (current.accountSession == null || current.migration?.claimed != true) {
                                    val device = withContext(Dispatchers.IO) { store.pendingDevice() }
                                    val candidate = ControlApi.login(current.account.identity, password, device)
                                    withContext(Dispatchers.IO) { store.commitLogin(current, candidate, device.id) }
                                } else {
                                    store.update { ControlApi.login(it, store.deviceId(), password) }
                                }
                                accountNotice = null
                                session = committed
                                onResult(null)
                            } catch (error: Exception) {
                                if (error is kotlinx.coroutines.CancellationException) throw error
                                onResult(error.message ?: "登录失败，请重试")
                            }
                        }
                    },
                    onToggle = {
                        when (tunnelStatus) {
                            TunnelStatus.STOPPED -> connect()
                            TunnelStatus.CONNECTED -> TunnelService.stop()
                            TunnelStatus.STARTING -> Unit
                        }
                    },
                    currentNode = currentNode(activeSession, nodes, selectedNodeId),
                    premiumLine = premiumTheme,
                    onOpenNodes = { showNodeSheet = true },
                )
            }
        }
        if (showNodeSheet && activeSession != null) {
            NodeSelectorSheet(
                nodes = nodes,
                currentNodeId = TunnelRuntime.activeNodeId
                    ?: activeSession.selectedNodeId
                    ?: activeSession.connection.nodeId,
                loading = nodesLoading,
                selectingNodeId = selectingNodeId,
                error = nodeError,
                onDismiss = { if (selectingNodeId == null) showNodeSheet = false },
                onSelect = { node ->
                    if (!node.canSelect || selectingNodeId != null) return@NodeSelectorSheet
                    val currentId = TunnelRuntime.activeNodeId
                        ?: activeSession.selectedNodeId
                        ?: activeSession.connection.nodeId
                    if (node.nodeId == currentId) {
                        showNodeSheet = false
                    } else if (tunnelStatus == TunnelStatus.CONNECTED) {
                        TunnelService.switchNode(node.nodeId)
                        showNodeSheet = false
                    } else if (tunnelStatus == TunnelStatus.STARTING) {
                        nodeError = "请等待当前操作完成"
                    } else {
                        scope.launch {
                            selectingNodeId = node.nodeId
                            nodeError = null
                            try {
                                val expected = withContext(Dispatchers.IO) { store.load() } ?: throw IllegalStateException("需要重新登录")
                                val target = ControlApi.nodeConfig(expected, node.nodeId)
                                Libbox.checkConfig(SingBoxConfig.build(target))
                                session = withContext(Dispatchers.IO) { store.commitSelectedConnection(expected, target) }
                                showNodeSheet = false
                            } catch (error: Exception) {
                                if (error is kotlinx.coroutines.CancellationException) throw error
                                nodeError = error.message ?: "切换线路失败"
                            } finally {
                                selectingNodeId = null
                            }
                        }
                    }
                },
            )
        }
        if (updateNotice != null) {
            AlertDialog(
                onDismissRequest = {
                    if (!updateNotice.mandatory) ClientUpdateRuntime.dismissOptional()
                },
                title = { Text("发现新版本 ${updateNotice.version}") },
                text = {
                    Text(
                        updateNotice.notes.ifBlank {
                            if (updateNotice.mandatory) UPDATE_REQUIRED_MESSAGE else "新版本现已可用。"
                        },
                    )
                },
                confirmButton = {
                    TextButton(
                        onClick = {
                            runCatching {
                                context.startActivity(
                                    Intent(Intent.ACTION_VIEW, Uri.parse(updateNotice.downloadUrl)),
                                )
                            }
                            if (!updateNotice.mandatory) ClientUpdateRuntime.dismissOptional()
                        },
                    ) { Text("下载") }
                },
                dismissButton = {
                    if (!updateNotice.mandatory) {
                        TextButton(onClick = ClientUpdateRuntime::dismissOptional) { Text("稍后") }
                    }
                },
            )
        }
    }
}

@Composable
private fun RegistrationScreen(
    onShowLogin: () -> Unit,
    onRegister: (String, String, String, String, (String?) -> Unit) -> Unit,
) {
    var code by remember { mutableStateOf("") }
    var account by remember { mutableStateOf("") }
    var tag by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    fun submit() {
        if (loading) return
        if (!Regex("^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$").matches(account) ||
            !Regex("^[A-Za-z0-9_-]{16,128}$").matches(code) ||
            !Regex("^[A-Za-z0-9]{4}$").matches(tag) ||
            password.length !in 8..128
        ) {
            error = "请检查激活码、账号、tag 和密码"
            return
        }
        loading = true
        error = null
        onRegister(code, account, tag, password) { message ->
            loading = false
            error = message
        }
    }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).statusBarsPadding()
            .navigationBarsPadding().imePadding().padding(horizontal = 28.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Image(
            painter = painterResource(R.drawable.avatar),
            contentDescription = "Sam",
            contentScale = ContentScale.Crop,
            modifier = Modifier.size(72.dp).clip(CircleShape).border(8.dp, MaterialTheme.colorScheme.outlineVariant, CircleShape),
        )
        Spacer(Modifier.height(24.dp))
        Text("创建 Sam's Hysteria2 账号", color = MaterialTheme.colorScheme.onSurface, fontSize = 29.sp, lineHeight = 34.sp, fontWeight = FontWeight.SemiBold)
        Spacer(Modifier.height(8.dp))
        Text("激活码仅在注册时使用，之后使用完整账号和密码登录。", color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 15.sp, lineHeight = 22.sp)
        Spacer(Modifier.height(28.dp))
        OutlinedTextField(
            value = code,
            onValueChange = { code = it.trim() },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("激活码") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
        )
        Spacer(Modifier.height(14.dp))
        OutlinedTextField(
            value = account,
            onValueChange = { account = it.trim() },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("账号名") },
            supportingText = { Text("1–32 位英文字母、数字、点、下划线或连字符") },
            singleLine = true,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
        )
        Spacer(Modifier.height(14.dp))
        OutlinedTextField(
            value = tag,
            onValueChange = { tag = it.trim().take(4) },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("自选 tag") },
            supportingText = { Text("4 位英文字母或数字；完整账号为 name#tag") },
            singleLine = true,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
        )
        Spacer(Modifier.height(14.dp))
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("密码（至少 8 位）") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { submit() }),
        )
        if (error != null) {
            Spacer(Modifier.height(8.dp))
            Text(error.orEmpty(), color = MaterialTheme.colorScheme.error, fontSize = 14.sp)
        }
        Spacer(Modifier.height(20.dp))
        Button(
            onClick = { submit() },
            enabled = !loading,
            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.primary),
            modifier = Modifier.fillMaxWidth().height(52.dp),
        ) {
            if (loading) {
                CircularProgressIndicator(Modifier.size(20.dp), color = MaterialTheme.colorScheme.onPrimary, strokeWidth = 2.dp)
            } else {
                Text("创建账号", fontSize = 16.sp, fontWeight = FontWeight.Bold)
            }
        }
        TextButton(onClick = onShowLogin, modifier = Modifier.align(Alignment.CenterHorizontally)) {
            Text("已有账号？登录")
        }
    }
}

@Composable
private fun AccountEntryScreen(
    onBack: () -> Unit,
    onSubmit: (String, String, (String?) -> Unit) -> Unit,
) {
    var identity by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    fun submit() {
        if (loading) return
        if (!Regex("^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}#[^#\\s]{4}$").matches(identity) ||
            password.length !in 8..128
        ) {
            error = "请检查账号和密码"
            return
        }
        loading = true
        error = null
        onSubmit(identity, password) { message ->
            loading = false
            error = message
        }
    }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).statusBarsPadding()
            .navigationBarsPadding().imePadding().padding(horizontal = 28.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Text("登录 Sam's Hysteria2", color = MaterialTheme.colorScheme.onSurface, fontSize = 29.sp, lineHeight = 34.sp, fontWeight = FontWeight.SemiBold)
        Spacer(Modifier.height(8.dp))
        Text("使用完整账号和密码登录。", color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 15.sp, lineHeight = 22.sp)
        Spacer(Modifier.height(24.dp))
        OutlinedTextField(
            value = identity,
            onValueChange = { identity = it.trim() },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("账号 name#tag") },
            singleLine = true,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
        )
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("密码（至少 8 位）") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { submit() }),
        )
        error?.let {
            Spacer(Modifier.height(8.dp))
            Text(it, color = MaterialTheme.colorScheme.error, fontSize = 14.sp)
        }
        Spacer(Modifier.height(16.dp))
        Button(
            onClick = { submit() },
            enabled = !loading,
            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.primary),
            modifier = Modifier.fillMaxWidth().height(52.dp),
        ) {
            if (loading) CircularProgressIndicator(Modifier.size(20.dp), color = MaterialTheme.colorScheme.onPrimary, strokeWidth = 2.dp)
            else Text("登录", fontSize = 16.sp, fontWeight = FontWeight.Bold)
        }
        PortalLink("忘记密码或尚未设置密码？前往 Portal")
        TextButton(onClick = onBack, modifier = Modifier.align(Alignment.CenterHorizontally)) {
            Text("创建账号")
        }
    }
}

@Composable
private fun HomeScreen(
    session: ClientSession,
    connection: ConnectionUiState,
    error: String?,
    accountNotice: String?,
    onRetryAccount: ((String?) -> Unit) -> Unit,
    onLogin: (String, (String?) -> Unit) -> Unit,
    onToggle: () -> Unit,
    currentNode: NodeInfo,
    premiumLine: Boolean,
    onOpenNodes: () -> Unit,
) {
    Column(
        modifier = Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)
            .verticalScroll(rememberScrollState()).statusBarsPadding().navigationBarsPadding().imePadding()
            .padding(start = 24.dp, top = 16.dp, end = 24.dp, bottom = 20.dp),
    ) {
        ProfileHeader()
        Spacer(Modifier.height(24.dp))
        ConnectionCard(connection, currentNode, premiumLine, error, onToggle, onOpenNodes)
        Spacer(Modifier.height(12.dp))
        TrafficCard(session)
        if (accountLoginRequired(session) || accountNotice != null) {
            Spacer(Modifier.height(12.dp))
            AccountAccessCard(
                session,
                accountNotice,
                onRetryAccount,
                onLogin,
            )
        }
        Spacer(Modifier.height(12.dp))
        SettingsCard()
    }
}

private fun currentNode(session: ClientSession, nodes: List<NodeInfo>, selected: String): NodeInfo {
    return nodes.firstOrNull { it.nodeId == selected } ?: NodeInfo(
        nodeId = selected.takeIf { Regex("^[a-z0-9][a-z0-9_-]{0,63}$").matches(it) } ?: "current",
        displayName = selected.ifEmpty { "当前节点" },
        lineDescription = "",
        accentToken = "blue",
        usageMultiplierTenths = 10,
        isDefault = false,
        selectable = session.accountSession != null,
        available = true,
        status = "unknown",
        unavailableReason = null,
    )
}

internal fun isPremiumLine(nodeId: String, nodes: List<NodeInfo>): Boolean {
    val node = nodes.firstOrNull { it.nodeId == nodeId }
    return if (node != null) showsPremiumLineNote(node) else nodeId == "my-prem" && nodes.isEmpty()
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun NodeSelectorSheet(
    nodes: List<NodeInfo>,
    currentNodeId: String,
    loading: Boolean,
    selectingNodeId: String?,
    error: String?,
    onDismiss: () -> Unit,
    onSelect: (NodeInfo) -> Unit,
) {
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = MaterialTheme.colorScheme.surface,
    ) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding(),
        ) {
            Column(Modifier.padding(start = 24.dp, end = 24.dp, bottom = 16.dp)) {
                Text("选择线路", color = MaterialTheme.colorScheme.onSurface, fontSize = 21.sp, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(5.dp))
                Text("仅在此 Android 设备上生效", color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 13.sp)
                if (error != null) {
                    Spacer(Modifier.height(10.dp))
                    Text(error, color = MaterialTheme.colorScheme.error, fontSize = 13.sp)
                }
            }
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            if (nodes.isEmpty()) {
                Box(
                    Modifier.fillMaxWidth().height(96.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    if (loading) {
                        CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
                    } else {
                        Text("暂无可用线路", color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 14.sp)
                    }
                }
            } else {
                nodes.forEachIndexed { index, node ->
                    NodeRow(
                        node = node,
                        selected = node.nodeId == currentNodeId,
                        loading = selectingNodeId == node.nodeId,
                        enabled = selectingNodeId == null,
                        onClick = { onSelect(node) },
                    )
                    if (index != nodes.lastIndex) {
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    }
                }
            }
            Text(
                "维护、离线或管理员未开放的线路保持显示但不可选择。",
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                fontSize = 12.sp,
                lineHeight = 18.sp,
                modifier = Modifier.padding(start = 24.dp, top = 14.dp, end = 24.dp, bottom = 22.dp),
            )
        }
    }
}

@Composable
private fun NodeRow(
    node: NodeInfo,
    selected: Boolean,
    loading: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    val premium = node.canSelect && showsPremiumLineNote(node)
    val status = nodeAvailabilityLabel(node)
    Row(
        modifier = Modifier.fillMaxWidth()
            .background(if (selected) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface)
            .semantics { stateDescription = if (selected) "当前线路，$status" else status }
            .selectable(selected = selected, enabled = enabled && node.canSelect, role = Role.RadioButton, onClick = onClick)
            .padding(horizontal = 24.dp, vertical = 18.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (loading) {
            CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
        } else {
            Icon(
                if (selected) Icons.Filled.CheckCircle else Icons.Outlined.RadioButtonUnchecked,
                contentDescription = null,
                tint = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.size(24.dp),
            )
        }
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(node.displayName,
                    color = when {
                        premium -> MaterialTheme.colorScheme.primary
                        node.canSelect -> MaterialTheme.colorScheme.onSurface
                        else -> MaterialTheme.colorScheme.onSurfaceVariant
                    },
                    style = MaterialTheme.typography.titleSmall,
                    modifier = Modifier.weight(1f, fill = false),
                )
                if (premium) {
                    Spacer(Modifier.width(4.dp))
                    Icon(Icons.Filled.Bolt, contentDescription = "高速线路",
                        tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(18.dp))
                }
            }
            Text(String.format(Locale.US, "%.1f× 用量", node.usageMultiplierTenths / 10.0),
                color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelMedium)
            if (node.lineDescription.isNotBlank()) {
                Spacer(Modifier.height(4.dp))
                Text(node.lineDescription, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall)
            }
            if (!node.canSelect) {
                Spacer(Modifier.height(4.dp))
                Text(status, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelMedium)
            }
        }
    }
}

internal fun nodeAvailabilityLabel(node: NodeInfo): String {
    if (node.canSelect) return "可用"
    return when (node.unavailableReason ?: node.status) {
        "closed" -> "未开放"
        "maintenance" -> "维护中"
        "shadow" -> "影子模式"
        "stale" -> "心跳过期"
        "stats_unavailable" -> "统计不可用"
        "cache_stale" -> "缓存未同步"
        "down" -> "离线"
        "degraded" -> "降级"
        "unknown" -> "未知"
        else -> "不可用"
    }
}

internal fun showsPremiumLineNote(node: NodeInfo): Boolean =
    node.accentToken == "gold"

@Composable
private fun AccountAccessCard(
    session: ClientSession,
    notice: String?,
    onRetry: ((String?) -> Unit) -> Unit,
    onLogin: (String, (String?) -> Unit) -> Unit,
) {
    var password by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val needsSetup = session.migration?.claimed != true
    Surface(color = MaterialTheme.colorScheme.surface, shape = CardShape) {
        Column(Modifier.fillMaxWidth().padding(20.dp)) {
            Text(if (needsSetup) "完善账号" else "账号需要同步", style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(8.dp))
            Text(notice ?: "在 United Portal 绑定邮箱并设置密码，然后在这里登录。", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
            PortalLink("打开 United Portal")
            OutlinedTextField(
                value = password, onValueChange = { password = it },
                label = { Text("账号密码") }, singleLine = true,
                visualTransformation = PasswordVisualTransformation(),
                modifier = Modifier.fillMaxWidth(),
            )
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                TextButton(enabled = !loading && password.length in 8..128, onClick = {
                    loading = true
                    onLogin(password) { message -> loading = false; error = message; if (message == null) password = "" }
                }) { Text("重新登录") }
                TextButton(enabled = !loading, onClick = {
                    loading = true
                    onRetry { message -> loading = false; error = message }
                }) { Text(if (loading) "同步中…" else "刷新账号") }
            }
        }
    }
}

@Composable
private fun ProfileHeader() {
    Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Image(painter = painterResource(R.drawable.avatar), contentDescription = "Sam",
            contentScale = ContentScale.Crop, modifier = Modifier.size(42.dp).clip(CircleShape))
        Spacer(Modifier.width(12.dp))
        Column {
            Text("Hysteria 2", style = MaterialTheme.typography.titleLarge)
            Text("Android Client · v${BuildConfig.VERSION_NAME}",
                color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun ConnectionCard(
    state: ConnectionUiState,
    node: NodeInfo,
    premiumLine: Boolean,
    error: String?,
    onToggle: () -> Unit,
    onOpenNodes: () -> Unit,
) {
    val background by animateColorAsState(
        targetValue = if (state.connected) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface,
        animationSpec = tween(280, easing = FastOutSlowInEasing), label = "connection background",
    )
    Surface(color = background, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(20.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("VPN", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelLarge)
                    AnimatedContent(targetState = state.statusText,
                        transitionSpec = { fadeIn(tween(180)) togetherWith fadeOut(tween(140)) },
                        label = "connection status",
                    ) { Text(it, style = MaterialTheme.typography.headlineMedium) }
                }
                Button(onClick = onToggle, enabled = state.status != TunnelStatus.STARTING,
                    modifier = Modifier.heightIn(min = 48.dp).semantics { stateDescription = state.statusText },
                ) {
                    if (state.status == TunnelStatus.STARTING) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(8.dp))
                    }
                    Text(state.action)
                }
            }
            error?.let {
                Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.padding(top = 12.dp))
            }
            Row(Modifier.fillMaxWidth().padding(top = 12.dp).clip(RoundedCornerShape(12.dp))
                .clickable(role = Role.Button, onClick = onOpenNodes).heightIn(min = 56.dp).padding(vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Outlined.LocationOn, contentDescription = null, modifier = Modifier.size(20.dp))
                Spacer(Modifier.width(8.dp))
                Column(Modifier.weight(1f)) {
                    Text(node.displayName, style = MaterialTheme.typography.titleSmall)
                    Text("更换线路", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
                }
                if (premiumLine) Icon(Icons.Filled.Bolt, contentDescription = "高速线路",
                    tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(18.dp))
                Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, contentDescription = null)
            }
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            Row(Modifier.fillMaxWidth().padding(top = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Metric(Modifier.weight(1f), Icons.Outlined.Download, state.download, "MB/s", "下载")
                Metric(Modifier.weight(1f), Icons.Outlined.Upload, state.upload, "MB/s", "上传")
            }
        }
    }
}

@Composable
private fun Metric(
    modifier: Modifier,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    value: String,
    unit: String,
    label: String,
) {
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(15.dp))
            Spacer(Modifier.width(4.dp))
            AnimatedContent(targetState = value, label = "$label value") { current ->
                Text(current, color = MaterialTheme.colorScheme.onSurface, style = MaterialTheme.typography.titleMedium)
            }
            Spacer(Modifier.width(3.dp))
            Text(unit, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelSmall)
        }
        Spacer(Modifier.height(2.dp))
        Text(label, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
    }
}

internal fun quotaProgress(used: Long, quota: Long): Float =
    if (quota <= 0L) { if (used > 0L) 1f else 0f }
    else (used.coerceAtLeast(0L).toDouble() / quota).coerceIn(0.0, 1.0).toFloat()

@Composable
private fun TrafficCard(session: ClientSession) {
    val used = session.subscription.usedBytes.coerceAtLeast(0L)
    val quota = session.subscription.quotaBytes.coerceAtLeast(0L)
    val target = quotaProgress(used, quota)
    val progress by animateFloatAsState(targetValue = target,
        animationSpec = tween(450, easing = FastOutSlowInEasing), label = "quota usage")
    Surface(color = MaterialTheme.colorScheme.surface, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(20.dp)) {
            Text("剩余流量", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(formatBytes((quota - used).coerceAtLeast(0L)), style = MaterialTheme.typography.headlineLarge,
                modifier = Modifier.padding(vertical = 8.dp))
            LinearProgressIndicator(progress = { progress }, modifier = Modifier.fillMaxWidth().height(6.dp),
                color = if (target >= 0.9f) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary,
                trackColor = MaterialTheme.colorScheme.surfaceContainerHigh)
            Text("已用 ${formatBytes(used)} / ${formatBytes(quota)}",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 10.dp))
            HorizontalDivider(Modifier.padding(vertical = 14.dp), color = MaterialTheme.colorScheme.outlineVariant)
            Text(session.account.displayName, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
private fun SettingsCard() {
    Surface(color = MaterialTheme.colorScheme.surface, shape = CardShape) {
        Column(Modifier.fillMaxWidth().padding(20.dp)) {
            Text("United Portal", style = MaterialTheme.typography.titleMedium)
            Text("账号安全 · 设备订阅 · 使用指南", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
            PortalLink("管理账号与订阅 ↗")
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            Text("全局代理 · 外观跟随系统", color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 12.dp))
        }
    }
}

@Composable
private fun PortalLink(label: String) {
    val uriHandler = LocalUriHandler.current
    var error by remember { mutableStateOf(false) }
    Column {
        TextButton(onClick = { error = runCatching { uriHandler.openUri(PORTAL_URL) }.isFailure }) { Text(label) }
        if (error) Text("无法打开浏览器，请访问 download.samutcheck.pro/portal", color = MaterialTheme.colorScheme.error)
    }
}

private fun formatRate(bytesPerSecond: Long): String =
    String.format(Locale.US, "%.1f", bytesPerSecond / 1024.0 / 1024.0)

private fun formatBytes(bytes: Long): String = when {
    bytes >= 1024L * 1024 * 1024 * 1024 -> String.format(Locale.US, "%.2f TB", bytes / 1024.0 / 1024 / 1024 / 1024)
    bytes >= 1024L * 1024 * 1024 -> String.format(Locale.US, "%.1f GB", bytes / 1024.0 / 1024 / 1024)
    else -> String.format(Locale.US, "%.1f MB", bytes / 1024.0 / 1024)
}

@Preview(name = "Light", widthDp = 360, heightDp = 800, showBackground = true)
@Preview(name = "Dark", widthDp = 360, heightDp = 800, uiMode = android.content.res.Configuration.UI_MODE_NIGHT_YES)
@Preview(name = "Large text", widthDp = 360, heightDp = 800, fontScale = 1.5f)
@Composable
private fun HomePreview() {
    SamTheme {
        HomeScreen(
            session = ClientSession(
                AccountInfo("sam", "9178"),
                SubscriptionInfo(73_443_940_762, 2L * 1024 * 1024 * 1024 * 1024, "", ""),
                ConnectionInfo("hy2.localhost.gs.cn:17729-17749", "hidden", "hy2.localhost.gs.cn", 1),
                migration = MigrationInfo(true, false),
            ),
            connection = ConnectionUiState(TunnelStatus.CONNECTED, "18.6", "4.2"),
            error = null,
            accountNotice = null,
            onRetryAccount = { _ -> },
            onLogin = { _, _ -> },
            onToggle = {},
            currentNode = NodeInfo(
                "my-prem",
                "Kuala Lumpur, Malaysia",
                "CN2 GIA 高速跨国专线",
                "gold",
                43,
                true,
                true,
                true,
                "ok",
                null,
            ),
            premiumLine = true,
            onOpenNodes = {},
        )
    }
}
