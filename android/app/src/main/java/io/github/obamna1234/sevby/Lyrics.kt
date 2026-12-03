package io.github.obamna1234.sevby

import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/** Lyrics from LRCLIB (free, no account). Same matching rules as the desktop app (fetch_lyrics). */
object Lyrics {

    data class Found(val synced: String, val plain: String) {
        val text: String get() = synced.ifEmpty { plain }
    }

    private fun get(url: String): String? = runCatching {
        val con = (URL(url).openConnection() as HttpURLConnection).apply {
            connectTimeout = 10_000
            readTimeout = 15_000
            setRequestProperty("User-Agent", "SEVBY (https://github.com/Obamna1234/sevby)")
        }
        try {
            if (con.responseCode != 200) null else con.inputStream.bufferedReader().use { it.readText() }
        } finally {
            con.disconnect()
        }
    }.getOrNull()

    /** Pick the right entry from LRCLIB's answer (a single object or a list). */
    fun choose(json: String, artist: String, title: String, seconds: Int): Found? {
        val rows = runCatching { JSONArray(json) }.getOrNull()
            ?: runCatching { JSONArray().put(JSONObject(json)) }.getOrNull() ?: return null
        val want = artist.split(Regex("""\s*(?:,|&|\bfeat\.?|\bft\.?|\bx\b|\band\b)\s*""", RegexOption.IGNORE_CASE))
            .map { Matching.norm(it) }.filter { it.isNotEmpty() }
        for (i in 0 until rows.length()) {
            val r = rows.optJSONObject(i) ?: continue
            if (r.optBoolean("instrumental")) continue
            if (Matching.titleMatch(r.optString("trackName"), title) == 0) continue
            val ra = Matching.norm(r.optString("artistName"))
            if (ra.isEmpty() || want.none { it in ra || ra in it }) continue
            val d = r.optDouble("duration", 0.0)
            if (seconds > 0 && d > 0 && kotlin.math.abs(d - seconds) > 8) continue
            val synced = r.optString("syncedLyrics").takeIf { it != "null" }.orEmpty().take(200_000)
            val plain = r.optString("plainLyrics").takeIf { it != "null" }.orEmpty().take(200_000)
            if (synced.isNotEmpty() || plain.isNotEmpty()) return Found(synced, plain)
        }
        return null
    }

    fun fetch(artist: String, title: String, album: String, seconds: Int): Found? {
        if (artist.isBlank() || title.isBlank()) return null
        fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
        val t = Matching.cleanTitle(title)
        var q = "artist_name=${enc(artist)}&track_name=${enc(t)}"
        if (album.isNotEmpty()) q += "&album_name=${enc(album)}"
        if (seconds > 0) q += "&duration=$seconds"
        get("https://lrclib.net/api/get?$q")?.let { body -> choose(body, artist, title, seconds)?.let { return it } }
        return get("https://lrclib.net/api/search?artist_name=${enc(artist)}&track_name=${enc(t)}")?.let { choose(it, artist, title, seconds) }
    }
}
