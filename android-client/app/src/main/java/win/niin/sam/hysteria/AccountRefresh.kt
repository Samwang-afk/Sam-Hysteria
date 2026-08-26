package win.niin.sam.hysteria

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
        return current
    }
    return candidate.getOrThrow()
}

internal suspend fun runPeriodicAccountRefresh(
    initialDelayMillis: Long = 0L,
    wait: suspend (Long) -> Unit = { delay(it) },
    refresh: suspend () -> Unit,
) {
    require(initialDelayMillis >= 0L)
    if (initialDelayMillis > 0L) wait(initialDelayMillis)
    while (true) {
        refresh()
        wait(ACCOUNT_REFRESH_INTERVAL_MILLIS)
    }
}

internal object AccountProfileRefresher {
    private val inFlight = AtomicBoolean(false)

    suspend fun refresh(store: SessionStore): AccountRefreshResult? {
        if (!inFlight.compareAndSet(false, true)) return null
        try {
            val current = store.load() ?: return null
            val candidate = selectAccountProfileRefresh(
                current,
                runCatching { ControlApi.accountProfile(current) },
            )
            if (candidate == current) return AccountRefreshResult(current, false)
            val committed = try {
                store.commitRefreshedSession(current, candidate)
            } catch (_: Exception) {
                if (sessionAccessError(candidate) != null) candidate else store.load() ?: current
            }
            return AccountRefreshResult(committed, committed != current)
        } finally {
            inFlight.set(false)
        }
    }
}
