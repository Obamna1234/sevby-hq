#!/usr/bin/env python3
"""
SEVBY: Playlist to MP3  (Spotify Export via Bandcamp & YouTube)
=============================================
Standalone desktop app (customtkinter).

Paths:
  1) Load a .txt / paste song list  (no Spotify account needed)
  2) Spotify playlist URL (public OR private) - needs only a Client ID (Spotify requires Premium to create one).
     First use opens your browser once to log in; after that it is remembered.

Then:
  - Search Bandcamp for each song
  - Download the Bandcamp tracks (as MP3)
  - Download everything not on Bandcamp from YouTube (as MP3, bundled ffmpeg)

Build example:
  pyinstaller --clean --noconsole --onefile ^
    --collect-all yt_dlp --collect-all customtkinter ^
    --add-binary "ffmpeg.exe;." sevby_app.py
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import uuid
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import customtkinter as ctk
import sevby_net as net
import sevby_update_sign as update_sign
from sevby_lang import LANGS, T, language, native_name, set_language, system_language
import tkinter as tk
from tkinter import filedialog, messagebox

# An updated yt-dlp (downloaded from About & updates) wins over the copy bundled in the app.
YTDLP_UPDATE_DIR = Path.home() / ".sevby_hq_ytdlp"
YTDLP_ACTIVE = ""
# Recorded outside the download folder when an update is installed: "<sha256> <version>".
YTDLP_PIN_PATH = Path.home() / ".sevby_hq_ytdlp_pin"
YTDLP_MIN = "2026.12.12"
YTDLP_MAX_BYTES = 40 * 1024 * 1024


def ytdlp_update_trusted(path: Path) -> bool:
    """True if [path] is still exactly the downloaded update, and not older than YTDLP_MIN."""
    try:
        want, version = YTDLP_PIN_PATH.read_text(encoding="ascii").split()[:2]
        if tuple(map(int, version.split("."))) < tuple(map(int, YTDLP_MIN.split("."))):
            return False
        if path.stat().st_size > YTDLP_MAX_BYTES:
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == want
    except (OSError, ValueError):
        return False


try:
    _upd = YTDLP_UPDATE_DIR / "yt-dlp"
    if _upd.is_file() and ytdlp_update_trusted(_upd):
        import importlib.machinery

        sys.path.insert(0, str(_upd))
        if getattr(sys, "frozen", False):
            # packaged apps look inside their own bundle first; make the path search go first for this
            if importlib.machinery.PathFinder in sys.meta_path:
                sys.meta_path.remove(importlib.machinery.PathFinder)
            sys.meta_path.insert(0, importlib.machinery.PathFinder)
        YTDLP_ACTIVE = str(_upd)
except Exception:
    YTDLP_ACTIVE = ""

# YouTube needs a JavaScript engine (Deno) for yt-dlp; the packaged app carries one: make it findable.
try:
    _bundle = getattr(sys, "_MEIPASS", "")
    if _bundle and os.path.isfile(os.path.join(_bundle, "deno.exe" if os.name == "nt" else "deno")):
        os.environ["PATH"] = _bundle + os.pathsep + os.environ.get("PATH", "")
except Exception:
    pass

# yt-dlp as a Python module (works inside the packaged .exe, no PATH needed)
try:
    import yt_dlp
except ImportError:
    yt_dlp = None

# Optional: drag-and-drop (pip install tkinterdnd2)
try:
    from tkinterdnd2 import DND_FILES, DND_TEXT, TkinterDnD

    _HAS_DND = True
except ImportError:
    _HAS_DND = False

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("green")


def resource_path(name: str) -> str:
    """Find a bundled file both when run as a script and inside the PyInstaller .exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


ICON_PATH = resource_path("sevbyicon.ico")

# Give the app its own identity so Windows shows OUR icon in the taskbar
# (otherwise it groups the window under python.exe / the default icon).
if os.name == "nt":
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("sevby.hq.playlist.downloader")
    except Exception:
        pass

VERSION = "0.11.0-beta"
APP_NAME = "SEVBY HQ"
CONFIG_PATH = Path.home() / ".sevby_hq_config.json"
LOG_PATH = Path.home() / ".sevby_hq_log.txt"  # copy of the last run's log, handy for bug reports
BANDCAMP_API = "https://bandcamp.com/api/fuzzysearch/2/app_autocomplete"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# Must match the Redirect URI typed into the Spotify developer app
SPOTIFY_REDIRECT = "http://127.0.0.1:8888"
SPOTIFY_PORT = 8888
SPOTIFY_SCOPES = "playlist-read-private playlist-read-collaborative"

# Pause / Stop flags shared between the buttons and the worker thread
STOP_EVENT = threading.Event()
PAUSE_EVENT = threading.Event()


class _Stopped(Exception):
    """Raised inside a yt-dlp progress hook to abort the current download."""


# \u2500\u2500 Config helpers \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500

_SECRET_SERVICE = "SEVBY-HQ"
_SESSION_SECRETS: dict = {}


def secret_get(name: str) -> str:
    """A saved secret (Spotify login / Client Secret) from the system's password store (Windows Credential Manager,
    macOS Keychain, Linux Secret Service). Older versions kept them in ~/.sevby_config.json: they are moved over
    the first time and removed from that file."""
    if name in _SESSION_SECRETS:
        return _SESSION_SECRETS[name]
    value = ""
    try:
        import keyring
        value = keyring.get_password(_SECRET_SERVICE, name) or ""
    except Exception:
        pass
    cfg = load_config()
    if name in cfg:                       # migrate from the old plain-text file
        old = str(cfg.pop(name) or "")
        save_config(cfg)
        if not value and old:
            value = old
            secret_set(name, old)
    _SESSION_SECRETS[name] = value
    return value


def secret_set(name: str, value: str) -> None:
    """Save a secret in the system's password store; if there is none, keep it only until SEVBY closes."""
    _SESSION_SECRETS[name] = value or ""
    try:
        import keyring
        if value:
            keyring.set_password(_SECRET_SERVICE, name, value)
        else:
            keyring.delete_password(_SECRET_SERVICE, name)
    except Exception:
        pass


_CONFIG_LOCK = threading.RLock()   # the window, the worker and the update checks all save settings


class _Config(dict):
    """Settings as loaded; remembers what they were, so saving only applies what this caller changed."""
    _orig: dict = {}


def _read_config_file(strict: bool = False) -> dict | None:
    """The settings file as a dict ({} if there is none). With strict=True, None if it exists but can't be
    read right now (locked by antivirus, bad JSON...), so a save doesn't mistake it for empty."""
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else ({} if not strict else None)
        except Exception:
            return None if strict else {}
    return {}


def load_config() -> dict:
    with _CONFIG_LOCK:
        cfg = _Config(_read_config_file())
        cfg._orig = json.loads(json.dumps(cfg))
        return cfg


def save_config(data: dict) -> None:
    """Save settings. Only the keys this caller changed since load_config() are applied to what is on disk
    now, so the window, the worker and the update checks can't undo each other's changes. Written in one
    go (temp file + rename), private to this user from the start, so it can never be left half-written."""
    with _CONFIG_LOCK:
        current = _read_config_file(strict=True) if isinstance(data, _Config) else None
        if current is not None:
            out = current
            orig = data._orig
            for k in set(orig) | set(data):
                if k not in data:
                    out.pop(k, None)
                elif k not in orig or data[k] != orig[k]:
                    out[k] = data[k]
            data._orig = json.loads(json.dumps(dict(data)))
        else:
            out = dict(data)   # a plain dict, or the file couldn't be read: write what the caller has (as before)
        if isinstance(out.get("queue"), list):   # Spotify secrets live in the password store, never here
            out["queue"] = [{k: v for k, v in j.items() if k != "secret"} if isinstance(j, dict) else j
                            for j in out["queue"]]
        tmp = CONFIG_PATH.with_name(f"{CONFIG_PATH.name}.{uuid.uuid4().hex}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(out, indent=2))
            os.replace(tmp, CONFIG_PATH)
            try:
                os.chmod(CONFIG_PATH, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass


# \u2500\u2500 Bandcamp search \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500

def fix_bc_url(url: str) -> str:
    if not url:
        return ""
    if url.count("https://") > 1:
        url = "https://" + url.split("https://")[-1]
    # Only accept a normal web URL. A value that doesn't start with http(s):// (e.g. one
    # beginning with "-", which yt-dlp would read as an option) is rejected outright.
    if not url.lower().startswith(("https://", "http://")):
        return ""
    if url.lower().startswith("http://"):
        url = "https://" + url[7:]            # Bandcamp serves every page over https
    return url


def _split_query(query: str) -> tuple[str, str]:
    """Return (artist, title). Artist is '' if no separator found."""
    for sep in (" - ", " \u2013 ", " \u2014 "):
        if sep in query:
            a, t = query.split(sep, 1)
            return a.strip(), t.strip()
    return "", query.strip()


def bc_score(result: dict, query: str) -> float:
    q = query.lower().strip()
    name = (result.get("name") or "").lower()
    band = (result.get("band_name") or "").lower()
    q_clean = q.replace("\u2013", " ").replace("\u2014", " ").replace("-", " ").replace(",", " ")
    tokens = [t for t in q_clean.split() if len(t) > 1]
    score = 0.0
    for tok in tokens:
        if tok in band:
            score += 35
        if tok in name:
            score += 20
    _, title_guess = _split_query(q)
    title_guess = title_guess.lower()
    if title_guess and title_guess in name:
        score += 40
    if result.get("type") == "t":
        score += 5
    if any(w in name for w in ("remix", "cover", "bootleg", "tribute")):
        if not any(w in q for w in ("remix", "cover", "bootleg")):
            score -= 25
    return score


def _artist_matches(result: dict, query: str) -> bool:
    """Guard against wrong-artist hits: at least one artist word must be in the band name."""
    artist, _ = _split_query(query)
    if not artist:
        return True
    band = (result.get("band_name") or "").lower()
    words = [w for w in re.split(r"[\s,&]+", artist.lower()) if len(w) > 1]
    return any(w in band for w in words) if words else True


SIMPLE_UA = "Mozilla/5.0 (compatible; BandcampSongLinker/1.0)"
BCSEARCH_API = "https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic"

# Which request style worked last time (tried first on the next search)
_bc_pref = [0]


def _describe_block(status: int | None, body: str) -> str:
    """Short human-readable reason for a non-JSON reply."""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", body, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()[:140]
    low = body.lower()
    hint = ""
    if "javascript" in low and ("challenge" in low or "enable" in low):
        hint = " (Bandcamp is showing a JavaScript bot check)"
    elif "avg" in low:
        hint = " (looks like an AVG block page)"
    elif "cloudflare" in low or "just a moment" in low or "captcha" in low:
        hint = " (looks like a bot check)"
    elif "<html" in low:
        hint = " (got a web page instead of JSON)"
    st = f"HTTP {status}: " if status else ""
    return f"{st}{text or 'empty reply'}{hint}"


def _fetch(url: str, headers: dict, data: bytes | None = None) -> tuple[str | None, str | None]:
    """Return (json_text, None) or (None, reason)."""
    req = urllib.request.Request(url, headers=headers, data=data)
    status = None
    try:
        with net.urlopen(req, timeout=15) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8", errors="replace").strip()
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return None, _describe_block(e.code, body)
    except Exception as e:
        return None, f"network error: {e}"
    if not raw or raw[0] not in "{[":
        return None, _describe_block(status, raw)
    return raw, None


def _fetch_curl(url: str, headers: dict, data: bytes | None = None) -> tuple[str | None, str | None]:
    """Same request through the system curl (a different, standard HTTP client)."""
    exe = shutil.which("curl.exe") or shutil.which("curl")
    if not exe:
        return None, "curl not available"
    try:
        net.check_url(url, ("bandcamp.com", ".bandcamp.com"))
    except urllib.error.URLError as e:
        return None, f"curl not used: {e.reason}"
    cmd = [exe, "-sS", "-L", "--max-time", "20", "--proto", "=https", "--proto-redir", "=https",
           "--max-filesize", str(net.PAGE_MAX), url]
    for k, v in headers.items():
        cmd += ["-H", f"{k}: {v}"]
    if data is not None:
        cmd += ["--data-binary", data.decode("utf-8")]
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30, creationflags=flags)
    except Exception as e:
        return None, f"curl failed: {e}"
    raw = r.stdout.decode("utf-8", errors="replace").strip()
    if not raw or raw[0] not in "{[":
        return None, _describe_block(None, raw or r.stderr.decode("utf-8", errors="replace"))
    return raw, None


def _norm_fuzzy(data: dict) -> list[dict]:
    return [
        {
            "type": r.get("type") or "",
            "name": r.get("name") or "",
            "band_name": r.get("band_name") or "",
            "album_name": r.get("album_name") or "",
            "url": r.get("url") or "",
            "id": r.get("id"),
            "band_id": r.get("band_id"),
        }
        for r in (data.get("results") or [])
    ]


def _norm_bcsearch(data) -> list[dict]:
    block = data.get("auto") if isinstance(data, dict) else None
    items = (block or {}).get("results") if isinstance(block, dict) else None
    if items is None and isinstance(data, dict):
        items = data.get("results")
    out = []
    for r in items or []:
        url = r.get("item_url_path") or r.get("item_url_root") or r.get("url") or ""
        out.append(
            {
                "type": r.get("type") or "",
                "name": r.get("name") or "",
                "band_name": r.get("band_name") or "",
                "album_name": r.get("album_name") or "",
                "url": url,
                "id": r.get("id"),
                "band_id": r.get("band_id"),
            }
        )
    return out


def _bandcamp_request(q: str) -> tuple[list, str | None]:
    """Try several request styles; return (results, None) or ([], reason)."""
    qs = urllib.parse.urlencode({"q": q, "param_with_locations": "true"})
    fuzzy_url = f"{BANDCAMP_API}?{qs}"
    post_body = json.dumps(
        {"search_text": q, "search_filter": "t", "full_page": False, "fan_id": None}
    ).encode()

    strategies = [
        # 0: exactly what the working bandcamp_search.py does
        lambda: (
            _fetch(fuzzy_url, {"User-Agent": SIMPLE_UA, "Accept": "application/json"}),
            _norm_fuzzy,
        ),
        # 1: look like a normal browser
        lambda: (
            _fetch(
                fuzzy_url,
                {
                    "User-Agent": BROWSER_UA,
                    "Accept": "application/json, text/javascript, */*; q=0.01",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Referer": "https://bandcamp.com/",
                    "Origin": "https://bandcamp.com",
                },
            ),
            _norm_fuzzy,
        ),
        # 2: the website's own search API
        lambda: (
            _fetch(
                BCSEARCH_API,
                {
                    "User-Agent": BROWSER_UA,
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Referer": "https://bandcamp.com/",
                    "Origin": "https://bandcamp.com",
                },
                data=post_body,
            ),
            _norm_bcsearch,
        ),
        # 3: same plain request through the system curl
        lambda: (
            _fetch_curl(fuzzy_url, {"User-Agent": SIMPLE_UA, "Accept": "application/json"}),
            _norm_fuzzy,
        ),
    ]

    order = [_bc_pref[0]] + [i for i in range(len(strategies)) if i != _bc_pref[0]]
    first_reason = None
    for idx in order:
        (raw, reason), norm = strategies[idx]()
        if raw is not None:
            try:
                results = norm(json.loads(raw))
            except Exception as e:
                reason = f"could not read reply: {e}"
            else:
                _bc_pref[0] = idx
                return results, None
        if first_reason is None:
            first_reason = reason
        time.sleep(0.4)
    return [], first_reason or "unknown error"


def _norm_text(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower().replace("&", " and "))


def _bc_subdomains(artist: str) -> list[str]:
    """Likely Bandcamp subdomains for an artist name."""
    first = re.split(r"\s*(?:,|&|\bfeat\.?|\bft\.?|\bx\b)\s*", artist, flags=re.I)[0]
    low = re.sub(r"['\u2019`]", "", first.lower()).strip()
    out: list[str] = []
    for s in (re.sub(r"[^a-z0-9]", "", low), re.sub(r"[^a-z0-9]+", "-", low).strip("-")):
        if s and s not in out:
            out.append(s)
    return out


def _bc_title_slugs(title: str) -> list[str]:
    """Likely URL slugs for a track title."""
    no_paren = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", title).strip()
    variants = [title, no_paren, re.split(r"\s+[-\u2013\u2014]\s+", no_paren)[0].strip()]
    out: list[str] = []
    for v in variants:
        low = re.sub(r"['\u2019`]", "", v.lower())
        slug = re.sub(r"[^a-z0-9]+", "-", low).strip("-")
        if slug and slug not in out:
            out.append(slug)
    return out


def _probe_bc_track(url: str) -> dict | None:
    """Read a Bandcamp track page through yt-dlp (no download). None if it doesn't exist."""
    if yt_dlp is None:
        return None
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "logger": _QuietLogger(),
        "socket_timeout": 15,
        "retries": 1,
        "no_color": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)
    except Exception:
        return None


def _guess_bandcamp(query: str) -> dict | None:
    """When Bandcamp's search is blocked: try the artist's own track page and verify it."""
    artist, title = _split_query(query)
    if not artist or not title or yt_dlp is None:
        return None
    want = _norm_text(re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", title))
    artist_words = [w for w in re.split(r"[\s,&]+", artist.lower()) if len(w) > 1]
    for sub in _bc_subdomains(artist):
        for slug in _bc_title_slugs(title):
            if STOP_EVENT.is_set():
                return None
            url = f"https://{sub}.bandcamp.com/track/{slug}"
            info = _probe_bc_track(url)
            if not info:
                continue
            raw_title = info.get("track") or info.get("title") or ""
            got_title = _norm_text(raw_title)
            got_artist = (info.get("artist") or info.get("uploader") or "").lower()
            if not got_title or not want:
                continue
            title_ok = want in got_title or got_title in want
            artist_ok = any(w in got_artist for w in artist_words) or sub in _norm_text(got_artist)
            if version_set(raw_title) != version_set(title):
                continue
            if title_ok and artist_ok:
                return {
                    "found": True,
                    "name": raw_title,
                    "band_name": info.get("artist") or "",
                    "url": info.get("webpage_url") or url,
                    "guessed": True,
                }
    return None


def search_bandcamp(query: str, use_api: bool = True) -> dict:
    """Find the best TRACK on Bandcamp for 'Artist - Title'."""
    if not use_api:
        return _guess_bandcamp(query) or {"found": False}

    results, err = _bandcamp_request(query)
    if err and not results:
        guess = _guess_bandcamp(query)
        if guess:
            return guess
        return {"found": False, "error": err}

    tracks = [r for r in results if r.get("type") == "t"]

    if not tracks:
        _, title = _split_query(query)
        if title and title != query:
            more, err2 = _bandcamp_request(title)
            tracks = [r for r in more if r.get("type") == "t"]
            if err2 and not tracks:
                return {"found": False, "error": err2}

    best = bc_choose(tracks, query)
    if not best:
        return {"found": False}
    url = fix_bc_url(best.get("url") or "")
    if not url:
        return {"found": False}
    return {
        "found": True,
        "name": best.get("name") or "",
        "band_name": best.get("band_name") or "",
        "url": url,
        "band_id": best.get("band_id"),
        "track_id": best.get("id"),
    }


# \u2500\u2500 Spotify (PKCE login = Client ID only, works for private playlists) \u2500\u2500\u2500\u2500\u2500\u2500

def _http_json(req: urllib.request.Request, timeout: int = 20) -> dict:
    for attempt in range(6):
        try:
            with net.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 5:
                # Spotify rate limit (can happen on very large playlists): wait as told, retry
                try:
                    wait = int(e.headers.get("Retry-After", "2"))
                except (TypeError, ValueError):
                    wait = 2
                time.sleep(min(max(wait, 1), 60))
                continue
            try:
                body = e.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                body = ""
            raise RuntimeError(f"HTTP {e.code} {body}".strip()) from e
    raise RuntimeError("HTTP 429 too many requests")


def _token_post(fields: dict) -> dict:
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        "https://accounts.spotify.com/api/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    return _http_json(req, timeout=20)


def spotify_login_pkce(client_id: str, log, timeout: int = 180) -> dict | None:
    """Open the browser once for Spotify login. Returns token dict or None."""
    verifier = base64.urlsafe_b64encode(os.urandom(64)).decode().rstrip("=")
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    state = secrets.token_urlsafe(16)
    got: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a, **k):
            pass

        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in qs or "error" in qs:
                got["code"] = (qs.get("code") or [""])[0]
                got["error"] = (qs.get("error") or [""])[0]
                got["state"] = (qs.get("state") or [""])[0]
                body = (
                    "<html><body style='font-family:sans-serif;background:#1a1a1a;"
                    "color:#eee;text-align:center;padding-top:80px'>"
                    "<h2>SEVBY connected to Spotify</h2>"
                    "<p>You can close this tab and go back to the app.</p>"
                    "</body></html>"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

    try:
        server = HTTPServer(("127.0.0.1", SPOTIFY_PORT), Handler)
    except OSError as e:
        log(f"Could not open local login port {SPOTIFY_PORT}: {e}")
        return None
    server.timeout = 1

    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": SPOTIFY_REDIRECT,
            "scope": SPOTIFY_SCOPES,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
            "state": state,
        }
    )
    log("Opening your browser to log in to Spotify (one-time)\u2026")
    webbrowser.open(f"https://accounts.spotify.com/authorize?{params}")

    deadline = time.time() + timeout
    try:
        while time.time() < deadline and not got:
            server.handle_request()
    finally:
        server.server_close()

    if not got:
        log("Spotify login timed out.")
        return None
    if got.get("error") or not got.get("code"):
        log(f"Spotify login was cancelled or failed: {got.get('error') or 'no code'}")
        return None
    if got.get("state") != state:
        log("Spotify login state mismatch \u2014 aborted.")
        return None

    try:
        return _token_post(
            {
                "grant_type": "authorization_code",
                "code": got["code"],
                "redirect_uri": SPOTIFY_REDIRECT,
                "client_id": client_id,
                "code_verifier": verifier,
            }
        )
    except Exception as e:
        log(f"Spotify token exchange failed: {e}")
        return None


def spotify_client_credentials(client_id: str, client_secret: str) -> str | None:
    auth = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
    req = urllib.request.Request(
        "https://accounts.spotify.com/api/token",
        data=data,
        headers={
            "Authorization": f"Basic {auth}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        return _http_json(req).get("access_token")
    except Exception:
        return None


def get_spotify_access_token(client_id: str, client_secret: str, log) -> str | None:
    """Refresh token -> browser login -> (fallback) client credentials."""
    cfg = load_config()

    # 1) Saved refresh token (no browser needed)
    rt = secret_get("refresh_token")
    if rt and cfg.get("refresh_client_id") == client_id:
        try:
            tok = _token_post(
                {"grant_type": "refresh_token", "refresh_token": rt, "client_id": client_id}
            )
            if tok.get("access_token"):
                if tok.get("refresh_token"):
                    secret_set("refresh_token", tok["refresh_token"])
                return tok["access_token"]
        except Exception:
            log("Saved Spotify login expired \u2014 logging in again.")

    # 2) Browser login (works for private playlists)
    tok = spotify_login_pkce(client_id, log)
    if tok and tok.get("access_token"):
        cfg = load_config()
        cfg["client_id"] = client_id
        cfg["refresh_client_id"] = client_id
        save_config(cfg)
        if tok.get("refresh_token"):
            secret_set("refresh_token", tok["refresh_token"])
        return tok["access_token"]

    # 3) Optional fallback: old client-credentials (public playlists only)
    if client_secret:
        log("Trying public-playlist access with Client Secret\u2026")
        return spotify_client_credentials(client_id, client_secret)
    return None


# Extra info about each song ("Artist - Title" string -> tags, length, cover URL).
# Filled from Spotify playlists; used for tagging and for picking the right YouTube video.
SONG_META: dict[str, dict] = {}


def _spotify_meta(track: dict) -> dict:
    album = track.get("album") or {}
    images = album.get("images") or []
    release = album.get("release_date") or ""
    return {
        "artist": ", ".join(a.get("name", "") for a in (track.get("artists") or []) if a.get("name")),
        "album_artist": ", ".join(
            a.get("name", "") for a in (album.get("artists") or []) if a.get("name")
        ),
        "title": track.get("name") or "",
        "album": album.get("name") or "",
        "year": release[:4] if release[:4].isdigit() else "",
        "track": track.get("track_number") or 0,
        "track_total": album.get("total_tracks") or 0,
        "duration": (track.get("duration_ms") or 0) / 1000.0,
        "cover_url": images[0].get("url", "") if images else "",
    }


def fetch_spotify_tracks(playlist_url: str, token: str) -> list[str]:
    m = re.search(r"playlist[/:]([a-zA-Z0-9]+)", playlist_url)
    if not m:
        raise ValueError("Could not find a playlist ID in that URL.")
    pid = m.group(1)

    last_err: Exception | None = None
    for endpoint in ("items", "tracks"):  # Spotify renamed this endpoint; try both
        tracks: list[str] = []
        url = f"https://api.spotify.com/v1/playlists/{pid}/{endpoint}?limit=100"
        try:
            while url:
                req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
                data = _http_json(req)
                for item in data.get("items") or []:
                    track = item.get("track") or item.get("item") or {}
                    name = track.get("name") or ""
                    artists = ", ".join(
                        a.get("name", "") for a in (track.get("artists") or []) if a.get("name")
                    )
                    if name and artists:
                        label = f"{artists} - {name}"
                        tracks.append(label)
                        SONG_META[label] = _spotify_meta(track)
                url = data.get("next")
            return tracks
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(
        f"Could not read that playlist ({last_err}). "
        "Make sure you logged in with the account that can see it."
    )


def spotify_playlist_name(playlist_url: str, token: str) -> str:
    m = re.search(r"playlist[/:]([a-zA-Z0-9]+)", playlist_url)
    if not m:
        return ""
    req = urllib.request.Request(
        f"https://api.spotify.com/v1/playlists/{m.group(1)}?fields=name",
        headers={"Authorization": f"Bearer {token}"},
    )
    return (_http_json(req).get("name") or "").strip()


# \u2500\u2500 Song list parsing \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500

_TITLE_COLS = ("track name", "track", "title", "name", "song", "song name", "track title")
_ARTIST_COLS = ("artist name(s)", "artist name", "artist", "artists", "artist(s)", "album artist")


def _structured_to_lines(text: str) -> list[str] | None:
    """Turn an M3U playlist, or a CSV / tab-separated export (Apple Music, TuneMyMusic, Soundiiz,
    Exportify...) into 'Artist - Title' lines. Returns None if the text isn't one of those."""
    import csv
    import io

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None
    # M3U / M3U8: "#EXTINF:123,Artist - Title"
    if lines[0].strip().upper().startswith("#EXTM3U") or any(ln.startswith("#EXTINF:") for ln in lines[:5]):
        out = []
        for ln in lines:
            if ln.startswith("#EXTINF:") and "," in ln:
                t = ln.split(",", 1)[1].strip()
                if t:
                    out.append(t)
        return out or None
    # CSV / TSV with a header row naming a title column and an artist column
    head = lines[0]
    delim = "\t" if head.count("\t") >= 1 else ("," if head.count(",") >= 1 else None)
    if not delim:
        return None
    try:
        rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
    except csv.Error:
        return None
    cols = [c.strip().lower() for c in rows[0]]
    ti = next((cols.index(c) for c in _TITLE_COLS if c in cols), None)
    ai = next((cols.index(c) for c in _ARTIST_COLS if c in cols), None)
    if ti is None or ai is None or ti == ai:
        return None
    out = []
    for r in rows[1:]:
        if len(r) <= max(ti, ai):
            continue
        title = r[ti].strip()
        artist = re.split(r"\s*[;/]\s*", r[ai].strip())[0].strip()
        if title and artist:
            out.append(f"{artist} - {title}")
        elif title:
            out.append(title)
    return out or None


_SMALL_WORDS = {"a", "an", "the", "of", "and", "or", "but", "in", "on", "at", "to", "for", "by", "vs", "with", "from"}


def _smart_case(part: str) -> str:
    """'the black sheep' -> 'The Black Sheep' (small words stay lower-case except the first one)."""
    words = part.split(" ")
    out = []
    for i, w in enumerate(words):
        if not w:
            out.append(w)
            continue
        if i > 0 and w in _SMALL_WORDS:
            out.append(w)
            continue
        out.append("/".join(seg[:1].upper() + seg[1:] for seg in w.split("/")))
    return " ".join(out)


def fix_case(line: str) -> str:
    """Only for lines typed entirely in lower case: give 'artist - title' normal capital letters.
    Lines that already contain a capital letter are left exactly as written."""
    if not line or line != line.lower() or not any(c.isalpha() for c in line):
        return line
    for sep in (" - ", " \u2013 ", " \u2014 "):
        if sep in line:
            a, t = line.split(sep, 1)
            return _smart_case(a.strip()) + sep + _smart_case(t.strip())
    return _smart_case(line)


def parse_song_lines(text: str) -> list[str]:
    text = fix_surrogates(text or "")
    structured = _structured_to_lines(text)
    if structured is not None:
        return structured
    songs = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("===") or line.startswith("http"):
            continue
        if "  \u2192  " in line:
            line = line.split("  \u2192  ")[0].strip()
        songs.append(fix_case(line))
    return songs


def load_songs_from_file(path: str) -> list[str]:
    data = Path(path).read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # Apple Music on Windows can save UTF-16
        raw = data.decode("utf-16", errors="replace")
    else:
        raw = data.decode("utf-8-sig", errors="replace")
    return parse_song_lines(raw)


# -- Apple Music: read a PUBLIC shared playlist / album link (no sign-in) ----------------------------

def _apple_artist(obj) -> str:
    if isinstance(obj, dict):
        return str(obj.get("name") or "").strip()
    if isinstance(obj, list):
        return ", ".join(x for x in (_apple_artist(o) for o in obj) if x)
    return str(obj or "").strip()


def _apple_from_jsonld(html: str) -> tuple[str, list[str]]:
    """Songs from the page's built-in schema.org data (MusicPlaylist / MusicAlbum)."""
    name, songs = "", []
    for m in re.finditer(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        for node in (data if isinstance(data, list) else [data]):
            if not isinstance(node, dict):
                continue
            tracks = node.get("track") or node.get("tracks")
            if not isinstance(tracks, list) or not tracks:
                continue
            owner = _apple_artist(node.get("byArtist"))
            found = []
            for t in tracks:
                if not isinstance(t, dict):
                    continue
                title = str(t.get("name") or "").strip()
                artist = _apple_artist(t.get("byArtist")) or owner
                if title and artist:
                    found.append(f"{artist} - {title}")
            if len(found) > len(songs):
                songs, name = found, str(node.get("name") or "").strip()
    return name, songs


def _apple_from_server_data(html: str) -> list[str]:
    """Fallback: pull (title, artist) pairs out of the page's embedded app data."""
    m = re.search(r'<script[^>]*id="serialized-server-data"[^>]*>(.*?)</script>', html, re.S | re.I)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return []
    out: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            title, artist = o.get("title"), o.get("artistName")
            if isinstance(title, str) and isinstance(artist, str) and title and artist and "contentDescriptor" in o:
                kind = ((o.get("contentDescriptor") or {}).get("kind") or "")
                if kind in ("song", ""):
                    line = f"{artist} - {title}"
                    if line not in out:
                        out.append(line)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    return out


SC_SET_RE = re.compile(r"^https://(www\.|m\.)?soundcloud\.com/[A-Za-z0-9_-]+/sets/[A-Za-z0-9_-]+(/s-[A-Za-z0-9]+)?/?([?#].*)?$")
SC_MAX_TRACKS = 500


def soundcloud_line(e: dict) -> str:
    """'Artist - Title' for one SoundCloud track (its own artist/title fields when the uploader filled them in)."""
    artist = str(e.get("artist") or "").strip()
    track = str(e.get("track") or "").strip()
    title = str(e.get("title") or "").strip()
    uploader = str(e.get("uploader") or "").strip()
    if " - " in title:
        line = title                      # most uploads are already named "Artist - Title"
    elif artist and track:
        line = track if " - " in track else f"{artist} - {track}"
    elif title:
        line = f"{uploader} - {title}" if uploader else title
    else:
        return ""
    return re.sub(r"[\x00-\x1f\x7f]", " ", line).strip()[:300]


def fetch_soundcloud_playlist(url: str) -> tuple[str, list[str]]:
    """(name, ['Artist - Title', ...]) for a public SoundCloud playlist / album (a /sets/ link).
    Reads each track's details (no audio is downloaded). Raises ValueError with a plain message."""
    url = (url or "").strip().split()[0] if (url or "").strip() else ""
    if url.lower().startswith("http://"):
        url = "https://" + url[7:]
    if not SC_SET_RE.fullmatch(url):
        raise ValueError("That doesn't look like a SoundCloud playlist link (soundcloud.com/<artist>/sets/<name>).")
    if yt_dlp is None:
        raise ValueError("The downloader engine (yt-dlp) is missing.")
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noprogress": True,
            "ignoreerrors": True, "playlistend": SC_MAX_TRACKS, "socket_timeout": 20}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception as e:
        raise ValueError(f"Couldn't read that SoundCloud playlist ({str(e)[:160]}).")
    songs, seen = [], set()
    for e in info.get("entries") or []:
        line = soundcloud_line(e) if isinstance(e, dict) else ""
        if line and line.lower() not in seen:
            seen.add(line.lower())
            songs.append(line)
    if not songs:
        raise ValueError("No songs found in that SoundCloud playlist (is it public?).")
    return str(info.get("title") or "SoundCloud playlist")[:120], songs


def fetch_link_playlist(url: str) -> tuple[str, list[str]]:
    """Read an Apple Music or SoundCloud playlist link (Spotify has its own login path)."""
    return fetch_soundcloud_playlist(url) if link_kind(url) == "soundcloud" else fetch_apple_playlist(url)


PLAYLIST_LABEL = {"apple": "Apple Music playlist", "soundcloud": "SoundCloud playlist", "spotify": "Spotify playlist"}


def fetch_apple_playlist(url: str) -> tuple[str, list[str]]:
    """(name, ['Artist - Title', ...]) for a shared Apple Music playlist or album link.
    Only works for links anyone can open (Share > Copy Link). Raises ValueError with a plain message."""
    url = (url or "").strip().split()[0] if (url or "").strip() else ""
    if url.lower().startswith("http://"):
        url = "https://" + url[7:]
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not url.lower().startswith("https://") or not (host == "music.apple.com" or host.endswith(".music.apple.com")):
        raise ValueError("That doesn't look like an Apple Music link (it should start with https://music.apple.com).")
    url = re.sub(r"//embed\.music\.apple\.com", "//music.apple.com", url, flags=re.I)
    req = urllib.request.Request(url, headers={
        "User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml",
    })
    try:
        with net.urlopen(req, timeout=25) as resp:
            html = resp.read(20 * 1024 * 1024).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raise ValueError(f"Apple Music said no (HTTP {e.code}). Is the playlist public (Share > Copy Link)?")
    except Exception as e:
        raise ValueError(f"Couldn't reach Apple Music ({e}). Check your internet connection.")
    name, songs = _apple_from_jsonld(html)
    if not songs:
        songs = _apple_from_server_data(html)
    if not name:
        mt = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', html, re.I)
        if mt:
            import html as _h

            name = re.split(r"\s+(?:on|by)\s+Apple Music", _h.unescape(mt.group(1)))[0].strip(" \u200e\u200f-")
    if not songs:
        raise ValueError("I couldn't find any songs on that page. The playlist may be private, or Apple changed "
                         "its page. Try another export method (see the README).")
    return name, songs


# \u2500\u2500 Downloading (Bandcamp + YouTube, both via yt-dlp) \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500

def ffmpeg_path() -> str:
    """Bundled ffmpeg first (inside the app / next to it), then whatever is on PATH."""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        p = os.path.join(sys._MEIPASS, exe)
        if os.path.isfile(p):
            return p
    base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    p = os.path.join(base, exe)
    if os.path.isfile(p):
        return p
    return shutil.which("ffmpeg") or "ffmpeg"


def ytdlp_age_days() -> int | None:
    """How old the installed yt-dlp is (YouTube breaks old versions), or None if unknown."""
    try:
        from datetime import datetime

        ver = yt_dlp.version.__version__  # e.g. 2025.09.26
        d = datetime.strptime(".".join(ver.split(".")[:3]), "%Y.%m.%d")
        return (datetime.now() - d).days
    except Exception:
        return None


_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in [*range(1, 10), "¹", "²", "³"]),
                 *(f"LPT{i}" for i in [*range(1, 10), "¹", "²", "³"])}


def fix_surrogates(text: str) -> str:
    """Tk can hand over an emoji as two halves ("surrogates"): join them, and drop a half left on its own,
    which Tk can't draw and no file system accepts."""
    if not text or not re.search(r"[\ud800-\udfff]", text):
        return text or ""
    try:
        text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    except Exception:
        pass
    return re.sub(r"[\ud800-\udfff\ufffd]", "", text)


def sanitize_filename(name: str) -> str:
    name = fix_surrogates(name)
    name = re.sub(r'[<>:"/\\|?*]', "", name)
    name = re.sub(r"[\x00-\x1f\x7f]", " ", name)          # control characters (Windows refuses them)
    name = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", name)  # hidden text-direction marks
    name = name.lstrip(". ")                                 # a leading dot hides the file on Linux / macOS
    name = re.sub(r"\s+", " ", name).strip()[:180]
    # Most systems allow 255 *bytes* per name; leave room for ".sevby-tmp.flac" / ".webm.part".
    while len(name.encode("utf-8", "surrogatepass")) > 200:
        name = name[:-1]
    name = name.rstrip(". ")                                 # Windows drops trailing dots and spaces
    if name.split(".")[0].upper() in _WIN_RESERVED:          # CON, NUL, COM1 ... are devices on Windows
        name = "_" + name
    return name


