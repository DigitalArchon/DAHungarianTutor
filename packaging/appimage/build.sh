#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
# Build DAHungarianTutor as a single-file AppImage:
#   dist/DAHungarianTutor-<version>-x86_64.AppImage  (+ .sha256)
#
# Runs on any x86_64 Linux with bash, curl, sha256sum, file and objdump.
# Downloads (HTTPS only, each checked against a pinned checksum) are cached in
# build/appimage/cache, so a rebuild after a code change is quick.
#
# What goes in:
#   - a relocatable CPython 3.12 (python-appimage, glibc 2.28), less the parts
#     the app never loads (Tk, readline, gdbm, curses, crypt) and the libraries
#     only they use;
#   - the app and its dependencies, each wheel pinned by hash
#     (requirements.txt, written from uv.lock by lock.sh);
#   - of PySide6-Addons, only QtMultimedia and its FFmpeg backend (to play the
#     words' recordings): the rest of Addons is hundreds of megabytes the app
#     never loads;
#   - the X11 helper libraries Qt's xcb plugin needs and many systems lack,
#     from Debian 11, built for an old glibc;
#   - the licences of all of it, in usr/share/licenses/dateacher: DAHungarianTutor's
#     own, CREDITS.md (docs/credits.md: which data files are under which licence),
#     THIRD-PARTY-NOTICES.md (each component, its version, its licence and
#     where its source is) with the licence texts, and the copyright file of
#     each Debian package taken.
#
# The build is reproducible: the same commit gives the same AppImage, byte for
# byte, whoever builds it and wherever the checkout is. Every input is pinned
# by checksum; every file's time is the last commit's (SOURCE_DATE_EPOCH) and
# its owner root; nothing inside names the folder it was built in, and the
# commit is named in it (`DAHungarianTutor.AppImage --version`). Nothing of the
# builder's own setup goes in: Python runs isolated (-I), pip reads no
# configuration, and the smoke test runs in an environment of its own (no
# session bus, sound server, input method or home folder of the builder's).
# verify-reproducible.sh builds a commit twice, in two places, and compares.
set -euo pipefail
umask 022

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
BUILD="$REPO/build/appimage"
CACHE="${DAT_BUILD_CACHE:-$BUILD/cache}"   # downloads only; sharing it changes nothing
APPDIR="$BUILD/DAHungarianTutor.AppDir"
DIST="${DIST:-$REPO/dist}"
LICENCES="$APPDIR/usr/share/licenses/dateacher"

# Everything that goes in is read from the commit, not the working tree: an
# uncommitted edit (to the launcher, a dependency, the version) must not ride along
# into an AppImage that claims to be that commit.
SRC="$BUILD/src"
mkdir -p "$BUILD"
rm -rf "$SRC" && mkdir -p "$SRC"
git -C "$REPO" archive --format=tar HEAD | tar -x -C "$SRC"
PKG="$SRC/packaging/appimage"
COMMIT="$(git -C "$REPO" rev-parse HEAD)"
# The commit, for `dahungariantutor --version`: the one file the package gets that the
# commit doesn't hold (resources/* is package data).
printf '%s\n' "$COMMIT" > "$SRC/src/dateacher/resources/commit.txt"

VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$SRC/pyproject.toml" | head -1)"
OUTPUT="$DIST/DAHungarianTutor-$VERSION-x86_64.AppImage"

PYTHON_APPIMAGE="python3.12.15-cp312-cp312-manylinux_2_28_x86_64.AppImage"
PYTHON_URL="https://github.com/niess/python-appimage/releases/download/python3.12/$PYTHON_APPIMAGE"
PYTHON_SHA256="929ce69b45955bfc74af81fd65a65c3ad240593c99b3574466a94ebf0f987ebf"
# Tagged releases, never "continuous": that moves under a build.
APPIMAGETOOL="appimagetool-1.9.1-x86_64.AppImage"
APPIMAGETOOL_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"
APPIMAGETOOL_SHA256="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
RUNTIME="runtime-20251108-x86_64"
RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
RUNTIME_SHA256="2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"

