package win.niin.sam.hysteria

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import java.security.SecureRandom
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal class AuthorizationException : IOException("登录或激活信息无效")
internal class NodeUnavailableException : IOException("该线路暂不可用，请稍后重试")
internal class UpdateRequiredException : IOException(UPDATE_REQUIRED_MESSAGE)

internal const val UPDATE_REQUIRED_MESSAGE = "当前客户端版本已停用，请更新后继续使用"

internal data class AccountInfo(
    val name: String,
    val tag: String,
    val expiresAt: String? = null,
) {
    val displayName: String get() = "$name #$tag"
    val identity: String get() = "$name#$tag"
}

internal data class SubscriptionInfo(
    val usedBytes: Long,
    val quotaBytes: Long,
    val periodStart: String,
    val periodEnd: String,
)

internal data class ConnectionInfo(
    val server: String,
    val auth: String,
    val sni: String,
    val configVersion: Int,
    val nodeId: String = "",
)

internal data class KnownNodeConfig(
    val configVersion: Int,
    val server: String,
    val sni: String,
)

internal data class NodeInfo(
    val nodeId: String,
    val displayName: String,
    val lineDescription: String,
    val accentToken: String,
    val usageMultiplierTenths: Int,
    val isDefault: Boolean,
    val selectable: Boolean,
    val available: Boolean,
    val status: String,
    val unavailableReason: String?,
) {
    init {
        require(Regex("^[a-z0-9][a-z0-9_-]{0,63}$").matches(nodeId)) { "invalid node" }
        require(displayName.isNotBlank() && displayName.length <= 64) { "invalid node name" }
        require(lineDescription.length <= 128) { "invalid line description" }
        require(accentToken in setOf("gold", "blue", "orange")) { "invalid node accent" }
        require(usageMultiplierTenths in 1..1000) { "invalid usage multiplier" }
    }

    val canSelect: Boolean get() = selectable && available
}

internal data class AccountSessionInfo(
    val token: String,
    val expiresAt: String,
)

internal data class MigrationInfo(
    val claimed: Boolean,
    val canAutoClaim: Boolean,
)

internal data class AccessInfo(
    val allowed: Boolean,
    val reason: String? = null,
)

internal data class PendingDevice(
    val id: String,
    val auth: String,
)

internal fun newPendingDevice(): PendingDevice {
    val bytes = ByteArray(32).also(SecureRandom()::nextBytes)
    return PendingDevice(
        UUID.randomUUID().toString().replace("-", ""),
        Base64.encodeToString(
            bytes,
            Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING,
        ),
    )
}

