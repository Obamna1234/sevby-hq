package io.github.obamna1234.sevby

import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress
import java.net.URL

/**
 * Web requests and checks on downloaded files. Everything downloaded is data: it is size-limited and its
 * type is judged by its first bytes. Requests are https only, never to this phone or the local network,
 * and every redirect is checked again. No Android classes, so it can be tested on its own.
 */
object Net {

    const val PAGE_MAX = 40 * 1024 * 1024
    const val IMAGE_MAX = 8 * 1024 * 1024

    val GITHUB_HOSTS = listOf("github.com", ".githubusercontent.com")
    val ARTWORK_HOSTS = listOf(".mzstatic.com", ".dzcdn.net", ".deezer.com", ".sndcdn.com", ".ytimg.com",
        ".ggpht.com", ".googleusercontent.com", ".bcbits.com", ".scdn.co", ".spotifycdn.com")

    class Blocked(message: String) : IOException(message)

    /** A name starting with "." matches its subdomains; any other name must match exactly. */
    fun hostAllowed(host: String, hosts: List<String>): Boolean =
        hosts.any { if (it.startsWith(".")) host.lowercase().endsWith(it) else host.equals(it, true) }

    fun isPublic(a: InetAddress): Boolean {
        if (a.isAnyLocalAddress || a.isLoopbackAddress || a.isLinkLocalAddress || a.isSiteLocalAddress || a.isMulticastAddress) return false
        val b = a.address.map { it.toInt() and 0xFF }
        if (a is Inet4Address) {
            if (b[0] == 0 || b[0] >= 224) return false
            if (b[0] == 100 && b[1] in 64..127) return false                       // carrier / VPN shared space
            if (b[0] == 192 && b[1] == 0 && b[2] == 0) return false
            if (b[0] == 198 && b[1] in 18..19) return false
        } else if (a is Inet6Address) {
            if (b[0] and 0xFE == 0xFC) return false                                // unique local
        }
        return true
    }

    /** [url] as a URL, or [Blocked] unless it is https, on an allowed host (if given) and on the public internet. */
    fun check(url: String, hosts: List<String>? = null): URL {
        val u = try { URL(url) } catch (e: Exception) { throw Blocked("that isn't a usable web address") }
        val host = u.host.lowercase()
        if (u.protocol != "https" || host.isEmpty() || u.userInfo != null || '\\' in url)
            throw Blocked("only plain https addresses are allowed")
        if (hosts != null && !hostAllowed(host, hosts)) throw Blocked("that site isn't on the list for this kind of download")
        if (!InetAddress.getAllByName(host).all(::isPublic)) throw Blocked("that address is not on the public internet")
        return u
    }

    /** Where a redirect may lead, checked like a first request. */
    fun redirectTarget(from: URL, location: String, hosts: List<String>?): String =
        URL(from, location).toString().also { check(it, hosts) }

    /** A connection for a request with a body: checked, and never redirected. */
    fun connection(url: String, hosts: List<String>? = null): HttpURLConnection =
        (check(url, hosts).openConnection() as HttpURLConnection).apply { instanceFollowRedirects = false }

    /** A GET, following up to 5 redirects with every hop checked. The response code has been read. */
    fun open(url: String, hosts: List<String>? = null, auth: String? = null,
             configure: HttpURLConnection.() -> Unit = {}): HttpURLConnection {
        var next = url
        var first: String? = null
        repeat(6) {
            val con = connection(next, hosts).apply(configure)
            con.instanceFollowRedirects = false
            val host = con.url.host.lowercase()
            if (first == null) first = host
            if (auth != null && host == first) con.setRequestProperty("Authorization", auth)    // a sign-in token stays with its host
            val code = con.responseCode
            if (code !in listOf(301, 302, 303, 307, 308)) return con
            val location = con.getHeaderField("Location")
            con.disconnect()
            next = redirectTarget(con.url, location ?: throw Blocked("bad redirect"), hosts)
        }
        throw Blocked("too many redirects")
    }

    /** Copy at most [max] bytes; [Blocked] as soon as there are more. [onChunk] gets the total so far. */
    fun copyCapped(input: InputStream, out: OutputStream, max: Long, onChunk: (Long) -> Unit = {}): Long {
        val buf = ByteArray(64 * 1024)
        var got = 0L
        while (true) {
            val n = input.read(buf)
            if (n < 0) return got
            got += n
            if (got > max) throw Blocked("that file is bigger than expected")
            out.write(buf, 0, n)
            onChunk(got)
        }
    }

    fun bytes(input: InputStream, max: Int = PAGE_MAX): ByteArray =
        java.io.ByteArrayOutputStream().also { copyCapped(input, it, max.toLong()) }.toByteArray()

    fun text(input: InputStream, max: Int = PAGE_MAX): String = input.use { String(bytes(it, max), Charsets.UTF_8) }

    private fun ByteArray.at(offset: Int, s: String) =
        size >= offset + s.length && s.indices.all { this[offset + it] == s[it].code.toByte() }

    /** The first 16 bytes of an mp3, m4a, aac, ogg, opus, wav or flac file. */
    fun looksLikeAudio(head: ByteArray): Boolean {
        if (head.at(0, "ID3") || head.at(0, "OggS") || head.at(0, "fLaC") || head.at(0, "ADIF")) return true
        if (head.at(4, "ftyp") || (head.at(0, "RIFF") && head.at(8, "WAVE"))) return true
        if (head.size < 4 || head[0] != 0xFF.toByte()) return false
        val b = head[1].toInt() and 0xFF
        return b and 0xE0 == 0xE0 && b and 0x18 != 0x08            // MPEG / ADTS frame with a real version
    }

    fun looksLikeImage(data: ByteArray): Boolean =
        (data.size > 3 && data[0] == 0xFF.toByte() && data[1] == 0xD8.toByte() && data[2] == 0xFF.toByte()) ||
            (data.size > 8 && data[0] == 0x89.toByte() && data.at(1, "PNG")) ||
            (data.at(0, "RIFF") && data.at(8, "WEBP"))

    fun head(file: File): ByteArray = runCatching {
        file.inputStream().use { s ->
            val b = ByteArray(16)
            var n = 0
            while (n < b.size) { val r = s.read(b, n, b.size - n); if (r < 0) break; n += r }
            b.copyOf(n)
        }
    }.getOrDefault(ByteArray(0))
}
