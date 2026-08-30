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
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.material.icons.automirrored.outlined.ReceiptLong
import androidx.compose.material.icons.filled.Bolt
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.outlined.Apps
import androidx.compose.material.icons.outlined.Assessment
import androidx.compose.material.icons.outlined.CheckCircleOutline
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.Lightbulb
import androidx.compose.material.icons.outlined.LocationOn
import androidx.compose.material.icons.outlined.PersonOutline
import androidx.compose.material.icons.outlined.RadioButtonUnchecked
import androidx.compose.material.icons.outlined.Security
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.Timer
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
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import io.nekohasekai.libbox.Libbox
import java.util.Locale

private val Ink = Color(0xFF101713)
private val GreenInk = Color(0xFF164F36)
private val GreenCard = Color(0xFFD6ECD2)
private val PremiumInk = Color(0xFF5E3CC6)
private val PremiumCard = Color(0xFFE9E2FF)
private val DisconnectedCard = Color(0xFFE5E9E2)
private val ScreenBackground = Color(0xFFFAF9F5)
private val QuietCard = Color(0xFFF4F3EF)
private val Hairline = Color(0x29164F36)
private val CardShape = RoundedCornerShape(24.dp)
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
    var session by remember { mutableStateOf(store.load()) }
    var tip by remember { mutableStateOf(if (session != null) store.tipForLaunch() else null) }
    var showAccountEntry by remember { mutableStateOf(false) }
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
            nodeError = error.message ?: "线路列表暂时无法加载"
        } finally {
            nodesLoading = false
        }
    }

    suspend fun refreshStoppedSession(): ClientSession {
        val expected = store.load() ?: throw IllegalStateException("需要重新登录")
        val candidate = ControlApi.refresh(expected, store.deviceId())
        if (candidate.connection != expected.connection) {
            Libbox.checkConfig(SingBoxConfig.build(candidate.connection))
        }
        return store.commitRefreshedSession(expected, candidate)
    }

    LaunchedEffect(sessionRevision) {
        if (sessionRevision > 0) store.load()?.let { session = it }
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
        if (denied != null && tunnelStatus == TunnelStatus.CONNECTED) TunnelService.stop(context)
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
    val accent = if (premiumTheme) PremiumInk else GreenInk

    MaterialTheme(
        colorScheme = lightColorScheme(
            primary = accent,
            primaryContainer = if (premiumTheme) PremiumCard else GreenCard,
            onPrimaryContainer = if (premiumTheme) Color(0xFF281854) else Color(0xFF10271B),
            secondary = if (premiumTheme) Color(0xFF624E91) else Color(0xFF275F43),
            outlineVariant = if (premiumTheme) Color(0x295E3CC6) else Hairline,
            background = ScreenBackground,
            surface = ScreenBackground,
            onBackground = Ink,
            onSurface = Ink,
        ),
        typography = ManropeTypography,
    ) {
        Surface(modifier = Modifier.fillMaxSize(), color = ScreenBackground) {
            if (activeSession == null) {
                if (showAccountEntry) {
                    AccountEntryScreen(
                        onBack = { showAccountEntry = false },
                        onSubmit = { identity, password, migrationCode, onResult ->
                            scope.launch {
                                try {
                                    val device = store.pendingDevice()
                                    val loggedIn = if (migrationCode.isEmpty()) {
                                        ControlApi.login(identity, password, device)
                                    } else {
                                        ControlApi.migrationClaim(
                                            identity,
                                            migrationCode,
                                            password.takeIf { it.isNotEmpty() },
                                            device,
                                        )
                                    }
                                    val committed = store.save(loggedIn, device.id)
                                    tip = store.tipForLaunch()
                                    accountNotice = null
                                    session = committed
                                    onResult(null)
                                } catch (error: Exception) {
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
                                val device = store.pendingDevice()
                                val activated = ControlApi.register(
                                    code, accountName, tag, password, device,
                                )
                                val committed = store.save(activated, device.id)
                                tip = store.tipForLaunch()
                                session = committed
                                onResult(null)
                            } catch (error: Exception) {
                                onResult(error.message ?: "激活失败，请重试")
                            }
                        }
                    }
                }
            } else {
                HomeScreen(
                    session = activeSession,
                    tip = tip.orEmpty(),
                    connection = ConnectionUiState(tunnelStatus, download, upload),
                    error = TunnelRuntime.error,
                    accountNotice = accountNotice,
                    onRetryAccount = { onResult ->
                        if (ClientUpdateRuntime.isRequired()) {
                            onResult(UPDATE_REQUIRED_MESSAGE)
                            return@HomeScreen
                        }
                        if (tunnelStatus != TunnelStatus.STOPPED) {
                            TunnelService.refresh(context)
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
                                onResult(error.message ?: "同步失败，请重试")
                            }
                        }
                    },
                    onClaim = { password, onResult ->
                        scope.launch {
                            try {
                                val committed = store.update { ControlApi.claim(it, password) }
                                accountNotice = null
                                session = committed
                                onResult(null)
                            } catch (error: Exception) {
                                onResult(error.message ?: "设置密码失败，请重试")
                            }
                        }
                    },
                    onLogin = { password, onResult ->
                        scope.launch {
                            try {
                                val committed = store.update {
                                    ControlApi.login(it, store.deviceId(), password)
                                }
                                accountNotice = null
                                session = committed
                                onResult(null)
                            } catch (error: Exception) {
                                onResult(error.message ?: "登录失败，请重试")
                            }
                        }
                    },
                    onMigration = { code, password, onResult ->
                        scope.launch {
                            try {
                                val committed = store.update {
                                    ControlApi.migrationClaim(
                                        it,
                                        store.deviceId(),
                                        code,
                                        password.takeIf { value -> value.isNotEmpty() },
                                    )
                                }
                                accountNotice = null
                                session = committed
                                onResult(null)
                            } catch (error: Exception) {
                                onResult(error.message ?: "迁移失败，请重试")
                            }
                        }
                    },
                    onToggle = {
                        when (tunnelStatus) {
                            TunnelStatus.STOPPED -> connect()
                            TunnelStatus.CONNECTED -> TunnelService.stop(context)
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
                        TunnelService.switchNode(context, node.nodeId)
                        showNodeSheet = false
                    } else if (tunnelStatus == TunnelStatus.STARTING) {
                        nodeError = "请等待当前操作完成"
                    } else {
                        scope.launch {
                            selectingNodeId = node.nodeId
                            nodeError = null
                            try {
                                val expected = store.load() ?: throw IllegalStateException("需要重新登录")
                                val target = ControlApi.nodeConfig(expected, node.nodeId)
                                Libbox.checkConfig(SingBoxConfig.build(target))
                                session = store.commitSelectedConnection(expected, target)
                                showNodeSheet = false
                            } catch (error: Exception) {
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
            .navigationBarsPadding().padding(horizontal = 28.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Image(
            painter = painterResource(R.drawable.avatar),
            contentDescription = "Sam",
            contentScale = ContentScale.Crop,
            modifier = Modifier.size(72.dp).clip(CircleShape).border(8.dp, Color(0xFFE2EDDD), CircleShape),
        )
        Spacer(Modifier.height(24.dp))
        Text("创建 Sam's Hysteria2 账号", color = Ink, fontSize = 29.sp, lineHeight = 34.sp, fontWeight = FontWeight.ExtraBold)
        Spacer(Modifier.height(8.dp))
        Text("激活码仅在注册时使用，之后使用完整账号和密码登录。", color = Color(0xFF425047), fontSize = 15.sp, lineHeight = 22.sp)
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
            colors = ButtonDefaults.buttonColors(containerColor = GreenInk),
            modifier = Modifier.fillMaxWidth().height(52.dp),
        ) {
            if (loading) {
                CircularProgressIndicator(Modifier.size(20.dp), color = Color.White, strokeWidth = 2.dp)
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
    onSubmit: (String, String, String, (String?) -> Unit) -> Unit,
) {
    var identity by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var migrationCode by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    fun submit() {
        if (loading) return
        if (!Regex("^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}#[^#\\s]{4}$").matches(identity) ||
            (migrationCode.isEmpty() && password.length < 8) ||
            (migrationCode.isNotEmpty() && !Regex("^[A-Za-z0-9_-]{16,128}$").matches(migrationCode)) ||
            (password.isNotEmpty() && password.length !in 8..128)
        ) {
            error = "请检查账号、密码和迁移码"
            return
        }
        loading = true
        error = null
        onSubmit(identity, password, migrationCode) { message ->
            loading = false
            error = message
        }
    }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).statusBarsPadding()
            .navigationBarsPadding().padding(horizontal = 28.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Text("登录 Sam's Hysteria2", color = Ink, fontSize = 29.sp, lineHeight = 34.sp, fontWeight = FontWeight.ExtraBold)
        Spacer(Modifier.height(8.dp))
        Text("新设备可直接登录；使用迁移码时，未设密码的账号需同时设置新密码。", color = Color(0xFF425047), fontSize = 15.sp, lineHeight = 22.sp)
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
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
        )
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(
            value = migrationCode,
            onValueChange = { migrationCode = it.trim() },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("迁移码（可选）") },
            supportingText = { Text("已有密码直接登录；忘记密码时可留空密码并填写迁移码") },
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
            colors = ButtonDefaults.buttonColors(containerColor = GreenInk),
            modifier = Modifier.fillMaxWidth().height(52.dp),
        ) {
            if (loading) CircularProgressIndicator(Modifier.size(20.dp), color = Color.White, strokeWidth = 2.dp)
            else Text(if (migrationCode.isEmpty()) "登录" else "使用迁移码", fontSize = 16.sp, fontWeight = FontWeight.Bold)
        }
        TextButton(onClick = onBack, modifier = Modifier.align(Alignment.CenterHorizontally)) {
            Text("返回创建账号")
        }
    }
}

@Composable
private fun HomeScreen(
    session: ClientSession,
    tip: String,
    connection: ConnectionUiState,
    error: String?,
    accountNotice: String?,
    onRetryAccount: ((String?) -> Unit) -> Unit,
    onClaim: (String, (String?) -> Unit) -> Unit,
    onLogin: (String, (String?) -> Unit) -> Unit,
    onMigration: (String, String, (String?) -> Unit) -> Unit,
    onToggle: () -> Unit,
    currentNode: NodeInfo,
    premiumLine: Boolean,
    onOpenNodes: () -> Unit,
) {
    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).statusBarsPadding()
            .navigationBarsPadding().padding(start = 24.dp, top = 16.dp, end = 24.dp, bottom = 20.dp),
    ) {
        ProfileHeader(connection, error)
        Spacer(Modifier.height(12.dp))
        ProTipCard(tip)
        if (session.migration?.claimed != true || accountNotice != null) {
            Spacer(Modifier.height(12.dp))
            AccountAccessCard(
                session,
                accountNotice,
                onRetryAccount,
                onClaim,
                onLogin,
                onMigration,
            )
        }
        Spacer(Modifier.height(12.dp))
        ConnectionCard(connection, currentNode, premiumLine, onToggle, onOpenNodes)
        Spacer(Modifier.height(12.dp))
        TrafficCard(session)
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
        containerColor = Color.White,
    ) {
        Column(
            Modifier.fillMaxWidth().navigationBarsPadding(),
        ) {
            Column(Modifier.padding(start = 24.dp, end = 24.dp, bottom = 16.dp)) {
                Text("选择线路", color = Ink, fontSize = 21.sp, fontWeight = FontWeight.ExtraBold)
                Spacer(Modifier.height(5.dp))
                Text("仅在此 Android 设备上生效", color = Color(0xFF59635D), fontSize = 13.sp)
                if (error != null) {
                    Spacer(Modifier.height(10.dp))
                    Text(error, color = MaterialTheme.colorScheme.error, fontSize = 13.sp)
                }
            }
            HorizontalDivider(color = Color(0xFFE1E3DF))
            if (nodes.isEmpty()) {
                Box(
                    Modifier.fillMaxWidth().height(96.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    if (loading) {
                        CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
                    } else {
                        Text("暂无可用线路", color = Color(0xFF6D756F), fontSize = 14.sp)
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
                        HorizontalDivider(color = Color(0xFFE1E3DF))
                    }
                }
                if (nodes.any(::showsPremiumLineNote)) {
                    HorizontalDivider(color = Color(0xFFE1E3DF))
                    Surface(
                        color = Color(0xFFF4F0FF),
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth().padding(16.dp),
                    ) {
                        Text(
                            "CN2 GIA 是当前最顶级跨国线路；去程中国移动专线，回程 CN2 AS4809 线路，网络高峰不拥堵。",
                            color = Color(0xFF4D347F),
                            fontSize = 13.sp,
                            lineHeight = 20.sp,
                            modifier = Modifier.padding(15.dp),
                        )
                    }
                }
            }
            Text(
                "维护、离线或管理员未开放的线路保持显示但不可选择。",
                color = Color(0xFF69716C),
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
    val accent = nodeAccent(node.accentToken)
    val clickable = enabled && node.canSelect
    val status = nodeAvailabilityLabel(node)
    val selectedPremium = selected && showsPremiumLineNote(node)
    val stripe = if (node.canSelect || selected) accent else accent.copy(alpha = 0.24f)
    val nameColor = when {
        !node.canSelect -> Color(0xFF7B827D)
        node.accentToken == "gold" -> Color(0xFF5E3CC6)
        else -> Ink
    }
    Row(
        modifier = Modifier.fillMaxWidth().height(96.dp).background(Color.White)
            .semantics {
                stateDescription = when {
                    selectedPremium -> "当前高速线路，$status"
                    selected -> "当前线路，$status"
                    else -> status
                }
            }
            .selectable(
                selected = selected,
                enabled = clickable,
                role = Role.RadioButton,
                onClick = onClick,
            ),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier.padding(start = 16.dp).width(5.dp).height(64.dp)
                .clip(RoundedCornerShape(3.dp)).background(stripe),
        )
        Spacer(Modifier.width(14.dp))
        if (loading) {
            CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
        } else {
            Icon(
                imageVector = if (selected) Icons.Filled.CheckCircle else Icons.Outlined.RadioButtonUnchecked,
                contentDescription = null,
                tint = when {
                    selected -> MaterialTheme.colorScheme.primary
                    node.canSelect -> Color(0xFF9AA39D)
                    else -> Color(0xFFC1C7C3)
                },
                modifier = Modifier.size(24.dp),
            )
        }
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    node.displayName,
                    color = nameColor,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.ExtraBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f, fill = false),
                )
                if (selectedPremium) {
                    Spacer(Modifier.width(4.dp))
                    Icon(
                        Icons.Filled.Bolt,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.size(17.dp),
                    )
                }
            }
            Spacer(Modifier.height(4.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "线路",
                    color = if (node.canSelect) Color(0xFF4B5750) else Color(0xFF858B87),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                )
                Spacer(Modifier.width(5.dp))
                Text(
                    node.lineDescription,
                    color = if (node.canSelect) Color(0xFF59635D) else Color(0xFF969C98),
                    fontSize = 12.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f, fill = false),
                )
            }
        }
        Spacer(Modifier.width(10.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier.size(8.dp).clip(CircleShape)
                    .background(if (node.canSelect) Color(0xFF45AD6B) else Color(0xFFB7BEBA)),
            )
            Spacer(Modifier.width(6.dp))
            Text(
                status,
                color = if (node.canSelect) Color(0xFF34784F) else Color(0xFF858D88),
                fontSize = 12.sp,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
            )
        }
        Spacer(Modifier.width(18.dp))
    }
}

private fun nodeAccent(token: String) = when (token) {
    "gold" -> Color(0xFF7C5CE0)
    "orange" -> Color(0xFFE37A32)
    else -> Color(0xFF3478D4)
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
    onClaim: (String, (String?) -> Unit) -> Unit,
    onLogin: (String, (String?) -> Unit) -> Unit,
    onMigration: (String, String, (String?) -> Unit) -> Unit,
) {
    var password by remember { mutableStateOf("") }
    var migrationCode by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val autoClaim = session.migration?.canAutoClaim == true
    val migrationRequired = session.migration?.let { !it.claimed && !it.canAutoClaim } == true
    val finish: (String?) -> Unit = { message ->
        loading = false
        error = message
        if (message == null) {
            password = ""
            migrationCode = ""
        }
    }

    fun submit() {
        if (loading) return
        if (!validAccountAccessCredentials(password, migrationCode, session.migration)) {
            error = "请检查密码和迁移码"
            return
        }
        loading = true
        error = null
        when {
            autoClaim -> onClaim(password, finish)
            migrationCode.isNotEmpty() -> onMigration(migrationCode, password, finish)
            else -> onLogin(password, finish)
        }
    }

    Surface(color = QuietCard, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(18.dp)) {
            TitleWithIcon(Icons.Outlined.Security, "账号保护")
            Spacer(Modifier.height(7.dp))
            Text(
                notice ?: when {
                    autoClaim -> "设置登录密码，不会更换当前 VPN 凭据。"
                    migrationRequired -> "多设备账号需要管理员迁移码才能设置密码。"
                    else -> "输入账号密码刷新会话，本地 VPN 凭据不会被删除。"
                },
                color = Color(0xFF425047),
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
            if (notice != null) {
                TextButton(
                    onClick = {
                        if (!loading) {
                            loading = true
                            error = null
                            onRetry { message ->
                                loading = false
                                error = message
                            }
                        }
                    },
                    enabled = !loading,
                    modifier = Modifier.align(Alignment.End),
                ) {
                    Text("重试账号同步")
                }
            }
            Spacer(Modifier.height(12.dp))
            OutlinedTextField(
                value = password,
                onValueChange = { password = it },
                modifier = Modifier.fillMaxWidth(),
                label = { Text(if (migrationRequired) "新密码" else "密码") },
                singleLine = true,
                visualTransformation = PasswordVisualTransformation(),
            )
            if (!autoClaim) {
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = migrationCode,
                    onValueChange = { migrationCode = it.trim() },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("迁移码${if (migrationRequired) "" else "（可选）"}") },
                    singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                )
            }
            error?.let {
                Spacer(Modifier.height(7.dp))
                Text(it, color = MaterialTheme.colorScheme.error, fontSize = 13.sp)
                if ((autoClaim || migrationRequired) && password.length in 8..128) {
                    TextButton(
                        onClick = {
                            loading = true
                            error = null
                            onLogin(password, finish)
                        },
                        enabled = !loading,
                    ) {
                        Text("操作已完成？改为登录")
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
            Button(
                onClick = { submit() },
                enabled = !loading,
                colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.primary),
                modifier = Modifier.fillMaxWidth().height(46.dp),
            ) {
                if (loading) CircularProgressIndicator(Modifier.size(18.dp), color = Color.White, strokeWidth = 2.dp)
                else Text(when { autoClaim -> "设置密码"; migrationCode.isNotEmpty() -> "使用迁移码"; else -> "登录" })
            }
        }
    }
}

@Composable
private fun ProfileHeader(connection: ConnectionUiState, error: String?) {
    Row(modifier = Modifier.fillMaxWidth().height(58.dp), verticalAlignment = Alignment.CenterVertically) {
        Image(
            painter = painterResource(R.drawable.avatar),
            contentDescription = "Sam",
            contentScale = ContentScale.Crop,
            modifier = Modifier.size(56.dp).clip(CircleShape)
                .border(7.dp, MaterialTheme.colorScheme.primary.copy(alpha = 0.12f), CircleShape),
        )
        Spacer(Modifier.width(13.dp))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = "Sam's Hysteria2 Android client",
                maxLines = 1,
                overflow = TextOverflow.Clip,
                color = Color(0xFF080B09),
                fontSize = 17.sp,
                fontWeight = FontWeight.ExtraBold,
                letterSpacing = (-0.1).sp,
                lineHeight = 20.sp,
            )
            Spacer(Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusDot(connection.connected)
                Spacer(Modifier.width(8.dp))
                Text(
                    error ?: when (connection.status) {
                        TunnelStatus.CONNECTED -> "连接已加密"
                        TunnelStatus.STARTING -> "正在建立连接"
                        TunnelStatus.STOPPED -> "尚未连接"
                    },
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    color = Color(0xFF26352D),
                    fontSize = 13.sp,
                    lineHeight = 15.sp,
                )
            }
        }
    }
}

@Composable
private fun StatusDot(connected: Boolean) {
    val pulse by rememberInfiniteTransition(label = "encrypted pulse").animateFloat(
        initialValue = 0.78f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Reverse),
        label = "pulse scale",
    )
    Box(
        Modifier.size(9.dp).scale(if (connected) pulse else 0.78f)
            .background(if (connected) Color(0xFF69BF7A) else Color(0xFF8D958F), CircleShape),
    )
}

