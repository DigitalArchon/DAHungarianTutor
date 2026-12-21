# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Piper: local, offline Hungarian speech (design doc §7.3).

Piper and its voices are downloaded on first use, not carried in the AppImage
(about 25 MB for Piper, 63 MB per voice). Every file is pinned by sha256 and
fetched over https; a download is written beside its target and moved into
place only once it checks out, so a cancelled or broken download leaves
nothing behind. Rendering runs Piper as a subprocess with a time limit.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .. import netpolicy, no_telemetry, paths, proc

PIPER_URL = ("https://github.com/rhasspy/piper/releases/download/2023.11.14-2/"
             "piper_linux_x86_64.tar.gz")
PIPER_SHA256 = "a50cb45f355b7af1f6d758c1b360717877ba0a398cc8cbe6d2a7a3a26e225992"
if os.name == "nt":
    PIPER_URL = PIPER_URL.rsplit("/", 1)[0] + "/piper_windows_amd64.zip"
    PIPER_SHA256 = "f3c58906402b24f3a96d92145f58acba6d86c9b5db896d207f78dc80811efcea"
VOICE_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/hu/hu_HU"
RENDER_LIMIT = 20.0
DOWNLOAD_TIMEOUT = 30.0
MAX_DOWNLOAD_BYTES = 256 << 20  # per pinned archive or voice model
# A part file or unpacking folder untouched this long belongs to a download that died
# (the app quit, or was killed): a live one writes at least once per DOWNLOAD_TIMEOUT.
STALE_AFTER = 2 * DOWNLOAD_TIMEOUT


@dataclass(frozen=True)
class Voice:
    name: str              # hu_HU-anna-medium
    label: str
    gender: str
    onnx_sha256: str
    json_sha256: str

    def urls(self) -> list[tuple[str, str, str]]:
        speaker = self.name.split("-")[1]
        base = f"{VOICE_BASE}/{speaker}/medium/{self.name}"
        return [(base + ".onnx", self.name + ".onnx", self.onnx_sha256),
                (base + ".onnx.json", self.name + ".onnx.json", self.json_sha256)]


VOICES = {v.name: v for v in (
    Voice("hu_HU-anna-medium", "Anna", "female",
          "968c0c3a66cb667811242cc88653bff9247395fc7a0517fbeef7d8c08cdae62a",
          "ccf967d8db8018c9d8ffdb0edc8814ffcb6b75273bb0d84337317240f710283a"),
    Voice("hu_HU-berta-medium", "Berta", "female",
          "4eed05f767573b77fd2c07e6bccaa9b3c77089a55b9239c3099ecd3d17a59be3",
          "3fd75422fcb0da86d54391256607a08d1ee4fb70f031941197e4400b9067b603"),
    Voice("hu_HU-imre-medium", "Imre", "male",
          "af7d98e2031b4f00cf3693cafc47b0b5347f23c28cd6a5957a693f76d7202c2d",
          "bb9c31dd8429b1414d486e5d52d52f0790949c63bfaf1345075d42e23ad10c83"),
)}


class TTSError(Exception):
    pass


class Cancelled(TTSError):
    pass


def home() -> Path:
    return paths.data_dir() / "piper"


def binary() -> Path:
    return paths.profile_root() / "piper" / "piper" / ("piper.exe" if os.name == "nt" else "piper")


def voice_file(name: str) -> Path:
    return home() / "voices" / f"{name}.onnx"


def installed_voices() -> list[str]:
    return [n for n in VOICES if voice_file(n).exists()
            and voice_file(n).with_suffix(".onnx.json").exists()]


def ready() -> bool:
    return binary().exists() and bool(installed_voices())


# -- installing ---------------------------------------------------------------------------

Progress = Callable[[str, int, int], None]


def _download(url: str, target: Path, sha256: str, progress: Progress, label: str,
              stop: threading.Event) -> None:
    netpolicy.check_url(url)
    if not url.startswith("https://"):
        raise TTSError(f"refusing a non-https download: {url}")
    paths.ensure_dir(target.parent)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".part")
    digest = hashlib.sha256()
    try:
        request = urllib.request.Request(url, headers={"User-Agent": netpolicy.USER_AGENT})
        # The file first: it owns the descriptor even if the download can't start.
        with os.fdopen(fd, "wb") as out, \
                netpolicy.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            if total > MAX_DOWNLOAD_BYTES:
                raise TTSError(f"{target.name}: download too large")
            while chunk := response.read1(1 << 16):
                if stop.is_set():
                    raise Cancelled("cancelled")
                done += len(chunk)
                if done > MAX_DOWNLOAD_BYTES:
                    raise TTSError(f"{target.name}: download too large")
                out.write(chunk)
                digest.update(chunk)
                progress(label, done, total)
        if stop.is_set():
            raise Cancelled("cancelled")
        if digest.hexdigest() != sha256:
            raise TTSError(f"{target.name}: checksum mismatch; not used")
        os.replace(tmp, target)
    except (OSError, TimeoutError) as exc:
        raise TTSError(f"download of {target.name} failed: {exc}") from exc
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def sweep(now: float | None = None) -> None:
    """Remove what a download that died left behind: its part files (each attempt makes
    a new one) and a half-unpacked Piper."""
    now = time.time() if now is None else now
    for folder in (binary().parent.parent, home() / "voices"):
        try:
            leftovers = [p for p in folder.iterdir()
                         if p.name.startswith(".") and (p.name.endswith(".part")
                                                        or p.name.startswith(".piper-"))]
        except OSError:
            continue
        for path in leftovers:
            try:
                if now - path.lstat().st_mtime < STALE_AFTER:
                    continue                     # perhaps still being written
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink()
            except OSError:
                pass