internal data class ClientSession(
    val account: AccountInfo,
    val subscription: SubscriptionInfo,
    val connection: ConnectionInfo,
    val accountSession: AccountSessionInfo? = null,
    val migration: MigrationInfo? = null,
    val access: AccessInfo = AccessInfo(true),
    val selectedNodeId: String? = null,
    val knownNodeConfigs: Map<String, KnownNodeConfig> = emptyMap(),
) {
    fun withLegacyProfile(account: AccountInfo, subscription: SubscriptionInfo) =
        copy(account = account, subscription = subscription)

    fun withV2Profile(root: JSONObject): ClientSession {
        val remote = root.getJSONObject("connection").toConnection(connection.auth)
        val firstV2Profile = accountSession == null
        val selected = selectedNodeId ?: (
            if (firstV2Profile) remote.nodeId else connection.nodeId.ifEmpty { remote.nodeId }
        ).takeIf(String::isNotEmpty)
        val known = knownNodeConfigs.withCurrent(connection)
        val nextConnection = when {
            firstV2Profile -> remote
            selected != null && remote.nodeId != selected -> connection
            connection.nodeId.isEmpty() -> remote
            remote.nodeId != connection.nodeId -> connection
            remote.configVersion > connection.configVersion && known.accepts(remote) -> remote
            else -> connection
        }
        return copy(
            account = root.getJSONObject("account").toAccount(),
            subscription = root.getJSONObject("subscription").toSubscription(),
            connection = nextConnection,
            accountSession = root.optJSONObject("session")?.toAccountSession() ?: accountSession,
            migration = root.optJSONObject("migration")?.toMigration() ?: migration,
            access = root.getJSONObject("access").toAccess(),
            selectedNodeId = selected,
            knownNodeConfigs = if (nextConnection == remote) known.withConnection(remote) else known,
        )
    }

    fun withV2Account(root: JSONObject): ClientSession = copy(
        account = root.getJSONObject("account").toAccount(),
        subscription = root.getJSONObject("subscription").toSubscription(),
        accountSession = root.optJSONObject("session")?.toAccountSession() ?: accountSession,
        migration = root.optJSONObject("migration")?.toMigration() ?: migration,
        access = root.getJSONObject("access").toAccess(),
    )

    fun withAccountProfile(
        account: AccountInfo,
        subscription: SubscriptionInfo,
        accountSession: AccountSessionInfo? = this.accountSession,
        migration: MigrationInfo? = this.migration,
        access: AccessInfo = this.access,
    ): ClientSession = copy(
        account = account,
        subscription = subscription,
        accountSession = accountSession,
        migration = migration,
        access = access,
    )

    fun toJson(): String = JSONObject()
        .put("account", account.toJson())
        .put("subscription", subscription.toJson())
        .put("connection", connection.toJson())
        .apply {
            accountSession?.let { put("session", it.toJson()) }
            migration?.let { put("migration", it.toJson()) }
            put("access", access.toJson())
            selectedNodeId?.let { put("selected_node_id", it) }
            put("known_node_configs", knownNodeConfigs.toJson())
        }
        .toString()

    companion object {
        fun fromJson(value: String): ClientSession {
            val root = JSONObject(value)
            return ClientSession(
                account = root.getJSONObject("account").toAccount(),
                subscription = root.getJSONObject("subscription").toSubscription(),
                connection = root.getJSONObject("connection").toConnection(),
                accountSession = root.optJSONObject("session")?.toAccountSession(),
                migration = root.optJSONObject("migration")?.toMigration(),
                access = root.optJSONObject("access")?.toAccess() ?: AccessInfo(true),
                selectedNodeId = root.nullableString("selected_node_id"),
                knownNodeConfigs = root.optJSONObject("known_node_configs")?.toKnownNodeConfigs().orEmpty(),
            )
        }

        fun fromV2(root: JSONObject, deviceAuth: String): ClientSession = ClientSession(
            account = root.getJSONObject("account").toAccount(),
            subscription = root.getJSONObject("subscription").toSubscription(),
            connection = root.getJSONObject("connection").toConnection(deviceAuth),
            accountSession = root.getJSONObject("session").toAccountSession(),
            migration = root.getJSONObject("migration").toMigration(),
            access = root.getJSONObject("access").toAccess(),
            selectedNodeId = root.getJSONObject("connection").optString("node_id").takeIf(String::isNotEmpty),
            knownNodeConfigs = emptyMap<String, KnownNodeConfig>().withConnection(
                root.getJSONObject("connection").toConnection(deviceAuth),
            ),
        )
    }
}

internal fun selectRefreshedSession(
    current: ClientSession,
    candidate: Result<ClientSession>,
    latest: ClientSession?,
): ClientSession {
    candidate.exceptionOrNull()?.let { error ->
        if (error is UpdateRequiredException) throw error
    }
    val next = candidate.getOrNull()
    if (next != null && sessionAccessError(next) != null) return next
    return latest ?: next ?: current
}

internal fun validAccountAccessCredentials(
    password: String,
    migrationCode: String,
    migration: MigrationInfo?,
): Boolean {
    val passwordValid = password.length in 8..128
    val codeValid = Regex("^[A-Za-z0-9_-]{16,128}$").matches(migrationCode)
    return when {
        migration?.canAutoClaim == true -> passwordValid
        migration?.claimed == false -> passwordValid && codeValid
        migrationCode.isEmpty() -> passwordValid
        migration?.claimed == true -> password.isEmpty() && codeValid
        else -> codeValid && (password.isEmpty() || passwordValid)
    }
}

