"""End-to-end download test against the real sites (run in GitHub Actions; needs internet).

usage: python tests/e2e_test.py <repo dir>

Hard checks (exit 1 on failure): a Bandcamp download with tags, reading a public SoundCloud playlist,
a SoundCloud download, and LRCLIB lyrics. YouTube is reported but only warns, because GitHub's machines are
often asked to "confirm you're not a bot" – that says nothing about the app on a home connection.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "."))
import sevby_app as sa  # noqa: E402

try:
    from mutagen.id3 import ID3
except Exception:  # pragma: no cover
    ID3 = None

RESULTS = []          # (name, ok, hard, note)
SC_SETS = [           # public synthwave playlists; one that reads is enough
    "https://soundcloud.com/agentrev/sets/synthwave",
    "https://m.soundcloud.com/deckarty/sets/synthwave",
    "https://soundcloud.com/anton-vreberg/sets/synthwave",
]


def record(name, ok, hard=True, note=""):
    RESULTS.append((name, bool(ok), hard, note))
    print(("ok   " if ok else ("FAIL " if hard else "WARN ")) + name + (f"  ({note})" if note else ""), flush=True)


def log(msg):
    print("     | " + str(msg), flush=True)


def mp3_in(folder):
    for root, _d, files in os.walk(folder):
        for f in files:
            if f.lower().endswith((".mp3", ".m4a")):
                return os.path.join(root, f)
    return ""


def tags_ok(path):
    if not path or os.path.getsize(path) < 300_000:
        return False, f"file missing or too small: {path}"
    if ID3 is None or not path.lower().endswith(".mp3"):
        return True, os.path.basename(path)
    t = ID3(path)
    title, artist = t.get("TIT2"), t.get("TPE1")
    if not title or not artist:
        return False, "title/artist tags missing"
    return True, f"{artist} - {title}, {os.path.getsize(path) // 1024} KB, cover={any(k.startswith('APIC') for k in t.keys())}"


def song(name, line, opts, hard):
    out = tempfile.mkdtemp(prefix="e2e-")
    try:
        res = sa.process_song(line, out, opts, {}, log)
    except Exception as e:
        record(name, False, hard, f"crashed: {e}")
        return
    if res.get("status") != "ok":
        record(name, False, hard, f"{res.get('status')}: {res.get('note')}")
        return
    ok, note = tags_ok(res.get("path") or mp3_in(out))
    record(name, ok, hard, f"source={res.get('source')}; {note}")


def main():
    print("yt-dlp", getattr(sa.yt_dlp, "version", None) and sa.yt_dlp.version.__version__, flush=True)

    # 1. Bandcamp only.
    song("Bandcamp download", "Perturbator - Future Club", {"use_bc": True}, hard=True)

    # 1b. Bandcamp's app API (the fallback when the page shows a browser check).
    try:
        bc = sa.search_bandcamp("Perturbator - Future Club")
        stream = sa.bandcamp_stream_url(bc.get("band_id"), bc.get("track_id"), bc.get("url"))
        try:
            d = json.loads(sa._bc_get(f"https://bandcamp.com/api/mobile/24/tralbum_details?band_id={bc.get('band_id')}"
                                      f"&tralbum_type=t&tralbum_id={bc.get('track_id')}"))
            log(f"app API tracks: {str(d.get('tracks'))[:300]}")
        except Exception as e:
            log(f"app API: {e}")
        record("Bandcamp app stream", bool(stream), note=f"ids={bc.get('band_id')}/{bc.get('track_id')} "
                                                         f"stream={'yes' if stream else 'no'}")
    except Exception as e:
        record("Bandcamp app stream", False, note=str(e))

    # 1c. Diagnostics: what Bandcamp answers to the app API and the track page, plain and as a browser.
    try:
        import urllib.request as ur
        bc = sa.search_bandcamp("Perturbator - Future Club")
        api = (f"https://bandcamp.com/api/mobile/24/tralbum_details?band_id={bc.get('band_id')}"
               f"&tralbum_type=t&tralbum_id={bc.get('track_id')}")
        for label, url in (("app API", api), ("track page", bc.get("url"))):
            try:
                with ur.urlopen(ur.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
                    body = r.read(400).decode("utf-8", "replace")
                    log(f"plain {label}: {r.status} {body[:200]!r}")
            except Exception as e:
                log(f"plain {label}: {e}")
            try:
                from curl_cffi import requests as cr
                r = cr.get(url, impersonate="chrome", timeout=20)
                log(f"browser-like {label}: {r.status_code} {r.text[:200]!r}")
            except Exception as e:
                log(f"browser-like {label}: {e}")
    except Exception as e:
        log(f"diagnostics failed: {e}")

    # 2. YouTube only (warn only, see above).
    song("YouTube download", "Kataklysm - The Black Sheep", {"use_yt": True}, hard=False)

    # 3. SoundCloud playlist link -> song lines.
    lines = []
    for url in SC_SETS:
        record(f"link_kind recognises {url}", sa.link_kind(url) == "soundcloud")
        try:
            name, lines = sa.fetch_soundcloud_playlist(url)
        except Exception as e:
            log(f"{url}: {e}")
            continue
        if len(lines) >= 3:
            record("SoundCloud playlist read", True, note=f"{name!r}: {len(lines)} songs, e.g. {lines[:3]}")
            break
    else:
        record("SoundCloud playlist read", False, note="none of the test playlists could be read")

    # 4. SoundCloud download of a song from that playlist (it is certainly on SoundCloud).
    sc_ok = False
    for line in [l for l in lines if " - " in l][:4]:
        out = tempfile.mkdtemp(prefix="e2e-sc-")
        try:
            if sa.download_soundcloud_mp3(line, out, log):
                ok, note = tags_ok(mp3_in(out))
                if ok:
                    record("SoundCloud download", True, note=f"{line}: {note}")
                    sc_ok = True
                    break
        except Exception as e:
            log(f"{line}: {e}")
    if not sc_ok:
        record("SoundCloud download", False, note="no song from the playlist downloaded")

    # 5. Lyrics.
    try:
        synced, plain = sa.fetch_lyrics("Kataklysm", "The Black Sheep")
        record("LRCLIB lyrics", bool(synced or plain), note=f"synced={bool(synced)} plain={bool(plain)}")
    except Exception as e:
        record("LRCLIB lyrics", False, note=str(e))

    # 6. Catalogue search + preview link (Search page).
    try:
        hits = sa.catalog_search("Perturbator Future Club")
        record("Catalogue search", bool(hits), note=f"{len(hits)} results")
    except Exception as e:
        record("Catalogue search", False, note=str(e))

    # 7. The other services the app talks to (daily health check).
    import urllib.request as ur

    def reachable(name, url, ok_text=None, hard=True):
        try:
            req = ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with ur.urlopen(req, timeout=20) as resp:
                body = resp.read(300_000).decode("utf-8", "replace")
                good = resp.status < 400 and (ok_text is None or ok_text in body)
                record(name, good, hard, note=f"HTTP {resp.status}")
        except Exception as e:
            code = getattr(e, "code", None)
            # Spotify answers 4xx to a bare request: it is up as long as it isn't a 5xx or a timeout.
            # GitHub limits how often its own shared machines may ask: that still means the service answered.
            limited = code in (403, 429) and "rate limit" in str(e).lower()
            record(name, bool(code and code < 500 and (ok_text is None or limited)), hard, note=str(e)[:120])

    try:
        nm, songs = sa.fetch_apple_playlist("https://music.apple.com/us/playlist/todays-hits/pl.f4d106fed2bd41149aaacabb233eb5eb")
        record("Apple Music playlist read", len(songs) >= 5, note=f"{nm!r}: {len(songs)} songs")
    except Exception as e:
        record("Apple Music playlist read", False, note=str(e)[:160])
    reachable("Spotify login site", "https://accounts.spotify.com/en/login")
    reachable("Spotify API", "https://api.spotify.com/v1/")
    reachable("Deezer previews", "https://api.deezer.com/search?q=perturbator", ok_text='"data"')
    reachable("GitHub releases (app updates)", "https://api.github.com/repos/" + sa.APP_REPO_URL.split("github.com/")[1]
              + "/releases?per_page=1", ok_text="tag_name")
    reachable("yt-dlp releases (engine updates)", "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest", ok_text="tag_name")
    if "HQ" in getattr(sa, "APP_NAME", ""):
        reachable("Jamendo (free sources, optional)", "https://api.jamendo.com/v3.0/", hard=False)
        reachable("Internet Archive (free sources, optional)", "https://archive.org/advancedsearch.php?q=test&fl[]=identifier&rows=1&output=json",
                  ok_text="response", hard=False)

    hard_fail = [r for r in RESULTS if r[2] and not r[1]]
    warns = [r for r in RESULTS if not r[2] and not r[1]]
    print(f"\n{len(RESULTS) - len(hard_fail) - len(warns)} passed, {len(warns)} warnings, {len(hard_fail)} failed")
    sys.exit(1 if hard_fail else 0)


if __name__ == "__main__":
    main()
