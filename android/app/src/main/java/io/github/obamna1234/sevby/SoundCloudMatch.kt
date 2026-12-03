package io.github.obamna1234.sevby

import org.json.JSONObject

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

/** Reading a SoundCloud playlist (/sets/ link) from yt-dlp's -j output. */
object SoundCloudSet {
    /** 'Artist - Title' for one track of a playlist (the uploader's own artist/title fields when filled in). */
    fun line(e: JSONObject): String {
        val artist = e.optString("artist").trim()
        val track = e.optString("track").trim()
        val title = e.optString("title").trim()
        val uploader = e.optString("uploader").trim()
        val s = when {
            " - " in title -> title                       // most uploads are already named "Artist - Title"
            artist.isNotEmpty() && track.isNotEmpty() -> if (" - " in track) track else "$artist - $track"
            title.isNotEmpty() -> if (uploader.isNotEmpty()) "$uploader - $title" else title
            else -> return ""
        }
        return s.replace(Regex("[\\u0000-\\u001f\\u007f]"), " ").trim().take(300)
    }

    /** Lines from yt-dlp's -j output (one JSON object per track), without repeats. */
    fun lines(out: String): Pair<String, List<String>> {
        var name = ""
        val seen = HashSet<String>()
        val songs = ArrayList<String>()
        out.lineSequence().filter { it.startsWith("{") }.forEach { l ->
            val e = runCatching { JSONObject(l) }.getOrNull() ?: return@forEach
            if (name.isEmpty()) name = e.optString("playlist_title").ifEmpty { e.optString("playlist") }
            val s = line(e)
            if (s.isNotEmpty() && seen.add(s.lowercase())) songs.add(s)
        }
        return name to songs
    }

}
