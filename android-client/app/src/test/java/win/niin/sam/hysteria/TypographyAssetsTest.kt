package win.niin.sam.hysteria

import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.File
import java.security.MessageDigest

class TypographyAssetsTest {
    @Test
    fun releaseUsesPinnedMontserratAssets() {
        assertEquals("0.2.5", BuildConfig.VERSION_NAME)
        assertEquals(11, BuildConfig.VERSION_CODE)
        assertEquals(
            "0f7b311b2f3279e4eef9b2f968bcdbab6e28f4daeb1f049f4f278a902bcd82f7",
            sha256(File("src/main/res/font/montserrat_variable.ttf")),
        )
        assertEquals(
            "8b7141c03fa4f8d44e6345d5d4931709290f0f67875e452e95ac1fd3a027802e",
            sha256(File("src/main/res/raw/montserrat_ofl.txt")),
        )
    }

    private fun sha256(file: File): String =
        MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString("") { "%02x".format(it) }
}
