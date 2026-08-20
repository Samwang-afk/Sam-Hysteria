package win.niin.sam.hysteria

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
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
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
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ReceiptLong
import androidx.compose.material.icons.outlined.Apps
import androidx.compose.material.icons.outlined.Assessment
import androidx.compose.material.icons.outlined.CheckCircleOutline
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.LocationOn
import androidx.compose.material.icons.outlined.PersonOutline
import androidx.compose.material.icons.outlined.Security
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.Timer
import androidx.compose.material.icons.outlined.Upload
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale

private val Ink = Color(0xFF101713)
private val GreenInk = Color(0xFF164F36)
private val GreenCard = Color(0xFFD6ECD2)
private val DisconnectedCard = Color(0xFFE5E9E2)
private val ScreenBackground = Color(0xFFFAF9F5)
private val QuietCard = Color(0xFFF4F3EF)
private val Hairline = Color(0x29164F36)
private val CardShape = RoundedCornerShape(24.dp)

internal data class ConnectionUiState(val connected: Boolean = true) {
    val status: String get() = if (connected) "已连接" else "未连接"
    val action: String get() = if (connected) "断开" else "连接"
    val latency: String get() = if (connected) "42" else "—"
    val download: String get() = if (connected) "18.6" else "—"
    val upload: String get() = if (connected) "4.2" else "—"
}

@Composable
fun SamHysteriaApp() {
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
            HomeScreen()
        }
    }
}

@Composable
private fun HomeScreen() {
    var connected by rememberSaveable { mutableStateOf(true) }
    var now by remember { mutableStateOf(Date()) }

    LaunchedEffect(Unit) {
        while (true) {
            delay(30_000)
            now = Date()
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(start = 24.dp, top = 24.dp, end = 24.dp, bottom = 36.dp),
    ) {
        ProfileHeader(connected)
        Spacer(Modifier.height(18.dp))
        TimeCard(now)
        Spacer(Modifier.height(16.dp))
        ConnectionCard(
            state = ConnectionUiState(connected),
            onToggle = { connected = !connected },
        )
        Spacer(Modifier.height(16.dp))
        TrafficCard()
        Spacer(Modifier.height(16.dp))
        SettingsCard()
    }
}

@Composable
private fun ProfileHeader(connected: Boolean) {
    Row(
        modifier = Modifier.fillMaxWidth().height(62.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Image(
            painter = painterResource(R.drawable.avatar),
            contentDescription = "Sam",
            contentScale = ContentScale.Crop,
            modifier = Modifier
                .size(60.dp)
                .clip(CircleShape)
                .border(7.dp, Color(0xFFE2EDDD), CircleShape),
        )
        Spacer(Modifier.width(14.dp))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = "Sam's Hysteria2 Android client",
                maxLines = 1,
                overflow = TextOverflow.Clip,
                color = Color(0xFF080B09),
                fontSize = 17.sp,
                fontWeight = FontWeight.ExtraBold,
                letterSpacing = (-0.55).sp,
                lineHeight = 20.sp,
            )
            Spacer(Modifier.height(11.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusDot(connected)
                Spacer(Modifier.width(9.dp))
                Text("连接已加密", color = Color(0xFF26352D), fontSize = 14.sp, lineHeight = 14.sp)
            }
        }
        Icon(
            imageVector = Icons.Outlined.Settings,
            contentDescription = "设置",
            tint = GreenInk,
            modifier = Modifier.size(32.dp).padding(2.dp),
        )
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
        Modifier
            .size(9.dp)
            .scale(if (connected) pulse else 0.78f)
            .background(if (connected) Color(0xFF69BF7A) else Color(0xFF8D958F), CircleShape),
    )
}

@Composable
private fun TimeCard(now: Date) {
    val locale = Locale.SIMPLIFIED_CHINESE
    val time = remember(now) { SimpleDateFormat("HH:mm", locale).format(now) }
    val date = remember(now) {
        val calendar = Calendar.getInstance().apply { this.time = now }
        val weekdays = arrayOf("日", "一", "二", "三", "四", "五", "六")
        "${calendar.get(Calendar.MONTH) + 1}月${calendar.get(Calendar.DAY_OF_MONTH)}日 周${weekdays[calendar.get(Calendar.DAY_OF_WEEK) - 1]}"
    }
    Surface(color = QuietCard, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(horizontal = 20.dp, vertical = 18.dp)) {
            Row(verticalAlignment = Alignment.Bottom) {
                Text(
                    text = time,
                    color = Color(0xFF070907),
                    fontSize = 45.sp,
                    lineHeight = 45.sp,
                    fontWeight = FontWeight.ExtraBold,
                    letterSpacing = (-2.6).sp,
                )
                Spacer(Modifier.width(18.dp))
                Text(
                    text = date,
                    color = Color(0xFF222823),
                    fontSize = 16.sp,
                    lineHeight = 20.sp,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.padding(bottom = 3.dp),
                )
            }
            Spacer(Modifier.height(17.dp))
            Text(
                text = "\"Stay curious. Stay connected.\"",
                color = Color(0xFF141714),
                fontSize = 17.sp,
                lineHeight = 21.sp,
                fontWeight = FontWeight.Medium,
                letterSpacing = (-0.2).sp,
            )
        }
    }
}