@Composable
private fun ProTipCard(tip: String) {
    Surface(color = QuietCard, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.padding(horizontal = 18.dp, vertical = 13.dp), verticalAlignment = Alignment.Top) {
            Icon(Icons.Outlined.Lightbulb, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(21.dp))
            Spacer(Modifier.width(11.dp))
            Column {
                Text("PRO TIP", color = MaterialTheme.colorScheme.primary, fontSize = 12.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = 0.8.sp)
                Spacer(Modifier.height(4.dp))
                Text(tip, maxLines = 2, overflow = TextOverflow.Ellipsis, color = Ink, fontSize = 14.sp, lineHeight = 20.sp)
            }
        }
    }
}

@Composable
private fun ConnectionCard(
    state: ConnectionUiState,
    node: NodeInfo,
    premiumLine: Boolean,
    onToggle: () -> Unit,
    onOpenNodes: () -> Unit,
) {
    val background by animateColorAsState(
        targetValue = if (state.connected) MaterialTheme.colorScheme.primaryContainer else DisconnectedCard,
        animationSpec = tween(280, easing = FastOutSlowInEasing),
        label = "connection background",
    )
    Surface(color = background, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column {
            Row(
                modifier = Modifier.fillMaxWidth().padding(start = 19.dp, top = 14.dp, end = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                TitleWithIcon(Icons.Outlined.CheckCircleOutline, "VPN 连接")
                ConnectionButton(state, onToggle)
            }
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 19.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                AnimatedContent(
                    targetState = state.statusText,
                    transitionSpec = { fadeIn(tween(180)) togetherWith fadeOut(tween(140)) },
                    label = "connection status",
                ) { status ->
                    Text(status, color = Color(0xFF04170D), fontSize = 35.sp, lineHeight = 38.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.7).sp)
                }
                AnimatedContent(
                    targetState = if (state.connected) "* (•ᴗ•)" else "* (•︵•)",
                    transitionSpec = { fadeIn(tween(220)) togetherWith fadeOut(tween(180)) },
                    label = "connection face",
                ) { face ->
                    Text(
                        face,
                        color = Color(0xFF052217),
                        fontSize = 27.sp,
                        lineHeight = 29.sp,
                        fontWeight = FontWeight.Medium,
                        fontFamily = FontFamily.Default,
                    )
                }
            }
            Row(
                Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, bottom = 14.dp)
                    .clip(RoundedCornerShape(10.dp))
                    .clickable(role = Role.Button, onClick = onOpenNodes),
            ) {
                DetailRow(Icons.Outlined.LocationOn, "${node.displayName} · 线路", premiumLine)
            }
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            Row(
                modifier = Modifier.fillMaxWidth().height(65.dp).padding(vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Metric(Modifier.weight(1f), Icons.Outlined.Timer, "—", "ms", "延迟")
                MetricDivider()
                Metric(Modifier.weight(1f), Icons.Outlined.Download, state.download, "MB/s", "下载")
                MetricDivider()
                Metric(Modifier.weight(1f), Icons.Outlined.Upload, state.upload, "MB/s", "上传")
            }
        }
    }
}

