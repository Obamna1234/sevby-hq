"""Hostile-file checks with harmless local fixtures (no network). usage: python security_test.py <repo dir>"""
import io, os, sys, tempfile, hashlib, socket, importlib, urllib.request
from unittest.mock import MagicMock, patch

repo = os.path.abspath(sys.argv[1])
home = tempfile.mkdtemp(); os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
for n in ("customtkinter", "tkinter", "tkinter.filedialog", "tkinter.messagebox"):
    sys.modules[n] = MagicMock()
sys.modules["customtkinter"].CTk = type("CTk", (), {})
sys.modules.setdefault("tkinterdnd2", None)
sys.path.insert(0, repo)
sa = importlib.import_module("sevby_app")
net = sa.net
fails = 0


def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name); fails += 0 if cond else 1


def blocked(fn):
    try:
        fn()
    except net.Blocked:
        return True
    return False


# a program named as audio
d = tempfile.mkdtemp()
fake = os.path.join(d, "Song.mp3")
open(fake, "wb").write(b"MZ" + b"\0" * 5000)
check("a program named .mp3 is not audio", not net.is_audio_file(fake))
check("real audio headers pass", all(map(net.looks_like_audio, (
    b"ID3" + b"\0" * 13, b"\xff\xfb\x90\x00" + b"\0" * 12, b"\0\0\0\x20ftypM4A ", b"OggS" + b"\0" * 12,
    b"fLaC" + b"\0" * 12, b"RIFF\0\0\0\0WAVEfmt "))))
check("web pages and zips are not audio", not any(map(net.looks_like_audio, (b"<!DOCTYPE html>", b"PK\x03\x04" + b"\0" * 12))))
before = set()
check("a fake download is removed", not sa._new_audio_ok(d, "Song", before) and not os.path.exists(fake))
# files that only share the song's name, and what a retried download leaves behind
d2 = tempfile.mkdtemp()
for n, body in (("Mr. Brightside notes.docx", b"notes"), ("Mr.webm.part", b"half"), ("Mr.mp3", b"ID3" + b"\0" * 64)):
    with open(os.path.join(d2, n), "wb") as f:
        f.write(body)
check("a retried download that worked counts as good", sa._new_audio_ok(d2, "Mr", set()))
check("other files and partial files are left alone", sorted(os.listdir(d2)) == ["Mr. Brightside notes.docx", "Mr.mp3", "Mr.webm.part"])
for h in ("i.scdn.co", "mosaic.scdn.co", "image-cdn-ak.spotifycdn.com"):
    check("cover art host " + h, sa.net.host_allowed(h, sa.net.ARTWORK_HOSTS))


def fake_run(target, out_dir, safe, cookies, embed=True, original=False):
    open(os.path.join(out_dir, safe + ".exe"), "wb").write(b"MZ" + b"\0" * 100)
    return True, ""


with patch.object(sa, "_run_ytdlp_module", fake_run), patch.object(sa, "_run_ytdlp_cli", fake_run):
    ok, _ = sa._download("x", d, "Tool", allow_cookies=False)
check("a download that leaves a program fails and removes it", not ok and not os.listdir(d))

# "best quality" downloads may pass through .webm before being converted; only a real one
for name, data, want in (("W.webm", b"\x1aE\xdf\xa3" + b"\0" * 12, True), ("B.webm", b"MZ" + b"\0" * 14, False)):
    open(os.path.join(d, name), "wb").write(data)
    check("intermediate " + name, sa._new_audio_ok(d, name[0], set(), original=True) is want)

# addresses
for url in ("https://127.0.0.1/a", "https://10.1.2.3/a", "https://192.168.0.1/a", "https://169.254.169.254/a",
            "https://100.64.0.1/a", "https://[::1]/a", "https://[fe80::1]/a", "https://[::ffff:127.0.0.1]/a",
            "https://localhost/a", "http://93.184.216.34/a", "file:///etc/hosts", "ftp://93.184.216.34/a",
            "https://user@93.184.216.34/a"):
    check("refused: " + url, blocked(lambda: net.check_url(url)))