@Composable
private fun ConnectionCard(state: ConnectionUiState, onToggle: () -> Unit) {
    val background by animateColorAsState(
        targetValue = if (state.connected) GreenCard else DisconnectedCard,
        animationSpec = tween(320, easing = FastOutSlowInEasing),
        label = "connection background",
    )
    Surface(color = background, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column {
            Row(
                modifier = Modifier.fillMaxWidth().padding(start = 20.dp, top = 18.dp, end = 18.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                TitleWithIcon(Icons.Outlined.CheckCircleOutline, "VPN 连接")
                ConnectionButton(state, onToggle)
            }
            Row(
                modifier = Modifier.fillMaxWidth().padding(start = 20.dp, top = 25.dp, end = 20.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                AnimatedContent(
                    targetState = state.status,
                    transitionSpec = {
                        (fadeIn(tween(180)) + slideInVertically { it / 4 }) togetherWith
                            (fadeOut(tween(120)) + slideOutVertically { -it / 4 })
                    },
                    label = "connection status",
                ) { status ->
                    Text(
                        text = status,
                        color = Color(0xFF04170D),
                        fontSize = 40.sp,
                        lineHeight = 40.sp,
                        fontWeight = FontWeight.ExtraBold,
                        letterSpacing = (-2.2).sp,
                    )
                }
                Text(
                    text = "* (•ᴗ•)",
                    color = Color(0xFF052217),
                    fontSize = 29.sp,
                    lineHeight = 29.sp,
                    fontWeight = FontWeight.Medium,
                    letterSpacing = (-1.8).sp,
                )
            }
            Column(Modifier.padding(start = 21.dp, top = 17.dp, end = 21.dp)) {
                DetailRow(Icons.Outlined.LocationOn, "台湾 · TW-04")
                Spacer(Modifier.height(12.dp))
                DetailRow(Icons.Outlined.Security, "Hysteria 2")
            }
            Spacer(Modifier.height(20.dp))
            HorizontalDivider(color = Hairline)
            Row(
                modifier = Modifier.fillMaxWidth().height(81.dp).padding(vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Metric(Modifier.weight(1f), Icons.Outlined.Timer, state.latency, "ms", "延迟")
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
        modifier = Modifier
            .scale(scale)
            .height(44.dp)
            .width(76.dp)
            .clip(RoundedCornerShape(18.dp))
            .background(Color(0x1A286A43))
            .semantics { stateDescription = state.status }
            .clickable(interactionSource = interaction, indication = null, role = Role.Button, onClick = onToggle),
    ) {
        AnimatedContent(targetState = state.action, label = "button label") { action ->
            Text(action, color = Color(0xFF111814), fontSize = 15.sp, fontWeight = FontWeight(650))
        }
    }
}

@Composable
private fun DetailRow(icon: androidx.compose.ui.graphics.vector.ImageVector, text: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = Color(0xFF275F43), modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(9.dp))
        Text(text, color = Color(0xFF275F43), fontSize = 16.sp, lineHeight = 20.sp, fontWeight = FontWeight.Medium)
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
            Icon(icon, contentDescription = null, tint = GreenInk, modifier = Modifier.size(17.dp))
            Spacer(Modifier.width(6.dp))
            AnimatedContent(targetState = value, label = "$label value") { current ->
                Text(current, color = Color(0xFF09170F), fontSize = 20.sp, lineHeight = 22.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.7).sp)
            }
            Spacer(Modifier.width(4.dp))
            Text(unit, color = Color(0xFF09170F), fontSize = 11.sp, fontWeight = FontWeight.Bold)
        }
        Spacer(Modifier.height(4.dp))
        Text(label, color = Color(0xFF275F43), fontSize = 13.sp, lineHeight = 15.sp)
    }
}

@Composable
private fun MetricDivider() {
    Box(Modifier.width(1.dp).fillMaxHeight().background(Color(0x2E164F36)))
}

@Composable
private fun TrafficCard() {
    var animateProgress by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { animateProgress = true }
    val progress by animateFloatAsState(
        targetValue = if (animateProgress) 0.684f else 0f,
        animationSpec = tween(700, delayMillis = 120, easing = FastOutSlowInEasing),
        label = "monthly usage",
    )
    Surface(color = GreenCard, shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column {
            Column(Modifier.padding(start = 20.dp, top = 16.dp, end = 20.dp)) {
                TitleWithIcon(Icons.Outlined.Assessment, "本月流量")
                Spacer(Modifier.height(10.dp))
                Row(verticalAlignment = Alignment.Bottom) {
                    Text("68.4 GB", color = Ink, fontSize = 42.sp, lineHeight = 42.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-1.8).sp)
                    Spacer(Modifier.width(12.dp))
                    Text("/  100 GB", color = Color(0xFF275F43), fontSize = 16.sp, lineHeight = 20.sp, fontWeight = FontWeight.Medium, modifier = Modifier.padding(bottom = 3.dp))
                }
                Spacer(Modifier.height(9.dp))
                Box(Modifier.fillMaxWidth().height(9.dp).clip(CircleShape).background(Color(0x29164F36))) {
                    Box(Modifier.fillMaxWidth(progress).fillMaxHeight().clip(CircleShape).background(Color(0xFF19583A)))
                }
                Spacer(Modifier.height(14.dp))
            }
            HorizontalDivider(color = Hairline)
            Row(Modifier.fillMaxWidth().height(54.dp), verticalAlignment = Alignment.CenterVertically) {
                FooterItem(Modifier.weight(1.18f), Icons.Outlined.PersonOutline, "Signed in as sam #9178", 13)
                Box(Modifier.width(1.dp).fillMaxHeight().background(Color(0x2E164F36)))
                FooterItem(Modifier.weight(0.82f), Icons.AutoMirrored.Outlined.ReceiptLong, "查看订阅", 14)
            }
        }
    }
}

