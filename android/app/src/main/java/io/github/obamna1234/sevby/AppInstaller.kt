package io.github.obamna1234.sevby

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * Smoother updates: the new APK is downloaded inside the app, checked against the release's SHA256SUMS.txt,
 * and handed to Android's installer (one "Update" tap; on Android 12+ later updates can install without it).
 * Nothing is installed unless the download is complete and its checksum matches.
 */
object AppInstaller {
    private const val MAX_APK = 250L * 1024 * 1024

    /** Android 8+ needs "Install unknown apps" allowed for SEVBY once. */
    fun canInstall(context: Context): Boolean =
        Build.VERSION.SDK_INT < 26 || context.packageManager.canRequestPackageInstalls()

    fun askPermission(context: Context) {
        if (Build.VERSION.SDK_INT >= 26) runCatching {
            context.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}")))
        }
    }

    private fun open(url: String): HttpURLConnection {
        var u = url
        repeat(5) {
            val con = (URL(u).openConnection() as HttpURLConnection).apply {
                instanceFollowRedirects = false
                connectTimeout = 15_000
                readTimeout = 30_000
                setRequestProperty("User-Agent", "SEVBY-Android")
            }
            val code = con.responseCode
            if (code in 300..399) {
                val next = con.getHeaderField("Location").orEmpty()
                con.disconnect()
                // GitHub sends release files from its own download servers; only https is followed.
                if (!next.startsWith("https://")) throw IllegalStateException("bad redirect")
                u = next
            } else return con
        }
        throw IllegalStateException("too many redirects")
    }

    /** Download + check. Returns the verified APK, or an error message. */
    suspend fun download(context: Context, rel: AppRelease, progress: (Float) -> Unit): Pair<File?, String> = withContext(Dispatchers.IO) {
        if (!AppUpdateData.isGitHubDownload(rel.apkUrl) || !AppUpdateData.isGitHubDownload(rel.sumsUrl))
            return@withContext null to context.getString(R.string.update_no_sums)
        val name = rel.apkUrl.substringAfterLast('/')
        val dest = File(context.cacheDir, "update.apk")
        try {
            val sums = open(rel.sumsUrl).let { c -> try { c.inputStream.use { String(it.readNBytesCompat(65536)) } } finally { c.disconnect() } }
            val want = AppUpdateData.sumFor(sums, name) ?: return@withContext null to context.getString(R.string.update_no_sums)
            val md = MessageDigest.getInstance("SHA-256")
            val con = open(rel.apkUrl)
            try {
                if (con.responseCode != 200) return@withContext null to "HTTP ${con.responseCode}"
                val total = con.contentLengthLong
                var got = 0L
                con.inputStream.use { input ->
                    dest.outputStream().use { out ->
                        val buf = ByteArray(128 * 1024)
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            got += n
                            if (got > MAX_APK) throw IllegalStateException("too large")
                            md.update(buf, 0, n)
                            out.write(buf, 0, n)
                            if (total > 0) progress((got.toFloat() / total).coerceAtMost(1f))
                        }
                    }
                }
            } finally {
                con.disconnect()
            }
            val hex = md.digest().joinToString("") { "%02x".format(it) }
            if (hex != want) {
                dest.delete()
                return@withContext null to context.getString(R.string.update_bad_sum)
            }
            dest to ""
        } catch (e: Exception) {
            dest.delete()
            null to (e.message ?: e.toString())
        }
    }

    /** Hand the checked APK to Android's installer. */
    suspend fun install(context: Context, apk: File): String? = withContext(Dispatchers.IO) {
        try { installInner(context, apk); null } catch (e: Exception) { e.message ?: e.toString() }
    }

    private fun installInner(context: Context, apk: File) {
        val pi = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
        if (Build.VERSION.SDK_INT >= 31) params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        val id = try { pi.createSession(params) } catch (e: Exception) { apk.delete(); throw e }
        try { commit(context, pi, id, apk) } catch (e: Exception) { runCatching { pi.abandonSession(id) }; throw e }
        finally { apk.delete() }   // Android has its own copy (or the install failed): never leave it behind
    }

    private fun commit(context: Context, pi: PackageInstaller, id: Int, apk: File) {
        pi.openSession(id).use { s ->
            s.openWrite("sevby.apk", 0, apk.length()).use { out -> apk.inputStream().use { it.copyTo(out) }; s.fsync(out) }
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val intent = Intent(context, InstallResult::class.java)
            s.commit(PendingIntent.getBroadcast(context, 7, intent, flags).intentSender)
        }
    }
}

/** Android's answer about the update: when it needs the user's OK, show its confirmation screen. */
class InstallResult : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val confirm = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                    else intent.getParcelableExtra(Intent.EXTRA_INTENT)
                confirm?.let { runCatching { context.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }
            }
            PackageInstaller.STATUS_SUCCESS -> {}
            else -> {
                val msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE).orEmpty()
                Runner.log("Update not installed: $msg")
                android.widget.Toast.makeText(context, context.getString(R.string.update_failed, msg), android.widget.Toast.LENGTH_LONG).show()
            }
        }
    }
}
