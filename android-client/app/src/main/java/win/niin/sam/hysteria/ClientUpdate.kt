package win.niin.sam.hysteria

import android.content.Context
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.nio.charset.StandardCharsets
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.atomic.AtomicBoolean

internal const val OFFICIAL_DOWNLOAD_URL = "https://download.samutcheck.pro/"
internal const val UPDATE_CHECK_INTERVAL_MILLIS = 24L * 60 * 60 * 1_000

internal data class ClientUpdateNotice(
    val version: String,
    val notes: String,
    val downloadUrl: String,
    val mandatory: Boolean,
)

internal object ClientUpdateRuntime {
    private val requiredFlag = AtomicBoolean(false)
    private val main = Handler(Looper.getMainLooper())

    var required by mutableStateOf(false)
        private set
    var notice by mutableStateOf<ClientUpdateNotice?>(null)
        private set

    fun publish(candidate: ClientUpdateNotice) {
        if (candidate.mandatory) requiredFlag.set(true)
        main.post {
            val mustUpdate = requiredFlag.get()
            required = mustUpdate
            notice = if (mustUpdate) candidate.copy(mandatory = true) else candidate
        }
    }

    fun requireUpdate() {
        requiredFlag.set(true)
        main.post {
            required = true
            notice = (notice ?: ClientUpdateNotice(
                version = "新版本",
                notes = UPDATE_REQUIRED_MESSAGE,
                downloadUrl = OFFICIAL_DOWNLOAD_URL,
                mandatory = true,
            )).copy(mandatory = true)
        }
    }

    fun dismissOptional() {
        main.post {
            if (!requiredFlag.get() && notice?.mandatory != true) notice = null
        }
    }

    fun isRequired(): Boolean = requiredFlag.get()
}

internal class ClientUpdateChecker(context: Context) {
    private val preferences = context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE)

    suspend fun checkIfDue(nowMillis: Long = System.currentTimeMillis()): ClientUpdateNotice? =
        withContext(Dispatchers.IO) {
            val lastAttempt = preferences.getLong(KEY_LAST_ATTEMPT, 0L)
            if (!updateCheckDue(lastAttempt, nowMillis)) return@withContext null
            if (!preferences.edit().putLong(KEY_LAST_ATTEMPT, nowMillis).commit()) {
                return@withContext null
            }
            try {
                fetchAndroidRelease()
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                null
            }
        }

    private fun fetchAndroidRelease(): ClientUpdateNotice? {
        val connection = URL(MANIFEST_URL).openConnection() as HttpURLConnection
        try {
            connection.instanceFollowRedirects = false
            connection.connectTimeout = 8_000
            connection.readTimeout = 8_000
            connection.setRequestProperty("Accept", "application/json")
            if (connection.responseCode != HttpURLConnection.HTTP_OK) return null
            val declaredLength = connection.contentLengthLong
            if (declaredLength > MAX_MANIFEST_BYTES) return null
            val bytes = connection.inputStream.use { input ->
                val output = ByteArrayOutputStream()
                val buffer = ByteArray(4_096)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    if (output.size() + count > MAX_MANIFEST_BYTES) return null
                    output.write(buffer, 0, count)
                }
                output.toByteArray()
            }
            return parseAndroidReleaseManifest(
                String(bytes, StandardCharsets.UTF_8),
                BuildConfig.VERSION_NAME,
                BuildConfig.VERSION_CODE,
            )
        } finally {
            connection.disconnect()
        }
    }

    private companion object {
        const val MANIFEST_URL = "https://download.samutcheck.pro/release.json"
        const val PREFERENCES = "client_update"
        const val KEY_LAST_ATTEMPT = "last_attempt"
        const val MAX_MANIFEST_BYTES = 64 * 1_024
    }
}

internal fun updateCheckDue(lastAttemptMillis: Long, nowMillis: Long): Boolean =
    lastAttemptMillis <= 0L || nowMillis < lastAttemptMillis ||
        nowMillis - lastAttemptMillis >= UPDATE_CHECK_INTERVAL_MILLIS