def install(voices: list[str], progress: Progress = lambda *_: None,
            stop: threading.Event | None = None) -> None:
    """Download Piper (if missing) and the voices asked for. Runs on a worker thread."""
    stop = stop or threading.Event()
    unknown = [n for n in voices if n not in VOICES]
    if unknown:
        raise TTSError(f"no such Piper voice: {', '.join(unknown)} (Settings › Audio "
                       "lists the voices)")
    if not voices:
        raise TTSError("no voice chosen: tick one in Settings › Audio")
    root = paths.ensure_dir(binary().parent.parent)
    sweep()
    if not binary().exists():
        archive = root / PIPER_URL.rsplit("/", 1)[1]
        _download(PIPER_URL, archive, PIPER_SHA256, progress, "Piper", stop)
        staging = Path(tempfile.mkdtemp(dir=root, prefix=".piper-"))
        try:
            if stop.is_set():
                raise Cancelled("cancelled")
            if archive.suffix == ".zip":
                with zipfile.ZipFile(archive) as package:
                    for member in package.infolist():
                        if stop.is_set():
                            raise Cancelled("cancelled")
                        package.extract(member, staging)
            else:
                with tarfile.open(archive) as tar:
                    tar.extractall(staging, filter="data")
            if stop.is_set():
                raise Cancelled("cancelled")
            if not (staging / "piper" / binary().name).is_file():
                raise TTSError("The download didn't contain Piper.")
            if (root / "piper").exists():
                shutil.rmtree(root / "piper")
            os.replace(staging / "piper", root / "piper")
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            archive.unlink(missing_ok=True)
    for name in voices:
        v = VOICES[name]
        for url, filename, sha in v.urls():
            target = home() / "voices" / filename
            if not target.exists():
                _download(url, target, sha, progress, f"voice {v.label}", stop)


# -- rendering ------------------------------------------------------------------------------

def _environment() -> dict[str, str]:
    """Piper's environment: the app's own, sealed (no_telemetry), with its libraries' folder."""
    if os.name != "nt":
        return no_telemetry.child_environment(dict(os.environ,
                                                   LD_LIBRARY_PATH=str(binary().parent)))
    # A clean Windows install may have no Visual C++ runtime. Reuse the
    # DLLs shipped with Python and Qt, only for this process.
    import PySide6
    dirs = (str(Path(sys.executable).parent), str(Path(PySide6.__file__).parent))
    return no_telemetry.child_environment(dict(
        os.environ, PATH=os.pathsep.join((*dirs, os.environ.get("PATH", "")))))


def render(text: str, voice: str, target: Path, limit: float = RENDER_LIMIT,
           slower: float = 1.0) -> Path:
    """Speak `text` into a WAV file. Piper runs as a process killed after `limit` s.
    `slower` above 1 stretches the speech (1.4: clearly slower, still natural)."""
    if voice not in VOICES or not binary().exists() or not voice_file(voice).exists():
        raise TTSError("Piper or the voice isn't installed")
    paths.ensure_dir(target.parent)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tts-", suffix=".wav")
    os.close(fd)
    env = _environment()
    try:
        program = binary()
        model, output, cwd = str(voice_file(voice)), tmp, None
        if os.name == "nt":
            # Windows starts the process with Unicode paths, but Piper reads
            # its arguments in the system code page. Keep the account name
            # out of its data paths, including the default path to eSpeak.
            cwd = program.parent
            model, output = os.path.relpath(model, cwd), os.path.relpath(tmp, cwd)
        command = [str(program), "--model", model, "--output_file", output]
        if cwd is not None:
            command += ["--espeak_data", "espeak-ng-data"]
        if slower != 1.0:
            command += ["--length_scale", f"{slower:g}"]
        done = proc.run(
            command,
            timeout=limit, input=text.encode("utf-8"), env=env, cwd=cwd)
        if done.returncode != 0 or os.path.getsize(tmp) < 1000:
            error = done.stderr.decode(errors="replace")[-300:] or f"exit code {done.returncode}"
            raise TTSError(f"Piper failed: {error}")
        os.replace(tmp, target)
        return target
    except proc.TimedOut as exc:
        raise TTSError(f"Piper took longer than {limit:g} s") from exc
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
