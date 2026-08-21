package win.niin.sam.hysteria

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal class AuthorizationException : IOException("激活信息无效")

internal data class AccountInfo(
    val name: String,
    val tag: String,
) {
    val displayName: String get() = "$name #$tag"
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
)

internal data class ClientSession(
    val account: AccountInfo,
    val subscription: SubscriptionInfo,
    val connection: ConnectionInfo,
) {
    fun withProfile(account: AccountInfo, subscription: SubscriptionInfo) =
        copy(account = account, subscription = subscription)

    fun toJson(): String = JSONObject()
        .put("account", account.toJson())
        .put("subscription", subscription.toJson())
        .put("connection", connection.toJson())
        .toString()

    companion object {
        fun fromJson(value: String): ClientSession {
            val root = JSONObject(value)
            return ClientSession(
                account = root.getJSONObject("account").toAccount(),
                subscription = root.getJSONObject("subscription").toSubscription(),
                connection = root.getJSONObject("connection").toConnection(),
            )
        }
    }
}

private fun AccountInfo.toJson() = JSONObject().put("name", name).put("tag", tag)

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

private fun JSONObject.toAccount() = AccountInfo(getString("name"), getString("tag"))

private fun JSONObject.toSubscription() = SubscriptionInfo(
    usedBytes = getLong("used_bytes"),
    quotaBytes = getLong("quota_bytes"),
    periodStart = getString("period_start"),
    periodEnd = getString("period_end"),
)

private fun JSONObject.toConnection() = ConnectionInfo(
    server = getString("server"),
    auth = getString("auth"),
    sni = optJSONObject("tls")?.getString("sni") ?: getString("sni"),
    configVersion = getInt("config_version"),
)

internal class SessionStore(context: Context) {
    private val preferences = context.getSharedPreferences("client", Context.MODE_PRIVATE)

    fun deviceId(): String {
        preferences.getString(KEY_DEVICE_ID, null)?.let { return it }
        val id = UUID.randomUUID().toString().replace("-", "")
        preferences.edit().putString(KEY_DEVICE_ID, id).apply()
        return id
    }

    fun save(session: ClientSession) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secretKey())
        val ciphertext = cipher.doFinal(session.toJson().toByteArray(StandardCharsets.UTF_8))
        val envelope = JSONObject()
            .put("iv", Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            .put("data", Base64.encodeToString(ciphertext, Base64.NO_WRAP))
            .toString()
        preferences.edit().putString(KEY_SESSION, envelope).apply()
    }

    fun load(): ClientSession? {
        val value = preferences.getString(KEY_SESSION, null) ?: return null
        return try {
            val envelope = JSONObject(value)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(
                Cipher.DECRYPT_MODE,
                secretKey(create = false),
                GCMParameterSpec(128, Base64.decode(envelope.getString("iv"), Base64.NO_WRAP)),
            )
            ClientSession.fromJson(
                String(
                    cipher.doFinal(Base64.decode(envelope.getString("data"), Base64.NO_WRAP)),
                    StandardCharsets.UTF_8,
                ),
            )
        } catch (_: Exception) {
            clear()
            null
        }
    }

    fun clear() {
        preferences.edit().remove(KEY_SESSION).apply()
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
        private const val KEY_SESSION = "session"
        private const val KEY_TIP_SEEN = "pro_tip_seen"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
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
    private const val BASE_URL = "https://hy2.localhost.gs.cn:17748"

    suspend fun activate(code: String, accountName: String, deviceId: String): ClientSession =
        withContext(Dispatchers.IO) {
            val body = JSONObject()
                .put("code", code)
                .put("account_name", accountName)
                .put("device_id", deviceId)
                .put("platform", "android")
            val response = request("POST", "/v1/activate", body = body)
            ClientSession(
                response.getJSONObject("account").toAccount(),
                response.getJSONObject("subscription").toSubscription(),
                response.getJSONObject("connection").toConnection(),
            )
        }

    suspend fun profile(session: ClientSession): ClientSession = withContext(Dispatchers.IO) {
        val response = request("GET", "/v1/profile", bearer = session.connection.auth)
        session.withProfile(
            response.getJSONObject("account").toAccount(),
            response.getJSONObject("subscription").toSubscription(),
        )
    }

    private fun request(
        method: String,
        path: String,
        body: JSONObject? = null,
        bearer: String? = null,
    ): JSONObject {
        val connection = URL(BASE_URL + path).openConnection() as HttpURLConnection
        try {
            connection.requestMethod = method
            connection.connectTimeout = 10_000
            connection.readTimeout = 10_000
            connection.setRequestProperty("Accept", "application/json")
            if (bearer != null) connection.setRequestProperty("Authorization", "Bearer $bearer")
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.outputStream.use {
                    it.write(body.toString().toByteArray(StandardCharsets.UTF_8))
                }
            }
            if (connection.responseCode !in 200..299) {
                if (connection.responseCode == 401) throw AuthorizationException()
                throw IOException("服务器暂时不可用")
            }
            return connection.inputStream.bufferedReader(StandardCharsets.UTF_8).use {
                JSONObject(it.readText())
            }
        } finally {
            connection.disconnect()
        }
    }
}

internal object SingBoxConfig {
    fun build(connection: ConnectionInfo): String {
        val separator = connection.server.lastIndexOf(':')
        require(separator > 0) { "invalid server" }
        val host = connection.server.substring(0, separator)
        val portValue = connection.server.substring(separator + 1)
        val hysteria = JSONObject()
            .put("type", "hysteria2")
            .put("tag", "proxy")
            .put("server", host)
            .put("password", connection.auth)
            .put("domain_resolver", "bootstrap")
            .put("tls", JSONObject().put("enabled", true).put("server_name", connection.sni))
        if ('-' in portValue) {
            hysteria.put("server_ports", JSONArray().put(portValue.replace('-', ':')))
            hysteria.put("hop_interval", "30s")
        } else {
            hysteria.put("server_port", portValue.toInt())
        }

        val bootstrap = JSONObject()
            .put("type", "udp")
            .put("tag", "bootstrap")
            .put("server", "223.5.5.5")
            .put("server_port", 53)
        val remoteDns = JSONObject()
            .put("type", "https")
            .put("tag", "remote")
            .put("server", "cloudflare-dns.com")
            .put("server_port", 443)
            .put("domain_resolver", "bootstrap")
            .put("detour", "proxy")
            .put("tls", JSONObject().put("enabled", true).put("server_name", "cloudflare-dns.com"))

        return JSONObject()
            .put("log", JSONObject().put("level", "warn"))
            .put(
                "dns",
                JSONObject()
                    .put("servers", JSONArray().put(bootstrap).put(remoteDns))
                    .put("final", "remote"),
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
                            .put(JSONObject().put("protocol", "dns").put("action", "hijack-dns"))
                            .put(
                                JSONObject()
                                    .put("ip_is_private", true)
                                    .put("action", "route")
                                    .put("outbound", "direct"),
                            ),
                    )
                    .put("final", "proxy")
                    .put("default_domain_resolver", "bootstrap")
                    .put("auto_detect_interface", true),
            )
            .toString()
    }
}
