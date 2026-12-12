<!-- SPDX-FileCopyrightText: 2026 Digital Archon -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Building DAHungarianTutor

## Running from the source

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run python tools/fetch_hunspell.py     # the pinned Hungarian dictionary, for checks and tests
uv run dahungariantutor
```

## Tests

Each full run saves its terminal output and a JUnit report in its own folder
under `build/test-runs/`. The report records the name and traceback of a failing
test, including when tests run in parallel. Run these commands in Bash.

```bash
mkdir -p build/test-runs
run_dir=$(mktemp -d build/test-runs/run-XXXXXXXX)
set -o pipefail
timeout 500 .venv/bin/python -m pytest -n 8 -p no:cacheprovider -rfE \
    --junitxml="$run_dir/junit.xml" 2>&1 | tee "$run_dir/pytest.log"
.venv/bin/ruff check src tests tools
```

The tests run offscreen with their own temporary profiles. They use local
sockets for test servers and a private bus for desktop integration tests.

## Windows 11 installer (x64 preview)

Start from a clean checkout with Git, uv and Python 3.12. Prepare the payload
on Linux from the top of the repository.

```sh
uv sync --frozen
.venv/bin/python packaging/windows/build.py
```

The build selects Windows wheels from the locked application dependencies.
It checks each archive against its SHA-256, including the private Python
runtime, Hunspell and its dictionary. Downloads are cached in
`build/windows/cache`. The ZIP uses the commit timestamp or
`SOURCE_DATE_EPOCH`. Only tracked files from `src/dateacher` go into the
application package.

Copy `payload.zip`, `dateacher.ico`, `Setup.cs` and `compile.cmd` from
`build/windows` to an empty folder on Windows 11 x64. Open PowerShell there.
The script uses the .NET Framework compiler supplied with Windows.

```powershell
.\compile.cmd
if ($LASTEXITCODE) { throw "Compilation failed" }
$result = Start-Process .\Setup.exe -ArgumentList '--extract check' -Wait -PassThru
if ($result.ExitCode) { throw "Extraction failed" }
.\check\python.exe -I -m dateacher --version
.\check\python.exe -I -c "from dateacher.grammar import morph; assert morph.checker().spell('kutya')"
```

The extraction check needs a new folder. It leaves the Start menu alone.
To test the installer window as well, copy `packaging/windows/test-setup.ps1`
beside `Setup.exe` and run `.\test-setup.ps1 -Destination trial` from Windows
PowerShell on the desktop. This checks cancellation, installation and the
shortcut. The test puts the program and shortcut under a new `trial` folder.

For a desktop check use a fresh Windows account, run the installer, open
the tutor and let it finish preparing the cards. Check **Ctrl+Alt+H**,
answer a lesson, open the word list from a second launch and try exporting
and restoring a backup. Check that **Quit** removes the tray icon.

For automated checks in a Windows source checkout with Python 3.12, uv
and the extracted runtime under `check`, run the following in PowerShell.

```powershell
uv sync --frozen
$env:PYTHONUTF8 = '1'
$env:DATEACHER_HUNSPELL_LIB = "$PWD\check\hunspell\libhunspell-1.7-0.dll"
$env:DATEACHER_HUNSPELL_DICT = "$PWD\check\hunspell\hu_HU"
.\.venv\Scripts\python.exe -m pytest -n 3 -p no:cacheprovider `
    tests/test_windows_desktop.py tests/test_platform_files.py tests/test_worker_launch.py `
    tests/test_gui.py tests/test_gui_ui.py tests/test_audio.py tests/test_speech_download.py `
    tests/test_profile.py::test_desktop_backup_worker_roundtrip
```

The full suite also exercises Linux desktop services and POSIX files.
Run it on Linux as described above. Name the preview
`DAHungarianTutor-<version>-win-x64-Setup.exe` and record its SHA-256 with
`Get-FileHash`. The preview is unsigned. The .NET compiler can produce
different executable hashes for identical inputs.

## The AppImage

The AppImage is reproducible: the same commit gives the same bytes, whoever
builds it and wherever. Every tool and dependency is pinned with its checksum,
`SOURCE_DATE_EPOCH` comes from the commit, and no path, hostname or date is
written into it.

The build runs on any x86_64 Linux with git, bash, curl, sha256sum, file and
objdump.
Its downloads go over https only, each checked against a pinned checksum.

```sh
packaging/appimage/build.sh                  # builds HEAD into dist/, with its .sha256
packaging/appimage/verify-reproducible.sh    # builds twice in two places, compares
packaging/appimage/lock.sh                   # after changing dependencies in uv.lock
```

`build.sh` builds the commit that is checked out, not the working tree: an
uncommitted change doesn't go in. To check a release, build its tag and compare
your `.sha256` with the one published beside the AppImage:

```sh
git clone https://github.com/DigitalArchon/DAHungarianTutor.git
cd DAHungarianTutor
git checkout v<version>
packaging/appimage/build.sh
cat dist/DAHungarianTutor-<version>-x86_64.AppImage.sha256
```

## The data files

The deck, the word tables, the FSI course, the pictures and the fixes for
add-ons are built by the scripts in `tools/` (each says how in its first lines;
they run with `uv run --group tools ...`). Some use AI models; each keeps the
models' decisions in a build cache, so building again asks no model.
[credits.md](credits.md) says where each file's data comes from and its licence.