@Composable
private fun ConnectionButton(state: ConnectionUiState, onToggle: () -> Unit) {
    val interaction = remember { MutableInteractionSource() }
    val pressed by interaction.collectIsPressedAsState()
    val scale by animateFloatAsState(
        targetValue = if (pressed) 0.97f else 1f,
        animationSpec = spring(dampingRatio = 0.72f, stiffness = 650f),
        label = "button press",
    )
    Box(
        contentAlignment = Alignment.Center,
        modifier = Modifier.scale(scale).height(40.dp).width(72.dp).clip(RoundedCornerShape(17.dp))
            .background(MaterialTheme.colorScheme.primary.copy(alpha = 0.10f))
            .semantics { stateDescription = state.statusText }
            .clickable(
                enabled = state.status != TunnelStatus.STARTING,
                interactionSource = interaction,
                indication = null,
                role = Role.Button,
                onClick = onToggle,
            ),
    ) {
        AnimatedContent(targetState = state.action, label = "button label") { action ->
            Text(action, color = Color(0xFF111814), fontSize = 14.sp, fontWeight = FontWeight.Bold)
        }
    }
}

@Composable
private fun DetailRow(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    text: String,
    premiumLine: Boolean,
) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.secondary, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(7.dp))
        Text(text, color = MaterialTheme.colorScheme.secondary, fontSize = 14.sp, lineHeight = 18.sp, fontWeight = FontWeight.Medium)
        if (premiumLine) {
            Spacer(Modifier.width(4.dp))
            Icon(
                Icons.Filled.Bolt,
                contentDescription = "CN2 GIA 高速跨国专线",
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(18.dp),
            )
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
                Text(current, color = MaterialTheme.colorScheme.onPrimaryContainer, fontSize = 17.sp, lineHeight = 19.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.4).sp)
            }
            Spacer(Modifier.width(3.dp))
            Text(unit, color = MaterialTheme.colorScheme.onPrimaryContainer, fontSize = 9.sp, fontWeight = FontWeight.Bold)
        }
        Spacer(Modifier.height(2.dp))
        Text(label, color = MaterialTheme.colorScheme.secondary, fontSize = 11.sp, lineHeight = 13.sp)
    }
}