def have_ytdlp() -> bool:
    return yt_dlp is not None or shutil.which("yt-dlp") is not None


class _QuietLogger:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def _ffmpeg_location() -> str | None:
    ff = ffmpeg_path()
    if ff and ff != "ffmpeg":
        return os.path.dirname(ff)
    return None


def _strip_ansi(s: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", s)


def _stop_hook(_d) -> None:
    """yt-dlp calls this while downloading; raising aborts the download."""
    if STOP_EVENT.is_set():
        raise _Stopped()


def _cleanup_partial(out_dir: str, safe: str) -> None:
    """Remove half-finished files for one song after a Stop."""
    try:
        has_mp3 = os.path.exists(os.path.join(out_dir, f"{safe}.mp3"))
        for name in os.listdir(out_dir):
            if not name.startswith(safe + "."):
                continue
            low = name.lower()
            if low.endswith((".part", ".ytdl", ".temp")) or (
                not has_mp3 and low.endswith((".jpg", ".jpeg", ".webp", ".png", ".webm", ".m4a", ".opus"))
            ):
                try:
                    os.remove(os.path.join(out_dir, name))
                except OSError:
                    pass
    except OSError:
        pass


_LAST_INFO: dict = {}  # metadata of the most recent yt-dlp download (used for cover repair)

# "Best available" keeps YouTube's original audio (M4A/AAC) instead of re-encoding to MP3.
QUALITY = {"best": True, "free": False, "jamendo_id": ""}
LAST_FREE: dict = {}
HQ_SONGS: list[str] = []  # songs that came from YouTube in this run (for the "find better quality" file)


def hq_search_links(song: str) -> list[tuple[str, str]]:
    """Search pages where a better-quality copy can be bought (we only build links, nothing is fetched)."""
    q = urllib.parse.quote_plus(song)
    return [
        ("Bandcamp", f"https://bandcamp.com/search?q={q}"),
        ("Qobuz", f"https://www.qobuz.com/us-en/search?q={q}"),
        ("7digital", f"https://us.7digital.com/search?q={q}"),
    ]


def write_hq_links(out_dir: str, log) -> None:
    """Write a small text file with buy/search links for the songs that only came from YouTube."""
    if not HQ_SONGS:
        return
    path = os.path.join(out_dir, "SEVBY HQ - find better quality.txt")
    lines = [
        "SEVBY HQ - songs that came from YouTube (about 128-160 kbps at best).",
        "If you love one, these links search stores that sell lossless / 320 kbps copies.",
        "Buying from the artist on Bandcamp is the best way to support them.",
        "",
    ]
    for song in HQ_SONGS:
        lines.append(song)
        for name, url in hq_search_links(song):
            lines.append(f"  {name}: {url}")
        lines.append("")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        log(f"{len(HQ_SONGS)} song(s) came from YouTube. Links to find better-quality copies: {path}")
    except OSError:
        pass


def _run_ff(args: list[str]):
    """Run the bundled ffmpeg quietly. Returns CompletedProcess or None if ffmpeg is missing."""
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    try:
        return subprocess.run(
            [ffmpeg_path(), "-hide_banner", *args],
            capture_output=True,
            timeout=90,
            creationflags=flags,
        )
    except Exception:
        return None


def _has_cover(mp3: str) -> bool:
    """True if the MP3 contains embedded art (ffmpeg lists it as a Video stream)."""
    r = _run_ff(["-i", mp3])
    if r is None:
        return True  # can't check \u2192 don't touch the file
    return "Video:" in (r.stderr or b"").decode("utf-8", errors="replace")


def _thumb_urls(info: dict | None) -> list[str]:
    if not info:
        return []
    urls: list[str] = []
    if info.get("thumbnail"):
        urls.append(info["thumbnail"])
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    thumbs.sort(key=lambda t: ((t.get("preference") or 0), (t.get("width") or 0)), reverse=True)
    for t in thumbs:
        if t["url"] not in urls:
            urls.append(t["url"])
    return urls[:5]


_TEMP = threading.local()
MAX_IMAGE_BYTES = net.IMAGE_MAX


def _temp_path(prefix: str, ext: str) -> str:
    """A new, unguessable temp file name; remembered so it is deleted when the song is done."""
    path = os.path.join(tempfile.gettempdir(), f"{prefix}_{uuid.uuid4().hex}{ext}")
    if not hasattr(_TEMP, "files"):
        _TEMP.files = []
    _TEMP.files.append(path)
    return path


def _cleanup_temp() -> None:
    for path in getattr(_TEMP, "files", []):
        try:
            os.remove(path)
        except OSError:
            pass
    _TEMP.files = []


def _read_image(url: str) -> bytes | None:
    """A cover picture from the web: https only, at most 15 MB."""
    if not str(url or "").lower().startswith("https://"):
        return None
    req = urllib.request.Request(url, headers={"User-Agent": SIMPLE_UA})
    with net.urlopen(req, timeout=20, hosts=net.ARTWORK_HOSTS, max_bytes=MAX_IMAGE_BYTES) as resp:
        data = resp.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES or not net.image_kind(data[:16]):
        return None
    return data


def _to_jpg(src: str) -> str | None:
    if src.lower().endswith((".jpg", ".jpeg")):
        return src
    dst = _temp_path("sevby_cover", '.jpg')
    r = _run_ff(["-y", "-i", src, "-q:v", "2", dst])
    return dst if r is not None and r.returncode == 0 and os.path.isfile(dst) else None


def _find_or_fetch_cover(out_dir: str, safe: str, info: dict | None) -> str | None:
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        p = os.path.join(out_dir, safe + ext)
        if os.path.isfile(p):
            jpg = _to_jpg(p)
            if jpg:
                return jpg
    for url in _thumb_urls(info):
        try:
            data = _read_image(url)
        except Exception:
            continue
        if not data:
            continue
        if len(data) < 1000:
            continue
        ext = net.image_kind(data[:16])
        tmp = _temp_path("sevby_thumb", ext)
        try:
            with open(tmp, "wb") as f:
                f.write(data)
        except OSError:
            continue
        jpg = _to_jpg(tmp)
        if jpg:
            return jpg
    return None


def _embed_cover(mp3: str, img: str) -> bool:
    tmp = mp3[:-4] + ".sevby-tmp.mp3"
    r = _run_ff([
        "-y", "-i", mp3, "-i", img,
        "-map", "0:a", "-map", "1:v", "-c", "copy",
        "-id3v2_version", "3",
        "-metadata:s:v", "title=Album cover",
        "-metadata:s:v", "comment=Cover (front)",
        tmp,
    ])
    ok = r is not None and r.returncode == 0 and os.path.isfile(tmp)
    if ok:
        try:
            os.replace(tmp, mp3)
            return True
        except OSError:
            pass
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except OSError:
        pass
    return False


def _ensure_cover(out_dir: str, safe: str, info: dict | None, log) -> None:
    """After a download: make sure the MP3 really has its cover art; repair it if not."""
    mp3 = os.path.join(out_dir, f"{safe}.mp3")
    if not os.path.isfile(mp3):
        return
    try:
        if not _has_cover(mp3):
            img = _find_or_fetch_cover(out_dir, safe, info)
            if img and _embed_cover(mp3, img):
                if log:
                    log("  Cover art was missing \u2014 added it.")
            elif log:
                log("  Note: no cover art could be found for this track.")
    finally:
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            p = os.path.join(out_dir, safe + ext)
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


def _run_ytdlp_module(
    target: str, out_dir: str, safe: str, cookies: bool, embed: bool = True, original: bool = False
) -> tuple[bool, str]:
    opts = {
        "format": "bestaudio[ext=m4a]/bestaudio/best" if original else "bestaudio/best",
        "noplaylist": True,
        "playlist_items": "1",
        "outtmpl": os.path.join(out_dir, safe).replace("%", "%%") + ".%(ext)s",
        "writethumbnail": embed,
        "postprocessors": [] if original else (
            [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"},
                {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
                {"key": "FFmpegMetadata", "add_metadata": True},
                {"key": "EmbedThumbnail"},
            ]
            if embed
            else [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"}]
        ),
        "quiet": True,
        "no_warnings": True,
        "logger": _QuietLogger(),
        "socket_timeout": 30,
        "retries": 3,
        "progress_hooks": [_stop_hook],
        "no_color": True,
    }
    loc = _ffmpeg_location()
    if loc:
        opts["ffmpeg_location"] = loc
    if cookies:
        opts["cookiesfrombrowser"] = ("chrome",)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(target, download=True)
        if isinstance(info, dict) and info.get("entries"):
            entries = [e for e in info["entries"] if e]
            info = entries[0] if entries else info
        _LAST_INFO["info"] = info if isinstance(info, dict) else None
        return True, ""
    except Exception as e:
        if STOP_EVENT.is_set():
            return False, "stopped"
        msg = _strip_ansi(str(e)).strip().splitlines()
        return False, (msg[-1] if msg else "unknown error")


def _run_ytdlp_cli(
    target: str, out_dir: str, safe: str, cookies: bool, embed: bool = True, original: bool = False
) -> tuple[bool, str]:
    out_template = os.path.join(out_dir, safe).replace("%", "%%") + ".%(ext)s"
    cmd = [
        "yt-dlp", "--no-playlist", "--playlist-items", "1", "--no-colors", "-x",
        "--audio-format", "mp3", "--audio-quality", "0",
    ]
    if embed:
        cmd += ["--embed-thumbnail", "--embed-metadata", "--convert-thumbnails", "jpg"]
    loc = _ffmpeg_location()
    if loc:
        cmd.extend(["--ffmpeg-location", loc])
    if cookies:
        cmd.extend(["--cookies-from-browser", "chrome"])
    # "--" ends the options so a URL that begins with "-" can never be read as a yt-dlp flag.
    # It must come last: yt-dlp reads everything after it as a URL.
    cmd += ["-o", out_template, "--", target]
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, timeout=240, creationflags=flags
        )
        if r.returncode == 0:
            return True, ""
        err = (r.stderr or r.stdout or "").strip().splitlines()
        return False, (err[-1] if err else "unknown error")
    except subprocess.TimeoutExpired:
        return False, "timed out"
    except FileNotFoundError:
        return False, "yt-dlp not found \u2014 run: pip install -U yt-dlp"
    except Exception as e:
        return False, str(e)


def _song_files(out_dir: str, safe: str) -> set:
    try:
        return {n for n in os.listdir(out_dir) if n.startswith(safe + ".")}
    except OSError:
        return set()


def _new_audio_ok(out_dir: str, safe: str, before: set, original: bool = False) -> bool:
    """Judge what this download added by content. Anything that isn't audio, a cover or lyrics is removed."""
    bad = good_audio = False
    for name in _song_files(out_dir, safe) - before:
        ext = name[len(safe):].lower()
        # only "<song>.<extension>": partial files are the downloader's, and longer names are other files
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext) or ext in (".part", ".ytdl", ".temp"):
            continue
        if ext in net.IMAGE_EXTS or ext in (".lrc", ".txt"):
            continue
        path = os.path.join(out_dir, name)
        good = net.is_audio_file(path)
        if original and not good:      # in-between formats that _finalize_original turns into .m4a / .mp3
            head = net.file_head(path)
            good = (ext == ".webm" and head.startswith(b"\x1aE\xdf\xa3")) or (ext == ".mp4" and head[4:8] == b"ftyp")
        if good:
            good_audio = True
        else:
            bad = True
            try:
                os.remove(path)
            except OSError:
                pass
    return good_audio or not bad


def _download(
    target: str, out_dir: str, safe: str, allow_cookies: bool, log=None, embed: bool = True,
    original: bool = False,
) -> tuple[bool, str]:
    _LAST_INFO.clear()
    before = _song_files(out_dir, safe)
    if yt_dlp is None:
        original = False  # keeping the original audio needs the yt-dlp module
    base = _run_ytdlp_module if yt_dlp is not None else _run_ytdlp_cli
    runner = lambda t, o, sf, ck, em: base(t, o, sf, ck, em, original)
    ok, err = runner(target, out_dir, safe, False, embed)
    if not ok and not STOP_EVENT.is_set() and any(k in err.lower() for k in ("403", "forbidden")):
        time.sleep(3)  # YouTube sometimes refuses one request; try once more
        ok, err = runner(target, out_dir, safe, False, embed)
    if not ok and not STOP_EVENT.is_set() and allow_cookies and any(
        k in err.lower() for k in ("sign in", "bot", "cookie", "age", "confirm", "403", "forbidden")
    ):
        ok, err2 = runner(target, out_dir, safe, True, embed)
        err = err2 or err
    if not ok and not STOP_EVENT.is_set() and _NET_ERR_RE.search(err or ""):
        for delay in (5, 15):
            if log:
                log(f"  Network problem \u2013 retrying in {delay} s\u2026")
            for _ in range(delay * 5):
                if STOP_EVENT.is_set():
                    break
                time.sleep(0.2)
            if STOP_EVENT.is_set():
                break
            ok, err = runner(target, out_dir, safe, False, embed)
            if ok or not _NET_ERR_RE.search(err or ""):
                break
        if not ok and _NET_ERR_RE.search(err or "") and log:
            log("  Tip: the internet connection dropped. Run the list again later.")
    if STOP_EVENT.is_set() and not ok:
        _cleanup_partial(out_dir, safe)
        err = "stopped"
    elif ok and not _new_audio_ok(out_dir, safe, before, original):
        return False, "the download wasn't an audio file, so it was removed"
    elif ok and embed and not original:
        _ensure_cover(out_dir, safe, _LAST_INFO.get("info"), log)
    return ok, err


def _already_exists(out_dir: str, safe: str) -> bool:
    return existing_song(out_dir, safe) is not None


# \u2500\u2500 Tags & cover art \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500

def meta_for(song: str) -> dict:
    """Tag info for a song: full Spotify details if we have them, else parsed from 'Artist - Title'."""
    if song in SONG_META:
        return SONG_META[song]
    artist, title = _split_query(song)
    meta = {"title": title}
    if artist:
        meta["artist"] = re.sub(r"\s*,\s*", ", ", artist)
    return meta


def _crop_box(src: str) -> tuple[int, int, int, int, int, int] | None:
    """Find black bars with ffmpeg's cropdetect. Returns (W, H, x, y, iw, ih) or None."""
    r = _run_ff(["-loop", "1", "-framerate", "10", "-t", "0.8", "-i", src,
                 "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"])
    if r is None:
        return None
    text = (r.stderr or b"").decode("utf-8", errors="replace")
    crops = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", text)
    size = re.search(r"Stream #\d+:\d+.*?Video:.*?, (\d{2,5})x(\d{2,5})", text)
    if not crops or not size:
        return None
    w, h, x, y = (int(v) for v in crops[-1])
    return w, h, x, y, int(size.group(1)), int(size.group(2))


def _square_jpg(src: str) -> str | None:
    """Make a square cover from a video thumbnail: trim black bars that are the same on both sides,
    then crop the centre square if the picture is nearly square, else show it whole on a black square."""
    dst = _temp_path("sevby_square", '.jpg')
    vf = []
    box = _crop_box(src)
    cw = ch = None
    if box:
        w, h, x, y, iw, ih = box
        left, right, top, bottom = x, iw - (x + w), y, ih - (y + h)
        tx = x if (abs(left - right) <= 3 and left >= iw * 0.02) else 0
        ty = y if (abs(top - bottom) <= 3 and top >= ih * 0.02) else 0
        cw, ch = iw - 2 * tx, ih - 2 * ty
        if tx or ty:
            vf.append(f"crop={cw}:{ch}:{tx}:{ty}")
    if cw is None:
        r0 = _run_ff(["-i", src])
        m = re.search(r"Video:.*?, (\d{2,5})x(\d{2,5})", (r0.stderr or b"").decode("utf-8", "replace")) if r0 else None
        if m:
            cw, ch = int(m.group(1)), int(m.group(2))
    if cw and ch:
        if cw / ch <= 1.25 and ch / cw <= 1.25:
            side = min(cw, ch)
            vf.append(f"crop={side}:{side}")
        else:
            side = max(cw, ch)
            vf.append(f"scale={side}:{side}:force_original_aspect_ratio=decrease,pad={side}:{side}:(ow-iw)/2:(oh-ih)/2:black")
    else:
        vf.append("crop=min(iw\\,ih):min(iw\\,ih)")
    r = _run_ff(["-y", "-i", src, "-vf", ",".join(vf), "-frames:v", "1", "-q:v", "2", dst])
    return dst if r is not None and r.returncode == 0 and os.path.isfile(dst) else None


def _fetch_image(url: str) -> str | None:
    try:
        data = _read_image(url)
    except Exception:
        return None
    if not data:
        return None
    if len(data) < 1000:
        return None
    ext = ".png" if data[:8] == b"\x89PNG\r\n\x1a\n" else (".webp" if data[:4] == b"RIFF" else ".jpg")
    tmp = _temp_path("sevby_cover_dl", ext)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
    except OSError:
        return None
    return _to_jpg(tmp)


def _apply_tags(mp3: str, meta: dict, cover: str | None = None, wipe: bool = False) -> bool:
    """Write ID3 tags (and optionally a cover) into an MP3 without re-encoding."""
    tmp = mp3[:-4] + ".sevby-tmp.mp3"
    args = ["-y", "-i", mp3]
    if cover:
        args += ["-i", cover, "-map", "0:a", "-map", "1:v"]
    else:
        args += ["-map", "0"]  # keep the audio and any cover already inside
    args += ["-c", "copy", "-id3v2_version", "3", "-write_id3v1", "1"]
    if wipe:
        args += ["-map_metadata", "-1"]  # drop yt-dlp / YouTube junk tags
    track = meta.get("track") or 0
    tags = {
        "title": meta.get("title"),
        "artist": meta.get("artist"),
        "album_artist": meta.get("album_artist") or meta.get("artist"),
        "album": meta.get("album"),
        "date": meta.get("year"),
        "track": (f"{track}/{meta['track_total']}" if track and meta.get("track_total")
                  else (str(track) if track else None)),
    }
    for k, v in tags.items():
        if v:
            args += ["-metadata", f"{k}={v}"]
    if cover:
        args += ["-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
    args.append(tmp)
    r = _run_ff(args)
    if r is not None and r.returncode == 0 and os.path.isfile(tmp):
        try:
            os.replace(tmp, mp3)
            return True
        except OSError:
            pass
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except OSError:
        pass
    return False


def _apply_tags_m4a(path: str, meta: dict, cover: str | None = None) -> bool:
    """Write MP4/M4A tags (and optionally a cover) without re-encoding the audio."""
    tmp = path[:-4] + ".sevby-tmp.m4a"
    args = ["-y", "-i", path]
    if cover:
        args += ["-i", cover, "-map", "0:a", "-map", "1:v", "-disposition:v:0", "attached_pic"]
    else:
        args += ["-map", "0:a"]
    args += ["-c", "copy", "-map_metadata", "-1"]  # drop YouTube junk tags
    track = meta.get("track") or 0
    tags = {
        "title": meta.get("title"),
        "artist": meta.get("artist"),
        "album_artist": meta.get("album_artist") or meta.get("artist"),
        "album": meta.get("album"),
        "date": meta.get("year"),
        "track": (f"{track}/{meta['track_total']}" if track and meta.get("track_total")
                  else (str(track) if track else None)),
    }
    for k, v in tags.items():
        if v:
            args += ["-metadata", f"{k}={v}"]
    args.append(tmp)
    r = _run_ff(args)
    if r is not None and r.returncode == 0 and os.path.isfile(tmp):
        try:
            os.replace(tmp, path)
            return True
        except OSError:
            pass
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except OSError:
        pass
    return False


def _finalize_original(out_dir: str, safe: str, info: dict | None, meta: dict, log) -> str:
    """Tag a YouTube download that kept its original audio. Returns a short quality label.
    M4A is tagged as-is. Anything else (Opus/WebM) is converted to MP3 like the standard mode."""
    src = None
    for ext in ("m4a", "mp4", "webm", "opus", "ogg", "mp3"):
        cand = os.path.join(out_dir, f"{safe}.{ext}")
        if os.path.isfile(cand):
            src = cand
            break
    if not src:
        return "?"
    abr = (info or {}).get("abr")
    kbps = f" ~{int(round(abr))} kbps" if abr else ""
    ext = src.rsplit(".", 1)[-1].lower()
    if ext in ("m4a", "mp4"):
        if ext == "mp4":
            new = os.path.join(out_dir, f"{safe}.m4a")
            try:
                os.replace(src, new)
                src = new
            except OSError:
                pass
        try:
            cover = _fetch_image(meta["cover_url"]) if meta.get("cover_url") else None
            if not cover:
                raw = _find_or_fetch_cover(out_dir, safe, info)
                cover = _square_jpg(raw) if raw else None
            if not _apply_tags_m4a(src, meta, cover):
                log("  Note: couldn't write tags for this track.")
            elif not cover:
                log("  Note: no cover art could be found for this track.")
        finally:
            _remove_loose_images(out_dir, safe)
        return f"YouTube original audio (M4A/AAC{kbps})"
    # Not M4A: convert to MP3 so tags and cover work everywhere
    mp3 = os.path.join(out_dir, f"{safe}.mp3")
    r = _run_ff(["-y", "-i", src, "-vn", "-c:a", "libmp3lame", "-q:a", "0", mp3])
    if r is not None and r.returncode == 0 and os.path.isfile(mp3):
        try:
            os.remove(src)
        except OSError:
            pass
        _finalize_youtube(out_dir, safe, info, meta, log)
        return "YouTube, converted to MP3 (no M4A version was available)"
    return "YouTube (kept as " + ext + ", could not convert)"


def _remove_loose_images(out_dir: str, safe: str) -> None:
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        p = os.path.join(out_dir, safe + ext)
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass


def _finalize_youtube(out_dir: str, safe: str, info: dict | None, meta: dict, log) -> None:
    """Give a YouTube download proper tags and a square cover (Spotify's if we have it)."""
    mp3 = os.path.join(out_dir, f"{safe}.mp3")
    if not os.path.isfile(mp3):
        return
    try:
        cover = _fetch_image(meta["cover_url"]) if meta.get("cover_url") else None
        if not cover:
            raw = _find_or_fetch_cover(out_dir, safe, info)
            cover = _square_jpg(raw) if raw else None
        if not _apply_tags(mp3, meta, cover, wipe=True):
            log("  Note: couldn't write tags for this track.")
        elif not cover:
            log("  Note: no cover art could be found for this track.")
    finally:
        _remove_loose_images(out_dir, safe)


# \u2500\u2500 YouTube matching \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500

_UNWANTED = (
    "live", "remix", "cover", "karaoke", "instrumental", "sped up", "slowed", "reverb",
    "nightcore", "8d", "bass boosted", "mashup", "reaction", "acoustic", "tribute",
    "extended", "1 hour", "10 hours", "full album", "loop",
)


def _words(s: str) -> list[str]:
    return re.findall(r"\w+", (s or "").lower().replace("&", " and "))


def score_youtube_result(entry: dict, query: str, meta: dict, index: int = 0) -> float:
    """Higher = more likely the right recording. Uses length, title, channel, and 'bad version' words."""
    title = (entry.get("title") or "")
    chan = (entry.get("channel") or entry.get("uploader") or "")
    t_low = title.lower()
    wanted = " ".join([query, meta.get("title") or "", meta.get("artist") or ""]).lower()
    score = -0.5 * index

    # Length vs. the real track length (Spotify) - the strongest signal
    target = meta.get("duration") or 0
    dur = entry.get("duration")
    if not dur:
        score -= 20  # live streams / unknown length
    elif target:
        diff = abs(dur - target)
        score += 40 if diff <= 3 else 28 if diff <= 8 else 12 if diff <= 15 else -15 if diff <= 40 else -45
    else:
        score += -25 if dur > 600 else (-10 if dur < 60 else 0)

    # Title / artist words
    song_title = meta.get("title") or _split_query(query)[1]
    tw = set(_words(song_title))
    if tw:
        score += 25 * len(tw & set(_words(title))) / len(tw)
    aw = set(_words(meta.get("artist") or _split_query(query)[0]))
    if aw:
        score += 15 * len(aw & set(_words(title + " " + chan))) / len(aw)

    # Official-ish sources
    if chan.lower().endswith("- topic"):
        score += 20
    if "official audio" in t_low:
        score += 6
    elif "official" in t_low:
        score += 2

    # Wrong versions (unless the user actually asked for them)
    penalty = 0
    for w in _UNWANTED:
        if re.search(r"\b" + re.escape(w) + r"\b", t_low) and not re.search(
            r"\b" + re.escape(w) + r"\b", wanted
        ):
            penalty += 30
    score -= min(penalty, 60)
    return score


def rank_youtube_results(entries: list[dict], query: str, meta: dict) -> list[tuple[float, dict]]:
    scored = [(score_youtube_result(e, query, meta, i), e) for i, e in enumerate(entries)]
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored


def search_youtube_candidates(query: str, n: int = 8) -> list[dict]:
    """Top YouTube search results (title, length, channel) without downloading anything."""
    if yt_dlp is None:
        return []
    opts = {
        "quiet": True, "no_warnings": True, "logger": _QuietLogger(), "no_color": True,
        "extract_flat": True, "skip_download": True, "socket_timeout": 30,
    }
    for attempt in range(2):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
            return [e for e in (info or {}).get("entries") or [] if e and (e.get("id") or e.get("url"))]
        except Exception:
            if STOP_EVENT.is_set():
                return []
            time.sleep(2)
    return []


def _fmt_len(sec) -> str:
    try:
        sec = int(sec)
        return f"{sec // 60}:{sec % 60:02d}"
    except Exception:
        return "?:??"


def _bc_stream_ok(u) -> str:
    u = (u or "") if isinstance(u, str) else ""
    if any(c in u for c in "@\\") or any(c.isspace() for c in u):
        return ""                         # parsers disagree on such links: never follow them
    if u.startswith("//"):
        u = "https:" + u
    host = (urllib.parse.urlsplit(u).hostname or "").lower()
    if not u.startswith("https://"):
        return ""
    if host == "bcbits.com" or host.endswith(".bcbits.com"):
        return u
    if host == "bandcamp.com" and urllib.parse.urlsplit(u).path == "/stream_redirect":
        try:                          # the app API's link: follow it to the bcbits.com stream itself
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with net.urlopen(req, timeout=20) as resp:
                final = resp.geturl()
            fh = (urllib.parse.urlsplit(final).hostname or "").lower()
            if final.startswith("https://") and (fh == "bcbits.com" or fh.endswith(".bcbits.com")):
                return final
        except Exception:
            pass
    return ""


def _bc_get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with net.urlopen(req, timeout=20) as resp:
        return resp.read(4_000_000).decode("utf-8", "replace")


def bandcamp_stream_url(band_id, track_id, page_url: str = "") -> str:
    """The track's 128 kbps MP3 stream (the same one its page plays), or ''. Used when yt-dlp gets a browser
    check ("Client Challenge"): plain requests still get Bandcamp's app API and the track page."""
    try:
        q = urllib.parse.urlencode({"band_id": int(band_id), "tralbum_type": "t", "tralbum_id": int(track_id)})
        data = json.loads(_bc_get(f"https://bandcamp.com/api/mobile/24/tralbum_details?{q}"))
        for t in data.get("tracks") or []:
            u = _bc_stream_ok(((t or {}).get("streaming_url") or {}).get("mp3-128"))
            if u:
                return u
    except Exception:
        pass
    host = (urllib.parse.urlsplit(page_url or "").hostname or "").lower()
    if page_url.startswith("https://") and (host == "bandcamp.com" or host.endswith(".bandcamp.com")):
        try:
            m = re.search(r'data-tralbum="([^"]+)"', _bc_get(page_url))
            if m:
                import html as _html
                tralbum = json.loads(_html.unescape(m.group(1)))
                for t in tralbum.get("trackinfo") or []:
                    u = _bc_stream_ok(((t or {}).get("file") or {}).get("mp3-128"))
                    if u:
                        return u
        except Exception:
            pass
    return ""


def download_bandcamp_mp3(bc_url: str, query: str, out_dir: str, log, bc: dict | None = None) -> bool:
    """Download a Bandcamp track page as MP3. Returns True on success.
    bc: the search result (band_id / track_id) for the app-API fallback when the page is blocked."""
    safe = sanitize_filename(query)
    if _already_exists(out_dir, safe):
        log(f"  SKIP (exists): {safe}")
        return True
    ok, err = _download(bc_url, out_dir, safe, allow_cookies=False, log=log)
    if not ok and err != "stopped" and not STOP_EVENT.is_set() and bc:
        stream = bandcamp_stream_url(bc.get("band_id"), bc.get("track_id"), bc_url)
        if stream:
            log("  Bandcamp's page is behind a browser check – using its app stream instead")
            ok, err = _download(stream, out_dir, safe, allow_cookies=False, log=log)
    if ok:
        log(f"  OK (Bandcamp) \u2192 {safe}.mp3" + ("  [Bandcamp stream, 128 kbps MP3]" if QUALITY["best"] else ""))
    elif err == "stopped":
        log("  Stopped.")
    else:
        log(f"  Bandcamp download failed: {err}")
    return ok


def _alt_youtube_queries(artist: str, title: str) -> list[str]:
    """Other ways to word the YouTube search when 'Artist - Title' finds nothing usable."""
    a, t = (artist or "").strip(), clean_title(title or "") or (title or "").strip()
    if not t:
        return []
    out = []
    if a:
        out += [f"{a} {t} official audio", f"{t} {a}", f"{a} - Topic {t}"]
    else:
        out += [f"{t} official audio"]
    return out


def download_youtube_mp3(query: str, out_dir: str, log, use_cookies: bool | None = None) -> bool:
    if use_cookies is None:
        # Off unless switched on (Settings > Advanced): retrying with Chrome's sign-in ties the download to your
        # Google account, which YouTube can flag.
        use_cookies = bool(load_config().get("use_browser_cookies", False))
    safe = sanitize_filename(query)
    if _already_exists(out_dir, safe):
        log(f"  SKIP (exists): {safe}")
        return True
    meta = dict(meta_for(query))
    if query not in SONG_META and meta.get("artist"):
        it = itunes_lookup(meta["artist"], meta.get("title") or "", query)
        if it:
            for k, v in it.items():
                if v and not meta.get(k) and not k.endswith("_canon"):
                    meta[k] = v
            apply_canon(meta, it)

    # Pick the best-matching video (right length, not a live/remix version) instead of the first hit.
    targets: list[str] = []
    ranked = rank_youtube_results(search_youtube_candidates(query), query, meta)
    # Drop videos whose title shares (almost) nothing with the wanted song title.
    _tw = set(_words(meta.get("title") or _split_query(query)[1]))
    if _tw:
        ranked = [(sc, e) for sc, e in ranked
                  if len(_tw & set(_words((e.get("title") or "")))) / len(_tw) >= 0.5]
    if not ranked:
        # Short or common titles ("Duel") can be crowded out of the first results: try other wordings, and
        # only accept a video whose title or channel also names the artist.
        _art = meta.get("artist") or _split_query(query)[0]
        _aw = set(_words(_art))
        _ti = meta.get("title") or _split_query(query)[1]
        for q2 in _alt_youtube_queries(_art, _ti):
            if STOP_EVENT.is_set():
                break
            r2 = rank_youtube_results(search_youtube_candidates(q2, 15), query, meta)
            r2 = [(sc, e) for sc, e in r2
                  if _tw and len(_tw & set(_words(e.get("title") or ""))) / len(_tw) >= 0.5
                  and _aw and len(_aw & set(_words((e.get("title") or "") + " " + (e.get("channel") or e.get("uploader") or "")))) / len(_aw) >= 0.5]
            if r2:
                log("  (found with a different search wording)")
                ranked = r2
                break
    if not ranked:
        log("  FAIL: no matching video found on YouTube")
        return False
    for score, entry in ranked[:2]:
        url = entry.get("url") or ""
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={entry.get('id')}"
        if not targets:
            log(
                f"  Match: {entry.get('title')} [{_fmt_len(entry.get('duration'))}]"
                + (f" \u2014 {entry.get('channel') or entry.get('uploader')}" if (entry.get('channel') or entry.get('uploader')) else "")
                + ("" if score >= 20 else "  (best guess)")
            )
        targets.append(url)

    original = bool(QUALITY["best"]) and yt_dlp is not None
    ok, err = False, "no result"
    for target in targets:
        ok, err = _download(target, out_dir, safe, allow_cookies=use_cookies, log=log, embed=False,
                            original=original)
        if ok or STOP_EVENT.is_set():
            break
    if ok and original:
        label = _finalize_original(out_dir, safe, _LAST_INFO.get("info"), meta, log)
        final = next((f"{safe}.{e}" for e in ("m4a", "mp3") if os.path.isfile(os.path.join(out_dir, f"{safe}.{e}"))), safe)
        log(f"  OK \u2192 {final}  [{label}]")
        HQ_SONGS.append(query)
    elif ok:
        _finalize_youtube(out_dir, safe, _LAST_INFO.get("info"), meta, log)
        log(f"  OK \u2192 {safe}.mp3")
        HQ_SONGS.append(query)
    elif err == "stopped":
        log("  Stopped.")
    else:
        log(f"  FAIL: {err}")
        if "403" in err or "forbidden" in err.lower():
            log("  Tip: YouTube changes often \u2014 update yt-dlp (pip install -U yt-dlp) and rebuild SEVBY.")
    return ok


# -- Matching rules shared with the Android app: Bandcamp choice, iTunes album info, skip rules ------

VERSION_WORDS = ("remix", "live", "instrumental", "acoustic", "cover", "edit", "mix", "version", "karaoke")
_COMPILATION_RE = re.compile(
    r"compilation|\bvol\b|volume|various|sampler|presents|best of|collection|anthology|\b\d{2,3}\b", re.I)
_NET_ERR_RE = re.compile(
    r"getaddrinfo|name or service not known|temporary failure|timed out|timeout|connection reset|"
    r"connection aborted|network is unreachable|remote end closed|urlopen error|connection refused|"
    r"no route to host|server disconnected", re.I)


def _alnum(s: str) -> str:
    """Letters and digits only, lower-case, no accents, '&' = 'and' (so 'M.A.D.E.S' == 'mades', 'Beyoncé' ==
    'beyonce'). Same as Matching.norm on Android."""
    s = unicodedata.normalize("NFD", (s or "").replace("&", " and "))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[\W_]+", "", s.lower())


def clean_title(t: str) -> str:
    """Drop (feat. ...), (Remastered), (Original Mix), (Explicit) ... and a trailing '- 2011 Remaster'."""
    t = re.sub(
        r"[\(\[][^\)\]]*\b(feat|ft|featuring|remaster|remastered|original mix|original version|explicit|clean)\b[^\)\]]*[\)\]]",
        " ", t or "", flags=re.I)
    t = re.sub(r"\s+-\s+(\d{4}\s+)?remaster(ed)?(\s+\d{4})?\s*$", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def artists_of(artist: str) -> list[str]:
    parts = re.split(r"\s*[,&]\s*|\s+(?:feat\.?|ft\.?|featuring|x|and)\s+", artist or "", flags=re.I)
    out = [a for a in (_alnum(x) for x in parts) if a]
    return out or ([_alnum(artist)] if _alnum(artist) else [])


def version_set(text: str) -> set[str]:
    low = re.sub(r"\boriginal\s+(mix|version)\b", " ", (text or "").lower())
    return {w for w in VERSION_WORDS if re.search(r"\b" + w + r"\b", low)}


_LEAD_ARTICLE_RE = re.compile(r"^\s*(the|an|a)\s+", re.I)


def _title_key(t: str) -> str:
    """Letters and digits of a title, ignoring (feat. ...) / (Remastered) parts and a leading The / A / An."""
    return _alnum(_LEAD_ARTICLE_RE.sub("", clean_title(t)))


def _title_eq(a: str, b: str) -> bool:
    return bool(_title_key(a)) and _title_key(a) == _title_key(b)


# "Blossom, Part 1" / "Blossom (Pt. 1)" / "Blossom - Part One": a bare "Blossom" means the first part.
_PART1_RE = re.compile(r"[\s,:\-\u2013\u2014(\[]*\b(?:part|pt)\.?\s*(?:1|one|i)\s*[)\]]?\s*$", re.I)


def _part1_base(t: str) -> str:
    c = clean_title((t or "")[:300])
    b = _PART1_RE.sub("", c).strip()
    return b if b and b != c else ""


def _title_match(apple_title: str, typed_title: str) -> int:
    """2 = same title (capitals / punctuation / a leading 'The' aside), 1 = Apple's title is 'Part 1' of what
    was typed ('Blossom' -> 'Blossom, Part 1'), 0 = a different title."""
    if _title_eq(apple_title, typed_title):
        return 2
    base = _part1_base(apple_title)
    typed = (typed_title or "")[:300]
    if base and _title_eq(base, _PART1_RE.sub("", clean_title(typed)).strip() or typed):
        return 1
    return 0


def _line_match(line: str, apple_artist: str, apple_title: str) -> int:
    """For a line typed without ' - ' ('Lustre Blossom', 'Blossom Lustre'): 2 / 1 / 0 as in _title_match, but
    only when the line is exactly the artist and the title, in either order, and nothing else."""
    want = _alnum(clean_title(line))
    if not want or not apple_artist or not apple_title:
        return 0
    artists = {_alnum(apple_artist), _alnum(_LEAD_ARTICLE_RE.sub("", apple_artist))} - {""}
    full = clean_title(apple_title)
    for level, t in ((2, full), (2, _LEAD_ARTICLE_RE.sub("", full)), (1, _part1_base(apple_title))):
        k = _alnum(t)
        if k and any(want in (a + k, k + a) for a in artists):
            return level
    return 0


def _strip_artist_prefix(name: str, artists: list[str]) -> str:
    m = re.match(r"^(.*?)\s+[-\u2013\u2014]\s+(.+)$", name or "")
    if m and any(a and (a in _alnum(m.group(1)) or _alnum(m.group(1)) in a) for a in artists if _alnum(m.group(1))):
        return m.group(2)
    return name or ""


def _host_label(url: str) -> str:
    m = re.match(r"https?://([^./]+)\.", url or "")
    return m.group(1).lower() if m else ""


_BC_BADVER_RE = re.compile(
    r"remake|re-?record|tribute|\bcovers?\b|bootleg|karaoke|\bdubs?\b|made famous|originally (performed|by)|"
    r"in the style of|\bversions?\b|rerecord|lullaby|8-?bit|piano (version|tribute)", re.I)


def _plain(s: str) -> str:
    """Lower-case letters and digits only, accents removed ('Sigur R\u00f3s' -> 'sigurros')."""
    import unicodedata
    s = unicodedata.normalize("NFD", (s or "").replace("&", " and "))
    return re.sub(r"[\W_]+", "", "".join(c for c in s if unicodedata.category(c) != "Mn").lower())


def _host_is_artist(url: str, cands: list[str]) -> bool:
    """True if the page's web address belongs to the artist: artist.bandcamp.com, or the artist's own
    domain such as store.sigurros.com. Pages run by DJs, fans or compilation accounts that merely credit
    the artist (a remix, a cover, a re-upload) are not accepted."""
    m = re.match(r"https?://([^/]+)", url or "")
    if not m:
        return False
    labels = m.group(1).lower().split(".")
    names = [labels[0]]
    if len(labels) >= 3 and not m.group(1).lower().endswith("bandcamp.com"):
        names.append(labels[-2])
    names = [_plain(n) for n in names if n]
    variants = []
    for a in cands:
        for v in (_plain(a), _plain(a.replace("&", " "))):
            if v and v not in variants:
                variants.append(v)
    for a in variants:
        for h in names:
            if h and (a == h or ((a in h or h in a) and min(len(a), len(h)) / max(len(a), len(h)) >= 0.75)):
                return True
    return False


def bc_choose(results: list[dict], query: str) -> dict | None:
    """Pick the right Bandcamp TRACK: same title, same artist, same kind of version."""
    artist, title = _split_query(query)
    if not artist or not title:
        return None  # a line without an artist is never matched (it goes to YouTube)
    want_artists = artists_of(artist)
    want_ver = version_set(title)
    pool: list[tuple[float, dict, bool]] = []
    for i, r in enumerate(results):
        url = r.get("url") or ""
        if "/track/" not in url:
            continue
        name = _strip_artist_prefix(r.get("name") or "", want_artists)
        if not _title_eq(name, title):
            continue
        band = _alnum(r.get("band_name") or "")
        # The page must belong to the artist itself (not "Queen Mary band", a tribute or a bootleg page):
        # the band name must equal the artist, or at least be mostly made of it.
        cands = want_artists + [_alnum(artist)]
        if not band or not any(
                a and (a == band or ((a in band or band in a) and min(len(a), len(band)) / max(len(a), len(band)) >= 0.75))
                for a in cands):
            continue
        if version_set(name) != want_ver:
            continue
        own = _host_is_artist(url, cands + [artist])
        album_txt = r.get("album_name") or ""
        if _BC_BADVER_RE.search(name + " " + album_txt) and not _BC_BADVER_RE.search(query):
            continue  # remake / tribute / cover / bootleg / "dubs" release
        if re.search(r"\blive\b|unplugged|in concert", album_txt, re.I) and "live" not in want_ver:
            continue
        score = -0.001 * i
        host = _host_label(url)
        if host and any(host == a or host in a or a in host for a in want_artists if len(a) > 2):
            score += 10
        album = r.get("album_name") or ""
        if album:
            score += -5 if _COMPILATION_RE.search(album) else 2
        pool.append((score, r, own))
    # 1. The artist's own page (artist.bandcamp.com or the artist's domain) wins.
    for score, r, own in sorted(pool, key=lambda x: x[0], reverse=True):
        if own:
            return r
    # 2. Another account (a label, a DJ, a fan, a compilation) is only trusted when its album is the
    #    same album Apple lists for this song. This stops re-uploads, covers and "various" pages that
    #    merely credit the artist.
    others = sorted((x for x in pool if not x[2]), key=lambda x: x[0], reverse=True)
    if others:
        try:
            it = itunes_lookup(artist, title, query)
        except Exception:
            it = None
        real_album = (it or {}).get("album") or ""
        if real_album:
            for score, r, own in others:
                if _title_eq(r.get("album_name") or "", real_album):
                    return r
    return None


_ITUNES_CACHE: dict = {}


def _device_country() -> str:
    try:
        import locale

        loc = (locale.getlocale()[0] or locale.getdefaultlocale()[0] or "")
        m = re.search(r"[_-]([A-Za-z]{2})$", loc)
        if m:
            return m.group(1).upper()
        names = {"australia": "AU", "united states": "US", "united kingdom": "GB", "canada": "CA",
                 "germany": "DE", "france": "FR", "new zealand": "NZ", "ireland": "IE"}
        for k, v in names.items():
            if k in loc.lower():
                return v
    except Exception:
        pass
    return "US"


def itunes_choose(results: list[dict], artist: str, title: str, line: str) -> dict | None:
    typed_artists = artists_of(artist)
    want_ver = version_set(title)
    wants_live = "live" in want_ver
    best, best_score = None, -999.0
    if not typed_artists:
        # 'Hotel California' is a song title, not artist 'Hotel' + 'California': if any result's title alone
        # is the whole line, don't guess an artist.
        whole = _title_key(line or title)
        if any(_title_key(r.get("trackName", "")) == whole for r in results):
            return None
    for i, r in enumerate(results):
        ra = _alnum(r.get("artistName", ""))
        if not ra:
            continue
        if typed_artists:
            if not any(a in ra or ra in a for a in typed_artists):
                continue
            level = _title_match(r.get("trackName", ""), title)
            want_artists = typed_artists
        else:  # no ' - ' in the line: it must be exactly artist + title, in either order
            level = _line_match(line or title, r.get("artistName", ""), r.get("trackName", ""))
            want_artists = artists_of(r.get("artistName", ""))
        if not level:
            continue
        if version_set(r.get("trackName", "")) != want_ver:
            continue
        album = r.get("collectionName") or ""
        if re.search(r"\blive\b|unplugged|in concert", album, re.I) and not wants_live:
            continue
        score = 0.0 if level == 2 else -20.0  # an exact title always beats 'Part 1'
        cart = (r.get("collectionArtistName") or "")
        if cart and (cart.lower().startswith("various") or not any(
                a in _alnum(cart) or _alnum(cart) in a for a in want_artists)):
            score -= 10
        if _COMPILATION_RE.search(album):
            score -= 5
        if re.search(r"expanded|deluxe|anniversary|remaster|reissue|special edition|bonus", album, re.I):
            score -= 1
        if album and not re.search(r"\s-\s(single|ep)\s*$", album, re.I):
            score += 2
        score -= 0.0001 * i
        rd = (r.get("releaseDate") or "")[:10]
        # ties go to the earliest release
        if score > best_score or (abs(score - best_score) < 0.001 and rd and best and rd < (best.get("releaseDate") or "9")[:10]):
            best, best_score = r, score
    return best


def apply_canon(meta: dict, it: dict | None) -> None:
    """Use Apple's spelling and capitals for the title / artist tags when they only differ from the typed
    line in capitals, punctuation or a leading 'The' ('kataklysm - black sheep' -> Kataklysm / The Black Sheep)."""
    if not it:
        return
    t, a = it.get("title_canon"), it.get("artist_canon")
    if t and meta.get("title") and _title_match(t, meta["title"]):
        meta["title"] = t
    if a and meta.get("artist") and _alnum(a) == _alnum(meta["artist"]):
        meta["artist"] = a


def canonical_line(song: str) -> str:
    """'kataklysm - black sheep' / 'KATAKLYSM - The BLACK sheep' -> 'Kataklysm - The Black Sheep' when Apple Music
    knows the song and the only differences are capitals, punctuation or a leading 'The'. Otherwise unchanged."""
    if song in SONG_META or STOP_EVENT.is_set():
        return song
    artist, title = _split_query(song)
    if not title:
        return song
    try:
        it = itunes_lookup(artist, title, song)
    except Exception:
        return song
    if not artist:  # 'Lustre Blossom' -> 'Lustre - Blossom, Part 1' (only an exact artist + title match)
        if it and it.get("artist_canon") and it.get("title_canon"):
            return f"{it['artist_canon']} - {it['title_canon']}"
        return song
    meta = {"artist": artist, "title": title}
    apply_canon(meta, it)
    if meta["artist"] == artist and meta["title"] == title:
        return song
    return f"{meta['artist']} - {meta['title']}"


def itunes_lookup(artist: str, title: str, line: str = "") -> dict | None:
    """Album / year / track / cover / length for a song from the iTunes Search API (no key needed)."""
    key = (_alnum(artist), _alnum(title))
    if key in _ITUNES_CACHE:
        return _ITUNES_CACHE[key]
    found = None
    countries = [_device_country()] + (["US"] if _device_country() != "US" else [])
    for cc in countries:
        if STOP_EVENT.is_set():
            break
        q = urllib.parse.urlencode({"term": f"{artist} {clean_title(title)}", "media": "music",
                                    "entity": "song", "limit": 25, "country": cc})
        data = None
        for delay in (0, 5, 15):
            if delay:
                time.sleep(delay)
            data = _free_json("https://itunes.apple.com/search?" + q)
            if data is not None:
                break
        r = itunes_choose((data or {}).get("results") or [], artist, title, line)
        if r:
            album = re.sub(r"\s-\s(Single|EP)\s*$", "", r.get("collectionName") or "", flags=re.I).strip()
            art = r.get("artworkUrl100") or ""
            found = {
                "album": album or None,
                "year": (r.get("releaseDate") or "")[:4] or None,
                "track": r.get("trackNumber") or None,
                "track_total": r.get("trackCount") or None,
                "duration": (r.get("trackTimeMillis") or 0) / 1000.0 or None,
                "cover_url": re.sub(r"/\d+x\d+bb", "/1000x1000bb", art) if art else None,
                "title_canon": clean_title(r.get("trackName") or "") or None,
                "artist_canon": (r.get("artistName") or "").strip() or None,
            }
            break
    _ITUNES_CACHE[key] = found
    return found


def read_tags(path: str) -> dict:
    """Read album / date / track from a file with the bundled ffmpeg (it prints them when probing)."""
    r = _run_ff(["-i", path])
    out = {}
    if r is None:
        return out
    text = (r.stderr or b"").decode("utf-8", errors="replace")
    for key in ("album", "date", "track", "title", "artist"):
        m = re.search(r"^\s+" + key + r"\s*:\s*(.+)$", text, re.M | re.I)
        if m:
            out[key] = m.group(1).strip()
    return out


MIN_BYTES = 100 * 1024


def existing_song(out_dir: str, safe: str) -> str | None:
    """A finished copy of this song already in the folder (>= 100 KB). Smaller files are leftovers of an
    interrupted run: they are deleted so the song gets downloaded again."""
    found = None
    for ext in ("mp3", "m4a", "flac"):
        p = os.path.join(out_dir, f"{safe}.{ext}")
        if os.path.isfile(p):
            try:
                if os.path.getsize(p) >= MIN_BYTES:
                    found = found or p
                else:
                    os.remove(p)
            except OSError:
                pass
    return found


def _file_seconds(path: str) -> float | None:
    """Length of an audio file in seconds (read with the bundled ffmpeg), or None."""
    r = _run_ff(["-i", path])
    if r is None:
        return None
    text = (r.stderr or b"").decode("utf-8", errors="replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _expected_seconds(song: str) -> float | None:
    """The real length of the song, from Spotify / Apple details or an iTunes lookup (None if unknown)."""
    meta = meta_for(song)
    dur = meta.get("duration")
    if not dur and meta.get("artist"):
        try:
            it = itunes_lookup(meta["artist"], meta.get("title") or "", song)
        except Exception:
            it = None
        dur = (it or {}).get("duration")
    try:
        return float(dur) if dur else None
    except (TypeError, ValueError):
        return None


def _bandcamp_wrong_length(out_dir: str, safe: str, song: str, log) -> bool:
    """True (and the file is deleted) when the downloaded Bandcamp track is clearly a different version
    of the song (remix, edit, slowed, live ...) judging by its length. Unknown lengths are accepted."""
    path = os.path.join(out_dir, f"{safe}.mp3")
    if not os.path.isfile(path):
        return False
    want = _expected_seconds(song)
    got = _file_seconds(path)
    if not want or not got:
        return False
    if abs(got - want) <= max(12.0, 0.05 * want):
        return False
    log(f"  Bandcamp copy is {_fmt_len(got)} but the real song is {_fmt_len(want)} - "
        "probably a remix or other version, skipping it")
    try:
        os.remove(path)
    except OSError:
        pass
    _remove_loose_images(out_dir, safe)
    return True


def retag_bandcamp(out_dir: str, safe: str, query: str) -> tuple[str, str]:
    """Title and artist always come from the user's line. Album / year / track: Bandcamp, then iTunes.
    Returns (album, year) for the log."""
    mp3 = os.path.join(out_dir, f"{safe}.mp3")
    if not os.path.isfile(mp3):
        return "", ""
    meta = dict(meta_for(query))
    tags = read_tags(mp3)
    album = tags.get("album") or meta.get("album") or ""
    year = (tags.get("date") or "")[:4] or meta.get("year") or ""
    track = meta.get("track")
    total = meta.get("track_total")
    if not track and tags.get("track"):
        m = re.match(r"(\d+)(?:\s*/\s*(\d+))?", tags["track"])
        if m:
            track, total = int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    it = None
    if meta.get("artist") and (not album or not year or query not in SONG_META):
        it = itunes_lookup(meta.get("artist") or "", meta.get("title") or "", query)
        if query not in SONG_META:
            apply_canon(meta, it)
    if not album or not year:
        if it:
            album = album or it.get("album") or ""
            year = year or it.get("year") or ""
            track = track or it.get("track")
            total = total or it.get("track_total")
    meta.update(album=album or meta.get("title"), year=year or None, track=track, track_total=total)
    _apply_tags(mp3, meta, None, wipe=True)
    return (album or meta.get("title") or ""), year


def _fmt_album(album: str, year: str) -> str:
    if album and year:
        return f"{album} ({year})"
    return album or year or ""


def _src_result(res: dict) -> str:
    return res.get("note") or ""


def process_song(song: str, out_dir: str, opts: dict, state: dict, say, step=lambda _t: None) -> dict:
    """One song, start to finish (see _process_song); its temporary cover images are always removed."""
    try:
        return _process_song(song, out_dir, opts, state, say, step)
    finally:
        _cleanup_temp()


def _process_song(song: str, out_dir: str, opts: dict, state: dict, say, step=lambda _t: None) -> dict:
    """One song, start to finish. Used by the window and the command-line version.
    opts: use_bc, use_yt, free.  state: seen (set), bc_errors (int), bandcamp_down (bool).
    Returns {'status': ok|skip|dup|fail, 'source': ..., 'note': ..., 'path': ...}."""
    typed_safe = sanitize_filename(song)
    if typed_safe.lower() in state.setdefault("seen", set()):
        return {"status": "dup", "source": None, "note": "listed twice"}
    step("Checking the folder\u2026")
    tree = state.setdefault("tree", {})
    found = find_in_tree(out_dir, typed_safe, tree)
    if found:
        state.setdefault("seen", set()).add(typed_safe.lower())
        return {"status": "skip", "source": None, "note": "already downloaded", "path": found}
    # file name = the official spelling (Apple Music), however the line was typed
    song = canonical_line(song)
    safe = sanitize_filename(song)
    key = safe.lower()
    if key in state.setdefault("seen", set()) or typed_safe.lower() in state["seen"]:
        return {"status": "dup", "source": None, "note": "listed twice"}
    state["seen"].add(key)
    state["seen"].add(typed_safe.lower())

    found = find_in_tree(out_dir, safe, tree)
    if found:
        return {"status": "skip", "source": None, "note": "already downloaded", "path": found}

    # 1. free, legal lossless sources
    if opts.get("free"):
        step("Checking Jamendo / Internet Archive\u2026")
        if download_free_hq(song, out_dir, say):
            p = existing_song(out_dir, safe) or ""
            kind = p.rsplit(".", 1)[-1].upper() if p else ""
            src = LAST_FREE.get("source") or "Internet Archive"
            return {"status": "ok", "source": src, "path": p, "note": f"{src} \u00b7 {kind}, Creative Commons"}
        if STOP_EVENT.is_set():
            return {"status": "fail", "source": None, "note": "stopped"}

    # 2. Bandcamp
    bc_note = ""
    if opts.get("use_bc"):
        step("Searching Bandcamp\u2026")
        if DEBUG.get("bc_blocked"):
            res = {"found": False, "error": "pretend-blocked (test switch)"}
        else:
            res = search_bandcamp(song, use_api=not state.get("bandcamp_down"))
        if res.get("found") and res.get("url"):
            state["bc_errors"] = 0
            say(f"  -> Bandcamp: {res['url']}")
            step("Downloading from Bandcamp\u2026")
            if download_bandcamp_mp3(res["url"], song, out_dir, say, res):
                if _bandcamp_wrong_length(out_dir, safe, song, say):
                    bc_note = " (Bandcamp copy was a different version)"
                else:
                    step("Looking up album info\u2026")
                    album, year = retag_bandcamp(out_dir, safe, song)
                    return {"status": "ok", "source": "Bandcamp", "path": existing_song(out_dir, safe) or "",
                            "note": "Bandcamp" + (f" \u00b7 {_fmt_album(album, year)}" if album or year else "")}
            else:
                if STOP_EVENT.is_set():
                    return {"status": "fail", "source": None, "note": "stopped"}
                bc_note = " (Bandcamp download failed)"
        elif res.get("error"):
            state["bc_errors"] = state.get("bc_errors", 0) + 1
            say(f"  -> Bandcamp search failed: {res['error']}")
            bc_note = " (Bandcamp blocked)"
            if state["bc_errors"] >= 3 and not state.get("bandcamp_down"):
                state["bandcamp_down"] = True
                say("  (Bandcamp search keeps refusing - trying artist pages only from now on)")
        else:
            state["bc_errors"] = 0
            say("  -> not on Bandcamp")
            bc_note = " (not on Bandcamp)"

    # 3. YouTube
    if opts.get("use_yt") and not STOP_EVENT.is_set():
        step("Searching YouTube\u2026")
        if download_youtube_mp3(song, out_dir, say):
            p = existing_song(out_dir, safe) or ""
            tags = read_tags(p) if p else {}
            album = tags.get("album") or ""
            year = (tags.get("date") or "")[:4]
            extra = _fmt_album(album, year)
            return {"status": "ok", "source": "YouTube", "path": p,
                    "note": "YouTube" + (f" \u00b7 {extra}" if extra else "") + bc_note}
        if STOP_EVENT.is_set():
            return {"status": "fail", "source": None, "note": "stopped"}
        yt_note = "not found on YouTube" if "not on" in bc_note or not opts.get("use_bc") else "couldn't be downloaded"
        # 3. SoundCloud, last
        if opts.get("use_sc"):
            step("Searching SoundCloud\u2026")
            if download_soundcloud_mp3(song, out_dir, say):
                return {"status": "ok", "source": "SoundCloud", "path": existing_song(out_dir, safe) or "",
                        "note": "SoundCloud" + bc_note}
            if STOP_EVENT.is_set():
                return {"status": "fail", "source": None, "note": "stopped"}
            yt_note += " or SoundCloud"
        return {"status": "fail", "source": None, "note": yt_note}
    if opts.get("use_bc"):
        return {"status": "fail", "source": None, "note": bc_note.strip(" ()") or "not on Bandcamp"}
    return {"status": "fail", "source": None, "note": "no source selected"}



# -- Free & legal lossless sources: Jamendo and Internet Archive (Creative Commons only) ----------

_FREE_UA = "SEVBY-HQ/" + VERSION + " (https://github.com/Obamna1234/sevby-hq)"


def _norm(t: str) -> str:
    """Lower-case a title and drop brackets, 'feat.' parts and punctuation, for comparing."""
    t = (t or "").lower().replace("&", " and ")
    t = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", t)
    t = re.sub(r"\b(feat|ft|featuring)\b.*$", " ", t)
    return " ".join(re.findall(r"\w+", t))


def _text(v) -> str:
    """Archive / Jamendo fields can be a list of values: use the first one."""
    if isinstance(v, (list, tuple)):
        v = next((x for x in v if x), "")
    return str(v or "")


def _seconds(v) -> float | None:
    """Length as seconds from 245, "245.3" or "4:05" / "1:02:03"."""
    try:
        parts = [float(p) for p in _text(v).strip().split(":")]
    except ValueError:
        return None
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total or None


_SAME_RECORDING_RE = re.compile(
    r"\b(album|single|mono|stereo|lp|remaster(ed)?|original)\s+(version|edit|mix)\b|\bradio\s+edit\b", re.I)


def _real_versions(title: str) -> set[str]:
    """Version words that mean a different recording (live, remix...); "Album Version", "Radio Edit",
    "Single Version" and "Remastered" are the same song."""
    return version_set(_SAME_RECORDING_RE.sub(" ", title or ""))


def _same_song(c_title, c_artist, c_dur, title: str, artist: str, dur) -> bool:
    """Strict check so a wrong song is never taken: same title, same version (live / remix / ...),
    same artist, similar length."""
    c_title, c_artist = _text(c_title), _text(c_artist)
    if not _norm(c_title) or _norm(c_title) != _norm(title):
        return False
    if _real_versions(c_title) != _real_versions(title):     # "Song (Live)" is not "Song"
        return False
    if artist:
        aw = set(_words(artist))
        cw = set(_words(c_artist))
        if not aw or len(aw & cw) < max(1, int(len(aw) * 0.6 + 0.5)):
            return False
    cd = _seconds(c_dur)
    try:
        if dur and cd and abs(cd - float(dur)) > 6:
            return False
    except (TypeError, ValueError):
        pass
    return True


MAX_JSON_BYTES = 20 * 1024 * 1024
FREE_HOSTS = (".jamendo.com", "archive.org", ".archive.org")   # the only places free audio is fetched from
MAX_FREE_AUDIO_BYTES = 400 * 1024 * 1024   # a long FLAC album track is ~100 MB; never fill the disk


def _http_get(url: str, timeout: int = 20) -> bytes | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _FREE_UA})
        with net.urlopen(req, timeout=timeout) as resp:
            data = resp.read(MAX_JSON_BYTES + 1)
        return data if len(data) <= MAX_JSON_BYTES else None
    except Exception:
        return None


def _free_json(url: str):
    data = _http_get(url)
    if not data:
        return None
    try:
        return json.loads(data.decode("utf-8", errors="replace"))
    except ValueError:
        return None


def _http_save(url: str, dest: str, timeout: int = 60) -> bool:
    """Stream a file to disk (stoppable). Returns True if something was written."""
    tmp = dest + ".part"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _FREE_UA})
        with net.urlopen(req, timeout=timeout, hosts=FREE_HOSTS, max_bytes=MAX_FREE_AUDIO_BYTES) as resp:
            size = resp.headers.get("Content-Length")
            if size and size.isdigit() and int(size) > MAX_FREE_AUDIO_BYTES:
                return False
            written = 0
            with open(tmp, "wb") as f:
                while True:
                    if STOP_EVENT.is_set():
                        raise _Stopped()
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_FREE_AUDIO_BYTES:
                        raise ValueError("file too big")
                    f.write(chunk)
        os.replace(tmp, dest)
        return True
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def _audio_kind(path: str) -> str | None:
    """'flac' or 'mp3' if the file really is one (guards against HTML error pages / zips)."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
        size = os.path.getsize(path)
    except OSError:
        return None
    if size < 50_000:
        return None
    if head == b"fLaC":
        return "flac"
    if head[:3] == b"ID3" or (head[:1] == b"\xff" and (head[1] & 0xE0) == 0xE0):
        return "mp3"
    return None


def search_jamendo(title: str, artist: str, dur, client_id: str) -> dict | None:
    if not client_id:
        return None
    q = urllib.parse.urlencode({
        "client_id": client_id, "format": "json", "limit": 8, "namesearch": title,
        "audiodownload_allowed": "true", "imagesize": 600,
    })
    data = _free_json("https://api.jamendo.com/v3.0/tracks/?" + q)
    for t in (data or {}).get("results") or []:
        if not t.get("audiodownload_allowed", True):
            continue
        if not _same_song(t.get("name", ""), t.get("artist_name", ""), t.get("duration"), title, artist, dur):
            continue
        tid = t.get("id")
        if not tid or t.get("audiodownload_allowed") is False:
            continue
        # Documented endpoint: redirects to the file; 404 if the artist disabled downloads.
        base = "https://api.jamendo.com/v3.0/tracks/file/?" + urllib.parse.urlencode(
            {"client_id": client_id, "id": tid, "action": "download"})
        urls = [("FLAC", base + "&audioformat=flac"), ("MP3 (V0)", base + "&audioformat=mp32")]
        year = (t.get("releasedate") or "")[:4]
        return {"source": "Jamendo", "page": f"https://www.jamendo.com/track/{tid}", "urls": urls, "album": t.get("album_name"), "year": year or None,
                "cover_url": t.get("album_image") or t.get("image"), "title": t.get("name")}
    return None


def search_archive(title: str, artist: str, dur) -> dict | None:
    """Creative-Commons-licensed audio on the Internet Archive with a real FLAC/320k+ file."""
    if not artist:
        return None
    q = (f'creator:("{artist}") AND mediatype:audio AND licenseurl:(*creativecommons*)')
    params = urllib.parse.urlencode({"q": q, "fl[]": ["identifier", "title", "creator"],
                                     "rows": 6, "output": "json"}, doseq=True)
    data = _free_json("https://archive.org/advancedsearch.php?" + params)
    docs = ((data or {}).get("response") or {}).get("docs") or []
    for d in docs[:4]:
        ident = d.get("identifier")
        meta = _free_json(f"https://archive.org/metadata/{urllib.parse.quote(ident or '')}") if ident else None
        if not meta:
            continue
        best = None
        for f in meta.get("files") or []:
            fmt = (f.get("format") or "").lower()
            name = f.get("name") or ""
            if fmt in ("flac", "24bit flac"):
                rank = 3
            elif fmt in ("vbr mp3", "mp3") and str(f.get("bitrate") or "0").isdigit() and int(str(f.get("bitrate") or "0")) >= 192:
                rank = 2
            else:
                continue
            ftitle = f.get("title") or os.path.splitext(os.path.basename(name))[0]
            if not _same_song(ftitle, f.get("creator") or d.get("creator") or artist, f.get("length"), title, artist, dur):
                continue
            if best is None or rank > best[0]:
                best = (rank, name, fmt)
        if best:
            # Cover: a front-cover style image in the item, else the item's own thumbnail.
            imgs = [(f.get("name") or "") for f in meta.get("files") or []
                    if (f.get("format") or "").lower() in ("jpeg", "png")
                    and "thumb" not in (f.get("name") or "").lower() and "/" not in (f.get("name") or "")]
            pick = next((n for n in imgs if re.search(r"cover|front|folder|artwork|album", n, re.I)), None) \
                or (imgs[0] if imgs else None)
            cover_url = (f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(pick)}"
                         if pick else f"https://archive.org/services/img/{urllib.parse.quote(ident)}")
            url = f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(best[1])}"
            label = "FLAC" if best[0] == 3 else "MP3 (192k+)"
            return {"source": "Internet Archive", "urls": [(label, url)], "album": _text((meta.get("metadata") or {}).get("title")) or None,
                    "year": None, "cover_url": cover_url, "title": title,
                    "item_page": f"https://archive.org/details/{urllib.parse.quote(ident)}"}
    return None


def _apply_tags_flac(path: str, meta: dict, cover: str | None) -> bool:
    """Tag a FLAC without re-encoding (Vorbis comments + optional front cover)."""
    tmp = path[:-5] + ".sevby-tmp.flac"
    args = ["-y", "-i", path]
    if cover:
        args += ["-i", cover, "-map", "0:a", "-map", "1:v", "-disposition:v:0", "attached_pic"]
    else:
        args += ["-map", "0:a"]
    args += ["-c", "copy", "-map_metadata", "-1"]
    track = meta.get("track") or 0
    tags = {"title": meta.get("title"), "artist": meta.get("artist"),
            "album_artist": meta.get("album_artist") or meta.get("artist"),
            "album": meta.get("album"), "date": meta.get("year"), "track": str(track) if track else None}
    for k, v in tags.items():
        if v:
            args += ["-metadata", f"{k}={v}"]
    args.append(tmp)
    r = _run_ff(args)
    if r is not None and r.returncode == 0 and os.path.isfile(tmp):
        try:
            os.replace(tmp, path)
            return True
        except OSError:
            pass
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except OSError:
        pass
    return False


def download_free_hq(query: str, out_dir: str, log) -> bool:
    """Try Jamendo, then the Internet Archive, for a lossless (or 192k+) copy under a Creative Commons
    licence. Returns True if a file was saved. Never raises; on any doubt it returns False and the
    normal Bandcamp / YouTube path takes over."""
    try:
        safe = sanitize_filename(query)
        if _already_exists(out_dir, safe):
            log(f"  SKIP (exists): {safe}")
            return True
        meta = dict(meta_for(query))
        title = meta.get("title") or ""
        artist = meta.get("artist") or ""
        if not title:
            return False
        dur = meta.get("duration")
        cands = []
        c = search_jamendo(title, artist, dur, QUALITY.get("jamendo_id") or "")
        if c:
            cands.append(c)
        if not STOP_EVENT.is_set():
            c = search_archive(title, artist, dur)
            if c:
                cands.append(c)
        for cand in cands:
            for label, url in cand["urls"]:
                if STOP_EVENT.is_set():
                    return False
                dest = os.path.join(out_dir, safe + ".dl")
                if not _http_save(url, dest):
                    continue
                kind = _audio_kind(dest)
                if not kind:
                    try:
                        os.remove(dest)
                    except OSError:
                        pass
                    continue
                final = os.path.join(out_dir, f"{safe}.{kind}")
                os.replace(dest, final)
                if artist:
                    # The Archive's own album / cover text is whatever the uploader typed (it can be wrong).
                    # Prefer the official details from iTunes; use the Archive's only if iTunes has none.
                    try:
                        it = itunes_lookup(artist, title, query)
                    except Exception:
                        it = None
                    if query not in SONG_META:
                        apply_canon(meta, it)
                    if cand.get("source") == "Internet Archive":
                        for k in ("album", "year", "track", "track_total", "cover_url"):
                            if it and it.get(k) and not meta.get(k):
                                meta[k] = it[k]
                if not meta.get("album") and cand.get("album"):
                    meta["album"] = cand["album"]
                if cand.get("year") and not meta.get("year"):
                    meta["year"] = cand["year"]
                cover = None
                try:
                    url_c = meta.get("cover_url") or cand.get("cover_url")
                    raw = _fetch_image(url_c) if url_c else None
                    cover = _square_jpg(raw) if raw else None
                except Exception:
                    cover = None
                tagged = _apply_tags_flac(final, meta, cover) if kind == "flac" else _apply_tags(final, meta, cover, wipe=True)
                if not tagged:
                    log("  Note: couldn't write tags for this track.")
                elif not cover:
                    log("  Note: no cover art could be found for this track.")
                real = "FLAC" if kind == "flac" else "MP3 (V0 / high bitrate)"
                LAST_FREE["source"] = cand["source"]
                log(f"  OK ({cand['source']}) -> {safe}.{kind}  [{cand['source']}, {real}, Creative Commons]")
                if cand.get("page"):
                    log(f"  Credit: this track is on Jamendo - {cand['page']}")
                if cand.get("item_page"):
                    log(f"  Check the licence yourself: {cand['item_page']} "
                        "(the Archive's licence label is set by the uploader and is not verified)")
                return True
        return False
    except _Stopped:
        return False
    except Exception as e:
        log(f"  (free-source check skipped: {e})")
        return False



# \u2500\u2500 GUI base (with optional drag-and-drop) \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500

if _HAS_DND:

    class _SevbyBase(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.TkdndVersion = TkinterDnD._require(self)

else:

    class _SevbyBase(ctk.CTk):
        pass



# -- 1.1: catalogue search, 30-second previews, SoundCloud, lyrics, playlists, folder layout ----------
# Everything here is optional on top of the download pipeline above: a failure in any of it never stops a song.

_COVER_HOSTS = (".mzstatic.com", ".dzcdn.net", ".deezer.com", ".sndcdn.com")
_PREVIEW_HOSTS = (".mzstatic.com", ".itunes.apple.com", ".apple.com", ".dzcdn.net", ".deezer.com")
MAX_PREVIEW_BYTES = 8 * 1024 * 1024


def _host_ok(url: str, suffixes: tuple) -> bool:
    """https only, and the host must end with one of the given suffixes."""
    try:
        p = urllib.parse.urlparse(url or "")
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    return p.scheme == "https" and bool(host) and any(host == s.lstrip(".") or host.endswith(s) for s in suffixes)


def _art(url: str, size: int = 600) -> str:
    return re.sub(r"/\d+x\d+bb\.", f"/{size}x{size}bb.", url) if url else ""


def _cat_item(r: dict) -> dict | None:
    """One iTunes search / lookup result as a small dict the window can show."""
    kind = r.get("wrapperType") or r.get("kind")
    if kind == "track" or r.get("kind") == "song":
        title = clean_title(r.get("trackName") or "")
        artist = (r.get("artistName") or "").strip()
        if not title or not artist:
            return None
        return {
            "kind": "song", "id": r.get("trackId"), "title": title, "artist": artist,
            "album": re.sub(r"\s-\s(Single|EP)\s*$", "", r.get("collectionName") or "", flags=re.I).strip(),
            "year": (r.get("releaseDate") or "")[:4], "seconds": (r.get("trackTimeMillis") or 0) / 1000.0,
            "track": r.get("trackNumber") or 0, "track_total": r.get("trackCount") or 0,
            "cover": _art(r.get("artworkUrl100") or ""), "preview": r.get("previewUrl") or "",
            "collection_id": r.get("collectionId"), "artist_id": r.get("artistId"),
            "explicit": r.get("trackExplicitness") == "explicit",
        }
    if kind == "collection":
        name = (r.get("collectionName") or "").strip()
        if not name:
            return None
        return {
            "kind": "album", "id": r.get("collectionId"),
            "title": re.sub(r"\s-\s(Single|EP)\s*$", "", name, flags=re.I).strip(),
            "single": bool(re.search(r"\s-\s(Single|EP)\s*$", name, re.I)),
            "artist": (r.get("artistName") or "").strip(), "year": (r.get("releaseDate") or "")[:4],
            "count": r.get("trackCount") or 0, "cover": _art(r.get("artworkUrl100") or ""),
            "artist_id": r.get("artistId"),
        }
    if kind == "artist":
        name = (r.get("artistName") or "").strip()
        return {"kind": "artist", "id": r.get("artistId"), "title": name, "artist": name,
                "genre": r.get("primaryGenreName") or ""} if name else None
    return None


def _itunes_api(path: str, params: dict) -> list[dict]:
    """GET itunes.apple.com/<path>?params in the user's country, then the US. Returns the raw results."""
    cc = _device_country()
    for country in ([cc, "US"] if cc != "US" else ["US"]):
        q = urllib.parse.urlencode({**params, "country": country})
        data = _free_json(f"https://itunes.apple.com/{path}?{q}")
        res = (data or {}).get("results") or []
        if res:
            return [r for r in res if isinstance(r, dict)]
    return []


