"""Desktop "difficult user" test: drives the real window (under xvfb) with downloads and searches faked.

usage: xvfb-run -a python tests/ui_stress_test.py <repo dir>

Does what impatient or curious users do – mashes buttons, switches pages and settings in the middle of a
download, pastes huge or strange lists, opens dialogs twice, resizes the window, pauses, stops, restarts,
closes the window mid-download – and fails on any error raised inside the window or in a background thread,
on a run that never finishes, or on files left behind in a broken state.
"""
import faulthandler
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback

faulthandler.dump_traceback_later(600, exit=True)
REPO = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
HOME = tempfile.mkdtemp()
os.environ["HOME"] = HOME
MUSIC = os.path.join(HOME, "Music")
os.makedirs(MUSIC)
sys.path.insert(0, REPO)
import sevby_app as sa  # noqa: E402

with open(sa.CONFIG_PATH, "w") as f:        # SEVBY and SEVBY HQ keep their settings in different files
    json.dump({"language": "en", "ui_mode": "normal", "last_folder": MUSIC, "notify": False,
               "draft_list": "Kataklysm - The Black Sheep\nPerturbator - Future Club"}, f)

ERRORS = []
threading.excepthook = lambda a: ERRORS.append(("thread", "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback))[-1500:]))

# ── no network: fake every outside call ────────────────────────────────────────────────────────────
sa._itunes_api = lambda *a, **k: []
sa.ytdlp_latest_tag = lambda: None
sa.app_latest_release = lambda: (False, None)
FAKE_HITS = [{"kind": "song", "title": f"Song {i}", "artist": "Artist", "album": "Album", "art": "", "preview": "",
              "id": i, "seconds": 200} for i in range(20)]
sa.catalog_search = lambda term, kind="song", limit=30: [] if "nothing" in term else FAKE_HITS[:limit]
sa.fetch_link_playlist = lambda url: ("Test playlist", [f"Band {i} - Track {i}" for i in range(25)])
sa.fetch_apple_playlist = sa.fetch_link_playlist
sa.fetch_soundcloud_playlist = sa.fetch_link_playlist
sa.download_from_link = lambda url, song, out_dir, log: {"status": "fail", "note": "faked"}
SRC = os.path.join(HOME, "src.mp3")
subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=3", "-b:a", "64k", SRC], check=True)


def fake_song(song, out_dir, opts, state, say, step=lambda _t: None):
    step("Searching Bandcamp…")
    for _ in range(3):
        if sa.STOP_EVENT.is_set():
            return {"status": "fail", "note": "stopped"}
        time.sleep(0.05)
    if "Nobody" in song or "fail" in song.lower():
        return {"status": "fail", "note": "not found on YouTube or SoundCloud"}
    safe = sa.sanitize_filename(song) or "x"
    os.makedirs(out_dir, exist_ok=True)
    p = os.path.join(out_dir, safe + ".mp3")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", SRC, "-c", "copy", p], check=True)
    return {"status": "ok", "source": "Bandcamp", "path": p, "note": "ok"}


sa.process_song = fake_song

app = sa.SevbyApp()
app.report_callback_exception = lambda exc, val, tb: ERRORS.append(("window", "".join(traceback.format_exception(exc, val, tb))[-1500:]))
LOG = []


def note(msg):
    LOG.append(msg)
    print("·", msg, flush=True)


def close_dialogs():
    for w in list(app.winfo_children()):
        if w.winfo_class() in ("Toplevel", "CTkToplevel"):
            try:
                w.destroy()
            except Exception:
                pass


def safe(label, fn, *a):
    try:
        fn(*a)
    except Exception:
        ERRORS.append((label, traceback.format_exc()[-1500:]))


PAGES = ["home", "search", "queue", "saved", "settings"]
WEIRD = "\n".join(["🎵 Ünïcödé – Ārtist - Tïtle", "\u202eevil.mp3", "../../etc/passwd - x", "CON - NUL", "A - B", "A - B",
                   "%s%n - {0}", "<b>x</b> - \"q\"", "   ", "-", " - ", "a" * 600, "x\ud83c\udfb5y - emoji halves"])
STEPS = []


def step(fn):
    STEPS.append(fn)
    return fn


def pause(sec):
    return sec            # a step yields how long to let the real event loop run


def wait_done(label, limit=45):
    t0 = time.time()
    while getattr(app, "running", False) and time.time() - t0 < limit:
        yield 0.05
    if getattr(app, "running", False):
        ERRORS.append(("hang", f"{label}: still running after {limit} s"))


@step
def pages_mash():
    note("switch pages 100 times as fast as possible")
    for i in range(100):
        safe("show_page", app.show_page, PAGES[i % 5])
        if i % 10 == 0:
            yield 0.01


@step
def big_and_weird_lists():
    note("paste 5000 songs, then strange lines, remove some, clear, set again")
    safe("add_lines big", app.add_lines, [f"Artist {i} - Song {i}" for i in range(5000)])
    yield 0.3
    safe("add_lines weird", app.add_lines, sa.parse_song_lines(WEIRD))
    yield 0.2
    for s_ in list(getattr(app, "items", []))[:20]:
        safe("remove_item", app.remove_item, s_)
    safe("clear_songs", app.clear_songs)
    yield 0.2
    safe("set items", app._set_items, sa.parse_song_lines(WEIRD) + ["Nobody - Nothing", "Kataklysm - The Black Sheep"])
    yield 0.2


@step
def dialogs_twice():
    note("open every dialog twice (a fast double-click), then close them")
    for fn in (lambda: app.open_link_dialog("javascript:alert(1)"), lambda: app.open_link_dialog("https://soundcloud.com/a/sets/b"),
               app.edit_list, app.spotify_setup, app.show_about, lambda: app.choose_language(False)):
        safe("dialog", fn)
        safe("dialog again", fn)
        yield 0.4
        close_dialogs()
        yield 0.1


@step
def search_spam():
    note("search spam: empty, nothing found, 36 searches in a row, a link typed into search")
    for term in ["", "   ", "nothing here", "x" * 500, "https://soundcloud.com/a/sets/b", "%s{0}"] + [f"q{i}" for i in range(30)]:
        safe("search_for", app.search_for, term)
        yield 0.02
    yield 1.0
    close_dialogs()


@step
def run_and_meddle():
    note("start, press Start twice more, and meddle during the run: pages, theme, mode, window size, pause, queue, retry")
    safe("set", app._set_items, [f"Run Band {i} - Song {i}" for i in range(25)] + ["Nobody - Nothing"])
    safe("start", app.start)
    safe("start again (= stop)", app.start)
    yield from wait_done("start/stop", 20)
    safe("start", app.start)
    t0 = time.time()
    i = 0
    while app.running and time.time() - t0 < 40:
        i += 1
        safe("show_page", app.show_page, PAGES[i % 5])
        if i % 7 == 0:
            safe("theme", app._set_theme, "Light" if i % 14 else "Dark")
        if i % 9 == 0:
            safe("mode", app._set_ui_mode, "simple" if i % 18 else "normal")
        if i % 5 == 0:
            app.geometry("420x320" if i % 10 else "1700x1000")
        if i == 11:
            safe("pause", app.toggle_pause)
        if i == 30:
            safe("resume", app.toggle_pause)
        if i % 13 == 0:
            safe("add_to_queue during run", app.add_to_queue)
            safe("retry_failed during run", app.retry_failed)
            safe("clear_songs during run", app.clear_songs)
            close_dialogs()
        yield 0.05
    yield from wait_done("run_and_meddle", 30)
    app.geometry("1200x800")


@step
def stop_midway_and_restart():
    note("start, Stop after 0.5 s, start again at once, let it finish")
    safe("set", app._set_items, [f"Stop Band {i} - Song {i}" for i in range(40)])
    safe("start", app.start)
    yield 0.5
    safe("stop", app.stop)
    safe("start right after stop", app.start)
    yield from wait_done("restart after stop", 45)
    if app.running:
        return
    safe("start", app.start)
    yield from wait_done("second start", 45)


@step
def failed_songs_tools():
    note("failed songs: retry, export, fix-with-link twice")
    safe("set", app._set_items, ["Nobody - Nothing", "Fail - Me"])
    safe("start", app.start)
    yield from wait_done("failing run")
    items = list(getattr(app, "failed_items", []))
    note(f"  failed list: {[f[0] for f in items]}")
    if not items:
        ERRORS.append(("failed list", "two songs failed but the failed list is empty"))
    else:
        safe("fix_with_link", app.fix_with_link, items[0][0], MUSIC)
        safe("fix_with_link twice", app.fix_with_link, items[0][0], MUSIC)
        yield 0.4
        close_dialogs()
    safe("retry_failed", app.retry_failed)
    yield 0.2
    safe("retry_failed twice", app.retry_failed)
    yield from wait_done("retry")


@step
def queue_games():
    note("queue: add the same list 5 times, remove one while running, clear the queue mid-run")
    for _ in range(5):
        safe("set", app._set_items, [f"Q{i} - Song {i}" for i in range(10)])
        safe("add_to_queue", app.add_to_queue)
    safe("start", app.start)
    yield 0.4
    q = list(getattr(app, "queue", []))
    if q:
        safe("_queue_remove mid-run", app._queue_remove, q[-1])
    safe("clear_queue mid-run", app.clear_queue)
    yield from wait_done("queue run", 60)


@step
def languages_while_busy():
    note("switch through 6 languages and back while songs are listed")
    for code in ["ar", "ja", "de", "he", "ru", "en"]:
        safe("set_language", sa.set_language, code)
        for p_ in PAGES:
            safe("show_page", app.show_page, p_)
        yield 0.05
    sa.set_language("en")


@step
def close_mid_download():
    note("close the window in the middle of a download")
    safe("set", app._set_items, [f"Close Band {i} - Song {i}" for i in range(30)])
    safe("start", app.start)
    yield 0.6
    safe("close", app._on_close)


def driver(gen_iter):
    """Runs the scenarios one after another inside the app's own event loop."""
    try:
        wait = next(gen_iter)
    except StopIteration:
        return
    except Exception:
        ERRORS.append(("scenario", traceback.format_exc()[-1500:]))
        wait = 0
    try:
        app.after(int((wait or 0) * 1000), lambda: driver(gen_iter))
    except Exception:
        return   # window closed


def all_steps():
    for s_ in STEPS:
        try:
            yield from s_() or ()
        except Exception:
            ERRORS.append((s_.__name__, traceback.format_exc()[-1500:]))


def report_and_exit():
    time.sleep(1.5)   # let a worker thread that outlived the window finish or fail
    leftovers = [os.path.join(d, f) for d, _, fs in os.walk(MUSIC) for f in fs
                 if f.endswith((".part", ".ytdl", ".sevby-tmp.flac", ".temp.mp3"))]
    if leftovers:
        ERRORS.append(("leftovers", f"{len(leftovers)} partial files left: {leftovers[:3]}"))
    files = [f for d, _, fs in os.walk(MUSIC) for f in fs if f.endswith(".mp3")]
    print(f"\n{len(files)} mp3 files written; {len(STEPS)} scenarios")
    seen = set()
    for where, err in ERRORS:
        key = (where, err.strip().splitlines()[-1] if err.strip() else "")
        if key in seen:
            continue
        seen.add(key)
        print(f"\nERROR [{where}]\n{err}")
    print(f"\nFAILURES: {len(seen)}")
    os._exit(1 if seen else 0)


app.after(1500, lambda: driver(all_steps()))
app.mainloop()          # returns when the last scenario closes the window
report_and_exit()
