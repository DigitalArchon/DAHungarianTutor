# DAHungarianTutor for Windows

The program is licensed under the GNU GPL version 3 or later. See
[the licence](licenses/GPL-3.0.txt) and [content credits](credits.md).
The source, build recipe and package hashes are in the
[project repository](https://github.com/DigitalArchon/DAHungarianTutor).
This preview uses the following unmodified runtime components.

* Python 3.12.10 comes from the [Python Windows embeddable distribution](https://www.python.org/downloads/release/python-31210/).
  Its licence is in LICENSE.txt. Python dependencies include their metadata
  and licence files under Lib/site-packages in the corresponding .dist-info folders.
* Qt 6.11.2, PySide6 and Shiboken are dynamically loaded under LGPL 3.
  [Qt source](https://download.qt.io/archive/qt/6.11/6.11.2/single/)
  and [Qt for Python source](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.11.2-src/)
  are available. Qt Multimedia includes [FFmpeg 7.1.5](https://ffmpeg.org/releases/)
  under LGPL 2.1 or later. These libraries can be replaced with compatible
  builds in Lib/site-packages/PySide6. The licence texts are in licenses.
* [Hunspell 1.7.6](https://github.com/hunspell/hunspell/releases/tag/v1.7.6),
  the GCC runtime with the GCC Runtime Library Exception, and winpthreads
  come from [MSYS2 UCRT64](https://github.com/msys2/MINGW-packages).
  See licenses/hunspell, licenses/gcc-libs and licenses/libwinpthread.
* The [Magyar Ispell 1.9 dictionary](https://github.com/LibreOffice/dictionaries/tree/74b6ae2a2df22fd9d6e253f0391ac3a67cb7b3f8/hu_HU)
  is provided under MPL 2.0 or LGPL 3 or later. See hunspell/README_hu_HU.txt.
