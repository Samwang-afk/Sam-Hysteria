package win.niin.sam.hysteria

import android.graphics.Typeface
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertNotNull
import org.junit.Test
import java.io.File

class TypographyCompatibilityTest {
    @Test
    fun testMontserratLoadsOnDevice() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val fontFile = File(context.cacheDir, "montserrat-test.ttf")
        try {
            context.resources.openRawResource(R.font.montserrat_variable).use { input ->
                fontFile.outputStream().use(input::copyTo)
            }
            assertNotNull(Typeface.createFromFile(fontFile))
        } finally {
            fontFile.delete()
        }
    }
}
