# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a self-contained x64 Windows payload with the project's Python 3.12 environment."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import time
import tomllib
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

import zstandard
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from fetch_hunspell import DICT_BASE, FILES  # noqa: E402

from dateacher import APP_NAME, __version__, netpolicy  # noqa: E402

BUILD = ROOT / "build/windows"
CACHE = BUILD / "cache"
PYTHON = ("https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
          "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3")
MSYS = "https://repo.msys2.org/mingw/ucrt64/mingw-w64-ucrt-x86_64-"
NATIVE = {
    "hunspell-1.7.6-1": "c3bbb8ee7be44e6e14628e537598ca0b027131b8c0ce265043e5ce8b3dcd12ef",
    "gcc-libs-16.2.0-3": "5763fabf86fa13a4449ee765006d3446384ed66af7bf827459710eb777e0b11c",
    "libwinpthread-14.0.0.r777.g38da246f8-2":
        "521ff237e112e56378d0a29457e88dabdccc1d8d1718d26cd813ab22e25ea875",
}
DLLS = {"libhunspell-1.7-0.dll", "libstdc++-6.dll", "libgcc_s_seh-1.dll", "libwinpthread-1.dll"}


def wheels():
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf8"))
    packages = {p["name"]: p for p in lock["package"]}
    target = dict(sys_platform="win32", platform_system="Windows", os_name="nt",
                  platform_machine="AMD64", python_version="3.12", python_full_version="3.12.10")
    for line in (ROOT / "packaging/appimage/requirements.txt").read_text().splitlines():
        if line.startswith(("#", " ")) or not line:
            continue
        req = Requirement(line.removesuffix("\\").strip())
        if req.marker and not req.marker.evaluate(target):
            continue
        package = packages[req.name]
        assert package["version"] in req.specifier
        wheel, = [w for w in package["wheels"]
                  if w["url"].endswith(("none-any.whl", "win_amd64.whl"))]
        yield wheel["url"], wheel["hash"].removeprefix("sha256:")


def archives():
    yield PYTHON
    yield from wheels()
    for pkg, digest in NATIVE.items():
        yield MSYS + pkg + "-any.pkg.tar.zst", digest
    yield (DICT_BASE + "README_hu_HU.txt",
           "52b17fc3d53b6935eab747a71894507d702f7f0fde379c819c16cc803005fc84")
    for filename, digest in FILES.items():
        yield DICT_BASE + filename, digest


def fetch(item):
    url, digest = item
    path = CACHE / url.rsplit("/", 1)[1]
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
        return path
    print("Fetching", path.name, flush=True)
    with netpolicy.urlopen(url, 60) as response:
        data = netpolicy.read_all(response, time.monotonic() + 300, 350 << 20)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"{path.name}: wrong checksum")
    path.write_bytes(data)
    return path


def download():
    CACHE.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(fetch, archives()))


def keep(name: str) -> bool:
    """Only distribute the Qt modules and plugins used by the desktop app."""
    if not name.startswith("PySide6/"):
        return True
    path = PurePosixPath(name)
    if name.startswith("PySide6/plugins/"):
        return path.parts[2] in {"imageformats", "iconengines", "platforms", "multimedia",
                                 "networkinformation", "styles", "tls"} and path.name != "qpdf.dll"
    if len(path.parts) != 2:
        return name.startswith("PySide6/support/")
    if path.name.startswith("Qt"):
        return path.stem.removeprefix("Qt").removeprefix("6") in {
            "Core", "Gui", "Widgets", "Svg", "Network", "Multimedia", "Test", "OpenGL"}
    return path.suffix in (".dll", ".py", ".json") and path.name != "pyside6qml.abi3.dll"


def native(path: Path):
    with (path.open("rb") as source, zstandard.ZstdDecompressor().stream_reader(source) as stream,
          tarfile.open(fileobj=stream, mode="r|") as archive):
        for entry in archive:
            if not entry.isfile():
                continue
            name = PurePosixPath(entry.name)
            if name.name in DLLS:
                yield "hunspell/" + name.name, archive.extractfile(entry).read()
            elif entry.name.startswith("ucrt64/share/licenses/"):
                yield entry.name.split("share/")[1], archive.extractfile(entry).read()


def runtime(files):
    for path in files:
        if path.name.endswith(".zst"):
            yield from native(path)
        elif path.suffix == ".whl" or path.suffix == ".zip":
            with zipfile.ZipFile(path) as archive:
                for name in archive.namelist():
                    if name.endswith("/") or not keep(name):
                        continue
                    if name == "python312._pth":
                        # Isolated even when launched from an untrusted working directory.
                        yield name, b"python312.zip\r\n.\r\nLib/site-packages\r\n"
                    else:
                        prefix = "Lib/site-packages/" if path.suffix == ".whl" else ""
                        yield prefix + name, archive.read(name)
        else:
            yield "hunspell/" + path.name, path.read_bytes()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=30).decode().strip()


def setup_files():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    app = QGuiApplication.instance() or QGuiApplication(["build", "-platform", "offscreen"])
    image = QImage(64, 64, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(str(ROOT / "src/dateacher/resources/dateacher.svg"))
    with QPainter(image) as painter:
        renderer.render(painter)
    if not renderer.isValid() or not image.save(str(BUILD / "dateacher.ico")):
        raise ValueError("Could not write Windows icon")
    for name in ("Setup.cs", "compile.cmd"):
        shutil.copyfile(ROOT / "packaging/windows" / name, BUILD / name)
    del app


def build():
    files = download()
    setup_files()
    commit = git("rev-parse", "HEAD")
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH") or git("show", "-s", "--format=%ct", "HEAD"))
    stamp = time.gmtime(epoch)[:6]
    dest = BUILD / "payload.zip"
    seen = set()
    with zipfile.ZipFile(dest.with_suffix(".part"), "w") as archive:
        def add(name, data):
            if name in seen:
                if archive.read(name) != data:
                    raise ValueError(f"Different files at {name}")
                return
            seen.add(name)
            item = zipfile.ZipInfo(name, stamp)
            item.create_system = 0
            item.external_attr = 0x20
            archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)

        for name, data in runtime(files):
            add(name, data)
        for name in git("ls-files", "-z", "--", "src/dateacher").strip("\0").split("\0"):
            add("Lib/site-packages/" + name[4:], (ROOT / name).read_bytes())
        add("Lib/site-packages/dateacher/resources/commit.txt", commit.encode())
        add("dateacher.ico", (BUILD / "dateacher.ico").read_bytes())
        add("version.txt", __version__.encode())
        add("licenses/GPL-3.0.txt", (ROOT / "LICENSE").read_bytes())
        add("credits.md", (ROOT / "docs/credits.md").read_bytes())
        add("THIRD-PARTY-NOTICES.md", (ROOT / "packaging/windows/NOTICES.md").read_bytes())
        for license in ("LGPL-2.1", "LGPL-3.0", "MPL-2.0"):
            add("licenses/" + license + ".txt",
                (ROOT / "packaging/appimage/licenses" / (license + ".txt")).read_bytes())
        for required in ("pythonw.exe", "python.exe", "python312._pth",
                         "Lib/site-packages/PySide6/plugins/platforms/qwindows.dll",
                         "Lib/site-packages/PySide6/plugins/multimedia/ffmpegmediaplugin.dll",
                         *("hunspell/" + name for name in DLLS)):
            if required not in seen:
                raise ValueError(f"Missing {required}")
    os.replace(dest.with_suffix(".part"), dest)
    print(f"{APP_NAME} {__version__} ({commit}): {dest}")


if __name__ == "__main__":
    build()
