package io.github.obamna1234.sevby

/** Which SoundCloud search results are really the song (pure, so it can be tested on its own). */
object SoundCloudMatch {

    data class Hit(val url: String, val title: String, val uploader: String)

    fun pick(entries: List<Hit>, song: String): List<Hit> {
        val (artist, title) = SongList.split(song)
        if (artist.isBlank() || title.isBlank()) return emptyList()
        val tw = Matching.words(Matching.cleanTitle(title)).toSet()
        val aw = Matching.words(artist).toSet()
        val variants = listOf("remix", "live", "instrumental", "acoustic", "cover", "edit", "mix", "version", "karaoke")
        val want = variants.filter { it in tw }.toSet()
        return entries.filter { e ->
            if (!Links.hostOk(e.url, listOf("soundcloud.com", ".soundcloud.com"))) return@filter false
            val et = Matching.words(e.title).toSet()
            val withUp = et + Matching.words(e.uploader)
            val titleShare = if (tw.isEmpty()) 0.0 else (tw intersect et).size.toDouble() / tw.size
            val artistShare = if (aw.isEmpty()) 0.0 else (aw intersect withUp).size.toDouble() / aw.size
            val got = variants.filter { it in et }.toSet()
            titleShare >= 0.75 && artistShare >= 0.5 && (got - want).isEmpty()
        }
    }

}