internal fun keepStoredSession(existing: ClientSession, candidate: ClientSession): Boolean =
    existing.accountSession != null &&
        (candidate.accountSession == null ||
            (!isExplicitNodeChange(existing, candidate) &&
                (existing.connection.nodeId != candidate.connection.nodeId ||
                    existing.connection.configVersion > candidate.connection.configVersion ||
                    (existing.connection.configVersion == candidate.connection.configVersion &&
                        existing.connection != candidate.connection))))

internal fun hasNewConnection(current: ClientSession, candidate: ClientSession): Boolean =
    (current.accountSession == null && candidate.accountSession != null) ||
        (current.connection.nodeId != candidate.connection.nodeId &&
            candidate.selectedNodeId == candidate.connection.nodeId) ||
        (current.connection.nodeId == candidate.connection.nodeId &&
            candidate.connection.configVersion > current.connection.configVersion)

private fun isExplicitNodeChange(existing: ClientSession, candidate: ClientSession): Boolean =
    candidate.selectedNodeId != null &&
        candidate.selectedNodeId == candidate.connection.nodeId &&
        candidate.selectedNodeId != existing.selectedNodeId

internal fun selectExplicitConnection(
    current: ClientSession,
    target: ConnectionInfo,
): ClientSession {
    require(target.nodeId.isNotEmpty()) { "线路配置无效" }
    val localTarget = target.copy(auth = current.connection.auth)
    val known = current.knownNodeConfigs.withCurrent(current.connection)
    known.validate(localTarget)
    return current.copy(
        connection = localTarget,
        selectedNodeId = localTarget.nodeId,
        knownNodeConfigs = known.withConnection(localTarget),
    )
}

private fun Map<String, KnownNodeConfig>.withCurrent(connection: ConnectionInfo) =
    if (connection.nodeId.isEmpty() || containsKey(connection.nodeId)) this else withConnection(connection)

private fun Map<String, KnownNodeConfig>.withConnection(connection: ConnectionInfo): Map<String, KnownNodeConfig> =
    if (connection.nodeId.isEmpty()) this else this + (
        connection.nodeId to KnownNodeConfig(
            connection.configVersion,
            connection.server,
            connection.sni,
        )
    )

private fun Map<String, KnownNodeConfig>.accepts(connection: ConnectionInfo): Boolean =
    runCatching { validate(connection) }.isSuccess

private fun Map<String, KnownNodeConfig>.validate(connection: ConnectionInfo) {
    val known = this[connection.nodeId] ?: return
    if (connection.configVersion < known.configVersion) throw IOException("线路配置已过期")
    if (connection.configVersion == known.configVersion &&
        (connection.server != known.server || connection.sni != known.sni)
    ) {
        throw IOException("线路配置冲突，请重试")
    }
}

internal fun parseNodeConfig(
    root: JSONObject,
    requestedNodeId: String,
    localAuth: String,
): ConnectionInfo {
    val target = root.getJSONObject("connection").toConnection(localAuth)
    if (target.nodeId != requestedNodeId) throw IOException("服务器返回了错误的线路")
    return target
}

internal fun shouldRetryUpgrade(session: ClientSession): Boolean =
    session.migration?.claimed != true

internal fun accessError(access: AccessInfo): String? {
    if (access.allowed) return null
    return when (access.reason) {
        "expired" -> "账号已到期"
        "quota_exhausted" -> "本月流量已用完"
        "disabled" -> "账号已停用"
        else -> "账号暂时不可用"
    }
}

internal fun sessionAccessError(session: ClientSession): String? =
    accessError(session.access) ?: if (
        session.subscription.usedBytes >= session.subscription.quotaBytes
    ) "本月流量已用完" else null

internal fun accountAccessNotice(session: ClientSession?, updateRequired: Boolean): String? = when {
    updateRequired -> UPDATE_REQUIRED_MESSAGE
    session == null -> null
    else -> sessionAccessError(session)
}

private fun AccountInfo.toJson() = JSONObject().put("name", name).put("tag", tag).apply {
    expiresAt?.let { put("expires_at", it) }
}

