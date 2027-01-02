package io.github.obamna1234.sevby

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream
import java.net.URL

/** Harmless local fixtures that must stay refused (no network: only literal addresses are used). */
class HostileFilesTest {

    private fun bytes(vararg v: Int) = ByteArray(v.size) { v[it].toByte() }

    @Test fun programNamedAsAudioIsNotAudio() {
        val f = File.createTempFile("song", ".mp3").apply { writeBytes("MZ".toByteArray() + ByteArray(200)); deleteOnExit() }
        assertFalse(Net.looksLikeAudio(Net.head(f)))
        assertFalse(Net.looksLikeAudio("<!DOCTYPE html>".toByteArray()))
        assertFalse(Net.looksLikeAudio(bytes(0x50, 0x4B, 3, 4, 0, 0)))
        assertTrue(Net.looksLikeAudio("ID3".toByteArray() + ByteArray(13)))
        assertTrue(Net.looksLikeAudio(bytes(0xFF, 0xFB, 0x90, 0x00)))
    }

    @Test fun picturesAreJudgedByContent() {
        assertTrue(Net.looksLikeImage(bytes(0xFF, 0xD8, 0xFF, 0xE0)))
        assertFalse(Net.looksLikeImage("<svg onload=x></svg>".toByteArray()))
    }

    @Test fun localAndPrivateAddressesAreRefused() {
        for (u in listOf("https://127.0.0.1/x", "https://10.0.0.5/x", "https://192.168.1.1/x", "https://169.254.169.254/x",
                "https://100.64.0.1/x", "https://[::1]/x", "https://[fd00::1]/x", "https://localhost/x",
                "http://93.184.216.34/x", "file:///etc/hosts", "ftp://93.184.216.34/x", "https://a@93.184.216.34/x"))
            assertThrows(u, Exception::class.java) { Net.check(u) }
        Net.check("https://93.184.216.34/x")
    }

    @Test fun redirectsAreCheckedAgain() {
        val from = URL("https://93.184.216.34/start")
        assertThrows(Net.Blocked::class.java) { Net.redirectTarget(from, "https://127.0.0.1/x", null) }
        assertThrows(Net.Blocked::class.java) { Net.redirectTarget(from, "http://93.184.216.34/x", null) }
        assertThrows(Net.Blocked::class.java) { Net.redirectTarget(from, "/x", Net.GITHUB_HOSTS) }
        assertEquals("https://93.184.216.34/next", Net.redirectTarget(from, "/next", null))
    }

    @Test fun endlessAndOversizedStreamsStop() {
        val endless = object : InputStream() {
            override fun read() = 0
            override fun read(b: ByteArray, off: Int, len: Int) = len
        }
        val out = ByteArrayOutputStream()
        assertThrows(Net.Blocked::class.java) { Net.copyCapped(endless, out, 1_000_000) }
        assertTrue(out.size() <= 1_000_000)
        assertThrows(Net.Blocked::class.java) { Net.bytes(ByteArrayInputStream(ByteArray(Net.IMAGE_MAX + 1)), Net.IMAGE_MAX) }
    }

    @Test fun lookalikeHostsAreRefused() {
        assertFalse(Net.hostAllowed("github.com.evil.example", Net.GITHUB_HOSTS))
        assertFalse(Net.hostAllowed("evilgithub.com", Net.GITHUB_HOSTS))
        assertTrue(Net.hostAllowed("objects.githubusercontent.com", Net.GITHUB_HOSTS))
    }
}
