package win.niin.sam.hysteria

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class UiPresentationTest {
    @Test
    fun quotaBarStaysBoundedForEmptyAndExceededPlans() {
        assertEquals(0f, quotaProgress(0, 0), 0f)
        assertEquals(0f, quotaProgress(-10, 100), 0f)
        assertEquals(0.5f, quotaProgress(50, 100), 0f)
        assertEquals(1f, quotaProgress(110, 100), 0f)
        assertEquals(1f, quotaProgress(10, 0), 0f)
        assertEquals(1f, quotaProgress(Long.MAX_VALUE, 1), 0f)
    }

    @Test
    fun textHasReadableContrastInBothThemes() {
        for (dark in listOf(false, true)) {
            val theme = samColorScheme(dark)
            for ((text, background) in listOf(
                theme.onBackground to theme.background,
                theme.onSurface to theme.surface,
                theme.onSurfaceVariant to theme.surface,
                theme.onSurface to theme.primaryContainer,
                theme.onSurfaceVariant to theme.primaryContainer,
                theme.primary to theme.surface,
                theme.primary to theme.primaryContainer,
                theme.onPrimary to theme.primary,
            )) {
                assertTrue("Unreadable text in dark=$dark", contrast(text, background) >= 4.5f)
            }
        }
    }

    private fun contrast(a: Color, b: Color): Float {
        val lighter = maxOf(a.luminance(), b.luminance())
        val darker = minOf(a.luminance(), b.luminance())
        return (lighter + 0.05f) / (darker + 0.05f)
    }
}
