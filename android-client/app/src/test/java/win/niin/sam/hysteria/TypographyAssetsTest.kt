package win.niin.sam.hysteria

import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.File
import java.security.MessageDigest

class TypographyAssetsTest {
    @Test
    fun releaseUsesPinnedManropeAssets() {
        assertEquals("0.2.10", BuildConfig.VERSION_NAME)
        assertEquals(16, BuildConfig.VERSION_CODE)
        assertEquals(
            "d0639be45d0af36e798172419d7bd173c4bd4f29e2b76cbb69db1d11bf8b0a40",
            sha256(File("src/main/res/font/manrope_variable.ttf")),
        )
        assertEquals(
            "b78aa72a4dbc68098e2219c08d274e4030332c503dca39a83afe320581fdf995",
            sha256(File("src/main/res/raw/manrope_ofl.txt")),
        )
    }

    private fun sha256(file: File): String =
        MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString("") { "%02x".format(it) }
}
