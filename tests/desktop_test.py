"""Checks for the desktop fixes. usage: python3 desktop_test.py <repo dir>"""
import os, sys, json, tempfile, importlib, threading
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
    print(("ok   " if cond else "FAIL ") + name)
    fails += 0 if cond else 1

S = sa.sanitize_filename
check("normal name unchanged", S("Kataklysm - The Black Sheep") == "Kataklysm - The Black Sheep")
check("control chars removed", S("Song\x01 - Na\x7fme") == "Song - Na me")
check("reserved Windows names", S("Nul") == "_Nul" and S("con.txt") == "_con.txt" and S("Console") == "Console")
check("trailing dots/spaces", S("Song... ") == "Song")
long = S("アーティスト - " + "とても長い曲のタイトル" * 12)
check("byte limit", len(long.encode()) <= 200 and long.startswith("アーティスト"))
check("slashes removed (no traversal)", "/" not in S("../../etc/passwd") and "\\" not in S("..\\..\\x"))

# config: atomic, private, no secret in queue, survives concurrent saves
cfgp = sa.CONFIG_PATH
sa.save_config({"last_folder": "/music", "queue": [{"mode": "spotify", "url": "u", "cid": "c", "secret": "TOPSECRET"}]})
raw = cfgp.read_text()
check("queue secret never written", "TOPSECRET" not in raw and json.loads(raw)["queue"][0]["url"] == "u")
check("config is private (0600)", os.name == "nt" or (os.stat(cfgp).st_mode & 0o777) == 0o600)
def hammer(k):
    for i in range(60):
        c = sa.load_config(); c[k] = i; sa.save_config(c)
ts = [threading.Thread(target=hammer, args=(f"k{j}",)) for j in range(4)]
[t.start() for t in ts]; [t.join() for t in ts]
c = sa.load_config()
check("concurrent saves keep every key", all(c.get(f"k{j}") == 59 for j in range(4)) and c.get("last_folder") == "/music")
check("no temp files left", not [f for f in os.listdir(cfgp.parent) if f.endswith(".tmp")])

# yt-dlp program fallback: options before "--"
with patch.object(sa.subprocess, "run") as run, patch.object(sa, "_ffmpeg_location", return_value="/opt/ff"):
    run.return_value = MagicMock(returncode=0, stdout="", stderr="")
    try:
        sa._run_ytdlp_cli("https://www.youtube.com/watch?v=x", home, "Song", cookies=True)
    except Exception as e:
        print("  (call raised", e, ")")
    cmd = run.call_args[0][0]
    i = cmd.index("--")
    check("'--' is last before the URL", cmd[i + 1:] == ["https://www.youtube.com/watch?v=x"] and "--ffmpeg-location" in cmd[:i] and "--cookies-from-browser" in cmd[:i])

# Apple Music link checks (no network: rejected before any request)
for bad in ("file:///etc/passwd#music.apple.com", "https://evil.example/?music.apple.com"):
    try:
        sa.fetch_apple_playlist(bad); ok = False
    except ValueError as e:
        ok = "Apple Music link" in str(e)
    check(f"Apple link refused: {bad[:30]}", ok)

# temp files and image URLs
p1 = sa._temp_path("sevby_test", ".jpg"); open(p1, "w").write("x")
sa._cleanup_temp()
check("temp image removed after song", not os.path.exists(p1))
check("cover must be https", sa._read_image("http://example.com/a.jpg") is None and sa._read_image("file:///etc/passwd") is None)
r = None
with patch.object(sa, "_process_song", side_effect=RuntimeError("boom")):
    p2 = sa._temp_path("sevby_test", ".jpg"); open(p2, "w").write("x")
    try:
        sa.process_song("a - b", home, {}, {}, print)
    except RuntimeError:
        pass
check("temp removed even when a song fails", not os.path.exists(p2))

if hasattr(sa, "_same_song"):   # HQ only
    check("HQ: list fields", sa._text(["Artist A", "B"]) == "Artist A" and sa._text(None) == "")
    check("HQ: mm:ss lengths", sa._seconds("4:05") == 245 and sa._seconds("245.5") == 245.5 and sa._seconds("x") is None)
    check("HQ: live version rejected", not sa._same_song("Song (Live)", "Band", None, "Song", "Band", None))
    check("HQ: same song accepted", sa._same_song("Song", ["Band"], "4:05", "Song", "Band", 247))
    check("HQ: wrong length rejected", not sa._same_song("Song", "Band", "5:30", "Song", "Band", 245))
