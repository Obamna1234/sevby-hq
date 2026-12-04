package io.github.obamna1234.sevby

import android.Manifest
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import android.view.Gravity
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.ContextCompat
import androidx.core.os.LocaleListCompat
import androidx.documentfile.provider.DocumentFile
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import io.github.obamna1234.sevby.databinding.ActivityMainBinding
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * The app's one screen: Home, Search, Queue and Saved as bottom tabs, Settings from the gear.
 * The downloads run in [DownloadService]; the pages only show [Runner.state], so the app can be
 * closed and reopened while a run continues in the background.
 */
class MainActivity : AppCompatActivity() {

    lateinit var b: ActivityMainBinding
    lateinit var prefs: Prefs
    lateinit var covers: Covers
    lateinit var preview: Preview
    var installedVersion = ""

    lateinit var home: HomePage
    lateinit var search: SearchPage
    lateinit var queue: QueuePage
    lateinit var saved: SavedPage
    lateinit var settings: SettingsPage
    private var page = "home"
    private var previousPage = "home"

    private val pickTxt = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) loadTxt(uri)
    }
    val pickFolder = registerForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) setFolder(uri)
    }
    private var exportText = ""
    private val saveFailed = registerForActivityResult(ActivityResultContracts.CreateDocument("text/plain")) { uri ->
        if (uri != null) runCatching {
            contentResolver.openOutputStream(uri)?.use { it.write(exportText.toByteArray()) }
            toast(getString(R.string.saved_failed_list))
        }.onFailure { toast(it.message ?: "") }
    }

    /** Asked once, on the first Start: needed to show the progress notification (Android 13+). */
    private var afterPermission: (() -> Unit)? = null
    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (!granted) toast(getString(R.string.notifications_off))
        afterPermission?.invoke()
        afterPermission = null
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        prefs = Prefs(this)
        prefs.uiMode = prefs.uiMode          // decide Simple / Normal once, before anything else is saved
        AppCompatDelegate.setDefaultNightMode(nightMode(prefs.theme))
        super.onCreate(savedInstanceState)
        b = ActivityMainBinding.inflate(layoutInflater)
        setContentView(b.root)
        covers = Covers(this)
        preview = Preview { runOnUiThread { search.previewChanged() } }

        home = HomePage(this)
        search = SearchPage(this)
        queue = QueuePage(this)
        saved = SavedPage(this)
        settings = SettingsPage(this)

        b.nav.setOnItemSelectedListener { item ->
            when (item.itemId) {
                R.id.nav_home -> showPage("home")
                R.id.nav_search -> showPage("search")
                R.id.nav_queue -> showPage("queue")
                R.id.nav_saved -> showPage("saved")
            }
            true
        }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                when {
                    page == "search" && search.canGoBack() -> search.goBack()
                    page != "home" -> selectTab("home")
                    else -> { isEnabled = false; onBackPressedDispatcher.onBackPressed() }
                }
            }
        })

        // Show the background run, live.
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                Runner.state.collect { s ->
                    queue.render(s)
                    home.renderRun(s)
                }
            }
        }
        lifecycleScope.launch {
            AppUpdate.checkDaily(this@MainActivity, prefs)
            home.showBanners()
            settings.refreshApp()
        }
        if (!prefs.languageChosen) b.root.post { chooseLanguage(firstRun = true) }
        // Only a fresh share: not after Android restores the app, nor when it's reopened from Recents.
        if (savedInstanceState == null && (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) == 0) handleShare(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleShare(intent)
    }

    /** "Share" a playlist link or a song list to SEVBY from another app. */
    private fun handleShare(intent: Intent?) {
        if (intent?.action != Intent.ACTION_SEND) return
        val text = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim().orEmpty()
        // Handle a share once: rotating the phone or coming back must not add the same songs again.
        intent.action = null
        intent.removeExtra(Intent.EXTRA_TEXT)
        if (text.isEmpty()) return
        val link = AppleMusicData.findLink(text) ?: Regex("""https://open\.spotify\.com/\S+""").find(text)?.value
        if (link != null && Links.kind(link).isNotEmpty()) home.linkDialog(link) else home.addLines(SongList.parse(text))
    }

    override fun onResume() {
        super.onResume()
        if (!Runner.state.value.running) refreshEngineStatus()
        settings.refreshFolder()
    }

    override fun onStop() {
        super.onStop()
        preview.stop()
    }

    // ── Pages ───────────────────────────────────────────────────────────

    fun selectTab(p: String) {
        when (p) {
            "home" -> b.nav.selectedItemId = R.id.nav_home
            "search" -> b.nav.selectedItemId = R.id.nav_search
            "queue" -> b.nav.selectedItemId = R.id.nav_queue
            "saved" -> b.nav.selectedItemId = R.id.nav_saved
            else -> showPage(p)
        }
    }

    fun showPage(p: String) {
        if (p != page) previousPage = page
        page = p
        b.home.root.visibility = if (p == "home") View.VISIBLE else View.GONE
        b.search.root.visibility = if (p == "search") View.VISIBLE else View.GONE
        b.queue.root.visibility = if (p == "queue") View.VISIBLE else View.GONE
        b.saved.root.visibility = if (p == "saved") View.VISIBLE else View.GONE
        b.settings.root.visibility = if (p == "settings") View.VISIBLE else View.GONE
        if (p != "search") hideKeyboard()
        if (p == "saved") saved.refresh()
        if (p == "settings") settings.refreshAll()
        if (p == "home") home.refreshList()
    }

    fun closeSettings() = selectTab(previousPage.takeIf { it != "settings" } ?: "home")

    fun hideKeyboard() {
        val imm = getSystemService(InputMethodManager::class.java)
        imm?.hideSoftInputFromWindow(b.root.windowToken, 0)
    }

    // ── Messages ────────────────────────────────────────────────────────

    fun toast(s: String) = Toast.makeText(this, s, Toast.LENGTH_LONG).show()

    private val hideToast = Runnable { b.toast.visibility = View.GONE }

    /** A short message at the bottom, with an optional action (Undo / View). */
    fun note(text: String, action: String? = null, run: (() -> Unit)? = null) {
        b.toastText.text = text
        if (action != null && run != null) {
            b.toastAction.visibility = View.VISIBLE
            b.toastAction.text = action
            b.toastAction.setOnClickListener { b.toast.visibility = View.GONE; run() }
        } else {
            b.toastAction.visibility = View.GONE
        }
        b.toast.visibility = View.VISIBLE
        b.toast.removeCallbacks(hideToast)
        b.toast.postDelayed(hideToast, 4500)
    }

    fun color(id: Int) = ContextCompat.getColor(this, id)

    // ── Engine version ──────────────────────────────────────────────────

    fun refreshEngineStatus() {
        lifecycleScope.launch {
            try {
                Engine.init(this@MainActivity)
                val v = Engine.run("--version")
                if (!v.ok) {
                    home.setStatus(getString(if (Engine.wrongApk(this@MainActivity) != null) R.string.status_wrong_apk else R.string.status_engine_problem), false)
                    return@launch
                }
                installedVersion = v.out.trim()
                val now = System.currentTimeMillis()
                if (now - prefs.lastUpdateCheck > DAY_MS) {
                    Engine.latestYtDlp()?.let {
                        prefs.latestYtDlp = it
                        prefs.lastUpdateCheck = now
                    }
                }
                if (!Runner.state.value.running) home.setStatus(getString(R.string.status_ready), true)
                home.showBanners()
                settings.refreshYt()
            } catch (e: Exception) {
                home.setStatus(getString(R.string.status_engine_problem), false)
            }
        }
    }

    fun ytdlpUpdateAvailable(): Boolean {
        val latest = prefs.latestYtDlp
        return latest.isNotEmpty() && installedVersion.isNotEmpty() && Engine.isNewer(latest, installedVersion)
    }

    fun updateYtDlp(done: () -> Unit = {}) {
        if (Runner.state.value.running) {
            toast(getString(R.string.wait_until_finished))
            return
        }
        lifecycleScope.launch {
            val msg = Engine.updateYtDlp(this@MainActivity)
            toast("yt-dlp: $msg")
            refreshEngineStatus()
            done()
        }
    }

    // ── Files and folder ────────────────────────────────────────────────

    fun importFile() = pickTxt.launch(arrayOf("text/*", "application/csv", "application/vnd.ms-excel", "audio/x-mpegurl",
        "audio/mpegurl", "application/vnd.apple.mpegurl", "application/octet-stream"))

    fun exportFailed(songs: List<String>) {
        if (songs.isEmpty()) { note(getString(R.string.no_failed)); return }
        exportText = Links.failedText(songs)
        saveFailed.launch("SEVBY failed songs.txt")
    }

    private fun loadTxt(uri: Uri) {
        lifecycleScope.launch {
            val name = runCatching { displayName(uri) }.getOrNull() ?: "Song list.txt"
            val text = try {
                withContext(Dispatchers.IO) {
                    contentResolver.openInputStream(uri)!!.use { input ->
                        val bytes = input.readNBytesCompat(MAX_IMPORT_BYTES + 1)
                        if (bytes.size > MAX_IMPORT_BYTES) throw java.io.IOException(getString(R.string.file_too_big))
                        SongList.decode(bytes)
                    }
                }
            } catch (e: Exception) {
                toast(getString(R.string.could_not_read, name, e.message ?: ""))
                return@launch
            }
            val songs = SongList.fromExport(text) ?: SongList.parse(text)
            val n = home.addLines(songs, SongList.safeFileName(name.substringBeforeLast('.')))
            selectTab("home")
            note(resources.getQuantityString(R.plurals.songs_added_from, n, n, name))
        }
    }

    private fun displayName(uri: Uri): String? =
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        }

    private fun setFolder(uri: Uri) {
        val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        try {
            contentResolver.takePersistableUriPermission(uri, flags)
        } catch (e: SecurityException) {
            toast(getString(R.string.folder_not_allowed))
            return
        }
        prefs.folderUri?.let { old ->
            if (old != uri.toString()) runCatching { contentResolver.releasePersistableUriPermission(Uri.parse(old), flags) }
        }
        prefs.folderUri = uri.toString()
        home.showFolder()
        settings.refreshFolder()
    }

    /** The chosen folder, if SEVBY still has permission to write there. */
    fun folder(): DocumentFile? {
        val s = prefs.folderUri ?: return null
        val uri = Uri.parse(s)
        val held = contentResolver.persistedUriPermissions.any { it.uri == uri && it.isWritePermission }
        if (!held) return null
        return DocumentFile.fromTreeUri(this, uri)?.takeIf { it.canWrite() }
    }

    fun clipboardText(): String =
        (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).primaryClip
            ?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()

    // ── Running ─────────────────────────────────────────────────────────

    fun launchRun(items: List<QueueItem>, fromQueue: Boolean = false) {
        if (folder() == null) {
            toast(getString(R.string.choose_folder_first))
            pickFolder.launch(null)
            return
        }
        if (!Engine.ready) { toast(getString(R.string.engine_starting)); return }
        preview.stop()
        val go = {
            if (Runner.start(this, Job(items, prefs.folderUri!!, prefs.source, fromQueue))) {
                prefs.resume = emptyList()
                val songsTotal = items.sumOf { it.songs.size }
                Runner.log("$songsTotal songs in ${items.size} list(s) → ${folder()?.name}")
                Runner.log("────────────────────────")
                selectTab("queue")
            }
        }
        val needAsk = Build.VERSION.SDK_INT >= 33 && !prefs.askedNotifications &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        if (needAsk) {
            prefs.askedNotifications = true
            afterPermission = go
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            go()
        }
    }

    fun retryFailed() {
        val items = prefs.failed
        if (items.isEmpty() || Runner.state.value.running) return
        launchRun(items)
    }

    /** One failed song, downloaded from a link the user picked. */
    fun fixWithLink(song: String) {
        if (Runner.state.value.running) { note(getString(R.string.wait_until_finished)); return }
        val pad = Ui.dp(this, 20f)
        val input = EditText(this).apply {
            hint = "https://www.youtube.com/watch?v=…"
            setSingleLine()
            clipboardText().trim().takeIf { Links.source(it).isNotEmpty() }?.let { setText(it) }
        }
        val status = TextView(this).apply { setTextColor(color(R.color.error)); textSize = 13f }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad / 2, pad, 0)
            addView(input)
            addView(status)
        }
        val dlg = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.paste_link_title)
            .setMessage(getString(R.string.paste_link_body, song))
            .setView(box)
            .setPositiveButton(R.string.download, null)
            .setNegativeButton(R.string.cancel, null)
            .create()
        dlg.setOnShowListener {
            dlg.getButton(android.content.DialogInterface.BUTTON_POSITIVE).setOnClickListener {
                val url = input.text.toString().trim()
                if (Links.source(url).isEmpty()) {
                    status.text = getString(R.string.only_links)
                    return@setOnClickListener
                }
                dlg.dismiss()
                val sub = prefs.failed.firstOrNull { song in it.songs }?.subfolder
                prefs.failed = prefs.failed.map { it.copy(songs = it.songs - song) }.filter { it.songs.isNotEmpty() }
                launchRun(listOf(QueueItem(song, listOf(song), sub, link = url)))
            }
        }
        dlg.show()
    }

    // ── Language and theme ──────────────────────────────────────────────

    fun chooseLanguage(firstRun: Boolean = false) {
        val current = AppCompatDelegate.getApplicationLocales().toLanguageTags().ifEmpty { Languages.systemTag() }
        val list = Languages.ALL.sortedBy { if (Languages.same(it.tag, current)) 0 else 1 }
        // \u200E + isolate: every row reads "own name · English name", left to right, even for Hebrew / Arabic.
        val names = list.map { if (it.own == it.english) it.own else "\u200E\u2068${it.own}\u2069  ·  ${it.english}" }.toTypedArray()
        var picked = list.indexOfFirst { Languages.same(it.tag, current) }.coerceAtLeast(0)
        val dlg = MaterialAlertDialogBuilder(this)
            .setTitle(if (Languages.same(current, "en")) "Language" else "${getString(R.string.language)} · Language")
            .setSingleChoiceItems(names, picked) { _, which -> picked = which }
            .setPositiveButton(android.R.string.ok) { _, _ ->
                prefs.languageChosen = true
                val tag = list[picked].tag
                if (!Languages.same(tag, current) || firstRun) {
                    AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(tag))
                }
            }
        if (!firstRun) dlg.setNegativeButton(R.string.cancel, null) else dlg.setCancelable(false)
        dlg.show()
    }

    fun nightMode(theme: String) = when (theme) {
        "light" -> AppCompatDelegate.MODE_NIGHT_NO
        "system" -> AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM
        else -> AppCompatDelegate.MODE_NIGHT_YES
    }

    companion object {
        const val DAY_MS = 24 * 60 * 60 * 1000L
        const val CHOSIC_URL = "https://www.chosic.com/spotify-playlist-exporter/"
        private const val MAX_IMPORT_BYTES = 5 * 1024 * 1024
    }
}

/** Reads at most [limit] bytes (InputStream.readNBytes needs Android 13). */
fun java.io.InputStream.readNBytesCompat(limit: Int): ByteArray {
    val out = java.io.ByteArrayOutputStream()
    val buf = ByteArray(64 * 1024)
    while (out.size() < limit) {
        val n = read(buf, 0, minOf(buf.size, limit - out.size()))
        if (n < 0) break
        out.write(buf, 0, n)
    }
    return out.toByteArray()
}

/** Right-aligned container for a row's buttons. */
fun LinearLayout.endGravity(): LinearLayout = apply { gravity = Gravity.END or Gravity.CENTER_VERTICAL }
