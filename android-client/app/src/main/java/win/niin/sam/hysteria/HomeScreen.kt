package win.niin.sam.hysteria

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ReceiptLong
import androidx.compose.material.icons.outlined.Apps
import androidx.compose.material.icons.outlined.Assessment
import androidx.compose.material.icons.outlined.CheckCircleOutline
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.Lightbulb
import androidx.compose.material.icons.outlined.LocationOn
import androidx.compose.material.icons.outlined.PersonOutline
import androidx.compose.material.icons.outlined.Security
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.Timer
import androidx.compose.material.icons.outlined.Upload
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.Locale

private val Ink = Color(0xFF101713)
private val GreenInk = Color(0xFF164F36)
private val GreenCard = Color(0xFFD6ECD2)
private val DisconnectedCard = Color(0xFFE5E9E2)
private val ScreenBackground = Color(0xFFFAF9F5)
private val QuietCard = Color(0xFFF4F3EF)
private val Hairline = Color(0x29164F36)
private val CardShape = RoundedCornerShape(24.dp)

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
    val scope = rememberCoroutineScope()
    val tunnelStatus = TunnelRuntime.status
    var download by remember { mutableStateOf("—") }
    var upload by remember { mutableStateOf("—") }

    LaunchedEffect(session?.account?.tag) {
        val current = session ?: return@LaunchedEffect
        try {
            val refreshed = ControlApi.profile(current)
            store.save(refreshed)
            session = refreshed
        } catch (_: AuthorizationException) {
            TunnelService.stop(context)
            store.clear()
            session = null
            tip = null
        } catch (_: Exception) {
            // Cached profile remains usable while the control API is temporarily unavailable.
        }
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
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        val permission = VpnService.prepare(context)
        if (permission == null) TunnelService.start(context) else vpnPermission.launch(permission)
    }

    MaterialTheme(
        colorScheme = lightColorScheme(
            primary = GreenInk,
            background = ScreenBackground,
            surface = ScreenBackground,
            onBackground = Ink,
            onSurface = Ink,
        ),
    ) {
        Surface(modifier = Modifier.fillMaxSize(), color = ScreenBackground) {
            val activeSession = session
            if (activeSession == null) {
                ActivationScreen { code, accountName, onResult ->
                    scope.launch {
                        try {
                            val activated = ControlApi.activate(code, accountName, store.deviceId())
                            store.save(activated)
                            tip = store.tipForLaunch()
                            session = activated
                            onResult(null)
                        } catch (error: Exception) {
                            onResult(error.message ?: "激活失败，请重试")
                        }
                    }
                }
            } else {
                HomeScreen(
                    session = activeSession,
                    tip = tip.orEmpty(),
                    connection = ConnectionUiState(tunnelStatus, download, upload),
                    error = TunnelRuntime.error,
                    onToggle = {
                        when (tunnelStatus) {
                            TunnelStatus.STOPPED -> connect()
                            TunnelStatus.CONNECTED -> TunnelService.stop(context)
                            TunnelStatus.STARTING -> Unit
                        }
                    },
                )
            }
        }
    }
}

@Composable
private fun ActivationScreen(onActivate: (String, String, (String?) -> Unit) -> Unit) {
    var code by remember { mutableStateOf("") }
    var account by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    fun submit() {
        if (loading) return
        if (!Regex("^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$").matches(account) ||
            !Regex("^[A-Za-z0-9_-]{16,128}$").matches(code)
        ) {
            error = "请检查账号名和激活码"
            return
        }
        loading = true
        error = null
        onActivate(code, account) { message ->
            loading = false
            error = message
        }
    }

    Column(
        modifier = Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(horizontal = 28.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Image(
            painter = painterResource(R.drawable.avatar),
            contentDescription = "Sam",
            contentScale = ContentScale.Crop,
            modifier = Modifier.size(72.dp).clip(CircleShape).border(8.dp, Color(0xFFE2EDDD), CircleShape),
        )
        Spacer(Modifier.height(24.dp))
        Text("激活 Sam's Hysteria2", color = Ink, fontSize = 29.sp, lineHeight = 34.sp, fontWeight = FontWeight.ExtraBold)
        Spacer(Modifier.height(8.dp))
        Text("输入一次性激活码和账号名。每个账号每月包含 2 TB 流量。", color = Color(0xFF425047), fontSize = 15.sp, lineHeight = 22.sp)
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
                Text("激活", fontSize = 16.sp, fontWeight = FontWeight.Bold)
            }
        }
    }
}

@Composable
private fun HomeScreen(
    session: ClientSession,
    tip: String,
    connection: ConnectionUiState,
    error: String?,
    onToggle: () -> Unit,
) {
    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).statusBarsPadding()
            .navigationBarsPadding().padding(start = 24.dp, top = 16.dp, end = 24.dp, bottom = 20.dp),
    ) {
        ProfileHeader(connection, error)
        Spacer(Modifier.height(12.dp))
        ProTipCard(tip)
        Spacer(Modifier.height(12.dp))
        ConnectionCard(connection, onToggle)
        Spacer(Modifier.height(12.dp))
        TrafficCard(session)
        Spacer(Modifier.height(12.dp))
        SettingsCard()
    }
}