with patch.dict(os.environ, {"https_proxy": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1"}):
    check("a proxy setting doesn't skip the check", blocked(lambda: net.check_url("https://127.0.0.1/a")))
with patch.object(net.socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, 1, 6, "", ("127.0.0.1", 443))]):
    check("a name that resolves to this computer is refused", blocked(lambda: net.check_url("https://music.example/a")))
    check("and refused again at connect time", blocked(lambda: net._public_connection(("music.example", 443))))
req = urllib.request.Request("https://93.184.216.34/a", headers={"Authorization": "x"})
hop = net._Redirects(None)
check("a redirect to 127.0.0.1 is refused",
      blocked(lambda: hop.redirect_request(req, None, 302, "Found", {}, "https://127.0.0.1/x")))
check("a redirect off the allowed hosts is refused", blocked(
    lambda: net._Redirects(net.GITHUB_HOSTS).redirect_request(req, None, 302, "Found", {}, "https://93.184.216.34/x")))
new = hop.redirect_request(req, None, 302, "Found", {}, "https://1.1.1.1/x")
check("a sign-in header doesn't follow to another host", not new.has_header("Authorization"))
check("lookalike hosts are refused", not net.host_allowed("github.com.evil.example", net.GITHUB_HOSTS)
      and not net.host_allowed("evilgithub.com", net.GITHUB_HOSTS))


# sizes
class Endless:
    headers = {}
    def read(self, n=-1): return b"\0" * (n if n and n > 0 else 65536)
    def close(self): pass


class Huge(Endless):
    headers = {"Content-Length": str(10 ** 12)}


def drain(resp):
    with resp as r:
        while r.read(65536):
            pass


with patch.object(net, "_open", lambda *a: Endless()), patch.object(net, "check_url", lambda u, h=None: u):
    check("an endless stream is stopped", blocked(lambda: drain(net.urlopen("https://x", max_bytes=1_000_000))))
    check("reading it all at once is stopped too", blocked(lambda: net.urlopen("https://x", max_bytes=1_000_000).read()))
with patch.object(net, "_open", lambda *a: Huge()), patch.object(net, "check_url", lambda u, h=None: u):
    check("a huge Content-Length is refused", blocked(lambda: net.urlopen("https://x")))


def reply(data):
    class R:
        headers = {}
        def __init__(self): self.b = io.BytesIO(data)
        def read(self, n=-1): return self.b.read(n)
        def close(self): pass
    return lambda *a: R()


with patch.object(net, "check_url", lambda u, h=None: u):
    with patch.object(net, "_open", reply(b"\xff\xd8\xff" + b"\0" * net.IMAGE_MAX)):
        try:
            big = sa._read_image("https://i.ytimg.com/a.jpg")
        except net.Blocked:
            big = None
        check("an oversized image is refused", big is None)
    with patch.object(net, "_open", reply(b"MZ" + b"\0" * 5000)):
        check("a program sent as a picture is refused", sa._read_image("https://i.ytimg.com/a.jpg") is None)

# the downloaded yt-dlp is only loaded while it still matches what was installed
sa.YTDLP_UPDATE_DIR.mkdir(parents=True, exist_ok=True)
copy = sa.YTDLP_UPDATE_DIR / "yt-dlp"
copy.write_bytes(b"PK fixture")
check("no recorded hash: not loaded", not sa.ytdlp_update_trusted(copy))
sa.YTDLP_PIN_PATH.write_text(hashlib.sha256(b"PK fixture").hexdigest() + " 2099.01.01\n")
check("matching hash: loaded", sa.ytdlp_update_trusted(copy))
check("the record is outside the download folder", sa.YTDLP_UPDATE_DIR not in sa.YTDLP_PIN_PATH.parents)
copy.write_bytes(b"PK changed")
check("changed file: not loaded", not sa.ytdlp_update_trusted(copy))
sa.YTDLP_PIN_PATH.write_text(hashlib.sha256(b"PK changed").hexdigest() + " 2020.01.01\n")
check("too old a version: not loaded", not sa.ytdlp_update_trusted(copy))
check("names can't leave the folder", not any(c in sa.sanitize_filename("..\\..//x") for c in "/\\"))
check("reserved Windows names are renamed", sa.sanitize_filename("CON.mp3").startswith("_"))

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
