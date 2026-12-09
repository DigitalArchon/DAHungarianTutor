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
