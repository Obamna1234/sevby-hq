package io.github.obamna1234.sevby

import org.json.JSONArray
import org.json.JSONObject

/** One downloaded song for Saved > Recent. */
data class HistoryItem(val song: String, val source: String, val cover: String, val folder: String, val whenMs: Long) {
    companion object {
        fun listToJson(items: List<HistoryItem>): String = JSONArray().apply {
            items.forEach {
                put(JSONObject().put("song", it.song).put("source", it.source).put("cover", it.cover)
                    .put("folder", it.folder).put("when", it.whenMs))
            }
        }.toString()

        fun listFromJson(s: String): List<HistoryItem> {
            val a = JSONArray(s)
            return (0 until a.length()).mapNotNull { i ->
                val o = a.optJSONObject(i) ?: return@mapNotNull null
                HistoryItem(o.optString("song"), o.optString("source"), o.optString("cover"), o.optString("folder"), o.optLong("when"))
            }.filter { it.song.isNotEmpty() }
        }
    }
}

/** A playlist link kept for Sync. kind = "apple", "spotify" or "soundcloud". */
data class SavedPlaylist(val url: String, val kind: String, val name: String, val lastSync: Long) {
    companion object {
        fun listToJson(items: List<SavedPlaylist>): String = JSONArray().apply {
            items.forEach { put(JSONObject().put("url", it.url).put("kind", it.kind).put("name", it.name).put("last", it.lastSync)) }
        }.toString()

        fun listFromJson(s: String): List<SavedPlaylist> {
            val a = JSONArray(s)
            return (0 until a.length()).mapNotNull { i ->
                val o = a.optJSONObject(i) ?: return@mapNotNull null
                SavedPlaylist(o.optString("url"), o.optString("kind"), o.optString("name"), o.optLong("last"))
            }.filter { it.url.startsWith("https://") }
        }
    }
}

/** Kinds of links SEVBY understands. */
object Links {
    /** A public SoundCloud playlist / album: soundcloud.com/<artist>/sets/<name> (optionally a private-share token). */
    val SC_SET = Regex("""^https://(www\.|m\.)?soundcloud\.com/[A-Za-z0-9_-]+/sets/[A-Za-z0-9_-]+(/s-[A-Za-z0-9]+)?/?([?#].*)?$""")

    /** "spotify" / "apple" / "soundcloud" for a playlist or album link pasted on its own, else "". */
    fun kind(text: String): String {
        val t = text.trim()
        if (t.isEmpty() || '\n' in t || t.length > 500) return ""
        if (Regex("""^https://open\.spotify\.com/(intl-[a-z]+/)?(playlist|album)/[A-Za-z0-9]+.*""").matches(t)) return "spotify"
        if (Regex("""^https?://(embed\.)?music\.apple\.com/.+""").matches(t)) return "apple"
        if (SC_SET.matches(if (t.startsWith("http://", true)) "https://" + t.substring(7) else t)) return "soundcloud"
        return ""
    }

    /** "YouTube" / "Bandcamp" / "SoundCloud" for an https link to exactly one of those sites, else "". */
    fun source(url: String): String {
        val u = url.trim()
        if (u.length > 500 || u.any { it.isWhitespace() }) return ""
        val uri = runCatching { java.net.URI(u) }.getOrNull() ?: return ""
        if (uri.scheme != "https") return ""
        val host = uri.host?.lowercase() ?: return ""
        val path = uri.path.orEmpty().lowercase()
        // One song only: a playlist / album / set link would download every entry.
        if ("/playlist" in path || "/album/" in path || "/sets/" in path) return ""
        return when {
            host == "youtube.com" || host.endsWith(".youtube.com") || host == "youtu.be" -> "YouTube"
            host.endsWith(".bandcamp.com") -> "Bandcamp"
            host == "soundcloud.com" || host.endsWith(".soundcloud.com") -> "SoundCloud"
            else -> ""
        }
    }

    /** https only, host must be one of [suffixes] (".mzstatic.com" matches any sub-domain). */
    fun hostOk(url: String, suffixes: List<String>): Boolean {
        val uri = runCatching { java.net.URI(url.trim()) }.getOrNull() ?: return false
        val host = uri.host?.lowercase() ?: return false
        return uri.scheme == "https" && suffixes.any { s -> host == s.removePrefix(".") || (s.startsWith(".") && host.endsWith(s)) }
    }

    val COVER_HOSTS = listOf(".mzstatic.com", ".bcbits.com", ".dzcdn.net", ".deezer.com", ".sndcdn.com")
    val PREVIEW_HOSTS = listOf(".mzstatic.com", ".itunes.apple.com", ".apple.com", ".dzcdn.net", ".deezer.com")

    /** The failed songs, one per line, ready to import again. */
    fun failedText(songs: List<String>): String {
        val seen = HashSet<String>()
        return songs.filter { it.isNotBlank() && seen.add(it.lowercase()) }.joinToString("\n") + if (songs.isNotEmpty()) "\n" else ""
    }
}
