package io.github.obamna1234.sevby

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.net.URL
import java.net.URLDecoder
import java.net.URLEncoder
import java.security.MessageDigest
import java.security.SecureRandom

/**
 * Spotify playlists with the user's own Client ID (same as the desktop app): a one-time login in the browser
 * (PKCE, redirect to http://127.0.0.1:8888 which SEVBY answers itself), then the playlist's songs from
 * Spotify's Web API. The login is kept only on this phone.
 */
object Spotify {
    const val REDIRECT = "http://127.0.0.1:8888"
    private const val PORT = 8888
    private const val SCOPES = "playlist-read-private playlist-read-collaborative"

    data class Result(val name: String = "", val songs: List<String> = emptyList(), val error: String? = null)

    private fun b64(bytes: ByteArray) = Base64.encodeToString(bytes, Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING)

    private fun post(fields: Map<String, String>): JSONObject {
        val body = fields.entries.joinToString("&") { (k, v) -> "$k=" + URLEncoder.encode(v, "UTF-8") }
        val con = (URL("https://accounts.spotify.com/api/token").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            connectTimeout = 15_000
            readTimeout = 20_000
            setRequestProperty("Content-Type", "application/x-www-form-urlencoded")
        }
        try {
            con.outputStream.use { it.write(body.toByteArray()) }
            val ok = con.responseCode in 200..299
            val text = (if (ok) con.inputStream else con.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
            if (!ok) throw IllegalStateException("Spotify said: " + text.take(200))
            return JSONObject(text)
        } finally {
            con.disconnect()
        }
    }

    private fun getJson(url: String, token: String): JSONObject {
        val con = (URL(url).openConnection() as HttpURLConnection).apply {
            connectTimeout = 15_000
            readTimeout = 20_000
            setRequestProperty("Authorization", "Bearer $token")
        }
        try {
            val code = con.responseCode
            val text = (if (code in 200..299) con.inputStream else con.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
            if (code !in 200..299) throw IllegalStateException("HTTP $code: " + text.take(200))
            return JSONObject(text)
        } finally {
            con.disconnect()
        }
    }

    /** Open the browser and wait (up to 3 minutes) for Spotify to send the user back with a code. */
    private suspend fun login(context: Context, clientId: String): String? =
        try { loginInner(context, clientId) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { null }

    private suspend fun loginInner(context: Context, clientId: String): String? = withContext(Dispatchers.IO) {
        val verifier = b64(ByteArray(64).also { SecureRandom().nextBytes(it) })
        val challenge = b64(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray()))
        val state = b64(ByteArray(16).also { SecureRandom().nextBytes(it) })
        val server = runCatching { ServerSocket(PORT, 1, InetAddress.getByName("127.0.0.1")) }.getOrNull()
            ?: return@withContext null
        server.use { srv ->
            srv.soTimeout = 180_000
            val q = mapOf(
                "client_id" to clientId, "response_type" to "code", "redirect_uri" to REDIRECT, "scope" to SCOPES,
                "code_challenge_method" to "S256", "code_challenge" to challenge, "state" to state,
            ).entries.joinToString("&") { (k, v) -> "$k=" + URLEncoder.encode(v, "UTF-8") }
            val opened = withContext(Dispatchers.Main) {
                runCatching {   // no browser installed -> ActivityNotFoundException
                    context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://accounts.spotify.com/authorize?$q"))
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                }.isSuccess
            }
            if (!opened) return@withContext null
            val deadline = System.currentTimeMillis() + 180_000
            while (System.currentTimeMillis() < deadline) {
                srv.soTimeout = (deadline - System.currentTimeMillis()).coerceIn(1L, 180_000L).toInt()
                val sock = try { srv.accept() } catch (e: SocketTimeoutException) { return@withContext null }
                // A browser may open an idle or broken connection (pre-connect, favicon): skip it, keep waiting.
                val got = runCatching { sock.use { s ->
                    s.soTimeout = 10_000
                    val first = s.getInputStream().bufferedReader().readLine().orEmpty()   // GET /?code=…&state=… HTTP/1.1
                    val query = first.substringAfter("?", "").substringBefore(" ")
                    val params = query.split("&").mapNotNull {
                        val k = it.substringBefore("=", "")
                        if (k.isEmpty()) null else k to URLDecoder.decode(it.substringAfter("=", ""), "UTF-8")
                    }.toMap()
                    val html = "<html><body style='font-family:sans-serif;text-align:center;padding-top:80px'>" +
                        "<h2>SEVBY connected to Spotify</h2><p>You can go back to SEVBY now.</p></body></html>"
                    val bytes = html.toByteArray()
                    s.getOutputStream().write(("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n" +
                        "Content-Length: ${bytes.size}\r\nConnection: close\r\n\r\n").toByteArray() + bytes)
                    if (params.containsKey("code") || params.containsKey("error")) {
                        if (params["state"] != state) return@use   // not our login (another page): keep waiting
                        if (params["code"].isNullOrEmpty()) return@withContext null
                        val tok = runCatching {
                            post(mapOf("grant_type" to "authorization_code", "code" to params["code"]!!, "redirect_uri" to REDIRECT,
                                "client_id" to clientId, "code_verifier" to verifier))
                        }.getOrNull() ?: return@withContext null
                        return@withContext tok.toString()
                    }
                } }
                if (got.isFailure) continue
            }
            null
        }
    }

    /** A fresh access token: from the saved login, else a new browser login. */
    private suspend fun token(context: Context, prefs: Prefs): String? {
        val cid = prefs.clientId
        if (prefs.spotifyRefresh.isNotEmpty()) {
            val t = withContext(Dispatchers.IO) {
                runCatching { post(mapOf("grant_type" to "refresh_token", "refresh_token" to prefs.spotifyRefresh, "client_id" to cid)) }.getOrNull()
            }
            if (t != null) {
                t.optString("refresh_token").takeIf { it.isNotEmpty() }?.let { prefs.spotifyRefresh = it }
                return t.optString("access_token").takeIf { it.isNotEmpty() }
            }
        }
        val json = login(context, cid) ?: return null
        val t = JSONObject(json)
        prefs.spotifyRefresh = t.optString("refresh_token")
        return t.optString("access_token").takeIf { it.isNotEmpty() }
    }

    /** The songs of a playlist or album link as "Artist - Title" lines. */
    suspend fun readPlaylist(context: Context, prefs: Prefs, link: String): Result {
        val m = Regex("""(playlist|album)/([A-Za-z0-9]+)""").find(link) ?: return Result(error = "That isn't a Spotify playlist or album link.")
        val kind = m.groupValues[1]
        val id = m.groupValues[2]
        val token = token(context, prefs) ?: return Result(error = context.getString(R.string.spotify_login_failed, REDIRECT))
        return withContext(Dispatchers.IO) {
            runCatching {
                val name = runCatching { getJson("https://api.spotify.com/v1/${kind}s/$id?fields=name", token).optString("name") }.getOrDefault("")
                val songs = mutableListOf<String>()
                var url: String? = if (kind == "album") "https://api.spotify.com/v1/albums/$id/tracks?limit=50"
                    else "https://api.spotify.com/v1/playlists/$id/tracks?limit=100"
                while (url != null && songs.size < 10_000) {
                    val page = getJson(url, token)
                    val arr = page.optJSONArray("items")
                    if (arr != null) for (i in 0 until arr.length()) {
                        val it = arr.optJSONObject(i) ?: continue
                        val track = it.optJSONObject("track") ?: it.optJSONObject("item") ?: it
                        val title = track.optString("name")
                        val artists = track.optJSONArray("artists")
                        val who = (0 until (artists?.length() ?: 0)).mapNotNull { k -> artists?.optJSONObject(k)?.optString("name")?.takeIf { s -> s.isNotEmpty() } }
                        if (title.isNotEmpty() && who.isNotEmpty()) songs += "${who.joinToString(", ")} - $title"
                    }
                    url = page.optString("next").takeIf { it.startsWith("https://api.spotify.com/") }
                }
                Result(name, songs)
            }.getOrElse { Result(error = context.getString(R.string.spotify_read_failed, it.message ?: "")) }
        }
    }
}
