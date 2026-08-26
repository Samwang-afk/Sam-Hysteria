package win.niin.sam.hysteria

import junit.framework.TestCase
import org.json.JSONObject
import java.io.IOException

class SessionMigrationTest : TestCase() {
    fun testLegacySessionFixtureRemainsCompatible() {
        val legacy = ClientSession.fromJson(
            """{"account":{"name":"sam","tag":"9178"},"subscription":{"used_bytes":1,"quota_bytes":200,"period_start":"a","period_end":"b"},"connection":{"server":"old.example:17729-17749","auth":"legacy-auth","sni":"old.example","config_version":2}}""",
        )
        assertEquals("legacy-auth", legacy.connection.auth)
        assertNull(legacy.accountSession)
        assertEquals("legacy-auth", ClientSession.fromJson(legacy.toJson()).connection.auth)
    }

    fun testV2ProfileMergesCredentialAndOnlyNewerNode() {
        val legacy = ClientSession(
            AccountInfo("sam", "9178"),
            SubscriptionInfo(0, 200, "a", "b"),
            ConnectionInfo("old.example:17729-17749", "legacy-auth", "old.example", 2),
        )
        val firstCentral = legacy.withV2Profile(profile(1, "central.example"))
        val upgraded = firstCentral.withV2Profile(profile(3, "new.example"))
        val stale = upgraded.withV2Profile(profile(2, "stale.example"))
        val newer = legacy.withV2Profile(profile(3, "new.example"))

        assertEquals("central.example:17729-17749", firstCentral.connection.server)
        assertEquals("new.example:17729-17749", stale.connection.server)
        assertEquals("new.example:17729-17749", newer.connection.server)
        assertEquals("legacy-auth", newer.connection.auth)
        assertEquals("opaque-session", newer.accountSession?.token)
    }

    fun testNewDevicesUseIndependentCredentials() {
        val first = newPendingDevice()
        val second = newPendingDevice()
        assertTrue(first.id != second.id)
        assertTrue(first.auth != second.auth)
        assertEquals(43, first.auth.length)
    }

    fun testSelectedNodeIsBackwardCompatibleAndRoundTripsWithSession() {
        val old = ClientSession.fromJson(
            """{"account":{"name":"sam","tag":"9178"},"subscription":{"used_bytes":0,"quota_bytes":200,"period_start":"a","period_end":"b"},"connection":{"server":"node.example:17729-17749","auth":"auth","sni":"node.example","config_version":1,"node_id":"my-prem"}}""",
        )
        assertNull(old.selectedNodeId)

        val selected = selectExplicitConnection(old, old.connection)
        val restored = ClientSession.fromJson(selected.toJson())
        assertEquals("my-prem", restored.selectedNodeId)
        assertEquals(1, restored.knownNodeConfigs["my-prem"]?.configVersion)
    }

    fun testV2ProfileInitializesButDoesNotReplaceSelectedNode() {
        val legacy = ClientSession(
            AccountInfo("sam", "9178"),
            SubscriptionInfo(0, 200, "a", "b"),
            ConnectionInfo("malaysia.example:17729-17749", "auth", "malaysia.example", 10, "my-prem"),
        )
        val first = legacy.withV2Profile(profile(2, "malaysia.example", "my-prem"))
        assertEquals("my-prem", first.selectedNodeId)
        assertEquals(2, first.connection.configVersion)

        val selectedMalaysia = legacy.copy(
            accountSession = AccountSessionInfo("token", "later"),
            selectedNodeId = "my-prem",
        )
        val defaultHongKong = selectedMalaysia.withV2Profile(
            profile(20, "hongkong.example", "hk-prem"),
        )
        assertEquals("my-prem", defaultHongKong.connection.nodeId)
        assertEquals("my-prem", defaultHongKong.selectedNodeId)
    }

    fun testNodeConfigMustMatchRequestedNodeAndKeepsLocalAuth() {
        val response = JSONObject(
            """{"connection":{"node_id":"hk-prem","server":"hk.example:17729-17749","tls":{"sni":"hk.example"},"config_version":2}}""",
        )
        assertEquals("local-auth", parseNodeConfig(response, "hk-prem", "local-auth").auth)
        try {
            parseNodeConfig(response, "jp-prem", "local-auth")
            fail("mismatched node must fail")
        } catch (_: IOException) {
            // Expected.
        }
    }

    fun testEndpointSupportsIpv6AndDirectBootstrapDns() {
        val config = JSONObject(
            SingBoxConfig.build(
                ConnectionInfo("[2001:db8::1]:17729-17749", "auth", "node.example", 3),
            ),
        )
        val outbound = config.getJSONArray("outbounds").getJSONObject(0)
        assertEquals("2001:db8::1", outbound.getString("server"))
        assertEquals("17729:17749", outbound.getJSONArray("server_ports").getString(0))
        assertEquals("local", outbound.getString("domain_resolver"))
    }

    private fun profile(version: Int, host: String, nodeId: String = "node") = JSONObject(
        """{"account":{"name":"sam","tag":"9178","display_name":"sam #9178","expires_at":null},"subscription":{"used_bytes":1,"quota_bytes":200,"period_start":"a","period_end":"b"},"access":{"allowed":true,"reason":null},"device":{"id":"device","platform":"android"},"connection":{"node_id":"$nodeId","server":"$host:17729-17749","tls":{"sni":"$host"},"config_version":$version},"session":{"token":"opaque-session","expires_at":"later"},"migration":{"claimed":false,"can_auto_claim":true}}""",
    )
}
