package io.github.obamna1234.sevby

import org.json.JSONArray

/** A newer SEVBY for Android release on GitHub. */
data class AppRelease(val version: String, val apkUrl: String, val pageUrl: String, val sumsUrl: String = "", val size: Long = 0L)

/**
 * Pure logic for the "new SEVBY version" check: pick the newest android-v… release from the
 * GitHub releases list and the APK that fits this phone. No Android, so it can be tested on its own.
 */
object AppUpdateData {

    const val TAG_PREFIX = "android-v"

    /**
     * Release tags that can carry the APK: the all-OS releases (`v1.0.4`, desktop + APK together) and
     * the older Android-only ones (`android-v1.0.0-beta.5`). Null for any other tag.
     */
    fun versionOf(tag: String): String? = when {
        tag.startsWith(TAG_PREFIX) -> tag.removePrefix(TAG_PREFIX)
        tag.length > 1 && tag[0] == 'v' && tag[1].isDigit() -> tag.substring(1)
        else -> null
    }

    /**
     * The newest non-draft release in [json] (GitHub's /releases list) that has APKs, with the APK for
     * the first ABI in [abis] that has one (else the universal APK). Null if there is none.
     * Desktop-only releases (no APK attached) are skipped.
     */
    fun newest(json: String, abis: List<String>): AppRelease? {
        val arr = runCatching { JSONArray(json) }.getOrNull() ?: return null
        var best: AppRelease? = null
        for (i in 0 until arr.length()) {
            val r = arr.optJSONObject(i) ?: continue
            if (r.optBoolean("draft")) continue
            val version = versionOf(r.optString("tag_name")) ?: continue
            val assets = r.optJSONArray("assets") ?: continue
            val apks = (0 until assets.length()).mapNotNull { assets.optJSONObject(it) }
                .filter { it.optString("name").endsWith(".apk") }
            // Prefer the APK named for this release's version, then any for this phone, then universal.
            fun named(suffix: String) = apks.firstOrNull { it.optString("name").endsWith("-$version-$suffix.apk") }
                ?: apks.firstOrNull { it.optString("name").endsWith("-$suffix.apk") }
            val pick = abis.firstNotNullOfOrNull { named(it) } ?: named("universal")
                ?: continue                                    // release without APKs yet (still building)
            val apkUrl = pick.optString("browser_download_url")
            val page = r.optString("html_url")
            if (!isGitHubDownload(apkUrl) || !page.startsWith("https://github.com/")) continue
            val sums = (0 until assets.length()).mapNotNull { assets.optJSONObject(it) }
                .firstOrNull { it.optString("name") == "SHA256SUMS.txt" }?.optString("browser_download_url").orEmpty()
                .takeIf { isGitHubDownload(it) }.orEmpty()
            val rel = AppRelease(version, apkUrl, page, sums, pick.optLong("size", 0L))
            if (best == null || isNewer(rel.version, best.version)) best = rel
        }
        return best
    }

    /** The SHA-256 for [fileName] in a SHA256SUMS.txt file ("<hash>  <name>" lines), or null. */
    fun sumFor(sums: String, fileName: String): String? = sums.lineSequence()
        .map { it.trim().split(Regex("""\s+""")) }
        .firstOrNull { it.size >= 2 && it.last().removePrefix("*") == fileName && Regex("[0-9a-fA-F]{64}").matches(it[0]) }
        ?.get(0)?.lowercase()

    /** This app's own GitHub releases: nothing else is ever offered or downloaded as an update. */
    const val RELEASE_DL = "https://github.com/Obamna1234/sevby-hq/releases/download/"

    /** Only this repo's release downloads over https are ever offered as an update. */
    fun isGitHubDownload(url: String): Boolean =
        url.startsWith(RELEASE_DL) && ".." !in url && url.none { it.isWhitespace() || it == '%' || it == '\\' }

    /**
     * True if version [a] is newer than [b]. Numbers compare as numbers ("0.10.0" > "0.9.2"), and a
     * finished version beats its test builds: 0.2.0 > 0.2.0-rc > 0.2.0-beta.2 > 0.2.0-beta > 0.2.0-dev.5.
     */
    fun isNewer(a: String, b: String): Boolean = compare(a, b) > 0

    fun compare(a: String, b: String): Int {
        val (coreA, preA) = split(a)
        val (coreB, preB) = split(b)
        for (i in 0 until maxOf(coreA.size, coreB.size)) {
            val c = coreA.getOrElse(i) { 0 }.compareTo(coreB.getOrElse(i) { 0 })
            if (c != 0) return c
        }
        if (preA.isEmpty() && preB.isEmpty()) return 0
        if (preA.isEmpty()) return 1                               // a finished version beats its test builds
        if (preB.isEmpty()) return -1
        for (i in 0 until maxOf(preA.size, preB.size)) {
            val x = preA.getOrNull(i) ?: return -1
            val y = preB.getOrNull(i) ?: return 1
            val c = partCompare(x, y)
            if (c != 0) return c
        }
        return 0
    }

    private val WORD_RANK = mapOf("dev" to 0, "alpha" to 1, "beta" to 2, "rc" to 3)

    private fun partCompare(x: String, y: String): Int {
        val nx = x.toIntOrNull()
        val ny = y.toIntOrNull()
        return when {
            nx != null && ny != null -> nx.compareTo(ny)
            nx != null -> 1                                        // "beta.2" vs "beta.rc": numbers after words
            ny != null -> -1
            else -> (WORD_RANK[x] ?: 2).compareTo(WORD_RANK[y] ?: 2).let { if (it != 0) it else x.compareTo(y) }
        }
    }

    /** "0.1.0-beta.2" → ([0, 1, 0], ["beta", "2"]). Anything after a space (e.g. "(stage 5)") is ignored. */
    private fun split(v: String): Pair<List<Int>, List<String>> {
        val s = v.trim().removePrefix("v").substringBefore(' ').lowercase()
        val core = s.substringBefore('-')
        val pre = if ('-' in s) s.substringAfter('-') else ""
        return core.split('.').map { it.toIntOrNull() ?: 0 } to
            pre.split('.', '-').filter { it.isNotEmpty() }
    }
}
