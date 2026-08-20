package win.niin.sam.hysteria

import org.junit.Assert.assertEquals
import org.junit.Test

class ConnectionUiStateTest {
    @Test
    fun connectionValuesFollowState() {
        assertEquals("已连接", ConnectionUiState(TunnelStatus.CONNECTED).statusText)
        assertEquals("断开", ConnectionUiState(TunnelStatus.CONNECTED).action)
        assertEquals("未连接", ConnectionUiState(TunnelStatus.STOPPED).statusText)
        assertEquals("连接", ConnectionUiState(TunnelStatus.STOPPED).action)
    }
}
