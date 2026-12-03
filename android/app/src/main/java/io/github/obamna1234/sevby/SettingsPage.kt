package io.github.obamna1234.sevby

import android.content.Intent
import android.view.View
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.widget.doAfterTextChanged
import androidx.lifecycle.lifecycleScope
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.materialswitch.MaterialSwitch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.net.HttpURLConnection
import java.net.URL

/** Settings: everything you set once (the old bottom part of the main screen, plus the new options). */
class SettingsPage(private val a: MainActivity) {
    private val s = a.b.settings
    private val prefs = a.prefs
    private var updating = false

    init {
        s.back.setOnClickListener { a.closeSettings() }
        s.modeGroup.check(if (prefs.uiMode == "simple") R.id.modeSimple else R.id.modeNormal)
        s.modeGroup.addOnButtonCheckedListener { _, id, checked ->
            if (!checked) return@addOnButtonCheckedListener
            prefs.uiMode = if (id == R.id.modeSimple) "simple" else "normal"
            applyMode()
            a.home.refreshList()
        }
        s.langChange.setOnClickListener { a.chooseLanguage() }
        s.translateOpen.setOnClickListener {
            a.home.open("https://github.com/Obamna1234/sevby-hq/issues/new?title=Translation")
        }
        s.folderChange.setOnClickListener { a.pickFolder.launch(null) }

        s.sourceGroup.check(when (prefs.source) {
            Source.BANDCAMP -> R.id.srcBandcamp
            Source.YOUTUBE -> R.id.srcYoutube
            else -> R.id.srcBoth
        })
        s.sourceGroup.addOnButtonCheckedListener { _, id, checked ->
            if (!checked) return@addOnButtonCheckedListener
            prefs.source = when (id) { R.id.srcBandcamp -> Source.BANDCAMP; R.id.srcYoutube -> Source.YOUTUBE; else -> Source.BOTH }
            a.home.showFolder()
        }
        bind(s.soundcloud, prefs.soundcloud) { prefs.soundcloud = it; a.home.showFolder() }
        bind(s.m3u, prefs.m3u) { prefs.m3u = it }
        bind(s.lyrics, prefs.lyrics) { prefs.lyrics = it }
        bind(s.evenVolume, prefs.evenVolume) { prefs.evenVolume = it }
        bind(s.wifiOnly, prefs.wifiOnly) { prefs.wifiOnly = it }
        bind(s.notifyDone, prefs.notifyDone) { prefs.notifyDone = it }
        bind(s.bcBlocked, prefs.pretendBandcampBlocked) { prefs.pretendBandcampBlocked = it }
        s.layoutGroup.check(if (prefs.layout == "artist_album") R.id.layoutArtist else R.id.layoutFlat)
        s.layoutGroup.addOnButtonCheckedListener { _, id, checked ->
            if (checked) prefs.layout = if (id == R.id.layoutArtist) "artist_album" else "flat"
        }

        s.clientId.setText(prefs.clientId)
        s.clientId.doAfterTextChanged {
            val v = it?.toString().orEmpty().trim()
            if (v != prefs.clientId) { prefs.clientId = v; prefs.spotifyRefresh = "" }
            refreshSpotify()
        }
        s.spotifySetup.setOnClickListener { a.home.spotifySetup() }
        s.chosicOpen.setOnClickListener { a.home.openChosic() }
        s.chosicSub.setText(R.string.no_client_id_sub)

        s.appCheck.setOnClickListener { checkApp() }
        s.ytCheck.setOnClickListener {
            if (a.ytdlpUpdateAvailable()) {
                s.ytSub.text = a.getString(R.string.updating)
                a.updateYtDlp { refreshYt() }
            } else {
                s.ytSub.text = a.getString(R.string.checking)
                a.lifecycleScope.launch {
                    Engine.latestYtDlp()?.let { prefs.latestYtDlp = it; prefs.lastUpdateCheck = System.currentTimeMillis() }
                    refreshYt()
                    a.home.showBanners()
                }
            }
        }
        s.testRun.setOnClickListener { testSources() }
        s.testSub.setText(R.string.test_sources_sub)
        s.helpOpen.setOnClickListener { a.startActivity(Intent(a, EngineCheckActivity::class.java)) }
        s.helpSub.setText(R.string.help_diagnostics_sub)

        s.themeGroup.check(when (prefs.theme) { "light" -> R.id.themeLight; "system" -> R.id.themeSystem; else -> R.id.themeDark })
        s.themeGroup.addOnButtonCheckedListener { _, id, checked ->
            if (!checked) return@addOnButtonCheckedListener
            val t = when (id) { R.id.themeLight -> "light"; R.id.themeSystem -> "system"; else -> "dark" }
            if (t != prefs.theme) {
                prefs.theme = t
                AppCompatDelegate.setDefaultNightMode(a.nightMode(t))
            }
        }
        applyMode()
        refreshAll()
    }

