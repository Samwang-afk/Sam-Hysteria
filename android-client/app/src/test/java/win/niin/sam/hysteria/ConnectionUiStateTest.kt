package win.niin.sam.hysteria

import org.junit.Assert.assertEquals
import org.junit.Test

class ConnectionUiStateTest {
    @Test
    fun connectionValuesFollowState() {
        assertEquals("已连接", ConnectionUiState(true).status)
        assertEquals("42", ConnectionUiState(true).latency)
        assertEquals("未连接", ConnectionUiState(false).status)
        assertEquals("—", ConnectionUiState(false).latency)
    }
}
