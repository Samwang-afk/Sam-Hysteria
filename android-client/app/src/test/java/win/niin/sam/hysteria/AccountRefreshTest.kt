package win.niin.sam.hysteria

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.HttpURLConnection
import java.net.SocketTimeoutException
import java.net.URL

class AccountRefreshTest {
    @Test
    fun clientVersionHeaderMatchesBackendContract() {
        val connection = URL("http://localhost").openConnection() as HttpURLConnection

        setClientVersionHeader(connection)

        assertEquals(BuildConfig.VERSION_NAME, connection.getRequestProperty("X-Sam-Client-Version"))
        assertEquals(null, connection.getRequestProperty("X-Client-Version"))
        assertEquals(null, connection.getRequestProperty("X-Client-Version-Code"))
    }

    @Test
    fun periodicRefreshRunsImmediatelyAndThenEveryMinute() = runBlocking {
        var refreshes = 0
        val waits = mutableListOf<Long>()

        try {
            runPeriodicAccountRefresh(
                wait = { duration ->
                    waits += duration
                    if (waits.size == 2) throw StopLoop()
                },
            ) {
                refreshes += 1
            }
        } catch (_: StopLoop) {
            // Stops the infinite production loop after two observed intervals.
        }

        assertEquals(2, refreshes)
        assertEquals(
            listOf(ACCOUNT_REFRESH_INTERVAL_MILLIS, ACCOUNT_REFRESH_INTERVAL_MILLIS),
            waits,
        )
    }

    @Test
    fun accountProfileMergePreservesSelectedConnection() {
        val current = session()
        val refreshed = current.withAccountProfile(
            account = current.account.copy(expiresAt = "2026-10-01T00:00:00+08:00"),
            subscription = SubscriptionInfo(
                usedBytes = 22_000,
                quotaBytes = 200_000,
                periodStart = "2026-09-01T00:00:00+08:00",
                periodEnd = "2026-10-01T00:00:00+08:00",
            ),
            access = AccessInfo(true),
        )

        assertSame(current.connection, refreshed.connection)
        assertEquals(current.selectedNodeId, refreshed.selectedNodeId)
        assertSame(current.knownNodeConfigs, refreshed.knownNodeConfigs)
        assertEquals(22_000, refreshed.subscription.usedBytes)
        assertEquals("2026-09-01T00:00:00+08:00", refreshed.subscription.periodStart)
    }

    @Test
    fun ordinaryProfileFailureRetainsLastSnapshot() {
        val current = session()

        assertSame(
            current,
            selectAccountProfileRefresh(current, Result.failure(SocketTimeoutException())),
        )
        assertSame(
            current,
            selectRefreshedSession(
                current,
                Result.failure(SocketTimeoutException()),
                current,
            ),
        )
    }

    @Test
    fun updateRequiredNeverFallsBackToCachedSession() {
        val current = session()
        val failure = controlApiFailure(426, "client_update_required")

        assertTrue(failure is UpdateRequiredException)
        assertThrows(UpdateRequiredException::class.java) {
            selectAccountProfileRefresh(current, Result.failure(failure))
        }
        assertThrows(UpdateRequiredException::class.java) {
            selectRefreshedSession(current, Result.failure(failure), current)
        }
    }

    @Test
    fun refreshRecoversFromStorageFailureButHonorsCancellation() {
        var calls = 0
        val failures = mutableListOf<Exception>()
        assertThrows(kotlinx.coroutines.CancellationException::class.java) {
            runBlocking {
                runPeriodicAccountRefresh(wait = {}, onFailure = { failures += it }) {
                    calls++
                    if (calls == 1) throw java.io.IOException("keystore unavailable")
                    throw kotlinx.coroutines.CancellationException("activity stopped")
                }
            }
        }
        assertEquals(2, calls)
        assertEquals(1, failures.size)
        val current = session()
        val rejected = selectAccountProfileRefresh(current, Result.failure(AuthorizationException()))
        assertEquals("login_required", rejected.access.reason)
        assertEquals(current.connection, rejected.connection)
        assertEquals(current.accountSession, rejected.accountSession)
        val signedInAgain = current.copy(accountSession = AccountSessionInfo("new-token", "later"))
        assertSame(signedInAgain, selectRefreshedSession(current, Result.success(rejected), signedInAgain))
        assertSame(signedInAgain, selectRefreshedSession(current, Result.failure(AuthorizationException()), signedInAgain))
    }

    private fun session() = ClientSession(
        account = AccountInfo("sam", "7702"),
        subscription = SubscriptionInfo(
            10_000,
            200_000,
            "2026-08-01T00:00:00+08:00",
            "2026-09-01T00:00:00+08:00",
        ),
        connection = ConnectionInfo(
            "malaysia.example:17729-17749",
            "local-auth",
            "malaysia.example",
            8,
            "my-prem",
        ),
        accountSession = AccountSessionInfo("token", "later"),
        migration = MigrationInfo(true, false),
        selectedNodeId = "my-prem",
        knownNodeConfigs = mapOf(
            "my-prem" to KnownNodeConfig(8, "malaysia.example:17729-17749", "malaysia.example"),
        ),
    )

    private class StopLoop : RuntimeException()
}