@Composable
private fun FooterItem(
    modifier: Modifier,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    text: String,
    fontSize: Int,
) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center) {
        Icon(icon, contentDescription = null, tint = GreenInk, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(8.dp))
        Text(text, maxLines = 1, color = Color(0xFF10271B), fontSize = fontSize.sp, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun SettingsCard() {
    Surface(color = Color(0xFFF5F4F0), shape = CardShape, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(horizontal = 16.dp)) {
            SettingsRow(Icons.Outlined.Share, "代理模式", "规则")
            HorizontalDivider(color = Color(0xFFD9D8D2))
            SettingsRow(Icons.Outlined.Apps, "应用分流", "12 个应用")
        }
    }
}

@Composable
private fun SettingsRow(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String, subtitle: String) {
    Row(Modifier.fillMaxWidth().height(64.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = GreenInk, modifier = Modifier.size(23.dp))
        Spacer(Modifier.width(13.dp))
        Column(Modifier.weight(1f)) {
            Text(title, color = Ink, fontSize = 16.sp, lineHeight = 19.sp, fontWeight = FontWeight(650))
            Spacer(Modifier.height(3.dp))
            Text(subtitle, color = Color(0xFF454D47), fontSize = 13.sp, lineHeight = 15.sp)
        }
        Icon(Icons.Outlined.ChevronRight, contentDescription = null, tint = Color(0xFF151A17), modifier = Modifier.size(21.dp))
    }
}

@Composable
private fun TitleWithIcon(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = GreenInk, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(10.dp))
        Text(title, color = Ink, fontSize = 17.sp, lineHeight = 21.sp, fontWeight = FontWeight.Bold)
    }
}

@Preview(widthDp = 427, heightDp = 952, showBackground = true)
@Composable
private fun Pixel10Preview() {
    SamHysteriaApp()
}
