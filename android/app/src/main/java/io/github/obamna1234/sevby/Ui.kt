package io.github.obamna1234.sevby

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.drawable.GradientDrawable
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.os.Handler
import android.os.Looper
import android.util.LruCache
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat
import io.github.obamna1234.sevby.databinding.RowSongBinding
import java.io.File
import java.net.HttpURLConnection
import java.security.MessageDigest
import java.util.concurrent.Executors

/** Small building blocks shared by the pages. */
object Ui {
    private val TILE = intArrayOf(
        0xFFC0392B.toInt(), 0xFF3B3FB0.toInt(), 0xFF8E2A8E.toInt(), 0xFF1A6FB0.toInt(),
        0xFF1F8A4C.toInt(), 0xFF9A6A00.toInt(), 0xFF6B6B6B.toInt(), 0xFFB04A1A.toInt(),
    )

    fun dp(c: Context, v: Float): Int = (v * c.resources.displayMetrics.density + 0.5f).toInt()
    fun color(c: Context, id: Int) = ContextCompat.getColor(c, id)

    fun letterOf(text: String): String =
        text.replace(Regex("""^(the|a|an)\s+""", RegexOption.IGNORE_CASE), "").trim().take(1).uppercase().ifEmpty { "?" }

    fun tileColour(text: String): Int = TILE[(text.sumOf { it.code }) % TILE.size]

    /** A letter square (or circle) in the song's colour, until the real cover arrives. */
    fun letterTile(v: TextView, text: String, round: Boolean = false) {
        v.text = letterOf(text)
        v.background = GradientDrawable().apply {
            setColor(tileColour(text))
            if (round) shape = GradientDrawable.OVAL else cornerRadius = dp(v.context, 10f).toFloat()
        }
    }

    /** A song row: cover (letter until the picture loads), title, small grey line, and room for buttons. */
    fun songRow(inflater: LayoutInflater, parent: ViewGroup, covers: Covers, title: String, sub: String,
                cover: String = "", number: Int? = null, round: Boolean = false): RowSongBinding {
        val r = RowSongBinding.inflate(inflater, parent, false)
        r.title.text = title
        r.sub.text = sub
        r.sub.visibility = if (sub.isEmpty()) View.GONE else View.VISIBLE
        if (number != null) {
            r.number.visibility = View.VISIBLE
            r.number.text = "$number"
            r.coverBox.visibility = View.GONE
        } else {
            letterTile(r.letter, title, round)
            if (cover.isNotEmpty() && !round) covers.load(cover, r.cover)
        }
        parent.addView(r.root)
        return r
    }

    fun divider(parent: ViewGroup) {
        val c = parent.context
        parent.addView(View(c).apply {
            setBackgroundColor(color(c, R.color.border))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(c, 1f)).apply {
                marginStart = dp(c, 14f); marginEnd = dp(c, 14f)
            }
        })
    }

    /** "Bandcamp" / "YouTube" / "SoundCloud" badge, or a grey / green / red chip. */
    fun chip(parent: ViewGroup, text: String, kind: String = "muted"): TextView {
        val c = parent.context
        val (bg, fg) = when (kind) {
            "Bandcamp" -> R.drawable.bg_badge_bc to R.color.badge_bc
            "YouTube" -> R.drawable.bg_badge_yt to R.color.badge_yt
            "SoundCloud" -> R.drawable.bg_badge_sc to R.color.badge_sc
            "ok" -> R.drawable.bg_pill_ok to R.color.accent
            "err" -> R.drawable.bg_badge_yt to R.color.error
            else -> R.drawable.bg_pill_muted to R.color.muted
        }
        val t = TextView(c).apply {
            this.text = text
            textSize = 11f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            setTextColor(color(c, fg))
            setBackgroundResource(bg)
            setPadding(dp(c, 8f), dp(c, 3f), dp(c, 8f), dp(c, 3f))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { marginStart = dp(c, 6f); marginEnd = dp(c, 4f) }
        }
        parent.addView(t)
        return t
    }

    /** A round icon button (play, plus, close…). filled = accent circle. */
    fun iconButton(parent: ViewGroup, icon: Int, desc: String, style: String = "outline", onClick: () -> Unit): ImageButton {
        val c = parent.context
        val b = ImageButton(c).apply {
            setImageResource(icon)
            contentDescription = desc
            scaleType = ImageView.ScaleType.CENTER_INSIDE
            val pad = dp(c, 8f)
            setPadding(pad, pad, pad, pad)
            setButtonStyle(this, style)
            layoutParams = LinearLayout.LayoutParams(dp(c, 40f), dp(c, 40f)).apply { marginStart = dp(c, 6f) }
            setOnClickListener { onClick() }
        }
        parent.addView(b)
        return b
    }

    fun setButtonStyle(b: ImageButton, style: String) {
        val c = b.context
        when (style) {
            "filled" -> { b.setBackgroundResource(R.drawable.bg_round_filled); b.setColorFilter(color(c, R.color.on_accent)) }
            "outline" -> { b.setBackgroundResource(R.drawable.bg_round_outline); b.setColorFilter(color(c, R.color.accent)) }
            "muted" -> { b.setBackgroundResource(R.drawable.bg_round_muted); b.setColorFilter(color(c, R.color.text)) }
            else -> {
                val tv = android.util.TypedValue()
                c.theme.resolveAttribute(android.R.attr.selectableItemBackgroundBorderless, tv, true)
                b.setBackgroundResource(tv.resourceId)
                b.setColorFilter(color(c, R.color.muted))
            }
        }
    }

    /** A small accent text button. */
    fun linkButton(parent: ViewGroup, text: String, red: Boolean = false, onClick: () -> Unit): TextView {
        val c = parent.context
        val t = TextView(c).apply {
            this.text = text
            textSize = 13.5f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            setTextColor(color(c, if (red) R.color.error else R.color.accent))
            gravity = Gravity.CENTER
            minHeight = dp(c, 40f)
            setPadding(dp(c, 10f), 0, dp(c, 10f), 0)
            val tv = android.util.TypedValue()
            c.theme.resolveAttribute(android.R.attr.selectableItemBackground, tv, true)
            setBackgroundResource(tv.resourceId)
            setOnClickListener { onClick() }
        }
        parent.addView(t)
        return t
    }

    fun emptyText(parent: ViewGroup, text: String) {
        val c = parent.context
        parent.addView(TextView(c).apply {
            this.text = text
            setTextColor(color(c, R.color.muted))
            gravity = Gravity.CENTER
            textSize = 14f
            setPadding(dp(c, 20f), dp(c, 28f), dp(c, 20f), dp(c, 28f))
        })
    }

    fun fmtLen(sec: Int): String = if (sec <= 0) "" else "%d:%02d".format(sec / 60, sec % 60)
}

