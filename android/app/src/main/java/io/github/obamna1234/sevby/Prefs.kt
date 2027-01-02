package io.github.obamna1234.sevby

import android.content.Context
import androidx.core.content.edit
import org.json.JSONArray
import org.json.JSONObject

enum class Source { BOTH, BANDCAMP, YOUTUBE }

/** Small remembered settings: save folder, source, and the last song list. */
class Prefs(context: Context) {
    private val sp = context.getSharedPreferences("sevby", Context.MODE_PRIVATE)

    var folderUri: String?
        get() = sp.getString("folder_uri", null)
        set(v) = sp.edit { putString("folder_uri", v) }

    var source: Source
        get() = runCatching { Source.valueOf(sp.getString("source", null)!!) }.getOrDefault(Source.BOTH)
        set(v) = sp.edit { putString("source", v.name) }

    var draft: String
        get() = sp.getString("draft", "") ?: ""
        set(v) = sp.edit { putString("draft", v) }

    /** When SEVBY last asked GitHub for the newest yt-dlp (ms), and what it said. */
    var lastUpdateCheck: Long
        get() = sp.getLong("last_update_check", 0L)
        set(v) = sp.edit { putLong("last_update_check", v) }

    /** Newest SEVBY for Android release seen on GitHub (checked once a day). */
    var lastAppCheck: Long
        get() = sp.getLong("last_app_check", 0L)
        set(v) = sp.edit { putLong("last_app_check", v) }
    var latestApp: String
        get() = sp.getString("latest_app", "") ?: ""
        set(v) = sp.edit { putString("latest_app", v) }
    var latestAppApk: String
        get() = sp.getString("latest_app_apk", "") ?: ""
        set(v) = sp.edit { putString("latest_app_apk", v) }
    var latestAppSums: String
        get() = sp.getString("latest_app_sums", "") ?: ""
        set(v) = sp.edit { putString("latest_app_sums", v) }
    var latestAppSize: Long
        get() = sp.getLong("latest_app_size", 0L)
        set(v) = sp.edit { putLong("latest_app_size", v) }
    var latestAppPage: String
        get() = sp.getString("latest_app_page", "") ?: ""
        set(v) = sp.edit { putString("latest_app_page", v) }

    var latestYtDlp: String
        get() = sp.getString("latest_ytdlp", "") ?: ""
        set(v) = sp.edit { putString("latest_ytdlp", v) }

    var askedNotifications: Boolean
        get() = sp.getBoolean("asked_notifications", false)
        set(v) = sp.edit { putBoolean("asked_notifications", v) }

    /** Testing only: act as if Bandcamp blocked every request (checks the YouTube fallback). */
    var pretendBandcampBlocked: Boolean
        get() = sp.getBoolean("pretend_bc_blocked", false)
        set(v) = sp.edit { putBoolean("pretend_bc_blocked", v) }

    /** Name of the loaded .txt (without extension); used later as the queue item's sub-folder. */
    var listName: String
        get() = sp.getString("list_name", "") ?: ""
        set(v) = sp.edit { putString("list_name", v) }

    /** Lists waiting to be downloaded (Add to queue). */
    var queue: List<QueueItem>
        get() = runCatching { itemsFromJson(sp.getString("queue", "[]") ?: "[]") }.getOrDefault(emptyList())
        set(v) = sp.edit { putString("queue", itemsToJson(v)) }

    /** What was left when the last run was stopped (the Resume button runs it again; finished songs are skipped). */
    var resume: List<QueueItem>
        get() = runCatching { itemsFromJson(sp.getString("resume", "[]") ?: "[]") }.getOrDefault(emptyList())
        set(v) = sp.edit { putString("resume", itemsToJson(v)) }

    /** Songs that failed last time, grouped by the folder they belong in (for Retry failed). */
    var failed: List<QueueItem>
        get() = runCatching { itemsFromJson(sp.getString("failed", "[]") ?: "[]") }.getOrDefault(emptyList())
        set(v) = sp.edit { putString("failed", itemsToJson(v)) }

    /** Whether the log box is folded away. */
    var logCollapsed: Boolean
        get() = sp.getBoolean("log_collapsed", false)
        set(v) = sp.edit { putBoolean("log_collapsed", v) }

    // ── 1.1 settings ────────────────────────────────────────────────────
    private fun bool(key: String, def: Boolean) = sp.getBoolean(key, def)
    private fun setBool(key: String, v: Boolean) = sp.edit { putBoolean(key, v) }