    private fun bind(sw: MaterialSwitch, value: Boolean, set: (Boolean) -> Unit) {
        sw.isChecked = value
        sw.setOnCheckedChangeListener { _, on -> set(on) }
    }

    private fun applyMode() {
        val normal = prefs.uiMode != "simple"
        for (v in listOf(s.layoutRow, s.evenRow, s.advancedGroup, s.advancedGroupTitle, s.translateRow)) {
            v.visibility = if (normal) View.VISIBLE else View.GONE
        }
    }

    fun refreshAll() {
        refreshFolder()
        refreshSpotify()
        refreshApp()
        refreshYt()
        val current = AppCompatDelegate.getApplicationLocales().toLanguageTags().ifEmpty { Languages.systemTag() }
        s.langSub.text = Languages.ALL.firstOrNull { Languages.same(it.tag, current) }?.own ?: "English"
        s.translateSub.setText(R.string.suggest_translation_sub)
    }

    fun refreshFolder() {
        val f = a.folder()
        s.folderSub.text = f?.name ?: a.getString(R.string.no_folder)
        a.home.showFolder()
    }

    private fun refreshSpotify() {
        s.spotifySub.setText(if (prefs.clientId.isEmpty()) R.string.client_id_needed else R.string.client_id_set)
    }

    fun refreshApp() {
        val cur = AppUpdate.currentVersion(a)
        val rel = AppUpdate.available(a, prefs)
        if (rel != null) {
            s.appSub.text = a.getString(R.string.version_available, rel.version, cur)
            s.appSub.setTextColor(a.color(R.color.accent))
            s.appCheck.text = a.getString(R.string.update_now)
            s.appCheck.setOnClickListener { offerAppUpdate(rel) }
        } else {
            s.appSub.text = cur + if (prefs.lastAppCheck > 0) " · " + a.getString(R.string.up_to_date) else ""
            s.appSub.setTextColor(a.color(R.color.muted))
            s.appCheck.text = a.getString(R.string.check)
            s.appCheck.setOnClickListener { checkApp() }
        }
    }

    fun refreshYt() {
        val cur = a.installedVersion
        if (a.ytdlpUpdateAvailable()) {
            s.ytSub.text = a.getString(R.string.version_available, prefs.latestYtDlp, cur)
            s.ytSub.setTextColor(a.color(R.color.accent))
            s.ytCheck.text = a.getString(R.string.update_now)
        } else {
            s.ytSub.text = cur.ifEmpty { "…" } + if (prefs.latestYtDlp.isNotEmpty()) " · " + a.getString(R.string.checked_daily) else ""
            s.ytSub.setTextColor(a.color(R.color.muted))
            s.ytCheck.text = a.getString(R.string.check)
        }
    }

    private fun checkApp() {
        s.appSub.text = a.getString(R.string.checking)
        a.lifecycleScope.launch {
            val rel = AppUpdate.checkDaily(a, prefs, force = true)
            refreshApp()
            a.home.showBanners()
            if (rel != null) offerAppUpdate(rel) else a.note(a.getString(R.string.app_up_to_date))
        }
    }