@Composable
private fun MetricDivider() {
    Box(Modifier.width(1.dp).fillMaxHeight().background(MaterialTheme.colorScheme.outlineVariant))
}

@Composable
private fun TrafficCard(session: ClientSession) {
    var animateProgress by remember { mutableStateOf(false) }
    LaunchedEffect(session.subscription.usedBytes) { animateProgress = true }
    val target = if (session.subscription.quotaBytes == 0L) 0f else {
        (session.subscription.usedBytes.toDouble() / session.subscription.quotaBytes).coerceIn(0.0, 1.0).toFloat()
    }
    val progress by animateFloatAsState(
        targetValue = if (animateProgress) target else 0f,
        animationSpec = tween(700, delayMillis = 100, easing = FastOutSlowInEasing),
        label = "monthly usage",
    )
    Surface(color = MaterialTheme.colorScheme.primaryContainer, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column {
            Column(Modifier.padding(start = 19.dp, top = 13.dp, end = 19.dp, bottom = 12.dp)) {
                TitleWithIcon(Icons.Outlined.Assessment, "本月流量")
                Spacer(Modifier.height(7.dp))
                Row(verticalAlignment = Alignment.Bottom) {
                    Text(formatBytes(session.subscription.usedBytes), color = Ink, fontSize = 31.sp, lineHeight = 34.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.7).sp)
                    Spacer(Modifier.width(9.dp))
                    Text("/ ${formatBytes(session.subscription.quotaBytes)}", color = MaterialTheme.colorScheme.secondary, fontSize = 14.sp, lineHeight = 18.sp, fontWeight = FontWeight.Medium, modifier = Modifier.padding(bottom = 2.dp))
                }
                Spacer(Modifier.height(7.dp))
                Box(Modifier.fillMaxWidth().height(8.dp).clip(CircleShape).background(MaterialTheme.colorScheme.outlineVariant)) {
                    Box(Modifier.fillMaxWidth(progress).fillMaxHeight().clip(CircleShape).background(MaterialTheme.colorScheme.primary))
                }
            }
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            Row(Modifier.fillMaxWidth().height(46.dp), verticalAlignment = Alignment.CenterVertically) {
                FooterItem(Modifier.weight(1.18f), Icons.Outlined.PersonOutline, "Signed in as ${session.account.displayName}", 12)
                Box(Modifier.width(1.dp).fillMaxHeight().background(MaterialTheme.colorScheme.outlineVariant))
                FooterItem(Modifier.weight(0.82f), Icons.AutoMirrored.Outlined.ReceiptLong, "查看订阅", 13)
            }
        }
    }
}