def catalog_search(term: str, kind: str = "song", limit: int = 30) -> list[dict]:
    """Songs, albums or artists from Apple's catalogue (no account needed). Looser than the download match:
    any word order, no ' - ' needed."""
    term = re.sub(r"\s+[-–—]\s+", " ", (term or "").strip())[:200]
    if not term:
        return []
    entity = {"song": "song", "album": "album", "artist": "musicArtist"}.get(kind, "song")
    out, seen = [], set()
    for r in _itunes_api("search", {"term": term, "media": "music", "entity": entity, "limit": max(1, min(limit, 50))}):
        it = _cat_item(r)
        if not it or it["kind"] != kind:
            continue
        key = (it["kind"], _alnum(it["artist"]), _alnum(it["title"]), it.get("album", ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def catalog_album(collection_id) -> tuple[dict | None, list[dict]]:
    """An album and its songs, in order."""
    try:
        cid = int(collection_id)
    except (TypeError, ValueError):
        return None, []
    album, songs = None, []
    for r in _itunes_api("lookup", {"id": cid, "entity": "song", "limit": 200}):
        it = _cat_item(r)
        if not it:
            continue
        if it["kind"] == "album":
            album = it
        elif it["kind"] == "song":
            songs.append(it)
    songs.sort(key=lambda s: (s.get("disc") or 0, s.get("track") or 0))
    return album, songs


def catalog_artist_albums(artist_id) -> list[dict]:
    try:
        aid = int(artist_id)
    except (TypeError, ValueError):
        return []
    albums = [it for it in (_cat_item(r) for r in _itunes_api("lookup", {"id": aid, "entity": "album", "limit": 100}))
              if it and it["kind"] == "album"]
    albums.sort(key=lambda a: (a.get("single", False), -(int(a["year"]) if (a.get("year") or "").isdigit() else 0)))
    return albums


def catalog_line(item: dict) -> str:
    """'Artist - Title' for a catalogue song, and its details remembered so the tags come out right."""
    line = f"{item['artist']} - {item['title']}"
    SONG_META[line] = {k: v for k, v in {
        "title": item["title"], "artist": item["artist"], "album": item.get("album") or None,
        "year": item.get("year") or None, "track": item.get("track") or None,
        "track_total": item.get("track_total") or None, "duration": item.get("seconds") or None,
        "cover_url": item.get("cover") or None,
    }.items() if v}
    return line


def deezer_preview(artist: str, title: str) -> str:
    """A 30-second preview from Deezer when Apple has none (no account needed)."""
    q = urllib.parse.urlencode({"q": f'artist:"{artist}" track:"{clean_title(title)}"', "limit": 10})
    data = _free_json("https://api.deezer.com/search?" + q)
    for r in (data or {}).get("data") or []:
        if not isinstance(r, dict):
            continue
        ra = _alnum(((r.get("artist") or {}).get("name")) or "")
        if _title_match(r.get("title") or "", title) and ra and any(a in ra or ra in a for a in artists_of(artist)):
            url = r.get("preview") or ""
            if _host_ok(url, _PREVIEW_HOSTS):
                return url
    return ""


class PreviewPlayer:
    """Plays one 30-second preview at a time. Decoding is done by the bundled ffmpeg, playback by miniaudio.
    Every method is safe to call from the window; nothing here can stop a download."""

    RATE, CH = 44100, 2

    def __init__(self):
        self._device = None
        self._token = 0
        self.key = None          # what is playing (e.g. a catalogue id)
        self.progress = 0.0      # 0..1
        self.error = ""

    @staticmethod
    def available() -> bool:
        try:
            import miniaudio  # noqa: F401
            return True
        except Exception:
            return False

    def play(self, url: str, key, on_change=lambda: None, artist: str = "", title: str = ""):
        self.stop()
        self._token += 1
        token = self._token
        self.key, self.progress, self.error = key, 0.0, ""
        on_change()
        threading.Thread(target=self._run, args=(url, token, on_change, artist, title), daemon=True).start()

    def _run(self, url, token, on_change, artist, title):
        try:
            import miniaudio
            if not _host_ok(url, _PREVIEW_HOSTS) and artist and title:
                url = deezer_preview(artist, title)
            if not _host_ok(url, _PREVIEW_HOSTS):
                raise RuntimeError("no preview for this song")
            req = urllib.request.Request(url, headers={"User-Agent": _FREE_UA})
            with net.urlopen(req, timeout=20) as r:
                data = r.read(MAX_PREVIEW_BYTES + 1)
            if len(data) > MAX_PREVIEW_BYTES:
                raise RuntimeError("preview too large")
            flags = 0x08000000 if os.name == "nt" else 0
            p = subprocess.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "pipe",
                                "-i", "pipe:0", "-t", "31",
                                "-f", "s16le", "-ac", str(self.CH), "-ar", str(self.RATE), "pipe:1"],
                               input=data, capture_output=True, timeout=60, creationflags=flags)
            pcm = p.stdout or b""
            if p.returncode != 0 or len(pcm) < 4:
                raise RuntimeError("couldn't read the preview")
            from array import array
            samples = array("h")
            samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
            if token != self._token:
                return
            total = len(samples) // self.CH
            player = self

            def stream():
                frames = yield b""
                pos = 0
                while pos < total and token == player._token:
                    chunk = samples[pos * player.CH:(pos + frames) * player.CH]
                    pos += frames
                    player.progress = min(1.0, pos / total)
                    frames = yield chunk
                if token == player._token:
                    player.progress, player.key = 1.0, None
                    on_change()

            dev = miniaudio.PlaybackDevice(output_format=miniaudio.SampleFormat.SIGNED16, nchannels=self.CH,
                                           sample_rate=self.RATE)
            gen = stream()
            next(gen)
            dev.start(gen)
            self._device = dev
        except Exception as e:
            if token == self._token:
                self.error = str(e) or "preview unavailable"
                self.key = None
                on_change()

    def stop(self):
        self._token += 1
        dev, self._device = self._device, None
        self.key = None
        if dev is not None:
            try:
                dev.close()
            except Exception:
                pass