private fun SubscriptionInfo.toJson() = JSONObject()
    .put("used_bytes", usedBytes)
    .put("quota_bytes", quotaBytes)
    .put("period_start", periodStart)
    .put("period_end", periodEnd)

private fun ConnectionInfo.toJson() = JSONObject()
    .put("server", server)
    .put("auth", auth)
    .put("sni", sni)
    .put("config_version", configVersion)
    .apply { if (nodeId.isNotEmpty()) put("node_id", nodeId) }

private fun AccountSessionInfo.toJson() = JSONObject()
    .put("token", token)
    .put("expires_at", expiresAt)

private fun MigrationInfo.toJson() = JSONObject()
    .put("claimed", claimed)
    .put("can_auto_claim", canAutoClaim)

private fun AccessInfo.toJson() = JSONObject()
    .put("allowed", allowed)
    .apply { reason?.let { put("reason", it) } }

private fun Map<String, KnownNodeConfig>.toJson() = JSONObject().also { root ->
    forEach { (nodeId, config) ->
        root.put(
            nodeId,
            JSONObject()
                .put("config_version", config.configVersion)
                .put("server", config.server)
                .put("sni", config.sni),
        )
    }
}

internal fun selectedNodeConfigId(session: ClientSession): String? =
    session.selectedNodeId?.takeIf { sessionAccessError(session) == null }

private fun JSONObject.toAccount() = AccountInfo(
    getString("name"),
    getString("tag"),
    nullableString("expires_at"),
)

private fun JSONObject.toSubscription() = SubscriptionInfo(
    usedBytes = getLong("used_bytes"),
    quotaBytes = getLong("quota_bytes"),
    periodStart = getString("period_start"),
    periodEnd = getString("period_end"),
)

private fun JSONObject.toConnection(localAuth: String? = null) = ConnectionInfo(
    server = getString("server"),
    auth = localAuth ?: getString("auth"),
    sni = optJSONObject("tls")?.getString("sni") ?: getString("sni"),
    configVersion = getInt("config_version").also { require(it > 0) },
    nodeId = optString("node_id"),
)

private fun JSONObject.toAccountSession() = AccountSessionInfo(
    token = getString("token"),
    expiresAt = getString("expires_at"),
)

private fun JSONObject.toMigration() = MigrationInfo(
    claimed = getBoolean("claimed"),
    canAutoClaim = getBoolean("can_auto_claim"),
)

private fun JSONObject.toAccess() = AccessInfo(
    allowed = getBoolean("allowed"),
    reason = nullableString("reason"),
)

private fun JSONObject.toKnownNodeConfigs(): Map<String, KnownNodeConfig> =
    keys().asSequence().associateWith { nodeId ->
        require(Regex("^[a-z0-9][a-z0-9_-]{0,63}$").matches(nodeId)) { "invalid node" }
        val config = getJSONObject(nodeId)
        KnownNodeConfig(
            configVersion = config.getInt("config_version").also { require(it > 0) },
            server = config.getString("server"),
            sni = config.getString("sni"),
        )
    }

private fun JSONObject.nullableString(key: String) =
    if (has(key) && !isNull(key)) getString(key) else null

internal class SessionStore(context: Context) {
    private val preferences = context.getSharedPreferences("client", Context.MODE_PRIVATE)

    fun deviceId(): String {
        preferences.getString(KEY_DEVICE_ID, null)?.let { return it }
        val id = UUID.randomUUID().toString().replace("-", "")
        if (!preferences.edit().putString(KEY_DEVICE_ID, id).commit()) {
            throw IOException("无法保存设备信息")
        }
        return id
    }

    fun pendingDevice(): PendingDevice {
        preferences.getString(KEY_PENDING_DEVICE, null)?.let { value ->
            runCatching {
                val root = JSONObject(decrypt(value))
                return PendingDevice(root.getString("id"), root.getString("auth"))
            }
            preferences.edit().remove(KEY_PENDING_DEVICE).commit()
        }
        val pending = newPendingDevice()
        val value = encrypt(JSONObject().put("id", pending.id).put("auth", pending.auth).toString())
        if (!preferences.edit().putString(KEY_PENDING_DEVICE, value).commit()) {
            throw IOException("无法保存设备信息")
        }
        return pending
    }

