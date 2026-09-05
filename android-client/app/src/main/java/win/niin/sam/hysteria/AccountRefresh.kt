package win.niin.sam.hysteria

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.delay
import java.util.concurrent.CancellationException
import java.util.concurrent.atomic.AtomicBoolean

internal const val ACCOUNT_REFRESH_INTERVAL_MILLIS = 60_000L

internal data class AccountRefreshResult(
    val session: ClientSession,
    val changed: Boolean,
)

internal fun selectAccountProfileRefresh(
    current: ClientSession,
    candidate: Result<ClientSession>,
): ClientSession {
    candidate.exceptionOrNull()?.let { error ->
        if (error is UpdateRequiredException || error is CancellationException) throw error
        if (error is AuthorizationException) return current.copy(access = AccessInfo(false, "login_required"))
        return current
    }
    return candidate.getOrThrow()
}

internal suspend fun runPeriodicAccountRefresh(
    initialDelayMillis: Long = 0L,
    wait: suspend (Long) -> Unit = { delay(it) },
    onFailure: (Exception) -> Unit = {},
    refresh: suspend () -> Unit,
) {
    require(initialDelayMillis >= 0L)
    if (initialDelayMillis > 0L) wait(initialDelayMillis)
    while (true) {
        try {
            refresh()
        } catch (error: CancellationException) {
            throw error
        } catch (error: UpdateRequiredException) {
            throw error
        } catch (error: Exception) {
            onFailure(error)
        }
        wait(ACCOUNT_REFRESH_INTERVAL_MILLIS)
    }
}

internal object AccountProfileRefresher {
    private val inFlight = AtomicBoolean(false)

    suspend fun refresh(store: SessionStore): AccountRefreshResult? = withContext(Dispatchers.IO) {
        if (!inFlight.compareAndSet(false, true)) return@withContext null
        try {
            val current = store.load() ?: return@withContext null
            val candidate = selectAccountProfileRefresh(
                current,
                runCatching { ControlApi.accountProfile(current) },
            )
            if (candidate == current) return@withContext AccountRefreshResult(current, false)
            val committed = try {
                store.commitRefreshedSession(current, candidate)
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                selectRefreshedSession(current, Result.success(candidate), store.load())
            }
            return@withContext AccountRefreshResult(committed, committed != current)
        } finally {
            inFlight.set(false)
        }
    }
}
