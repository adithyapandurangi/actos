"""4.2: signed releases. An update zip is only installed if actos-X.Y.zip.sig next to it is a valid ed25519
signature of the zip, made with the release key that stays on Sam's laptop (tools/sign-release.py).

Uses only the standard library and `openssl` (3.x can verify ed25519), so the update script (actos-update, bash)
can call it too:   python3 releasesig.py verify actos-4.2.zip [actos-4.2.zip.sig]
Exit code 0 = valid; otherwise a plain sentence says why on standard error.
"""
import base64
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MESSAGES = {
    "nosig": "this update has no signature file (the .sig next to the zip)",
    "badsig": "the signature on this update is not valid",
    "nokey": "this ActOS has no release key to check it with",
    "noopenssl": "openssl is not installed, so I can't check the signature",
    "nozip": "the update file can't be read",
}
HAND_INSTALL = ("To install it anyway, unpack the zip yourself and run `bash install.sh` from the unpacked folder.")


def pubkey_path():
    """ACT_RELEASE_PUBKEY, else the key installed with ActOS (/opt/actos/release-pubkey), else config/release-pubkey in the tree."""
    for c in (os.environ.get("ACT_RELEASE_PUBKEY"), os.environ.get("ACT_DIR", "/opt/actos") + "/release-pubkey",
              str(HERE.parent.parent / "config" / "release-pubkey")):
        if c and Path(c).is_file():
            return Path(c)
    return None


def sig_path_for(zip_path):
    return Path(str(zip_path) + ".sig")


def verify(zip_path, sig_path=None, pubkey=None):
    """(True, "") when valid, else (False, plain reason)."""
    zip_path = Path(zip_path)
    sig_path = Path(sig_path) if sig_path else sig_path_for(zip_path)
    pubkey = Path(pubkey) if pubkey else pubkey_path()
    if not zip_path.is_file():
        return False, MESSAGES["nozip"]
    if not sig_path.is_file():
        return False, MESSAGES["nosig"]
    if pubkey is None or "BEGIN PUBLIC KEY" not in pubkey.read_text(errors="replace"):
        return False, MESSAGES["nokey"]
    try:
        raw = base64.b64decode(sig_path.read_text().strip(), validate=True)
    except (ValueError, OSError):
        return False, MESSAGES["badsig"]
    if len(raw) != 64:
        return False, MESSAGES["badsig"]
    with tempfile.TemporaryDirectory() as d:
        binary = Path(d) / "sig.bin"
        binary.write_bytes(raw)
        try:
            r = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(pubkey), "-rawin",
                                "-in", str(zip_path), "-sigfile", str(binary)], capture_output=True, timeout=120)
        except FileNotFoundError:
            return False, MESSAGES["noopenssl"]
        except subprocess.TimeoutExpired:
            return False, MESSAGES["badsig"]
    return (True, "") if r.returncode == 0 else (False, MESSAGES["badsig"])


def refusal(reason):
    return f"I did not install this update: {reason}. {HAND_INSTALL}"


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "verify":
        ok, why = verify(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
        if not ok:
            print(refusal(why), file=sys.stderr)
        sys.exit(0 if ok else 1)
    print("usage: releasesig.py verify ZIP [SIG]", file=sys.stderr)
    sys.exit(2)