    /** SoundCloud as the last place to look (after Bandcamp and YouTube). */
    var soundcloud: Boolean get() = bool("soundcloud", true); set(v) = setBool("soundcloud", v)
    /** A .m3u8 playlist file next to the songs of every list. */
    var m3u: Boolean get() = bool("m3u", true); set(v) = setBool("m3u", v)
    /** Lyrics from LRCLIB in the files (off unless switched on). */
    var lyrics: Boolean get() = bool("lyrics", false); set(v) = setBool("lyrics", v)
    /** Even out the volume of YouTube / SoundCloud songs (they are converted anyway). */
    var evenVolume: Boolean get() = bool("even_volume", false); set(v) = setBool("even_volume", v)
    /** Only download on Wi-Fi (or another unmetered connection). */
    var wifiOnly: Boolean get() = bool("wifi_only", false); set(v) = setBool("wifi_only", v)
    /** Sound + notification when a list is done. */
    var notifyDone: Boolean get() = bool("notify_done", true); set(v) = setBool("notify_done", v)

    /** "flat" (everything in the chosen folder) or "artist_album" (Artist / Album sub-folders). */
    var layout: String
        get() = sp.getString("layout", "flat").takeIf { it == "artist_album" } ?: "flat"
        set(v) = sp.edit { putString("layout", v) }

    /** "simple" or "normal". People updating from 1.0 keep everything (normal); new installs start simple. */
    var uiMode: String
        get() = sp.getString("ui_mode", null) ?: (if (sp.contains("folder_uri") || sp.contains("draft")) "normal" else "simple")
        set(v) = sp.edit { putString("ui_mode", v) }

    /** "light", "dark" or "system". */
    var theme: String
        get() = sp.getString("theme", "dark").takeIf { it in setOf("light", "dark", "system") } ?: "dark"
        set(v) = sp.edit { putString("theme", v) }

    /** The language was picked once (the picker shows on the first start only). */
    var languageChosen: Boolean get() = bool("language_chosen", false); set(v) = setBool("language_chosen", v)

    /** Spotify developer app Client ID (for Spotify links). */
    var clientId: String
        get() = sp.getString("client_id", "") ?: ""
        set(v) = sp.edit { putString("client_id", v.trim()) }

    /** Spotify login (kept only on this phone). */
    var spotifyRefresh: String
        get() = sp.getString("spotify_refresh", "") ?: ""
        set(v) = sp.edit { putString("spotify_refresh", v) }

    /** Downloaded songs, newest first (Saved > Recent). */
    var history: List<HistoryItem>
        get() = runCatching { HistoryItem.listFromJson(sp.getString("history", "[]") ?: "[]") }.getOrDefault(emptyList())
        set(v) = sp.edit { putString("history", HistoryItem.listToJson(v.take(300))) }

    fun addHistory(h: HistoryItem) { history = listOf(h) + history }

    /** Playlist links the user added (Saved > Playlists, Sync). */
    var playlists: List<SavedPlaylist>
        get() = runCatching { SavedPlaylist.listFromJson(sp.getString("playlists", "[]") ?: "[]") }.getOrDefault(emptyList())
        set(v) = sp.edit { putString("playlists", SavedPlaylist.listToJson(v.take(50))) }

    fun rememberPlaylist(p: SavedPlaylist) { playlists = listOf(p) + playlists.filter { it.url != p.url } }

    companion object {
        fun itemsToJson(items: List<QueueItem>): String = JSONArray().apply {
            items.forEach { q ->
                put(JSONObject().put("name", q.name).put("sub", q.subfolder ?: JSONObject.NULL)
                    .put("songs", JSONArray().apply { q.songs.forEach { put(it) } })
                    .apply { q.link?.let { put("link", it) }; q.appleUrl?.let { put("apple", it) }; q.soundcloudUrl?.let { put("soundcloud", it) } })
            }
        }.toString()

        fun itemsFromJson(s: String): List<QueueItem> {
            val arr = JSONArray(s)
            return (0 until arr.length()).map { i ->
                val o = arr.getJSONObject(i)
                val songs = o.getJSONArray("songs")
                QueueItem(
                    name = o.optString("name"),
                    songs = (0 until songs.length()).map { songs.getString(it) },
                    subfolder = if (o.isNull("sub")) null else o.optString("sub"),
                    link = o.optString("link").takeIf { it.isNotEmpty() },
                    appleUrl = o.optString("apple").takeIf { it.isNotEmpty() },
                    soundcloudUrl = o.optString("soundcloud").takeIf { it.isNotEmpty() },
                )
            }
        }
    }
}
