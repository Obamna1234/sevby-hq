package io.github.obamna1234.sevby

import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Color
import android.net.Uri
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.lifecycle.lifecycleScope
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.concurrent.Executors

/** Home: add songs (paste, playlist link, file), your list with covers, folder + sources, Download. */
class HomePage(private val a: MainActivity) {
    private val h = a.b.home
    private val prefs = a.prefs
    private var items: List<String> = SongList.parse(prefs.draft)
    private val coverOf = java.util.concurrent.ConcurrentHashMap<String, String>()
    private val lookups = Executors.newSingleThreadExecutor()
    private var wasRunning = false

    init {
        fun card(c: io.github.obamna1234.sevby.databinding.CardAddBinding, icon: Int, title: Int, sub: String, run: () -> Unit) {
            c.icon.setImageResource(icon)
            c.title.setText(title)
            c.sub.text = sub
            c.root.setOnClickListener { if (!Runner.state.value.running) run() else a.note(a.getString(R.string.wait_until_finished)) }
        }
        card(h.cardPaste, R.drawable.ic_paste, R.string.paste_list, a.getString(R.string.paste_list_sub)) { editList() }
        card(h.cardLink, R.drawable.ic_link, R.string.playlist_link, "Spotify · Apple Music · SoundCloud") { linkDialog() }
        card(h.cardFile, R.drawable.ic_import_file, R.string.import_file, ".txt · .csv · .m3u") { a.importFile() }
        h.searchBar.setOnClickListener { a.selectTab("search"); a.search.focus() }
        h.settingsBtn.setOnClickListener { a.showPage("settings") }
        h.language.setOnClickListener { a.chooseLanguage() }
        h.folderChange.setOnClickListener { a.showPage("settings") }
        h.folderRow.setOnClickListener { a.showPage("settings") }
        h.editList.setOnClickListener { editList() }
        h.clearList.setOnClickListener { clearList() }
        h.addToQueue.setOnClickListener { addToQueue() }
        h.start.setOnClickListener { onStart() }
        showFolder()
        refreshList()
        setStatus(a.getString(R.string.status_starting), true)
    }

    // ── List ────────────────────────────────────────────────────────────

    fun songs() = items

    private fun save() {
        prefs.draft = items.joinToString("\n")
        if (!Runner.state.value.running && prefs.resume.isNotEmpty()) prefs.resume = emptyList()
    }

    fun setItems(list: List<String>, name: String? = null) {
        items = list
        if (name != null) prefs.listName = name
        save()
        refreshList()
    }

    /** Add songs that aren't in the list yet. Returns how many were new. */
    fun addLines(songs: List<String>, name: String? = null): Int {
        val known = items.map { it.lowercase() }.toHashSet()
        val new = songs.filter { known.add(it.lowercase()) }
        if (name != null && items.isEmpty()) prefs.listName = name
        items = items + new
        save()
        refreshList()
        return new.size
    }

    fun remove(song: String) {
        items = items.filter { it != song }
        save()
        refreshList()
    }

    fun contains(line: String) = items.any { it.equals(line, ignoreCase = true) }

    fun refreshList() {
        val n = items.size
        h.listTitle.text = a.getString(R.string.your_list) + " · " + a.resources.getQuantityString(R.plurals.n_songs, n, n)
        h.list.removeAllViews()
        if (n == 0) {
            Ui.emptyText(h.list, a.getString(R.string.list_empty))
        }
        val inflater = a.layoutInflater
        for ((i, song) in items.take(MAX_ROWS).withIndex()) {
            val (artist, title) = SongList.split(song)
            val row = Ui.songRow(inflater, h.list, a.covers, title.ifEmpty { song }, artist.ifEmpty { a.getString(R.string.artist_not_given) },
                coverOf[song].orEmpty())
            Ui.iconButton(row.end, R.drawable.ic_close, a.getString(R.string.remove), "plain") { remove(song) }
            if (i < minOf(n, MAX_ROWS) - 1) Ui.divider(h.list)
        }
        if (n > MAX_ROWS) Ui.emptyText(h.list, a.getString(R.string.and_n_more, n - MAX_ROWS))
        val simple = prefs.uiMode == "simple"
        h.addToQueue.visibility = if (simple || n == 0) View.GONE else View.VISIBLE
        h.editList.visibility = if (n == 0) View.GONE else View.VISIBLE
        h.clearList.visibility = if (n == 0) View.GONE else View.VISIBLE
        updateStart()
        lookupCovers()
    }

