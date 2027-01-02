"""Make the update signing key. Run this on YOUR OWN computer, never in CI or a chat.

usage: pip install pycryptodomex   then   python tools/make_update_key.py [file]

Saves the private key to a new file (default: sevby-hq-update-key.txt in your home folder) and prints only
the public key.
"""
import os
import sys

from Cryptodome.PublicKey import ECC

path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.expanduser("~"), "sevby-hq-update-key.txt")
seed = os.urandom(32)
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    sys.exit(f"{path} already exists. Move it away first; it is never overwritten.")
with os.fdopen(fd, "w") as f:
    f.write(seed.hex() + "\n")
print("PRIVATE key saved to:", path)
print("  Keep two copies off GitHub. Paste its content only into the UPDATE_SIGNING_KEY secret of the 'release' environment (not a repository secret).")
print("PUBLIC key (safe to share):", ECC.construct(curve="Ed25519", seed=seed).public_key().export_key(format="raw").hex())