# -- SoundCloud: the last source (via yt-dlp) ----------------------------------------------------------

def search_soundcloud_candidates(query: str, n: int = 8) -> list[dict]:
    if yt_dlp is None:
        return []
    opts = {"quiet": True, "no_warnings": True, "logger": _QuietLogger(), "no_color": True,
            "extract_flat": True, "skip_download": True, "socket_timeout": 30}
    for _attempt in range(2):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"scsearch{n}:{query}", download=False)
            return [e for e in (info or {}).get("entries") or []
                    if e and _host_ok(e.get("url") or e.get("webpage_url") or "", (".soundcloud.com",))]
        except Exception:
            if STOP_EVENT.is_set():
                return []
            time.sleep(2)
    return []


def download_soundcloud_mp3(query: str, out_dir: str, log) -> bool:
    """Last resort after Bandcamp and YouTube. Stricter than YouTube: the title must match and the artist must
    be named in the title or be the uploader, so random re-uploads and DJ mixes are skipped."""
    safe = sanitize_filename(query)
    if _already_exists(out_dir, safe):
        return True
    meta = dict(meta_for(query))
    artist = meta.get("artist") or _split_query(query)[0]
    title = meta.get("title") or _split_query(query)[1]
    if not artist or not title:
        log("  SoundCloud: needs 'Artist - Title' to be sure of the match")
        return False
    tw, aw = set(_words(clean_title(title))), set(_words(artist))
    ranked = []
    for e in search_soundcloud_candidates(f"{artist} {clean_title(title)}"):
        et = e.get("title") or ""
        up = e.get("uploader") or e.get("channel") or ""
        if not tw or len(tw & set(_words(et))) / len(tw) < 0.75:
            continue
        if not aw or len(aw & set(_words(et + " " + up))) / len(aw) < 0.5:
            continue
        if version_set(et) - version_set(title):
            continue  # a remix / live / cover that wasn't asked for
        ranked.append(e)
    if not ranked:
        log("  SoundCloud: no matching upload")
        return False
    for e in ranked[:2]:
        url = e.get("url") or e.get("webpage_url")
        log(f"  SoundCloud match: {e.get('title')} — {e.get('uploader') or ''}")
        ok, err = _download(url, out_dir, safe, allow_cookies=False, log=log, embed=False)
        if ok:
            _finalize_youtube(out_dir, safe, _LAST_INFO.get("info"), meta, log)
            log(f"  OK (SoundCloud) → {safe}.mp3")
            return True
        if STOP_EVENT.is_set():
            return False
        log(f"  SoundCloud download failed: {err}")
    return False


# -- Fix one failed song with a link the user pastes ---------------------------------------------------

_LINK_HOSTS = {
    "YouTube": ("youtube.com", ".youtube.com", "youtu.be"),
    "Bandcamp": (".bandcamp.com",),
    "SoundCloud": ("soundcloud.com", ".soundcloud.com"),
}


def link_source(url: str) -> str:
    """'YouTube' / 'Bandcamp' / 'SoundCloud' for a pasted https link to one of those sites, else ''."""
    url = (url or "").strip()
    try:
        p = urllib.parse.urlparse(url)
    except ValueError:
        return ""
    host = (p.hostname or "").lower()
    if p.scheme != "https" or not host or len(url) > 500 or any(c.isspace() for c in url):
        return ""
    path = (p.path or "").lower()
    if "/playlist" in path or "/album/" in path or "/sets/" in path:
        return ""                      # one song only: a playlist link would download every entry
    for name, hosts in _LINK_HOSTS.items():
        if any(host == h.lstrip(".") or host.endswith(h) if h.startswith(".") else host == h for h in hosts):
            return name
    return ""


def download_from_link(url: str, song: str, out_dir: str, log) -> dict:
    """Download one song from a link the user chose. Same file name and tags as a normal download."""
    src = link_source(url)
    if not src:
        return {"status": "fail", "note": "only YouTube, Bandcamp or SoundCloud links (https)"}
    safe = sanitize_filename(song)
    old = existing_song(out_dir, safe)
    if old:
        return {"status": "skip", "source": src, "note": "already downloaded", "path": old}
    os.makedirs(out_dir, exist_ok=True)
    meta = dict(meta_for(song))
    ok, err = _download(url, out_dir, safe, allow_cookies=False, log=log, embed=(src == "Bandcamp"))
    if not ok:
        return {"status": "fail", "note": err or "download failed"}
    if src == "Bandcamp":
        retag_bandcamp(out_dir, safe, song)
    else:
        _finalize_youtube(out_dir, safe, _LAST_INFO.get("info"), meta, log)
    return {"status": "ok", "source": src, "note": f"{src} (your link)", "path": existing_song(out_dir, safe) or ""}


# -- Lyrics from LRCLIB (free, no account) -------------------------------------------------------------

def fetch_lyrics(artist: str, title: str, album: str = "", seconds: float | None = None) -> tuple[str, str]:
    """(synced LRC text, plain text) or ('', '')."""
    if not artist or not title:
        return "", ""
    params = {"artist_name": artist, "track_name": clean_title(title)}
    if album:
        params["album_name"] = album
    if seconds:
        params["duration"] = int(round(seconds))
    tries = [f"https://lrclib.net/api/get?{urllib.parse.urlencode(params)}"]
    tries.append("https://lrclib.net/api/search?" + urllib.parse.urlencode(
        {"artist_name": artist, "track_name": clean_title(title)}))
    for url in tries:
        data = _free_json(url)
        rows = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
        for r in rows:
            if not isinstance(r, dict) or r.get("instrumental"):
                continue
            if not _title_match(r.get("trackName") or "", title):
                continue
            ra = _alnum(r.get("artistName") or "")
            if not ra or not any(a in ra or ra in a for a in artists_of(artist)):
                continue
            if seconds and r.get("duration") and abs(float(r["duration"]) - seconds) > 8:
                continue
            synced = str(r.get("syncedLyrics") or "")[:200_000]
            plain = str(r.get("plainLyrics") or "")[:200_000]
            if synced or plain:
                return synced, plain
    return "", ""


def embed_lyrics(path: str, synced: str, plain: str) -> bool:
    """Lyrics into the file (synced LRC text where available, which Poweramp / Musicolet / foobar show in time)
    plus a .lrc file next to it for players that only read those."""
    text = synced or plain
    if not text or not os.path.isfile(path):
        return False
    try:
        ext = os.path.splitext(path)[1].lower()
        if ext == ".mp3":
            from mutagen.id3 import ID3, USLT, ID3NoHeaderError
            try:
                tags = ID3(path)
            except ID3NoHeaderError:
                tags = ID3()
            tags.delall("USLT")
            tags.add(USLT(encoding=3, lang="eng", desc="", text=text))
            tags.save(path, v2_version=3)
        elif ext == ".m4a":
            from mutagen.mp4 import MP4
            f = MP4(path)
            f["\xa9lyr"] = [text]
            f.save()
        elif ext == ".flac":
            from mutagen.flac import FLAC
            f = FLAC(path)
            f["LYRICS"] = [text]
            f.save()
        else:
            return False
        if synced:
            with open(os.path.splitext(path)[0] + ".lrc", "w", encoding="utf-8") as fh:
                fh.write(synced)
        return True
    except Exception:
        return False


def add_lyrics(path: str, song: str, log) -> None:
    tags = read_tags(path)
    artist = tags.get("artist") or meta_for(song).get("artist") or ""
    title = tags.get("title") or meta_for(song).get("title") or ""
    synced, plain = fetch_lyrics(artist, title, tags.get("album") or "", _file_seconds(path))
    if embed_lyrics(path, synced, plain):
        log("  Lyrics added" + (" (synced)" if synced else ""))
    else:
        log("  No lyrics found")


# -- Even volume (optional): one pass of ffmpeg's loudnorm, MP3s only ----------------------------------

def normalize_loudness(path: str, log) -> bool:
    """Re-encode an MP3 at about the same loudness as streaming services (-14 LUFS). Tags and cover are kept.
    The original stays untouched unless the new file was written completely."""
    if not path.lower().endswith(".mp3") or not os.path.isfile(path):
        return False
    tmp = path[:-4] + ".sevby-tmp.mp3"
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        r = subprocess.run(
            [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-i", path, "-map", "0:a", "-map", "0:v?",
             "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "libmp3lame", "-q:a", "0",
             "-map_metadata", "0", "-id3v2_version", "3", "-write_id3v1", "1", tmp],
            capture_output=True, timeout=600, creationflags=flags)
        if r.returncode == 0 and os.path.getsize(tmp) >= MIN_BYTES:
            try:  # ffmpeg drops lyrics frames: carry them over
                from mutagen.id3 import ID3
                frames = ID3(path).getall("USLT")
                if frames:
                    t = ID3(tmp)
                    for f in frames:
                        t.add(f)
                    t.save(tmp, v2_version=3)
            except Exception:
                pass
            os.replace(tmp, path)
            log("  Volume evened out")
            return True
    except Exception:
        pass
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except OSError:
        pass
    log("  (couldn't even out the volume; kept as downloaded)")
    return False


# -- Folder layout: everything in one folder (default) or Artist / Album sub-folders -------------------

def layout_dir(out_dir: str, path: str) -> str:
    """Where a finished song goes in the Artist / Album layout."""
    tags = read_tags(path)
    artist = sanitize_filename(tags.get("album_artist") or tags.get("artist") or "") or "Unknown Artist"
    album = sanitize_filename(tags.get("album") or "") or "Singles"
    return os.path.join(out_dir, artist, album)


def move_into_layout(out_dir: str, path: str) -> str:
    """Move a finished song (and its .lrc) into Artist / Album. Returns the new path (or the old one)."""
    try:
        dest_dir = layout_dir(out_dir, path)
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, os.path.basename(path))
        if os.path.exists(dest):
            return path
        os.replace(path, dest)
        lrc = os.path.splitext(path)[0] + ".lrc"
        if os.path.isfile(lrc):
            os.replace(lrc, os.path.splitext(dest)[0] + ".lrc")
        return dest
    except OSError:
        return path


def find_in_tree(out_dir: str, safe: str, index: dict | None = None) -> str | None:
    """A finished copy of the song in the folder or two levels below (Artist / Album)."""
    p = existing_song(out_dir, safe)
    if p:
        return p
    if index is None:
        index = {}
    if out_dir not in index:
        names: dict = {}
        try:
            for a in os.scandir(out_dir):
                if not a.is_dir():
                    continue
                for b in os.scandir(a.path):
                    if not b.is_dir():
                        continue
                    for f in os.scandir(b.path):
                        if f.is_file():
                            names.setdefault(f.name.lower(), f.path)
        except OSError:
            pass
        index[out_dir] = names
    names = index[out_dir]
    for ext in ("mp3", "m4a", "flac"):
        hit = names.get(f"{safe}.{ext}".lower())
        if hit and os.path.isfile(hit):
            try:
                if os.path.getsize(hit) >= MIN_BYTES:
                    return hit
            except OSError:
                pass
    return None


# -- Playlist files and failed-song lists --------------------------------------------------------------

def write_m3u(out_dir: str, name: str, paths: list[str]) -> str | None:
    """A playlist file next to the songs, in list order (UTF-8 .m3u8, paths relative to the playlist)."""
    paths = [p for p in paths if p and os.path.isfile(p)]
    if not paths:
        return None
    fname = (sanitize_filename(name) or "Playlist") + ".m3u8"
    dest = os.path.join(out_dir, fname)
    lines = ["#EXTM3U"]
    for p in paths:
        tags = read_tags(p)
        secs = _file_seconds(p)
        label = " - ".join(x for x in (tags.get("artist"), tags.get("title")) if x) or os.path.splitext(os.path.basename(p))[0]
        label = re.sub(r"[\x00-\x1f\x7f]", " ", label)
        lines.append(f"#EXTINF:{int(secs or -1)},{label}")
        rel = os.path.relpath(p, out_dir)
        lines.append(rel.replace(os.sep, "/"))
    try:
        tmp = dest + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(tmp, dest)
        return dest
    except OSError:
        return None


def failed_text(items: list[tuple]) -> str:
    """The failed songs, one 'Artist - Title' per line (ready to import again)."""
    seen, out = set(), []
    for it in items:
        song = it[0] if isinstance(it, (list, tuple)) else str(it)
        if song and song.lower() not in seen:
            seen.add(song.lower())
            out.append(song)
    return "\n".join(out) + ("\n" if out else "")


# -- Playlist links: Spotify or Apple Music, and saved playlists for Sync ------------------------------

def link_kind(text: str) -> str:
    """'spotify' / 'apple' / 'soundcloud' for a playlist or album link pasted on its own, else ''."""
    t = (text or "").strip()
    if not t or "\n" in t or len(t) > 500:
        return ""
    if re.match(r"^https://open\.spotify\.com/(intl-[a-z]+/)?(playlist|album)/[A-Za-z0-9]+", t):
        return "spotify"
    if re.match(r"^https?://(embed\.)?music\.apple\.com/", t):
        return "apple"
    if SC_SET_RE.fullmatch("https://" + t[7:] if t.lower().startswith("http://") else t):
        return "soundcloud"
    return ""


def saved_playlists() -> list[dict]:
    return [p for p in (load_config().get("saved_playlists") or []) if isinstance(p, dict) and p.get("url")]


def remember_playlist(url: str, kind: str, name: str, folder: str) -> None:
    """Keep a playlist link for 'Sync' (at most 50; the newest first)."""
    with _CONFIG_LOCK:
        cfg = load_config()
        items = [p for p in (cfg.get("saved_playlists") or []) if isinstance(p, dict) and p.get("url") != url]
        items.insert(0, {"url": url, "kind": kind, "name": (name or "Playlist")[:120], "folder": folder,
                         "last_sync": time.strftime("%Y-%m-%d %H:%M")})
        cfg["saved_playlists"] = items[:50]
        save_config(cfg)


def forget_playlist(url: str) -> None:
    with _CONFIG_LOCK:
        cfg = load_config()
        cfg["saved_playlists"] = [p for p in (cfg.get("saved_playlists") or []) if isinstance(p, dict) and p.get("url") != url]
        save_config(cfg)


# -- Test sources (Settings) ---------------------------------------------------------------------------

def test_sources() -> list[tuple[str, bool, str]]:
    """Quick live check of every place SEVBY looks. [(name, ok, detail)]"""
    out = []
    try:
        r = search_bandcamp("Kataklysm - The Black Sheep")
        out.append(("Bandcamp", bool(r.get("found")) or not r.get("error"), r.get("error") or "search works"))
    except Exception as e:
        out.append(("Bandcamp", False, str(e)))
    yt = search_youtube_candidates("Kataklysm The Black Sheep", 3)
    out.append(("YouTube", bool(yt), "search works" if yt else "no results (update the downloader?)"))
    sc = search_soundcloud_candidates("lofi hip hop", 3)
    out.append(("SoundCloud", bool(sc), "search works" if sc else "no results (update the downloader?)"))
    it = catalog_search("Kataklysm Black Sheep", "song", 3)
    out.append(("Apple Music (names, covers, previews)", bool(it), "works" if it else "no answer"))
    return out


# -- Colours (same layout as the Android app, in green) --------------------------------------------
# Colours: (light, dark). CustomTkinter picks the right one for the theme.
C_BG = ("#F3F5F4", "#0E0F10")
C_SIDE = ("#FFFFFF", "#141618")
C_SURFACE = ("#FFFFFF", "#17191B")
C_SURFACE2 = ("#ECEFEE", "#1F2224")
C_SURFACE3 = ("#E0E4E2", "#2A2E31")
C_BORDER = ("#E1E5E3", "#23272A")
C_TEXT = ("#121614", "#F1F3F2")
C_MUTED = ("#5D6764", "#9AA3A0")
C_ACCENT = ("#A67C00", "#E5B93C")
C_ACCENT_H = ("#8C6900", "#C99B22")
C_ACCENT_DIM = ("#F6EBC8", "#3A3016")
C_SEG = ("#EBD69A", "#7A5F17")       # selected segment (readable with normal text in both themes)
C_SEG_H = ("#E2CA82", "#6A5213")
C_ON_ACCENT = ("#FFFFFF", "#241A02")
C_ERR = ("#D23F3F", "#FF6B6B")
C_ERR_BG = ("#C94A4A", "#C94A4A")
C_WARN_BG = ("#FFF4D6", "#2A2412")
C_WARN_TX = ("#7A5600", "#F1D58A")
C_BADGE = {  # source badges: (background, text) per theme
    "Bandcamp": (("#DCEEFC", "#123047"), ("#1A6FB0", "#3FA9F5")),
    "YouTube": (("#FCE1E1", "#3D1717"), ("#C0392B", "#FF5C5C")),
    "SoundCloud": (("#FFE7D6", "#3D2412"), ("#C25A12", "#FF8A3D")),
}
TILE_COLOURS = ("#C0392B", "#3B3FB0", "#8E2A8E", "#1A6FB0", "#1F8A4C", "#9A6A00", "#6B6B6B", "#B04A1A")


def hx(c) -> str:
    """One colour for plain Tk parts that don't understand (light, dark) pairs."""
    if isinstance(c, (tuple, list)):
        try:
            return c[1] if ctk.get_appearance_mode().lower() == "dark" else c[0]
        except Exception:
            return c[1]
    return c


# -- Icons: simple line drawings (Pillow), sharp at any screen scale --------------------------------------

