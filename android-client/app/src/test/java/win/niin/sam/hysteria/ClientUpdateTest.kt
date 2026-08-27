package win.niin.sam.hysteria

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ClientUpdateTest {
    @Test
    fun parsesOptionalOfficialAndroidRelease() {
        val notice = parseAndroidReleaseManifest(manifest(), "0.2.5", 11)

        requireNotNull(notice)
        assertEquals("0.2.6", notice.version)
        assertEquals("Android fixes", notice.notes)
        assertEquals("https://download.samutcheck.pro/files/Sam-Hysteria-0.2.6-arm64.apk", notice.downloadUrl)
        assertFalse(notice.mandatory)
    }

    @Test
    fun minimumSupportedVersionMakesNoticeMandatory() {
        val notice = parseAndroidReleaseManifest(
            manifest(minimumSupported = "0.2.6"),
            "0.2.5",
            11,
        )

        assertTrue(requireNotNull(notice).mandatory)
    }

    @Test
    fun currentOrOlderReleaseDoesNotPrompt() {
        assertNull(parseAndroidReleaseManifest(manifest(), "0.2.6", 12))
        assertNull(
            parseAndroidReleaseManifest(
                manifest(version = "0.2.5", versionCode = 11),
                "0.2.6",
                12,
            ),
        )
    }

    @Test
    fun rejectsUnknownFieldsAndUnofficialDownloads() {
        assertNull(
            parseAndroidReleaseManifest(
                manifest(extraAndroidField = ",\"unexpected\":true"),
                "0.2.3",
                9,
            ),
        )
        assertNull(
            parseAndroidReleaseManifest(
                manifest(url = "https://example.com/Sam-Hysteria.apk"),
                "0.2.3",
                9,
            ),
        )
        assertNull(
            parseAndroidReleaseManifest(
                manifest(url = "https://download.samutcheck.pro/files/Sam-Hysteria.apk?next=1"),
                "0.2.3",
                9,
            ),
        )
        assertNull(
            parseAndroidReleaseManifest(
                manifest().replaceFirst(
                    "\"windows-x64\": {",
                    "\"other\": {",
                ),
                "0.2.3",
                9,
            ),
        )
        assertNull(
            parseAndroidReleaseManifest(
                manifest().replace("\"notes\": \"Android fixes\"", "\"notes\": \"   \""),
                "0.2.3",
                9,
            ),
        )
    }

    @Test
    fun updateChecksRunAtMostOncePerDay() {
        val now = 1_000_000_000L
        assertTrue(updateCheckDue(0L, now))
        assertFalse(updateCheckDue(now, now + UPDATE_CHECK_INTERVAL_MILLIS - 1))
        assertTrue(updateCheckDue(now, now + UPDATE_CHECK_INTERVAL_MILLIS))
        assertTrue(updateCheckDue(now + 1, now))
    }

    private fun manifest(
        version: String = "0.2.6",
        versionCode: Int = 12,
        minimumSupported: String = "0.2.0",
        url: String = "https://download.samutcheck.pro/files/Sam-Hysteria-0.2.6-arm64.apk",
        extraAndroidField: String = "",
    ) = """
        {
          "schemaVersion": 1,
          "publishedAt": "2026-08-27T00:00:00Z",
          "platforms": {
            "windows-x64": {
              "version": "0.2.4",
              "minimumSupported": "0.2.0",
              "mandatory": false,
              "url": "https://download.samutcheck.pro/files/Sam-Hysteria2-Windows-0.2.4-x64-setup.exe",
              "sha256": "${"a".repeat(64)}",
              "notes": "Windows fixes"
            },
            "android-arm64": {
              "version": "$version",
              "versionCode": $versionCode,
              "minimumSupported": "$minimumSupported",
              "mandatory": false,
              "url": "$url",
              "sha256": "${"b".repeat(64)}",
              "notes": "Android fixes"$extraAndroidField
            }
          }
        }
    """.trimIndent()
}
