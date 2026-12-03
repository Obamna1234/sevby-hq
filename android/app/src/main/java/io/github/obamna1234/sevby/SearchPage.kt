package io.github.obamna1234.sevby

import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import androidx.lifecycle.lifecycleScope
import com.google.android.material.imageview.ShapeableImageView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Search Apple's catalogue: songs, albums and artists with covers; ▶ plays 30 seconds, + adds to the list. */
class SearchPage(private val a: MainActivity) {
    private val p = a.b.search
    private var job: Job? = null
    private val back = ArrayList<() -> Unit>()
    private val playButtons = ArrayList<Pair<Long, ImageButton>>()
    private var kind = "song"

    init {
        p.input.setOnEditorActionListener { _, id, _ ->
            if (id == EditorInfo.IME_ACTION_SEARCH || id == EditorInfo.IME_NULL) { run(); true } else false
        }
        p.kinds.addOnButtonCheckedListener { _, id, checked ->
            if (!checked) return@addOnButtonCheckedListener
            kind = when (id) { R.id.kindAlbums -> "album"; R.id.kindArtists -> "artist"; else -> "song" }
            if (p.input.text.isNotBlank()) run()
        }
        p.back.setOnClickListener { goBack() }
        p.pvStop.setOnClickListener { a.preview.stop() }
        empty(a.getString(R.string.search_intro))
    }

    fun focus() {
        p.input.requestFocus()
        p.input.post {
            a.getSystemService(InputMethodManager::class.java)?.showSoftInput(p.input, InputMethodManager.SHOW_IMPLICIT)
        }
    }

    fun searchFor(text: String) {
        a.selectTab("search")
        p.input.setText(text)
        run()
    }

    fun canGoBack() = back.isNotEmpty()

    fun goBack() {
        if (back.isEmpty()) return
        back.removeAt(back.size - 1)()
        p.back.visibility = if (back.isEmpty()) View.GONE else View.VISIBLE
    }

    private fun pushBack(restore: () -> Unit) {
        back += restore
        p.back.visibility = View.VISIBLE
    }

    private fun empty(text: String) {
        p.results.removeAllViews()
        playButtons.clear()
        Ui.emptyText(p.results, text)
    }

    private fun run() {
        val term = p.input.text.toString().trim()
        if (term.isEmpty()) return
        if (Links.kind(term).isNotEmpty()) { p.input.setText(""); a.home.linkDialog(term); return }
        a.hideKeyboard()
        back.clear()
        p.back.visibility = View.GONE
        empty(a.getString(R.string.searching))
        val k = kind
        job?.cancel()
        job = a.lifecycleScope.launch {
            val items = withContext(Dispatchers.IO) { Catalog.search(term, k) }
            val artists = if (k == "song") withContext(Dispatchers.IO) { Catalog.search(term, "artist", 6) } else emptyList()
            show(term, k, items, artists)
        }
    }

    private fun show(term: String, k: String, items: List<CatItem>, artists: List<CatItem>) {
        p.results.removeAllViews()
        playButtons.clear()
        if (items.isEmpty()) Ui.emptyText(p.results, a.getString(R.string.nothing_found, term))
        if (artists.isNotEmpty()) artistStrip(artists.take(3))
        when (k) {
            "song" -> card { box -> items.forEachIndexed { i, it -> songRow(box, it); if (i < items.size - 1) Ui.divider(box) } }
            "album" -> albumGrid(items)
            else -> card { box -> items.forEachIndexed { i, it -> artistRow(box, it); if (i < items.size - 1) Ui.divider(box) } }
        }
        // Can't find it? Add as typed.
        val row = LinearLayout(a).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        row.addView(TextView(a).apply { text = a.getString(R.string.cant_find_it); setTextColor(a.color(R.color.muted)) })
        Ui.linkButton(row, a.getString(R.string.add_as_typed, term.take(40))) {
            val n = a.home.addLines(SongList.parse(term))
            a.note(a.getString(if (n > 0) R.string.added_to_list else R.string.already_in_list), a.getString(R.string.view)) { a.selectTab("home") }
        }
        p.results.addView(row)
    }