/**
 * Album covers: downloaded once (https, Apple / Bandcamp / Deezer image servers only, at most 4 MB),
 * kept in memory and in the app's cache folder.
 */
class Covers(context: Context) {
    private val dir = File(context.cacheDir, "covers").apply { mkdirs() }
    private val mem = object : LruCache<String, Bitmap>(16 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Bitmap) = value.byteCount
    }
    private val pool = Executors.newFixedThreadPool(3)
    private val main = Handler(Looper.getMainLooper())

    fun load(url: String, into: ImageView) {
        if (!Links.hostOk(url, Links.COVER_HOSTS)) return
        into.tag = url
        mem.get(url)?.let { show(into, it); return }
        pool.execute {
            val bmp = fetch(url) ?: return@execute
            mem.put(url, bmp)
            main.post { if (into.tag == url) show(into, bmp) }
        }
    }

    private fun show(v: ImageView, b: Bitmap) {
        v.setImageBitmap(b)
        v.visibility = View.VISIBLE
    }

    private fun fetch(url: String): Bitmap? = runCatching {
        val name = MessageDigest.getInstance("SHA-1").digest(url.toByteArray()).joinToString("") { "%02x".format(it) }
        val f = File(dir, "$name.img")
        val bytes = if (f.isFile) f.readBytes() else {
            val con = Net.open(url, Net.ARTWORK_HOSTS) {
                connectTimeout = 10_000; readTimeout = 15_000
                setRequestProperty("User-Agent", "SEVBY (Android)")
            }
            try {
                if (con.responseCode != 200) return null
                val data = con.inputStream.use { it.readNBytesUpTo(MAX_BYTES + 1) }
                if (data.size > MAX_BYTES || !Net.looksLikeImage(data)) return null
                data.also { runCatching { f.writeBytes(it) } }
            } finally {
                con.disconnect()
            }
        }
        val opts = BitmapFactory.Options().apply { inSampleSize = 1 }
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        while (bounds.outWidth / (opts.inSampleSize * 2) >= 300) opts.inSampleSize *= 2
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
    }.getOrNull()

    private fun java.io.InputStream.readNBytesUpTo(limit: Int): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        val buf = ByteArray(32 * 1024)
        while (out.size() < limit) {
            val n = read(buf, 0, minOf(buf.size, limit - out.size()))
            if (n < 0) break
            out.write(buf, 0, n)
        }
        return out.toByteArray()
    }

    companion object { private const val MAX_BYTES = 4 * 1024 * 1024 }
}

/** One 30-second preview at a time (Apple's preview, else Deezer's). */
class Preview(private val onChange: () -> Unit) {
    private var player: MediaPlayer? = null
    var key: Long? = null
        private set
    var error = false
        private set
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()

    val progress: Float
        get() = runCatching { player?.let { if (it.duration > 0) it.currentPosition.toFloat() / it.duration else 0f } ?: 0f }.getOrDefault(0f)
    val seconds: Int get() = runCatching { (player?.currentPosition ?: 0) / 1000 }.getOrDefault(0)

    fun play(item: CatItem) {
        stop()
        key = item.id
        error = false
        onChange()
        val want = item.id
        io.execute {
            val url = item.preview.takeIf { Links.hostOk(it, Links.PREVIEW_HOSTS) }
                ?: Catalog.deezerPreview(item.artist, item.title).takeIf { it.isNotEmpty() }
            val safe = url?.takeIf { runCatching { Net.check(it) }.isSuccess }
            main.post {
                if (key != want) return@post
                if (safe == null) { fail(); return@post }
                try {
                    val mp = MediaPlayer()
                    mp.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                    mp.setDataSource(safe)
                    mp.setOnPreparedListener { if (key == want) { it.start(); onChange() } }
                    mp.setOnCompletionListener { if (key == want) { stop() } }
                    mp.setOnErrorListener { _, _, _ -> if (key == want) fail(); true }
                    mp.prepareAsync()
                    player = mp
                } catch (e: Exception) {
                    fail()
                }
            }
        }
    }

    private fun fail() {
        release()
        error = true
        key = null
        onChange()
    }

    fun stop() {
        release()
        key = null
        onChange()
    }

    private fun release() {
        player?.let { runCatching { it.stop() }; runCatching { it.release() } }
        player = null
    }
}
