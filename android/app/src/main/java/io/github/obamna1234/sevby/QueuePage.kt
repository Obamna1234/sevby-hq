package io.github.obamna1234.sevby

import android.content.ClipData
import android.content.ClipboardManager
import android.view.View
import android.widget.LinearLayout

/** Queue / Downloading: the song being downloaded, counters, waiting lists, and finished songs with badges. */
class QueuePage(private val a: MainActivity) {
    private val q = a.b.queue
    private var shownRun = -1
    private var shownSongs = 0L
    private var detailsOpen = false
    private var wasRunning = false
    private var lastItem = -1
    private var shownDetails = 0L
    private var emptyShown = true

    init {
        q.cntOk.label.setText(R.string.saved_count)
        q.cntSkip.label.setText(R.string.skipped)
        q.cntFail.label.setText(R.string.failed)
        q.cntOk.num.setTextColor(a.color(R.color.accent))
        q.cntFail.num.setTextColor(a.color(R.color.error))
        q.pause.setOnClickListener { if (Runner.state.value.paused) Runner.resume() else Runner.pause() }
        q.stop.setOnClickListener { Runner.stop(); a.toast(a.getString(R.string.stopping)) }
        q.clearQueue.setOnClickListener { a.prefs.queue = emptyList(); refreshWaiting(); a.home.updateStart() }
        q.details.setOnClickListener { setDetails(!detailsOpen) }
        q.copyLog.setOnClickListener { copyLog() }
        q.retry.setOnClickListener { a.retryFailed() }
        q.exportFailed.setOnClickListener { a.exportFailed(a.prefs.failed.flatMap { it.songs }) }
        q.startQueue.setOnClickListener {
            val items = a.prefs.queue
            if (items.isNotEmpty()) a.launchRun(items, fromQueue = true)
        }
        Ui.emptyText(q.doneList, a.getString(R.string.done_empty))
        refreshWaiting()
        refreshBottom()
    }

    fun refreshWaiting() {
        val running = Runner.state.value.running
        val st = Runner.state.value
        // While a queue runs, the lists before the current one are finished and gone from the saved queue.
        val waiting = a.prefs.queue.let { list -> if (running && st.itemIndex > 0) list.drop(1) else list }
        q.waitingCard.visibility = if (waiting.isEmpty()) View.GONE else View.VISIBLE
        q.waitingTitle.text = a.getString(R.string.waiting_n, waiting.size)
        q.clearQueue.visibility = if (running) View.GONE else View.VISIBLE
        q.waitingList.removeAllViews()
        for (item in waiting) {
            val folder = a.folder()?.name ?: a.getString(R.string.save_folder)
            val sub = a.resources.getQuantityString(R.plurals.n_songs, item.songs.size, item.songs.size) +
                " · " + (item.subfolder?.let { "$folder/$it" } ?: folder)
            val r = Ui.songRow(a.layoutInflater, q.waitingList, a.covers, item.name, sub)
            if (!running) Ui.iconButton(r.end, R.drawable.ic_close, a.getString(R.string.remove), "plain") {
                a.prefs.queue = a.prefs.queue.filter { it !== item && !(it.name == item.name && it.songs == item.songs) }
                refreshWaiting()
                a.home.updateStart()
            }
        }
        val n = a.prefs.queue.size
        a.b.nav.getOrCreateBadge(R.id.nav_queue).apply {
            isVisible = n > 0
            number = n
        }
        refreshBottom()
    }

    private fun refreshBottom() {
        val running = Runner.state.value.running
        val failed = a.prefs.failed.sumOf { it.songs.size }
        q.retry.visibility = if (!running && failed > 0) View.VISIBLE else View.GONE
        q.retry.text = a.getString(R.string.retry_failed_n, failed)
        q.exportFailed.visibility = q.retry.visibility
        q.startQueue.visibility = if (!running && failed == 0 && a.prefs.queue.isNotEmpty()) View.VISIBLE else View.GONE
        q.bottomBar.visibility = if (q.retry.visibility == View.VISIBLE || q.startQueue.visibility == View.VISIBLE) View.VISIBLE else View.GONE
        q.details.visibility = if (a.prefs.uiMode == "simple") View.GONE else View.VISIBLE
    }

