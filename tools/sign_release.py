"""Sign a release's computer downloads so the app will install them.

usage: UPDATE_SIGNING_KEY=<hex> python tools/sign_release.py <tag> <folder with the zips>

Writes <folder>/update-signatures.json. The key is read from the environment and never printed.
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sevby_update_sign as us  # noqa: E402

PREFIX = "SEVBY-HQ"
SYSTEMS = ("Windows", "Linux", "macOS")


def main(tag, folder):
    seed = os.environ.get("UPDATE_SIGNING_KEY", "").strip()
    if not seed:
        sys.exit("UPDATE_SIGNING_KEY isn't set: the release can't be signed, so it isn't published.")
    try:
        public = us.public_from_seed(seed)
    except ValueError:
        sys.exit("UPDATE_SIGNING_KEY isn't a valid key (64 hex characters).")
    if public != us.PUBLIC_KEY_HEX:
        sys.exit("UPDATE_SIGNING_KEY doesn't match the public key in sevby_update_sign.py.")
    files = {}
    for system in SYSTEMS:
        name = f"{PREFIX}-{system}.zip"
        h = hashlib.sha256()
        with open(os.path.join(folder, name), "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        sha = h.hexdigest()
        files[name] = {"sha256": sha, "signature": us.sign(seed, tag, name, sha)}
        us.check(json.dumps({"files": {name: files[name]}}), tag, name, sha)     # self-check
    with open(os.path.join(folder, us.SIGNATURES_NAME), "w", encoding="utf-8") as f:
        json.dump({"tag": tag, "files": files}, f, indent=1)
    print(f"Signed {len(files)} files for {tag}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