REQUIREMENTS="$PKG/requirements.txt"
BUILD_REQUIREMENTS="$PKG/build-requirements.txt"

# Debian 11's packages: from its pool while it keeps them, otherwise from
# snapshot.debian.org, which keeps every file Debian has published, by its sha1.
# Either way the file must have the sha256 here.
DEBIAN_POOL="https://deb.debian.org/debian/pool/main"
SNAPSHOT="https://snapshot.debian.org/file"
DEBIAN_LIBS=(
    # path in the pool                                              sha256                                                           sha1 (snapshot)
    "x/xcb-util-cursor/libxcb-cursor0_0.1.1-4_amd64.deb             bab731cd0143303f77461dd0a03ad20807bd3d767d5d6af6a11ff99c3b7aeac3 e437d2d76cef5ea81281e4459b554f8470a4b3c0"
    "x/xcb-util-wm/libxcb-icccm4_0.4.1-1.1_amd64.deb                f323194cb04cd4e5ae064fafec39db6dcf8a431cbd65a0bc53fa6c359862d8ff e560263e55e6335671a0c902bb45b4f042130cd0"
    "x/xcb-util-image/libxcb-image0_0.4.0-1+b3_amd64.deb            36a381bb18c9f349a53457c66b3d1825631f3e50c4f6c12326cf05257302172d 45745753ea50a2e0b10c63bd5565858df1ec95f3"
    "x/xcb-util-keysyms/libxcb-keysyms1_0.4.0-1+b2_amd64.deb        aed1436db9a3e63b10d00c4ed16248b5c82b5dd2963a83a761f406af65eb4b49 f7bd77164c1f5336d3591c4e20c202b3f7dce086"
    "x/xcb-util-renderutil/libxcb-render-util0_0.3.9-1+b1_amd64.deb be4b38a63e65c84e2f1322f044d05a9baa677e0f3dc68b742a0a109a3ff40ae9 3f5015eda3339c1b90c5359c47eb80476286bbd8"
    "x/xcb-util/libxcb-util1_0.4.0-1+b1_amd64.deb                   4c48af51fb2ac1be0490067e7450aeda27bf6c6c395165de02199eee4835336f 4049f832a1452632f6d3694fe1fbc2d10a7d15cb"
    "libx/libxkbcommon/libxkbcommon0_1.0.3-2_amd64.deb              d74d0b9f0a6641b44c279644c7ac627fa7a9b92350b7c6ff37da94352885bcfc 762af77d3dc2c599425c37f7866a6162c76fc390"
    "libx/libxkbcommon/libxkbcommon-x11-0_1.0.3-2_amd64.deb         c786f80d1a5405e96167ebbebdd7d100b356c0a3ae0f87fb6f65f05f2e723f72 b186ee30165c3a662f83618fe356dd10c2bceecc"
    "libx/libxcb/libxcb-xkb1_1.14-3_amd64.deb                       91d9359576312d2d868114b49d4fddeb264542fe98d5dbb7bd0b7f61cec86562 7ed331a8a8d7895d1648e9ff3264696deb388bbb"
)

# Hunspell and the Magyar Ispell dictionary (spelling and morphology checks of
# AI-written exercises). The library from Debian 11, the dictionary from
# LibreOffice's repository at a fixed commit (Magyar Ispell 1.9, MPL 2.0 / LGPL 3+).
HUNSPELL_DEB="h/hunspell/libhunspell-1.7-0_1.7.0-3_amd64.deb"
HUNSPELL_DEB_SHA256="3bda58a7223db3e7cacf5e8ad124312334d2497741b2bdab97e88442b8eaced1"
HUNSPELL_DEB_SHA1="23b988e2af46b5d1fd11ef8c6a79d5b9233be3a6"
HU_DICT_BASE="https://raw.githubusercontent.com/LibreOffice/dictionaries/74b6ae2a2df22fd9d6e253f0391ac3a67cb7b3f8/hu_HU"
HU_DICT_FILES=(
    "hu_HU.aff          f3a2748dd535cfde2142ab17d0f7f8e4787b03fb25a60829c69ac8d493db4802"
    "hu_HU.dic          97293d670ad4a3b8e7eebef7e25c6e8e939b914c64b6b4672b2bf416b768f990"
    "README_hu_HU.txt   52b17fc3d53b6935eab747a71894507d702f7f0fde379c819c16cc803005fc84"
)

