# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Put the pinned Hungarian Hunspell dictionary (and, if the system lacks it, the
library) in build/hunspell, for development and tests.

    uv run python tools/fetch_hunspell.py

The same pinned files go into the AppImage (packaging/appimage/build.sh).
"""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
from pathlib import Path

import buildtools

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "hunspell"
DICT_COMMIT = "74b6ae2a2df22fd9d6e253f0391ac3a67cb7b3f8"     # Magyar Ispell 1.9
DICT_BASE = f"https://raw.githubusercontent.com/LibreOffice/dictionaries/{DICT_COMMIT}/hu_HU/"
FILES = {
    "hu_HU.aff": "f3a2748dd535cfde2142ab17d0f7f8e4787b03fb25a60829c69ac8d493db4802",
    "hu_HU.dic": "97293d670ad4a3b8e7eebef7e25c6e8e939b914c64b6b4672b2bf416b768f990",
}
# Debian's pool, while it keeps this version; snapshot.debian.org keeps every file
# Debian has published, by its sha1. The sha256 is checked whichever gave it.
LIB_DEB = ("https://deb.debian.org/debian/pool/main/h/hunspell/"
           "libhunspell-1.7-0_1.7.0-3_amd64.deb",
           "https://snapshot.debian.org/file/23b988e2af46b5d1fd11ef8c6a79d5b9233be3a6")
LIB_SHA256 = "3bda58a7223db3e7cacf5e8ad124312334d2497741b2bdab97e88442b8eaced1"
LIB_MEMBER = "libhunspell-1.7.so.0.0.1"


def fetch(urls: str | tuple[str, ...], sha256: str) -> bytes:
    """The file from the first address that has it, as pinned."""
    for url in (urls,) if isinstance(urls, str) else urls:
        if not url.startswith("https://"):
            raise SystemExit(f"refusing a non-https download: {url}")
        try:
            with buildtools.https_open(url, timeout=60) as r:     # https after redirects too
                data = r.read()
        except OSError as exc:
            print(f"{url}: {exc}; trying the next address", file=sys.stderr)
            continue
        if hashlib.sha256(data).hexdigest() == sha256:
            return data
        print(f"{url} didn't give the pinned file; trying the next address", file=sys.stderr)
    raise SystemExit(f"no address gave the file with sha256 {sha256}")


def deb_member(deb: bytes, suffix: str) -> bytes:
    at = 8
    while at + 60 <= len(deb):
        name = deb[at:at + 16].decode().strip().rstrip("/")
        size = int(deb[at + 48:at + 58].decode())
        if name.startswith("data.tar"):
            with tarfile.open(fileobj=io.BytesIO(deb[at + 60:at + 60 + size])) as tar:
                for m in tar.getmembers():
                    if m.name.endswith(suffix) and m.isfile():
                        return tar.extractfile(m).read()
        at += 60 + size + (size & 1)
    raise SystemExit(f"no {suffix} in the package")


def write(target: Path, data: bytes) -> None:
    """Beside the target, then moved into place: an interrupted run leaves no half file."""
    tmp = target.with_name(f".{target.name}.part")
    tmp.write_bytes(data)
    os.replace(tmp, target)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, sha in FILES.items():
        target = OUT / name
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != sha:
            write(target, fetch(DICT_BASE + name, sha))
    lib = OUT / "libhunspell-1.7.so.0"
    stamp = OUT / "libhunspell-1.7.so.0.sha256"     # the library as unpacked from the .deb
    good = (lib.exists() and stamp.exists()
            and hashlib.sha256(lib.read_bytes()).hexdigest() == stamp.read_text().strip())
    if not good:
        member = deb_member(fetch(LIB_DEB, LIB_SHA256), LIB_MEMBER)
        write(lib, member)
        write(stamp, hashlib.sha256(member).hexdigest().encode())
    print(f"Hunspell files in {OUT}: {', '.join(sorted(p.name for p in OUT.iterdir()))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
