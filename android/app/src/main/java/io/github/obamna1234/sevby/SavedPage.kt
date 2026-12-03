package io.github.obamna1234.sevby

import android.text.format.DateUtils
import android.view.View
import com.google.android.material.button.MaterialButton

/** Saved: recently downloaded songs, playlist links (Sync), and failed songs. */
class SavedPage(private val a: MainActivity) {
    private val p = a.b.saved
    private var tab = "recent"

    init {
        p.tabs.addOnButtonCheckedListener { _, id, checked ->
            if (!checked) return@addOnButtonCheckedListener
            tab = when (id) { R.id.tabPlaylists -> "playlists"; R.id.tabFailed -> "failed"; else -> "recent" }
            refresh()
        }
    }

    fun refresh() {
        val hist = a.prefs.history
        p.pill.text = a.resources.getQuantityString(R.plurals.n_songs, hist.size, hist.size)
        val nFailed = a.prefs.failed.sumOf { it.songs.size }
        p.tabFailed.text = if (nFailed > 0) "${a.getString(R.string.failed)} · $nFailed" else a.getString(R.string.failed)
        p.list.removeAllViews()
        p.actions.removeAllViews()
        when (tab) {
            "recent" -> {
                p.note.setText(R.string.recent_note)
                if (hist.isEmpty()) Ui.emptyText(p.list, a.getString(R.string.recent_empty))
                hist.take(200).forEachIndexed { i, h ->
                    val (artist, title) = SongList.split(h.song)
                    val whenText = DateUtils.getRelativeTimeSpanString(h.whenMs, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString()
                    val r = Ui.songRow(a.layoutInflater, p.list, a.covers, title.ifEmpty { h.song },
                        listOf(artist, whenText).filter { it.isNotEmpty() }.joinToString(" · "), h.cover)
                    if (h.source.isNotEmpty()) Ui.chip(r.end, h.source, h.source)
                    if (i < minOf(hist.size, 200) - 1) Ui.divider(p.list)
                }
            }
            "playlists" -> {
                p.note.setText(R.string.playlists_note)
                val pls = a.prefs.playlists
                if (pls.isEmpty()) Ui.emptyText(p.list, a.getString(R.string.playlists_empty))
                pls.forEachIndexed { i, pl ->
                    val kind = when (pl.kind) { "spotify" -> "Spotify"; "soundcloud" -> "SoundCloud"; else -> "Apple Music" }
                    val whenText = if (pl.lastSync > 0) DateUtils.getRelativeTimeSpanString(pl.lastSync, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString() else ""
                    val r = Ui.songRow(a.layoutInflater, p.list, a.covers, pl.name, "$kind · ${a.getString(R.string.last_synced, whenText)}")
                    Ui.linkButton(r.end, a.getString(R.string.sync)) { sync(listOf(pl)) }
                    Ui.iconButton(r.end, R.drawable.ic_close, a.getString(R.string.remove), "plain") {
                        a.prefs.playlists = a.prefs.playlists.filter { it.url != pl.url }
                        refresh()
                    }
                    if (i < pls.size - 1) Ui.divider(p.list)
                }
                if (pls.isNotEmpty()) action(a.getString(R.string.sync_all), R.drawable.ic_sync) { sync(pls) }
            }
            else -> {
                p.note.setText(R.string.failed_note)
                val songs = a.prefs.failed.flatMap { it.songs }
                if (songs.isEmpty()) Ui.emptyText(p.list, a.getString(R.string.no_failed))
                songs.forEachIndexed { i, song ->
                    val (artist, title) = SongList.split(song)
                    val r = Ui.songRow(a.layoutInflater, p.list, a.covers, title.ifEmpty { song }, artist)
                    Ui.linkButton(r.end, a.getString(R.string.paste_link)) { a.fixWithLink(song) }
                    Ui.linkButton(r.end, a.getString(R.string.search)) { a.search.searchFor(song) }
                    if (i < songs.size - 1) Ui.divider(p.list)
                }
                if (songs.isNotEmpty()) {
                    action(a.getString(R.string.save_failed_list), null, tonal = true) { a.exportFailed(songs) }
                    action(a.getString(R.string.retry_all_n, songs.size), R.drawable.ic_sync) { a.retryFailed() }
                }
            }
        }
    }

    private fun action(text: String, icon: Int?, tonal: Boolean = false, run: () -> Unit) {
        val btn = MaterialButton(a).apply {
            this.text = text
            isAllCaps = false
            if (tonal) {
                backgroundTintList = android.content.res.ColorStateList.valueOf(a.color(R.color.surface2))
                setTextColor(a.color(R.color.text))
            }
            if (icon != null) setIconResource(icon)
            cornerRadius = Ui.dp(a, 22f)
            setOnClickListener { run() }
        }
        p.actions.addView(btn, android.widget.LinearLayout.LayoutParams(-2, -2).apply { marginStart = Ui.dp(a, 8f) })
    }

    /** Download only the songs added to these playlists since last time (the rest are already in the folder). */
    private fun sync(pls: List<SavedPlaylist>) {
        if (Runner.state.value.running) { a.note(a.getString(R.string.wait_until_finished)); return }
        val apple = pls.filter { it.kind == "apple" || it.kind == "soundcloud" }
        val spotify = pls.filter { it.kind == "spotify" }
        if (apple.isNotEmpty()) {
            a.prefs.playlists = a.prefs.playlists.map { pl -> if (apple.any { it.url == pl.url }) pl.copy(lastSync = System.currentTimeMillis()) else pl }
            val items = apple.map {
                val sc = it.kind == "soundcloud"
                QueueItem(it.name, emptyList(), SongList.safeFileName(it.name).ifEmpty { if (sc) "SoundCloud playlist" else "Apple Music playlist" },
                    appleUrl = it.url.takeUnless { sc }, soundcloudUrl = it.url.takeIf { sc })
            }
            a.launchRun(items)
        }
        // Spotify playlists are read in the app (it may need the one-time login), then downloaded.
        spotify.firstOrNull()?.let { pl ->
            a.prefs.playlists = a.prefs.playlists.map { if (it.url == pl.url) it.copy(lastSync = System.currentTimeMillis()) else it }
            if (apple.isEmpty()) a.home.addSpotify(pl.url, sync = true)
            else a.note(a.getString(R.string.sync_spotify_after))
        }
        p.list.visibility = View.VISIBLE
    }
}
