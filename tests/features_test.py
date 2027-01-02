"""1.1 feature checks (no network). usage: python3.12 features_test.py <repo dir>"""
import os, sys, json, tempfile, importlib, subprocess, shutil
from unittest.mock import MagicMock, patch
repo = os.path.abspath(sys.argv[1])
home = tempfile.mkdtemp(); os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
for n in ("customtkinter", "tkinter", "tkinter.filedialog", "tkinter.messagebox"):
    sys.modules[n] = MagicMock()
sys.modules["customtkinter"].CTk = type("CTk", (), {})
sys.modules.setdefault("tkinterdnd2", None)
sys.path.insert(0, repo)
sa = importlib.import_module("sevby_app")
fails = 0
def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name); fails += 0 if cond else 1

# links
check("link_kind spotify", sa.link_kind("https://open.spotify.com/playlist/37i9dQZF1DX4") == "spotify")
check("link_kind spotify intl", sa.link_kind("https://open.spotify.com/intl-de/album/abc123") == "spotify")
check("link_kind apple", sa.link_kind("https://music.apple.com/au/playlist/x/pl.u-123") == "apple")
check("link_kind soundcloud set", sa.link_kind("https://soundcloud.com/lustre/sets/blossom") == "soundcloud")
check("link_kind soundcloud private set", sa.link_kind("https://soundcloud.com/a-b/sets/my_list/s-AbC12") == "soundcloud")
check("link_kind soundcloud track is not a playlist", sa.link_kind("https://soundcloud.com/lustre/blossom") == "")
check("link_kind soundcloud lookalike host", sa.link_kind("https://soundcloud.com.evil.io/a/sets/b") == "")
check("soundcloud_line artist/track fields", sa.soundcloud_line({"artist": "Lustre", "track": "Blossom", "title": "x"}) == "Lustre - Blossom")
check("soundcloud_line titled upload", sa.soundcloud_line({"title": "Lustre - Blossom", "uploader": "label"}) == "Lustre - Blossom")
check("soundcloud_line uploader + title", sa.soundcloud_line({"title": "Blossom", "uploader": "Lustre"}) == "Lustre - Blossom")
check("soundcloud_line no doubled artist", sa.soundcloud_line({"artist": "Knightbots", "track": "Knightbots - The Hound", "title": "Knightbots - The Hound"}) == "Knightbots - The Hound")
check("soundcloud_line empty", sa.soundcloud_line({}) == "")
try:
    sa.fetch_soundcloud_playlist("https://soundcloud.com/lustre/blossom")
    check("fetch_soundcloud_playlist refuses a track link", False)
except ValueError:
    check("fetch_soundcloud_playlist refuses a track link", True)
check("link_kind song list is not a link", sa.link_kind("Kataklysm - Black Sheep\nhttps://open.spotify.com/playlist/x") == "")
check("link_source YouTube", sa.link_source("https://www.youtube.com/watch?v=abc") == "YouTube" and sa.link_source("https://youtu.be/abc") == "YouTube")
check("link_source Bandcamp", sa.link_source("https://artist.bandcamp.com/track/song") == "Bandcamp")
check("link_source SoundCloud", sa.link_source("https://soundcloud.com/a/b") == "SoundCloud")
for bad in ("http://youtube.com/watch?v=a", "https://evil.com/?youtube.com", "https://youtube.com.evil.com/x",
            "https://notbandcamp.com/x", "file:///etc/passwd", "https://soundcloud.com/a b", "-https://youtu.be/x"):
    check(f"link_source refuses {bad}", sa.link_source(bad) == "")
check("preview host check", sa._host_ok("https://audio-ssl.itunes.apple.com/x.m4a", sa._PREVIEW_HOSTS)
      and not sa._host_ok("http://audio-ssl.itunes.apple.com/x", sa._PREVIEW_HOSTS)
      and not sa._host_ok("https://mzstatic.com.evil.net/x", sa._PREVIEW_HOSTS))

# catalogue parsing
song = {"wrapperType": "track", "kind": "song", "trackName": "The Black Sheep (2015 Remaster)", "artistName": "Kataklysm",
        "collectionName": "Of Ghosts and Gods", "releaseDate": "2015-07-31T07:00:00Z", "trackTimeMillis": 274000,
        "trackNumber": 2, "trackCount": 10, "artworkUrl100": "https://is1-ssl.mzstatic.com/a/100x100bb.jpg",
        "previewUrl": "https://audio-ssl.itunes.apple.com/p.m4a", "collectionId": 5, "artistId": 7, "trackId": 9}
