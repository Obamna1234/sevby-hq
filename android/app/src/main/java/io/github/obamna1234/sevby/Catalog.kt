package io.github.obamna1234.sevby

import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.util.Locale

/** One search result: a song, an album or an artist from Apple's catalogue. */
data class CatItem(
    val kind: String,                 // "song" / "album" / "artist"
    val id: Long,
    val title: String,
    val artist: String,
    val album: String = "",
    val year: String = "",
    val seconds: Int = 0,
    val track: Int = 0,
    val trackCount: Int = 0,
    val cover: String = "",
    val preview: String = "",
    val count: Int = 0,
    val single: Boolean = false,
    val genre: String = "",
) {
    /** The line it becomes in the song list. */
    val line: String get() = "$artist - $title"
}

/**
 * Search with covers and 30-second previews (Apple's free iTunes Search API, no account), with Deezer as a
 * backup for previews. Same rules as the desktop app (catalog_search in sevby_app.py).
 */
object Catalog {

    private val SINGLE = Regex("""\s-\s(Single|EP)\s*$""", RegexOption.IGNORE_CASE)

    fun art(url: String, size: Int = 600): String =
        if (url.isEmpty()) "" else url.replace(Regex("""/\d+x\d+bb\."""), "/${size}x${size}bb.")

    /** One raw result as a [CatItem] (null for anything that isn't a song, album or artist). */
    fun item(r: JSONObject): CatItem? {
        val wrapper = r.optString("wrapperType")
        return when {
            wrapper == "track" || r.optString("kind") == "song" -> {
                val title = Matching.cleanTitle(r.optString("trackName"))
                val artist = r.optString("artistName").trim()
                if (title.isEmpty() || artist.isEmpty()) null
                else CatItem(
                    kind = "song", id = r.optLong("trackId"), title = title, artist = artist,
                    album = r.optString("collectionName").replace(SINGLE, "").trim(),
                    year = r.optString("releaseDate").take(4), seconds = r.optInt("trackTimeMillis") / 1000,
                    track = r.optInt("trackNumber"), trackCount = r.optInt("trackCount"),
                    cover = art(r.optString("artworkUrl100")), preview = r.optString("previewUrl"),
                )
            }
            wrapper == "collection" -> {
                val name = r.optString("collectionName").trim()
                if (name.isEmpty()) null
                else CatItem(
                    kind = "album", id = r.optLong("collectionId"), title = name.replace(SINGLE, "").trim(),
                    artist = r.optString("artistName").trim(), year = r.optString("releaseDate").take(4),
                    count = r.optInt("trackCount"), cover = art(r.optString("artworkUrl100")), single = SINGLE.containsMatchIn(name),
                )
            }
            wrapper == "artist" -> {
                val name = r.optString("artistName").trim()
                if (name.isEmpty()) null else CatItem("artist", r.optLong("artistId"), name, name, genre = r.optString("primaryGenreName"))
            }
            else -> null
        }
    }

    /** Parse an iTunes answer into items of [kind], without duplicates. */
    fun parse(json: String, kind: String): List<CatItem> {
        val arr = runCatching { JSONObject(json).optJSONArray("results") }.getOrNull() ?: return emptyList()
        val seen = HashSet<String>()
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it)?.let(::item) }
            .filter { it.kind == kind }
            .filter { seen.add("${Matching.norm(it.artist)}|${Matching.norm(it.title)}|${it.album}") }
    }

    private fun get(url: String): String? = runCatching {
        val con = (URL(url).openConnection() as HttpURLConnection).apply {
            connectTimeout = 12_000
            readTimeout = 15_000
            setRequestProperty("User-Agent", "SEVBY (Android)")
        }
        try {
            if (con.responseCode != 200) null else con.inputStream.bufferedReader().use { it.readText() }
        } finally {
            con.disconnect()
        }
    }.getOrNull()

    private fun countries(): List<String> {
        val c = Locale.getDefault().country.takeIf { it.length == 2 } ?: "US"
        return if (c.equals("US", true)) listOf("US") else listOf(c, "US")
    }

    private fun itunes(path: String, params: Map<String, String>, kind: String): List<CatItem> {
        for (c in countries()) {
            val q = (params + ("country" to c)).entries.joinToString("&") { (k, v) -> "$k=" + URLEncoder.encode(v, "UTF-8") }
            val body = get("https://itunes.apple.com/$path?$q") ?: continue
            val items = parse(body, kind)
            if (items.isNotEmpty()) return items
        }
        return emptyList()
    }

    /** Any word order, no " - " needed. */
    fun search(term: String, kind: String = "song", limit: Int = 30): List<CatItem> {
        val t = term.trim().replace(Regex("""\s+[-–—]\s+"""), " ").take(200)
        if (t.isEmpty()) return emptyList()
        val entity = when (kind) { "album" -> "album"; "artist" -> "musicArtist"; else -> "song" }
        return itunes("search", mapOf("term" to t, "media" to "music", "entity" to entity, "limit" to "$limit"), kind)
    }

    fun albumTracks(collectionId: Long): List<CatItem> =
        itunes("lookup", mapOf("id" to "$collectionId", "entity" to "song", "limit" to "200"), "song").sortedBy { it.track }

    fun artistAlbums(artistId: Long): List<CatItem> =
        itunes("lookup", mapOf("id" to "$artistId", "entity" to "album", "limit" to "100"), "album")
            .sortedWith(compareBy<CatItem> { it.single }.thenByDescending { it.year })

    /** A 30-second preview from Deezer when Apple has none. */
    fun deezerPreview(artist: String, title: String): String {
        val q = URLEncoder.encode("artist:\"$artist\" track:\"${Matching.cleanTitle(title)}\"", "UTF-8")
        val body = get("https://api.deezer.com/search?q=$q&limit=10") ?: return ""
        val data = runCatching { JSONObject(body).optJSONArray("data") }.getOrNull() ?: JSONArray()
        for (i in 0 until data.length()) {
            val r = data.optJSONObject(i) ?: continue
            val ra = Matching.norm(r.optJSONObject("artist")?.optString("name").orEmpty())
            val want = Matching.norm(artist)
            if (Matching.titleMatch(r.optString("title"), title) > 0 && ra.isNotEmpty() && (want in ra || ra in want)) {
                val url = r.optString("preview")
                if (Links.hostOk(url, Links.PREVIEW_HOSTS)) return url
            }
        }
        return ""
    }
}