    fun save(session: ClientSession, deviceId: String? = null): ClientSession =
        saveExpected(null, session, deviceId)

    fun commitSelectedConnection(
        expected: ClientSession,
        target: ConnectionInfo,
    ): ClientSession = saveExpected(expected, selectExplicitConnection(expected, target), null)

    fun commitRefreshedSession(
        expected: ClientSession,
        target: ClientSession,
    ): ClientSession = saveExpected(expected, target, null)

    suspend fun update(transform: suspend (ClientSession) -> ClientSession): ClientSession =
        UPDATE_LOCK.withLock {
            val current = load() ?: throw IOException("需要重新登录")
            val candidate = transform(current)
            try {
                saveExpected(current, candidate, null)
            } catch (error: Exception) {
                if (sessionAccessError(candidate) != null) candidate else throw error
            }
        }

    private fun saveExpected(
        expected: ClientSession?,
        session: ClientSession,
        deviceId: String?,
    ): ClientSession = synchronized(SAVE_LOCK) {
        val existing = load()
        if (existing != expected) throw IOException("会话已变化，请重试")
        if (existing == session && deviceId == null) return@synchronized existing
        if (existing != null && keepStoredSession(existing, session)) {
            return@synchronized existing
        }
        val editor = preferences.edit().putString(KEY_SESSION, encrypt(session.toJson()))
        if (deviceId != null) editor.putString(KEY_DEVICE_ID, deviceId).remove(KEY_PENDING_DEVICE)
        if (!editor.commit()) throw IOException("无法保存会话")
        TunnelRuntime.notifySessionChanged()
        session
    }

    private fun encrypt(value: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secretKey())
        val ciphertext = cipher.doFinal(value.toByteArray(StandardCharsets.UTF_8))
        return JSONObject()
            .put("iv", Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            .put("data", Base64.encodeToString(ciphertext, Base64.NO_WRAP))
            .toString()
    }

    private fun decrypt(value: String): String {
        val envelope = JSONObject(value)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(
            Cipher.DECRYPT_MODE,
            secretKey(create = false),
            GCMParameterSpec(128, Base64.decode(envelope.getString("iv"), Base64.NO_WRAP)),
        )
        return String(
            cipher.doFinal(Base64.decode(envelope.getString("data"), Base64.NO_WRAP)),
            StandardCharsets.UTF_8,
        )
    }

    fun load(): ClientSession? {
        val value = preferences.getString(KEY_SESSION, null) ?: return null
        return runCatching { ClientSession.fromJson(decrypt(value)) }.getOrElse {
            clear()
            null
        }
    }

    fun clear() {
        preferences.edit().remove(KEY_SESSION).commit()
    }

    fun tipForLaunch(): String {
        if (!preferences.getBoolean(KEY_TIP_SEEN, false)) {
            preferences.edit().putBoolean(KEY_TIP_SEEN, true).apply()
            return FIRST_TIP
        }
        return TIPS.random()
    }

    private fun secretKey(create: Boolean = true): SecretKey {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        if (!create) throw IllegalStateException("missing keystore key")
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build(),
        )
        return generator.generateKey()
    }

    companion object {
        const val FIRST_TIP = "CN2 GIA 线路价格不菲，好用记得去 GitHub/Samwang-afk 支持下作者！"
        private const val KEY_ALIAS = "sam_hysteria_session"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_PENDING_DEVICE = "pending_device"
        private const val KEY_SESSION = "session"
        private const val KEY_TIP_SEEN = "pro_tip_seen"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private val SAVE_LOCK = Any()
        private val UPDATE_LOCK = Mutex()
        private val TIPS = listOf(
            FIRST_TIP,
            "规则模式适合日常使用，兼顾速度与本地访问。",
            "网络切换后连接异常时，先断开再重新连接。",
            "延迟突然升高时，先检查当前 Wi-Fi 或移动网络。",
            "长时间不用时断开 VPN，可减少电量消耗。",
            "应用分流只让需要的应用经过隧道。",
            "保持系统时间自动同步，有助于 TLS 正常验证。",
        )
    }
}

