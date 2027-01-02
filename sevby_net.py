"""Web requests and checks on downloaded files.

Everything downloaded is data: it is size-limited, its type is judged by its first bytes, and nothing
is opened or run. Requests are https only, never to this computer or the local network, and every
redirect is checked again.
"""
from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

PAGE_MAX = 40 * 1024 * 1024
IMAGE_MAX = 15 * 1024 * 1024
IMAGE_PIXELS_MAX = 40_000_000

AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")

GITHUB_HOSTS = ("github.com", ".githubusercontent.com")
ARTWORK_HOSTS = (".mzstatic.com", ".dzcdn.net", ".deezer.com", ".sndcdn.com", ".ytimg.com", ".ggpht.com",
                 ".googleusercontent.com", ".bcbits.com", ".jamendo.com", "archive.org", ".archive.org", ".scdn.co", ".spotifycdn.com")


class Blocked(urllib.error.URLError):
    """A request or download that was refused on purpose."""


def host_allowed(host: str, hosts: tuple) -> bool:
    """A name starting with "." matches its subdomains; any other name must match exactly."""
    host = (host or "").lower()
    return any(host.endswith(h) if h.startswith(".") else host == h for h in hosts)


def public_ip(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    a = getattr(a, "ipv4_mapped", None) or a
    return a.is_global and not a.is_multicast


def resolve_public(host: str, port: int = 443) -> list:
    """The addresses of [host]; refused if any of them is on this computer or the local network."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise urllib.error.URLError(e)
    if not infos or not all(public_ip(i[4][0]) for i in infos):
        raise Blocked("that address is not on the public internet")
    return infos


def check_url(url: str, hosts: tuple | None = None) -> str:
    """Raise Blocked unless [url] is https, on an allowed host (if given) and on the public internet."""
    try:
        p = urllib.parse.urlsplit(url)
        host, port = (p.hostname or "").lower(), p.port or 443
    except ValueError:
        raise Blocked("that isn't a usable web address")
    if p.scheme != "https" or not host or p.username is not None or "\\" in url:
        raise Blocked("only plain https addresses are allowed")
    if hosts is not None and not host_allowed(host, hosts):
        raise Blocked("that site isn't on the list for this kind of download")
    resolve_public(host, port)       # also when a proxy is set
    return url


def _public_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None):
    """Connect to exactly the address that was checked (a name can't change its answer in between)."""
    host, port = address
    error = None
    for info in resolve_public(host, port):
        try:
            return socket.create_connection(info[4][:2], timeout, source_address)
        except OSError as e:
            error = e
    raise error or OSError("could not connect")


class _Connection(http.client.HTTPSConnection):
    def connect(self):
        if not self._tunnel_host:        # through a proxy, self.host is the proxy; check_url covered the target
            self._create_connection = _public_connection
        super().connect()


class _HTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Connection, req, context=self._context)


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.hosts)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            new.remove_header("Authorization")       # a sign-in token never follows to another host
        return new


class _Capped:
    """A response that stops with an error instead of handing over more than [limit] bytes."""

    def __init__(self, resp, limit):
        self._r, self._left = resp, limit
        length = str(resp.headers.get("Content-Length") or "") if resp.headers else ""
        if length.isdigit() and int(length) > limit:
            resp.close()
            raise Blocked("that file is bigger than expected")

    def read(self, n=-1):
        want = self._left + 1 if n is None or n < 0 else min(n, self._left + 1)
        if n is None or n < 0:
            parts, got = [], 0
            while got < want:
                chunk = self._r.read(min(want - got, 1 << 20))
                if not chunk:
                    break
                parts.append(chunk)
                got += len(chunk)
            data = b"".join(parts)
        else:
            data = self._r.read(want)
        self._left -= len(data)
        if self._left < 0:
            raise Blocked("that file is bigger than expected")
        return data

    def __getattr__(self, name):
        return getattr(self._r, name)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self._r.close()


def _open(req, timeout, hosts):
    return urllib.request.build_opener(_HTTPS(), _Redirects(hosts)).open(req, timeout=timeout)


def urlopen(req, timeout: float = 20, hosts: tuple | None = None, max_bytes: int = PAGE_MAX):
    """urllib.request.urlopen with the checks above. [req] is a Request or an address."""
    check_url(req if isinstance(req, str) else req.full_url, hosts)
    return _Capped(_open(req, timeout, hosts), max_bytes)


def looks_like_audio(head: bytes) -> bool:
    """The first 16 bytes of an mp3, m4a, aac, ogg, opus, wav or flac file."""
    if head.startswith((b"ID3", b"OggS", b"fLaC", b"ADIF")):
        return True
    if head[4:8] == b"ftyp" or (head[:4] == b"RIFF" and head[8:12] == b"WAVE"):
        return True
    # MPEG audio / ADTS frame: 11 sync bits, and a version that exists
    return len(head) > 3 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0 and head[1] & 0x18 != 0x08


def image_kind(head: bytes) -> str:
    """".jpg", ".png" or ".webp" judged by content, else ""."""
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return ""


def file_head(path: str) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(16)
    except OSError:
        return b""


def is_audio_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in AUDIO_EXTS and looks_like_audio(file_head(path))