    /** Album covers for the first rows, looked up one by one in the background. */
    private fun lookupCovers() {
        val todo = items.take(30).filter { !coverOf.containsKey(it) }
        if (todo.isEmpty()) return
        todo.forEach { coverOf[it] = "" }
        lookups.execute {
            var any = false
            for (s in todo) {
                val url = runCatching { Itunes.lookup(s)?.coverUrl }.getOrNull().orEmpty()
                if (url.isNotEmpty()) { coverOf[s] = url.replace("1000x1000", "300x300"); any = true }
            }
            if (any) a.runOnUiThread { if (!Runner.state.value.running) refreshList() }
        }
    }

    fun coverFor(song: String) = coverOf[song].orEmpty()

    private fun clearList() {
        if (items.isEmpty()) return
        val old = items
        val oldName = prefs.listName
        setItems(emptyList(), "")
        a.note(a.getString(R.string.list_cleared), a.getString(R.string.undo)) { setItems(old, oldName) }
    }

    /** Paste or edit the list as text. */
    fun editList() {
        val pad = Ui.dp(a, 20f)
        val input = EditText(a).apply {
            setText(items.joinToString("\n"))
            minLines = 8
            maxLines = 14
            gravity = android.view.Gravity.TOP
            hint = a.getString(R.string.paste_hint)
            textSize = 14f
        }
        val count = TextView(a).apply { setTextColor(a.color(R.color.muted)); textSize = 13f }
        fun recount() {
            val k = SongList.parse(input.text.toString()).size
            count.text = a.resources.getQuantityString(R.plurals.n_songs, k, k)
        }
        input.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, af: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: android.text.Editable?) = recount()
        })
        recount()
        val box = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad / 2, pad, 0)
            addView(input)
            addView(count)
        }
        MaterialAlertDialogBuilder(a)
            .setTitle(R.string.paste_list)
            .setMessage(R.string.paste_list_help)
            .setView(box)
            .setPositiveButton(R.string.save) { _, _ ->
                val text = input.text.toString()
                if (Links.kind(text).isNotEmpty()) linkDialog(text.trim()) else setItems(SongList.parse(text))
            }
            .setNeutralButton(R.string.paste) { _, _ ->
                val clip = a.clipboardText()
                if (Links.kind(clip.trim()).isNotEmpty()) linkDialog(clip.trim())
                else setItems(SongList.parse(input.text.toString() + "\n" + clip))
            }
            .setNegativeButton(R.string.cancel, null)
            .show()
    }

    // ── Playlist links ──────────────────────────────────────────────────

    fun linkDialog(prefill: String = "") {
        val pad = Ui.dp(a, 20f)
        val clip = a.clipboardText().trim()
        val input = EditText(a).apply {
            hint = "https://open.spotify.com/playlist/…"
            setSingleLine()
            setText(prefill.ifEmpty { clip.takeIf { Links.kind(it).isNotEmpty() } ?: AppleMusicData.findLink(clip).orEmpty() })
        }
        val status = TextView(a).apply { textSize = 13f; setPadding(0, pad / 3, 0, 0) }
        val box = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad / 2, pad, 0)
            addView(input)
            addView(status)
        }
        val dlg = MaterialAlertDialogBuilder(a)
            .setTitle(R.string.playlist_link)
            .setMessage(R.string.playlist_link_help)
            .setView(box)
            .setPositiveButton(R.string.add, null)
            .setNegativeButton(R.string.cancel, null)
            .create()
        dlg.setOnShowListener {
            val go = dlg.getButton(android.content.DialogInterface.BUTTON_POSITIVE)
            go.setOnClickListener {
                val text = input.text.toString().trim()
                val link = if (Links.kind(text) == "spotify" || Links.kind(text) == "soundcloud") text else AppleMusicData.findLink(text)
                fun err(s: String) { status.setTextColor(a.color(R.color.error)); status.text = s }
                when {
                    link == null || Links.kind(link).isEmpty() -> err(a.getString(R.string.not_a_link))
                    Links.kind(link) == "spotify" -> { dlg.dismiss(); addSpotify(link) }
                    Links.kind(link) == "soundcloud" && !Engine.ready -> err(a.getString(R.string.engine_starting))
                    Links.kind(link) == "soundcloud" -> {
                        go.isEnabled = false
                        input.isEnabled = false
                        status.setTextColor(a.color(R.color.muted))
                        status.text = a.getString(R.string.reading_playlist)
                        a.lifecycleScope.launch {
                            val https = if (link.startsWith("http://", true)) "https://" + link.substring(7) else link
                            val r = SoundCloud.readSet(https)
                            if (r == null) { err(a.getString(R.string.soundcloud_read_failed)); go.isEnabled = true; input.isEnabled = true }
                            else { dlg.dismiss(); useLinkList(https, "soundcloud", r.first, r.second) }
                        }
                    }
                    else -> {
                        go.isEnabled = false
                        input.isEnabled = false
                        status.setTextColor(a.color(R.color.muted))
                        status.text = a.getString(R.string.reading_playlist)
                        a.lifecycleScope.launch {
                            when (val r = AppleMusic.read(link)) {
                                is AmResult.Failed -> { err(r.why); go.isEnabled = true; input.isEnabled = true }
                                is AmResult.Ok -> { dlg.dismiss(); useAppleList(link, r.list) }
                            }
                        }
                    }
                }
            }
        }
        dlg.show()
    }

    private fun useLinkList(url: String, kind: String, name: String, songs: List<String>) {
        val n = addLines(songs, SongList.safeFileName(name))
        prefs.rememberPlaylist(SavedPlaylist(url, kind, name, System.currentTimeMillis()))
        a.selectTab("home")
        a.note(a.resources.getQuantityString(R.plurals.songs_added_from, n, n, name))
    }

    private fun useAppleList(url: String, list: AmList) {
        val name = list.name.ifEmpty { "Apple Music playlist" }
        useLinkList(url, "apple", name, list.songs)
        val total = list.declaredCount
        if (total != null && total > list.songs.size) {
            MaterialAlertDialogBuilder(a)
                .setTitle(a.getString(R.string.apple_partial_title, total - list.songs.size))
                .setMessage(a.getString(R.string.apple_partial_body, total, list.songs.size))
                .setPositiveButton(android.R.string.ok, null)
                .show()
        }
    }

    /** A Spotify link: needs the one-time setup (with the spare-account warning), else read it now. */
    fun addSpotify(link: String, sync: Boolean = false) {
        if (prefs.clientId.isEmpty()) { spotifySetup(); return }
        a.note(a.getString(R.string.reading_playlist))
        a.lifecycleScope.launch {
            val r = Spotify.readPlaylist(a, prefs, link)
            if (r.error != null) {
                MaterialAlertDialogBuilder(a).setTitle("Spotify").setMessage(r.error)
                    .setPositiveButton(android.R.string.ok, null)
                    .setNeutralButton(R.string.use_chosic) { _, _ -> openChosic() }.show()
                return@launch
            }
            val name = r.name.ifEmpty { "Spotify playlist" }
            prefs.rememberPlaylist(SavedPlaylist(link, "spotify", name, System.currentTimeMillis()))
            if (sync) {
                a.launchRun(listOf(QueueItem(name, r.songs, SongList.safeFileName(name))))
            } else {
                val n = addLines(r.songs, SongList.safeFileName(name))
                a.selectTab("home")
                a.note(a.resources.getQuantityString(R.plurals.songs_added_from, n, n, name))
            }
        }
    }

    fun spotifySetup() {
        MaterialAlertDialogBuilder(a)
            .setTitle(R.string.spotify_warn_title)
            .setMessage(a.getString(R.string.spotify_warn_body) + "\n\n" + a.getString(R.string.spotify_chosic_alt))
            .setPositiveButton(R.string.continue_setup) { _, _ ->
                MaterialAlertDialogBuilder(a)
                    .setTitle(R.string.client_id)
                    .setMessage(R.string.spotify_steps)
                    .setPositiveButton(R.string.open_dashboard) { _, _ ->
                        a.showPage("settings")
                        open("https://developer.spotify.com/dashboard")
                    }
                    .setNegativeButton(R.string.cancel, null)
                    .show()
            }
            .setNegativeButton(R.string.use_chosic) { _, _ -> openChosic() }
            .show()
    }

    fun openChosic() {
        open(MainActivity.CHOSIC_URL)
        a.toast(a.getString(R.string.chosic_how))
    }

    fun open(url: String) {
        if (!url.startsWith("https://") || runCatching { a.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }.isFailure) {
            a.toast(a.getString(R.string.no_browser))
        }
    }

    // ── Queue / Start ───────────────────────────────────────────────────

    private fun boxAsItem(queue: List<QueueItem>): QueueItem? {
        if (items.isEmpty()) return null
        var name = prefs.listName.ifEmpty { a.getString(R.string.song_list_n, queue.size + 1) }
        val base = name
        var k = 2
        while (queue.any { it.name.equals(name, ignoreCase = true) }) name = "$base ($k)".also { k++ }
        return QueueItem(name, items, subfolder = name)
    }

    private fun addToQueue() {
        if (Runner.state.value.running) return
        val q = prefs.queue
        val item = boxAsItem(q) ?: return
        prefs.queue = q + item
        setItems(emptyList(), "")
        a.queue.refreshWaiting()
        a.note(a.getString(R.string.added_to_queue, item.name), a.getString(R.string.view)) { a.selectTab("queue") }
    }

    private fun onStart() {
        if (Runner.state.value.running) {
            Runner.stop()
            a.toast(a.getString(R.string.stopping))
            return
        }
        var queue = prefs.queue
        if (queue.isNotEmpty()) {
            boxAsItem(queue)?.let {
                queue = queue + it
                prefs.queue = queue
                setItems(emptyList(), "")
            }
            a.launchRun(queue, fromQueue = true)
            return
        }
        if (prefs.resume.isNotEmpty()) { a.launchRun(prefs.resume); return }
        if (items.isEmpty()) { a.note(a.getString(R.string.add_songs_first)); return }
        a.launchRun(listOf(QueueItem(prefs.listName.ifEmpty { a.getString(R.string.your_list) }, items, subfolder = null)))
    }

    fun updateStart() {
        val running = Runner.state.value.running
        val btn = h.start as MaterialButton
        if (running) {
            btn.text = a.getString(R.string.stop)
            btn.setIconResource(R.drawable.ic_stop)
            btn.backgroundTintList = ColorStateList.valueOf(a.color(R.color.stop_red))
            btn.setTextColor(Color.WHITE)
            btn.iconTint = ColorStateList.valueOf(Color.WHITE)
            return
        }
        val q = prefs.queue.size
        val n = items.size
        btn.text = when {
            q > 0 && n > 0 -> a.getString(R.string.download_all_lists, q + 1)
            q > 0 -> a.getString(R.string.download_queue, q)
            prefs.resume.isNotEmpty() -> a.getString(R.string.resume)
            n > 0 -> a.resources.getQuantityString(R.plurals.download_n_songs, n, n)
            else -> a.getString(R.string.download)
        }
        btn.setIconResource(R.drawable.ic_download)
        btn.backgroundTintList = ColorStateList.valueOf(a.color(R.color.accent))
        btn.setTextColor(a.color(R.color.on_accent))
        btn.iconTint = ColorStateList.valueOf(a.color(R.color.on_accent))
    }

    // ── Folder, status, banners ─────────────────────────────────────────

    fun showFolder() {
        val f = a.folder()
        val src = when (prefs.source) {
            Source.BOTH -> "Bandcamp → YouTube"
            Source.BANDCAMP -> "Bandcamp"
            Source.YOUTUBE -> "YouTube"
        } + if (prefs.source != Source.BANDCAMP && prefs.soundcloud) " → SoundCloud" else ""
        h.folderText.text = (f?.name ?: a.getString(R.string.no_folder)) + "  ·  " + src
        h.folderText.setTextColor(a.color(if (f == null) R.color.error else R.color.text))
    }

    fun setStatus(text: String, ok: Boolean) {
        h.status.text = "● $text"
        h.status.setBackgroundResource(if (ok) R.drawable.bg_pill_ok else R.drawable.bg_pill_muted)
        h.status.setTextColor(a.color(if (ok) R.color.accent else R.color.muted))
    }

    fun renderRun(s: RunState) {
        if (s.running) setStatus(a.getString(if (s.paused) R.string.paused else R.string.status_downloading), !s.paused)
        else if (wasRunning) setStatus(a.getString(R.string.status_ready), true)
        for (c in listOf(h.cardPaste.root, h.cardLink.root, h.cardFile.root)) c.alpha = if (s.running) 0.5f else 1f
        if (wasRunning != s.running) {
            wasRunning = s.running
            if (!s.running) { items = SongList.parse(prefs.draft); refreshList() }
            updateStart()
        }
    }

    fun showBanners() {
        h.banners.removeAllViews()
        AppUpdate.available(a, prefs)?.let { rel ->
            banner(a.getString(R.string.app_ready, rel.version), a.getString(R.string.see_whats_new)) { a.settings.offerAppUpdate(rel) }
        }
        if (a.ytdlpUpdateAvailable()) {
            banner(a.getString(R.string.ytdlp_available, prefs.latestYtDlp), a.getString(R.string.update_now)) {
                a.updateYtDlp { showBanners() }
            }
        }
    }

    private fun banner(text: String, action: String, run: () -> Unit) {
        val c = a
        val row = LinearLayout(c).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
            setBackgroundResource(R.drawable.bg_tile)
            setPadding(Ui.dp(c, 14f), Ui.dp(c, 4f), Ui.dp(c, 4f), Ui.dp(c, 4f))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = Ui.dp(c, 10f) }
        }
        row.addView(TextView(c).apply {
            this.text = "✦  $text"
            setTextColor(c.color(R.color.accent))
            textSize = 13.5f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        Ui.linkButton(row, action) { run() }
        h.banners.addView(row)
    }

    companion object { private const val MAX_ROWS = 150 }
}
