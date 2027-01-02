"""Signed updates: the computer app only installs an update signed with the owner's release key.

Each release carries update-signatures.json: for every computer download, an Ed25519 signature over the
app, the release tag, the version, the file's name and its SHA-256. The app checks it with the public key
below before installing anything. While PUBLIC_KEY_HEX is empty, nothing is installed from inside the app.
"""
import base64
import json

# The public half of the update key (safe to publish: it can only check signatures, not make them).
# Made with tools/make_update_key.py on the owner's computer.
PUBLIC_KEY_HEX = ""

APP_ID = "sevby-hq"
SIGNATURES_NAME = "update-signatures.json"
MAX_SIGNATURES_BYTES = 64 * 1024

NOT_SIGNED = "This update isn't signed with the app's release key, so it wasn't installed."
NO_KEY = "Updates can't be verified in this copy yet, so nothing was installed."


class SignatureError(Exception):
    pass


def message(tag, name, sha256, app=APP_ID):
    version = tag[1:] if tag.startswith("v") else tag
    return f"app-update-v1\n{app}\n{tag}\n{version}\n{name}\n{sha256.lower()}".encode("utf-8")


def sign(seed_hex, tag, name, sha256, app=APP_ID):
    """For tools/sign_release.py. seed_hex: the 32-byte private key as hex."""
    from Cryptodome.PublicKey import ECC
    from Cryptodome.Signature import eddsa
    key = ECC.construct(curve="Ed25519", seed=bytes.fromhex(seed_hex.strip()))
    return base64.b64encode(eddsa.new(key, "rfc8032").sign(message(tag, name, sha256, app))).decode("ascii")


def public_from_seed(seed_hex):
    from Cryptodome.PublicKey import ECC
    key = ECC.construct(curve="Ed25519", seed=bytes.fromhex(seed_hex.strip()))
    return key.public_key().export_key(format="raw").hex()


def check(signatures_text, tag, name, sha256, public_hex=None, app=APP_ID):
    """Raise SignatureError unless signatures_text signs exactly this file for this app and tag."""
    public_hex = PUBLIC_KEY_HEX if public_hex is None else public_hex
    if not public_hex:
        raise SignatureError(NO_KEY)
    if not signatures_text or len(signatures_text) > MAX_SIGNATURES_BYTES:
        raise SignatureError(NOT_SIGNED)
    try:
        from Cryptodome.Signature import eddsa
        entry = json.loads(signatures_text)["files"][name]
        key = eddsa.import_public_key(bytes.fromhex(public_hex))
        eddsa.new(key, "rfc8032").verify(message(tag, name, sha256, app),
                                         base64.b64decode(entry["signature"], validate=True))
    except Exception:
        raise SignatureError(NOT_SIGNED)