internal object ControlApi {
    private const val BASE_URL = "https://samutcheck.pro"

    suspend fun register(
        code: String,
        accountName: String,
        tag: String,
        password: String,
        device: PendingDevice,
    ): ClientSession =
        withContext(Dispatchers.IO) {
            val body = JSONObject()
                .put("code", code)
                .put("account_name", accountName)
                .put("tag", tag)
                .put("password", password)
                .put("device_id", device.id)
                .put("device_auth", device.auth)
                .put("platform", "android")
                .put("client_version", BuildConfig.VERSION_NAME)
            val response = request(BASE_URL, "POST", "/v1/activate", body = body)
            ClientSession.fromV2(response, device.auth)
        }

    suspend fun legacyProfile(session: ClientSession): ClientSession = withContext(Dispatchers.IO) {
        val response = request(
            BASE_URL,
            "GET",
            "/v1/profile",
            bearer = session.connection.auth,
        )
        session.withLegacyProfile(
            response.getJSONObject("account").toAccount(),
            response.getJSONObject("subscription").toSubscription(),
        )
    }

    suspend fun upgrade(session: ClientSession, deviceId: String): ClientSession =
        withContext(Dispatchers.IO) {
            val body = deviceBody(deviceId)
            val response = request(
                BASE_URL,
                "POST",
                "/api/v2/session/upgrade",
                body,
                session.connection.auth,
            )
            session.withV2Profile(response)
        }

    suspend fun profile(session: ClientSession): ClientSession = withContext(Dispatchers.IO) {
        val token = session.accountSession?.token ?: throw AuthorizationException()
        session.withV2Profile(
            request(BASE_URL, "GET", "/api/v2/profile", bearer = token),
        )
    }

    suspend fun accountProfile(session: ClientSession): ClientSession = withContext(Dispatchers.IO) {
        if (session.accountSession == null) return@withContext legacyProfile(session)
        val token = session.accountSession.token
        val root = request(BASE_URL, "GET", "/api/v2/profile", bearer = token)
        session.withAccountProfile(
            account = root.getJSONObject("account").toAccount(),
            subscription = root.getJSONObject("subscription").toSubscription(),
            accountSession = root.optJSONObject("session")?.toAccountSession() ?: session.accountSession,
            migration = root.optJSONObject("migration")?.toMigration() ?: session.migration,
            access = root.getJSONObject("access").toAccess(),
        )
    }

    suspend fun nodes(session: ClientSession): List<NodeInfo> = withContext(Dispatchers.IO) {
        val token = session.accountSession?.token ?: throw AuthorizationException()
        val values = request(BASE_URL, "GET", "/api/v2/nodes", bearer = token)
            .getJSONArray("nodes")
        List(values.length()) { index -> values.getJSONObject(index).toNodeInfo() }
    }

    suspend fun nodeConfig(session: ClientSession, nodeId: String): ConnectionInfo =
        withContext(Dispatchers.IO) {
            val token = session.accountSession?.token ?: throw AuthorizationException()
            val response = request(
                BASE_URL,
                "POST",
                "/api/v2/nodes/config",
                JSONObject().put("node_id", nodeId),
                token,
            )
            parseNodeConfig(response, nodeId, session.connection.auth)
        }

    suspend fun refresh(session: ClientSession, deviceId: String): ClientSession {
        val refreshed = if (session.accountSession == null) {
            upgrade(session, deviceId)
        } else try {
            profile(session)
        } catch (error: AuthorizationException) {
            if (!shouldRetryUpgrade(session)) throw error
            upgrade(session, deviceId)
        }
        val selectedNodeId = selectedNodeConfigId(refreshed) ?: return refreshed
        return selectExplicitConnection(refreshed, nodeConfig(refreshed, selectedNodeId))
    }