# The oldest glibc the AppImage runs on (PySide6 6.10+ is built for 2.34).
GLIBC_FLOOR="2.34"

log() { printf '\n==> %s\n' "$*"; }

if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
    SOURCE_DATE_EPOCH="$(git -C "$REPO" log -1 --format=%ct 2>/dev/null)" || {
        echo "not a git checkout: set SOURCE_DATE_EPOCH" >&2
        exit 1
    }
fi
export SOURCE_DATE_EPOCH
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1
export TZ=UTC LC_ALL=C.UTF-8

fetch() {  # fetch <url> <file> <sha256>
    local url="$1" file="$2" sum="$3"
    if [ ! -f "$file" ]; then
        curl --proto '=https' --tlsv1.2 -fL --retry 3 -o "$file.part" "$url"
        mv "$file.part" "$file"
    fi
    if ! echo "$sum  $file" | sha256sum -c --quiet -; then
        echo "checksum mismatch for $file (from $url)" >&2
        rm -f "$file"
        exit 1
    fi
}

fetch_any() {  # fetch_any <file> <sha256> <url>...: from the first address that has it
    local file="$1" sum="$2" url
    shift 2
    if [ -f "$file" ] && echo "$sum  $file" | sha256sum -c --quiet - 2>/dev/null; then
        return 0
    fi
    rm -f "$file"
    for url in "$@"; do
        if curl --proto '=https' --tlsv1.2 -fL --retry 3 -o "$file.part" "$url"; then
            mv "$file.part" "$file"
            if echo "$sum  $file" | sha256sum -c --quiet - 2>/dev/null; then
                return 0
            fi
            echo "the file from $url isn't the one pinned; trying the next address" >&2
            rm -f "$file"
        else
            rm -f "$file.part"
            echo "$url couldn't be fetched; trying the next address" >&2
        fi
    done
    echo "no address gave $(basename "$file") with its pinned sum $sum" >&2
    exit 1
}

mkdir -p "$BUILD" "$CACHE" "$DIST"
rm -rf "$APPDIR"