@Composable
private fun ProfileHeader(connection: ConnectionUiState, error: String?) {
    Row(modifier = Modifier.fillMaxWidth().height(58.dp), verticalAlignment = Alignment.CenterVertically) {
        Image(
            painter = painterResource(R.drawable.avatar),
            contentDescription = "Sam",
            contentScale = ContentScale.Crop,
            modifier = Modifier.size(56.dp).clip(CircleShape).border(7.dp, Color(0xFFE2EDDD), CircleShape),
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
            Icon(Icons.Outlined.Lightbulb, contentDescription = null, tint = GreenInk, modifier = Modifier.size(21.dp))
            Spacer(Modifier.width(11.dp))
            Column {
                Text("PRO TIP", color = GreenInk, fontSize = 12.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = 0.8.sp)
                Spacer(Modifier.height(4.dp))
                Text(tip, maxLines = 2, overflow = TextOverflow.Ellipsis, color = Ink, fontSize = 14.sp, lineHeight = 20.sp)
            }
        }
    }
}

@Composable
private fun ConnectionCard(state: ConnectionUiState, onToggle: () -> Unit) {
    val background by animateColorAsState(
        targetValue = if (state.connected) GreenCard else DisconnectedCard,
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
                    Text(face, color = Color(0xFF052217), fontSize = 27.sp, lineHeight = 29.sp, fontWeight = FontWeight.Medium)
                }
            }
            Row(Modifier.padding(start = 20.dp, end = 20.dp, bottom = 14.dp)) {
                DetailRow(Icons.Outlined.LocationOn, "台湾 · TW-04")
                Spacer(Modifier.width(22.dp))
                DetailRow(Icons.Outlined.Security, "Hysteria 2")
            }
            HorizontalDivider(color = Hairline)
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
            .background(Color(0x1A286A43)).semantics { stateDescription = state.statusText }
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
private fun DetailRow(icon: androidx.compose.ui.graphics.vector.ImageVector, text: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = Color(0xFF275F43), modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(7.dp))
        Text(text, color = Color(0xFF275F43), fontSize = 14.sp, lineHeight = 18.sp, fontWeight = FontWeight.Medium)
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
            Icon(icon, contentDescription = null, tint = GreenInk, modifier = Modifier.size(15.dp))
            Spacer(Modifier.width(4.dp))
            AnimatedContent(targetState = value, label = "$label value") { current ->
                Text(current, color = Color(0xFF09170F), fontSize = 17.sp, lineHeight = 19.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.4).sp)
            }
            Spacer(Modifier.width(3.dp))
            Text(unit, color = Color(0xFF09170F), fontSize = 9.sp, fontWeight = FontWeight.Bold)
        }
        Spacer(Modifier.height(2.dp))
        Text(label, color = Color(0xFF275F43), fontSize = 11.sp, lineHeight = 13.sp)
    }
}

@Composable
private fun MetricDivider() {
    Box(Modifier.width(1.dp).fillMaxHeight().background(Color(0x2E164F36)))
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
    Surface(color = GreenCard, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column {
            Column(Modifier.padding(start = 19.dp, top = 13.dp, end = 19.dp, bottom = 12.dp)) {
                TitleWithIcon(Icons.Outlined.Assessment, "本月流量")
                Spacer(Modifier.height(7.dp))
                Row(verticalAlignment = Alignment.Bottom) {
                    Text(formatBytes(session.subscription.usedBytes), color = Ink, fontSize = 31.sp, lineHeight = 34.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.7).sp)
                    Spacer(Modifier.width(9.dp))
                    Text("/ ${formatBytes(session.subscription.quotaBytes)}", color = Color(0xFF275F43), fontSize = 14.sp, lineHeight = 18.sp, fontWeight = FontWeight.Medium, modifier = Modifier.padding(bottom = 2.dp))
                }
                Spacer(Modifier.height(7.dp))
                Box(Modifier.fillMaxWidth().height(8.dp).clip(CircleShape).background(Color(0x29164F36))) {
                    Box(Modifier.fillMaxWidth(progress).fillMaxHeight().clip(CircleShape).background(Color(0xFF19583A)))
                }
            }
            HorizontalDivider(color = Hairline)
            Row(Modifier.fillMaxWidth().height(46.dp), verticalAlignment = Alignment.CenterVertically) {
                FooterItem(Modifier.weight(1.18f), Icons.Outlined.PersonOutline, "Signed in as ${session.account.displayName}", 12)
                Box(Modifier.width(1.dp).fillMaxHeight().background(Color(0x2E164F36)))
                FooterItem(Modifier.weight(0.82f), Icons.AutoMirrored.Outlined.ReceiptLong, "查看订阅", 13)
            }
        }
    }
}

@Composable
private fun FooterItem(modifier: Modifier, icon: androidx.compose.ui.graphics.vector.ImageVector, text: String, fontSize: Int) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center) {
        Icon(icon, contentDescription = null, tint = GreenInk, modifier = Modifier.size(16.dp))
        Spacer(Modifier.width(6.dp))
        Text(text, maxLines = 1, overflow = TextOverflow.Ellipsis, color = Color(0xFF10271B), fontSize = fontSize.sp, fontWeight = FontWeight.SemiBold)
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
        Icon(icon, contentDescription = null, tint = GreenInk, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(11.dp))
        Text(title, color = Ink, fontSize = 15.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
        Text(subtitle, color = Color(0xFF454D47), fontSize = 13.sp)
    }
}

@Composable
private fun TitleWithIcon(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = GreenInk, modifier = Modifier.size(20.dp))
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
    MaterialTheme {
        HomeScreen(
            session = ClientSession(
                AccountInfo("sam", "9178"),
                SubscriptionInfo(73_443_940_762, 2L * 1024 * 1024 * 1024 * 1024, "", ""),
                ConnectionInfo("hy2.localhost.gs.cn:17729-17749", "hidden", "hy2.localhost.gs.cn", 1),
            ),
            tip = SessionStore.FIRST_TIP,
            connection = ConnectionUiState(TunnelStatus.CONNECTED, "18.6", "4.2"),
            error = null,
            onToggle = {},
        )
    }
}
