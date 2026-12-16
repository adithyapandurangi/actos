#!/usr/bin/env python3
"""Signs ActOS releases (4.2). Run by the person who releases, on the laptop that owns the key.

  python3 tools/sign-release.py keygen            makes ~/.config/actos-release/signing.key (private, mode 0600)
                                                  and prints the public key to put in config/release-pubkey
  python3 tools/sign-release.py sign actos-4.2.zip   writes actos-4.2.zip.sig next to the zip

The private key never goes into the release tree or the zip. Needs openssl 3.
"""
import argparse
import base64
import os
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_DIR = Path.home() / ".config" / "actos-release"


def keygen(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    key, pub = directory / "signing.key", directory / "release-pubkey"
    if key.exists():
        sys.exit(f"{key} already exists. I will not overwrite a release key.")
    fd = os.open(str(key), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(key)], check=True)
    key.chmod(0o600)
    subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub)], check=True)
    print(f"Private key: {key}\nPublic key:  {pub}\nCopy the public key into config/release-pubkey before packaging.")
    return key, pub


def sign(zip_path, key):
    zip_path, key = Path(zip_path), Path(key)
    if not zip_path.is_file():
        sys.exit(f"{zip_path} not found")
    if not key.is_file():
        sys.exit(f"{key} not found (run keygen first)")
    with tempfile.TemporaryDirectory() as d:
        raw = Path(d) / "sig.bin"
        subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", str(key), "-rawin", "-in", str(zip_path),
                        "-out", str(raw)], check=True)
        out = Path(str(zip_path) + ".sig")
        out.write_text(base64.b64encode(raw.read_bytes()).decode() + "\n")
    print(f"Signed: {out}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--dir", default=str(DEFAULT_DIR))
    s = sub.add_parser("sign")
    s.add_argument("zip")
    s.add_argument("--key", default=str(DEFAULT_DIR / "signing.key"))
    a = ap.parse_args(argv)
    if a.cmd == "keygen":
        keygen(a.dir)
    else:
        sign(a.zip, a.key)


if __name__ == "__main__":
    main()
