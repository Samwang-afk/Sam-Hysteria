package win.niin.sam.hysteria

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test
import java.net.SocketTimeoutException

class ConnectionUiStateTest {
    @Test
    fun connectionValuesFollowState() {
        assertEquals("已连接", ConnectionUiState(TunnelStatus.CONNECTED).statusText)
        assertEquals("断开", ConnectionUiState(TunnelStatus.CONNECTED).action)
        assertEquals("未连接", ConnectionUiState(TunnelStatus.STOPPED).statusText)
        assertEquals("连接", ConnectionUiState(TunnelStatus.STOPPED).action)
    }

    @Test
    fun failedUpgradeNeverReplacesLegacyCredential() {
        val legacy = session("legacy-auth", 2)
        val candidate = session("legacy-auth", 3)
        val latest = legacy.copy(access = AccessInfo(false, "disabled"))

        assertSame(
            legacy,
            selectRefreshedSession(legacy, Result.failure(AuthorizationException()), null),
        )
        assertSame(
            legacy,
            selectRefreshedSession(legacy, Result.failure(SocketTimeoutException()), legacy),
        )
        assertSame(
            legacy,
            selectRefreshedSession(legacy, Result.failure(Exception("disk full")), legacy),
        )
        assertEquals(
            "legacy-auth",
            selectRefreshedSession(legacy, Result.success(candidate), candidate).connection.auth,
        )
        assertSame(
            latest,
            selectRefreshedSession(legacy, Result.failure(SocketTimeoutException()), latest),
        )
        assertSame(
            latest,
            selectRefreshedSession(legacy, Result.success(candidate), latest),
        )
        val denied = candidate.copy(access = AccessInfo(false, "disabled"))
        assertSame(
            denied,
            selectRefreshedSession(legacy, Result.success(denied), legacy),
        )
    }

    @Test
    fun v2StorageRejectsOnlyV2Downgrades() {
        val legacy = session("legacy-auth", 2)
        val centralV1 = session("legacy-auth", 1).copy(
            accountSession = AccountSessionInfo("token", "later"),
        )
        val centralV3 = session("legacy-auth", 3).copy(
            accountSession = AccountSessionInfo("token", "later"),
        )

        assertEquals(false, keepStoredSession(legacy, centralV1))
        assertEquals(true, keepStoredSession(centralV3, centralV1))
        assertEquals(
            true,
            keepStoredSession(
                centralV3,
                centralV3.copy(connection = centralV3.connection.copy(server = "conflict.example:17744")),
            ),
        )
        assertEquals(true, hasNewConnection(legacy, centralV1))
        assertEquals(false, hasNewConnection(centralV3, centralV1))
    }

    @Test
    fun expiredUnclaimedSessionCanUpgradeAgain() {
        val session = session("legacy-auth", 3).copy(
            accountSession = AccountSessionInfo("expired", "past"),
            migration = MigrationInfo(false, true),
        )
        assertEquals(true, shouldRetryUpgrade(session))
        assertEquals(false, shouldRetryUpgrade(session.copy(migration = MigrationInfo(true, false))))
    }

    @Test
    fun migrationCredentialsFollowAccountState() {
        val code = "migration_code_1234"
        val unclaimed = MigrationInfo(false, false)
        val claimed = MigrationInfo(true, false)
        assertEquals(false, validAccountAccessCredentials("", code, unclaimed))
        assertEquals(true, validAccountAccessCredentials("password", code, unclaimed))
        assertEquals(true, validAccountAccessCredentials("", code, claimed))
        assertEquals(false, validAccountAccessCredentials("password", code, claimed))
    }

    @Test
    fun deniedProfileCannotStartTheTunnel() {
        assertEquals(
            "账号已到期",
            sessionAccessError(session("auth", 1).copy(access = AccessInfo(false, "expired"))),
        )
        assertEquals(
            "本月流量已用完",
            sessionAccessError(
                session("auth", 1).copy(subscription = SubscriptionInfo(200, 200, "", "")),
            ),
        )
        assertEquals(null, sessionAccessError(session("auth", 1)))
    }

    private fun session(auth: String, version: Int) = ClientSession(
        AccountInfo("sam", "9178"),
        SubscriptionInfo(0, 200L * 1024 * 1024 * 1024, "", ""),
        ConnectionInfo("node.example:17729-17749", auth, "node.example", version),
    )
}