    suspend fun claim(session: ClientSession, password: String): ClientSession =
        withContext(Dispatchers.IO) {
            val token = session.accountSession?.token ?: throw AuthorizationException()
            session.withV2Account(
                request(
                    BASE_URL,
                    "POST",
                    "/api/v2/account/claim",
                    JSONObject().put("password", password),
                    token,
                ),
            )
        }

    suspend fun login(identity: String, password: String, device: PendingDevice): ClientSession =
        withContext(Dispatchers.IO) {
            ClientSession.fromV2(
                request(
                    BASE_URL,
                    "POST",
                    "/api/v2/session/login",
                    deviceBody(device.id, device.auth)
                        .put("identity", identity)
                        .put("password", password),
                ),
                device.auth,
            )
        }

    suspend fun login(
        session: ClientSession,
        deviceId: String,
        password: String,
    ): ClientSession = withContext(Dispatchers.IO) {
        session.withV2Account(
            request(
                BASE_URL,
                "POST",
                "/api/v2/session/login",
                deviceBody(deviceId, session.connection.auth)
                    .put("identity", session.account.identity)
                    .put("password", password),
            ),
        )
    }

    suspend fun migrationClaim(
        identity: String,
        migrationCode: String,
        password: String?,
        device: PendingDevice,
    ): ClientSession = withContext(Dispatchers.IO) {
        val body = deviceBody(device.id, device.auth)
            .put("identity", identity)
            .put("migration_code", migrationCode)
        if (!password.isNullOrEmpty()) body.put("password", password)
        ClientSession.fromV2(
            request(BASE_URL, "POST", "/api/v2/account/claim/migration", body),
            device.auth,
        )
    }

    suspend fun migrationClaim(
        session: ClientSession,
        deviceId: String,
        migrationCode: String,
        password: String?,
    ): ClientSession {
        val claimed = migrationClaim(
            session.account.identity,
            migrationCode,
            password,
            PendingDevice(deviceId, session.connection.auth),
        )
        if (session.accountSession == null) return claimed
        return session.copy(
            account = claimed.account,
            subscription = claimed.subscription,
            accountSession = claimed.accountSession,
            migration = claimed.migration,
            access = claimed.access,
        )
    }

    private fun deviceBody(deviceId: String, deviceAuth: String? = null) = JSONObject()
        .put("device_id", deviceId)
        .put("platform", "android")
        .put("client_version", BuildConfig.VERSION_NAME)
        .apply { deviceAuth?.let { put("device_auth", it) } }

    private fun request(
        baseUrl: String,
        method: String,
        path: String,
        body: JSONObject? = null,
        bearer: String? = null,
    ): JSONObject {
        val connection = URL(baseUrl + path).openConnection() as HttpURLConnection
        try {
            connection.requestMethod = method
            connection.connectTimeout = 10_000
            connection.readTimeout = 10_000
            connection.setRequestProperty("Accept", "application/json")
            setClientVersionHeader(connection)
            if (bearer != null) connection.setRequestProperty("Authorization", "Bearer $bearer")
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.outputStream.use {
                    it.write(body.toString().toByteArray(StandardCharsets.UTF_8))
                }
            }
            val responseCode = connection.responseCode
            if (responseCode !in 200..299) {
                val errorCode = runCatching {
                    connection.errorStream?.bufferedReader(StandardCharsets.UTF_8)?.use {
                        JSONObject(it.readText()).optString("error")
                    }
                }.getOrNull()
                val error = controlApiFailure(responseCode, errorCode)
                if (error is UpdateRequiredException) ClientUpdateRuntime.requireUpdate()
                throw error
            }
            return connection.inputStream.bufferedReader(StandardCharsets.UTF_8).use {
                JSONObject(it.readText())
            }
        } finally {
            connection.disconnect()
        }
    }
}

internal fun setClientVersionHeader(connection: HttpURLConnection) {
    connection.setRequestProperty("X-Sam-Client-Version", BuildConfig.VERSION_NAME)
}

internal fun controlApiFailure(responseCode: Int, errorCode: String?): IOException = when {
    responseCode == 401 -> AuthorizationException()
    responseCode == 409 && errorCode == "node_unavailable" -> NodeUnavailableException()
    responseCode == 426 && errorCode == "client_update_required" -> UpdateRequiredException()
    else -> IOException("服务器暂时不可用")
}