    private fun card(fill: (LinearLayout) -> Unit) {
        val box = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(R.drawable.bg_card)
            setPadding(0, Ui.dp(a, 4f), 0, Ui.dp(a, 4f))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = Ui.dp(a, 6f) }
        }
        fill(box)
        p.results.addView(box)
    }

    private fun songRow(parent: ViewGroup, it: CatItem, number: Int? = null) {
        val sub = if (number == null) listOf(it.artist, it.album, Ui.fmtLen(it.seconds)).filter { s -> s.isNotEmpty() }.joinToString(" · ")
            else Ui.fmtLen(it.seconds)
        val r = Ui.songRow(a.layoutInflater, parent, a.covers, it.title, sub, it.cover, number)
        val play = Ui.iconButton(r.end, if (a.preview.key == it.id) R.drawable.ic_pause else R.drawable.ic_play,
            a.getString(R.string.preview), "muted") { playPreview(it) }
        playButtons += it.id to play
        lateinit var add: ImageButton
        add = Ui.iconButton(r.end, if (a.home.contains(it.line)) R.drawable.ic_check else R.drawable.ic_plus, a.getString(R.string.add),
            if (a.home.contains(it.line)) "filled" else "outline") { toggleAdd(it, add) }
    }

    private fun toggleAdd(it: CatItem, btn: ImageButton) {
        if (a.home.contains(it.line)) {
            a.home.setItems(a.home.songs().filterNot { s -> s.equals(it.line, ignoreCase = true) })
            btn.setImageResource(R.drawable.ic_plus)
            Ui.setButtonStyle(btn, "outline")
            return
        }
        a.home.addLines(listOf(it.line))
        btn.setImageResource(R.drawable.ic_check)
        Ui.setButtonStyle(btn, "filled")
        a.note(a.getString(R.string.added_song, it.title), a.getString(R.string.undo)) {
            a.home.setItems(a.home.songs().filterNot { s -> s.equals(it.line, ignoreCase = true) })
            btn.setImageResource(R.drawable.ic_plus)
            Ui.setButtonStyle(btn, "outline")
        }
    }

    private fun artistStrip(artists: List<CatItem>) {
        p.results.addView(TextView(a).apply {
            text = a.getString(R.string.artists).uppercase()
            setTextColor(a.color(R.color.muted)); textSize = 12f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            setPadding(0, Ui.dp(a, 4f), 0, Ui.dp(a, 6f))
        })
        val strip = LinearLayout(a).apply { orientation = LinearLayout.HORIZONTAL }
        for (ar in artists) {
            val col = LinearLayout(a).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER_HORIZONTAL
                layoutParams = LinearLayout.LayoutParams(Ui.dp(a, 88f), ViewGroup.LayoutParams.WRAP_CONTENT)
                setOnClickListener { openArtist(ar) }
            }
            val circle = TextView(a).apply {
                gravity = Gravity.CENTER
                setTextColor(0xFFFFFFFF.toInt()); textSize = 20f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                layoutParams = LinearLayout.LayoutParams(Ui.dp(a, 60f), Ui.dp(a, 60f))
            }
            Ui.letterTile(circle, ar.title, round = true)
            col.addView(circle)
            col.addView(TextView(a).apply {
                text = ar.title; gravity = Gravity.CENTER; maxLines = 2; textSize = 12f
                setTextColor(a.color(R.color.text))
            })
            strip.addView(col)
        }
        p.results.addView(strip)
    }

    private fun artistRow(parent: ViewGroup, ar: CatItem) {
        val r = Ui.songRow(a.layoutInflater, parent, a.covers, ar.title, ar.genre, round = true)
        r.root.setOnClickListener { openArtist(ar) }
        r.end.addView(android.widget.ImageView(a).apply {
            setImageResource(R.drawable.ic_next); setColorFilter(a.color(R.color.muted))
            layoutParams = LinearLayout.LayoutParams(Ui.dp(a, 20f), Ui.dp(a, 20f)).apply { marginEnd = Ui.dp(a, 8f) }
        })
    }

    private fun albumGrid(albums: List<CatItem>) {
        albums.take(60).chunked(2).forEach { pair ->
            val row = LinearLayout(a).apply {
                orientation = LinearLayout.HORIZONTAL
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                    .apply { topMargin = Ui.dp(a, 8f) }
            }
            pair.forEachIndexed { i, al ->
                val card = LinearLayout(a).apply {
                    orientation = LinearLayout.VERTICAL
                    setBackgroundResource(R.drawable.bg_card)
                    setPadding(Ui.dp(a, 10f), Ui.dp(a, 10f), Ui.dp(a, 10f), Ui.dp(a, 10f))
                    layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                        if (i == 0) marginEnd = Ui.dp(a, 6f) else marginStart = Ui.dp(a, 6f)
                    }
                    setOnClickListener { openAlbum(al) }
                }
                val frame = android.widget.FrameLayout(a).apply {
                    layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(a, 140f))
                }
                val letter = TextView(a).apply {
                    gravity = Gravity.CENTER; setTextColor(0xFFFFFFFF.toInt()); textSize = 28f
                    setTypeface(typeface, android.graphics.Typeface.BOLD)
                }
                Ui.letterTile(letter, al.title)
                frame.addView(letter, android.widget.FrameLayout.LayoutParams(-1, -1))
                val img = ShapeableImageView(a).apply {
                    scaleType = android.widget.ImageView.ScaleType.CENTER_CROP
                    visibility = View.GONE
                    shapeAppearanceModel = shapeAppearanceModel.toBuilder().setAllCornerSizes(Ui.dp(a, 10f).toFloat()).build()
                }
                frame.addView(img, android.widget.FrameLayout.LayoutParams(-1, -1))
                a.covers.load(al.cover, img)
                card.addView(frame)
                card.addView(TextView(a).apply {
                    text = al.title; maxLines = 2; textSize = 13.5f; setTextColor(a.color(R.color.text))
                    setTypeface(typeface, android.graphics.Typeface.BOLD); setPadding(0, Ui.dp(a, 6f), 0, 0)
                })
                card.addView(TextView(a).apply {
                    text = listOf(al.artist, al.year).filter { it.isNotEmpty() }.joinToString(" · ")
                    maxLines = 1; textSize = 12f; setTextColor(a.color(R.color.muted))
                })
                row.addView(card)
            }
            if (pair.size == 1) row.addView(View(a), LinearLayout.LayoutParams(0, 1, 1f))
            p.results.addView(row)
        }
    }

    private fun snapshot(): () -> Unit {
        val term = p.input.text.toString()
        val k = kind
        return {
            p.input.setText(term)
            kind = k
            val saved = ArrayList(back)
            run()
            back.addAll(saved)
            p.back.visibility = if (back.isEmpty()) View.GONE else View.VISIBLE
        }
    }

    private fun openArtist(ar: CatItem) {
        pushBack(snapshot())
        empty(a.getString(R.string.loading))
        a.lifecycleScope.launch {
            val albums = withContext(Dispatchers.IO) { Catalog.artistAlbums(ar.id) }
            p.results.removeAllViews()
            p.results.addView(TextView(a).apply {
                text = ar.title; textSize = 22f; setTextColor(a.color(R.color.text))
                setTypeface(typeface, android.graphics.Typeface.BOLD)
            })
            if (albums.isEmpty()) Ui.emptyText(p.results, a.getString(R.string.no_albums))
            albumGrid(albums)
        }
    }

    private fun openAlbum(al: CatItem) {
        pushBack(snapshot())
        empty(a.getString(R.string.loading))
        a.lifecycleScope.launch {
            val songs = withContext(Dispatchers.IO) { Catalog.albumTracks(al.id) }
            renderAlbum(al, songs)
        }
    }

    private fun renderAlbum(al: CatItem, songs: List<CatItem>) {
        p.results.removeAllViews()
        playButtons.clear()
        val head = LinearLayout(a).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val frame = android.widget.FrameLayout(a).apply { layoutParams = LinearLayout.LayoutParams(Ui.dp(a, 120f), Ui.dp(a, 120f)) }
        val letter = TextView(a).apply { gravity = Gravity.CENTER; setTextColor(0xFFFFFFFF.toInt()); textSize = 26f }
        Ui.letterTile(letter, al.title)
        frame.addView(letter, android.widget.FrameLayout.LayoutParams(-1, -1))
        val img = ShapeableImageView(a).apply {
            scaleType = android.widget.ImageView.ScaleType.CENTER_CROP; visibility = View.GONE
            shapeAppearanceModel = shapeAppearanceModel.toBuilder().setAllCornerSizes(Ui.dp(a, 12f).toFloat()).build()
        }
        frame.addView(img, android.widget.FrameLayout.LayoutParams(-1, -1))
        a.covers.load(al.cover, img)
        head.addView(frame)
        val txt = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(Ui.dp(a, 14f), 0, 0, 0)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        txt.addView(TextView(a).apply {
            text = (a.getString(R.string.album) + if (al.year.isNotEmpty()) " · ${al.year}" else "").uppercase()
            textSize = 11.5f; setTextColor(a.color(R.color.muted)); setTypeface(typeface, android.graphics.Typeface.BOLD)
        })
        txt.addView(TextView(a).apply {
            text = al.title; textSize = 20f; setTextColor(a.color(R.color.text)); setTypeface(typeface, android.graphics.Typeface.BOLD)
        })
        txt.addView(TextView(a).apply {
            text = al.artist; textSize = 14f; setTextColor(a.color(R.color.accent)); setTypeface(typeface, android.graphics.Typeface.BOLD)
        })
        val addAll = com.google.android.material.button.MaterialButton(a).apply {
            text = a.getString(R.string.add_all, songs.size)
            isAllCaps = false
            setIconResource(R.drawable.ic_plus)
            cornerRadius = Ui.dp(a, 20f)
            setOnClickListener {
                val lines = songs.map { s -> s.line }
                a.home.addLines(lines, SongList.safeFileName(al.title))
                a.note(a.getString(R.string.album_added, al.title, songs.size), a.getString(R.string.undo)) {
                    val drop = lines.map { it.lowercase() }.toHashSet()
                    a.home.setItems(a.home.songs().filterNot { it.lowercase() in drop })
                    renderAlbum(al, songs)
                }
                renderAlbum(al, songs)
            }
        }
        txt.addView(addAll)
        head.addView(txt)
        p.results.addView(head)
        card { box -> songs.forEachIndexed { i, s -> songRow(box, s, s.track.takeIf { it > 0 } ?: (i + 1)); if (i < songs.size - 1) Ui.divider(box) } }
    }

    // ── Previews ────────────────────────────────────────────────────────

    private fun playPreview(it: CatItem) {
        if (a.preview.key == it.id) { a.preview.stop(); return }
        p.previewCard.visibility = View.VISIBLE
        p.pvTitle.text = "${it.title} · ${it.artist}"
        p.pvKicker.text = a.getString(R.string.loading_preview)
        p.pvCover.setImageDrawable(null)
        a.covers.load(it.cover, p.pvCover)
        p.pvBar.progress = 0
        a.preview.play(it)
        tick()
    }

    private fun tick() {
        if (a.preview.key == null) return
        p.pvBar.progress = (a.preview.progress * 1000).toInt()
        if (a.preview.progress > 0f) p.pvKicker.text = a.getString(R.string.preview_time, a.preview.seconds)
        p.previewCard.postDelayed({ tick() }, 250)
    }

    fun previewChanged() {
        val key = a.preview.key
        for ((id, b) in playButtons) b.setImageResource(if (id == key) R.drawable.ic_pause else R.drawable.ic_play)
        if (key == null) {
            if (a.preview.error) p.pvKicker.text = a.getString(R.string.no_preview)
            else p.previewCard.visibility = View.GONE
        }
    }
}