@Composable
private fun FooterItem(modifier: Modifier, icon: androidx.compose.ui.graphics.vector.ImageVector, text: String, fontSize: Int) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center) {
        Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(16.dp))
        Spacer(Modifier.width(6.dp))
        Text(text, maxLines = 1, overflow = TextOverflow.Ellipsis, color = MaterialTheme.colorScheme.onPrimaryContainer, fontSize = fontSize.sp, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun SettingsCard() {
    Surface(color = Color(0xFFF5F4F0), shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(horizontal = 16.dp)) {
            SettingsRow(Icons.Outlined.Share, "代理模式", "全局")
            HorizontalDivider(color = Color(0xFFD9D8D2))
            SettingsRow(Icons.Outlined.Apps, "应用分流", "全部应用")
        }
    }
}

@Composable
private fun SettingsRow(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String, subtitle: String) {
    Row(Modifier.fillMaxWidth().height(51.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(11.dp))
        Text(title, color = Ink, fontSize = 15.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
        Text(subtitle, color = Color(0xFF454D47), fontSize = 13.sp)
    }
}

@Composable
private fun TitleWithIcon(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(8.dp))
        Text(title, color = Ink, fontSize = 16.sp, lineHeight = 19.sp, fontWeight = FontWeight.Bold)
    }
}

