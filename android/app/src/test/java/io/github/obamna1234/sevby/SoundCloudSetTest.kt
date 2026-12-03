package io.github.obamna1234.sevby

import org.junit.Assert.assertEquals
import org.junit.Test

class SoundCloudSetTest {
    @Test fun recognisesSetLinks() {
        assertEquals("soundcloud", Links.kind("https://soundcloud.com/lustre/sets/blossom"))
        assertEquals("soundcloud", Links.kind("https://m.soundcloud.com/a-b/sets/my_list/s-AbC12?si=x"))
        assertEquals("soundcloud", Links.kind("http://soundcloud.com/lustre/sets/blossom"))
        assertEquals("", Links.kind("https://soundcloud.com/lustre/blossom"))
        assertEquals("", Links.kind("https://soundcloud.com.evil.io/a/sets/b"))
    }

    @Test fun linesFromYtDlpOutput() {
        val out = """
            {"playlist_title": "Night Drive", "artist": "Lustre", "track": "Blossom", "title": "x"}
            {"title": "Perturbator - Future Club", "uploader": "label"}
            {"title": "Locke", "uploader": "PYLOT"}
            {"artist": "Knightbots", "track": "Knightbots - The Hound", "title": "Knightbots - The Hound"}
            {"title": "Perturbator - Future Club", "uploader": "someone"}
            WARNING: something
            {"title": ""}
        """.trimIndent()
        val (name, songs) = SoundCloudSet.lines(out)
        assertEquals("Night Drive", name)
        assertEquals(listOf("Lustre - Blossom", "Perturbator - Future Club", "PYLOT - Locke", "Knightbots - The Hound"), songs)
    }
}