alb = {"wrapperType": "collection", "collectionName": "Aeon - Single", "artistName": "X", "collectionId": 1,
       "trackCount": 1, "releaseDate": "2020-01-01", "artworkUrl100": "https://is1-ssl.mzstatic.com/b/100x100bb.jpg"}
with patch.object(sa, "_free_json", return_value={"results": [song, song, alb]}):
    r = sa.catalog_search("kataklysm - black sheep", "song")
check("catalog song parsed + deduped", len(r) == 1 and r[0]["title"] == "The Black Sheep" and r[0]["cover"].endswith("600x600bb.jpg") and r[0]["year"] == "2015")
with patch.object(sa, "_free_json", return_value={"results": [song, alb]}):
    a = sa.catalog_search("aeon", "album")
check("catalog album: '- Single' removed", a and a[0]["title"] == "Aeon" and a[0]["single"])
line = sa.catalog_line(r[0])
check("catalog_line + tags remembered", line == "Kataklysm - The Black Sheep" and sa.meta_for(line)["album"] == "Of Ghosts and Gods")
with patch.object(sa, "_free_json", return_value=None):
    check("catalog search offline = empty", sa.catalog_search("x") == [])

# failed list
check("failed_text dedupes", sa.failed_text([("A - B", "d", {}), ("a - b", "d", {}), ("C - D", "d", {})]) == "A - B\nC - D\n")

# files: make a real mp3
d = tempfile.mkdtemp()
mp3 = os.path.join(d, "Kataklysm - The Black Sheep.mp3")
subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=20", "-b:a", "128k",
                "-metadata", "artist=Kataklysm", "-metadata", "title=The Black Sheep", "-metadata", "album=Of Ghosts and Gods", mp3], check=True)
lrc = "[00:01.00]First line\n[00:05.00]Second line"
check("embed lyrics mp3", sa.embed_lyrics(mp3, lrc, "First line\nSecond line"))
from mutagen.id3 import ID3
check("USLT holds synced lyrics", "First line" in str(ID3(mp3).getall("USLT")[0]))
check(".lrc written", open(mp3[:-4] + ".lrc", encoding="utf-8").read() == lrc)
check("tags kept after lyrics", sa.read_tags(mp3).get("title") == "The Black Sheep")
with patch.object(sa, "_free_json", return_value=[{"trackName": "The Black Sheep", "artistName": "Kataklysm", "duration": 20, "syncedLyrics": lrc, "plainLyrics": "x"}]):
    check("fetch_lyrics matches", sa.fetch_lyrics("Kataklysm", "The Black Sheep", "", 20)[0] == lrc)
with patch.object(sa, "_free_json", return_value=[{"trackName": "Other Song", "artistName": "Kataklysm", "syncedLyrics": lrc}]):
    check("fetch_lyrics refuses other song", sa.fetch_lyrics("Kataklysm", "The Black Sheep") == ("", ""))
with patch.object(sa, "_free_json", return_value=[{"trackName": "The Black Sheep", "artistName": "Kataklysm", "duration": 300, "syncedLyrics": lrc}]):
    check("fetch_lyrics refuses wrong length", sa.fetch_lyrics("Kataklysm", "The Black Sheep", "", 20) == ("", ""))

# loudness
before = os.path.getsize(mp3)
check("normalize_loudness", sa.normalize_loudness(mp3, lambda *_: None) and sa.read_tags(mp3).get("title") == "The Black Sheep")
check("lyrics survive loudness", "First line" in str(ID3(mp3).getall("USLT")[0]) if ID3(mp3).getall("USLT") else False)

# m3u
m3u = sa.write_m3u(d, "My List", [mp3, os.path.join(d, "missing.mp3")])
txt = open(m3u, encoding="utf-8").read()
check("m3u8 written in order, relative", m3u.endswith("My List.m3u8") and "#EXTM3U" in txt and "Kataklysm - The Black Sheep.mp3" in txt and "missing" not in txt and d not in txt)

# layout
new = sa.move_into_layout(d, mp3)
check("move into Artist/Album", new == os.path.join(d, "Kataklysm", "Of Ghosts and Gods", os.path.basename(mp3)) and os.path.isfile(new))
check(".lrc moved too", os.path.isfile(new[:-4] + ".lrc"))
check("found in tree", sa.find_in_tree(d, "Kataklysm - The Black Sheep", {}) == new)
check("not found in tree", sa.find_in_tree(d, "Nope - Nothing", {}) is None)
check("m3u with sub-folder path", "Kataklysm/Of Ghosts and Gods/" in open(sa.write_m3u(d, "L", [new]), encoding="utf-8").read())

