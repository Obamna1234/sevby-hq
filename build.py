"""Build SEVBY HQ into a single app/executable for the OS you are on.

    pip install -r requirements.txt pyinstaller
    python build.py

Put an ffmpeg binary next to this file first (ffmpeg.exe on Windows, ffmpeg on Linux/macOS),
or let the build pick up the one on your PATH.
"""
import os
import shutil
import subprocess
import sys

sep = os.pathsep  # ';' on Windows, ':' elsewhere
exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
ffmpeg = exe if os.path.isfile(exe) else shutil.which("ffmpeg")
if not ffmpeg:
    sys.exit(f"ffmpeg not found. Put {exe} next to build.py or install ffmpeg first.")

cmd = [
    sys.executable, "-m", "PyInstaller", "--clean", "--noconsole", "--onefile",
    "--name", "SEVBY-HQ",
    "--collect-all", "yt_dlp", "--collect-all", "customtkinter", "--collect-all", "tkinterdnd2",
    "--add-binary", f"{ffmpeg}{sep}.",
    "--collect-all", "yt_dlp_ejs", "--collect-all", "keyring", "--collect-all", "curl_cffi",
    # checking the signature on app updates
    "--collect-submodules", "Cryptodome.PublicKey", "--collect-submodules", "Cryptodome.Signature",
    # previews (miniaudio, a compiled cffi module) and lyrics (mutagen)
    "--collect-all", "miniaudio", "--hidden-import", "_cffi_backend", "--collect-submodules", "mutagen",
    "--hidden-import", "PIL._tkinter_finder",
]
# Deno: the JavaScript engine yt-dlp needs for YouTube (the build workflow downloads a checksum-checked copy).
deno = "deno.exe" if os.name == "nt" else "deno"
if os.path.isfile(deno):
    cmd += ["--add-binary", f"{deno}{sep}."]
else:
    print("Note: deno not found next to build.py - YouTube may offer fewer formats without it.")
# Icons are optional: bundle whichever ones are present next to this file.
for f in ("sevbyicon.ico", "sevby_logo_512.png"):
    if os.path.isfile(f):
        cmd += ["--add-data", f"{f}{sep}."]
    else:
        print(f"Note: {f} not found - building without it.")
if os.name == "nt" and os.path.isfile("sevbyicon.ico"):
    cmd += ["--icon", "sevbyicon.ico"]
cmd.append("sevby_app.py")
print(" ".join(cmd))
code = subprocess.call(cmd)
out = os.path.join("dist", "SEVBY-HQ.exe" if os.name == "nt" else "SEVBY-HQ")
if code == 0 and os.path.exists(out):
    print(f"\nDONE: {os.path.abspath(out)}")
else:
    print("\nBUILD FAILED - scroll up to the first line that says ERROR.")
sys.exit(code)