def _icon_image(kind: str, rgb: str, px: int):
    from PIL import Image, ImageDraw
    k = 4
    S = px * k
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    col = tuple(int(rgb[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
    u = S / 24.0
    w = max(1, round(2.0 * u))

    def P(*pts):
        return [(x * u, y * u) for x, y in pts]

    def line(*pts):
        d.line(P(*pts), fill=col, width=w, joint="curve")
        for x, y in (pts[0], pts[-1]):
            d.ellipse([x * u - w / 2, y * u - w / 2, x * u + w / 2, y * u + w / 2], fill=col)

    def circle(cx, cy, r, fill=False):
        box = [(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u]
        d.ellipse(box, fill=col if fill else None, outline=None if fill else col, width=w)

    def poly(*pts):
        d.polygon(P(*pts), fill=col)

    if kind == "home":
        line((3, 11.5), (12, 3.5), (21, 11.5))
        line((5.5, 10), (5.5, 20.5), (18.5, 20.5), (18.5, 10))
        line((10, 20.5), (10, 15), (14, 15), (14, 20.5))
    elif kind == "search":
        circle(10.5, 10.5, 6.5)
        line((15.5, 15.5), (20.5, 20.5))
    elif kind == "queue":
        for y in (6, 12):
            line((4, y), (20, y))
        line((4, 18), (12, 18))
        poly((15, 15.5), (15, 20.5), (20, 18))
    elif kind == "saved":
        line((9, 18), (9, 5), (19.5, 3), (19.5, 16))
        circle(6.5, 18, 2.6, True)
        circle(17, 16, 2.6, True)
    elif kind == "settings":
        import math
        circle(12, 12, 3)
        circle(12, 12, 7)
        for a in range(8):
            t = a * math.pi / 4
            line((12 + 7.5 * math.cos(t), 12 + 7.5 * math.sin(t)), (12 + 10 * math.cos(t), 12 + 10 * math.sin(t)))
    elif kind == "paste":
        line((4.5, 19.5), (5.5, 15), (15.5, 5), (19, 8.5), (9, 18.5), (4.5, 19.5))
        line((13.5, 7), (17, 10.5))
    elif kind == "link":
        d.rounded_rectangle(P((2.5, 8.5), (13, 15.5)), radius=3.5 * u, outline=col, width=w)
        d.rounded_rectangle(P((11, 8.5), (21.5, 15.5)), radius=3.5 * u, outline=col, width=w)
    elif kind == "import":
        line((5, 3), (14, 3), (19, 8), (19, 21), (5, 21), (5, 3))
        line((14, 3), (14, 8), (19, 8))
        line((12, 18), (12, 11))
        line((9, 14), (12, 11), (15, 14))
    elif kind == "folder":
        line((3, 6), (9, 6), (11, 8), (21, 8), (21, 19), (3, 19), (3, 6))
    elif kind == "globe":
        circle(12, 12, 9)
        d.ellipse(P((8, 3), (16, 21)), outline=col, width=w)
        line((3, 12), (21, 12))
        line((4.5, 7.5), (19.5, 7.5))
        line((4.5, 16.5), (19.5, 16.5))
    elif kind == "play":
        poly((8, 5), (19, 12), (8, 19))
    elif kind == "pause":
        d.rectangle(P((7, 5), (10, 19)), fill=col)
        d.rectangle(P((14, 5), (17, 19)), fill=col)
    elif kind == "stop":
        d.rounded_rectangle(P((6, 6), (18, 18)), radius=2 * u, fill=col)
    elif kind == "plus":
        line((12, 5), (12, 19))
        line((5, 12), (19, 12))
    elif kind == "check":
        line((5, 12.5), (10, 17.5), (19, 7))
    elif kind == "x":
        line((6.5, 6.5), (17.5, 17.5))
        line((17.5, 6.5), (6.5, 17.5))
    elif kind == "back":
        line((15, 5), (8, 12), (15, 19))
    elif kind == "next":
        line((9, 5), (16, 12), (9, 19))
    elif kind == "sync":
        d.arc(P((4, 4), (20, 20)), start=200, end=350, fill=col, width=w)
        d.arc(P((4, 4), (20, 20)), start=20, end=170, fill=col, width=w)
        poly((18.5, 4.5), (20.5, 10.5), (14.5, 9.5))
        poly((5.5, 19.5), (3.5, 13.5), (9.5, 14.5))
    elif kind == "download":
        line((12, 4), (12, 15))
        line((7.5, 10.5), (12, 15), (16.5, 10.5))
        line((4.5, 19.5), (19.5, 19.5))
    elif kind == "note":
        line((9, 17), (9, 5), (18, 3.5))
        circle(6.5, 17, 2.6, True)
    elif kind == "warn":
        line((12, 3.5), (21, 19.5), (3, 19.5), (12, 3.5))
        line((12, 9.5), (12, 13.5))
        circle(12, 16.7, 0.9, True)
    elif kind == "chosic":  # a list with an arrow out (export)
        for y in (6, 11, 16):
            line((4, y), (12, y))
        line((15, 16), (20, 11))
        line((16, 11), (20, 11), (20, 15))
    return im.resize((px, px), Image.LANCZOS)


_ICONS: dict = {}


def icon(kind: str, size: int = 18, color=None):
    """A CTkImage for both themes (cached)."""
    color = color or C_TEXT
    key = (kind, size, tuple(color) if isinstance(color, (tuple, list)) else color)
    if key not in _ICONS:
        light, dark = (color if isinstance(color, (tuple, list)) else (color, color))
        _ICONS[key] = ctk.CTkImage(light_image=_icon_image(kind, light, size * 2),
                                   dark_image=_icon_image(kind, dark, size * 2), size=(size, size))
    return _ICONS[key]


# -- Album covers: downloaded once (https, Apple / Deezer image servers only), kept in a small cache -----

COVER_CACHE_DIR = Path.home() / ".sevby_cache" / "covers"


class Covers:
    """Fetches cover pictures in the background and hands back rounded CTkImages on the window's thread."""

    def __init__(self, root):
        self.root = root
        self._mem: dict = {}
        self._wait: dict = {}
        self._lock = threading.Lock()
        self._q: list = []
        self._cv = threading.Condition(self._lock)
        for _ in range(3):
            threading.Thread(target=self._worker, daemon=True).start()

    def get(self, url: str, size: int, cb) -> None:
        """cb(CTkImage) later, only if a picture was found. Nothing happens for a bad or missing URL."""
        if not url or not _host_ok(url, _COVER_HOSTS):
            return
        key = (url, size)
        img = self._mem.get(key)
        if img is not None:
            cb(img)
            return
        with self._lock:
            if key in self._wait:
                self._wait[key].append(cb)
                return
            self._wait[key] = [cb]
            self._q.append(key)
            self._cv.notify()

    def _worker(self):
        while True:
            with self._lock:
                while not self._q:
                    self._cv.wait()
                key = self._q.pop()  # newest first: what is on screen now
            url, size = key
            pil = self._load(url, size * 2)
            self.root.after(0, lambda k=key, p=pil: self._done(k, p))

    def _load(self, url: str, px: int):
        try:
            from PIL import Image, ImageDraw
            import io
            COVER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            f = COVER_CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".jpg")
            data = f.read_bytes() if f.is_file() else None
            if data is None:
                data = _read_image(url)
                if not data:
                    return None
                try:
                    f.write_bytes(data)
                except OSError:
                    pass
            if not net.image_kind(data[:16]):
                return None
            im = Image.open(io.BytesIO(data))
            if im.width * im.height > net.IMAGE_PIXELS_MAX:
                return None
            im.draft("RGB", (px, px))
            im = im.convert("RGB").resize((px, px), Image.LANCZOS)
            mask = Image.new("L", (px, px), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, px - 1, px - 1], radius=max(4, px // 8), fill=255)
            out = Image.new("RGBA", (px, px), (0, 0, 0, 0))
            out.paste(im, (0, 0), mask)
            return out
        except Exception:
            return None

    def _done(self, key, pil):
        with self._lock:
            cbs = self._wait.pop(key, [])
        if pil is None:
            return
        img = ctk.CTkImage(light_image=pil, dark_image=pil, size=(key[1], key[1]))
        self._mem[key] = img
        if len(self._mem) > 600:
            self._mem.pop(next(iter(self._mem)))
        for cb in cbs:
            try:
                cb(img)
            except Exception:
                pass


def tile_colour(text: str) -> str:
    return TILE_COLOURS[sum(map(ord, text or "?")) % len(TILE_COLOURS)]


class Cover(ctk.CTkLabel):
    """A square with the first letter (and a colour) until the real album cover arrives."""

    def __init__(self, master, size: int, text: str, url: str = "", covers=None, round_: bool = False):
        letter = (re.sub(r"^(the|a|an)\s+", "", text or "?", flags=re.I).strip()[:1] or "?").upper()
        super().__init__(master, text=letter, width=size, height=size, corner_radius=size // 2 if round_ else max(6, size // 6),
                         fg_color=tile_colour(text), text_color="#FFFFFF",
                         font=ctk.CTkFont(size=max(11, size // 3), weight="bold"))
        if url and covers is not None and not round_:
            covers.get(url, size, self._set)

    def _set(self, img):
        try:
            if self.winfo_exists():
                self.configure(image=img, text="", fg_color="transparent")
        except Exception:
            pass


def badge(master, source: str):
    bg, fg = C_BADGE.get(source, ((C_SURFACE3), (C_MUTED)))
    return ctk.CTkLabel(master, text=T(source) if source not in C_BADGE else source, fg_color=bg, text_color=fg,
                        corner_radius=9, height=20, font=ctk.CTkFont(size=11, weight="bold"), padx=8)


def chip(master, text: str, kind: str = "muted"):
    bg, fg = {"ok": (C_ACCENT_DIM, C_ACCENT), "err": (("#FCE1E1", "#3D1717"), C_ERR),
              "muted": (C_SURFACE3, C_MUTED)}[kind]
    return ctk.CTkLabel(master, text=text, fg_color=bg, text_color=fg, corner_radius=9, height=20,
                        font=ctk.CTkFont(size=11, weight="bold"), padx=8)


class Card(ctk.CTkFrame):
    """A clickable card: icon tile, title and a small grey line under it."""

    def __init__(self, master, kind: str, title: str, sub: str, command):
        super().__init__(master, fg_color=C_SURFACE, corner_radius=14, border_width=1, border_color=C_BORDER,
                         height=70)
        self.pack_propagate(False)
        self._cmd, self._on = command, True
        tile = ctk.CTkLabel(self, text="", image=icon(kind, 20, C_ACCENT), width=40, height=40, corner_radius=12,
                            fg_color=C_ACCENT_DIM)
        tile.pack(side="left", padx=(14, 12))
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        self._t = ctk.CTkLabel(box, text=title, anchor="w", font=ctk.CTkFont(size=14, weight="bold"),
                               text_color=C_TEXT)
        self._t.pack(fill="x")
        self._s = ctk.CTkLabel(box, text=sub, anchor="w", font=ctk.CTkFont(size=12), text_color=C_MUTED)
        self._s.pack(fill="x")
        for w in (self, tile, box, self._t, self._s):
            w.bind("<Enter>", lambda _e: self._hover(True), add="+")
            w.bind("<Leave>", lambda _e: self._hover(False), add="+")
            w.bind("<Button-1>", lambda _e: self._click(), add="+")
        self.configure(cursor="hand2")

    def _hover(self, on):
        if self._on:
            self.configure(fg_color=C_SURFACE2 if on else C_SURFACE)

    def _click(self):
        if self._on and self._cmd:
            self._cmd()

    def set_enabled(self, on: bool):
        self._on = on
        self._t.configure(text_color=C_TEXT if on else C_MUTED)
        self.configure(fg_color=C_SURFACE)


def round_btn(master, kind: str, command, size: int = 30, filled: bool = False, color=None):
    color = color or C_ACCENT
    return ctk.CTkButton(master, text="", image=icon(kind, 14, C_ON_ACCENT if filled else color), width=size,
                         height=size, corner_radius=size // 2, fg_color=color if filled else "transparent",
                         hover_color=C_ACCENT_H if filled else C_SURFACE2, border_width=0 if filled else 2,
                         border_color=color, command=command)


def pill_btn(master, text: str, command, kind: str = "ghost", icon_kind: str | None = None, **kw):
    """ghost (grey), primary (accent), danger (red text), link (accent text)."""
    style = {
        "ghost": dict(fg_color=C_SURFACE2, hover_color=C_SURFACE3, text_color=C_TEXT),
        "primary": dict(fg_color=C_ACCENT, hover_color=C_ACCENT_H, text_color=C_ON_ACCENT),
        "danger": dict(fg_color=C_SURFACE2, hover_color=C_SURFACE3, text_color=C_ERR),
        "link": dict(fg_color="transparent", hover_color=C_SURFACE2, text_color=C_ACCENT),
    }[kind]
    height = kw.pop("height", 34)
    kw.setdefault("width", 20)   # grows with its text
    style.update(kw)
    img = icon(icon_kind, 14, style["text_color"]) if icon_kind else None
    return ctk.CTkButton(master, text=text, image=img, command=command, corner_radius=18,
                         height=height, font=ctk.CTkFont(size=13, weight="bold"), **style)

# Test switches (About -> Advanced)
DEBUG = {"bc_blocked": False}


# -- yt-dlp version / updates ---------------------------------------------------------------------
def ytdlp_version() -> str:
    try:
        return str(yt_dlp.version.__version__)
    except Exception:
        return "not installed"


def ver_tuple(v: str) -> tuple:
    """'2026.08.19.1' -> (2026, 8, 19, 1), compared number by number."""
    out = []
    for part in re.split(r"[.\-]", str(v or "")):
        m = re.match(r"\d+", part)
        out.append(int(m.group()) if m else 0)
    return tuple(out)


def ytdlp_latest_tag() -> str | None:
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest",
            headers={"User-Agent": "SEVBY-HQ", "Accept": "application/vnd.github+json"},
        )
        with net.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8")).get("tag_name") or None
    except Exception:
        return None


APP_REPO_URL = "https://github.com/Obamna1234/sevby-hq"
UPDATE_PRERELEASES = True  # HQ is a beta; the plain SEVBY build ignores pre-releases


def app_ver_cmp(a: str, b: str) -> int:
    """Compare two app versions. 1.0.1 > 1.0.0; a finished 1.0.0 beats 1.0.0-beta; 0.10.0 > 0.9.2."""
    def split(v):
        v = str(v or "").strip().lower().lstrip("v").split(" ")[0]
        core, _, pre = v.partition("-")
        nums = [int(x) if x.isdigit() else 0 for x in core.split(".")]
        parts = [x for x in re.split(r"[.\-]", pre) if x]
        return nums, parts
    ca, pa = split(a)
    cb, pb = split(b)
    n = max(len(ca), len(cb))
    ca += [0] * (n - len(ca))
    cb += [0] * (n - len(cb))
    if ca != cb:
        return 1 if ca > cb else -1
    if not pa and not pb:
        return 0
    if not pa:
        return 1
    if not pb:
        return -1
    rank = {"dev": 0, "alpha": 1, "beta": 2, "rc": 3}
    for i in range(max(len(pa), len(pb))):
        if i >= len(pa):
            return -1
        if i >= len(pb):
            return 1
        x, y = pa[i], pb[i]
        if x.isdigit() and y.isdigit():
            if int(x) != int(y):
                return 1 if int(x) > int(y) else -1
        elif x.isdigit() != y.isdigit():
            return 1 if x.isdigit() else -1
        elif x != y:
            rx, ry = rank.get(x, 2), rank.get(y, 2)
            return 1 if (rx, x) > (ry, y) else -1
    return 0


def app_pick_release(releases, include_pre: bool = False):
    """Newest desktop release from GitHub's /releases list: skips drafts, android-v... releases,
    releases with no files yet (still building) and (unless asked) pre-releases."""
    best = None
    plat = "windows" if sys.platform.startswith("win") else "macos" if sys.platform == "darwin" else "linux"
    for r in releases if isinstance(releases, list) else []:
        try:
            tag = str(r.get("tag_name") or "")
            if not tag or r.get("draft") or tag.lower().startswith("android"):
                continue
            if r.get("prerelease") and not include_pre:
                continue
            assets = [a for a in (r.get("assets") or []) if isinstance(a, dict)]
            if not assets:
                continue
            ver = tag.lstrip("vV")
            if not re.match(r"\d", ver):
                continue
            url = sigs = ""
            size = 0
            for a in assets:
                name = str(a.get("name") or "").lower()
                if not url and (plat in name or (plat == "windows" and name.endswith(".exe"))):
                    url = a.get("browser_download_url") or ""
                    size = a.get("size") if isinstance(a.get("size"), int) else 0
                if name == update_sign.SIGNATURES_NAME:
                    sigs = a.get("browser_download_url") or ""
            rel = {"version": ver, "page": r.get("html_url") or APP_REPO_URL + "/releases", "url": url,
                   "sigs": sigs, "size": size, "notes": str(r.get("body") or "")[:8000]}
            if best is None or app_ver_cmp(ver, best["version"]) > 0:
                best = rel
        except Exception:
            continue
    return best


def app_latest_release():
    """(checked, release). checked is False when GitHub couldn't be reached."""
    try:
        path = APP_REPO_URL.split("github.com/")[1]
        req = urllib.request.Request(
            f"https://api.github.com/repos/{path}/releases?per_page=30",
            headers={"User-Agent": "SEVBY", "Accept": "application/vnd.github+json"},
        )
        with net.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
        return True, app_pick_release(data, UPDATE_PRERELEASES)
    except Exception:
        return False, None


APP_UPDATE_MAX = 400 * 1024 * 1024


def _release_url_ok(url: str) -> bool:
    """Only files attached to this project's own GitHub releases."""
    return bool(url) and url.startswith(APP_REPO_URL + "/releases/download/") and "/../" not in url


def can_self_update() -> bool:
    """The packaged app on Windows or Linux can replace itself (on macOS the browser downloads the update)."""
    if not getattr(sys, "frozen", False) or sys.platform == "darwin":
        return False
    d = os.path.dirname(os.path.abspath(sys.executable))
    return os.access(d, os.W_OK)


def cleanup_old_app() -> None:
    try:
        old = os.path.abspath(sys.executable) + ".old"
        if getattr(sys, "frozen", False) and os.path.exists(old):
            os.remove(old)
    except OSError:
        pass


def _release_parts(url: str) -> tuple:
    """(tag, file name) of a download link on this project's releases, else ("", "")."""
    m = re.fullmatch(re.escape(APP_REPO_URL + "/releases/download/") + r"(v\d[0-9A-Za-z.+-]*)/([0-9A-Za-z._-]+)",
                     url or "")
    return (m.group(1), m.group(2)) if m else ("", "")


def install_app_update(rel: dict, progress=lambda f: None) -> tuple[bool, str]:
    """Download the new version, check its signature (sevby_update_sign.py), and swap the program file.
    Nothing is changed unless the download is complete, signed for this app and tag, and newer."""
    url, sigs_url = rel.get("url") or "", rel.get("sigs") or ""
    tag, zip_name = _release_parts(url)
    if not tag or _release_parts(sigs_url) != (tag, update_sign.SIGNATURES_NAME):
        return False, update_sign.NOT_SIGNED
    if not update_sign.PUBLIC_KEY_HEX:
        return False, update_sign.NO_KEY
    if app_ver_cmp(tag[1:], VERSION) <= 0:
        return False, "That isn't newer than the version you have, so it wasn't installed."
    if not can_self_update():
        return False, "This copy can't update itself here."
    exe = os.path.abspath(sys.executable)
    tmp_zip = exe + ".download"
    new = exe + ".new"
    size = rel.get("size") if isinstance(rel.get("size"), int) else 0
    limit = min(size, APP_UPDATE_MAX) if size > 0 else APP_UPDATE_MAX
    try:
        req = urllib.request.Request(sigs_url, headers={"User-Agent": APP_NAME})
        with net.urlopen(req, timeout=30, hosts=net.GITHUB_HOSTS) as r:
            signatures = r.read(update_sign.MAX_SIGNATURES_BYTES + 1).decode("utf-8", "replace")
        h = hashlib.sha256()
        req = urllib.request.Request(url, headers={"User-Agent": APP_NAME})
        with net.urlopen(req, timeout=60, hosts=net.GITHUB_HOSTS, max_bytes=limit) as r, open(tmp_zip, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                got += len(chunk)
                if got > limit:
                    raise ValueError("download too large")
                h.update(chunk)
                f.write(chunk)
                if total:
                    progress(min(1.0, got / total))
        try:
            update_sign.check(signatures, tag, zip_name, h.hexdigest())
        except update_sign.SignatureError as e:
            return False, str(e)
        import zipfile
        base = os.path.basename(exe)
        with zipfile.ZipFile(tmp_zip) as z:
            member = next((n for n in z.namelist() if n.rstrip("/").split("/")[-1] == base and not n.endswith("/")), None)
            if not member:
                return False, "The update doesn't contain " + base
            if z.getinfo(member).file_size > APP_UPDATE_MAX:
                return False, "The update is bigger than expected."
            with z.open(member) as src, open(new, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        if os.path.getsize(new) < 1024 * 1024:
            return False, "The update looks incomplete."
        if os.name == "nt":
            if os.path.exists(exe + ".old"):
                os.remove(exe + ".old")
            os.replace(exe, exe + ".old")      # Windows lets a running program be renamed, not overwritten
            for attempt in range(5):           # antivirus may still be scanning the new file
                try:
                    os.replace(new, exe)
                    break
                except OSError:
                    if attempt == 4:
                        os.replace(exe + ".old", exe)   # put the old program back: never leave the user with none
                        raise
                    time.sleep(1.5)
        else:
            os.chmod(new, 0o755)
            os.replace(new, exe)
        return True, ""
    except Exception as e:
        return False, f"Update failed: {e}"
    finally:
        for p in (tmp_zip, new):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass


def download_ytdlp_update(tag: str) -> tuple[bool, str]:
    """Download the official yt-dlp release file into the user's folder. It is picked up on next start."""
    try:
        YTDLP_UPDATE_DIR.mkdir(parents=True, exist_ok=True)
        dest = YTDLP_UPDATE_DIR / "yt-dlp"
        tmp = YTDLP_UPDATE_DIR / "yt-dlp.part"
        if not re.fullmatch(r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}(\.[0-9]+)?", tag or ""):
            return False, "GitHub gave an unexpected yt-dlp version name."
        base = f"https://github.com/yt-dlp/yt-dlp/releases/download/{tag}/"
        # The checksum yt-dlp publishes with every release: the update is only installed if it matches, so a
        # damaged or tampered download is never run.
        if ver_tuple(tag) < ver_tuple(YTDLP_MIN):
            return False, "That yt-dlp version is older than this app accepts."
        with net.urlopen(urllib.request.Request(base + "SHA2-256SUMS", headers={"User-Agent": "SEVBY-HQ"}),
                         timeout=30, hosts=net.GITHUB_HOSTS, max_bytes=65536) as r:
            sums = r.read().decode("utf-8", "replace")
        expected = next((line.split()[0].lower() for line in sums.splitlines() if line.split()[-1:] == ["yt-dlp"]), "")
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            return False, "Couldn't find yt-dlp's checksum, so the update wasn't installed."
        req = urllib.request.Request(base + "yt-dlp", headers={"User-Agent": "SEVBY-HQ"})
        digest = hashlib.sha256()
        got = 0
        with net.urlopen(req, timeout=60, hosts=net.GITHUB_HOSTS, max_bytes=YTDLP_MAX_BYTES) as r, \
                open(tmp, "wb") as f:
            while True:
                block = r.read(1 << 16)
                if not block:
                    break
                got += len(block)
                if got > YTDLP_MAX_BYTES:
                    raise ValueError("download too large")
                digest.update(block)
                f.write(block)
        import zipfile

        if digest.hexdigest() != expected:
            tmp.unlink(missing_ok=True)
            return False, "The downloaded yt-dlp didn't match its official checksum, so it was thrown away."
        if not zipfile.is_zipfile(tmp):
            tmp.unlink(missing_ok=True)
            return False, "The download wasn't a valid yt-dlp file. Try again later."
        os.replace(tmp, dest)
        YTDLP_PIN_PATH.write_text(f"{expected} {tag}\n", encoding="ascii")
        return True, "ok"
    except Exception as e:
        (YTDLP_UPDATE_DIR / "yt-dlp.part").unlink(missing_ok=True)
        return False, f"Couldn't download the update ({e})."


def diagnostics_text() -> str:
    lines = [
        f"{APP_NAME} {VERSION}",
        f"Python {sys.version.split()[0]} on {sys.platform}" + (" (packaged app)" if getattr(sys, "frozen", False) else ""),
        f"yt-dlp {ytdlp_version()}" + (f"  [updated copy: {YTDLP_ACTIVE}]" if YTDLP_ACTIVE else "  [bundled copy]"),
        f"ffmpeg: {ffmpeg_path()}",
    ]
    try:
        out = subprocess.run([ffmpeg_path(), "-version"], capture_output=True, text=True, timeout=10,
                             creationflags=0x08000000 if os.name == "nt" else 0).stdout
        lines.append("  " + (out.splitlines()[0] if out else "no output"))
    except Exception as e:
        lines.append(f"  ffmpeg failed to run: {e}")
    lines.append(f"Jamendo key: {'set' if load_config().get('jamendo_id') else 'not set'}")
    lines.append(f"Drag and drop: {'yes' if _HAS_DND else 'no'}")
    lines.append(f"Log file: {LOG_PATH}")
    return "\n".join(lines)


def network_test_text() -> str:
    tests = [
        ("Bandcamp", "https://bandcamp.com/"),
        ("YouTube", "https://www.youtube.com/"),
        ("Jamendo", "https://api.jamendo.com/v3.0/"),
        ("Internet Archive", "https://archive.org/"),
        ("iTunes", "https://itunes.apple.com/search?term=test&limit=1"),
        ("GitHub", "https://api.github.com/"),
    ]
    out = []
    for name, url in tests:
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
            with net.urlopen(req, timeout=10) as r:
                out.append(f"{name}: OK ({int((time.time() - t0) * 1000)} ms)")
        except urllib.error.HTTPError as e:
            out.append(f"{name}: reachable (HTTP {e.code})")
        except Exception as e:
            out.append(f"{name}: FAILED ({str(e)[:50]})")
    return "\n".join(out)


def _icon_png_b64(kind: str, color: str, size: int = 18) -> str:
    """A smooth (anti-aliased) line icon as a transparent PNG, drawn in pure Python (no extra libraries)."""
    import base64, math, struct, zlib
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    u = size / 24.0
    w = 2.1 * u

    def seg(px, py, x1, y1, x2, y2):
        dx, dy = x2 - x1, y2 - y1
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    def poly(px, py, pts):
        return min(seg(px, py, *pts[i], *pts[i + 1]) for i in range(len(pts) - 1))

    def dist(px, py):
        x, y = px / u, py / u
        if kind == "file":
            d = min(poly(x, y, [(5, 3), (14, 3), (19, 8), (19, 21), (5, 21), (5, 3)]),
                    poly(x, y, [(14, 3), (14, 8), (19, 8)]))
        elif kind == "globe":
            d = min(abs(math.hypot(x - 12, y - 12) - 9),
                    abs(math.hypot((x - 12) / 4.2, (y - 12) / 9) - 1) * 6.0,
                    seg(x, y, 3, 12, 21, 12))
        else:  # link: two interlocking capsules
            d = min(abs(seg(x, y, 4.6, 12, 10.2, 12) - 3.7), abs(seg(x, y, 13.8, 12, 19.4, 12) - 3.7))
        return d * u

    ss = 6
    rows = []
    for j in range(size):
        row = bytearray([0])
        for i in range(size):
            hit = 0
            for sj in range(ss):
                for si in range(ss):
                    if dist(i + (si + 0.5) / ss, j + (sj + 0.5) / ss) <= w / 2:
                        hit += 1
            row += bytes((r, g, b, round(255 * hit / (ss * ss))))
        rows.append(bytes(row))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))
    return base64.b64encode(png).decode("ascii")


class Tooltip:
    """Small hover message for any widget (shows after a short pause, hides when the mouse leaves)."""

    _all: list = []

    def __init__(self, widget, text: str, delay: int = 450, wrap: int = 300):
        Tooltip._all.append(self)
        self.widget, self.text, self.delay, self.wrap = widget, text, delay, wrap
        self._job = None
        self._win = None
        for ev, fn in (("<Enter>", self._schedule), ("<Leave>", self._hide), ("<ButtonPress>", self._hide)):
            try:
                widget.bind(ev, fn, add="+")
            except Exception:
                pass

    def _schedule(self, _e=None):
        self._cancel()
        self._job = self.widget.after(self.delay, self._show)

    def _cancel(self):
        if self._job:
            try:
                self.widget.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def _show(self):
        self._job = None
        if self._win is not None:
            return
        try:
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
            win = tk.Toplevel(self.widget)
            win.wm_overrideredirect(True)
            win.attributes("-topmost", True)
            tk.Label(win, text=self.text, justify="left", wraplength=self.wrap, bg="#2A2A30", fg="#F2F2F2",
                     relief="solid", borderwidth=1, padx=9, pady=6, font=("Segoe UI", 9)).pack()
            win.update_idletasks()
            sw = win.winfo_screenwidth()
            x = max(0, min(x, sw - win.winfo_reqwidth() - 8))
            win.wm_geometry(f"+{x}+{y}")
            self._win = win
        except Exception:
            self._win = None

    def _hide(self, _e=None):
        self._cancel()
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None


class SevbyApp(_SevbyBase):
    SOURCE_CHOICES = (
        ("Both", "Bandcamp + YouTube"),
        ("Bandcamp only", "Bandcamp only"),
        ("YouTube only", "YouTube only"),
    )
    MAX_ROWS = 150      # song rows drawn on Home (the rest are summarised)
    MAX_DONE = 300      # finished songs kept on the Queue page

    def __init__(self):
        super().__init__()
        cfg = load_config()
        self._first_run = not cfg
        set_language(cfg.get("language") or system_language())
        theme = cfg.get("theme") if cfg.get("theme") in ("light", "dark", "system") else "dark"
        ctk.set_appearance_mode(theme)
        self.title(f"{APP_NAME} v{VERSION}")
        self._apply_icon(self)
        self.configure(fg_color=C_BG)
        self.minsize(980, 640)
        self._center_window(1180, 760)

        self.run_mode: str | None = None
        self.running = False
        self._job: dict | None = None
        self.failed_items: list[tuple[str, str, dict]] = []
        self._new_failed: list[tuple[str, str, dict]] = []
        self.queue: list[dict] = list(cfg.get("queue") or [])
        for j in self.queue:
            j.pop("_running", None)
        self._loaded_name = ""
        self._list_i, self._list_n = 1, 1
        self._counts = {"ok": 0, "skip": 0, "fail": 0}
        self._ytdlp_latest: str | None = None
        self._app_release = None
        self._page = "home"
        self._log_header = "Log"
        self.show_details = False
        self.items: list[str] = parse_song_lines(cfg.get("draft_list") or "")
        self.folder = cfg.get("last_folder") if cfg.get("last_folder") and os.path.isdir(cfg["last_folder"]) else ""
        src = cfg.get("source") if cfg.get("source") in [c[0] for c in self.SOURCE_CHOICES] else "Both"
        self.source = ctk.StringVar(value=src)
        # New users start in Simple mode; people updating keep everything they had (Normal).
        self.simple = cfg.get("ui_mode", "simple" if self._first_run else "normal") == "simple"
        self.covers = Covers(self)
        self.preview = PreviewPlayer()
        self._line_info: dict = {}
        self._tree_index: dict = {}
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        cleanup_old_app()
        self._build()
        self._bind_keys()
        self._setup_drag_drop()
        self._init_status()
        if not cfg.get("language"):
            self.after(500, lambda: self.choose_language(first_run=True))

    # =====================================================================================
    # layout: sidebar + pages
    def _build(self):
        """(Re)build the whole window. Used at start and when the language, theme or mode changes."""
        page = getattr(self, "_page", "home")
        for w in self.winfo_children():
            if not isinstance(w, ctk.CTkToplevel):
                w.destroy()
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        side = ctk.CTkFrame(self, fg_color=C_SIDE, corner_radius=0, width=212)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        side.pack_propagate(False)
        ctk.CTkLabel(side, text=APP_NAME, text_color=C_ACCENT, anchor="w",
                     font=ctk.CTkFont(size=26, weight="bold")).pack(fill="x", padx=24, pady=(22, 18))
        self.nav: dict = {}
        for key, kind, label in (("home", "home", T("Home")), ("search", "search", T("Search")),
                                 ("queue", "queue", T("Queue")), ("saved", "saved", T("Saved"))):
            self.nav[key] = self._nav_button(side, key, kind, label)
        ctk.CTkFrame(side, fg_color="transparent").pack(fill="both", expand=True)
        self.nav["settings"] = self._nav_button(side, "settings", "settings", T("Settings"))
        lang = ctk.CTkButton(side, text=native_name(language()), image=icon("globe", 16, C_MUTED), anchor="w",
                             fg_color="transparent", hover_color=C_SURFACE2, text_color=C_MUTED, height=30,
                             font=ctk.CTkFont(size=12), command=self.choose_language)
        lang.pack(fill="x", padx=12, pady=(2, 0))
        Tooltip(lang, "Language")
        ctk.CTkLabel(side, text=f"v{VERSION}", text_color=C_MUTED, anchor="w",
                     font=ctk.CTkFont(size=11)).pack(fill="x", padx=24, pady=(2, 14))

        self.content = ctk.CTkFrame(self, fg_color=C_BG, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.pages = {}
        for key, fn in (("home", self._build_home), ("search", self._build_search), ("queue", self._build_queue),
                        ("saved", self._build_saved), ("settings", self._build_settings)):
            f = ctk.CTkFrame(self.content, fg_color="transparent")
            self.pages[key] = f
            fn(f)
        self.toast = ctk.CTkFrame(self.content, fg_color=C_SURFACE2, corner_radius=14, border_width=1,
                                  border_color=C_BORDER)
        self._toast_job = None
        self.show_page(page)
        self._refresh_list()
        self._refresh_queue_ui()
        self._set_status(getattr(self, "_status_text", "Ready"))
        if self._app_release:
            self._show_app_banner()

    def _nav_button(self, side, key, kind, label):
        b = ctk.CTkButton(side, text="  " + label, image=icon(kind, 18, C_MUTED), anchor="w", height=42,
                          corner_radius=12, fg_color="transparent", hover_color=C_SURFACE2, text_color=C_MUTED,
                          font=ctk.CTkFont(size=14), command=lambda: self.show_page(key))
        b.pack(fill="x", padx=12, pady=2)
        b._kind = kind
        return b

    def show_page(self, key: str):
        if key not in self.pages:
            key = "home"
        for k, f in self.pages.items():
            if k == key:
                f.pack(fill="both", expand=True, padx=28, pady=(22, 18))
            else:
                f.pack_forget()
        for k, b in self.nav.items():
            on = k == key
            b.configure(fg_color=C_ACCENT_DIM if on else "transparent", text_color=C_ACCENT if on else C_MUTED,
                        image=icon(b._kind, 18, C_ACCENT if on else C_MUTED),
                        font=ctk.CTkFont(size=14, weight="bold" if on else "normal"))
        self._page = key
        if key == "saved":
            self._refresh_saved()
        if key == "search":
            self.after(50, lambda: self.s_entry.focus_set())

    def _section(self, parent, text: str, right=None):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=(14, 8))
        lbl = ctk.CTkLabel(row, text=text.upper(), text_color=C_MUTED, anchor="w",
                           font=ctk.CTkFont(size=12, weight="bold"))
        lbl.pack(side="left")
        return row, lbl

    def toast_msg(self, text: str, action: str | None = None, command=None, ms: int = 4500):
        for w in self.toast.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.toast, text=text, text_color=C_TEXT, font=ctk.CTkFont(size=13)).pack(
            side="left", padx=(16, 10), pady=10)
        if action and command:
            def run():
                self.toast.place_forget()
                command()
            pill_btn(self.toast, action, run, "link", height=28).pack(side="right", padx=(0, 10))
        self.toast.place(relx=0.5, rely=1.0, y=-18, anchor="s")
        self.toast.lift()
        if self._toast_job:
            self.after_cancel(self._toast_job)
        self._toast_job = self.after(ms, self.toast.place_forget)

    # =====================================================================================
    # Home
    def _build_home(self, p):
        top = ctk.CTkFrame(p, fg_color="transparent")
        top.pack(fill="x")
        self.home_search = ctk.CTkEntry(top, placeholder_text=T("Search a song, album or artist"), height=42,
                                        corner_radius=21, border_width=0, fg_color=C_SURFACE2,
                                        font=ctk.CTkFont(size=14))
        self.home_search.pack(side="left", fill="x", expand=True)
        self.home_search.bind("<Return>", lambda _e: self.search_for(self.home_search.get()))
        self.status_pill = ctk.CTkLabel(top, text="", fg_color=C_ACCENT_DIM, text_color=C_ACCENT, corner_radius=13,
                                        height=26, padx=12, font=ctk.CTkFont(size=12, weight="bold"))
        self.status_pill.pack(side="left", padx=(12, 0))
        self.status_label = self.status_pill  # old name, still used by a few helpers
        self.banner_box = ctk.CTkFrame(p, fg_color="transparent", height=1)
        self.banner_box.pack(fill="x")

        self._section(p, T("Add songs"))
        cards = ctk.CTkFrame(p, fg_color="transparent")
        cards.pack(fill="x")
        for c in range(3):
            cards.grid_columnconfigure(c, weight=1, uniform="cards")
        self.card_paste = Card(cards, "paste", T("Paste list"), T("Artist - Title lines"), self.edit_list)
        self.card_link = Card(cards, "link", T("Playlist link"), T("Spotify · Apple Music · SoundCloud"), self.open_link_dialog)
        self.card_file = Card(cards, "import", T("Import file"), ".txt · .csv · .m3u", self.load_txt)
        for c, w in enumerate((self.card_paste, self.card_link, self.card_file)):
            w.grid(row=0, column=c, sticky="ew", padx=(0 if c == 0 else 6, 0 if c == 2 else 6))
        Tooltip(self.card_paste, T("Type or paste songs, one per line. 'Artist - Title' works best, "
                                   "but 'Artist Title' is fine too."))
        Tooltip(self.card_link, T("Paste a public Spotify, Apple Music or SoundCloud playlist or album link."))
        Tooltip(self.card_file, T("A song list from Chosic, TuneMyMusic, Soundiiz, Exportify or a music player."))

        head, self.count_label = self._section(p, T("Your list"))
        self.clear_songs_btn = pill_btn(head, T("Clear"), self.clear_songs, "danger", height=28)
        self.clear_songs_btn.pack(side="right")
        self.add_btn = pill_btn(head, T("Add to queue"), self.add_to_queue, "link", height=28)
        if not self.simple:
            self.add_btn.pack(side="right", padx=(0, 6))
            Tooltip(self.add_btn, T("Keep this list for later and start another one. Each list gets its own "
                                    "folder; the queue downloads them one after another."))
        self.edit_btn = pill_btn(head, T("Edit as text"), self.edit_list, "link", height=28)
        self.edit_btn.pack(side="right", padx=(0, 6))

        self.list_frame = ctk.CTkScrollableFrame(p, fg_color=C_SURFACE, corner_radius=16, border_width=1,
                                                 border_color=C_BORDER)
        self.list_frame.pack(fill="both", expand=True)

        foot = ctk.CTkFrame(p, fg_color="transparent")
        foot.pack(fill="x", pady=(14, 0))
        fold = ctk.CTkFrame(foot, fg_color=C_SURFACE, corner_radius=14, border_width=1, border_color=C_BORDER,
                            height=48)
        fold.pack(side="left", fill="x", expand=True)
        fold.pack_propagate(False)
        ctk.CTkLabel(fold, text="", image=icon("folder", 16, C_MUTED)).pack(side="left", padx=(14, 6))
        self.folder_summary = ctk.CTkLabel(fold, text="", anchor="w", text_color=C_TEXT, font=ctk.CTkFont(size=13))
        self.folder_summary.pack(side="left", fill="x", expand=True)
        pill_btn(fold, T("Change"), lambda: self.show_page("settings"), "link", height=30).pack(side="right", padx=8)
        self.start_btn = ctk.CTkButton(foot, text=T("Download"), image=icon("download", 18, C_ON_ACCENT),
                                       height=48, corner_radius=24, fg_color=C_ACCENT, hover_color=C_ACCENT_H,
                                       text_color=C_ON_ACCENT, font=ctk.CTkFont(size=15, weight="bold"),
                                       command=self.start, width=220)
        self.start_btn.pack(side="right", padx=(12, 0))
        self._update_folder_summary()

    def _update_folder_summary(self):
        src = {"Both": "Bandcamp → YouTube", "Bandcamp only": "Bandcamp", "YouTube only": "YouTube"}[self.source.get()]
        if self.source.get() != "Bandcamp only" and load_config().get("soundcloud", True):
            src += " → SoundCloud"
        name = os.path.basename(self.folder.rstrip("/\\")) or self.folder if self.folder else T("No folder chosen yet")
        try:
            self.folder_summary.configure(text=f"{name}  ·  {src}",
                                          text_color=C_TEXT if self.folder else C_ERR)
        except Exception:
            pass

    def _set_items(self, items: list[str], name: str | None = None):
        self.items = [t for t in (fix_surrogates(str(x)) for x in items) if t.strip()]
        if name is not None:
            self._loaded_name = name
        self._save_draft()
        self._refresh_list()

    def add_lines(self, songs: list[str], name: str | None = None):
        songs = [fix_surrogates(str(x)) for x in songs]
        known = {s.lower() for s in self.items}
        new = [s for s in songs if s.lower() not in known]
        if name and not self.items:
            self._loaded_name = name
        self.items.extend(new)
        self._save_draft()
        self._refresh_list()
        return len(new)

    def _save_draft(self):
        try:
            cfg = load_config()
            cfg["draft_list"] = "\n".join(self.items[:5000])
            save_config(cfg)
        except Exception:
            pass

    def _refresh_list(self):
        if not hasattr(self, "list_frame"):
            return
        n = len(self.items)
        self.count_label.configure(text=(T("Your list") + " · " + (T("1 song") if n == 1 else T("{n} songs", n=n))).upper())
        for w in self.list_frame.winfo_children():
            w.destroy()
        if not n:
            box = ctk.CTkFrame(self.list_frame, fg_color="transparent")
            box.pack(fill="both", expand=True, pady=40)
            ctk.CTkLabel(box, text="", image=icon("note", 34, C_MUTED)).pack()
            ctk.CTkLabel(box, text=T("Your list is empty"), font=ctk.CTkFont(size=15, weight="bold"),
                         text_color=C_TEXT).pack(pady=(8, 2))
            ctk.CTkLabel(box, text=T("Paste songs, add a playlist link, import a file – or search above "
                                     "and add songs with +."), text_color=C_MUTED, wraplength=460).pack()
        for idx, song in enumerate(self.items[: self.MAX_ROWS]):
            self._song_row(self.list_frame, idx, song)
        if n > self.MAX_ROWS:
            ctk.CTkLabel(self.list_frame, text=T("… and {n} more", n=n - self.MAX_ROWS), text_color=C_MUTED).pack(
                pady=8)
        jobs = len(self.queue)
        if self.running:
            self.start_btn.configure(text=T("Stop"), image=icon("stop", 16, "#FFFFFF"), fg_color=C_ERR_BG,
                                     hover_color="#a33a3a", text_color="#FFFFFF")
        else:
            if n and jobs:
                label = T("Download all ({n} lists)", n=jobs + 1)
            elif jobs:
                label = T("Download queue ({n})", n=jobs)
            elif getattr(self, "_resume_jobs", None):
                label = T("Resume")
            else:
                label = T("Download 1 song") if n == 1 else T("Download {n} songs", n=n) if n else T("Download")
            self.start_btn.configure(text=label, image=icon("download", 18, C_ON_ACCENT), fg_color=C_ACCENT,
                                     hover_color=C_ACCENT_H, text_color=C_ON_ACCENT, state="normal")
        self._lookup_rows()

    def _song_row(self, parent, idx: int, song: str):
        row = ctk.CTkFrame(parent, fg_color="transparent", height=54)
        row.pack(fill="x", padx=6)
        row.pack_propagate(False)
        artist, title = _split_query(song)
        info = self._line_info.get(song) or {}
        cov = Cover(row, 38, title or song, info.get("cover") or (SONG_META.get(song) or {}).get("cover_url", ""),
                    self.covers)
        cov.pack(side="left", padx=(8, 12))
        row._cover = cov
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(box, text=title or song, anchor="w", font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=C_TEXT).pack(fill="x")
        ctk.CTkLabel(box, text=artist or T("Artist not given"), anchor="w", font=ctk.CTkFont(size=12),
                     text_color=C_MUTED).pack(fill="x")
        x = ctk.CTkButton(row, text="", image=icon("x", 12, C_MUTED), width=26, height=26, corner_radius=13,
                          fg_color="transparent", hover_color=C_SURFACE2, command=lambda s=song: self.remove_item(s))
        x.pack(side="right", padx=(4, 8))
        st = info.get("state")
        if st == "have":
            chip(row, T("Already saved"), "muted").pack(side="right")
        else:
            chip(row, T("Ready"), "ok").pack(side="right")
        if idx < self.MAX_ROWS - 1:
            ctk.CTkFrame(parent, fg_color=C_BORDER, height=1).pack(fill="x", padx=14)

    def remove_item(self, song: str):
        if self.running:
            return
        self.items = [s for s in self.items if s != song]
        self._save_draft()
        self._refresh_list()

    def _lookup_rows(self):
        """Covers and 'already saved' for the first rows, in the background (cheap, cached)."""
        todo = [s for s in self.items[:40] if s not in self._line_info]
        folder = self.folder
        if not todo:
            return
        for s in todo:
            self._line_info[s] = {}

        def work():
            changed = False
            for s in todo:
                info = {}
                try:
                    if folder and find_in_tree(folder, sanitize_filename(s), self._tree_index):
                        info["state"] = "have"
                    a, t = _split_query(s)
                    res = _itunes_api("search", {"term": f"{a} {clean_title(t)}".strip()[:200], "media": "music",
                                                 "entity": "song", "limit": 10})
                    r = itunes_choose(res, a, t, s)
                    if r and r.get("artworkUrl100"):
                        info["cover"] = _art(r["artworkUrl100"], 200)
                except Exception:
                    pass
                self._line_info[s] = info
                changed = changed or bool(info)
            if changed:
                self.after(0, self._update_row_covers)
        threading.Thread(target=work, daemon=True).start()

    def _update_row_covers(self):
        if self._page == "home" and not self.running:
            y = self.list_frame._parent_canvas.yview()
            self._refresh_list()
            try:
                self.list_frame._parent_canvas.yview_moveto(y[0])
            except Exception:
                pass

    def clear_songs(self):
        if self.running or not self.items:
            return
        old = list(self.items)
        self._set_items([], "")
        self.toast_msg(T("List cleared"), T("Undo"), lambda: self._set_items(old))
        if getattr(self, "_resume_jobs", None):
            self._resume_jobs = None
            self._refresh_queue_ui()

    # -- Paste list (text editor) --------------------------------------------------------------
    def edit_list(self):
        if self.running:
            return
        dlg = self._dialog(T("Paste list"), 640, 560)
        ctk.CTkLabel(dlg.body, text=T("One song per line. 'Artist - Title' works best; 'Artist Title' is fine too."),
                     text_color=C_MUTED, anchor="w", wraplength=580, justify="left").pack(fill="x", pady=(0, 8))
        box = ctk.CTkTextbox(dlg.body, fg_color=C_SURFACE2, corner_radius=12, font=ctk.CTkFont(size=13),
                             wrap="none", undo=True)
        box.pack(fill="both", expand=True)
        try:
            box._textbox.configure(selectbackground=hx(C_ACCENT_DIM), inactiveselectbackground=hx(C_ACCENT_DIM),
                                   selectforeground=hx(C_TEXT), maxundo=200)
        except Exception:
            pass
        box.insert("1.0", "\n".join(self.items) + ("\n" if self.items else ""))
        cnt = ctk.CTkLabel(dlg.foot, text="", text_color=C_MUTED)
        cnt.pack(side="left")
        job = {"id": None}

        def recount(_e=None):
            if job["id"]:
                dlg.after_cancel(job["id"])

            def do():
                n = len(parse_song_lines(box.get("1.0", "end")))
                cnt.configure(text=T("1 song") if n == 1 else T("{n} songs", n=n))
            job["id"] = dlg.after(150, do)
        box.bind("<KeyRelease>", recount, add="+")
        box.bind("<<Paste>>", recount, add="+")
        recount()

        def save():
            text = box.get("1.0", "end")
            kind = link_kind(text)
            dlg.destroy()
            if kind:
                self.open_link_dialog(text.strip())
                return
            self._set_items(parse_song_lines(text))
        pill_btn(dlg.foot, T("Save"), save, "primary", width=120).pack(side="right")
        pill_btn(dlg.foot, T("Cancel"), dlg.destroy, "ghost", width=100).pack(side="right", padx=8)
        dlg.after(150, box.focus_set)

    def _dialog(self, title: str, w: int, h: int):
        dlg = ctk.CTkToplevel(self)
        dlg.title(title)
        self._apply_icon(dlg)
        dlg.configure(fg_color=C_BG)
        dlg.transient(self)
        self.update_idletasks()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 3)
        dlg.geometry(f"{w}x{h}+{x}+{y}")
        dlg.minsize(min(w, 420), min(h, 300))
        ctk.CTkLabel(dlg, text=title, anchor="w", font=ctk.CTkFont(size=18, weight="bold"),
                     text_color=C_TEXT).pack(fill="x", padx=22, pady=(18, 8))
        dlg.foot = ctk.CTkFrame(dlg, fg_color="transparent")
        dlg.foot.pack(side="bottom", fill="x", padx=22, pady=(8, 18))
        dlg.body = ctk.CTkFrame(dlg, fg_color="transparent")
        dlg.body.pack(fill="both", expand=True, padx=22)
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        self.after(50, lambda: self._grab(dlg))
        return dlg

    # -- Playlist links (Spotify / Apple Music) ------------------------------------------------
    def open_link_dialog(self, prefill: str = ""):
        if self.running:
            self.toast_msg(T("Wait until the download finishes, or press Stop."))
            return
        dlg = self._dialog(T("Playlist link"), 600, 400)
        ctk.CTkLabel(dlg.body, text=T("Paste a public Spotify, Apple Music or SoundCloud playlist or album link. In the app: "
                                      "Share → Copy link."), text_color=C_MUTED, anchor="w",
                     wraplength=550, justify="left").pack(fill="x")
        entry = ctk.CTkEntry(dlg.body, height=42, corner_radius=12, placeholder_text="https://open.spotify.com/playlist/…")
        entry.pack(fill="x", pady=(10, 6))
        if not prefill:
            try:
                clip = self.clipboard_get().strip()
                prefill = clip if link_kind(clip) else ""
            except Exception:
                prefill = ""
        if prefill:
            entry.insert(0, prefill)
        found = ctk.CTkLabel(dlg.body, text="", anchor="w", text_color=C_ACCENT, font=ctk.CTkFont(size=13, weight="bold"))
        found.pack(fill="x")
        warn = ctk.CTkFrame(dlg.body, fg_color=C_WARN_BG, corner_radius=12)
        status = ctk.CTkLabel(dlg.body, text="", anchor="w", justify="left", wraplength=550, text_color=C_ERR)
        status.pack(fill="x", pady=(6, 0))
        go = pill_btn(dlg.foot, T("Add"), None, "primary", width=140)
        go.pack(side="right")
        pill_btn(dlg.foot, T("Cancel"), dlg.destroy, "ghost", width=100).pack(side="right", padx=8)

        def build_warn():
            for w in warn.winfo_children():
                w.destroy()
            ctk.CTkLabel(warn, text="", image=icon("warn", 18, C_WARN_TX)).pack(side="left", padx=(12, 8), pady=12)
            ctk.CTkLabel(warn, text=T("Spotify links need a one-time setup (a free Client ID)."), text_color=C_WARN_TX,
                         anchor="w", wraplength=300, justify="left").pack(side="left", fill="x", expand=True)
            pill_btn(warn, T("Use Chosic"), lambda: (dlg.destroy(), self.open_chosic()), "ghost", height=30).pack(
                side="right", padx=(4, 12))
            pill_btn(warn, T("Set up"), lambda: (dlg.destroy(), self.spotify_setup()), "primary", height=30).pack(
                side="right")

        def check(_e=None):
            kind = link_kind(entry.get())
            status.configure(text="")
            warn.pack_forget()
            if kind == "spotify":
                found.configure(text=T("Spotify link ✓"))
                if not self._client_id():
                    warn.pack(fill="x", pady=(8, 0), before=status)
                    build_warn()
                    go.configure(state="disabled")
                    return
            elif kind == "apple":
                found.configure(text=T("Apple Music link ✓"))
            elif kind == "soundcloud":
                found.configure(text=T("SoundCloud link ✓"))
            else:
                found.configure(text="")
            go.configure(state="normal" if kind else "disabled")
        entry.bind("<KeyRelease>", check)
        entry.bind("<<Paste>>", lambda _e: dlg.after(30, check))
        check()

        def add():
            url = entry.get().strip()
            kind = link_kind(url)
            if not kind:
                status.configure(text=T("That isn't a Spotify, Apple Music or SoundCloud playlist or album link."))
                return
            if not self.folder:
                status.configure(text=T("Choose a save folder first (Settings)."))
                return
            if kind == "spotify":
                dlg.destroy()
                self._add_spotify_job(url)
                return
            go.configure(state="disabled", text=T("Getting songs…"))

            def work():
                try:
                    name, songs = fetch_link_playlist(url)
                    err = None
                except ValueError as e:
                    name, songs, err = "", [], str(e)
                except Exception as e:
                    name, songs, err = "", [], T("Something went wrong: {e}", e=e)

                def done():
                    if err or not songs:
                        try:
                            status.configure(text=err or T("No songs found on that page."))
                            go.configure(state="normal", text=T("Add"))
                        except Exception:
                            pass
                        return
                    try:
                        dlg.destroy()
                    except Exception:
                        pass
                    label = name or PLAYLIST_LABEL[kind]
                    n = self.add_lines(songs, label)
                    remember_playlist(url, kind, label, os.path.join(self.folder, sanitize_filename(label)))
                    self.show_page("home")
                    self.toast_msg(T("{n} songs added from {name}", n=n, name=label))
                self.after(0, done)
            threading.Thread(target=work, daemon=True).start()
        go.configure(command=add)
        entry.bind("<Return>", lambda _e: add())
        dlg.after(150, entry.focus_set)

    def _client_id(self) -> str:
        return (load_config().get("client_id") or "").strip()

    def _add_spotify_job(self, url: str, name: str = "", folder: str = ""):
        m = re.search(r"(playlist|album)[/:]([a-zA-Z0-9]+)", url)
        job = {"mode": "spotify", "out_dir": self.folder, "source": self.source.get(), **self._job_extras(),
               "url": url, "cid": self._client_id(), "secret": "", "songs": None,
               "name": name or T("Spotify playlist") + (f" …{m.group(2)[:6]}" if m else ""),
               "count": 0, "subfolder": True}
        self.queue.append(job)
        remember_playlist(url, "spotify", job["name"], folder or os.path.join(self.folder, "(playlist name)"))
        self._save_queue()
        self._refresh_queue_ui()
        self._refresh_list()
        self.toast_msg(T("Spotify playlist added to the queue"), T("View"), lambda: self.show_page("queue"))

    def spotify_setup(self):
        """The one-time Spotify setup, with a clear warning first."""
        dlg = self._dialog(T("Spotify setup"), 600, 470)
        warn = ctk.CTkFrame(dlg.body, fg_color=C_WARN_BG, corner_radius=12)
        warn.pack(fill="x")
        ctk.CTkLabel(warn, text="", image=icon("warn", 22, C_WARN_TX)).pack(side="left", anchor="n", padx=(14, 10), pady=14)
        txt = ctk.CTkFrame(warn, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, pady=12, padx=(0, 14))
        ctk.CTkLabel(txt, text=T("Use a spare Spotify account for this"), text_color=C_WARN_TX, anchor="w",
                     font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
        ctk.CTkLabel(txt, text=T("Getting a Client ID means signing up as a Spotify developer. The risk is low, but to "
                                 "keep your main account safe we suggest doing it with a separate, free Spotify "
                                 "account. Spotify may also ask for a Premium account to create one."),
                     text_color=C_WARN_TX, anchor="w", justify="left", wraplength=460).pack(fill="x", pady=(4, 0))
        ctk.CTkLabel(dlg.body, text=T("Don't want to? Use Chosic instead: it turns any public Spotify playlist into a "
                                      "file you can import here. No account needed."), text_color=C_TEXT, anchor="w",
                     justify="left", wraplength=550).pack(fill="x", pady=(14, 0))

        def cont():
            dlg.destroy()
            self.open_spotify_dashboard()
            self.show_client_id_help()
            self.show_page("settings")
            try:
                self.client_id.focus_set()
            except Exception:
                pass
        pill_btn(dlg.foot, T("Continue with setup"), cont, "primary").pack(side="right")
        pill_btn(dlg.foot, T("Use Chosic instead"), lambda: (dlg.destroy(), self.open_chosic()), "ghost").pack(
            side="right", padx=8)

    # =====================================================================================
    # Search (Apple's catalogue: covers, 30-second previews)
    def _build_search(self, p):
        top = ctk.CTkFrame(p, fg_color="transparent")
        top.pack(fill="x")
        self.s_back = ctk.CTkButton(top, text="", image=icon("back", 18, C_TEXT), width=42, height=42,
                                    corner_radius=21, fg_color=C_SURFACE2, hover_color=C_SURFACE3,
                                    command=self._search_back)
        self.s_entry = ctk.CTkEntry(top, placeholder_text=T("Search a song, album or artist"), height=42,
                                    corner_radius=21, border_width=0, fg_color=C_SURFACE2, font=ctk.CTkFont(size=14))
        self.s_entry.pack(side="left", fill="x", expand=True)
        self.s_entry.bind("<Return>", lambda _e: self.run_search())
        self.s_kinds = {T("Songs"): "song", T("Albums"): "album", T("Artists"): "artist"}
        self.s_kind = ctk.StringVar(value=T("Songs"))
        seg = ctk.CTkSegmentedButton(p, values=list(self.s_kinds), variable=self.s_kind, command=lambda _v: self.run_search(),
                                     selected_color=C_SEG, selected_hover_color=C_SEG_H, text_color=C_TEXT, unselected_color=C_SURFACE2,
                                     unselected_hover_color=C_SURFACE3,
                                     font=ctk.CTkFont(size=13, weight="bold"), height=34, corner_radius=17)
        seg.pack(anchor="w", pady=(14, 12))
        self.s_seg = seg
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)
        self.s_results = ctk.CTkScrollableFrame(body, fg_color=C_SURFACE, corner_radius=16, border_width=1,
                                                border_color=C_BORDER)
        self.s_results.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.s_side = ctk.CTkFrame(body, fg_color="transparent")
        self.s_side.grid(row=0, column=1, sticky="nsew")
        self._search_empty(T("Find songs with their album cover, listen to 30 seconds, and add them to your list "
                             "with +."))
        self._build_preview_card()
        self.s_extra = ctk.CTkFrame(self.s_side, fg_color="transparent")
        self.s_extra.pack(fill="both", expand=True, pady=(14, 0))
        self._s_stack: list = []

    def _search_empty(self, text: str):
        for w in self.s_results.winfo_children():
            w.destroy()
        box = ctk.CTkFrame(self.s_results, fg_color="transparent")
        box.pack(fill="both", expand=True, pady=60)
        ctk.CTkLabel(box, text="", image=icon("search", 34, C_MUTED)).pack()
        ctk.CTkLabel(box, text=text, text_color=C_MUTED, wraplength=420).pack(pady=(10, 0))

    def _build_preview_card(self):
        c = ctk.CTkFrame(self.s_side, fg_color=C_SURFACE, corner_radius=16, border_width=1, border_color=C_BORDER)
        self.pv_card = c
        row = ctk.CTkFrame(c, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(14, 8))
        self.pv_cover_box = ctk.CTkFrame(row, fg_color="transparent", width=84, height=84)
        self.pv_cover_box.pack(side="left")
        txt = ctk.CTkFrame(row, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, padx=(14, 0))
        self.pv_kicker = ctk.CTkLabel(txt, text=T("Now previewing · 30 s"), text_color=C_MUTED, anchor="w",
                                      font=ctk.CTkFont(size=12))
        self.pv_kicker.pack(fill="x")
        self.pv_title = ctk.CTkLabel(txt, text="", anchor="w", font=ctk.CTkFont(size=16, weight="bold"),
                                     text_color=C_TEXT, wraplength=220, justify="left")
        self.pv_title.pack(fill="x")
        self.pv_artist = ctk.CTkLabel(txt, text="", anchor="w", text_color=C_MUTED)
        self.pv_artist.pack(fill="x")
        self.pv_bar = ctk.CTkProgressBar(c, height=6, progress_color=C_ACCENT, fg_color=C_SURFACE3)
        self.pv_bar.pack(fill="x", padx=14, pady=(4, 4))
        self.pv_bar.set(0)
        self.pv_note = ctk.CTkLabel(c, text="", text_color=C_MUTED, anchor="w", font=ctk.CTkFont(size=11))
        self.pv_note.pack(fill="x", padx=14, pady=(0, 12))

    def search_for(self, text: str):
        text = (text or "").strip()
        if not text:
            self.show_page("search")
            return
        if link_kind(text):
            self.home_search.delete(0, "end")
            self.open_link_dialog(text)
            return
        self.show_page("search")
        self.s_entry.delete(0, "end")
        self.s_entry.insert(0, text)
        self.home_search.delete(0, "end")
        self.run_search()

    def run_search(self):
        term = self.s_entry.get().strip()
        if not term:
            return
        kind = self.s_kinds.get(self.s_kind.get(), "song")
        self._s_stack = []
        self.s_back.pack_forget()
        self._search_empty(T("Searching…"))
        self._s_token = token = object()

        def work():
            items = catalog_search(term, kind)
            artists = catalog_search(term, "artist", 6) if kind == "song" else []
            self.after(0, lambda: self._show_results(token, term, kind, items, artists))
        threading.Thread(target=work, daemon=True).start()

    def _show_results(self, token, term, kind, items, artists):
        if token is not getattr(self, "_s_token", None):
            return
        for w in self.s_results.winfo_children():
            w.destroy()
        for w in self.s_extra.winfo_children():
            w.destroy()
        if not items:
            self._search_empty(T("Nothing found for “{term}”. Check the spelling, or add it as typed.", term=term))
        if kind == "song":
            for it in items:
                self._result_song_row(self.s_results, it)
        elif kind == "album":
            self._album_grid(self.s_results, items)
        else:
            for it in items:
                self._artist_row(self.s_results, it)
        if artists:
            ctk.CTkLabel(self.s_extra, text=T("Artists").upper(), text_color=C_MUTED, anchor="w",
                         font=ctk.CTkFont(size=12, weight="bold")).pack(fill="x", pady=(0, 8))
            strip = ctk.CTkFrame(self.s_extra, fg_color="transparent")
            strip.pack(fill="x")
            for a in artists[:3]:
                b = ctk.CTkFrame(strip, fg_color="transparent")
                b.pack(side="left", padx=(0, 14))
                cv = Cover(b, 64, a["title"], round_=True)
                cv.pack()
                ctk.CTkLabel(b, text=a["title"], text_color=C_TEXT, wraplength=90, font=ctk.CTkFont(size=12)).pack()
                for w in (cv, b):
                    w.bind("<Button-1>", lambda _e, aa=a: self.open_artist(aa))
                cv.configure(cursor="hand2")
        add = ctk.CTkFrame(self.s_extra, fg_color="transparent")
        add.pack(fill="x", pady=(14, 0))
        ctk.CTkLabel(add, text=T("Can't find it?"), text_color=C_MUTED).pack(side="left")
        pill_btn(add, T("Add “{term}” as typed", term=term[:40]), lambda: self._add_typed(term), "link",
                 height=28).pack(side="left")

    def _add_typed(self, term):
        n = self.add_lines(parse_song_lines(term))
        self.toast_msg(T("Added to your list") if n else T("Already in your list"), T("View"),
                       lambda: self.show_page("home"))

    def _in_list(self, line: str) -> bool:
        low = line.lower()
        return any(s.lower() == low for s in self.items)

    def _result_song_row(self, parent, it: dict, number: int | None = None):
        row = ctk.CTkFrame(parent, fg_color="transparent", height=58)
        row.pack(fill="x", padx=6)
        row.pack_propagate(False)
        if number is not None:
            ctk.CTkLabel(row, text=str(number), width=28, text_color=C_MUTED).pack(side="left", padx=(6, 0))
        else:
            Cover(row, 42, it["album"] or it["title"], it.get("cover", ""), self.covers).pack(side="left", padx=(8, 12))
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True, padx=(6 if number is not None else 0, 0))
        ctk.CTkLabel(box, text=it["title"], anchor="w", font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=C_TEXT).pack(fill="x")
        sub = " · ".join(x for x in (it["artist"] if number is None else "", it.get("album") if number is None else "",
                                          _fmt_len(it["seconds"]) if it.get("seconds") else "") if x)
        ctk.CTkLabel(box, text=sub, anchor="w", font=ctk.CTkFont(size=12), text_color=C_MUTED).pack(fill="x")
        line = f"{it['artist']} - {it['title']}"
        added = self._in_list(line)
        add = round_btn(row, "check" if added else "plus", None, filled=added)
        add.configure(command=lambda i=it, b=add: self._add_result(i, b))
        add.pack(side="right", padx=(6, 10))
        pv = round_btn(row, "pause" if self.preview.key == it.get("id") else "play", None, color=C_MUTED)
        pv.configure(command=lambda i=it: self.play_preview(i))
        pv.pack(side="right")
        row._pv, row._item = pv, it
        self._pv_buttons = [b for b in getattr(self, "_pv_buttons", []) if b.winfo_exists()] + [pv]
        pv._item_id = it.get("id")

    def _add_result(self, it: dict, btn):
        line = catalog_line(it)
        if self._in_list(line):
            self.items = [s for s in self.items if s.lower() != line.lower()]
            self._save_draft()
            self._refresh_list()
            btn.configure(image=icon("plus", 14, C_ACCENT), fg_color="transparent", border_width=2)
            return
        self.add_lines([line])
        btn.configure(image=icon("check", 14, C_ON_ACCENT), fg_color=C_ACCENT, border_width=0)
        self.toast_msg(T("Added: {song}", song=it["title"]), T("Undo"), lambda: self._undo_add(line, btn))

    def _undo_add(self, line, btn):
        self.items = [s for s in self.items if s.lower() != line.lower()]
        self._save_draft()
        self._refresh_list()
        try:
            btn.configure(image=icon("plus", 14, C_ACCENT), fg_color="transparent", border_width=2)
        except Exception:
            pass

    def _album_grid(self, parent, albums: list[dict]):
        grid = ctk.CTkFrame(parent, fg_color="transparent")
        grid.pack(fill="x", padx=6, pady=6)
        cols = 3
        for c in range(cols):
            grid.grid_columnconfigure(c, weight=1, uniform="alb")
        for i, a in enumerate(albums[:60]):
            card = ctk.CTkFrame(grid, fg_color=C_SURFACE2, corner_radius=14)
            card.grid(row=i // cols, column=i % cols, sticky="nsew", padx=6, pady=6)
            cv = Cover(card, 150, a["title"], a.get("cover", ""), self.covers)
            cv.pack(padx=10, pady=(10, 6))
            ctk.CTkLabel(card, text=a["title"], text_color=C_TEXT, font=ctk.CTkFont(size=13, weight="bold"),
                         wraplength=150, anchor="w", justify="left").pack(fill="x", padx=10)
            sub = " · ".join(x for x in (a.get("artist", ""), a.get("year", ""),
                                              (T("1 song") if a.get("count") == 1 else T("{n} songs", n=a.get("count")))
                                              if a.get("count") else "") if x)
            ctk.CTkLabel(card, text=sub, text_color=C_MUTED, font=ctk.CTkFont(size=11), wraplength=150,
                         anchor="w", justify="left").pack(fill="x", padx=10, pady=(0, 10))
            for w in (card, cv):
                w.bind("<Button-1>", lambda _e, aa=a: self.open_album(aa))
            card.configure(cursor="hand2")

    def _artist_row(self, parent, a: dict):
        row = ctk.CTkFrame(parent, fg_color="transparent", height=60)
        row.pack(fill="x", padx=6)
        row.pack_propagate(False)
        Cover(row, 44, a["title"], round_=True).pack(side="left", padx=(8, 12))
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(box, text=a["title"], anchor="w", text_color=C_TEXT, font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
        ctk.CTkLabel(box, text=a.get("genre") or "", anchor="w", text_color=C_MUTED, font=ctk.CTkFont(size=12)).pack(fill="x")
        ctk.CTkLabel(row, text="", image=icon("next", 16, C_MUTED)).pack(side="right", padx=12)
        for w in (row, box):
            w.bind("<Button-1>", lambda _e, aa=a: self.open_artist(aa))
        row.configure(cursor="hand2")

    def _search_back(self):
        if self._s_stack:
            self._s_stack.pop()()

    def _push_view(self, restore):
        self._s_stack.append(restore)
        self.s_back.pack(side="left", padx=(0, 10), before=self.s_entry)

    def _snapshot_results(self):
        """Remember what the results area shows, so Back can redraw it."""
        term = self.s_entry.get()
        kind = self.s_kind.get()

        def restore():
            self.s_entry.delete(0, "end")
            self.s_entry.insert(0, term)
            self.s_kind.set(kind)
            stack = list(self._s_stack)
            self.run_search()
            self._s_stack = stack
            if stack:
                self.s_back.pack(side="left", padx=(0, 10), before=self.s_entry)
        return restore

    def open_artist(self, a: dict):
        self._push_view(self._snapshot_results())
        self._search_empty(T("Loading…"))

        def work():
            albums = catalog_artist_albums(a.get("id"))
            def show():
                for w in self.s_results.winfo_children():
                    w.destroy()
                ctk.CTkLabel(self.s_results, text=a["title"], anchor="w", text_color=C_TEXT,
                             font=ctk.CTkFont(size=22, weight="bold")).pack(fill="x", padx=14, pady=(12, 4))
                if not albums:
                    ctk.CTkLabel(self.s_results, text=T("No albums found."), text_color=C_MUTED).pack(pady=20)
                self._album_grid(self.s_results, albums)
            self.after(0, show)
        threading.Thread(target=work, daemon=True).start()

    def open_album(self, a: dict):
        self._push_view(self._snapshot_results())
        self._search_empty(T("Loading…"))

        def work():
            album, songs = catalog_album(a.get("id"))
            self.after(0, lambda: self._show_album(album or a, songs))
        threading.Thread(target=work, daemon=True).start()

    def _show_album(self, a: dict, songs: list[dict]):
        for w in self.s_results.winfo_children():
            w.destroy()
        head = ctk.CTkFrame(self.s_results, fg_color="transparent")
        head.pack(fill="x", padx=10, pady=10)
        Cover(head, 140, a["title"], a.get("cover", ""), self.covers).pack(side="left")
        txt = ctk.CTkFrame(head, fg_color="transparent")
        txt.pack(side="left", fill="both", expand=True, padx=(16, 0))
        ctk.CTkLabel(txt, text=(T("Album") + (f" · {a['year']}" if a.get("year") else "")).upper(),
                     text_color=C_MUTED, anchor="w", font=ctk.CTkFont(size=12, weight="bold")).pack(fill="x", pady=(10, 0))
        ctk.CTkLabel(txt, text=a["title"], text_color=C_TEXT, anchor="w", wraplength=320, justify="left",
                     font=ctk.CTkFont(size=22, weight="bold")).pack(fill="x")
        ctk.CTkLabel(txt, text=a.get("artist", ""), text_color=C_ACCENT, anchor="w",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(fill="x")
        btns = ctk.CTkFrame(txt, fg_color="transparent")
        btns.pack(fill="x", pady=(10, 0))
        pill_btn(btns, T("Add all {n}", n=len(songs)), lambda: self._add_album(a, songs), "primary",
                 icon_kind="plus").pack(side="left")
        for i, s in enumerate(songs, 1):
            self._result_song_row(self.s_results, s, number=s.get("track") or i)

    def _add_album(self, a, songs):
        lines = [catalog_line(s) for s in songs]
        n = self.add_lines(lines, a.get("title"))
        self.toast_msg(T("{album} added · {n} songs in your list", album=a["title"], n=len(self.items)),
                       T("Undo"), lambda: self._set_items([s for s in self.items if s not in lines]))
        self._show_album(a, songs)
        return n

    # -- previews ------------------------------------------------------------------------------
    def play_preview(self, it: dict):
        if self.preview.key == it.get("id"):
            self.preview.stop()
            self._preview_changed()
            return
        if not PreviewPlayer.available():
            self.toast_msg(T("Previews need the audio part of SEVBY, which is missing in this copy."))
            return
        for w in self.pv_cover_box.winfo_children():
            w.destroy()
        Cover(self.pv_cover_box, 84, it.get("album") or it["title"], it.get("cover", ""), self.covers).pack()
        self.pv_title.configure(text=it["title"])
        self.pv_artist.configure(text=it["artist"])
        self.pv_note.configure(text=T("Loading the preview…"))
        self.pv_bar.set(0)
        if not self.pv_card.winfo_ismapped():
            self.pv_card.pack(fill="x", before=self.s_extra)
        self.preview.play(it.get("preview") or "", it.get("id"), lambda: self.after(0, self._preview_changed),
                          it["artist"], it["title"])
        self._preview_changed()
        self._tick_preview()

    def _preview_changed(self):
        for b in getattr(self, "_pv_buttons", []):
            try:
                if b.winfo_exists():
                    on = self.preview.key is not None and b._item_id == self.preview.key
                    b.configure(image=icon("pause" if on else "play", 14, C_MUTED))
            except Exception:
                pass
        if self.preview.error:
            self.pv_note.configure(text=T("No preview for this song."))
        elif self.preview.key is None and self.preview.progress >= 1.0:
            self.pv_note.configure(text=T("Preview finished"))

    def _tick_preview(self):
        if self.preview.key is None:
            return
        self.pv_bar.set(self.preview.progress)
        secs = int(30 * self.preview.progress)
        if self.preview.progress > 0:
            self.pv_note.configure(text=T("0:{s:02d} / 0:30 · preview from Apple Music", s=secs))
        self.after(200, self._tick_preview)

    # =====================================================================================
    # Queue / Downloading
    def _build_queue(self, p):
        top = ctk.CTkFrame(p, fg_color="transparent")
        top.pack(fill="x")
        self.q_title = ctk.CTkLabel(top, text=T("Queue"), anchor="w", text_color=C_TEXT,
                                    font=ctk.CTkFont(size=24, weight="bold"))
        self.q_title.pack(side="left")
        self.q_pill = ctk.CTkLabel(top, text="", fg_color=C_ACCENT_DIM, text_color=C_ACCENT, corner_radius=13,
                                   height=26, padx=12, font=ctk.CTkFont(size=12, weight="bold"))
        self.list_heading = self.q_pill

        # now card
        nc = ctk.CTkFrame(p, fg_color=C_SURFACE, corner_radius=18, border_width=1, border_color=C_ACCENT_DIM)
        self.now_card = nc
        self.prog_frame = nc
        inner = ctk.CTkFrame(nc, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=16)
        self.now_cover_box = ctk.CTkFrame(inner, fg_color="transparent", width=76, height=76)
        self.now_cover_box.pack(side="left")
        mid = ctk.CTkFrame(inner, fg_color="transparent")
        mid.pack(side="left", fill="both", expand=True, padx=(16, 12))
        self.now_kicker = ctk.CTkLabel(mid, text=T("NOW"), text_color=C_ACCENT, anchor="w",
                                       font=ctk.CTkFont(size=12, weight="bold"))
        self.now_kicker.pack(fill="x")
        self.prog_song = ctk.CTkLabel(mid, text="", text_color=C_TEXT, anchor="w",
                                      font=ctk.CTkFont(size=18, weight="bold"))
        self.prog_song.pack(fill="x")
        self.prog_step = ctk.CTkLabel(mid, text="", text_color=C_MUTED, anchor="w", font=ctk.CTkFont(size=12))
        self.prog_step.pack(fill="x")
        bar_row = ctk.CTkFrame(mid, fg_color="transparent")
        bar_row.pack(fill="x", pady=(8, 0))
        self.progress = ctk.CTkProgressBar(bar_row, height=8, progress_color=C_ACCENT, fg_color=C_SURFACE3)
        self.progress.pack(side="left", fill="x", expand=True)
        self.progress.set(0)
        self.prog_pct = ctk.CTkLabel(bar_row, text="0%", text_color=C_ACCENT, width=44,
                                     font=ctk.CTkFont(size=12, weight="bold"))
        self.prog_pct.pack(side="left", padx=(8, 0))
        btns = ctk.CTkFrame(inner, fg_color="transparent")
        btns.pack(side="right")
        self.pause_btn = pill_btn(btns, T("Pause"), self.toggle_pause, "ghost", icon_kind="pause", width=110)
        self.pause_btn.pack(pady=(0, 8))
        self.stop_btn = pill_btn(btns, T("Stop"), self.stop, "danger", icon_kind="stop", width=110)
        self.stop_btn.pack()

        # counters
        self.cnt_row = ctk.CTkFrame(p, fg_color="transparent")
        self.cnt_row.pack(fill="x", pady=(14, 0))
        self.cnt_labels = {}
        for c, (key, label, col) in enumerate((("ok", T("Saved"), C_ACCENT), ("skip", T("Skipped"), C_TEXT),
                                               ("fail", T("Failed"), C_ERR))):
            self.cnt_row.grid_columnconfigure(c, weight=1, uniform="cnt")
            box = ctk.CTkFrame(self.cnt_row, fg_color=C_SURFACE, corner_radius=14, border_width=1,
                               border_color=C_BORDER)
            box.grid(row=0, column=c, sticky="ew", padx=(0 if c == 0 else 6, 0 if c == 2 else 6))
            num = ctk.CTkLabel(box, text="0", text_color=col, font=ctk.CTkFont(size=24, weight="bold"))
            num.pack(pady=(10, 0))
            ctk.CTkLabel(box, text=label, text_color=C_MUTED, font=ctk.CTkFont(size=12)).pack(pady=(0, 10))
            self.cnt_labels[key] = num

        # waiting lists
        self.queue_card = ctk.CTkFrame(p, fg_color=C_SURFACE, corner_radius=16, border_width=1, border_color=C_BORDER)
        qh = ctk.CTkFrame(self.queue_card, fg_color="transparent")
        qh.pack(fill="x", padx=14, pady=(12, 4))
        self.queue_title = ctk.CTkLabel(qh, text="", text_color=C_MUTED, anchor="w",
                                        font=ctk.CTkFont(size=12, weight="bold"))
        self.queue_title.pack(side="left")
        self.clear_btn = pill_btn(qh, T("Clear queue"), self.clear_queue, "danger", height=26)
        self.clear_btn.pack(side="right")
        self.queue_rows = ctk.CTkFrame(self.queue_card, fg_color="transparent")
        self.queue_rows.pack(fill="x", padx=14, pady=(0, 10))

        # done list + details
        self.done_head = ctk.CTkFrame(p, fg_color="transparent")
        self.done_head.pack(fill="x", pady=(16, 8))
        ctk.CTkLabel(self.done_head, text=T("Done").upper(), text_color=C_MUTED, anchor="w",
                     font=ctk.CTkFont(size=12, weight="bold")).pack(side="left")
        self.details_btn = pill_btn(self.done_head, T("Details"), self._toggle_details, "link", height=26)
        if not self.simple:
            self.details_btn.pack(side="right")
        pill_btn(self.done_head, T("Copy log"), self.copy_log, "link", height=26).pack(side="right")
        pill_btn(self.done_head, T("Open folder"), self.open_folder, "link", height=26).pack(side="right")
        self.done_frame = ctk.CTkScrollableFrame(p, fg_color=C_SURFACE, corner_radius=16, border_width=1,
                                                 border_color=C_BORDER)
        self.done_frame.pack(fill="both", expand=True)
        self.details_box = ctk.CTkTextbox(p, fg_color=C_SURFACE, corner_radius=16, state="disabled",
                                          font=ctk.CTkFont(family="Consolas", size=11), wrap="word")
        self.songs_view = self.done_frame
        self._done_rows: list = []
        self._done_empty()
        foot = ctk.CTkFrame(p, fg_color="transparent")
        foot.pack(fill="x", pady=(12, 0))
        self.retry_btn = pill_btn(foot, T("Retry failed"), self.retry_failed, "primary", icon_kind="sync")
        self.export_btn = pill_btn(foot, T("Save failed list (.txt)"), self.export_failed, "ghost")
        self.q_start_btn = pill_btn(foot, T("Start the queue"), self.start, "primary", icon_kind="download")
        self.q_foot = foot

    def _done_empty(self):
        if self._done_rows:
            return
        for w in self.done_frame.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.done_frame, text=T("Finished songs appear here, with where each one came from."),
                     text_color=C_MUTED).pack(pady=30)

    def _refresh_queue_ui(self):
        if not hasattr(self, "queue_rows"):
            return
        n = len(self.queue)
        for w in self.queue_rows.winfo_children():
            w.destroy()
        waiting = [j for j in self.queue if not j.get("_running")]
        if waiting:
            self.queue_title.configure(text=(T("Waiting") + f" · {len(waiting)}").upper())
            for j in waiting:
                row = ctk.CTkFrame(self.queue_rows, fg_color="transparent")
                row.pack(fill="x", pady=3)
                kind = "link" if j.get("mode") in ("spotify", "apple", "soundcloud") else "note"
                ctk.CTkLabel(row, text="", image=icon(kind, 16, C_MUTED)).pack(side="left", padx=(0, 10))
                cnt = (T("1 song") if j.get("count") == 1 else T("{n} songs", n=j["count"])) if j.get("count") else ""
                sub = j.get("subfolder")
                dest = os.path.join(j.get("out_dir", ""), sub) if isinstance(sub, str) and sub else j.get("out_dir", "")
                if sub is True:
                    dest = os.path.join(j.get("out_dir", ""), T("(playlist name)"))
                box = ctk.CTkFrame(row, fg_color="transparent")
                box.pack(side="left", fill="x", expand=True)
                ctk.CTkLabel(box, text=j.get("name", "List") + (f"  ·  {cnt}" if cnt else ""), anchor="w",
                             text_color=C_TEXT, font=ctk.CTkFont(size=13, weight="bold")).pack(fill="x")
                ctk.CTkLabel(box, text=dest.replace("\\", "/"), anchor="w", text_color=C_MUTED,
                             font=ctk.CTkFont(size=11)).pack(fill="x")
                ctk.CTkButton(row, text="", image=icon("x", 12, C_MUTED), width=26, height=26, corner_radius=13,
                              fg_color="transparent", hover_color=C_SURFACE2,
                              command=lambda jj=j: self._queue_remove(jj)).pack(side="right")
            if not self.queue_card.winfo_ismapped():
                self.queue_card.pack(fill="x", pady=(14, 0), after=self.cnt_row)
        else:
            self.queue_card.pack_forget()
        self.clear_btn.configure(state="disabled" if self.running else "normal")
        try:
            self.nav["queue"].configure(text="  " + T("Queue") + (f"   {n}" if n else ""))
        except Exception:
            pass
        if not self.running and n:
            if not self.q_start_btn.winfo_ismapped():
                self.q_start_btn.pack(side="right")
        else:
            self.q_start_btn.pack_forget()
        self._refresh_list()

    # =====================================================================================
    # Saved: recent songs, saved playlists (Sync), failed songs
    def _build_saved(self, p):
        top = ctk.CTkFrame(p, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text=T("Saved"), anchor="w", text_color=C_TEXT, font=ctk.CTkFont(size=24, weight="bold")).pack(side="left")
        self.sv_pill = ctk.CTkLabel(top, text="", fg_color=C_ACCENT_DIM, text_color=C_ACCENT, corner_radius=13,
                                    height=26, padx=12, font=ctk.CTkFont(size=12, weight="bold"))
        self.sv_pill.pack(side="right")
        self.sv_tabs = {T("Recent"): "recent", T("Playlists"): "playlists", T("Failed"): "failed"}
        self.sv_tab = ctk.StringVar(value=T("Recent"))
        ctk.CTkSegmentedButton(p, values=list(self.sv_tabs), variable=self.sv_tab, command=lambda _v: self._refresh_saved(),
                               selected_color=C_SEG, selected_hover_color=C_SEG_H, text_color=C_TEXT, unselected_color=C_SURFACE2,
                               unselected_hover_color=C_SURFACE3, font=ctk.CTkFont(size=13, weight="bold"), height=34,
                               corner_radius=17).pack(anchor="w", pady=(14, 8))
        self.sv_note = ctk.CTkLabel(p, text="", text_color=C_MUTED, anchor="w", wraplength=700, justify="left")
        self.sv_note.pack(fill="x", pady=(0, 8))
        self.sv_list = ctk.CTkScrollableFrame(p, fg_color=C_SURFACE, corner_radius=16, border_width=1,
                                              border_color=C_BORDER)
        self.sv_list.pack(fill="both", expand=True)
        self.sv_foot = ctk.CTkFrame(p, fg_color="transparent")
        self.sv_foot.pack(fill="x", pady=(12, 0))

    def _refresh_saved(self):
        if not hasattr(self, "sv_list"):
            return
        hist = [h for h in (load_config().get("history") or []) if isinstance(h, dict)]
        self.sv_pill.configure(text=T("1 song") if len(hist) == 1 else T("{n} songs", n=len(hist)))
        tab = self.sv_tabs.get(self.sv_tab.get(), "recent")
        for w in list(self.sv_list.winfo_children()) + list(self.sv_foot.winfo_children()):
            w.destroy()
        if tab == "recent":
            self.sv_note.configure(text=T("Songs downloaded with SEVBY, newest first."))
            if not hist:
                ctk.CTkLabel(self.sv_list, text=T("Nothing yet. Your downloads will be listed here."),
                             text_color=C_MUTED).pack(pady=30)
            for h in hist[:200]:
                self._history_row(h)
        elif tab == "playlists":
            self.sv_note.configure(text=T("Playlist links you added. Sync downloads only the songs added since "
                                          "last time; songs you already have are skipped."))
            pls = saved_playlists()
            if not pls:
                ctk.CTkLabel(self.sv_list, text=T("Add a Spotify, Apple Music or SoundCloud link on Home and it appears here."),
                             text_color=C_MUTED).pack(pady=30)
            for pl in pls:
                self._playlist_row(pl)
            if pls:
                pill_btn(self.sv_foot, T("Sync all"), lambda: self.sync_playlists(pls), "primary",
                         icon_kind="sync").pack(side="right")
        else:
            n = len(self.failed_items)
            self.sv_note.configure(text=T("Songs that couldn't be found. Paste a link for one, search for it, or "
                                          "save the list to try again later."))
            if not n:
                ctk.CTkLabel(self.sv_list, text=T("No failed songs."), text_color=C_MUTED).pack(pady=30)
            for song, folder, job in self.failed_items:
                self._failed_row(self.sv_list, song, folder)
            if n:
                pill_btn(self.sv_foot, T("Retry all ({n})", n=n), self.retry_failed, "primary",
                         icon_kind="sync").pack(side="right")
                pill_btn(self.sv_foot, T("Save failed list (.txt)"), self.export_failed, "ghost").pack(
                    side="right", padx=8)

    def _history_row(self, h: dict):
        row = ctk.CTkFrame(self.sv_list, fg_color="transparent", height=56)
        row.pack(fill="x", padx=6)
        row.pack_propagate(False)
        artist, title = _split_query(h.get("song", ""))
        Cover(row, 40, title or h.get("song", ""), h.get("cover", ""), self.covers).pack(side="left", padx=(8, 12))
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(box, text=title or h.get("song", ""), anchor="w", text_color=C_TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
        ctk.CTkLabel(box, text=" · ".join(x for x in (artist, h.get("when", "")) if x), anchor="w",
                     text_color=C_MUTED, font=ctk.CTkFont(size=12)).pack(fill="x")
        path = h.get("path", "")
        ok = bool(path) and os.path.isfile(path)
        if not path:
            ok = None
        if ok:
            ctk.CTkButton(row, text="", image=icon("folder", 14, C_MUTED), width=30, height=30, corner_radius=15,
                          fg_color="transparent", hover_color=C_SURFACE2,
                          command=lambda: self._reveal(path)).pack(side="right", padx=(4, 8))
            ctk.CTkButton(row, text="", image=icon("play", 14, C_MUTED), width=30, height=30, corner_radius=15,
                          fg_color="transparent", hover_color=C_SURFACE2,
                          command=lambda: self._open_path(path)).pack(side="right")
        if h.get("source") in C_BADGE:
            badge(row, h["source"]).pack(side="right", padx=8)
        if ok is False:
            chip(row, T("Moved or deleted"), "muted").pack(side="right", padx=8)

    def _playlist_row(self, pl: dict):
        row = ctk.CTkFrame(self.sv_list, fg_color="transparent", height=58)
        row.pack(fill="x", padx=6)
        row.pack_propagate(False)
        Cover(row, 40, pl.get("name", "P")).pack(side="left", padx=(8, 12))
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(box, text=pl.get("name", ""), anchor="w", text_color=C_TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
        kind = {"spotify": "Spotify", "soundcloud": "SoundCloud"}.get(pl.get("kind"), "Apple Music")
        ctk.CTkLabel(box, text=f"{kind} · " + T("last synced {when}", when=pl.get("last_sync", "")), anchor="w",
                     text_color=C_MUTED, font=ctk.CTkFont(size=12)).pack(fill="x")
        ctk.CTkButton(row, text="", image=icon("x", 12, C_MUTED), width=26, height=26, corner_radius=13,
                      fg_color="transparent", hover_color=C_SURFACE2,
                      command=lambda: (forget_playlist(pl["url"]), self._refresh_saved())).pack(side="right", padx=(4, 8))
        pill_btn(row, T("Sync"), lambda: self.sync_playlists([pl]), "primary", icon_kind="sync", height=30).pack(side="right")

    def sync_playlists(self, pls: list[dict]):
        if self.running:
            self.toast_msg(T("Wait until the download finishes, or press Stop."))
            return
        if not self.folder:
            self.toast_msg(T("Choose a save folder first (Settings)."))
            return
        added = 0
        for pl in pls:
            if any(j.get("url") == pl["url"] for j in self.queue):
                continue
            if pl.get("kind") == "spotify":
                if not self._client_id():
                    self.spotify_setup()
                    return
                self.queue.append({"mode": "spotify", "out_dir": self.folder, "source": self.source.get(),
                                   **self._job_extras(), "url": pl["url"], "cid": self._client_id(),
                                   "secret": "", "songs": None, "name": pl.get("name") or "Spotify playlist",
                                   "count": 0, "subfolder": True})
            else:
                kind = "soundcloud" if pl.get("kind") == "soundcloud" else "apple"
                sub = sanitize_filename(pl.get("name") or "") or PLAYLIST_LABEL[kind]
                self.queue.append({"mode": kind, "out_dir": self.folder, "source": self.source.get(),
                                   **self._job_extras(), "url": pl["url"], "songs": None,
                                   "name": pl.get("name") or PLAYLIST_LABEL[kind], "count": 0, "subfolder": sub})
            remember_playlist(pl["url"], pl.get("kind", "apple"), pl.get("name", ""), pl.get("folder", ""))
            added += 1
        self._save_queue()
        self._refresh_queue_ui()
        if added:
            self.start()

    def _add_history(self, song: str, res: dict):
        try:
            cfg = load_config()
            hist = [h for h in (cfg.get("history") or []) if isinstance(h, dict)]
            info = SONG_META.get(song) or {}
            a, t = _split_query(song)
            it = _ITUNES_CACHE.get((_alnum(a), _alnum(t))) or {}
            hist.insert(0, {"song": song, "path": res.get("path", ""), "source": res.get("source") or "",
                            "cover": info.get("cover_url") or it.get("cover_url") or "",
                            "when": time.strftime("%Y-%m-%d %H:%M")})
            cfg["history"] = hist[:300]
            save_config(cfg)
        except Exception:
            pass

    # =====================================================================================
    # Settings
    def _build_settings(self, p):
        top = ctk.CTkFrame(p, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text=T("Settings"), anchor="w", text_color=C_TEXT,
                     font=ctk.CTkFont(size=24, weight="bold")).pack(side="left")
        modes = {T("Simple"): "simple", T("Normal"): "normal"}
        mv = ctk.StringVar(value=T("Simple") if self.simple else T("Normal"))
        seg = ctk.CTkSegmentedButton(top, values=list(modes), variable=mv,
                                     command=lambda v: self._set_ui_mode(modes[v]), selected_color=C_SEG,
                                     selected_hover_color=C_SEG_H, text_color=C_TEXT, unselected_color=C_SURFACE2,
                                     unselected_hover_color=C_SURFACE3, font=ctk.CTkFont(size=13, weight="bold"),
                                     height=32, corner_radius=16)
        seg.pack(side="right")
        Tooltip(seg, T("Simple shows only what you need. Normal adds the queue, folder layout, volume, the log and "
                       "advanced options."))
        body = ctk.CTkScrollableFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True, pady=(10, 0))
        cols = ctk.CTkFrame(body, fg_color="transparent")
        cols.pack(fill="both", expand=True)
        cols.grid_columnconfigure(0, weight=1, uniform="set")
        cols.grid_columnconfigure(1, weight=1, uniform="set")
        left = ctk.CTkFrame(cols, fg_color="transparent")
        left.grid(row=0, column=0, sticky="new", padx=(0, 10))
        right = ctk.CTkFrame(cols, fg_color="transparent")
        right.grid(row=0, column=1, sticky="new", padx=(10, 0))
        cfg = load_config()

        # language first: easy to find whatever language the app is in
        g = self._group(left, T("Language") + ("" if language() == "en" else "  ·  Language"))
        r = self._srow(g, native_name(language()), T("Change the language of SEVBY"), kind="globe")
        pill_btn(r, T("Change"), self.choose_language, "link", height=30).pack(side="right")
        lnk = self._srow(g, T("Suggest a better translation"), T("Opens a form on GitHub"))
        pill_btn(lnk, T("Open"), lambda: webbrowser.open(APP_REPO_URL + "/issues/new?title=Translation%20("
                                                          + urllib.parse.quote(native_name(language())) + ")"),
                 "link", height=30).pack(side="right")

        g = self._group(left, T("Downloads"))
        r = self._srow(g, T("Save folder"), self.folder or T("Not chosen yet"))
        self.folder_label = r._sub
        self.browse_btn = pill_btn(r, T("Change"), self.browse_folder, "link", height=30)
        self.browse_btn.pack(side="right")
        r = self._srow(g, T("Where to look"), T("SoundCloud is tried last, only when the others have nothing"))
        # radio buttons, not a segmented bar: long translations stay readable
        self.source_radios = []
        for val, lbl in self.SOURCE_CHOICES:
            rb = ctk.CTkRadioButton(g, text=T(lbl), variable=self.source, value=val,
                                    command=lambda v=val: self._set_source(v), fg_color=C_ACCENT,
                                    hover_color=C_ACCENT_H, text_color=C_TEXT)
            rb.pack(anchor="w", padx=18, pady=(0, 8))
            self.source_radios.append(rb)
        self._switch_row(g, T("Try SoundCloud last"), T("For songs that aren't on Bandcamp or YouTube"), "soundcloud",
                         True, after=self._update_folder_summary)
        self._switch_row(g, T("Playlist file for every list"), T("A .m3u8 file next to the songs, in list order"),
                         "m3u", True)
        self._switch_row(g, T("Lyrics in the files"), T("From LRCLIB, time-synced where available"), "lyrics", False)
        if not self.simple:
            r = self._srow(g, T("Folder layout"), T("Where finished songs go"))
            lay = {T("One folder"): "flat", T("Artist / Album"): "artist_album"}
            lv = ctk.StringVar(value=T("Artist / Album") if cfg.get("layout") == "artist_album" else T("One folder"))
            ctk.CTkSegmentedButton(g, values=list(lay), variable=lv, command=lambda v: self._set_cfg("layout", lay[v]),
                                   selected_color=C_SEG, selected_hover_color=C_SEG_H, text_color=C_TEXT,
                                   unselected_color=C_SURFACE2, unselected_hover_color=C_SURFACE3, height=30,
                                   corner_radius=15).pack(fill="x", padx=16, pady=(0, 10))
            self._switch_row(g, T("Even out the volume"), T("Makes quiet and loud songs about the same (MP3s are "
                                                            "re-encoded once)"), "even_volume", False)
        self._switch_row(g, T("Sound and message when a list is done"), "", "notify", True)
        self._settings_extra(left)

        g = self._group(left, T("Spotify playlists"))
        r = self._srow(g, T("Client ID"), T("Needed only for Spotify links"))
        pill_btn(r, T("Set up"), self.spotify_setup, "link", height=30).pack(side="right")
        self.client_id = ctk.CTkEntry(g, placeholder_text=T("Paste your Client ID here"), height=34, corner_radius=10)
        self.client_id.pack(fill="x", padx=16, pady=(0, 10))
        if cfg.get("client_id"):
            self.client_id.insert(0, cfg["client_id"])
        self.client_id.bind("<FocusOut>", lambda _e: self._set_cfg("client_id", self.client_id.get().strip()))
        self.client_id.bind("<KeyRelease>", lambda _e: self._set_cfg("client_id", self.client_id.get().strip()))
        self.client_secret = ctk.CTkEntry(g, placeholder_text=T("Client Secret (optional)"), show="•", height=34,
                                          corner_radius=10)
        saved_secret = secret_get("client_secret")
        if saved_secret:
            self.client_secret.insert(0, saved_secret)
        self.client_secret.bind("<FocusOut>", lambda _e: secret_set("client_secret", self.client_secret.get().strip()))
        if not self.simple:
            self.client_secret.pack(fill="x", padx=16, pady=(0, 10))
        r = self._srow(g, T("No Client ID?"), T("Turn a public playlist into a file with Chosic"), kind="chosic")
        pill_btn(r, T("Open"), self.open_chosic, "link", height=30).pack(side="right")

        g = self._group(right, T("Keep it working"))
        r = self._srow(g, T("App updates"), f"{VERSION}")
        self.app_sub = r._sub
        self.app_btn = pill_btn(r, T("Check"), self.check_app_update, "link", height=30)
        self.app_btn.pack(side="right")
        self._refresh_app_row()
        r = self._srow(g, T("Downloader (yt-dlp)"), ytdlp_version())
        self.yt_sub = r._sub
        self.yt_btn = pill_btn(r, T("Check"), self.check_ytdlp, "link", height=30)
        self.yt_btn.pack(side="right")
        self._refresh_yt_row()
        r = self._srow(g, T("Test sources"), T("Checks Bandcamp, YouTube, SoundCloud and Apple right now"))
        self.test_sub = r._sub
        self.test_btn = pill_btn(r, T("Test"), self.run_source_test, "link", height=30)
        self.test_btn.pack(side="right")

        g = self._group(right, T("Look"))
        r = self._srow(g, T("Theme"), "")
        th = {T("Light"): "light", T("Dark"): "dark", T("System"): "system"}
        cur = cfg.get("theme") if cfg.get("theme") in th.values() else "dark"
        tv = ctk.StringVar(value=next(k for k, v in th.items() if v == cur))
        ctk.CTkSegmentedButton(g, values=list(th), variable=tv, command=lambda v: self._set_theme(th[v]),
                               selected_color=C_SEG, selected_hover_color=C_SEG_H, text_color=C_TEXT, unselected_color=C_SURFACE2,
                               unselected_hover_color=C_SURFACE3, height=30, corner_radius=15).pack(
            fill="x", padx=16, pady=(0, 12))

        g = self._group(right, T("About"))
        ctk.CTkLabel(g, text=T("Turns a list of songs into tagged music files on your own computer. It looks on "
                               "Bandcamp first, then YouTube, then SoundCloud. Built on yt-dlp, FFmpeg and "
                               "customtkinter. Not affiliated with Bandcamp, YouTube, SoundCloud, Spotify or Apple. "
                               "Please support artists: if you like a song, buy it on Bandcamp. Only download music "
                               "you have the right to download."),
                     text_color=C_MUTED, anchor="w", justify="left", wraplength=400).pack(fill="x", padx=16, pady=(0, 8))
        row = ctk.CTkFrame(g, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(0, 12))
        pill_btn(row, T("Project page"), lambda: webbrowser.open(APP_REPO_URL), "ghost", height=30).pack(side="left")
        pill_btn(row, T("Copy diagnostics"), lambda: (self._copy_text(diagnostics_text()),
                                                      self.toast_msg(T("Copied"))), "ghost", height=30).pack(
            side="left", padx=8)

        if not self.simple:
            g = self._group(right, T("Advanced"))
            self._switch_row(g, T("Retry YouTube with Chrome's sign-in"), T("Only when YouTube asks to sign in. "
                                                                           "Uses your Google account."),
                             "use_browser_cookies", False)
            r = self._srow(g, T("Network test"), "")
            net_sub = r._sub

            def run_net(b):
                b.configure(state="disabled")
                net_sub.configure(text=T("Testing…"))

                def work():
                    text = network_test_text()
                    self.after(0, lambda: (net_sub.configure(text=text), b.configure(state="normal")))
                threading.Thread(target=work, daemon=True).start()
            nb = pill_btn(r, T("Test"), None, "link", height=30)
            nb.configure(command=lambda: run_net(nb))
            nb.pack(side="right")
            blocked = ctk.BooleanVar(value=DEBUG["bc_blocked"])
            ctk.CTkSwitch(g, text=T("Pretend Bandcamp is blocked (to test the fallback)"), variable=blocked,
                          progress_color=C_ACCENT,
                          command=lambda: DEBUG.__setitem__("bc_blocked", bool(blocked.get()))).pack(
                anchor="w", padx=16, pady=(0, 12))

    FREE_NOTICE = (
        "What this does\n"
        "SEVBY HQ looks for each song on Jamendo and the Internet Archive first. If it finds a matching copy "
        "that is labelled Creative Commons, it downloads that file (often FLAC) instead of using Bandcamp or "
        "YouTube. Album, year and cover art come from Apple's iTunes search when available.\n\n"
        "Please read before turning it on\n"
        "\u2022 Both sites let anyone upload music and choose its licence label, and nobody checks it. A song "
        "labelled \u201cCreative Commons\u201d may not really be free to download, and a file can be a mislabelled "
        "copy of a commercial song.\n"
        "\u2022 SEVBY HQ cannot verify this for you. It only matches the title, artist and length. The log shows "
        "where every file came from, with a link, so you can check it yourself.\n"
        "\u2022 You are responsible for keeping only music you have the right to download. If you are unsure, "
        "leave this off.\n"
        "\u2022 Jamendo needs your own free Client ID. By using it you agree to Jamendo's API terms (which include "
        "crediting Jamendo and the artists).\n"
        "\u2022 Most songs will not be found there at all. They fall back to Bandcamp or YouTube as usual."
    )

    def show_free_notice(self) -> bool:
        """Modal explanation shown when the free sources are switched on. True = the user accepts."""
        dlg = ctk.CTkToplevel(self)
        dlg.title("Free sources: what you are turning on")
        self._apply_icon(dlg)
        dlg.resizable(False, False)
        dlg.transient(self)
        w, h = 500, 560
        self.update_idletasks()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 2)
        dlg.geometry(f"{w}x{h}+{x}+{y}")
        result = {"ok": False}
        frame = ctk.CTkFrame(dlg, fg_color="transparent")
        frame.pack(fill="both", expand=True, padx=18, pady=14)
        ctk.CTkLabel(frame, text="Jamendo + Internet Archive", font=ctk.CTkFont(size=16, weight="bold")).pack(
            anchor="w", pady=(0, 8))
        ctk.CTkLabel(frame, text=self.FREE_NOTICE, justify="left", anchor="w", wraplength=450,
                     font=ctk.CTkFont(size=12)).pack(anchor="w", fill="x")
        row = ctk.CTkFrame(frame, fg_color="transparent")
        row.pack(pady=(16, 0))

        def accept():
            result["ok"] = True
            dlg.destroy()

        ctk.CTkButton(row, text="I understand, turn on", width=170, fg_color=C_ACCENT, hover_color=C_ACCENT_H,
                      text_color=C_ON_ACCENT, command=accept).pack(side="left", padx=(0, 8))
        ctk.CTkButton(row, text="Keep it off", width=110, fg_color=C_SURFACE, hover_color="#2a2a30",
                      text_color=C_TEXT, command=dlg.destroy).pack(side="left")
        self._grab(dlg)
        dlg.focus_set()
        self.wait_window(dlg)
        return result["ok"]

    def _job_extras(self) -> dict:
        cfg = load_config()
        q = cfg.get("quality") if cfg.get("quality") in self.QUALITIES else self.QUALITIES[0]
        return {"quality": q, "free_hq": bool(cfg.get("free_sources", False)), "jamendo_id": (cfg.get("jamendo_id") or "").strip()}

    QUALITIES = ("Best available (M4A)", "Standard (MP3)")

    def _settings_extra(self, column):
        """SEVBY HQ: audio quality and the optional free (Creative Commons) sources."""
        cfg = load_config()
        g = self._group(column, T("Audio quality"))
        cur = cfg.get("quality") if cfg.get("quality") in self.QUALITIES else self.QUALITIES[0]
        r = self._srow(g, T("Audio quality"), T("Best keeps YouTube's original audio (no re-encoding) as M4A; "
                                                "Standard converts everything to MP3 (plays on any device)"))
        self.quality = ctk.StringVar(value=cur)
        for q in self.QUALITIES:
            ctk.CTkRadioButton(g, text=T(q), variable=self.quality, value=q,
                               command=lambda: self._set_cfg("quality", self.quality.get()), fg_color=C_ACCENT,
                               hover_color=C_ACCENT_H, text_color=C_TEXT).pack(anchor="w", padx=18, pady=(0, 8))
        r = self._srow(g, T("Jamendo + Internet Archive first"),
                       T("Creative Commons copies, lossless (FLAC) when found. Off by default"))
        self.free_hq = ctk.BooleanVar(value=bool(cfg.get("free_sources", False)))

        def toggled():
            if self.free_hq.get():
                try:
                    ok = self.show_free_notice()
                except Exception:
                    ok = False
                if not ok:
                    self.free_hq.set(False)
            self._set_cfg("free_sources", bool(self.free_hq.get()))
        ctk.CTkSwitch(r, text="", variable=self.free_hq, command=toggled, progress_color=C_ACCENT, width=46).pack(side="right")
        if not self.simple:
            r = self._srow(g, T("Your own Jamendo Client ID (optional)"), T("From devportal.jamendo.com"))
            self.jamendo_id = ctk.CTkEntry(g, placeholder_text="Client ID", height=34, corner_radius=10)
            self.jamendo_id.pack(fill="x", padx=16, pady=(0, 12))
            if cfg.get("jamendo_id"):
                self.jamendo_id.insert(0, cfg["jamendo_id"])
            self.jamendo_id.bind("<FocusOut>", lambda _e: self._set_cfg("jamendo_id", self.jamendo_id.get().strip()))


    def _group(self, parent, title: str):
        ctk.CTkLabel(parent, text=title.upper(), text_color=C_MUTED, anchor="w",
                     font=ctk.CTkFont(size=12, weight="bold")).pack(fill="x", pady=(14, 8))
        g = ctk.CTkFrame(parent, fg_color=C_SURFACE, corner_radius=16, border_width=1, border_color=C_BORDER)
        g.pack(fill="x")
        return g

    def _srow(self, g, title: str, sub: str = "", kind: str | None = None):
        r = ctk.CTkFrame(g, fg_color="transparent")
        r.pack(fill="x", padx=16, pady=(10, 8))
        if kind:
            ctk.CTkLabel(r, text="", image=icon(kind, 18, C_MUTED)).pack(side="left", padx=(0, 10))
        box = ctk.CTkFrame(r, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(box, text=title, anchor="w", text_color=C_TEXT, font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
        r._sub = ctk.CTkLabel(box, text=sub, anchor="w", text_color=C_MUTED, font=ctk.CTkFont(size=12),
                              justify="left", wraplength=320)
        if sub is not None:
            r._sub.pack(fill="x")
        return r

    def _switch_row(self, g, title, sub, key, default, after=None):
        r = self._srow(g, title, sub)
        var = ctk.BooleanVar(value=bool(load_config().get(key, default)))

        def changed():
            self._set_cfg(key, bool(var.get()))
            if after:
                after()
        ctk.CTkSwitch(r, text="", variable=var, command=changed, progress_color=C_ACCENT, width=46).pack(side="right")
        return var

    def _set_cfg(self, key, value):
        try:
            with _CONFIG_LOCK:
                cfg = load_config()
                if cfg.get(key) != value:
                    cfg[key] = value
                    save_config(cfg)
        except Exception:
            pass

    def _set_source(self, value):
        self.source.set(value)
        self._save_prefs()
        self._update_folder_summary()

    def _set_ui_mode(self, mode):
        self._set_cfg("ui_mode", mode)
        self.simple = mode == "simple"
        if not self.running:
            self._build()

    def _set_theme(self, theme):
        self._set_cfg("theme", theme)
        ctk.set_appearance_mode(theme)
        _ICONS.clear()
        if not self.running:
            self._build()

    def choose_language(self, first_run: bool = False):
        dlg = self._dialog("Language · " + T("Language") if language() != "en" else "Language", 460, 600)
        cur = language()
        sel = ctk.StringVar(value=cur)
        lst = ctk.CTkScrollableFrame(dlg.body, fg_color=C_SURFACE, corner_radius=14)
        lst.pack(fill="both", expand=True)
        order = [l for l in LANGS if l[0] == cur] + [l for l in LANGS if l[0] != cur]
        for code, own, eng in order:
            row = ctk.CTkFrame(lst, fg_color="transparent")
            row.pack(fill="x", padx=6, pady=1)
            ctk.CTkRadioButton(row, text=own, variable=sel, value=code, fg_color=C_ACCENT, hover_color=C_ACCENT_H,
                               font=ctk.CTkFont(size=14)).pack(side="left", padx=8, pady=6)
            if own != eng:
                ctk.CTkLabel(row, text=eng, text_color=C_MUTED, font=ctk.CTkFont(size=12)).pack(side="right", padx=10)

        def ok():
            code = sel.get()
            dlg.destroy()
            self._set_cfg("language", code)
            if code != language():
                set_language(code)
                if self.running:
                    self.toast_msg(T("The new language shows after the download finishes."))
                    self._lang_pending = True
                else:
                    self._build()
        pill_btn(dlg.foot, "OK", ok, "primary", width=120).pack(side="right")
        if not first_run:
            pill_btn(dlg.foot, T("Cancel"), dlg.destroy, "ghost", width=100).pack(side="right", padx=8)

    # -- updates and tests ---------------------------------------------------------------------
    def _refresh_app_row(self):
        rel = self._app_release
        if not hasattr(self, "app_sub"):
            return
        if rel:
            self.app_sub.configure(text=T("{v} is available (you have {cur})", v=rel["version"], cur=VERSION),
                                   text_color=C_ACCENT)
            self.app_btn.configure(text=T("Update now"), command=self.open_app_update, state="normal")
        else:
            done = bool(load_config().get("app_check_time"))
            self.app_sub.configure(text=f"{VERSION} · " + (T("up to date ✓") if done else T("not checked yet")),
                                   text_color=C_MUTED)
            self.app_btn.configure(text=T("Check"), command=self.check_app_update, state="normal")

    def check_app_update(self):
        self.app_btn.configure(state="disabled", text=T("Checking…"))

        def work():
            checked, rel = app_latest_release()

            def done():
                if checked:
                    cfg = load_config()
                    cfg["app_latest"] = rel or {}
                    cfg["app_check_time"] = time.time()
                    save_config(cfg)
                    self._app_release = self._app_available(rel)
                    if self._app_release:
                        self._show_app_banner()
                    self._refresh_app_row()
                else:
                    self.app_sub.configure(text=T("Couldn't reach GitHub. Check your internet connection."),
                                           text_color=C_ERR)
                    self.app_btn.configure(state="normal", text=T("Check"))
            self.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _refresh_yt_row(self):
        if not hasattr(self, "yt_sub"):
            return
        cur, latest = ytdlp_version(), self._ytdlp_latest
        if latest and ver_tuple(latest) > ver_tuple(cur):
            self.yt_sub.configure(text=T("{v} is available (you have {cur})", v=latest, cur=cur), text_color=C_ACCENT)
            self.yt_btn.configure(text=T("Update now"), command=self.update_ytdlp, state="normal")
        else:
            self.yt_sub.configure(text=cur + (" · " + T("checked daily") if latest else ""), text_color=C_MUTED)
            self.yt_btn.configure(text=T("Check"), command=self.check_ytdlp, state="normal")

    def check_ytdlp(self):
        self.yt_btn.configure(state="disabled", text=T("Checking…"))

        def work():
            latest = ytdlp_latest_tag()

            def done():
                if latest:
                    self._ytdlp_latest = latest
                    cfg = load_config()
                    cfg["yt_latest"], cfg["yt_check_time"] = latest, time.time()
                    save_config(cfg)
                    self._refresh_yt_row()
                    if ver_tuple(latest) <= ver_tuple(ytdlp_version()):
                        self.yt_sub.configure(text=ytdlp_version() + " · " + T("up to date ✓"))
                else:
                    self.yt_sub.configure(text=T("Couldn't reach GitHub. Check your internet connection."),
                                          text_color=C_ERR)
                    self.yt_btn.configure(state="normal", text=T("Check"))
            self.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def update_ytdlp(self):
        latest = self._ytdlp_latest
        if not latest:
            return
        self.yt_btn.configure(state="disabled", text=T("Updating…"))
        self.yt_sub.configure(text=T("Downloading the newest yt-dlp…"), text_color=C_MUTED)

        def work():
            ok, msg = download_ytdlp_update(latest)

            def done():
                if ok:
                    self.yt_sub.configure(text=T("Updated to {v}. Restart SEVBY to use it.", v=latest), text_color=C_ACCENT)
                    self.yt_btn.configure(state="normal", text=T("Restart now"), command=self.restart_app)
                    for w in self.banner_box.winfo_children():
                        if getattr(w, "_kind", "") == "yt":
                            w.destroy()
                else:
                    self.yt_sub.configure(text=msg, text_color=C_ERR)
                    self.yt_btn.configure(state="normal", text=T("Update now"))
            self.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def run_source_test(self):
        self.test_btn.configure(state="disabled", text=T("Testing…"))
        self.test_sub.configure(text=T("Testing…"), text_color=C_MUTED)

        def work():
            res = test_sources()

            def done():
                lines = [("✓ " if ok else "✗ ") + name + (f" – {T(detail)}" if not ok else "")
                         for name, ok, detail in res]
                bad = any(not ok for _, ok, _ in res)
                self.test_sub.configure(text="\n".join(lines), text_color=C_ERR if bad else C_ACCENT)
                self.test_btn.configure(state="normal", text=T("Test"))
            self.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    # =====================================================================================
    # status line, banners
    def _init_status(self):
        self._set_status("Ready")
        threading.Thread(target=self._check_ytdlp_daily, daemon=True).start()
        threading.Thread(target=self._check_app_daily, daemon=True).start()

    def _set_status(self, text: str):
        self._status_text = text
        label = {"Ready": T("Ready"), "Working": T("Downloading"), "Paused": T("Paused"), "Stopped": T("Stopped")}.get(text, text)
        try:
            self.status_pill.configure(text="● " + label,
                                       fg_color=C_ACCENT_DIM if text in ("Ready", "Working") else C_SURFACE3,
                                       text_color=C_ACCENT if text in ("Ready", "Working") else C_MUTED)
        except Exception:
            pass

    def _check_ytdlp_daily(self):
        try:
            cfg = load_config()
            now = time.time()
            latest = cfg.get("yt_latest")
            if not latest or now - float(cfg.get("yt_check_time") or 0) > 86400:
                latest = ytdlp_latest_tag()
                if latest:
                    cfg = load_config()
                    cfg["yt_latest"], cfg["yt_check_time"] = latest, now
                    save_config(cfg)
            self._ytdlp_latest = latest
            self.after(0, self._refresh_yt_row)
            if latest and ver_tuple(latest) > ver_tuple(ytdlp_version()):
                self.after(0, lambda: self._show_banner(latest))
        except Exception:
            pass

    def _check_app_daily(self, force: bool = False):
        try:
            cfg = load_config()
            now = time.time()
            if force or now - float(cfg.get("app_check_time") or 0) > 86400:
                checked, rel = app_latest_release()
                if checked:
                    cfg = load_config()
                    cfg["app_latest"] = rel or {}
                    cfg["app_check_time"] = now
                    save_config(cfg)
            self._app_release = self._app_available(load_config().get("app_latest"))
            self.after(0, self._refresh_app_row)
            if self._app_release:
                self.after(0, self._show_app_banner)
        except Exception:
            pass

    @staticmethod
    def _app_available(rel):
        if isinstance(rel, dict) and rel.get("version") and app_ver_cmp(rel["version"], VERSION) > 0:
            return rel
        return None

    def _banner(self, kind: str, text: str, action: str, command):
        for w in self.banner_box.winfo_children():
            if getattr(w, "_kind", "") == kind:
                w.destroy()
        b = ctk.CTkFrame(self.banner_box, fg_color=C_ACCENT_DIM, corner_radius=14)
        b._kind = kind
        b.pack(fill="x", pady=(12, 0))
        ctk.CTkLabel(b, text="✦  " + text, text_color=C_ACCENT, anchor="w",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(side="left", padx=16, pady=10)
        pill_btn(b, T("Later"), b.destroy, "link", height=28, text_color=C_MUTED).pack(side="right", padx=(0, 8))
        pill_btn(b, action, command, "link", height=28).pack(side="right")

    def _show_app_banner(self):
        rel = self._app_release
        if rel:
            self._banner("app", T("{app} {v} is ready", app=APP_NAME, v=rel["version"]), T("See what's new"),
                         self.open_app_update)

    def _show_banner(self, latest: str):
        self._banner("yt", T("A newer downloader (yt-dlp {v}) is available", v=latest), T("Update now"),
                     lambda: (self.show_page("settings"), self.update_ytdlp()))

    def open_app_update(self):
        rel = self._app_release
        if not rel:
            return
        dlg = self._dialog(f"{APP_NAME} {rel['version']}", 560, 460)
        ctk.CTkLabel(dlg.body, text=T("You have {v}", v=VERSION), text_color=C_MUTED, anchor="w").pack(fill="x")
        notes = ctk.CTkTextbox(dlg.body, fg_color=C_SURFACE, corner_radius=12, wrap="word")
        notes.pack(fill="both", expand=True, pady=(8, 8))
        notes.insert("1.0", (rel.get("notes") or "").strip()[:6000] or T("See the release page for what's new."))
        notes.configure(state="disabled")
        ctk.CTkLabel(dlg.body, text=T("Your folder, settings and lists are kept."), text_color=C_MUTED, anchor="w").pack(fill="x")

        bar = ctk.CTkProgressBar(dlg.body, height=6, progress_color=C_ACCENT, fg_color=C_SURFACE3)
        msg = ctk.CTkLabel(dlg.body, text="", text_color=C_MUTED, anchor="w", wraplength=500, justify="left")
        msg.pack(fill="x")

        def browser():
            dlg.destroy()
            link = rel.get("page") or ""
            if not link.startswith(APP_REPO_URL + "/"):
                link = APP_REPO_URL + "/releases"
            webbrowser.open(link)

        def go():
            if self.running and not messagebox.askokcancel(
                    APP_NAME, T("Updating closes SEVBY, which stops the download in progress. Resume carries on "
                                "afterwards. Continue?")):
                return
            if not (can_self_update() and rel.get("sigs")):
                browser()
                return
            btn.configure(state="disabled", text=T("Downloading\u2026"))
            bar.set(0)
            bar.pack(fill="x", pady=(6, 0), before=msg)

            def work():
                ok, err = install_app_update(rel, lambda f: self.after(0, lambda: bar.set(f)))

                def done():
                    try:
                        if not dlg.winfo_exists():
                            if ok:
                                self.toast_msg(T("Installed. Restart SEVBY to use {v}.", v=rel["version"]), T("Restart now"),
                                               self.restart_app, ms=15000)
                            return
                    except Exception:
                        return
                    if ok:
                        msg.configure(text=T("Installed. Restart SEVBY to use {v}.", v=rel["version"]),
                                      text_color=C_ACCENT)
                        btn.configure(state="normal", text=T("Restart now"), command=self.restart_app)
                    else:
                        msg.configure(text=T(err) + "  " + T("You can also download it from the website."),
                                      text_color=C_ERR)
                        btn.configure(state="normal", text=T("Open the website"), command=browser)
                self.after(0, done)
            threading.Thread(target=work, daemon=True).start()
        btn = pill_btn(dlg.foot, T("Update now") if can_self_update() and rel.get("sigs") else T("Download update"),
                       go, "primary")
        btn.pack(side="right")
        pill_btn(dlg.foot, T("Later"), dlg.destroy, "ghost").pack(side="right", padx=8)

    def show_about(self):
        self.show_page("settings")

    def _apply_icon(self, win):
        """Replace CustomTkinter's default blue icon with ours (window + taskbar)."""
        if os.name != "nt":
            png = resource_path("sevby_logo_512.png")
            if os.path.isfile(png):
                try:
                    self._icon_img = tk.PhotoImage(file=png)
                    win.iconphoto(True, self._icon_img)
                except Exception:
                    pass
            return
        if not os.path.isfile(ICON_PATH):
            return

        def _set():
            try:
                win.iconbitmap(ICON_PATH)
            except Exception:
                pass

        _set()
        # CustomTkinter installs its own blue icon ~200 ms after the window opens; override it.
        win.after(300, _set)
        # Then hand Windows the exact icon sizes it wants (taskbar / title bar), so nothing is scaled and blurry.
        for ms in (450, 1200):
            win.after(ms, lambda: self._win_exact_icons(win))

    def _win_exact_icons(self, win):
        try:
            import ctypes

            u = ctypes.windll.user32
            u.LoadImageW.restype = ctypes.c_void_p
            u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_uint]
            u.SendMessageW.restype = ctypes.c_void_p
            u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
            hwnd = int(win.wm_frame(), 16) or win.winfo_id()
            try:
                u.GetDpiForWindow.restype = ctypes.c_uint
                u.GetDpiForWindow.argtypes = [ctypes.c_void_p]
                dpi = int(u.GetDpiForWindow(hwnd)) or 96
            except Exception:
                dpi = 96
            scale = dpi / 96.0
            frames = (16, 20, 24, 32, 40, 48, 64)  # sizes stored in sevbyicon.ico

            def nearest(v):
                return min(frames, key=lambda f: abs(f - v))

            small = nearest(16 * scale)
            big = nearest(24 * scale)  # the taskbar button icon
            keep = getattr(self, "_hicons", None)
            if keep is None:
                keep = self._hicons = []
            for kind, size in ((0, small), (1, big)):  # ICON_SMALL, ICON_BIG
                h = u.LoadImageW(None, ICON_PATH, 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
                if h:
                    keep.append(h)
                    u.SendMessageW(hwnd, 0x80, kind, h)  # WM_SETICON
        except Exception:
            pass

    def _center_window(self, width: int, height: int):
        """Place the main window in the centre of the screen."""
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def show_client_id_help(self):
        """Centered help dialog over the main window."""
        dlg = ctk.CTkToplevel(self)
        dlg.title("What is the Client ID?")
        self._apply_icon(dlg)
        dlg.resizable(False, False)
        dlg.transient(self)

        w, h = 470, 480
        self.update_idletasks()
        px = self.winfo_rootx()
        py = self.winfo_rooty()
        pw = self.winfo_width()
        ph = self.winfo_height()
        x = px + max(0, (pw - w) // 2)
        y = py + max(0, (ph - h) // 2)
        dlg.geometry(f"{w}x{h}+{x}+{y}")

        frame = ctk.CTkFrame(dlg, fg_color="transparent")
        frame.pack(fill="both", expand=True, padx=18, pady=14)

        ctk.CTkLabel(
            frame,
            text="What is the Client ID?",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(anchor="w", pady=(0, 8))

        help_text = (
            "It's a code from Spotify that lets SEVBY read your\n"
            "playlists (public AND private). It is NOT your password.\n"
            "NOTE: Spotify now requires a Premium account to create one\n"
            "(the Web API option stays greyed out on free accounts).\n"
            "No Premium? Skip this: use Chosic below and Song list mode.\n\n"
            "How to get it (about 2 minutes, one time only):\n\n"
            "1. Click \u201cOpen Spotify Dashboard\u201d in SEVBY\n"
            "   (or go to developer.spotify.com/dashboard)\n"
            "2. Log in with your normal Spotify account\n"
            "3. Click \u201cCreate app\u201d\n"
            "   \u2022 App name: anything (e.g. SEVBY)\n"
            "   \u2022 Redirect URI: type exactly  http://127.0.0.1:8888\n"
            "   \u2022 Tick Web API \u2192 agree to the terms \u2192 Save\n"
            "4. Open the app \u2192 Settings \u2192 copy the Client ID\n"
            "5. Come back and press Start \u2014 SEVBY pastes it from your\n"
            "   clipboard (or paste it into the Client ID box yourself).\n"
            "   No Secret needed.\n\n"
            "The first time you press Start, your browser opens so you\n"
            "can click \u201cAgree\u201d. After that SEVBY remembers you.\n"
            "Saved only on this PC.\n\n"
            "Prefer not to? Click \u201cOpen Chosic\u201d, export a .txt,\n"
            "and use Song list mode \u2014 no keys needed."
        )
        ctk.CTkLabel(
            frame,
            text=help_text,
            justify="left",
            anchor="w",
            wraplength=420,
            font=ctk.CTkFont(size=12),
        ).pack(anchor="w", fill="x")

        ctk.CTkButton(frame, text="OK", width=100, command=dlg.destroy).pack(
            pady=(14, 0)
        )
        self._grab(dlg)
        dlg.focus_set()

    def _grab(self, dlg, tries: int = 40):
        """Make a dialog modal. On Linux (X11) grab_set fails until the window is on screen, so retry a few
        times from the event loop. Never waits inside a nested loop (that froze the window when two dialogs
        opened quickly one after the other), and a failed grab never breaks the dialog."""
        try:
            if not dlg.winfo_exists():
                return
            if dlg.winfo_viewable():
                dlg.grab_set()
                return
        except Exception:
            pass
        if tries > 0:
            try:
                dlg.after(50, lambda: self._grab(dlg, tries - 1))
            except Exception:
                pass

    def _copy_text(self, text: str):
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
        except Exception:
            pass

    def restart_app(self):
        try:
            if getattr(sys, "frozen", False):
                subprocess.Popen([sys.executable])
            else:
                subprocess.Popen([sys.executable] + sys.argv)
        except Exception:
            return
        self._on_close()

    # =====================================================================================
    # prefs, keys, drag & drop
    def _save_prefs(self):
        try:
            cfg = load_config()
            cfg["source"] = self.source.get()
            if self.folder and os.path.isdir(self.folder):
                cfg["last_folder"] = self.folder
            save_config(cfg)
        except Exception:
            pass

    def _save_queue(self):
        try:
            cfg = load_config()
            cfg["queue"] = [{k: v for k, v in j.items() if not k.startswith("_") and k not in ("quiet", "secret")}
                            for j in self.queue]
            save_config(cfg)
        except Exception:
            pass

    def _on_close(self):
        self.preview.stop()
        self._save_prefs()
        self.destroy()

    def _set_inputs(self, enabled: bool):
        for w in (self.card_paste, self.card_link, self.card_file):
            w.set_enabled(enabled)
        st = "normal" if enabled else "disabled"
        for w in (self.clear_songs_btn, self.add_btn, self.edit_btn, getattr(self, "browse_btn", None)):
            try:
                w.configure(state=st)
            except Exception:
                pass

    def _bind_keys(self):
        def focus_is_text():
            try:
                w = self.focus_get()
            except Exception:
                return False
            return isinstance(w, (tk.Entry, tk.Text))

        def paste(_e=None):
            if focus_is_text() or self.running:
                return None
            try:
                clip = self.clipboard_get()
            except Exception:
                return "break"
            if link_kind(clip.strip()):
                self.open_link_dialog(clip.strip())
            else:
                n = self.add_lines(parse_song_lines(clip))
                self.show_page("home")
                self.toast_msg(T("{n} songs added", n=n) if n != 1 else T("1 song added"))
            return "break"
        self.bind_all("<Control-v>", paste, add="+")
        self.bind_all("<Command-v>", paste, add="+")
        self.bind_all("<Control-Return>", lambda _e: (None if self.running else self.start()), add="+")
        self.bind_all("<Escape>", lambda _e: (self.stop() if self.running else None), add="+")
        self.bind_all("<Control-f>", lambda _e: self.show_page("search"), add="+")

    def browse_folder(self):
        path = filedialog.askdirectory(initialdir=self.folder or None)
        if path:
            self.folder = path
            self._tree_index.clear()
            self._line_info.clear()
            try:
                self.folder_label.configure(text=path)
            except Exception:
                pass
            self._save_prefs()
            self._update_folder_summary()
            self._refresh_list()

    def open_chosic(self):
        webbrowser.open("https://www.chosic.com/spotify-playlist-exporter/")
        self.toast_msg(T("Chosic opened in your browser. Export the playlist, then use Import file here."), ms=8000)

    def open_apple_dialog(self):
        self.open_link_dialog()

    def load_txt(self):
        if self.running:
            return
        path = filedialog.askopenfilename(
            title=T("Import file"),
            filetypes=[(T("Song lists"), "*.txt *.csv *.tsv *.m3u *.m3u8"), (T("All files"), "*.*")])
        if path:
            self._load_song_file(path)

    def _load_song_file(self, path: str):
        try:
            path = path.strip().strip("{}")
            songs = load_songs_from_file(path)
            n = self.add_lines(songs, Path(path).stem)
            self.show_page("home")
            self.toast_msg(T("{n} songs added from {name}", n=n, name=Path(path).name))
            self.log(f"Loaded {len(songs)} songs from:\n  {path}")
        except Exception as e:
            messagebox.showerror(APP_NAME, T("Could not read the file:") + f"\n{e}")

    def _setup_drag_drop(self):
        if not _HAS_DND:
            return

        def on_drop(event):
            data = (event.data or "").strip()
            if data.startswith("{") and data.endswith("}"):
                data = data[1:-1]
            first = data.split("} {")[0].strip().strip("{}")
            if link_kind(first):
                self.open_link_dialog(first)
            elif os.path.isfile(first) and first.lower().endswith((".txt", ".csv", ".tsv", ".m3u", ".m3u8", ".text")):
                self._load_song_file(first)
            elif data and not os.path.exists(first):
                n = self.add_lines(parse_song_lines(data))
                self.toast_msg(T("{n} songs added", n=n))
        try:
            self.drop_target_register(DND_FILES, DND_TEXT)
            self.dnd_bind("<<Drop>>", on_drop)
        except Exception:
            pass

    def open_folder(self):
        d = self.folder
        if not d or not os.path.isdir(d):
            messagebox.showinfo(APP_NAME, T("Choose a save folder first (Settings)."))
            return
        self._open_path(d)

    def _open_path(self, p: str):
        try:
            if os.name == "nt":
                os.startfile(p)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "--", p])
            else:
                subprocess.Popen(["xdg-open", p])
        except Exception as e:
            messagebox.showinfo(APP_NAME, f"{e}\n\n{p}")

    def _reveal(self, p: str):
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", "--", p])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(p)])
        except Exception:
            pass

    def _beep(self):
        try:
            if os.name == "nt":
                import winsound
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            else:
                self.bell()
        except Exception:
            pass

    def open_spotify_dashboard(self):
        webbrowser.open("https://developer.spotify.com/dashboard")

    def _need_client_id(self):
        self.spotify_setup()

    def _checkpoint(self) -> bool:
        while PAUSE_EVENT.is_set() and not STOP_EVENT.is_set():
            time.sleep(0.2)
        return STOP_EVENT.is_set()

    def _info_box(self, title: str, msg: str):
        self.after(0, lambda: messagebox.showinfo(title, msg))

    def set_progress(self, fraction: float, label: str = ""):
        if label:
            self.after(0, lambda: self.prog_step.configure(text=label))

    # =====================================================================================
    # log + what the Queue page shows while running
    def _toggle_details(self):
        self.show_details = not self.show_details
        if self.show_details:
            self.done_frame.pack_forget()
            self.details_box.pack(fill="both", expand=True, after=self.done_head)
            self.details_btn.configure(text=T("Song list"))
        else:
            self.details_box.pack_forget()
            self.done_frame.pack(fill="both", expand=True, after=self.done_head)
            self.details_btn.configure(text=T("Details"))

    def _set_log_header(self, text: str):
        self._log_header = text

    def copy_log(self):
        try:
            details = self.details_box.get("1.0", "end").strip()
            lines = [f"{'OK' if r['status'] == 'ok' else 'SKIP' if r['status'] in ('skip', 'dup') else 'FAIL'}  "
                     f"{r['song']}  – {r.get('note') or ''}" for r in reversed(self._done_rows)]
            self._copy_text(f"{self._log_header}\n\n" + "\n".join(lines) + f"\n\n--- Details ---\n{details}\n")
            self.toast_msg(T("Copied"))
        except Exception:
            pass

    @staticmethod
    def _at_bottom(box) -> bool:
        try:
            return box.yview()[1] >= 0.995
        except Exception:
            return True

    def log(self, msg: str):
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except OSError:
            pass

        def _():
            try:
                box = self.details_box
                was = self._at_bottom(box)
                box.configure(state="normal")
                box.insert("end", msg + "\n")
                if int(box.index("end-1c").split(".")[0]) > 3000:
                    box.delete("1.0", "1000.0")
                if was:
                    box.see("end")
                box.configure(state="disabled")
            except Exception:
                pass
        self.after(0, _)

    def sv_clear(self):
        self._done_rows = []
        for w in self.done_frame.winfo_children():
            w.destroy()
        self._done_empty()
        for k in self.cnt_labels:
            self.cnt_labels[k].configure(text="0")

    def sv_heading(self, text: str):
        self._cur_list = text

    def sv_summary(self, text: str):
        self.after(0, lambda: self.prog_step.configure(text=text))

    def _now_cover(self, song: str):
        for w in self.now_cover_box.winfo_children():
            w.destroy()
        artist, title = _split_query(song)
        info = SONG_META.get(song) or {}
        url = info.get("cover_url") or (self._line_info.get(song) or {}).get("cover", "")
        Cover(self.now_cover_box, 76, title or song, url, self.covers).pack()

    def sv_now(self, i: int, n: int, song: str):
        def _():
            artist, title = _split_query(song)
            self._cur_song = song
            self.prog_song.configure(text=title or song)
            self.now_kicker.configure(text=(T("Now") + (f" · {artist}" if artist else "")).upper())
            self.prog_step.configure(text=T("Starting…"))
            self.prog_pct.configure(text=f"{int(100 * (i - 1) / max(1, n))}%")
            self.progress.set((i - 1) / max(1, n))
            extra = f" · {T('list {i} of {n}', i=self._list_i, n=self._list_n)}" if self._list_n > 1 else ""
            self.q_pill.configure(text=f"{i} / {n}{extra}")
            if not self.q_pill.winfo_ismapped():
                self.q_pill.pack(side="right")
            self._now_cover(song)
        self.after(0, _)

    def sv_step(self, text: str):
        self.after(0, lambda: self.prog_step.configure(text=T(text)))

    def sv_result(self, i: int, n: int, song: str, res: dict):
        res = dict(res)
        res["song"] = song

        def _():
            if not self._done_rows:
                for w in self.done_frame.winfo_children():
                    w.destroy()
            self._done_rows.append(res)
            self._done_row(res, first=True)
            if len(self._done_rows) > self.MAX_DONE:
                kids = self.done_frame.winfo_children()
                for w in kids[self.MAX_DONE * 2:]:
                    w.destroy()
            self.progress.set(i / max(1, n))
            self.prog_pct.configure(text=f"{int(100 * i / max(1, n))}%")
            for k in ("ok", "skip", "fail"):
                self.cnt_labels[k].configure(text=str(self._counts[k]))
            if res.get("status") == "ok":
                self._add_history(song, res)
        self.after(0, _)

    def _done_row(self, res: dict, first: bool = False):
        song = res["song"]
        artist, title = _split_query(song)
        row = ctk.CTkFrame(self.done_frame, fg_color="transparent", height=54)
        kids = self.done_frame.winfo_children()
        if first and len(kids) > 1:
            row.pack(fill="x", padx=6, before=kids[0])
            sep = ctk.CTkFrame(self.done_frame, fg_color=C_BORDER, height=1)
            sep.pack(fill="x", padx=14, after=row)
        else:
            row.pack(fill="x", padx=6)
        row.pack_propagate(False)
        info = SONG_META.get(song) or {}
        it = _ITUNES_CACHE.get((_alnum(artist), _alnum(title))) or {}
        Cover(row, 38, title or song, info.get("cover_url") or it.get("cover_url") or
              (self._line_info.get(song) or {}).get("cover", ""), self.covers).pack(side="left", padx=(8, 12))
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(box, text=title or song, anchor="w", text_color=C_TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
        note = res.get("note") or ""
        ctk.CTkLabel(box, text=" · ".join(x for x in (artist, note if res.get("status") != "ok" else
                                                           re.sub(r"^(Bandcamp|YouTube|SoundCloud)( · )?", "", note)) if x),
                     anchor="w", text_color=C_MUTED if res.get("status") != "fail" else C_ERR,
                     font=ctk.CTkFont(size=12)).pack(fill="x")
        st = res.get("status")
        if st == "ok":
            badge(row, res.get("source") or "YouTube").pack(side="right", padx=8)
        elif st in ("skip", "dup"):
            chip(row, T("Already had") if st == "skip" else T("Listed twice"), "muted").pack(side="right", padx=8)
        else:
            folder = res.get("folder") or self._last_out_dir()
            pill_btn(row, T("Search"), lambda: self.search_for(song), "link", height=28).pack(side="right", padx=(0, 8))
            pill_btn(row, T("Paste a link"), lambda: self.fix_with_link(song, folder), "link", height=28).pack(side="right")

    def _last_out_dir(self) -> str:
        for s, folder, _job in reversed(self._new_failed or self.failed_items):
            return folder
        return self.folder

    def _failed_row(self, parent, song: str, folder: str):
        artist, title = _split_query(song)
        row = ctk.CTkFrame(parent, fg_color="transparent", height=54)
        row.pack(fill="x", padx=6)
        row.pack_propagate(False)
        Cover(row, 38, title or song).pack(side="left", padx=(8, 12))
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(box, text=title or song, anchor="w", text_color=C_TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
        ctk.CTkLabel(box, text=artist, anchor="w", text_color=C_MUTED, font=ctk.CTkFont(size=12)).pack(fill="x")
        pill_btn(row, T("Search"), lambda: self.search_for(song), "link", height=28).pack(side="right", padx=(0, 8))
        pill_btn(row, T("Paste a link"), lambda: self.fix_with_link(song, folder), "link", height=28).pack(side="right")

    def fix_with_link(self, song: str, folder: str):
        """Download one failed song from a YouTube / Bandcamp / SoundCloud link the user picked."""
        if self.running or getattr(self, "_link_busy", False):
            self.toast_msg(T("Wait until the download finishes, or press Stop."))
            return
        dlg = self._dialog(T("Paste a link for this song"), 560, 300)
        ctk.CTkLabel(dlg.body, text=song, anchor="w", text_color=C_TEXT, font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x")
        ctk.CTkLabel(dlg.body, text=T("A YouTube, Bandcamp or SoundCloud link to exactly this song. It is saved "
                                      "with the same name and tags as a normal download."), text_color=C_MUTED,
                     anchor="w", justify="left", wraplength=510).pack(fill="x", pady=(4, 8))
        entry = ctk.CTkEntry(dlg.body, height=40, corner_radius=12, placeholder_text="https://www.youtube.com/watch?v=…")
        entry.pack(fill="x")
        try:
            clip = self.clipboard_get().strip()
            if link_source(clip):
                entry.insert(0, clip)
        except Exception:
            pass
        status = ctk.CTkLabel(dlg.body, text="", anchor="w", text_color=C_MUTED, wraplength=510, justify="left")
        status.pack(fill="x", pady=(6, 0))
        go = pill_btn(dlg.foot, T("Download"), None, "primary", icon_kind="download")
        go.pack(side="right")
        pill_btn(dlg.foot, T("Cancel"), dlg.destroy, "ghost").pack(side="right", padx=8)

        def click():
            url = entry.get().strip()
            if not link_source(url):
                status.configure(text=T("Only https links to YouTube, Bandcamp or SoundCloud."), text_color=C_ERR)
                return
            if self.running or getattr(self, "_link_busy", False):
                status.configure(text=T("Wait until the download finishes, or press Stop."), text_color=C_ERR)
                return
            self._link_busy = True
            go.configure(state="disabled", text=T("Downloading…"))
            status.configure(text=T("Downloading…"), text_color=C_MUTED)
            STOP_EVENT.clear()

            def work():
                try:
                    res = download_from_link(url, song, folder or self.folder, self.log)
                    if res.get("status") == "ok" and res.get("path"):
                        cfg = load_config()
                        extras = {"lyrics": bool(cfg.get("lyrics", False)), "even": bool(cfg.get("even_volume", False)),
                                  "layout": cfg.get("layout") or "flat"}
                        res["path"] = self._after_song(res["path"], song, res, folder or self.folder, extras, {})
                except Exception as e:
                    res = {"status": "fail", "note": str(e)}

                def done():
                    self._link_busy = False
                    if res.get("status") in ("ok", "skip"):
                        self.failed_items = [f for f in self.failed_items if f[0] != song]
                        if res.get("status") == "ok":
                            self._add_history(song, res)
                        try:
                            dlg.destroy()
                        except Exception:
                            pass
                        self.toast_msg(T("Saved: {song}", song=song))
                        self._refresh_saved()
                    else:
                        status.configure(text=res.get("note") or T("Download failed"), text_color=C_ERR)
                        go.configure(state="normal", text=T("Download"))
                self.after(0, done)
            threading.Thread(target=work, daemon=True).start()
        go.configure(command=click)
        entry.bind("<Return>", lambda _e: click())
        dlg.after(150, entry.focus_set)

    def export_failed(self):
        items = self.failed_items or self._new_failed
        if not items:
            self.toast_msg(T("No failed songs."))
            return
        path = filedialog.asksaveasfilename(title=T("Save failed list (.txt)"), defaultextension=".txt",
                                            initialfile="SEVBY failed songs.txt", filetypes=[("Text", "*.txt")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(failed_text(items))
            self.toast_msg(T("Saved {n} songs to {name}", n=len(items), name=os.path.basename(path)))
        except OSError as e:
            messagebox.showerror(APP_NAME, str(e))

    def sv_stopped(self, song: str):
        self.after(0, lambda: self.prog_step.configure(text=T("Stopped before it finished (not saved)")))

    def sv_pause_mark(self, on: bool):
        self.after(0, lambda: self.prog_step.configure(
            text=T("Paused · the finished songs are saved. Press Resume to carry on.") if on else T("Resuming…")))

    def sv_drop_now(self):
        pass

    # =====================================================================================
    # running
    def _job_from_screen(self, out_dir: str) -> dict | None:
        base = sanitize_filename(self._loaded_name).strip(". ") if self._loaded_name else ""
        return {"mode": "txt", "out_dir": out_dir, "source": self.source.get(), **self._job_extras(),
                "raw": "\n".join(self.items), "url": "", "cid": "",
                "secret": "", "songs": None, "name": base or T("Your list"), "count": len(self.items)}


    def start(self):
        if self.running:
            self.stop()
            return
        if getattr(self, "_link_busy", False):
            self.toast_msg(T("Wait until the download finishes, or press Stop."))
            return
        self.preview.stop()
        rj = getattr(self, "_resume_jobs", None)
        if rj and not self.queue:
            same = all(j["mode"] != "txt" or j.get("raw", "").strip() == "\n".join(self.items).strip() for j in rj)
            if same and all(os.path.isdir(j["out_dir"]) for j in rj):
                self._begin([dict(j) for j in rj])
                return
        self._resume_jobs = None
        if not self.folder or not os.path.isdir(self.folder):
            if not self.folder:
                messagebox.showinfo(APP_NAME, T("First choose where your music will be saved."))
                self.browse_folder()
                if not self.folder:
                    return
            else:
                messagebox.showerror(APP_NAME, T("The save folder no longer exists. Choose it again in Settings."))
                return
        if self.queue and self.items:
            self.add_to_queue()
        if self.queue:
            bad = [j for j in self.queue if not os.path.isdir(j["out_dir"])]
            if bad:
                messagebox.showerror(APP_NAME, T("A save folder in the queue no longer exists. Clear the queue or "
                                                 "choose the folder again."))
                return
            self._save_prefs()
            self._begin(list(self.queue))
            return
        if not self.items:
            messagebox.showinfo(APP_NAME, T("Add some songs first: paste a list, add a playlist link, import a "
                                            "file or search."))
            return
        job = self._job_from_screen(self.folder)
        self._save_prefs()
        self._begin([job])

    def _begin(self, jobs: list):
        if getattr(self, "_link_busy", False):     # a pasted-link download is running: never run both at once
            self.toast_msg(T("Wait until the download finishes, or press Stop."))
            return
        try:
            LOG_PATH.write_text("", encoding="utf-8")
        except OSError:
            pass
        self._job = jobs[0] if len(jobs) == 1 else None
        self._resume_jobs = None
        self._last_jobs = list(jobs)
        self.run_mode = jobs[0]["mode"]
        self.running = True
        self._list_n = len(jobs)
        self._list_i = 1
        self._counts = {"ok": 0, "skip": 0, "fail": 0}
        self._new_failed = []
        STOP_EVENT.clear()
        PAUSE_EVENT.clear()
        self.retry_btn.pack_forget()
        self.export_btn.pack_forget()
        self.sv_clear()
        self.details_box.configure(state="normal")
        self.details_box.delete("1.0", "end")
        self.details_box.configure(state="disabled")
        self._set_inputs(False)
        self.pause_btn.configure(state="normal", text=T("Pause"), image=icon("pause", 14, C_TEXT))
        self.stop_btn.configure(state="normal", text=T("Stop"))
        if not self.now_card.winfo_ismapped():
            self.now_card.pack(fill="x", pady=(16, 0), before=self.cnt_row)
        self.q_title.configure(text=T("Downloading"))
        self.prog_song.configure(text=T("Starting…"))
        self.prog_step.configure(text="")
        self.progress.set(0)
        self.prog_pct.configure(text="0%")
        self._set_status("Working")
        self._refresh_queue_ui()
        self.show_page("queue")
        threading.Thread(target=self._worker, args=(jobs,), daemon=True).start()

    def add_to_queue(self):
        """Keep what is in 'Your list' as one queued list (with its own folder) and start a new list."""
        if self.running:
            return
        if not self.folder or not os.path.isdir(self.folder):
            messagebox.showerror(APP_NAME, T("Choose a save folder first (Settings)."))
            return
        if not self.items:
            messagebox.showinfo(APP_NAME, T("Your list is empty"))
            return
        job = self._job_from_screen(self.folder)
        base = sanitize_filename(self._loaded_name).strip(". ") or f"{T('Song list')} {len(self.queue) + 1}"
        name, k = base, 2
        while any(j.get("subfolder") == name for j in self.queue):
            name, k = f"{base} ({k})", k + 1
        job.update(name=name, subfolder=name)
        self.queue.append(job)
        self._set_items([], "")
        self._refresh_queue_ui()
        self._save_queue()
        self.toast_msg(T("Added to the queue: {name}", name=name), T("View"), lambda: self.show_page("queue"))

    def clear_queue(self):
        if self.running:
            return
        self.queue.clear()
        self._refresh_queue_ui()
        self._save_queue()

    def _queue_remove(self, job: dict):
        if job.get("_running"):
            return
        self.queue = [j for j in self.queue if j is not job]
        self._refresh_queue_ui()
        self._save_queue()

    def _show_retry(self):
        n = len(self.failed_items)
        if n:
            self.retry_btn.configure(text=T("Retry failed ({n})", n=n))
            self.retry_btn.pack(side="left")
            self.export_btn.pack(side="left", padx=8)
        else:
            self.retry_btn.pack_forget()
            self.export_btn.pack_forget()

    def retry_failed(self):
        if not self.failed_items or self.running or getattr(self, "_link_busy", False):
            return
        groups: dict[str, list[str]] = {}
        base: dict[str, dict] = {}
        for song, folder, job in self.failed_items:
            groups.setdefault(folder, []).append(song)
            base.setdefault(folder, job)
        jobs = []
        for folder, songs in groups.items():
            if not os.path.isdir(folder):
                os.makedirs(folder, exist_ok=True)
            j = dict(base[folder])
            j.update(songs=songs, out_dir=folder, exact_dir=True, subfolder=None,
                     name=os.path.basename(folder) or folder, count=len(songs))
            jobs.append(j)
        self._begin(jobs)

    def _done_dialog(self, summary: str):
        if not load_config().get("notify", True):
            return
        self._beep()
        try:
            self.deiconify()
            self.lift()
        except Exception:
            pass
        if messagebox.askyesno(APP_NAME, summary + "\n\n" + T("Open the folder?")):
            self.open_folder()

    def stop(self):
        STOP_EVENT.set()
        PAUSE_EVENT.clear()
        self.preview.stop()
        try:
            self.start_btn.configure(state="disabled", text=T("Stopping…"))
            self.stop_btn.configure(state="disabled")
            self.pause_btn.configure(state="disabled")
        except Exception:
            pass
        self.log("Stopping… (cancelling the current download)")

    def toggle_pause(self):
        if PAUSE_EVENT.is_set():
            PAUSE_EVENT.clear()
            self.pause_btn.configure(text=T("Pause"), image=icon("pause", 14, C_TEXT))
            self._set_status("Working")
            self.log("Resumed.")
        else:
            PAUSE_EVENT.set()
            self.pause_btn.configure(text=T("Resume"), image=icon("play", 14, C_TEXT))
            self._set_status("Paused")
            self.prog_step.configure(text=T("Pausing after this song…"))
            self.log("Pausing after the current song finishes…")

    def _job_error(self, job: dict, msg: str):
        self.log(msg)
        first = msg.strip().splitlines()[0] if msg.strip() else "Couldn't start"
        self.after(0, lambda: self.toast_msg("✗ " + first, ms=9000))

    def _run_job(self, job: dict):
        out_dir = job["out_dir"]
        source = job["source"]
        cfg0 = load_config()
        opts = {"use_bc": source != "YouTube only", "use_yt": source != "Bandcamp only",
                "use_sc": source != "Bandcamp only" and bool(job.get("soundcloud", cfg0.get("soundcloud", True))),
                "free": bool(job.get("free_hq", False))}
        extras = {"lyrics": bool(cfg0.get("lyrics", False)), "even": bool(cfg0.get("even_volume", False)),
                  "layout": cfg0.get("layout") if cfg0.get("layout") in ("flat", "artist_album") else "flat",
                  "m3u": bool(cfg0.get("m3u", True))}
        list_paths: list[str] = []
        QUALITY["best"] = str(job.get("quality", "")).startswith("Best")
        QUALITY["free"] = opts["free"]
        QUALITY["jamendo_id"] = job.get("jamendo_id", "") or ""
        HQ_SONGS.clear()
        try:
            songs: list[str] = []
            if job.get("songs") is not None:
                songs = list(job["songs"])
                self.log(f"Retrying {len(songs)} song(s) that failed last time.")
            elif job["mode"] == "txt":
                songs = parse_song_lines(job["raw"])
                if not songs:
                    self._job_error(job, "No songs found. Paste a list or load a .txt file.")
                    return
                self.log(f"Using {len(songs)} songs from list/file.")
            elif job["mode"] in ("apple", "soundcloud"):
                where = "SoundCloud" if job["mode"] == "soundcloud" else "Apple Music"
                self.log(f"Reading the {where} playlist\u2026")
                try:
                    nm, songs = fetch_link_playlist(job["url"])
                except Exception as e:
                    self._job_error(job, f"{where}: {e}")
                    return
                if not songs:
                    self._job_error(job, f"No songs found on that {where} page.")
                    return
                job["count"] = len(songs)
                self.log(f"Found {len(songs)} songs on {where}: {nm}")
            else:
                url = job["url"]
                cid = job.get("cid") or self._client_id()
                secret = job.get("secret") or secret_get("client_secret")
                if not link_kind(url) == "spotify":
                    self._job_error(job, "Enter a valid Spotify playlist URL.")
                    return
                if not cid:
                    self._job_error(job, "Spotify links need a Client ID (Settings > Spotify playlists), or use Chosic.")
                    return
                cfg = load_config()
                cfg["client_id"] = cid
                save_config(cfg)
                if secret:
                    secret_set("client_secret", secret)
                self.log("Connecting to Spotify\u2026")
                token = get_spotify_access_token(cid, secret, self.log)
                if not token:
                    self._job_error(job, "Spotify login failed. Check the Client ID and that the Redirect URI in "
                                         "your Spotify app is exactly http://127.0.0.1:8888 - or export with Chosic "
                                         "and import the file.")
                    return
                if job.get("subfolder") is True:  # queued playlist: folder named after it
                    try:
                        nm = spotify_playlist_name(url, token)
                    except Exception:
                        nm = ""
                    job["subfolder"] = sanitize_filename(nm).strip(". ") or "Spotify playlist"
                    job["name"] = job["subfolder"]
                self.log("Fetching Spotify playlist\u2026")
                try:
                    songs = fetch_spotify_tracks(url, token)
                except Exception as e:
                    self._job_error(job, f"Spotify error: {e}")
                    return
                if not songs:
                    self._job_error(job, "No tracks returned (empty playlist?).")
                    return
                self.log(f"Found {len(songs)} tracks on Spotify.")

            sub = job.get("subfolder")
            if isinstance(sub, str) and sub and not job.get("exact_dir"):
                out_dir = os.path.join(out_dir, sub)
                os.makedirs(out_dir, exist_ok=True)
            self.log(f"Saving into: {out_dir}")

            self.log("YouTube audio: " + ("Best available (original M4A kept, no re-encoding)."
                                           if QUALITY["best"] else "Standard (converted to MP3)."))
            if not have_ytdlp():
                self.log("yt-dlp is not installed, so only free sources can be used.")
            else:
                age = ytdlp_age_days()
                if age is not None and age > 90:
                    self.log(f"Heads-up: this copy of yt-dlp is {age} days old. If YouTube downloads fail, "
                             "open About & updates and update it.")


            n = len(songs)
            name = job.get("name") or os.path.basename(out_dir) or "Songs"
            where = os.path.basename(out_dir) or out_dir
            self.sv_heading(f"\u25b8 {name} \u00b7 {n} songs \u2192 {where}")
            state: dict = {}
            c = {"ok": 0, "skip": 0, "fail": 0}
            stopped = False
            for i, song in enumerate(songs, 1):
                if PAUSE_EVENT.is_set() and not STOP_EVENT.is_set():
                    self.sv_pause_mark(True)
                    held = True
                else:
                    held = False
                if self._checkpoint():
                    if held:
                        self.sv_pause_mark(False)
                    stopped = True
                    break
                if held:
                    self.sv_pause_mark(False)
                self.sv_now(i, n, song)
                self.log("-" * 40)
                self.log(f"[{i}/{n}] {song}")
                try:
                    res = process_song(song, out_dir, opts, state, self.log, self.sv_step)
                except _Stopped:
                    res = {"status": "fail", "note": "stopped"}
                except Exception as e:
                    self.log(f"  Unexpected error: {e}")
                    res = {"status": "fail", "note": "unexpected error (see Details)"}
                if STOP_EVENT.is_set() and res.get("status") == "fail" and res.get("note") == "stopped":
                    self.sv_stopped(song)
                    stopped = True
                    break
                st = res.get("status")
                if st == "ok":
                    c["ok"] += 1
                elif st in ("skip", "dup"):
                    c["skip"] += 1
                else:
                    c["fail"] += 1
                    self._new_failed.append((song, out_dir, job))
                self._counts[{"ok": "ok", "skip": "skip", "dup": "skip"}.get(st, "fail")] += 1
                res["folder"] = out_dir
                if st == "ok" and res.get("path") and not STOP_EVENT.is_set():
                    res["path"] = self._after_song(res["path"], song, res, out_dir, extras, state)
                if st in ("ok", "skip") and res.get("path") and res["path"] not in list_paths:
                    list_paths.append(res["path"])
                self.sv_result(i, n, song, res)
                if res.get("note"):
                    self.log(f"  => {res['note']}")

            summary = f"{c['ok']} downloaded"
            if c["skip"]:
                summary += f" \u00b7 {c['skip']} already there"
            if c["fail"]:
                summary += f" \u00b7 {c['fail']} failed"
            self.log("=" * 40)
            self.log(f"{'Stopped' if stopped else 'Done'}. {summary}.")
            self.log(f"Folder: {out_dir}")
            if QUALITY["best"] and not stopped:
                write_hq_links(out_dir, self.log)
            if extras["m3u"] and list_paths and not stopped:
                m3u = write_m3u(out_dir, name, list_paths)
                if m3u:
                    self.log(f"Playlist file: {os.path.basename(m3u)}")
            if not stopped:
                job["_summary"] = summary
                self.sv_summary("Done \u00b7 " + summary.replace(" \u00b7 ", " \u00b7 "))
        except Exception as e:
            self.log(f"Unexpected error: {e}")


    def _after_song(self, path: str, song: str, res: dict, out_dir: str, extras: dict, state: dict) -> str:
        """Optional extras on a freshly downloaded song: lyrics, even volume, Artist / Album folders.
        Each one is best-effort: if it fails, the song stays exactly as downloaded."""
        try:
            if extras.get("even") and path.lower().endswith(".mp3"):
                self.sv_step("Evening out the volume\u2026")
                normalize_loudness(path, self.log)
            if extras.get("lyrics"):
                self.sv_step("Looking for lyrics\u2026")
                add_lyrics(path, song, self.log)
            if extras.get("layout") == "artist_album":
                new = move_into_layout(out_dir, path)
                if new != path:
                    state.setdefault("tree", {}).setdefault(out_dir, {})[os.path.basename(new).lower()] = new
                    path = new
        except Exception as e:
            self.log(f"  (extra step skipped: {e})")
        return path

    def _worker(self, jobs: list):
        """Run one job, or a whole queue - strictly one after the other."""
        lines = []
        stopped = False
        try:
            total = len(jobs)
            for k, job in enumerate(jobs, 1):
                if STOP_EVENT.is_set():
                    break
                self._list_i = k
                job["_running"] = True
                self.after(0, self._refresh_queue_ui)
                if total > 1:
                    self.log("=" * 40)
                    self.log(f"List {k}/{total}: {job.get('name', '')}")
                self._run_job(job)
                job["_running"] = False
                if "_summary" in job:
                    lines.append(f"{job.get('name', 'List')}: {job['_summary']}")
                    if job in self.queue:  # finished lists leave the queue
                        self.queue = [j for j in self.queue if j is not job]
                        self._save_queue()
            stopped = STOP_EVENT.is_set()
        except Exception as e:
            self.log(f"Unexpected error: {e}")
        finally:
            PAUSE_EVENT.clear()
            self.after(0, lambda: self._finish(stopped, lines))

    def _finish(self, stopped: bool, lines: list):
        self.running = False
        self.run_mode = None
        c = self._counts
        parts = [T("{n} downloaded", n=c["ok"])]
        if c["skip"]:
            parts.append(T("{n} already there", n=c["skip"]))
        if c["fail"]:
            parts.append(T("{n} failed", n=c["fail"]))
        summary = " \u00b7 ".join(parts)
        self._log_header = summary
        if stopped:
            self.prog_step.configure(text=T("Stopped") + " \u00b7 " + summary)
            self._set_status("Stopped")
            if not self.queue:
                self._resume_jobs = [{k: v for k, v in j.items() if not k.startswith("_")}
                                     for j in getattr(self, "_last_jobs", [])]
        else:
            self.prog_song.configure(text=T("Done"))
            self.now_kicker.configure(text=T("Finished").upper())
            for w in self.now_cover_box.winfo_children():
                w.destroy()
            ctk.CTkLabel(self.now_cover_box, text="", image=icon("check", 34, C_ON_ACCENT), width=76, height=76,
                         corner_radius=14, fg_color=C_ACCENT).pack()
            self.prog_step.configure(text=summary)
            self.progress.set(1.0)
            self.prog_pct.configure(text="100%")
            self._set_status("Ready")
            self.failed_items = list(self._new_failed)
        self.q_title.configure(text=T("Queue"))
        self.q_pill.pack_forget()
        self.pause_btn.configure(state="disabled", text=T("Pause"))
        self.stop_btn.configure(state="disabled")
        self._show_retry()
        self._set_inputs(True)
        self._refresh_queue_ui()
        self._refresh_list()
        if getattr(self, "_lang_pending", False):
            self._lang_pending = False
            self.after(200, self._build)
        if not stopped and (c["ok"] or c["skip"] or c["fail"]):
            body = T("Finished.") + "\n" + summary.replace(" \u00b7 ", "\n")
            if len(lines) > 1:
                body = T("Queue finished.") + "\n\n" + "\n".join(lines)
            self._done_dialog(body)


def _selftest_download(lines: list) -> bool:
    """Download one freely licensed song from Bandcamp only, exactly as the app does, and check the MP3 and its tags.
    Proves the packaged app (not just the source code) can really download. Tried 3 times: sites have hiccups."""
    import tempfile
    song = os.environ.get("SEVBY_SELFTEST_SONG") or "Chris Zabriskie - Cylinder Five"
    note = ""
    for attempt in (1, 2, 3):
        out = tempfile.mkdtemp(prefix="sevby-selftest-")
        try:
            said = []
            res = process_song(song, out, {"use_bc": True}, {}, lambda m: said.append(str(m)))
            path = res.get("path") or next((os.path.join(d, f) for d, _s, fs in os.walk(out) for f in fs
                                            if f.lower().endswith((".mp3", ".m4a", ".opus", ".flac"))), "")
            if res.get("status") == "ok" and path and os.path.isfile(path) and os.path.getsize(path) > 300_000:
                tags = ""
                try:
                    from mutagen.id3 import ID3
                    t = ID3(path)
                    tags = f"{t.get('TPE1')} - {t.get('TIT2')}, cover={any(k.startswith('APIC') for k in t.keys())}"
                except Exception as e:
                    tags = f"tags unreadable: {e}"
                lines.append(f"ok   real download from {res.get('source')}: {tags}, {os.path.getsize(path) // 1024} KB"
                             f" (try {attempt})")
                return True
            note = f"{res.get('status')}: {res.get('note')}\n       app log: " + "\n       app log: ".join(said[-25:])
        except Exception as e:
            import traceback
            note = f"crashed: {e}\n{traceback.format_exc()}"
        finally:
            shutil.rmtree(out, ignore_errors=True)
        if "client challenge" in note.lower():
            break   # Bandcamp's bot wall for this machine: retrying won't help
        if attempt < 3:
            time.sleep(30)
    if "client challenge" in note.lower():
        # Bandcamp blocks some data-centre machines (GitHub's Windows and Mac ones) with a browser check, even for
        # its app stream. Getting that check proves the browser-impersonation part works (v1.0.7 failed earlier
        # with "no impersonate target"). Prove the packaged download pipeline with a real SoundCloud download.
        lines.append("warn Bandcamp shows this machine its browser check (bot wall for data centres): "
                     "impersonation works, but no Bandcamp file here - trying SoundCloud instead")
        return _selftest_soundcloud(lines)
    lines.append(f"FAIL real download (Bandcamp only, {song}): {note}")
    return False


def _selftest_soundcloud(lines: list) -> bool:
    """Read a public SoundCloud playlist and download one song from it, checking the MP3."""
    import tempfile
    sets = ("https://soundcloud.com/agentrev/sets/synthwave", "https://soundcloud.com/anton-vreberg/sets/synthwave")
    note = "no playlist could be read"
    for url in sets:
        try:
            _name, songs = fetch_soundcloud_playlist(url)
        except Exception as e:
            note = f"{url}: {e}"
            continue
        for song in [x for x in songs if " - " in x][:4]:
            out = tempfile.mkdtemp(prefix="sevby-selftest-sc-")
            try:
                said = []
                if download_soundcloud_mp3(song, out, lambda m: said.append(str(m))):
                    path = next((os.path.join(d, f) for d, _s, fs in os.walk(out) for f in fs
                                 if f.lower().endswith((".mp3", ".m4a"))), "")
                    if path and os.path.getsize(path) > 300_000:
                        lines.append(f"ok   real download from SoundCloud: {song}, {os.path.getsize(path) // 1024} KB")
                        return True
                note = f"{song}: " + " | ".join(said[-6:])
            except Exception as e:
                note = f"{song}: crashed: {e}"
            finally:
                shutil.rmtree(out, ignore_errors=True)
    lines.append(f"FAIL real download (SoundCloud): {note}")
    return False


def _selftest() -> int:
    """Packaging check used by the build workflow: every bundled part loads and ffmpeg runs (no window)."""
    lines, ok = [], True
    for name in ("miniaudio", "mutagen.id3", "PIL.Image", "yt_dlp", "keyring", "sevby_lang"):
        try:
            __import__(name)
            lines.append(f"ok   {name}")
        except Exception as e:
            ok = False
            lines.append(f"FAIL {name}: {e}")
    try:   # app updates are signed: the check must work inside the packaged app (throwaway key)
        seed, sha = os.urandom(32).hex(), "0" * 64
        signed = json.dumps({"files": {"a.zip": {"signature": update_sign.sign(seed, "v1.0.0", "a.zip", sha)}}})
        update_sign.check(signed, "v1.0.0", "a.zip", sha, update_sign.public_from_seed(seed))
        lines.append("ok   update signature check")
    except Exception as e:
        ok = False
        lines.append(f"FAIL update signature check: {e}")
    try:   # Bandcamp needs yt-dlp's browser impersonation (curl_cffi)
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            imp = bool(ydl._get_available_impersonate_targets())
        lines.append(("ok   " if imp else "FAIL ") + "browser impersonation (curl_cffi)")
        ok = ok and imp
    except Exception as e:
        ok = False
        lines.append(f"FAIL browser impersonation: {e}")
    r = _run_ff(["-version"])
    good = r is not None and r.returncode == 0
    ok = ok and good
    lines.append(("ok   " if good else "FAIL ") + "ffmpeg")
    if os.environ.get("SEVBY_SELFTEST_DOWNLOAD") == "1":   # the build and the daily check: a real download
        ok = _selftest_download(lines) and ok
    out = os.environ.get("SEVBY_SELFTEST_OUT")
    text = "\n".join(lines) + "\n"
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    app = SevbyApp()
    app.mainloop()
