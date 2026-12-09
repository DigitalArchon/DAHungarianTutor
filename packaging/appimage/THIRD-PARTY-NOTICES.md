<!-- SPDX-FileCopyrightText: 2026 Digital Archon -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Third-party software in the DAHungarianTutor AppImage

This is DAHungarianTutor @VERSION@, built from commit `@COMMIT@`. DAHungarianTutor's code is
licensed under the GNU General Public License, version 3 or later (`LICENSE`,
beside this file). Its source is that commit of DAHungarianTutor's repository,
<https://github.com/DigitalArchon/DAHungarianTutor>. Which of its data files (the deck,
its recordings, the FSI course, the word tables) is under which licence is in
`CREDITS.md`, beside this file.

The AppImage also contains the software listed below. Each part keeps its own
licence, and nothing in DAHungarianTutor's licence changes those terms. Paths are
inside the AppImage: run it with `--appimage-extract` to see them. A path
starting `texts/` is in `usr/share/licenses/dateacher/texts/`, which holds the
licence texts the components don't carry themselves; one starting `debian/` or
`runtime/` is in `usr/share/licenses/dateacher/` too.

## Qt and Qt for Python

PySide6-Essentials 6.11.2 and shiboken6 6.11.2, which contain Qt 6.11.2, are in
`opt/python3.12/lib/python3.12/site-packages/PySide6` and `shiboken6`,
unmodified, less what DAHungarianTutor never loads: the developer tools and headers,
QML's modules, the Python bindings of QML, Quick, Designer, UiTools, Help and
Test, the type stubs, and the PDF image format, on-screen keyboard and eglfs
plugins. They are used under the GNU Lesser General Public License, version 3
(`texts/LGPL-3.0.txt`, which adds to `texts/GPL-3.0.txt`).