# playlists for sync
sa.remember_playlist("https://open.spotify.com/playlist/a", "spotify", "Gym", "/m/Gym")
sa.remember_playlist("https://music.apple.com/au/playlist/b", "apple", "Chill", "/m/Chill")
sa.remember_playlist("https://open.spotify.com/playlist/a", "spotify", "Gym 2", "/m/Gym")
pl = sa.saved_playlists()
check("saved playlists newest first, no duplicates", [p["name"] for p in pl] == ["Gym 2", "Chill"])
sa.forget_playlist("https://music.apple.com/au/playlist/b")
check("forget playlist", [p["name"] for p in sa.saved_playlists()] == ["Gym 2"])

# preview decode path (playback device may be missing here)
check("miniaudio importable", sa.PreviewPlayer.available())
# in-app updater (desktop): only signed updates. The key here is a throwaway made for this run.
import io, zipfile, hashlib as _h, json as _j
us = sa.update_sign
d2 = tempfile.mkdtemp()
exe = os.path.join(d2, "SEVBY.exe" if os.name == "nt" else "SEVBY")
open(exe, "wb").write(b"old" * 1000)
newbin = os.urandom(2 * 1024 * 1024)
zb = io.BytesIO()
with zipfile.ZipFile(zb, "w") as z:
    z.writestr("../../" + os.path.basename(exe), newbin)      # a hostile path: only the file's name is used
zdata = zb.getvalue()
base = sa.APP_REPO_URL + "/releases/download/v9.9.9/"
rel = {"version": "9.9.9", "url": base + "SEVBY-Linux.zip", "sigs": base + us.SIGNATURES_NAME, "size": len(zdata)}
class R:
    def __init__(self, data): self.b = io.BytesIO(data); self.headers = {"Content-Length": str(len(data))}
    def read(self, n=-1): return self.b.read(n)
    def __enter__(self): return self
    def __exit__(self, *a): pass
def opener(sigs):
    def f(req, timeout=0, **kw):
        return R(sigs.encode() if req.full_url.endswith(us.SIGNATURES_NAME) else zdata)
    return f
seed, other = os.urandom(32).hex(), os.urandom(32).hex()
sha = _h.sha256(zdata).hexdigest()
def sigs(seed=seed, tag="v9.9.9", name="SEVBY-Linux.zip", sha=sha, app=us.APP_ID):
    return _j.dumps({"files": {"SEVBY-Linux.zip": {"signature": us.sign(seed, tag, name, sha, app)}}})
def run(text, r=rel):
    with patch.object(sa.sys, "frozen", True, create=True), patch.object(sa.sys, "executable", exe), \
         patch.object(sa.sys, "platform", "linux"), patch.object(sa.net, "urlopen", opener(text)):
        return sa.install_app_update(r)[0]
untouched = lambda: open(exe, "rb").read() == b"old" * 1000
with patch.object(us, "PUBLIC_KEY_HEX", ""):
    check("no public key yet: nothing is installed", not run(sigs()) and untouched())
with patch.object(us, "PUBLIC_KEY_HEX", us.public_from_seed(seed)):
    for label, text in (("no signature", ""), ("another key", sigs(seed=other)), ("another file", sigs(sha="0" * 64)),
                        ("another tag", sigs(tag="v9.9.8")), ("another app", sigs(app="sevby"))):
        check(f"updater refuses {label}", not run(text) and untouched())
    old = sa.APP_REPO_URL + "/releases/download/v0.0.1/"
    check("updater refuses an older version",
          not run(sigs(tag="v0.0.1"), dict(rel, url=old + "SEVBY-Linux.zip", sigs=old + us.SIGNATURES_NAME)) and untouched())
    check("updater refuses other hosts", not run(sigs(), dict(rel, url="https://evil.example/SEVBY-Linux.zip")))
    check("updater refuses a file bigger than published", not run(sigs(), dict(rel, size=100)) and untouched())
    check("updater installs a signed update", run(sigs()) and open(exe, "rb").read() == newbin)
    check("no temp files left by updater", sorted(os.listdir(d2)) == [os.path.basename(exe)])
pick = sa.app_pick_release([{"tag_name": "v9.9.9", "assets": [{"name": "SEVBY-Linux.zip", "browser_download_url": base + "SEVBY-Linux.zip"},
                            {"name": "SEVBY-Windows.zip", "browser_download_url": base + "SEVBY-Windows.zip"},
                            {"name": us.SIGNATURES_NAME, "browser_download_url": base + us.SIGNATURES_NAME}], "body": "notes"}])
check("release picks signatures + notes", pick and pick["sigs"].endswith(us.SIGNATURES_NAME) and pick["notes"] == "notes")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