internal fun parseAndroidReleaseManifest(
    value: String,
    currentVersion: String,
    currentVersionCode: Int,
): ClientUpdateNotice? = runCatching {
    val root = JSONObject(value)
    root.requireExactKeys("schemaVersion", "publishedAt", "platforms")
    require(root.strictInt("schemaVersion") == 1)
    requireValidUtcTimestamp(root.strictString("publishedAt"))

    val platforms = root.strictObject("platforms")
    require(platforms.keysSet() == setOf("android-arm64", "windows-x64"))
    platforms.strictObject("windows-x64").validateWindowsRelease()
    val android = platforms.strictObject("android-arm64")
    android.requireExactKeys(
        "version",
        "versionCode",
        "minimumSupported",
        "mandatory",
        "url",
        "sha256",
        "notes",
    )

    val version = android.strictString("version").toSemanticVersion()
    val minimumSupported = android.strictString("minimumSupported").toSemanticVersion()
    val installed = currentVersion.toSemanticVersion()
    val versionCode = android.strictInt("versionCode")
    require(versionCode > 0)
    require(minimumSupported <= version)
    requireOfficialDownload(android.strictString("url"))
    require(SHA256.matches(android.strictString("sha256")))
    val notes = android.strictString("notes").trim()
    require(notes.isNotEmpty() && notes.length <= 1_000)

    if (versionCode < currentVersionCode) return@runCatching null
    if (versionCode == currentVersionCode) return@runCatching null
    require(version > installed)
    ClientUpdateNotice(
        version = version.toString(),
        notes = notes,
        downloadUrl = android.strictString("url"),
        mandatory = android.strictBoolean("mandatory") || installed < minimumSupported,
    )
}.getOrNull()

private fun JSONObject.validateWindowsRelease() {
    requireExactKeys("version", "minimumSupported", "mandatory", "url", "sha256", "notes")
    val version = strictString("version").toSemanticVersion()
    val minimumSupported = strictString("minimumSupported").toSemanticVersion()
    require(minimumSupported <= version)
    strictBoolean("mandatory")
    requireOfficialDownload(strictString("url"))
    require(SHA256.matches(strictString("sha256")))
    val notes = strictString("notes").trim()
    require(notes.isNotEmpty() && notes.length <= 1_000)
}

private data class SemanticVersion(val major: Int, val minor: Int, val patch: Int) :
    Comparable<SemanticVersion> {
    override fun compareTo(other: SemanticVersion): Int =
        compareValuesBy(this, other, SemanticVersion::major, SemanticVersion::minor, SemanticVersion::patch)

    override fun toString(): String = "$major.$minor.$patch"
}

private fun String.toSemanticVersion(): SemanticVersion {
    require(SEMANTIC_VERSION.matches(this))
    val parts = split('.').map(String::toInt)
    return SemanticVersion(parts[0], parts[1], parts[2])
}

private fun requireOfficialDownload(value: String) {
    val uri = URI(value)
    require(
        uri.scheme == "https" &&
            uri.host == "download.samutcheck.pro" &&
            uri.port in setOf(-1, 443) &&
            uri.userInfo == null &&
            uri.fragment == null &&
            uri.query == null &&
            !uri.path.isNullOrBlank(),
    )
}

private fun requireValidUtcTimestamp(value: String) {
    require(UTC_TIMESTAMP.matches(value))
    val parser = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US).apply {
        isLenient = false
        timeZone = TimeZone.getTimeZone("UTC")
    }
    require(parser.parse(value) != null)
}

private fun JSONObject.requireExactKeys(vararg expected: String) {
    require(keysSet() == expected.toSet())
}

private fun JSONObject.keysSet(): Set<String> = keys().asSequence().toSet()

private fun JSONObject.strictObject(name: String): JSONObject =
    (get(name) as? JSONObject) ?: error("invalid $name")

private fun JSONObject.strictString(name: String): String =
    (get(name) as? String) ?: error("invalid $name")

private fun JSONObject.strictInt(name: String): Int =
    (get(name) as? Int) ?: error("invalid $name")

private fun JSONObject.strictBoolean(name: String): Boolean =
    (get(name) as? Boolean) ?: error("invalid $name")

private val SEMANTIC_VERSION = Regex("^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$")
private val SHA256 = Regex("^[0-9a-f]{64}$")
private val UTC_TIMESTAMP = Regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
