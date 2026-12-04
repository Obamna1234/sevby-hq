"""Throws hostile and random text at every function that handles user input (no network, no window).

usage: python tests/fuzz_test.py <repo dir> [rounds]

Checks: nothing crashes; file names never escape the folder or keep path separators, control characters,
reserved Windows names or trailing dots/spaces; links only match the hosts they claim; a corrupt config file
doesn't stop the app from loading it.
"""
import json
import os
import random
import string
import sys
import tempfile
import time

REPO = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
ROUNDS = int(sys.argv[2]) if len(sys.argv) > 2 else 4000
sys.path.insert(0, REPO)
os.environ.setdefault("SEVBY_NO_GUI", "1")
import sevby_app as sa  # noqa: E402
import sevby_lang  # noqa: E402

FAILS = []
rnd = random.Random(20261204)

NASTY = [
    "", " ", "\n", "\r\n\r\n", "\t", "\x00", "\x1b[31m", "\u202e", "\u200b", "\ufeff", "\ud7ff", "💀", "👨‍👩‍👧",
    "..", "../", "..\\", "/", "\\", "C:\\", "CON", "nul", "COM1", "LPT9.mp3", "aux.txt", " . ", "...",
    "%s", "%n", "{0}", "{x}", "{{", "}}", "$(rm -rf ~)", "`id`", "; ls", "| cat", "&& echo", "'", '"', "<", ">",
    "<script>", "&amp;", "\\x00", "-", "--", "-o", "--exec", "--output=/etc/x", " - ", " – ", " — ", "-  -", "A - ",
    " - B", "Ä - Ö", "ﬁ", "Ǆ", "İ", "ß", "a" * 5000, "- " * 300, "\n".join(["x"] * 50),
    "https://", "http://soundcloud.com/a/sets/b", "https://soundcloud.com@evil.com/a/sets/b",
    "https://evil.com/soundcloud.com/a/sets/b", "https://soundcloud.com.evil.com/a/sets/b",
    "https://soundcloud.com/a/sets/b\\@evil.com", "https://SOUNDCLOUD.com/a/sets/b", "https://soundcloud.com/a/sets/b#@x",
    "https://open.spotify.com/playlist/../../x", "https://music.apple.com\\@evil.com/x", "javascript:alert(1)",
    "file:///etc/passwd", "https://www.youtube.com/watch?v=x&list=y", "https://youtu.be/../x",
    "https://a.bandcamp.com/track/x", "https://bandcamp.com.evil.com/track/x", "https://x.bcbits.com/stream/a",
]
WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def fail(what, value, err):
    FAILS.append((what, repr(value)[:160], str(err)[:200]))


def rand_text(maxlen=80):
    kind = rnd.random()
    if kind < 0.3:
        return rnd.choice(NASTY)
    if kind < 0.5:
        return "".join(rnd.choice(NASTY) for _ in range(rnd.randint(1, 5)))
    if kind < 0.8:
        pool = string.printable + "–—…·•✓éüßøłžñçあ漢字한글عربيעבריתไทย🎵\u202e\u200b\x00\x7f"
        return "".join(rnd.choice(pool) for _ in range(rnd.randint(0, maxlen)))
    return "".join(chr(rnd.randint(1, 0x10FFFF)) for _ in range(rnd.randint(0, 20))
                   if not 0xD800 <= rnd.randint(0, 0) <= 0xDFFF)


