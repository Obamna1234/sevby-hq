package io.github.obamna1234.sevby

import org.json.JSONObject
import java.io.File

/**
 * SoundCloud: the last place SEVBY looks, after Bandcamp and YouTube (port of download_soundcloud_mp3).
 * Stricter than YouTube: the title must match and the artist must be named in the title or be the
 * uploader, and remixes / live versions are skipped unless asked for.
 */
object SoundCloud {

    suspend fun fetch(song: String, work: File, ctl: RunControl): Fetched? {
        val (artist, title) = SongList.split(song)
        if (artist.isBlank()) {
            ctl.log("  SoundCloud: needs \"Artist - Title\" to be sure of the match")
            return null
        }
        val r = Engine.run(
            listOf("-J", "--flat-playlist", "--no-warnings", "scsearch8:$artist ${Matching.cleanTitle(title)}"),
            onStart = ctl.onStart,
        )
        if (!r.ok) {
            if (!r.stopped) ctl.log("  SoundCloud search failed: ${r.errorLine}")
            return null
        }
        val entries = runCatching { JSONObject(r.out).optJSONArray("entries") }.getOrNull() ?: return null
        val hits = (0 until entries.length()).mapNotNull { i ->
            val e = entries.optJSONObject(i) ?: return@mapNotNull null
            val url = e.optString("url").ifEmpty { e.optString("webpage_url") }
            SoundCloudMatch.Hit(url, e.optString("title"), e.optString("uploader").ifEmpty { e.optString("channel") })
        }
        val good = SoundCloudMatch.pick(hits, song)
        if (good.isEmpty()) {
            ctl.log("  SoundCloud: no matching upload")
            return null
        }
        for (h in good.take(2)) {
            if (ctl.isStopped()) return null
            ctl.log("  SoundCloud match: ${h.title} — ${h.uploader}")
            val d = YouTube.download(h.url, work, ctl)
            if (d.ok) YouTube.collect(work)?.let { return it }
            if (d.stopped) return null
            ctl.log("  SoundCloud download failed: ${d.errorLine}")
        }
        return null
    }
}