log "Python base"
fetch "$PYTHON_URL" "$CACHE/$PYTHON_APPIMAGE" "$PYTHON_SHA256"
chmod +x "$CACHE/$PYTHON_APPIMAGE"
(cd "$BUILD" && rm -rf squashfs-root && "$CACHE/$PYTHON_APPIMAGE" --appimage-extract >/dev/null)
mv "$BUILD/squashfs-root" "$APPDIR"
rm -f "$APPDIR"/AppRun "$APPDIR"/*.desktop "$APPDIR"/*.png "$APPDIR"/.DirIcon
rm -rf "$APPDIR/usr/share/applications" "$APPDIR/usr/share/metainfo" "$APPDIR/usr/share/icons"
PYTHON="$APPDIR/opt/python3.12/bin/python3.12"
# Isolated (-I: no PYTHON* settings, user site-packages or current folder on the
# path), and writing no bytecode of its own (-B: compileall below does that).
PY=("$PYTHON" -I -B)

log "The app and its dependencies"
# pip reads no configuration file (PIP_CONFIG_FILE=/dev/null) and, isolated, none
# of the builder's PIP_* settings: another index, a proxy or options of the
# builder's must not shape the build (the hashes would still be checked).
export PYTHONNOUSERSITE=1 PIP_CONFIG_FILE=/dev/null
unset PYTHONHOME PYTHONPATH
# --no-compile: pip's .pyc files would record where they were built.
PIP=("${PY[@]}" -m pip --isolated --disable-pip-version-check install --quiet
     --no-warn-script-location --no-compile --cache-dir "$CACHE/pip")
"${PIP[@]}" --require-hashes --only-binary=:all: --no-deps -r "$REQUIREMENTS"
"${PIP[@]}" --require-hashes --only-binary=:all: --no-deps -r "$BUILD_REQUIREMENTS"
"${PIP[@]}" --no-deps --no-build-isolation "$SRC"
rm -rf "$SRC/build" "$SRC"/src/*.egg-info
# secretstorage and jeepney by name: keyring swallows their ImportError and would
# quietly find no keyring at all.
"${PY[@]}" -c "import dateacher.gui.app, PySide6.QtMultimedia, fsrs, zstandard, tomli_w, \
anthropic, keyring, secretstorage, jeepney, yaml, dateacher.courses.catchbudapest, pypdf"
SITE="$("${PY[@]}" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
STDLIB="$("${PY[@]}" -c 'import sysconfig; print(sysconfig.get_paths()["stdlib"])')"
# No telemetry code goes in: none of the packages that send it (the app's no_telemetry
# module names them), under its own name or inside another's.
"${PY[@]}" "$PKG/no_telemetry_check.py" "$SITE"
# One version, in the two places it is written (pyproject.toml and
# dateacher/__init__.py), and the commit beside it: `--version` says what was built.
said="$("${PY[@]}" -m dateacher --version)"
if [ "$said" != "DAHungarianTutor $VERSION (commit $COMMIT)" ]; then
    echo "pyproject.toml says $VERSION and the commit is $COMMIT, but" >&2
    echo "dahungariantutor --version says: $said" >&2
    exit 1
fi

log "Trimming what the app never loads"
QT="$SITE/PySide6"
# Of PySide6-Addons, keep QtMultimedia and the FFmpeg backend it plays audio with.
"${PY[@]}" - "$SITE" <<'TRIM'
import csv, pathlib, re, sys

site = pathlib.Path(sys.argv[1])
keep = re.compile(r"PySide6/(QtMultimedia\.abi3\.so|Qt/lib/libQt6Multimedia\.so\.6"
                  r"|Qt/lib/lib(av|sw)\w+\.so[.\d]*|Qt/lib/libQt6FFmpegStub-[\w-]+\.so[.\d]*"
                  r"|Qt/plugins/multimedia/.*)$")
record = next(site.glob("pyside6_addons-*.dist-info")) / "RECORD"
rows = list(csv.reader(record.open(newline="")))
kept, removed = [], 0
for row in rows:
    path = site / row[0]
    if keep.match(row[0]) or ".dist-info/" in row[0]:
        kept.append(row)
    elif path.is_file() or path.is_symlink():
        path.unlink()
        removed += 1
with record.open("w", newline="") as handle:
    csv.writer(handle, lineterminator="\n").writerows(kept)
print(f"  PySide6-Addons: kept {len(kept)} files, removed {removed}")
TRIM
# Developer tools, headers, QML modules and Python bindings the app doesn't
# import. The Qml/Quick *libraries* stay: the FFmpeg plugin links them.
rm -rf "$QT"/{include,typesystems,glue,scripts,examples,doc,qml} \
       "$QT"/{assistant,designer,linguist,lrelease,lupdate,qmlformat,qmllint,qmlls,balsam,balsamui} \
       "$QT"/Qt/libexec "$QT"/Qt/qml "$QT"/Qt/plugins/designer "$QT"/Qt/plugins/qmltooling \
       "$QT"/Qt/plugins/qmllint "$QT"/Qt/metatypes
# Plugins for what was trimmed or a desktop never uses: PDF as an image format,
# the on-screen keyboard, and eglfs (fullscreen embedded displays, no desktop).
rm -f "$QT"/Qt/plugins/imageformats/libqpdf.so \
      "$QT"/Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so
rm -rf "$QT"/Qt/plugins/egldeviceintegrations
rm -f "$QT"/QtQml*.abi3.so "$QT"/QtQuick*.abi3.so "$QT"/QtDesigner*.abi3.so \
      "$QT"/QtUiTools*.abi3.so "$QT"/QtHelp*.abi3.so "$QT"/QtTest*.abi3.so "$QT"/*.pyi
find "$QT" -depth -type d -empty -delete
# Everything left must still link: every Qt library or plugin a kept one needs
# must still be there. (System libraries are the host's to provide.)
QTLIB="$QT/Qt/lib"
missing="$(find "$QT" -name '*.so*' -type f | while read -r so; do
    objdump -p "$so" 2>/dev/null | awk '/NEEDED/ {print $2}' \
        | { grep -E '^lib(Qt6|pyside6|shiboken6|av|sw)' || true; } | while read -r lib; do
            [ -e "$QTLIB/$lib" ] || [ -e "$QT/$lib" ] || [ -e "$SITE/shiboken6/$lib" ] \
                || echo "$(basename "$so") needs $lib"
        done
done | sort -u)"
if [ -n "$missing" ]; then
    echo "trimmed too much:" >&2
    echo "$missing" >&2
    exit 1
fi
"${PY[@]}" -m pip --isolated uninstall --quiet --yes pip setuptools wheel 2>/dev/null || true
# Parts of the Python base the app never imports, with the libraries only they
# use: readline and gdbm are GPL, crypt's libxcrypt is LGPL, and Tk is a toolkit
# the app doesn't use. Fewer licences to carry, and about 8 MB less.
rm -f "$STDLIB"/lib-dynload/{readline,_gdbm,_dbm,_crypt,_curses,_curses_panel,_tkinter}.cpython-*.so
rm -f "$APPDIR"/usr/lib/{libreadline,libgdbm,libgdbm_compat,libcrypt,libncursesw,libpanelw,libtinfo,libtcl8.6,libtk8.6,libXft,libXrender}.so*
rm -rf "$APPDIR/usr/share/tcltk" "$STDLIB"/{tkinter,idlelib,turtledemo,turtle.py}
# The base's usr/bin links to pip, gone now.
find "$APPDIR/usr/bin" -xtype l -delete

log "Leaving out where it was built"
BIN="$APPDIR/opt/python3.12/bin"
for script in "$BIN"/*; do
    if [ -f "$script" ] && [ ! -L "$script" ] && head -c 2 "$script" | grep -q '#!' \
            && grep -qF "$APPDIR" "$script"; then
        rm -f "$script"
        name="$(basename "$script")"
        sed -i "\|/bin/$name,|d" "$SITE"/*.dist-info/RECORD
    fi
done
for record in "$SITE"/*.dist-info/direct_url.json; do
    [ -e "$record" ] || continue
    sed -i '\|direct_url.json,|d' "$(dirname "$record")/RECORD"
    rm -f "$record"
done
find "$APPDIR" -name "__pycache__" -type d -prune -exec rm -rf {} +
# Compiled here, hash-checked rather than timestamped: the AppImage is
# read-only, so a module without its .pyc would be compiled on every launch.
"${PY[@]}" -m compileall -q --invalidation-mode unchecked-hash \
    -s "$APPDIR" -p / "$STDLIB" >/dev/null
[ -f "$SITE/dateacher/gui/__pycache__/app.cpython-312.pyc" ] \
    || { echo "site-packages ($SITE) wasn't compiled with the standard library" >&2; exit 1; }

log "Smoke test"
# The real windows, offscreen, with a data folder of its own: an import check
# alone would miss a trimmed library or a stylesheet left out of the package.
# Nothing of whoever builds it: an empty environment but for its own home, data
# and runtime folders, no session bus, sound server or input method, and a null
# keyring (a locked one would wait for a password).
SMOKE_HOME="$BUILD/smoke-home"
rm -rf "$SMOKE_HOME" && mkdir -p "$SMOKE_HOME/run" && chmod 700 "$SMOKE_HOME/run"
ISOLATED=(env -i PATH=/usr/bin:/bin HOME="$SMOKE_HOME" LANG=C.UTF-8 LC_ALL=C.UTF-8 TZ=UTC
          XDG_DATA_HOME="$SMOKE_HOME/data" XDG_CONFIG_HOME="$SMOKE_HOME/config"
          XDG_CACHE_HOME="$SMOKE_HOME/cache" XDG_RUNTIME_DIR="$SMOKE_HOME/run"
          DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent/dateacher-build-bus
          PULSE_SERVER="unix:$SMOKE_HOME/run/no-pulseaudio"
          PIPEWIRE_REMOTE="$SMOKE_HOME/run/no-pipewire"
          QT_QPA_PLATFORM=offscreen QT_IM_MODULE=compose
          PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring)
"${ISOLATED[@]}" LD_LIBRARY_PATH="$APPDIR/usr/lib/x11" "${PY[@]}" - "$SRC/tests/data/tone.mp3" <<'SMOKE'
import sys
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from dateacher import config, db
from dateacher.gui import theme
from dateacher.gui.alphabet_window import letters
from dateacher.grammar import syllabus
from dateacher.gui.app import Controller

assert '@' not in theme.stylesheet() and len(theme.stylesheet()) > 2000
cards = letters()
assert len(cards) == 44 and all(c.name_audio.is_file() and c.word_audio.is_file() for c in cards)
app = QApplication(['DAHungarianTutor'])
from dateacher.gui.desktop import Desktop
c = Controller(app, config.Config(), db.connect(), desktop=Desktop(start_service=False),
               start_factory=False)
# The syllabus is packaged and synced: as many points as it has (and it has plenty).
points = db.connect().execute("SELECT count(*) FROM grammar_points").fetchone()[0]
assert points == len(syllabus.load()) >= 30, points
c.show_words()
c.show_import()
# Decks' recordings are MP3. Qt's list of supported formats leaves MP3 out
# although its FFmpeg plays it, so the check is to play one.
player, out = QMediaPlayer(), QAudioOutput()
out.setVolume(0.0)
player.setAudioOutput(out)
statuses = []
player.mediaStatusChanged.connect(lambda s: statuses.append(s))
player.setSource(QUrl.fromLocalFile(sys.argv[1]))
QTimer.singleShot(3000, app.quit)
player.mediaStatusChanged.connect(
    lambda s: s == QMediaPlayer.MediaStatus.LoadedMedia and QTimer.singleShot(0, app.quit))
app.exec()
assert QMediaPlayer.MediaStatus.LoadedMedia in statuses, f'MP3 not loaded: {statuses}'
print('  windows build; an MP3 loads')
SMOKE
rm -rf "$SMOKE_HOME"

log "X11 helper libraries (Debian 11)"
X11LIB="$APPDIR/usr/lib/x11"
mkdir -p "$X11LIB" "$CACHE/debs"
unpack_deb() {
    "$PYTHON" -I -c '
import io, sys, tarfile
deb, into = sys.argv[1], sys.argv[2]
data = open(deb, "rb").read()
if data[:8] != b"!<arch>\n":
    sys.exit(deb + " is not a .deb")
at = 8
while at + 60 <= len(data):
    name = data[at:at + 16].decode("ascii").strip().rstrip("/")
    size = int(data[at + 48:at + 58].decode("ascii"))
    if name.startswith("data.tar"):
        with tarfile.open(fileobj=io.BytesIO(data[at + 60:at + 60 + size])) as tar:
            tar.extractall(into, filter="tar")
        sys.exit(0)
    at += 60 + size + (size & 1)
sys.exit(deb + ": no data.tar in it")
' "$1" "$2"
}
copyright_of() {  # copyright_of <package>: its Debian copyright file, beside the notices
    install -D -m 644 "$CACHE/debs/x/usr/share/doc/$1/copyright" "$LICENCES/debian/$1/copyright"
}
for entry in "${DEBIAN_LIBS[@]}"; do
    read -r path sum sha1 <<<"$entry"
    deb="$CACHE/debs/$(basename "$path")"
    fetch_any "$deb" "$sum" "$DEBIAN_POOL/$path" "$SNAPSHOT/$sha1"
    rm -rf "$CACHE/debs/x" && unpack_deb "$deb" "$CACHE/debs/x"
    cp -a "$CACHE"/debs/x/usr/lib/x86_64-linux-gnu/*.so.* "$X11LIB/"
    copyright_of "$(basename "$path" | cut -d_ -f1)"
done
rm -rf "$CACHE/debs/x"

log "Hunspell and the Hungarian dictionary"
mkdir -p "$APPDIR/usr/lib/hunspell" "$APPDIR/usr/share/hunspell" "$CACHE/hunspell"
fetch_any "$CACHE/debs/$(basename "$HUNSPELL_DEB")" "$HUNSPELL_DEB_SHA256" \
    "$DEBIAN_POOL/$HUNSPELL_DEB" "$SNAPSHOT/$HUNSPELL_DEB_SHA1"
rm -rf "$CACHE/debs/x" && unpack_deb "$CACHE/debs/$(basename "$HUNSPELL_DEB")" "$CACHE/debs/x"
cp "$CACHE/debs/x/usr/lib/x86_64-linux-gnu/libhunspell-1.7.so.0.0.1" \
   "$APPDIR/usr/lib/hunspell/libhunspell-1.7.so.0"
copyright_of libhunspell-1.7-0
rm -rf "$CACHE/debs/x"
for entry in "${HU_DICT_FILES[@]}"; do
    read -r name sum <<<"$entry"
    fetch "$HU_DICT_BASE/$name" "$CACHE/hunspell/$name" "$sum"
    cp "$CACHE/hunspell/$name" "$APPDIR/usr/share/hunspell/$name"
done
# The dictionary's README points to its licences as COPYING.MPL and COPYING.LGPL
# (LibreOffice's names): there they are, beside it.
install -m 644 "$PKG/licenses/MPL-2.0.txt" "$APPDIR/usr/share/hunspell/COPYING.MPL"
install -m 644 "$PKG/licenses/LGPL-3.0.txt" "$APPDIR/usr/share/hunspell/COPYING.LGPL"
DATEACHER_HUNSPELL_LIB="$APPDIR/usr/lib/hunspell/libhunspell-1.7.so.0" \
DATEACHER_HUNSPELL_DICT="$APPDIR/usr/share/hunspell/hu_HU" "${PY[@]}" -c "
from dateacher.grammar import morph
h = morph.checker()
assert h is not None, 'Hunspell did not load'
assert h.spell('kórházban') and not h.spell('korhazban')
assert any('is:INE' in a for a in h.analyze('kórházban'))
print('  Hunspell spells and analyses Hungarian')
"

log "Licences and third-party notices"
mkdir -p "$LICENCES/texts"
install -m 644 "$SRC/LICENSE" "$LICENCES/LICENSE"
install -m 644 "$SRC/docs/credits.md" "$LICENCES/CREDITS.md"
install -m 644 "$PKG"/licenses/*.txt "$LICENCES/texts/"
install -m 644 "$SRC/LICENSE" "$LICENCES/texts/GPL-3.0.txt"
cp -r "$PKG/licenses/runtime" "$LICENCES/runtime"
"${PY[@]}" "$PKG/notices.py" "$PKG/THIRD-PARTY-NOTICES.md" "$LICENCES/THIRD-PARTY-NOTICES.md" \
    "$VERSION" "$COMMIT"

log "Launcher, desktop entry, icon"
if ! head -c 256 "$SRC/packaging/dateacher.svg" | grep -qF '<svg'; then
    echo "packaging/dateacher.svg: <svg> must start in the first 256 bytes" >&2
    exit 1
fi
install -m 755 "$PKG/AppRun" "$APPDIR/AppRun"
cp "$SRC/packaging/dateacher.svg" "$APPDIR/dateacher.svg"
ln -sf dateacher.svg "$APPDIR/.DirIcon"
mkdir -p "$APPDIR/usr/share/icons/hicolor/scalable/apps"
cp "$SRC/packaging/dateacher.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/"
grep -v '^#' "$SRC/dateacher.desktop" \
    > "$APPDIR/dateacher.desktop"
echo "Icon=dateacher" >> "$APPDIR/dateacher.desktop"
echo "X-AppImage-Version=$VERSION" >> "$APPDIR/dateacher.desktop"

log "Checking the result"
floor="$(find "$APPDIR" -type f \( -name '*.so*' -o -perm -u+x \) -exec sh -c \
    'file -b "$1" | grep -q ELF && objdump -T "$1" 2>/dev/null' _ {} \; \
    | grep -o 'GLIBC_[0-9][0-9.]*' | sed 's/GLIBC_//' | sort -uV | tail -1)"
echo "highest glibc symbol needed: $floor"
if [ "$(printf '%s\n%s\n' "$floor" "$GLIBC_FLOOR" | sort -V | tail -1)" != "$GLIBC_FLOOR" ]; then
    echo "something inside needs glibc $floor, above the $GLIBC_FLOOR floor" >&2
    exit 1
fi
missing="$(LD_LIBRARY_PATH="$X11LIB" ldd "$QT/Qt/plugins/platforms/libqxcb.so" | grep 'not found' || true)"
if [ -n "$missing" ]; then
    echo "the xcb plugin can't resolve: $missing" >&2
    exit 1
fi
# What the Python base kept must still find every library it links.
missing="$(find "$APPDIR/usr/lib" "$STDLIB/lib-dynload" -maxdepth 1 -name '*.so*' -type f \
    -exec ldd {} \; 2>/dev/null | grep 'not found' || true)"
if [ -n "$missing" ]; then
    echo "the Python base can't resolve: $missing" >&2
    exit 1
fi
"$PKG/check-x11-libs.sh" "$APPDIR"
# The launcher itself, in an empty environment, says what this is, and leaves
# nothing behind in the AppDir (every module is compiled already).
touch "$BUILD/before-launch"
said="$(env -i PATH=/usr/bin:/bin HOME=/nonexistent "$APPDIR/AppRun" --version)"
if [ "$said" != "DAHungarianTutor $VERSION (commit $COMMIT)" ]; then
    echo "AppRun --version says: $said" >&2
    exit 1
fi
if written="$(find "$APPDIR" -newer "$BUILD/before-launch" | grep .)"; then
    echo "running AppRun wrote into the AppDir:" >&2
    echo "$written" >&2
    exit 1
fi
rm -f "$BUILD/before-launch"
echo "  AppRun --version: $said"

log "Packing"
if leaked="$(grep -rlF "$REPO" "$APPDIR")"; then
    echo "these name the folder the build ran in:" >&2
    echo "$leaked" >&2
    exit 1
fi
chmod -R u+rw,go-w,a+rX "$APPDIR"
find "$APPDIR" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
fetch "$APPIMAGETOOL_URL" "$CACHE/$APPIMAGETOOL" "$APPIMAGETOOL_SHA256"
fetch "$RUNTIME_URL" "$CACHE/$RUNTIME" "$RUNTIME_SHA256"
chmod +x "$CACHE/$APPIMAGETOOL"
rm -f "$OUTPUT"
ARCH=x86_64 VERSION="$VERSION" APPIMAGE_EXTRACT_AND_RUN=1 "$CACHE/$APPIMAGETOOL" \
    --no-appstream --runtime-file "$CACHE/$RUNTIME" \
    --mksquashfs-opt -all-root --mksquashfs-opt -no-xattrs \
    "$APPDIR" "$OUTPUT" >/dev/null
touch -d "@$SOURCE_DATE_EPOCH" "$OUTPUT"
rm -rf "$SRC"
(cd "$DIST" && sha256sum "$(basename "$OUTPUT")" > "$(basename "$OUTPUT").sha256")
echo
echo "Built $OUTPUT ($(du -h "$OUTPUT" | cut -f1))"
cat "$OUTPUT.sha256"