private fun JSONObject.toNodeInfo() = NodeInfo(
    nodeId = getString("node_id"),
    displayName = getString("display_name"),
    lineDescription = getString("line_description"),
    accentToken = getString("accent_token"),
    usageMultiplierTenths = getInt("usage_multiplier_tenths"),
    isDefault = getBoolean("default"),
    selectable = getBoolean("selectable"),
    available = getBoolean("available"),
    status = getString("status"),
    unavailableReason = nullableString("unavailable_reason"),
)

internal object SingBoxConfig {
    private const val LEGACY_NODE_DOMAIN = "hy2.localhost.gs.cn"
    private const val NODE_IPV4 = "168.93.198.4"

    fun build(connection: ConnectionInfo): String {
        val (configuredHost, ports) = parseEndpoint(connection.server)
        val host = if (configuredHost == LEGACY_NODE_DOMAIN) NODE_IPV4 else configuredHost
        val hysteria = JSONObject()
            .put("type", "hysteria2")
            .put("tag", "proxy")
            .put("server", host)
            .put("password", connection.auth)
            .put("domain_resolver", "local")
            .put("tls", JSONObject().put("enabled", true).put("server_name", connection.sni))
        if (':' in ports) {
            hysteria.put("server_ports", JSONArray().put(ports))
            hysteria.put("hop_interval", "30s")
        } else {
            hysteria.put("server_port", ports.toInt())
        }

        val localDns = JSONObject()
            .put("type", "udp")
            .put("tag", "local")
            .put("server", "223.5.5.5")
            .put("server_port", 53)
        val remoteDns = JSONObject()
            .put("type", "udp")
            .put("tag", "remote")
            .put("server", "1.1.1.1")
            .put("server_port", 53)
            .put("detour", "proxy")

        return JSONObject()
            .put("log", JSONObject().put("level", "warn"))
            .put(
                "dns",
                JSONObject()
                    .put("servers", JSONArray().put(localDns).put(remoteDns))
                    .put("final", "remote")
                    .put("strategy", "ipv4_only"),
            )
            .put(
                "inbounds",
                JSONArray().put(
                    JSONObject()
                        .put("type", "tun")
                        .put("tag", "tun-in")
                        .put("address", JSONArray().put("172.19.0.1/30"))
                        .put("mtu", 1400)
                        .put("auto_route", true)
                        .put("stack", "mixed"),
                ),
            )
            .put(
                "outbounds",
                JSONArray()
                    .put(hysteria)
                    .put(JSONObject().put("type", "direct").put("tag", "direct")),
            )
            .put(
                "route",
                JSONObject()
                    .put(
                        "rules",
                        JSONArray()
                            .put(JSONObject().put("port", 53).put("action", "hijack-dns"))
                            .put(
                                JSONObject()
                                    .put("ip_is_private", true)
                                    .put("action", "route")
                                    .put("outbound", "direct"),
                            ),
                    )
                    .put("final", "proxy")
                    .put("default_domain_resolver", "remote")
                    .put("auto_detect_interface", true),
            )
            .toString()
    }

    private fun parseEndpoint(value: String): Pair<String, String> {
        val (host, rawPorts) = if (value.startsWith('[')) {
            val end = value.indexOf("]:" )
            require(end > 1) { "invalid server" }
            value.substring(1, end) to value.substring(end + 2)
        } else {
            val separator = value.lastIndexOf(':')
            require(separator > 0) { "invalid server" }
            value.substring(0, separator) to value.substring(separator + 1)
        }
        require(host.isNotBlank() && host.none(Char::isWhitespace)) { "invalid server" }
        val bounds = rawPorts.split('-', limit = 2).map(String::toInt)
        require(bounds[0] in 1..65535 && (bounds.size == 1 || bounds[1] in bounds[0]..65535)) {
            "invalid server"
        }
        return host to if (bounds.size == 1) bounds[0].toString() else "${bounds[0]}:${bounds[1]}"
    }
}