private fun formatRate(bytesPerSecond: Long): String =
    String.format(Locale.US, "%.1f", bytesPerSecond / 1024.0 / 1024.0)

private fun formatBytes(bytes: Long): String = when {
    bytes >= 1024L * 1024 * 1024 * 1024 -> String.format(Locale.US, "%.2f TB", bytes / 1024.0 / 1024 / 1024 / 1024)
    bytes >= 1024L * 1024 * 1024 -> String.format(Locale.US, "%.1f GB", bytes / 1024.0 / 1024 / 1024)
    else -> String.format(Locale.US, "%.1f MB", bytes / 1024.0 / 1024)
}

@Preview(widthDp = 427, heightDp = 952, showBackground = true)
@Composable
private fun Pixel10Preview() {
    MaterialTheme(typography = ManropeTypography) {
        HomeScreen(
            session = ClientSession(
                AccountInfo("sam", "9178"),
                SubscriptionInfo(73_443_940_762, 2L * 1024 * 1024 * 1024 * 1024, "", ""),
                ConnectionInfo("hy2.localhost.gs.cn:17729-17749", "hidden", "hy2.localhost.gs.cn", 1),
            ),
            tip = SessionStore.FIRST_TIP,
            connection = ConnectionUiState(TunnelStatus.CONNECTED, "18.6", "4.2"),
            error = null,
            accountNotice = null,
            onRetryAccount = { _ -> },
            onClaim = { _, _ -> },
            onLogin = { _, _ -> },
            onMigration = { _, _, _ -> },
            onToggle = {},
            currentNode = NodeInfo(
                "my-prem",
                "Kumpur,Malaysia",
                "CN2 GIA 高速跨国专线 · 4.3× 用量",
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