    /** What's new + one button: download inside the app, check it, and hand it to Android's installer. */
    fun offerAppUpdate(rel: AppRelease) {
        val running = Runner.state.value.running
        MaterialAlertDialogBuilder(a)
            .setTitle(a.getString(R.string.update_title, rel.version))
            .setMessage(a.getString(R.string.update_body) + if (running) "\n\n" + a.getString(R.string.update_running) else "")
            .setPositiveButton(R.string.update_now) { _, _ -> installUpdate(rel) }
            .setNeutralButton(R.string.see_whats_new) { _, _ -> a.home.open(rel.pageUrl) }
            .setNegativeButton(R.string.later, null)
            .show()
    }

    private fun installUpdate(rel: AppRelease) {
        if (rel.sumsUrl.isEmpty()) {           // older releases: the browser downloads it
            if (!AppUpdate.open(a, rel.apkUrl)) a.toast(a.getString(R.string.no_browser))
            return
        }
        if (!AppInstaller.canInstall(a)) {
            MaterialAlertDialogBuilder(a)
                .setTitle(R.string.allow_install_title)
                .setMessage(R.string.allow_install_body)
                .setPositiveButton(R.string.open_settings) { _, _ -> AppInstaller.askPermission(a) }
                .setNegativeButton(R.string.cancel, null)
                .show()
            return
        }
        if (updating) return          // a second tap while it downloads does nothing
        updating = true
        s.appSub.text = a.getString(R.string.downloading_update, 0)
        a.lifecycleScope.launch {
          try {
            val (apk, err) = AppInstaller.download(a, rel) { f ->
                a.runOnUiThread { s.appSub.text = a.getString(R.string.downloading_update, (f * 100).toInt()) }
            }
            if (apk == null) {
                s.appSub.text = err
                s.appSub.setTextColor(a.color(R.color.error))
                MaterialAlertDialogBuilder(a).setTitle(R.string.update_not_installed).setMessage(err)
                    .setPositiveButton(R.string.open_website) { _, _ -> a.home.open(rel.pageUrl) }
                    .setNegativeButton(R.string.cancel, null).show()
                return@launch
            }
            s.appSub.text = a.getString(R.string.installing)
            AppInstaller.install(a, apk)?.let { a.toast(a.getString(R.string.update_failed, it)) }
          } finally {
            updating = false
          }
        }
    }

    /** Live check of every place SEVBY looks. */
    private fun testSources() {
        s.testSub.text = a.getString(R.string.testing)
        s.testSub.setTextColor(a.color(R.color.muted))
        a.lifecycleScope.launch {
            val lines = mutableListOf<Pair<String, Boolean>>()
            val bc = withContext(Dispatchers.IO) {
                runCatching {
                    val c = (URL("https://bandcamp.com/").openConnection() as HttpURLConnection).apply {
                        connectTimeout = 10_000; readTimeout = 10_000; setRequestProperty("User-Agent", "Mozilla/5.0")
                    }
                    try { c.responseCode in 200..399 } finally { c.disconnect() }
                }.getOrDefault(false)
            }
            lines += "Bandcamp" to bc
            val yt = Engine.run(listOf("-J", "--flat-playlist", "--no-warnings", "ytsearch2:Kataklysm The Black Sheep"))
            lines += "YouTube" to (yt.ok && "\"entries\"" in yt.out)
            val sc = Engine.run(listOf("-J", "--flat-playlist", "--no-warnings", "scsearch2:lofi hip hop"))
            lines += "SoundCloud" to (sc.ok && "\"entries\"" in sc.out)
            val it = withContext(Dispatchers.IO) { Catalog.search("Kataklysm Black Sheep", "song", 3) }
            lines += "Apple Music" to it.isNotEmpty()
            val bad = lines.any { !it.second }
            s.testSub.text = lines.joinToString("\n") { (n, ok) -> (if (ok) "✓ " else "✗ ") + n } +
                if (bad) "\n" + a.getString(R.string.test_tip) else ""
            s.testSub.setTextColor(a.color(if (bad) R.color.error else R.color.accent))
        }
    }
}
