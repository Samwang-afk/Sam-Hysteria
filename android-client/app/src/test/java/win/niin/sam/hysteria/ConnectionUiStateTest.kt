package win.niin.sam.hysteria

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.net.SocketTimeoutException

class ConnectionUiStateTest {
    @Test
    fun coreRecoveryOnlyRunsForUnexpectedConnectedStop() {
        assertTrue(shouldRecoverCore(stopping = false, connected = true))
        assertFalse(shouldRecoverCore(stopping = true, connected = true))
        assertFalse(shouldRecoverCore(stopping = false, connected = false))
    }

    @Test
    fun connectionValuesFollowState() {
        assertEquals("已连接", ConnectionUiState(TunnelStatus.CONNECTED).statusText)
        assertEquals("断开", ConnectionUiState(TunnelStatus.CONNECTED).action)
        assertEquals("未连接", ConnectionUiState(TunnelStatus.STOPPED).statusText)
        assertEquals("连接", ConnectionUiState(TunnelStatus.STOPPED).action)
    }

    @Test
    fun failedUpgradeNeverReplacesLegacyCredential() {
        val legacy = session("legacy-auth", 2).copy(accountSession = null, migration = null)
        val candidate = session("legacy-auth", 3)
        val latest = legacy.copy(access = AccessInfo(false, "disabled"))

        val rejected = selectRefreshedSession(legacy, Result.failure(AuthorizationException()), null)
        assertEquals("legacy-auth", rejected.connection.auth)
        assertEquals("login_required", rejected.access.reason)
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
        val legacy = session("legacy-auth", 2).copy(accountSession = null, migration = null)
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
    fun legacyAndUnclaimedCredentialsCannotAuthorizeConnections() {
        val legacy = session("legacy-auth", 3).copy(accountSession = null, migration = null)
        assertTrue(accountLoginRequired(legacy))
        assertThrows(AuthorizationException::class.java) { requireAccountToken(legacy) }
        val unclaimed = legacy.copy(accountSession = AccountSessionInfo("token", "later"), migration = MigrationInfo(false, true))
        assertTrue(accountLoginRequired(unclaimed))
        assertThrows(AuthorizationException::class.java) { requireAccountToken(unclaimed) }
        assertEquals("legacy-auth", legacy.connection.auth)
        assertFalse(accountLoginRequired(session("auth", 3)))
    }

    @Test
    fun staleNativeStopCallbackCannotRecoverNewCore() {
        assertFalse(shouldRecoverCore(false, true, 1, 2))
        assertFalse(shouldRecoverCore(true, true, 2, 2))
        assertTrue(shouldRecoverCore(false, true, 2, 2))
    }

    @Test
    fun deniedProfileCannotStartTheTunnel() {
        val denied = session("auth", 1, "my-prem").copy(
            access = AccessInfo(false, "expired"),
            selectedNodeId = "my-prem",
        )
        assertEquals(
            "未挂载有效套餐，请前往 United Portal",
            sessionAccessError(denied),
        )
        assertEquals(
            "当前套餐流量已用完",
            sessionAccessError(
                session("auth", 1).copy(subscription = SubscriptionInfo(200, 200, "", "")),
            ),
        )
        assertEquals(null, sessionAccessError(session("auth", 1)))
        assertEquals(null, selectedNodeConfigId(denied))
        assertEquals(
            "my-prem",
            selectedNodeConfigId(denied.copy(access = AccessInfo(true))),
        )
        assertEquals("未挂载有效套餐，请前往 United Portal", accountAccessNotice(denied, false))
        assertEquals(null, accountAccessNotice(denied.copy(access = AccessInfo(true)), false))
        assertEquals(UPDATE_REQUIRED_MESSAGE, accountAccessNotice(denied.copy(access = AccessInfo(true)), true))
    }

    @Test
    fun explicitCrossNodeSelectionAllowsLowerVersion() {
        val malaysia = session("auth", 10, "my-prem").copy(selectedNodeId = "my-prem")
        val hongKong = ConnectionInfo(
            "hongkong.example:17729-17749",
            "server-must-not-win",
            "hongkong.example",
            2,
            "hk-prem",
        )
        val selected = selectExplicitConnection(malaysia, hongKong)

        assertEquals("hk-prem", selected.connection.nodeId)
        assertEquals(2, selected.connection.configVersion)
        assertEquals("auth", selected.connection.auth)
        assertEquals("hk-prem", selected.selectedNodeId)
    }

    @Test
    fun nodeVersionHistoryRejectsStaleConfigAfterLeavingNode() {
        val malaysia = session("auth", 10, "my-prem").copy(selectedNodeId = "my-prem")
        val hongKong = selectExplicitConnection(
            malaysia,
            ConnectionInfo("hk.example:17729-17749", "ignored", "hk.example", 2, "hk-prem"),
        )
        assertEquals("hk-prem", hongKong.connection.nodeId)
        assertThrows(IOException::class.java) {
            selectExplicitConnection(
                hongKong,
                ConnectionInfo("my.example:17729-17749", "ignored", "my.example", 9, "my-prem"),
            )
        }
    }

    @Test
    fun explicitSameNodeRejectsStaleAndConflictingConfig() {
        val current = session("auth", 10, "my-prem").copy(selectedNodeId = "my-prem")
        assertThrows(IOException::class.java) {
            selectExplicitConnection(current, current.connection.copy(configVersion = 9))
        }
        assertThrows(IOException::class.java) {
            selectExplicitConnection(
                current,
                current.connection.copy(server = "conflict.example:17729-17749"),
            )
        }
    }

    @Test
    fun onlySelectableAndAvailableNodesAreClickable() {
        fun node(selectable: Boolean, available: Boolean) = NodeInfo(
            "hk-prem",
            "Kowloon,HongKong",
            "HKB 香港宽频",
            "blue",
            10,
            false,
            selectable,
            available,
            "ok",
            null,
        )
        assertTrue(node(true, true).canSelect)
        assertFalse(node(false, true).canSelect)
        assertFalse(node(true, false).canSelect)
    }

    @Test
    fun nodePresentationUsesRealAvailabilityAndPremiumMetadata() {
        val premium = NodeInfo(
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
        )
        val closed = premium.copy(selectable = false, available = false, unavailableReason = "closed")

        assertEquals("可用", nodeAvailabilityLabel(premium))
        assertEquals("未开放", nodeAvailabilityLabel(closed))
        assertTrue(showsPremiumLineNote(premium))
        assertTrue(showsPremiumLineNote(premium.copy(usageMultiplierTenths = 10)))
        assertFalse(showsPremiumLineNote(premium.copy(accentToken = "blue")))
        assertTrue(isPremiumLine("my-prem", listOf(premium)))
        assertTrue(isPremiumLine("my-prem", listOf(premium.copy(usageMultiplierTenths = 10))))
        assertTrue(isPremiumLine("my-prem", emptyList()))
        assertFalse(isPremiumLine("hk-prem", emptyList()))
    }

    @Test
    fun switchTransactionRunsInCommitOrder() {
        val events = mutableListOf<String>()
        val result = runSwitchTransaction(
            fetchTarget = { events += "fetch-target"; "target" },
            checkTarget = { events += "check-target" },
            stopOld = { events += "stop-old" },
            startTarget = { events += "start-target" },
            commitTarget = { events += "commit-target" },
            closeTarget = { events += "close-target" },
            restartOld = { events += "restart-old" },
        )
        assertEquals(
            listOf("fetch-target", "check-target", "stop-old", "start-target", "commit-target"),
            events,
        )
        assertEquals(ActiveCore.TARGET, result.activeCore)
    }

    @Test
    fun failedTargetOrCommitRestartsOnlyOldCore() {
        fun run(failCommit: Boolean): Pair<SwitchTransactionResult, List<String>> {
            val events = mutableListOf<String>()
            val result = runSwitchTransaction(
                fetchTarget = { events += "fetch-target"; "target" },
                checkTarget = { events += "check-target" },
                stopOld = { events += "stop-old" },
                startTarget = {
                    events += "start-target"
                    if (!failCommit) throw IOException("target failed")
                },
                commitTarget = {
                    events += "commit-target"
                    if (failCommit) throw IOException("commit failed")
                },
                closeTarget = { events += "close-target" },
                restartOld = { events += "restart-old" },
            )
            return result to events
        }

        val startFailure = run(false)
        assertEquals(ActiveCore.OLD, startFailure.first.activeCore)
        assertEquals(1, startFailure.second.count { it == "restart-old" })
        assertFalse(startFailure.second.contains("commit-target"))

        val commitFailure = run(true)
        assertEquals(ActiveCore.OLD, commitFailure.first.activeCore)
        assertEquals(1, commitFailure.second.count { it == "restart-old" })
        assertEquals(1, commitFailure.second.count { it == "start-target" })
    }

    @Test
    fun doubleFailureStopsWithoutTryingAThirdNode() {
        val events = mutableListOf<String>()
        val result = runSwitchTransaction(
            fetchTarget = { events += "fetch-target"; "target" },
            checkTarget = { events += "check-target" },
            stopOld = { events += "stop-old" },
            startTarget = { events += "start-target"; throw IOException("target failed") },
            commitTarget = { events += "commit-target" },
            closeTarget = { events += "close-target" },
            restartOld = { events += "restart-old"; throw IOException("old failed") },
        )
        assertEquals(ActiveCore.NONE, result.activeCore)
        assertEquals(1, events.count { it == "start-target" })
        assertEquals(1, events.count { it == "restart-old" })
        assertFalse(events.contains("third-node"))
    }

    private fun session(auth: String, version: Int, nodeId: String = "my-prem") = ClientSession(
        AccountInfo("sam", "9178"),
        SubscriptionInfo(0, 200L * 1024 * 1024 * 1024, "", ""),
        ConnectionInfo("node.example:17729-17749", auth, "node.example", version, nodeId),
        accountSession = AccountSessionInfo("token", "later"),
        migration = MigrationInfo(true, false),
    )

}