- **Source:** Qt 6.11.2 at <https://download.qt.io/archive/qt/6.11/6.11.2/single/>
  and Qt for Python 6.11.2 at
  <https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.11.2-src/>
  (also tag `v6.11.2` of <https://code.qt.io/cgit/pyside/pyside-setup.git>).
- **Replacing them:** extract the AppImage, put your own build of these
  libraries in place of the bundled ones, and run `AppRun` from the extracted
  folder (or pack it again with appimagetool).
- **Qt's own third-party code** (image formats, fonts, text shaping and so on)
  is listed, with its licences, at
  <https://doc.qt.io/qt-6.11/licenses-used-in-qt.html>.

Of PySide6-Addons 6.11.2, only Qt Multimedia is kept (`QtMultimedia.abi3.so`,
`Qt/lib/libQt6Multimedia.so.6`, `Qt/plugins/multimedia/libffmpegmediaplugin.so`),
to play the words' and sentences' recordings, under the same licence and from
the same sources as above.

## FFmpeg

Qt Multimedia plays recordings with FFmpeg 7.1.5, as built and shipped by The Qt
Company in PySide6-Addons 6.11.2: `libavcodec.so.61`, `libavformat.so.61`,
`libavutil.so.59`, `libswresample.so.5` and `libswscale.so.8`, with Qt's
`libQt6FFmpegStub-*` loaders, in `Qt/lib` beside the Qt libraries. FFmpeg is
licensed under the GNU Lesser General Public License, version 2.1 or later
(`texts/LGPL-2.1.txt`); this build uses no GPL parts.

- **Source:** FFmpeg 7.1.5 at <https://ffmpeg.org/releases/> (and
  <https://git.ffmpeg.org/ffmpeg.git>); how Qt configures it is in Qt
  Multimedia's source, above.
- **Replacing it:** as with Qt, extract the AppImage and put your own build of
  these libraries in their place.

## The Python runtime

CPython 3.12.15, the relocatable build of python-appimage
(<https://github.com/niess/python-appimage>, `manylinux_2_28`), in
`opt/python3.12`, less the modules DAHungarianTutor never imports (Tk, readline, gdbm,
curses, crypt) and the libraries only they use. Its licence, the Python
Software Foundation License, and the notices of the code it includes are in
`opt/python3.12/lib/python3.12/LICENSE.txt`.

It brings these libraries, in `usr/lib`:

| Library | Version | Licence | Licence text |
|---|---|---|---|
| OpenSSL (libssl, libcrypto) | 1.1.1k | OpenSSL License and original SSLeay License | `texts/OpenSSL-1.1.1.txt` |
| bzip2 (libbz2) | 1.0.6 | bzip2 License (BSD-style) | `texts/bzip2-1.0.6.txt` |
| libffi | 3.1 | MIT | `texts/libffi-3.1.txt` |
| XZ Utils (liblzma) | 5.2.4 | Public domain | none needed |
| SQLite (libsqlite3) | 3.53.4 | Public domain | none needed |

This product includes software developed by the OpenSSL Project for use in
the OpenSSL Toolkit (<http://www.openssl.org/>).

This product includes cryptographic software written by Eric Young
(eay@cryptsoft.com).

`opt/_internal/certs.pem` is a link to certifi's copy of Mozilla's CA
certificate list, under the Mozilla Public License 2.0 (certifi, below).

## Hunspell and the Hungarian dictionary

DAHungarianTutor checks the spelling and the grammar of AI-written exercises with
Hunspell and the Magyar Ispell dictionary.

- **libhunspell 1.7.0** (`usr/lib/hunspell/libhunspell-1.7.so.0`), taken
  unmodified from Debian 11's package `libhunspell-1.7-0` 1.7.0-3. It is under
  the Mozilla Public License 1.1, the GNU General Public License 2.0 or the GNU
  Lesser General Public License 2.1, at your choice: the package's copyright
  file, with the MPL 1.1's text, is `debian/libhunspell-1.7-0/copyright`, and
  the other two are `texts/GPL-2.0.txt` and `texts/LGPL-2.1.txt`. **Source:**
  Debian's source package `hunspell` 1.7.0-3, at
  <https://snapshot.debian.org/package/hunspell/1.7.0-3/> (Hunspell's own
  release, <https://github.com/hunspell/hunspell/releases/tag/v1.7.0>, with
  Debian's patches).
- **Magyar Ispell 1.9** (`usr/share/hunspell/hu_HU.aff`, `hu_HU.dic` and
  `README_hu_HU.txt`), by László Németh and Ferenc Godó, unmodified from
  LibreOffice's dictionaries at commit
  `74b6ae2a2df22fd9d6e253f0391ac3a67cb7b3f8`
  (<https://github.com/LibreOffice/dictionaries/tree/74b6ae2a2df22fd9d6e253f0391ac3a67cb7b3f8/hu_HU>,
  which is its source). It is under the Mozilla Public License 2.0 or the GNU
  Lesser General Public License 3 or later, at your choice: the texts its
  README names are beside it, `COPYING.MPL` and `COPYING.LGPL` (the LGPL adds
  to `texts/GPL-3.0.txt`). Home: <http://magyarispell.sf.net>.

## X11 helper libraries

Qt's X11 support needs these, and many systems lack them. They are taken
unmodified from Debian 11 and placed in `usr/lib/x11`. Each package's Debian
copyright file, with its licence (MIT/X11 style), is
`debian/<package>/copyright`. **Source:** Debian's source package of the name
and version given, at `https://snapshot.debian.org/package/<source>/<version>/`.

| Debian package | Version | Source package |
|---|---|---|
| libxcb-cursor0 | 0.1.1-4 | xcb-util-cursor 0.1.1-4 |
| libxcb-icccm4 | 0.4.1-1.1 | xcb-util-wm 0.4.1-1.1 |
| libxcb-image0 | 0.4.0-1+b3 | xcb-util-image 0.4.0-1 |
| libxcb-keysyms1 | 0.4.0-1+b2 | xcb-util-keysyms 0.4.0-1 |
| libxcb-render-util0 | 0.3.9-1+b1 | xcb-util-renderutil 0.3.9-1 |
| libxcb-util1 | 0.4.0-1+b1 | xcb-util 0.4.0-1 |
| libxkbcommon0 | 1.0.3-2 | libxkbcommon 1.0.3-2 |
| libxkbcommon-x11-0 | 1.0.3-2 | libxkbcommon 1.0.3-2 |
| libxcb-xkb1 | 1.14-3 | libxcb 1.14-3 |

## Python packages

Installed unmodified in `opt/python3.12/lib/python3.12/site-packages`, and
licence paths are relative to that folder (PySide6-Addons less what is said
above). `build`, `certifi`, `packaging` and `pyproject_hooks` come with the
Python runtime.

@PYTHON_PACKAGES@

## The AppImage runtime

The start of the AppImage file is the AppImage type 2 runtime, release
20251108, built from commit `dd6cebedcbddde9c82f89b011e8e1d40b6e43868` of
<https://github.com/AppImage/type2-runtime> (its source, with the scripts that
name each library below). It is under the MIT License (`runtime/LICENSE`) and
contains, statically linked:

- libfuse 3.15.0, under the GNU Lesser General Public License, version 2.1
  (`runtime/libfuse/`: its `LICENSE`, `LGPL2.txt` and `AUTHORS`); source
  <https://github.com/libfuse/libfuse/releases/tag/fuse-3.15.0>, with the
  runtime's own patch;
- squashfuse 0.5.2, under a BSD-style licence (`runtime/squashfuse/LICENSE`);
- Zstandard 1.5.6, under the BSD License (`runtime/zstd/LICENSE`);
- zlib 1.3.1, under the zlib License (`runtime/zlib/LICENSE`);
- mimalloc 2.1.7, under the MIT License (`runtime/mimalloc/LICENSE`);
- musl 1.2.5, under the MIT License (`runtime/musl/COPYRIGHT`).