    fun render(s: RunState) {
        if (s.runId != shownRun) {
            shownRun = s.runId
            shownSongs = s.songsAdded - s.songs.size
            shownDetails = s.added - s.lines.size
            q.doneList.removeAllViews()
            q.detailsText.text = ""
            emptyShown = false
            if (s.songs.isEmpty()) { Ui.emptyText(q.doneList, a.getString(R.string.done_empty)); emptyShown = true }
            if (detailsOpen) { q.detailsText.text = s.lines.joinToString("\n"); shownDetails = s.added }
        }
        // New finished songs go on top.
        val fresh = (s.songsAdded - shownSongs).toInt().coerceIn(0, s.songs.size)
        if (fresh > 0) {
            if (emptyShown) { q.doneList.removeAllViews(); emptyShown = false }
            s.songs.takeLast(fresh).forEach { addDone(it) }
            shownSongs = s.songsAdded
            while (q.doneList.childCount > 600) q.doneList.removeViewAt(q.doneList.childCount - 1)
        }
        if (detailsOpen) {
            val freshLines = (s.added - shownDetails).toInt().coerceIn(0, s.lines.size)
            if (freshLines > 0) {
                q.detailsText.append((if (q.detailsText.text.isEmpty()) "" else "\n") + s.lines.takeLast(freshLines).joinToString("\n"))
                shownDetails = s.added
            }
        }
        q.cntOk.num.text = s.songs.count { it.mark == Mark.OK }.toString()
        q.cntSkip.num.text = s.songs.count { it.mark == Mark.SKIPPED }.toString()
        q.cntFail.num.text = s.songs.count { it.mark == Mark.FAILED }.toString()

        q.title.setText(if (s.running) R.string.downloading else R.string.nav_queue)
        q.nowCard.visibility = if (s.running || s.summary.isNotEmpty()) View.VISIBLE else View.GONE
        q.pill.visibility = if (s.running && s.total > 0) View.VISIBLE else View.GONE
        q.pill.text = "${s.index} / ${s.total}" + if (s.itemCount > 1) " · ${a.getString(R.string.list_i_of_n, s.itemIndex, s.itemCount)}" else ""
        q.pause.visibility = if (s.running) View.VISIBLE else View.GONE
        q.stop.visibility = q.pause.visibility
        if (s.running) {
            val (artist, title) = SongList.split(s.song)
            q.nowKicker.text = (a.getString(R.string.now) + if (artist.isNotEmpty()) " · $artist" else "")
            q.nowTitle.text = title.ifEmpty { if (s.song.isEmpty()) a.getString(R.string.starting) else s.song }
            q.nowStep.text = if (s.paused) a.getString(R.string.paused_hint) else s.step
            q.pause.text = a.getString(if (s.paused) R.string.resume else R.string.pause)
            q.pause.setIconResource(if (s.paused) R.drawable.ic_play else R.drawable.ic_pause)
            if (s.total > 0 && s.index > 0) {
                val within = ((s.percent ?: 0f).coerceIn(0f, 100f)) / 100f
                q.nowBar.setProgressCompat((((s.index - 1) + within) / s.total * 1000).toInt(), true)
            } else q.nowBar.setProgressCompat(0, false)
            val cover = a.home.coverFor(s.song)
            Ui.letterTile(q.nowLetter, title.ifEmpty { s.song })
            q.nowCover.visibility = View.GONE
            if (cover.isNotEmpty()) a.covers.load(cover, q.nowCover)
        } else if (s.summary.isNotEmpty()) {
            q.nowKicker.text = a.getString(R.string.finished)
            q.nowTitle.text = s.summary.substringBefore(" · ")
            q.nowStep.text = s.summary.substringAfter(" · ", "")
            q.nowBar.setProgressCompat(1000, false)
            q.nowLetter.text = "✓"
            q.nowLetter.setBackgroundResource(R.drawable.bg_round_filled)
            q.nowCover.visibility = View.GONE
        }
        if (s.itemIndex != lastItem) { lastItem = s.itemIndex; refreshWaiting() }
        if (wasRunning != s.running) {
            wasRunning = s.running
            refreshWaiting()
            if (!s.running) a.refreshEngineStatus()
        }
    }

    private fun addDone(l: SongLine) {
        if (l.mark == Mark.HEADER) {
            val t = android.widget.TextView(a).apply {
                text = "▸ ${l.text}"
                setTextColor(a.color(R.color.accent))
                textSize = 13f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setPadding(Ui.dp(a, 14f), Ui.dp(a, 10f), Ui.dp(a, 14f), Ui.dp(a, 4f))
            }
            q.doneList.addView(t, 0)
            return
        }
        val (artist, title) = SongList.split(l.text)
        val holder = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        val sub = listOf(artist, l.note).filter { it.isNotEmpty() }.joinToString(" · ")
        val r = Ui.songRow(a.layoutInflater, holder, a.covers, title.ifEmpty { l.text }, sub, l.cover.ifEmpty { a.home.coverFor(l.text) })
        when (l.mark) {
            Mark.OK -> Ui.chip(r.end, l.source.ifEmpty { "YouTube" }, l.source.ifEmpty { "YouTube" })
            Mark.SKIPPED -> Ui.chip(r.end, a.getString(if (l.note.contains("twice")) R.string.listed_twice else R.string.already_had))
            Mark.FAILED -> {
                r.sub.setTextColor(a.color(R.color.error))
                Ui.linkButton(r.end, a.getString(R.string.paste_link)) { a.fixWithLink(l.text) }
                Ui.linkButton(r.end, a.getString(R.string.search)) { a.search.searchFor(l.text) }
            }
            else -> {}
        }
        q.doneList.addView(holder, 0)
    }

    private fun setDetails(open: Boolean) {
        detailsOpen = open
        q.detailsText.visibility = if (open) View.VISIBLE else View.GONE
        q.doneList.visibility = if (open) View.GONE else View.VISIBLE
        q.details.setText(if (open) R.string.song_list else R.string.details)
        if (open) {
            val s = Runner.state.value
            q.detailsText.text = s.lines.joinToString("\n")
            shownDetails = s.added
        }
    }

    private fun copyLog() {
        val s = Runner.state.value
        val text = buildString {
            s.songs.forEach { l ->
                val mark = when (l.mark) { Mark.OK -> "✓"; Mark.SKIPPED -> "✓"; Mark.FAILED -> "✗"; Mark.HEADER -> "▸" }
                append("$mark ${l.text}")
                if (l.source.isNotEmpty()) append("  [${l.source}]")
                if (l.note.isNotEmpty()) append("  ·  ${l.note}")
                append('\n')
            }
            if (s.summary.isNotEmpty()) append(s.summary).append('\n')
            append("\n── Details ──\n")
            s.lines.forEach { append(it).append('\n') }
        }
        a.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("SEVBY log", text))
        a.note(a.getString(R.string.copied))
    }
}
