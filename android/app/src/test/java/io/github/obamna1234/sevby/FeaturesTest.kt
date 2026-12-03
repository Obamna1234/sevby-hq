package io.github.obamna1234.sevby

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FeaturesTest {

    @Test fun linkKinds() {
        assertEquals("spotify", Links.kind("https://open.spotify.com/playlist/37i9dQZF1DX4"))
        assertEquals("spotify", Links.kind("https://open.spotify.com/intl-de/album/abc123"))
        assertEquals("apple", Links.kind("https://music.apple.com/au/playlist/x/pl.u-123"))
        assertEquals("", Links.kind("Kataklysm - Black Sheep\nhttps://open.spotify.com/playlist/x"))
    }

    @Test fun linkSources() {
        assertEquals("YouTube", Links.source("https://www.youtube.com/watch?v=abc"))
        assertEquals("YouTube", Links.source("https://youtu.be/abc"))
        assertEquals("Bandcamp", Links.source("https://artist.bandcamp.com/track/song"))
        assertEquals("SoundCloud", Links.source("https://soundcloud.com/a/b"))
        for (bad in listOf("http://youtube.com/watch?v=a", "https://evil.com/?youtube.com", "https://youtube.com.evil.com/x",
                "https://notbandcamp.com/x", "file:///etc/passwd", "https://soundcloud.com/a b", "-https://youtu.be/x")) {
            assertEquals(bad, "", Links.source(bad))
        }
        assertTrue(Links.hostOk("https://is1-ssl.mzstatic.com/a.jpg", Links.COVER_HOSTS))
        assertFalse(Links.hostOk("http://is1-ssl.mzstatic.com/a.jpg", Links.COVER_HOSTS))
        assertFalse(Links.hostOk("https://mzstatic.com.evil.net/a.jpg", Links.COVER_HOSTS))
    }

    @Test fun failedListText() {
        assertEquals("A - B\nC - D\n", Links.failedText(listOf("A - B", "a - b", "C - D")))
        assertEquals("", Links.failedText(emptyList()))
    }

    private val itunesJson = """{"results":[
        {"wrapperType":"track","kind":"song","trackName":"The Black Sheep (2015 Remaster)","artistName":"Kataklysm",
         "collectionName":"Of Ghosts and Gods","releaseDate":"2015-07-31T07:00:00Z","trackTimeMillis":274000,"trackNumber":2,
         "trackCount":10,"artworkUrl100":"https://is1-ssl.mzstatic.com/a/100x100bb.jpg","previewUrl":"https://audio-ssl.itunes.apple.com/p.m4a",
         "trackId":9,"collectionId":5},
        {"wrapperType":"track","kind":"song","trackName":"The Black Sheep (2015 Remaster)","artistName":"Kataklysm",
         "collectionName":"Of Ghosts and Gods","trackId":9},
        {"wrapperType":"collection","collectionName":"Aeon - Single","artistName":"X","collectionId":1,"trackCount":1,
         "releaseDate":"2020-01-01","artworkUrl100":"https://is1-ssl.mzstatic.com/b/100x100bb.jpg"}
    ]}"""

    @Test fun catalogParsesSongsAndAlbums() {
        val songs = Catalog.parse(itunesJson, "song")
        assertEquals(1, songs.size)
        assertEquals("The Black Sheep", songs[0].title)
        assertEquals("Kataklysm - The Black Sheep", songs[0].line)
        assertTrue(songs[0].cover.endsWith("600x600bb.jpg"))
        assertEquals(274, songs[0].seconds)
        val albums = Catalog.parse(itunesJson, "album")
        assertEquals("Aeon", albums[0].title)
        assertTrue(albums[0].single)
        assertEquals(emptyList<CatItem>(), Catalog.parse("not json", "song"))
    }

    private val lrc = "[00:01.00]First line\n[00:05.00]Second line"

    @Test fun lyricsMatchOnlyTheRightSong() {
        val ok = """[{"trackName":"The Black Sheep","artistName":"Kataklysm","duration":274,"syncedLyrics":"${lrc.replace("\n", "\\n")}","plainLyrics":"x"}]"""
        assertEquals(lrc, Lyrics.choose(ok, "Kataklysm", "The Black Sheep", 274)?.synced)
        assertNull(Lyrics.choose(ok, "Kataklysm", "Other Song", 274))
        assertNull(Lyrics.choose(ok, "Kataklysm", "The Black Sheep", 100))
        assertNull(Lyrics.choose(ok, "Somebody Else", "The Black Sheep", 274))
        val single = """{"trackName":"The Black Sheep","artistName":"Kataklysm","plainLyrics":"plain words"}"""
        assertEquals("plain words", Lyrics.choose(single, "Kataklysm", "The Black Sheep", 0)?.text)
        val instrumental = """{"trackName":"The Black Sheep","artistName":"Kataklysm","instrumental":true,"plainLyrics":"x"}"""
        assertNull(Lyrics.choose(instrumental, "Kataklysm", "The Black Sheep", 0))
    }

    @Test fun soundCloudOnlyTakesTheRealSong() {
        val hits = listOf(
            SoundCloudMatch.Hit("https://soundcloud.com/kataklysm/the-black-sheep", "The Black Sheep", "Kataklysm"),
            SoundCloudMatch.Hit("https://soundcloud.com/dj/x", "The Black Sheep (DJ Remix)", "Kataklysm fan"),
            SoundCloudMatch.Hit("https://soundcloud.com/other/y", "Black Sheep", "Someone"),
            SoundCloudMatch.Hit("https://evil.com/kataklysm", "The Black Sheep", "Kataklysm"),
        )
        val got = SoundCloudMatch.pick(hits, "Kataklysm - The Black Sheep")
        assertEquals(listOf("https://soundcloud.com/kataklysm/the-black-sheep"), got.map { it.url })
        assertEquals(emptyList<SoundCloudMatch.Hit>(), SoundCloudMatch.pick(hits, "The Black Sheep"))
    }

    @Test fun savedItemsRoundTrip() {
        val h = listOf(HistoryItem("A - B", "YouTube", "https://is1-ssl.mzstatic.com/x.jpg", "Music", 5L))
        assertEquals(h, HistoryItem.listFromJson(HistoryItem.listToJson(h)))
        val p = listOf(SavedPlaylist("https://music.apple.com/x", "apple", "Chill", 7L),
            SavedPlaylist("javascript:alert(1)", "apple", "Bad", 1L))
        assertEquals(p.take(1), SavedPlaylist.listFromJson(SavedPlaylist.listToJson(p)))
    }
}