check("lone surrogate doesn't crash", sa.sanitize_filename("Song \ud83d name") != "")
# a settings file that can't be read at save time must not erase other settings
sa.save_config({"last_folder": "/keep", "a": 1})
c = sa.load_config(); c["a"] = 2
real = sa._read_config_file
sa._read_config_file = lambda strict=False: None if strict else {}
sa.save_config(c)
sa._read_config_file = real
c2 = sa.load_config()
check("unreadable file at save keeps settings", c2.get("last_folder") == "/keep" and c2.get("a") == 2)
c = sa.load_config(); c.pop("a"); sa.save_config(c)
check("removing a key works", "a" not in sa.load_config() and sa.load_config().get("last_folder") == "/keep")
try:
    sa.fetch_apple_playlist("http://evil.example/music.apple.com"); ok = False
except ValueError as e:
    ok = "Apple Music link" in str(e)
check("http non-Apple host still refused", ok)
if hasattr(sa, "_real_versions"):
    check("HQ: Album Version / Radio Edit = same song", sa._same_song("Song", "Band", None, "Song (Album Version)", "Band", None)
          and sa._same_song("Song (Radio Edit)", "Band", None, "Song", "Band", None))
    check("HQ: Remix still different", not sa._same_song("Song (Club Remix)", "Band", None, "Song", "Band", None))
# official names: 'Part 1' and lines typed without ' - '
R = lambda a, t, alb="Lustre", d="2013-01-01": {"artistName": a, "trackName": t, "collectionName": alb, "releaseDate": d}
res = [R("Lustre", "Blossom, Part 2"), R("Lustre", "Blossom, Part 1"), R("Other Band", "Blossom")]
pick = lambda a, t, l, rs=res: (sa.itunes_choose(rs, a, t, l) or {}).get("trackName")
check("bare title -> Part 1", pick("Lustre", "Blossom", "Lustre - Blossom") == "Blossom, Part 1")
check("no dash, artist first", pick("", "Lustre Blossom", "Lustre Blossom") == "Blossom, Part 1")
check("no dash, title first", pick("", "Blossom Lustre", "Blossom Lustre") == "Blossom, Part 1")
check("no dash, other artist exact", pick("", "Other Band Blossom", "Other Band Blossom") == "Blossom")
check("no dash, extra words -> nothing", pick("", "Lustre Blossom live 2019", "Lustre Blossom live 2019") is None)
check("Part 2 typed stays Part 2", pick("Lustre", "Blossom Part 2", "x") == "Blossom, Part 2")
check("exact title beats Part 1", pick("Lustre", "Blossom", "x", res + [R("Lustre", "Blossom")]) == "Blossom")
check("different song never", pick("Lustre", "Bloom", "x") is None)
with patch.object(sa, "_free_json", return_value={"results": res}):
    sa._ITUNES_CACHE.clear()
    check("canonical: Lustre Blossom", sa.canonical_line("Lustre Blossom") == "Lustre - Blossom, Part 1")
    sa._ITUNES_CACHE.clear()
    check("canonical: lustre - blossom", sa.canonical_line("lustre - blossom") == "Lustre - Blossom, Part 1")
    sa._ITUNES_CACHE.clear()
    check("canonical: unknown kept", sa.canonical_line("Nobody Here") == "Nobody Here")

# review fixes (3 Dec)
hc = [R("Eagles", "Hotel California"), R("Hotel", "California")]
check("song title not split into artist", sa.itunes_choose(hc, "", "Hotel California", "Hotel California") is None)
check("accents and & ignored", sa._alnum("Beyoncé") == "beyonce" and sa._alnum("Simon & Garfunkel") == sa._alnum("Simon and Garfunkel"))
check("no-dash with accents", (sa.itunes_choose([R("Beyoncé", "Halo")], "", "Beyonce Halo", "Beyonce Halo") or {}).get("artistName") == "Beyoncé")
import time as _t
t0 = _t.time(); sa._title_match("Blossom" + "," * 32000 + " Part 1", "Blossom" + "," * 32000); check("long punctuation is fast", _t.time() - t0 < 0.5)
check("leading dots removed", S("...And You Will Know Us - Song") == "And You Will Know Us - Song")
check("invisible marks removed", S("Song\u202e3pm.exe") == "Song3pm.exe")
check("emoji joiners and Persian ZWNJ kept", S("Fam \U0001F468\u200d\U0001F469") == "Fam \U0001F468\u200d\U0001F469" and "\u200c" in S("\u0645\u06cc\u200c\u062e"))

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