def safe_name_ok(name: str) -> str:
    """'' if fine, else what's wrong."""
    if any(c in name for c in '/\\:*?"<>|'):
        return "path or reserved character"
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        return "control character"
    if any(c in name for c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"):
        return "text-direction mark"
    if name in (".", "..") or name.startswith("."):
        return "dot name"
    if name != name.rstrip(" ."):
        return "trailing dot/space"
    if name.split(".")[0].strip().lower() in WINDOWS_RESERVED:
        return "reserved Windows name"
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return "unencodable character (lone surrogate)"
    if len(name.encode("utf-8")) > 240:
        return "too long"
    return ""


def check_sanitize(v):
    try:
        out = sa.sanitize_filename(v)
    except Exception as e:
        return fail("sanitize_filename crashed", v, e)
    if not isinstance(out, str):
        return fail("sanitize_filename not str", v, type(out))
    if out:
        bad = safe_name_ok(out)
        if bad:
            fail(f"sanitize_filename: {bad}", v, repr(out))


def check_parse(v):
    try:
        lines = sa.parse_song_lines(v)
    except Exception as e:
        return fail("parse_song_lines crashed", v, e)
    for line in lines:
        if "\n" in line or "\r" in line or not line.strip():
            fail("parse_song_lines bad line", v, repr(line))


def check_links(v):
    for fn in ("link_kind", "link_source"):
        try:
            r = getattr(sa, fn)(v)
        except Exception as e:
            fail(f"{fn} crashed", v, e)
            continue
        if not r:
            continue
        import urllib.parse as up
        host = (up.urlsplit(v.strip().split()[0] if v.strip() else "").hostname or "").lower()
        expect = {"spotify": ("open.spotify.com",), "apple": ("music.apple.com", "embed.music.apple.com"),
                  "soundcloud": ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"),
                  "YouTube": ("youtube.com", "youtu.be", "music.youtube.com", "m.youtube.com", "www.youtube.com"),
                  "SoundCloud": ("soundcloud.com", "m.soundcloud.com", "www.soundcloud.com", "on.soundcloud.com"),
                  "Bandcamp": None}.get(r, ())
        if expect is None:
            if not (host == "bandcamp.com" or host.endswith(".bandcamp.com")):
                fail(f"{fn} accepted wrong host", v, f"{r} host={host}")
        elif expect and host not in expect:
            fail(f"{fn} accepted wrong host", v, f"{r} host={host}")
        if "@" in (up.urlsplit(v.strip()).netloc if v.strip() else ""):
            fail(f"{fn} accepted userinfo (@) link", v, r)


def check_misc(v):
    for fn, args in (("meta_for", (v,)), ("clean_title", (v,)), ("_split_query", (v,)), ("fix_bc_url", (v,)),
                     ("soundcloud_line", ({"title": v, "uploader": v[::-1], "artist": v[:5], "track": v[5:]},)),
                     ("failed_text", ([(v, v, v)],))):
        f = getattr(sa, fn, None)
        if f is None:
            continue
        try:
            r = f(*args)
            if fn == "soundcloud_line" and any(ord(c) < 32 for c in r):
                fail("soundcloud_line kept control chars", v, repr(r))
            if fn == "fix_bc_url" and r and not r.startswith("https://"):
                fail("fix_bc_url not https", v, r)
        except Exception as e:
            fail(f"{fn} crashed", v, e)
    try:  # translations: any language, any placeholders, never crash
        sevby_lang.set_language(rnd.choice([c for c, _, _ in sevby_lang.LANGS]))
        sevby_lang.T(v)
        sevby_lang.T("{n} songs", n=v)
        sevby_lang.T("Something went wrong: {e}", e=v)
    except Exception as e:
        fail("T() crashed", v, e)
    finally:
        sevby_lang.set_language("en")


def check_m3u_and_layout(tmp):
    names = [sa.sanitize_filename(rand_text(30)) or "x" for _ in range(20)]
    paths = []
    for n in names:
        p = os.path.join(tmp, n + ".mp3")
        with open(p, "wb") as f:
            f.write(b"ID3")
        paths.append(p)
    for listname in NASTY[:40]:
        try:
            m = sa.write_m3u(tmp, listname, paths)
        except Exception as e:
            fail("write_m3u crashed", listname, e)
            continue
        if m:
            real = os.path.realpath(m)
            if not real.startswith(os.path.realpath(tmp) + os.sep):
                fail("write_m3u wrote outside the folder", listname, real)
            body = open(m, encoding="utf-8").read()
            if any(ord(c) < 32 and c not in "\n\r" for c in body):
                fail("write_m3u control characters", listname, repr(body[:80]))
    for p in paths[:5]:
        try:
            d = sa.layout_dir(tmp, p)
            if d and not os.path.realpath(d).startswith(os.path.realpath(tmp)):
                fail("layout_dir outside the folder", p, d)
        except Exception as e:
            fail("layout_dir crashed", p, e)
    for v in NASTY:
        try:
            sa.find_in_tree(tmp, sa.sanitize_filename(v) or "x", {})
        except Exception as e:
            fail("find_in_tree crashed", v, e)


def check_config():
    home = tempfile.mkdtemp()
    cfg = getattr(sa, "CONFIG_PATH", None)
    if cfg is None:
        return
    orig = str(cfg)
    target = os.path.join(home, "config.json")
    try:
        sa.CONFIG_PATH = type(cfg)(target) if not isinstance(cfg, str) else target
    except Exception:
        return
    for junk in (b"", b"{", b"null", b"[]", b"\xff\xfe\x00", b'{"queue": "nope", "history": 5, "saved_playlists": [1,2]}',
                 json.dumps({"language": "../../x", "folder": 123, "client_id": ["a"]}).encode(), b"{" * 10000):
        with open(target, "wb") as f:
            f.write(junk)
        try:
            c = sa.load_config()
            if not isinstance(c, dict):
                fail("load_config returned non-dict", junk[:40], type(c))
            sa.saved_playlists()
        except Exception as e:
            fail("load_config/saved_playlists crashed on a corrupt file", junk[:40], e)
    sa.CONFIG_PATH = type(cfg)(orig) if not isinstance(cfg, str) else orig


def main():
    t0 = time.time()
    for v in NASTY:
        check_sanitize(v); check_parse(v); check_links(v); check_misc(v)
    for _ in range(ROUNDS):
        v = rand_text()
        check_sanitize(v); check_parse(v); check_links(v); check_misc(v)
    big = "\n".join(rand_text(60) for _ in range(20000))
    t = time.time()
    check_parse(big)
    if time.time() - t > 10:
        fail("parse_song_lines too slow on 20 000 lines", "...", f"{time.time() - t:.1f}s")
    with tempfile.TemporaryDirectory() as tmp:
        check_m3u_and_layout(tmp)
    check_config()
    seen = {}
    for what, val, err in FAILS:
        seen.setdefault(what, []).append((val, err))
    for what, items in seen.items():
        print(f"FAIL {what} ({len(items)}x), e.g. {items[0][0]} -> {items[0][1]}")
    print(f"{ROUNDS + len(NASTY)} inputs in {time.time() - t0:.0f}s; FAILURES: {len(seen)}")
    sys.exit(1 if seen else 0)


if __name__ == "__main__":
    main()
